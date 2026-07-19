# Offline Cache System

## 1. Goal

The offline cache system makes the kiosk resilient when ERPNext is unreachable.

The app must still behave in a predictable way:

- the employee should still be able to continue the current job
- the timer should continue from the remembered local state
- the app should not invent a new job or reset the timer to zero unexpectedly
- queued actions must be replayed later when ERPNext comes back

---

## 2. Offline source of truth

During ERPNext downtime, the machine-local JSON cache becomes the source of truth for the kiosk.

The most important files are:

- `data/manufacturing_last_known_state.json`
- `data/pending_manufacturing_actions.json`
- `data/manufacturing_cache.json`

### Why this matters

If the app only reads ERPNext while offline, the timer will either disappear, reset, or fail. The offline mode must continue from local memory and staged queue data.

---

## 3. Offline start behavior

When the user starts a job card while ERPNext is down:

1. `set_local_manufacturing_state()` saves the active job record.
2. The kiosk starts the page timer from the saved timestamp.
3. The start action is queued in `pending_manufacturing_actions.json`.
4. The UI continues to show the running page even if ERPNext never answers.

### Expected result

The active job remains visible and continues locally until ERPNext is available again.

---

## 4. Offline finish behavior

When the user finishes a job card while ERPNext is down:

1. The local completion state is saved.
2. The finish action is queued locally.
3. The kiosk keeps the status in the local state.
4. When ERPNext reconnects, the queued finish is replayed.

### Expected result

The job card is either locally marked complete or safely queued for later confirmation.

---

## 5. Resume logic after restart

When the kiosk restarts or the page is reopened:

1. The app loads `manufacturing_last_known_state.json`.
2. It checks whether the employee already has a remembered active job.
3. It restores the timer using the saved start time.
4. It shows the running page again without creating a new fake timer start.

This prevents the user from seeing a timer jump back to zero after a local outage.

---

## 6. Offline queue replay order

The pending queue must be deterministic.

The queue is replayed in the order of stored items, and entries are keyed so they can be identified and removed later.

The queue manager uses:

- `enqueue_pending_manufacturing_action()`
- `flush_pending_manufacturing_actions()`
- `try_flush_pending_manufacturing_actions()`

This keeps start and finish actions consistent when ERPNext returns.

---

## 7. Offline safety rules

The app should always do the following during offline operation:

- never create a second active job if one is already remembered locally
- never replace the remembered timer with a fresh zero timer
- never let the manufacturing cache become the only place to store local state
- always keep a copy of the last active manufacturing job per employee

---

## 8. Resulting offline behavior

The expected offline user experience is:

- login still works
- attendance state remains stable
- work order details can be read from the cache if ERPNext is down
- the current job card stays active locally
- the same running timer can continue from the remembered state
- queued finish actions are not lost

---

## 9. Failure case summary

| Failure | Expected behavior |
| --- | --- |
| ERPNext timeout on start | Save local state and queue START |
| ERPNext timeout on finish | Save local completion and queue FINISH |
| Browser refresh | Restore the timer from the local manufacturing state |
| Kiosk restart | Re-read the last known local active job |
| Missing work-order detail | Show cached detail or a clean fallback message |
| Duplicate start attempts | Prefer the current remembered local active job |
