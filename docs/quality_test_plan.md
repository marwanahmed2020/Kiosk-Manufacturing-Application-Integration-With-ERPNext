# Test Matrix

## 1. How to use this file

This file is the manual test reference for the kiosk app. Someone opening this document should be able to run the main scenario combinations in a predictable order and confirm the expected result.

The following dimensions are the test base:

| Dimension | Values |
| --- | --- |
| Employee identity | valid / invalid |
| ERPNext status | online / offline |
| Attendance action | check-in / check-out / no-op |
| Work-order detail | available / missing |
| Job-card lifecycle | idle / start / running / finish |
| Local cache state | empty / present |
| Queue state | empty / pending |

### Total combination count

The raw cross-product is:

`2 × 2 × 3 × 2 × 4 × 2 × 2 = 192`

So the full manual combination space has 192 possible action-state combinations.

---

## 2. Recommended test groups

### Group A — Login and session

| ID | Scenario | Inputs | Expected result |
| --- | --- | --- | --- |
| T01 | Valid employee login | valid employee id | Redirect to dashboard |
| T02 | Invalid employee login | invalid employee id | Stay on login / error state |
| T03 | Logout | logged-in employee | Session ends and login page returns |
| T04 | Reopen page after logout | existing session cookie | No stale session access |

### Group B — Attendance check-in

| ID | Scenario | Inputs | Expected result |
| --- | --- | --- | --- |
| T05 | Check-in online | employee id + check-in + ERP online | Local state saved and ERP record created |
| T06 | Check-out online | employee id + check-out + ERP online | State changes cleanly |
| T07 | Check-in offline | employee id + check-in + ERP offline | Local state saved safely |
| T08 | Check-out offline | employee id + check-out + ERP offline | Local state saved safely |
| T09 | Unknown attendance action | invalid action value | Safe fallback / no crash |

### Group C — Job card start and running state

| ID | Scenario | Inputs | Expected result |
| --- | --- | --- | --- |
| T10 | Start job card online | job card + ERP online | Starts normally and timer page loads |
| T11 | Start job card offline | job card + ERP offline | Local state saved and queued for replay |
| T12 | Start already running job card | same job card repeated | App should resume or block duplicate start |
| T13 | Start with cached active job | local last known active job exists | App should continue from local state |
| T14 | Start with no local state | no saved active job | Fresh start path |

### Group D — Work order detail and material view

| ID | Scenario | Inputs | Expected result |
| --- | --- | --- | --- |
| T15 | Work order detail online | valid work order name + ERP online | Table loads with expected details |
| T16 | Work order detail offline | work order cached | Cached detail shown |
| T17 | Work order detail missing | missing payload | Clean fallback display |
| T18 | Material list empty | no materials returned | Message shown: no material list available |

### Group E — Finish behavior

| ID | Scenario | Inputs | Expected result |
| --- | --- | --- | --- |
| T19 | Finish online | current active job + ERP online | Job finishes and ERP record updated |
| T20 | Finish offline | current active job + ERP offline | Local finish stored and queued |
| T21 | Finish after restart | active job still remembered locally | Continue and then finish cleanly |
| T22 | Finish with missing active job | no remembered state | Safe fallback with no crash |

### Group F — Queue replay

| ID | Scenario | Inputs | Expected result |
| --- | --- | --- | --- |
| T23 | Replay queued start after ERP returns | pending START in queue | Action sent and queue cleared |
| T24 | Replay queued finish after ERP returns | pending FINISH in queue | Action sent and queue cleared |
| T25 | Queue empty | no pending items | No replay executed |
| T26 | Queue with bad payload | invalid queue item | Item skipped safely |

### Group G — Local cache continuity

| ID | Scenario | Inputs | Expected result |
| --- | --- | --- | --- |
| T27 | Resume timer from local state | remembered start time exists | Timer resumes from local saved time |
| T28 | Missing local manufacturing state | no store file | Fresh or safe fallback path |
| T29 | Data folder placeholder only | repo-only placeholder | App creates runtime data on demand |
| T30 | Retention prune | old entries > 2 days | Old entries removed |

---

## 3. Cross-product coverage notes

The 192 raw combinations can be reduced to a practical test set by covering each of the following permutations at minimum:

- online + offline start
- online + offline finish
- cached + uncached work-order detail
- cached + uncached active job state
- valid + invalid employee lookup
- pending + empty queue
- retained + pruned old manufacturing entries

A good engineer should use this matrix to verify that all major state transitions are represented at least once.

---

## 4. Suggested execution order

1. Run login and logout tests.
2. Run attendance action tests.
3. Run work-order detail tests.
4. Run job-card start tests.
5. Run running-state resume tests.
6. Run finish tests.
7. Run queue replay tests.
8. Run cleanup and retention tests.

---

## 5. Expected acceptance rules

A scenario passes only if:

- no internal server error is shown to the user
- the local state is consistent
- the timer or status shown on the page matches the last remembered state
- the queue does not lose the action during ERPNext outage
- the user can recover or continue by reopening the page later
