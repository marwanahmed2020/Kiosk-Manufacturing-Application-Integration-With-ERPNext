# Kiosk Manufacturing App — UML, Features, and Edge Cases

## 1. System Overview

This application is a FastAPI-based kiosk system for:

- employee login and attendance check-in
- manufacturing work-order browsing
- job-card start/stop/resume behavior
- offline queueing when ERPNext is unavailable
- machine-local cache continuity so the kiosk can survive transient ERP failures

The project uses:

- `test.py` as the main FastAPI app entry
- Jinja2 HTML templates for kiosk pages
- JSON files in `data/` as machine-local persistence
- ERPNext REST endpoints as the source-of-truth remote system

---

## 2. High-Level UML

### 2.1 System Context Diagram

```mermaid
flowchart LR
    User[Employee / Kiosk Operator]
    Kiosk[FastAPI Kiosk App]
    ERP[ERPNext Server]
    Cache[Machine-Local JSON Cache]

    User -->|Login / Check-in / Start Job / Finish Job| Kiosk
    Kiosk -->|Read / Write remote records| ERP
    Kiosk -->|Persist state and pending queue| Cache
    Kiosk -->|Resume running timer from last-known state| Cache
```

### 2.2 Main Component UML

```mermaid
classDiagram
    class FastAPIApp {
        +startup_seed_employee_cache()
        +login_employee()
        +employee_dashboard()
        +employee_manufacturing()
        +start_job_card_from_kiosk()
        +finish_job_card_session_from_kiosk()
        +launch_work_order_job_card()
        +running_job_card_page()
    }

    class ERPNextIntegration {
        +fetch_employee_checkins()
        +fetch_job_cards()
        +fetch_all_work_orders()
        +fetch_work_order_job_cards()
        +call_update_job_card()
        +get_work_order()
        +get_job_card()
    }

    class CacheLayer {
        +load_employee_cache()
        +save_employee_cache()
        +load_local_manufacturing_state_cache()
        +save_local_manufacturing_state_cache()
        +load_pending_manufacturing_actions()
        +save_pending_manufacturing_actions()
    }

    class QueueManager {
        +enqueue_pending_manufacturing_action()
        +flush_pending_manufacturing_actions()
        +try_flush_pending_manufacturing_actions()
    }

    class SessionState {
        +set_local_state()
        +get_local_state()
        +set_local_manufacturing_state()
        +get_local_manufacturing_state()
        +clear_local_manufacturing_state()
    }

    FastAPIApp --> ERPNextIntegration
    FastAPIApp --> CacheLayer
    FastAPIApp --> QueueManager
    FastAPIApp --> SessionState
```

### 2.3 Runtime State UML

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> LoggedIn : employee enters ID
    LoggedIn --> AttendanceChecked : check-in action
    LoggedIn --> ManufacturingView : enters manufacturing page
    ManufacturingView --> RunningTimer : start job card or start work order
    RunningTimer --> Finished : finish job card
    RunningTimer --> OfflinePending : ERPNext unavailable
    OfflinePending --> RunningTimer : local resume from last-known state
    Finished --> ReplayPending : upload to ERPNext later
    ReplayPending --> [*] : remote sync succeeds
```

---

## 3. Feature Map

### 3.1 Authentication and Employee Flow

Features:

- login page for employee ID entry
- employee dashboard after successful login
- stable session cookie with no-store response headers
- privacy-safe page behavior with no unnecessary client-side persistence
- logout action clears the kiosk session

Core logic:

- `login_employee()` validates the employee reference
- `logout_employee()` terminates the session
- `home()` and `employee_dashboard()` render worker screens

### 3.2 Attendance / Check-in Flow

Features:

- employee check-in page
- attendance actions such as entering and leaving states
- cached employee state to keep attendance continuity local
- API endpoints for check-in history and current status

Core logic:

- `get_employee_current_state()` reads current local attendance state
- `create_employee_checkin()` posts updates to ERPNext when reachable
- `fetch_employee_checkins()` retrieves recent history

### 3.3 Manufacturing / Work Order Flow

Features:

- browse all work orders
- select a work order and inspect its job cards
- show normalized work-order details and material list summaries
- launch a job card from the work-order view
- display running timer and work status for active manufacturing work

Core logic:

- `get_work_order_details()` loads work-order information
- `fetch_all_work_orders()` and `fetch_work_order_job_cards()` gather the remote UI data
- `launch_work_order_job_card()` begins execution for a chosen work order/job

### 3.4 Job Card Lifecycle

States:

- idle
- work in progress
- running timer active
- finished
- pending replay after outage

Core logic:

- `start_job_card_from_kiosk()` starts the job locally and attempts ERPNext sync
- `finish_job_card_session_from_kiosk()` finalizes the session and queues a finish event
- `get_running_session()` rebuilds the timer state from local data if ERPNext is unavailable

### 3.5 Offline Cache System

The app maintains several machine-local JSON stores:

- `employee_cache.json` for employee metadata and lookups
- `last_known_state.json` for last attendance state
- `manufacturing_cache.json` for work-order and job-card snapshots
- `manufacturing_last_known_state.json` for the last active manufacturing job per employee
- `pending_manufacturing_actions.json` for queued start/finish actions

This makes the kiosk resilient to ERPNext outages and allows it to continue showing the same running job and timer state locally.

### 3.6 Pending Action Replay

Features:

- queue start/finish actions during outages
- replay pending actions when ERPNext is reachable again
- stable ordering and deduplication of pending records
- sync keying to avoid replay conflicts

Core logic:

- `enqueue_pending_manufacturing_action()`
- `flush_pending_manufacturing_actions()`
- `try_flush_pending_manufacturing_actions()`
- `_apply_pending_manufacturing_start()` / `_apply_pending_manufacturing_finish()`

### 3.7 Local Continuation & Resume Logic

Features:

- restore the currently active job for an employee from the local manufacturing state
- continue the timer from the remembered `start_time`
- avoid resetting to zero when ERPNext is temporarily down
- preserve work order, operation, and quantity information

Core logic:

- `set_local_manufacturing_state()`
- `get_local_manufacturing_state()`
- `get_local_active_job_for_employee()`
- `get_active_job_for_employee()`
- `get_running_session()`

---

## 4. Detailed Sequence Diagrams

### 4.1 Login Sequence

```mermaid
sequenceDiagram
    actor User
    participant App
    participant Cache
    participant ERPNext

    User->>App: Enter employee ID
    App->>Cache: Load cached employee records
    alt employee found locally
        App->>User: Render dashboard
    else employee not found locally
        App->>ERPNext: Fetch employee details
        ERPNext-->>App: Employee record
        App->>Cache: Save employee cache
        App->>User: Render dashboard
    end
```

### 4.2 Start Job Card During ERPDown

```mermaid
sequenceDiagram
    actor User
    participant App
    participant Cache
    participant ERPNext

    User->>App: Press Start Job Card
    App->>Cache: Save local manufacturing state
    App->>App: Start local timer session
    App->>ERPNext: POST start request
    alt ERPNext reachable
        ERPNext-->>App: Start success
        App->>User: Show running timer page
    else ERPNext offline
        App->>Cache: Queue pending START action
        App->>User: Show running timer page from local state
    end
```

### 4.3 Finish Job Card and Replay Later

```mermaid
sequenceDiagram
    actor User
    participant App
    participant Cache
    participant ERPNext

    User->>App: Press Finish Job Card
    App->>Cache: Update local completion status
    App->>ERPNext: Finish request
    alt ERPNext reachable
        ERPNext-->>App: Finish success
        App->>Cache: Remove pending finish work if present
    else ERPNext offline
        App->>Cache: Queue pending FINISH action
        App->>User: Show completed / local state saved
    end
```

### 4.4 Resume from Last Known Local State

```mermaid
sequenceDiagram
    actor User
    participant App
    participant Cache
    participant ERPNext

    User->>App: Reopen kiosk / return to manufacturing
    App->>Cache: Read manufacturing_last_known_state.json
    App->>Cache: Read pending_manufacturing_actions.json
    alt Active local job exists
        App->>User: Resume timer with remembered start time
    else No active job locally
        App->>ERPNext: Request fresh data
    end
```

---

## 5. Main Routes and Responsibilities

### Public / Session Routes

- `/` → home login page
- `/login` → employee login
- `/logout` → terminate session
- `/check` → employee check lookup

### Employee Pages

- `/employee/dashboard` → main dashboard
- `/employee/manufacturing` → work-order and job-card workspace
- `/employee/checkin` → attendance page

### Job Card Routes

- `/jobCard` → return job-card listing
- `/jobCard/start` → start a job card
- `/jobCard/finish-session` → finish a running job card session
- `/jobCard/running` → running timer page
- `/jobCard/finished` → finished-state page

### Work Order Routes

- `/workOrder` → get details for a selected work order
- `/workOrder/start` → start a work order-backed job card
- `/workOrder/launch` → launch work-order job-card flow

### API Routes

- `/api/job_cards`
- `/api/work_orders`
- `/api/job_status`
- `/api/checkin_state`
- `/api/checkin_history`
- `/api/pending_actions`
- `/api/pending_manufacturing_actions`
- `/api/flush_pending_actions`
- `/api/flush_pending_manufacturing_actions`

---

## 6. Core Business Features

1. Employee identification and kiosk session handling
2. Attendance check-in and status tracking
3. Work-order detail retrieval
4. Job-card resume and continuation while ERPNext is down
5. Local machine cache to keep kiosk behavior stable offline
6. Pending action queue for ERP replay
7. Running timer UI with continuation behavior
8. Local completion persistence for manufacturing work
9. Data normalization and cleanup for inconsistent ERP payloads
10. Retention-based pruning of manufacturing cache entries

---

## 7. Important Edge Cases

### 7.1 ERPNext Is Offline

Expected behavior:

- kiosk should continue showing the current manufacturing state
- a pending action gets queued locally
- a running timer should resume from remembered local time rather than resetting

Risk:

- if start/finish logic only looks at remote ERPNext and not local state, the app will create a false fresh start

### 7.2 Duplicate Start Requests

Possible problem:

- the same employee tries to start the same job card multiple times
- the kiosk might create multiple active sessions or show a false duplicate cycle

Expected handling:

- local active-job lookup must be checked first
- the app should prefer the current local active job over creating a new one

### 7.3 Work Order Details Missing Offline

Possible problem:

- ERPNext request fails and the work-order detail page is empty

Expected handling:

- the app should use cached work-order detail snapshots from `manufacturing_cache.json`
- the UI should show only normalized data and avoid broken or synthetic rows

### 7.4 Material List Empty or Missing

Possible problem:

- the work-order detail payload does not include materials or returns an empty list

Expected handling:

- display a clean fallback message such as “No material list is available for this work order.”
- do not render broken material table entries

### 7.5 Synthetic or Broken Job Cards

Possible problem:

- remote ERP rows are malformed or contain placeholder records

Expected handling:

- normalize records
- deduplicate snapshots by newest timestamp
- reject obviously synthetic rows from display logic

### 7.6 Finish Event Stored Locally but Not Reflected Remotely

Possible problem:

- the local finish state is saved but ERPNext still shows the job as open

Expected handling:

- the kiosk should keep a local completed status
- queued pending finish actions should be flushed once ERPNext is available
- local state should not be cleared prematurely if the remote replay has not yet succeeded

### 7.7 Resume After Restart

Possible problem:

- the kiosk process restarts and the operator expects the running timer to continue

Expected handling:

- restore the job from `manufacturing_last_known_state.json`
- use the saved `start_time` instead of generating a new zero timer

### 7.8 Multiple Kiosks or Same Employee

Possible problem:

- two kiosks may attempt to operate on the same employee or same job at once

Expected handling:

- local state and pending queue must be deterministic
- prefer the one active local manufacturing state associated with the employee
- avoid creating parallel active sessions that break the job lifecycle

### 7.9 Timezone / Timestamp Drift

Possible problem:

- local and remote timestamps differ by timezone or formatting

Expected handling:

- normalize timestamps before storing and replaying the queue
- compare and sort using a stable local ISO-style format

### 7.10 Empty Data Response

Possible problem:

- missing fields or incomplete payloads from ERPNext

Expected handling:

- use defaults
- strip invalid values wherever possible
- avoid crashing the UI

---

## 8. State Machine for a Job Card

```mermaid
stateDiagram-v2
    [*] --> Available
    Available --> InProgress : local start or remote start success
    InProgress --> RunningTimer : active session created
    RunningTimer --> Completed : finish action saved
    RunningTimer --> PendingReplay : ERPNext unreachable
    PendingReplay --> Completed : local finish saved
    Completed --> Synced : flush pending queue
    Synced --> [*]
```

---

## 9. Architectural Design Notes

### Data ownership

- ERPNext is the remote source of truth
- the local JSON cache is the kiosk’s continuity source during outage periods
- the app should prefer the local “last known state” whenever the remote system is unavailable

### Why the cache matters

Without the local cache:

- the UI may show empty or inconsistent manufacturing state
- the timer may reset to zero on every reopen
- the app cannot preserve the active job correctly when ERPNext goes down

---

## 10. Summary

This app’s design is best understood as a kiosk-side resilience system:

- the browser UI is only one surface
- the real continuity logic lives in the machine-local JSON caches and pending queue
- the ERPNext server is consulted when available, but the kiosk must still behave sensibly when it is not

That is the key architectural responsibility of the app.
