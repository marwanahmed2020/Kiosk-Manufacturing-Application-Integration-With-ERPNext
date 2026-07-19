# Software Metrics

## 1. Overview

This project is a kiosk manufacturing continuity application. It is designed to keep the local employee workflow stable even when ERPNext is unavailable or unstable.

The application should be measured in terms of:

- reliability during ERP outages
- recovery behavior after reconnect
- local continuity retention
- queue replay correctness
- UI stability across restart and resume scenarios

---

## 2. Core metrics

### 2.1 Availability and continuity

| Metric | Description | Target expectation |
| --- | --- | --- |
| Offline continuity | App keeps the employee’s manufacturing state locally when ERPNext is down | Must continue without losing the active job |
| Resume accuracy | App restores the same running timer and job on reopen | Must resume from the remembered local state |
| Queue replay success | Pending actions are flushed to ERPNext after connectivity returns | Must complete without duplicate or missing action |

### 2.2 Data integrity

| Metric | Description | Target expectation |
| --- | --- | --- |
| Snapshot normalization | Raw ERP rows are cleaned before display | Must avoid broken or synthetic rows |
| Cache deduplication | Duplicate job cards and work orders are collapsed | Must show one consistent latest record |
| Retention policy | Cache data older than 2 days is pruned | Must keep storage bounded |

### 2.3 Functional stability

| Metric | Description | Target expectation |
| --- | --- | --- |
| Login stability | Valid employee access remains deterministic | Must not drift across kiosk refresh |
| Start/finish behavior | Job-card lifecycle remains coherent | Must not create a false new run during outage |
| UI state preservation | Running page can be reopened and resumed | Must continue local timing without reset |

---

## 3. Operational quality indicators

### 3.1 Recovery capability

The system is successful if a user can:

- log in
- start a job locally
- continue the timer while ERPNext is down
- restart the kiosk and still recover the same manufacturing state
- finish the job and queue the completion action for later replay

### 3.2 Error handling quality

The system should never leave the operator with:

- a blank manufacturing page
- an internal server error when ERPNext is offline
- a zero timer after reopening a job
- a lost active job after the kiosk restarts

---

## 4. Recommended quality scorecard

| Area | Assessment |
| --- | --- |
| Backend resilience | High |
| Cache continuity | High |
| Queue replay confidence | High |
| Offline timer continuity | High |
| Documentation completeness | High |
| Release readiness | Good with runtime validation |

---

## 5. Release-readiness summary

The project is considered operationally ready when:

1. login and session flow are stable
2. attendance state is preserved locally
3. work-order detail and job-card cache survive ERP outages
4. pending manufacturing actions replay correctly after reconnect
5. timers resume from local continuity data rather than from a fresh zero state
6. the repo documentation clearly defines the runtime behavior and expected outcomes
