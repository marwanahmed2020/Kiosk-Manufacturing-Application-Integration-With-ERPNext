## System architecture diagrams

The following diagrams show the app workflow and the offline continuity model at a glance.

### Main system architecture

```mermaid
flowchart TD
    subgraph L1["User Layer"]
        EMP["Employee"]
    end

    subgraph L2["Kiosk Application Layer"]
        LOGIN["Login"]
        CHECKIN["Attendance"]
        DASH["Manufacturing"]
        WO["Work Order / Job Card"]
        START["Start"]
        TIMER["Running Timer"]
        FINISH["Finish"]
    end

    subgraph L3["Offline Cache Layer"]
        EC["employee_cache.json"]
        LKS["last_known_state.json"]
        MC["manufacturing_cache.json"]
        MLKS["manufacturing_last_known_state.json"]
        PMA["pending_manufacturing_actions.json"]
    end

    subgraph L4["ERPNext Layer"]
        GATE{"ERPNext reachable?"}
        ERP["ERPNext"]
    end

    EMP --> LOGIN --> CHECKIN --> DASH --> WO --> START --> TIMER --> FINISH
    LOGIN -.-> EC
    CHECKIN -.-> LKS
    DASH -.-> MC
    START -.-> MLKS
    TIMER -.-> MLKS
    LOGIN --> GATE --> ERP
    START -.-> PMA
    FINISH -.-> PMA
```

### Offline resume sequence

```mermaid
sequenceDiagram
    participant E as Employee
    participant K as Kiosk App
    participant C as Local Cache
    participant Q as Queue
    participant X as ERPNext

    E->>K: Start Job Card
    K->>X: Start request
    alt ERPNext reachable
        X-->>K: OK
    else ERPNext offline
        X--xK: Timeout
        K->>C: Save last-known state
        K->>Q: Enqueue START
    end

    E->>K: Finish Job Card
    K->>X: Finish request
    alt ERPNext reachable
        X-->>K: OK
    else ERPNext offline
        X--xK: Timeout
        K->>Q: Enqueue FINISH
    end
```

Saved Mermaid sources:

- [docs/system_architecture.mmd](docs/system_architecture.mmd)
- [docs/offline_resume_sequence.mmd](docs/offline_resume_sequence.mmd)

## What this app does

This is a kiosk manufacturing app. The main job is to keep the employee work flow working even when ERPNext is offline.

The app uses:

- the FastAPI app for the kiosk UI and routes
- ERPNext as the live system of record
- the local machine cache as the offline continuity layer

So the normal flow is:

- employee logs in
- attendance state is handled
- the manufacturing page reads work order and job card data
- a job can be started, resumed, and finished
- if ERPNext goes down, the local cache keeps the job alive and remembers the timer state
- when ERPNext comes back, pending actions are replayed

## Setup

To Start :

```bash
python3 -m venv .venv
```

Then activate it:

```bash
source .venv/bin/activate
```

Then install the required packages:

```bash
pip install fastapi uvicorn requests python-dotenv Jinja2 python-multipart
```

## Environment configuration

You must open the .env file and put the ERPNext URL and the API credentials. For every kiosk install, change the kiosk id.

```env
erpnext_url = ""
KIOSK_ID = "KIOSK-001"
api_key = ""
api_secret = ""
```

## Run

From the project root:

Note: use any free port you want.

```bash
source .venv/bin/activate
uvicorn test:app --host 0.0.0.0 --port 8000
```

## Data folder

The data folder is kept in the repo as a placeholder only. The app will create the machine-local cache files when it runs.

The old test files folder is not needed for normal app run.

## Project docs

- [docs/system_reference.md](docs/system_reference.md)
- [docs/cache_architecture.md](docs/cache_architecture.md)
- [docs/offline_resilience.md](docs/offline_resilience.md)
- [docs/security_and_session_control.md](docs/security_and_session_control.md)
- [docs/quality_test_plan.md](docs/quality_test_plan.md)
- [docs/product_features.md](docs/product_features.md)
- [docs/software_metrics.md](docs/software_metrics.md)

