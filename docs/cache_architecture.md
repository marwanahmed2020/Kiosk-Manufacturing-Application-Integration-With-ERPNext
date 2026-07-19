# Cache System

## 1. Purpose

The cache system is the local continuity layer for the kiosk. It keeps the app working when ERPNext is offline or is responding slowly.

The cache is stored under `data/` on the machine itself, not inside browser local storage.

---

## 2. Cache files

| File | Purpose |
| --- | --- |
| `data/employee_cache.json` | Stores employee metadata and lookup records |
| `data/last_known_state.json` | Stores the last known employee attendance/check-in state |
| `data/manufacturing_cache.json` | Stores the cached manufacturing snapshot: work orders, job cards, and work-order details |
| `data/manufacturing_last_known_state.json` | Stores the last remembered active manufacturing job per employee |
| `data/pending_manufacturing_actions.json` | Stores pending START/FINISH actions waiting to be replayed |

---

## 3. When data is written

### Employee cache

- On startup, the app tries to sync employees from ERPNext.
- Each employee record is normalized and saved locally in `employee_cache.json`.
- If ERPNext is down, the app can still use the cached employee list for kiosk navigation.

### Last-known state

- `set_local_state()` writes the employee attendance state.
- This allows the kiosk to remember what the employee last did if the remote state cannot be confirmed.

### Manufacturing cache

- `cache_remote_manufacturing_snapshot()` stores work orders and job cards from ERPNext.
- `cache_remote_work_order_detail()` stores one work order’s details and linked job cards.
- This is the local display store for the manufacturing page.

### Local manufacturing state

- `set_local_manufacturing_state()` stores:
  - employee id
  - job card name
  - start time
  - work order name
  - operation
  - status
  - for quantity
- This is the most important continuation source for the running timer.

### Pending manufacturing actions

- When ERPNext is unavailable, `enqueue_pending_manufacturing_action()` stores the action in the queue.
- Later, `flush_pending_manufacturing_actions()` replays the queued actions.

---

## 4. Cache read order

When the app needs manufacturing continuity, it follows this order:

1. Look for a known local active job for the employee.
2. Read the remembered manufacturing state file.
3. Read the cached work-order and job-card snapshots.
4. Only if the local data is missing, call ERPNext.

This makes the local cache the preferred fallback source during outages.

---

## 5. Queue replay flow

### Start action

1. User presses start.
2. The app saves a local manufacturing state.
3. The app tries the ERPNext start request.
4. If ERPNext fails, the start action is added to `pending_manufacturing_actions.json`.
5. When ERPNext comes back, the queue is replayed and the pending start is sent.

### Finish action

1. User presses finish.
2. The app records the local completion state.
3. The app tries the ERPNext finish request.
4. If ERPNext is down, the finish action is queued locally.
5. On next successful connectivity, the finish action is replayed.

---

## 6. Retention and cleanup

`RETENTION_DAYS = 2` is used to prune old manufacturing cache entries.

That means the app keeps only recent manufacturing snapshots and deletes stale records older than two days.

The retention rule is applied through `prune_manufacturing_entries()`.

---

## 7. Sorting and deduping rules

The cache layer also cleans and stabilizes the data before display:

- `sort_job_cards_for_display()` sorts job cards in display order
- `sort_work_orders_for_display()` sorts work orders in display order
- `dedupe_latest_job_card_snapshots()` keeps the newest snapshot for each job card
- `dedupe_latest_work_order_snapshots()` keeps the newest snapshot for each work order

This prevents the manufacturing page from showing stale or duplicate rows.

---

## 8. Failure-safe behavior

The cache system is designed to handle these cases:

- ERPNext returns a 500-level internal error
- network timeout occurs
- the kiosk restarts with the same machine
- the same employee returns to the manufacturing page later
- the local manufacturing state needs to resume the timer without resetting it

The result is that the kiosk can continue from a last-known state instead of losing the job.
