# Features

## 1. Core features

### Employee and session features

- employee login using a kiosk entry flow
- logout support
- stable session handling with kiosk-specific cookie controls
- privacy-safe page behavior using no-store response headers

### Attendance features

- attendance check-in page
- attendance action handling for employee state transitions
- local state persistence for attendance continuity
- history lookup through API and local cache

### Manufacturing features

- work-order detail lookup
- job-card listing by employee
- work-order launch flow
- start and finish lifecycle for job cards
- running timer page for active work
- finished page for completed work

### Offline resilience features

- machine-local JSON cache instead of browser storage
- saved last-known manufacturing state per employee
- pending queue for manufacturing actions
- offline replay when ERPNext returns
- timer continuation from remembered local state

### Data cleaning features

- normalization of job-card rows
- normalization of work-order rows
- normalization of work-order detail payloads
- deduplication of snapshots by newest record
- display sorting for work orders and job cards
- pruning of stale manufacturing entries older than 2 days

---

## 2. Important operational behaviors

### Sorting

The app sorts the displayed manufacturing data using:

- `sort_job_cards_for_display()`
- `sort_work_orders_for_display()`

This ensures the kiosk page does not show random or unstable order.

### Retention

The retention policy is:

- `RETENTION_DAYS = 2`

This means manufacturing cache data older than two days is cleaned out by the pruning layer.

### Replay protection

The app stores pending actions for replay and uses deterministic queue handling so that a start or finish event is not lost when ERPNext is unavailable.

---

## 3. Business value

This application is not just a UI. It is a kiosk continuity system that keeps manufacturing work visible and recoverable when the ERP system moves offline.

The expected business result is:

- no lost active job during ERP downtime
- no timer reset when the user returns later
- no broken flow caused by a transient server failure
- local machine memory acts as a safe continuity layer

---

## 4. Current implementation summary

The feature set now includes:

- attendance flow
- manufacturing view
- local job-card continuation
- queue replay for offline actions
- last-known local state restoration
- work-order detail caching
- cache retention cleanup
- stable display sorting and deduplication

This is the minimum feature set required for a reliable kiosk manufacturing continuation workflow.
