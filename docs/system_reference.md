# UML Method Reference

## 1. System View

This project is organized around one main FastAPI application, one ERPNext integration layer, and one local machine cache layer.

### Main classes and responsibilities

| Component | Responsibility |
| --- | --- |
| `FastAPIApp` | Handles login, dashboard, attendance, manufacturing, timer, and local replay routes |
| `ERPNextIntegration` | Reads and writes live manufacturing and employee data through HTTP endpoints |
| `CacheLayer` | Persists employee, state, manufacturing, and pending action data on the local machine |
| `QueueManager` | Enqueues and flushes pending start/finish actions when ERPNext is down |

---

## 2. Core Method Table

### 2.1 App startup and response protection

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `startup_seed_employee_cache` | `() -> None` | none | none | Runs on app startup, refreshes employee cache and tries pending manufacturing flush |
| `no_store_response` | `(response: Response) -> Response` | `response` | `Response` | Adds no-store cache headers to pages so kiosk state is not browser-cached |

### 2.2 JSON file helpers

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `ensure_local_data_dir` | `() -> None` | none | none | Ensures `data/` exists |
| `load_json_file` | `(path: Path, default: Any) -> Any` | file path, default fallback | JSON object | Reads a JSON file safely |
| `save_json_file` | `(path: Path, payload: Any) -> None` | file path, payload | none | Writes JSON atomically using a temp file then replaces the target |

### 2.3 Employee cache

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `load_employee_cache` | `() -> dict` | none | `{"employees": [...]}` | Loads employee cache |
| `save_employee_cache` | `(cache: dict) -> None` | cache data | none | Saves the employee cache |
| `update_employee_cache` | `(record: dict) -> None` | employee record | none | Upserts a normalized employee record into the cache |
| `get_cached_employee_record` | `(employee_id: str) -> dict | None` | employee id | employee record or none | Finds a cached employee record by id/name |
| `sync_employee_cache_from_erpnext` | `() -> list` | none | list of rows | Pulls employee data from ERPNext and updates cache |

### 2.4 Local state cache

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `load_local_state_cache` | `() -> dict` | none | dict | Loads local kiosk state cache |
| `save_local_state_cache` | `(cache: dict) -> None` | cache object | none | Persists kiosk state cache |
| `set_local_state` | `(employee_id: str, state: str, detail: str) -> None` | employee id, state, detail | none | Stores the last known local state for an employee |
| `get_local_state` | `(employee_id: str) -> dict | None` | employee id | state record | Returns the last known local state |

### 2.5 Manufacturing state cache

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `load_local_manufacturing_state_cache` | `() -> dict` | none | dict | Loads local manufacturing continuation cache |
| `save_local_manufacturing_state_cache` | `(cache: dict) -> None` | cache object | none | Persists the manufacturing continuation cache |
| `set_local_manufacturing_state` | `(employee_id, job_card_name, start_time=None, work_order_name='', operation='', status='Work In Progress', for_quantity=0) -> None` | employee id, job card name, timer start data, work order details, operation, status, quantity | none | Saves the current local active manufacturing job |
| `get_local_manufacturing_state` | `(employee_id: str) -> dict | None` | employee id | local manufacturing state | Reads the saved active manufacturing state |
| `clear_local_manufacturing_state` | `(employee_id: str) -> None` | employee id | none | Clears the local active factory state |

### 2.6 Manufacturing snapshot cache

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `load_manufacturing_cache` | `() -> dict` | none | dict | Reads cached work orders and job cards |
| `save_manufacturing_cache` | `(cache: dict) -> None` | cache object | none | Persists the manufacturing snapshot |
| `cache_remote_manufacturing_snapshot` | `(employee_id: str, job_cards=None, work_orders=None) -> None` | employee id, optional job card rows, optional work order rows | none | Stores remote manufacturing data locally |
| `normalize_job_card_row` | `(item: dict) -> dict` | raw job card row | normalized dict | Converts ERP table rows into consistent kiosk-safe fields |
| `normalize_work_order_row` | `(item: dict) -> dict` | raw work order row | normalized dict | Converts work order rows into stable display fields |
| `normalize_work_order_detail` | `(item: dict) -> dict` | raw work order detail | normalized dict | Converts work-order detail rows into structured values |
| `prune_manufacturing_entries` | `(entries: list) -> list` | list of entries | pruned list | Removes stale entries older than retention window |
| `sort_job_cards_for_display` | `(rows: list) -> list` | raw job card rows | sorted list | Sorts job cards by newest/latest display order |
| `sort_work_orders_for_display` | `(rows: list) -> list` | raw work order rows | sorted list | Sorts work orders by newest/latest display order |
| `dedupe_latest_job_card_snapshots` | `(entries: list) -> list` | entry list | deduped list | Keeps the newest snapshot per job card |
| `dedupe_latest_work_order_snapshots` | `(entries: list) -> list` | entry list | deduped list | Keeps the newest snapshot per work order |

### 2.7 Local lookup helpers

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `load_local_job_cards` | `(employee_id: str) -> list` | employee id | list | Returns cached job cards for that employee |
| `load_local_work_orders` | `() -> list` | none | list | Returns cached work orders |
| `load_local_work_order` | `(work_order_name: str) -> dict | None` | work order name | local work-order record | Loads a local work order record |
| `load_local_work_order_job_cards` | `(work_order_name: str) -> list` | work order name | list | Loads cached job cards for a work order |
| `load_local_job_card` | `(job_card_name: str) -> dict | None` | job card name | local job card record | Loads a specific local job card |
| `lookup_clean_job_card_record` | `(job_card_name: str, employee_id: str = '') -> dict | None` | job card name, employee id | cleaned record | Returns a normalized, safe job-card view |
| `find_local_work_order_name_for_job_card` | `(job_card_name: str) -> str` | job card name | work order name | Finds the work order name linked with a job card |
| `find_local_operation_for_job_card` | `(job_card_name: str) -> str` | job card name | operation | Returns the cached operation value |
| `cache_remote_work_order_detail` | `(work_order_name: str, work_order=None, work_order_job_cards=None) -> None` | work order name and linked data | none | Saves cached detail and job-card relations for one work order |

### 2.8 Pending manufacturing queue

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `load_pending_manufacturing_actions` | `() -> list` | none | list | Loads pending manufacturing actions queue |
| `save_pending_manufacturing_actions` | `(queue: list) -> None` | queue list | none | Persists queued actions |
| `remove_pending_manufacturing_action` | `(employee_id: str, action: str, job_card_name='', work_order_name='') -> None` | employee id, action, optional job card and work order names | none | Removes a replay item from the queue |
| `enqueue_pending_manufacturing_action` | `(employee_id: str, action: str, job_card_name='', work_order_name='', operation='', payload=None) -> None` | employee id, action, item references, operation, extra payload | none | Queues a manufacturing start/finish event for later replay |
| `_apply_pending_manufacturing_start` | `(item: dict) -> None` | queue item | none | Replays a pending START action to ERPNext |
| `_apply_pending_manufacturing_finish` | `(item: dict) -> None` | queue item | none | Replays a pending FINISH action to ERPNext |
| `flush_pending_manufacturing_actions` | `() -> list` | none | list | Flushes all pending manufacturing actions |
| `try_flush_pending_manufacturing_actions` | `() -> None` | none | none | Attempts a safe replay on startup or after reconnect |

### 2.9 UI route methods

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `render_page` | `(request: Request, **context) -> None` | request and template context | rendered template | Shared page rendering helper |
| `home` | `(request: Request, error: str = '', employee_id: str = '') -> HTMLResponse` | request, optional error, optional employee id | HTML page | Login page |
| `login_employee` | `(request: Request, employee_id: str = Form('')) -> RedirectResponse` | request and employee id | redirect | Logs in employee and routes to dashboard |
| `logout_employee` | `(request: Request) -> RedirectResponse` | request | redirect | Logs the employee out |
| `employee_dashboard` | `(request: Request, employee_id: str = '', employee_name: str = '') -> HTMLResponse` | request and optional ids | HTML page | Main dashboard page |
| `employee_manufacturing` | `(request: Request, employee_id: str = '') -> HTMLResponse` | request, employee id | HTML page | Manufacturing workspace |
| `employee_checkin_page` | `(request: Request, employee_id: str = '', result: str = '') -> HTMLResponse` | request, employee id, result | HTML page | Attendance page |
| `running_job_card_page` | `(request: Request, job_card_name: str, employee_id: str) -> HTMLResponse` | request, job card name, employee id | HTML page | Shows timer and running job page |
| `finished_job_card_page` | `(request: Request, job_card_name: str, employee_id: str) -> HTMLResponse` | request, job card name, employee id | HTML page | Finished page |

### 2.10 Job card and work-order endpoints

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `get_job_cards_for_employee` | `(request: Request, employee_id: str = Form(...)) -> HTMLResponse` | request, employee id | HTML response | Loads job cards for the selected employee |
| `start_job_card_from_kiosk` | `(request: Request, employee_id: str = Form(...), job_card_name: str = Form(...), work_order_name: str = Form(...), operation: str = Form(...), for_quantity: float = Form(...)) -> HTMLResponse` | request and job-card start fields | HTML response | Starts a job card and attempts ERP sync |
| `finish_job_card_session_from_kiosk` | `(request: Request, employee_id: str = Form(...), job_card_name: str = Form(...), work_order_name: str = Form(...), operation: str = Form(...), for_quantity: float = Form(...)) -> HTMLResponse` | request and job-card finish data | HTML response | Finishes job card session and queues replay if needed |
| `get_work_order_details` | `(request: Request, work_order_name: str = Form(...), employee_id: str = Form('')) -> HTMLResponse` | request, work order name, employee id | HTML response | Returns details for one work order |
| `start_work_order_from_kiosk` | `(request: Request, employee_id: str = Form(...), work_order_name: str = Form(...)) -> HTMLResponse` | request, employee id, work order name | HTML response | Starts a work order job flow |
| `launch_work_order_job_card` | `(request: Request, employee_id: str = Form(...), work_order_name: str = Form(...), job_card_name: str = Form(...)) -> HTMLResponse` | request, employee id, work order name, job card name | HTML response | Launches the selected job card from a work order |

### 2.11 ERPNext fetchers

| Method | Signature | Parameters | Return | Purpose |
| --- | --- | --- | --- | --- |
| `get_employee` | `(employee_id: str) -> dict | None` | employee id | employee data | Fetches one employee |
| `get_employee_name` | `(employee_id: str) -> str` | employee id | employee name | Resolves display name |
| `fetch_employee_checkins` | `(employee_id: str, limit: int = 20, raise_on_error: bool = False) -> list` | employee id, limit, error control | list | Reads attendance history |
| `get_employee_current_state` | `(employee_id: str) -> dict | None` | employee id | current attendance state | Reads the active state for an employee |
| `create_employee_checkin` | `(employee_id: str, action: str) -> dict | None` | employee id, action | check-in record | Creates a check-in action |
| `get_work_order` | `(work_order_name: str) -> dict | None` | work order name | work-order record | Fetches one work order |
| `get_job_card` | `(job_card_name: str) -> dict | None` | job card name | job-card record | Fetches one job card |
| `fetch_job_cards` | `(employee_id: str) -> list` | employee id | list | Retrieves employee job cards |
| `fetch_all_work_orders` | `() -> list` | none | list | Retrieves all work orders |
| `fetch_work_order_job_cards` | `(work_order_name: str, employee_id: str = '') -> list` | work order name, employee id | list | Retrieves all job cards linked to a work order |
| `get_local_active_job_for_employee` | `(employee_id: str) -> dict | None` | employee id | local active job | Reads the currently remembered local active job |
| `get_active_job_for_employee` | `(employee_id: str) -> dict | None` | employee id | active job | Returns the active manufacturing job for an employee |
| `get_local_running_timer` | `(job_card_name: str, employee_id: str) -> dict | None` | job card name, employee id | running timer data | Returns the timer start and active duration data |
| `get_running_session` | `(job_card_name: str, employee_id: str) -> dict | None` | job card name, employee id | running state | Returns the running session object |

---

## 3. UML-style Communication Summary

### High-level flow

1. The employee logs in through `login_employee()`.
2. The dashboard reads employee and manufacturing cache state.
3. When ERPNext is available, live manufacturing data is fetched.
4. When ERPNext is unavailable, the local `data/` JSON cache becomes the continuation source.
5. `enqueue_pending_manufacturing_action()` stores the action locally.
6. `flush_pending_manufacturing_actions()` replays pending START/FINISH actions later.

### Key design principle

The app does not treat the browser cache as the source of truth. The local machine filesystem cache is the offline continuity layer.
