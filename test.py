import os
import json
import re
import tempfile
import requests
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from fastapi import FastAPI, Form, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from dotenv import load_dotenv

load_dotenv()

app = FastAPI()
templates = Jinja2Templates(directory="templates")
SESSION_COOKIE_NAME = "kiosk_session"


@app.on_event("startup")
def startup_seed_employee_cache():
    sync_employee_cache_from_erpnext()
    try_flush_pending_manufacturing_actions()


def no_store_response(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


erpnext_url = os.getenv("erpnext_url")
api_key = os.getenv("api_key")
api_secret = os.getenv("api_secret")
kiosk_id = os.getenv("KIOSK_ID", "KIOSK-001")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
EMPLOYEE_CACHE_FILE = DATA_DIR / "employee_cache.json"
PENDING_ACTIONS_FILE = DATA_DIR / "pending_checkin_actions.json"
STATE_CACHE_FILE = DATA_DIR / "last_known_state.json"
MANUFACTURING_CACHE_FILE = DATA_DIR / "manufacturing_cache.json"
MANUFACTURING_STATE_CACHE_FILE = DATA_DIR / "manufacturing_last_known_state.json"
PENDING_MANUFACTURING_ACTIONS_FILE = DATA_DIR / "pending_manufacturing_actions.json"
RETENTION_DAYS = 2


class ERPNextAPIError(Exception):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def is_offline_error(exc):
    if isinstance(exc, requests.RequestException):
        return True
    if isinstance(exc, ERPNextAPIError):
        status_code = getattr(exc, "status_code", None)
        return status_code is not None and status_code >= 500
    return False


def ensure_local_data_dir():
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def load_json_file(path: Path, default):
    ensure_local_data_dir()
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def save_json_file(path: Path, payload):
    ensure_local_data_dir()
    data = json.dumps(payload, indent=2)
    with tempfile.NamedTemporaryFile("w", delete=False, dir=str(path.parent), encoding="utf-8") as temp_file:
        temp_file.write(data)
        temp_path = Path(temp_file.name)
    os.replace(temp_path, path)


def load_employee_cache():
    cache = load_json_file(EMPLOYEE_CACHE_FILE, {"employees": []})
    if not isinstance(cache, dict):
        return {"employees": []}
    employees = cache.get("employees") or []
    if not isinstance(employees, list):
        return {"employees": []}
    return {"employees": employees}


def save_employee_cache(cache):
    save_json_file(EMPLOYEE_CACHE_FILE, cache)


def update_employee_cache(record):
    if not isinstance(record, dict):
        return
    record = {
        "name": str(record.get("name") or "").strip(),
        "employee": str(record.get("employee") or "").strip(),
        "employee_name": str(record.get("employee_name") or "").strip(),
        "last_updated_at": datetime.utcnow().isoformat() + "Z",
    }
    if not record["name"] and not record["employee"] and not record["employee_name"]:
        return

    cache = load_employee_cache()
    employees = cache.get("employees") or []
    deduped = {}

    for entry in employees:
        if not isinstance(entry, dict):
            continue
        identity = (
            str(entry.get("employee") or entry.get("name") or entry.get("employee_name") or "").strip()
        )
        if not identity:
            continue
        deduped[identity] = {
            "name": str(entry.get("name") or "").strip(),
            "employee": str(entry.get("employee") or "").strip(),
            "employee_name": str(entry.get("employee_name") or "").strip(),
            "last_updated_at": str(entry.get("last_updated_at") or "").strip(),
        }

    identity = (record.get("employee") or record.get("name") or record.get("employee_name") or "").strip()
    if identity:
        deduped[identity] = record

    cache["employees"] = list(deduped.values())
    save_employee_cache(cache)


def get_cached_employee_record(employee_id):
    employee_id = (employee_id or "").strip()
    if not employee_id:
        return None
    cache = load_employee_cache()
    for entry in cache.get("employees") or []:
        key_values = {
            str(entry.get("name") or ""),
            str(entry.get("employee") or ""),
            str(entry.get("employee_name") or ""),
        }
        if employee_id in key_values:
            return entry
    return None


def sync_employee_cache_from_erpnext():
    page_size = 50
    start = 0
    all_rows = []

    while True:
        try:
            resp = requests.get(
                f"{erpnext_url}/api/resource/Employee",
                headers=erpnext_headers(),
                params={
                    "fields": '["name","employee","employee_name"]',
                    "limit_start": start,
                    "limit_page_length": page_size,
                },
                timeout=15,
            )
            ensure_success(resp)
            rows = resp.json().get("data", []) or []
            if not rows:
                break

            for row in rows:
                update_employee_cache(row)
                all_rows.append(row)

            if len(rows) < page_size:
                break
            start += page_size
        except (requests.RequestException, ERPNextAPIError):
            break

    return all_rows


def load_local_state_cache():
    return load_json_file(STATE_CACHE_FILE, {})


def save_local_state_cache(cache):
    save_json_file(STATE_CACHE_FILE, cache)


def set_local_state(employee_id, state, detail):
    employee_id = (employee_id or "").strip()
    if not employee_id:
        return
    cache = load_local_state_cache()
    cache[employee_id] = {
        "state": state or "Unknown",
        "detail": detail or "",
        "last_updated_at": datetime.utcnow().isoformat() + "Z",
    }
    save_local_state_cache(cache)


def get_local_state(employee_id):
    employee_id = (employee_id or "").strip()
    cache = load_local_state_cache()
    return cache.get(employee_id)


def load_local_manufacturing_state_cache():
    return load_json_file(MANUFACTURING_STATE_CACHE_FILE, {})


def save_local_manufacturing_state_cache(cache):
    save_json_file(MANUFACTURING_STATE_CACHE_FILE, cache)


def set_local_manufacturing_state(
    employee_id,
    job_card_name,
    start_time=None,
    work_order_name="",
    operation="",
    status="Work In Progress",
    for_quantity=0,
):
    employee_id = resolve_employee_id(employee_id)
    job_card_name = (job_card_name or "").strip()
    if not employee_id or not job_card_name:
        return

    cache = load_local_manufacturing_state_cache()
    cache[employee_id] = {
        "job_card_name": job_card_name,
        "start_time": (start_time or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")).strip(),
        "work_order_name": (work_order_name or "").strip(),
        "operation": (operation or "").strip(),
        "status": (status or "Work In Progress").strip(),
        "for_quantity": for_quantity or 0,
        "last_updated_at": datetime.utcnow().isoformat() + "Z",
    }
    save_local_manufacturing_state_cache(cache)


def get_local_manufacturing_state(employee_id):
    employee_id = resolve_employee_id(employee_id)
    if not employee_id:
        return None
    cache = load_local_manufacturing_state_cache()
    return cache.get(employee_id)


def clear_local_manufacturing_state(employee_id):
    employee_id = resolve_employee_id(employee_id)
    if not employee_id:
        return
    cache = load_local_manufacturing_state_cache()
    if employee_id in cache:
        cache.pop(employee_id, None)
        save_local_manufacturing_state_cache(cache)


def load_pending_actions():
    queue = load_json_file(PENDING_ACTIONS_FILE, [])
    if not isinstance(queue, list):
        return []
    return queue


def save_pending_actions(queue):
    save_json_file(PENDING_ACTIONS_FILE, queue)


def normalize_job_card_row(item):
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or "").strip()
    if not name:
        return None
    return {
        "name": name,
        "work_order": str(item.get("work_order") or "").strip(),
        "operation": str(item.get("operation") or "").strip(),
        "status": str(item.get("status") or "").strip(),
        "custom_assigned_employee": str(item.get("custom_assigned_employee") or "").strip(),
        "for_quantity": item.get("for_quantity") or 0,
        "creation": str(item.get("creation") or item.get("modified") or "").strip(),
        "modified": str(item.get("modified") or item.get("creation") or "").strip(),
    }


def normalize_work_order_row(item):
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or "").strip()
    if not name:
        return None
    return {
        "name": name,
        "status": str(item.get("status") or "").strip(),
        "production_item": str(item.get("production_item") or "").strip(),
        "qty": item.get("qty") or 0,
        "creation": str(item.get("creation") or item.get("modified") or "").strip(),
        "modified": str(item.get("modified") or item.get("creation") or "").strip(),
    }


def normalize_work_order_detail(item):
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or "").strip()
    if not name:
        return None
    normalized = {
        "name": name,
        "status": str(item.get("status") or "").strip(),
        "production_item": str(item.get("production_item") or "").strip(),
        "qty": item.get("qty") or 0,
        "workstation": str(item.get("workstation") or "").strip(),
        "custom_assigned_employee": str(item.get("custom_assigned_employee") or "").strip(),
        "required_items": item.get("required_items") or [],
    }
    if not isinstance(normalized["required_items"], list):
        normalized["required_items"] = []
    return normalized


def merge_named_records(existing_records, incoming_records, normalizer):
    merged = {}
    for entry in existing_records or []:
        normalized = normalizer(entry)
        if not normalized:
            continue
        name = str(normalized.get("name") or "").strip()
        if not name:
            continue
        merged[name] = normalized

    for entry in incoming_records or []:
        normalized = normalizer(entry)
        if not normalized:
            continue
        name = str(normalized.get("name") or "").strip()
        if not name:
            continue
        merged[name] = normalized

    return list(merged.values())


def load_manufacturing_cache():
    cache = load_json_file(
        MANUFACTURING_CACHE_FILE,
        {"job_cards": [], "work_orders": [], "work_order_details": {}, "work_order_job_cards": {}},
    )
    if not isinstance(cache, dict):
        return {"job_cards": [], "work_orders": [], "work_order_details": {}, "work_order_job_cards": {}}

    job_cards = cache.get("job_cards") or []
    work_orders = cache.get("work_orders") or []
    work_order_details = cache.get("work_order_details") or {}
    work_order_job_cards = cache.get("work_order_job_cards") or {}

    if not isinstance(job_cards, list):
        job_cards = []
    if not isinstance(work_orders, list):
        work_orders = []
    if not isinstance(work_order_details, dict):
        work_order_details = {}
    if not isinstance(work_order_job_cards, dict):
        work_order_job_cards = {}

    job_cards = dedupe_latest_job_card_snapshots(prune_manufacturing_entries(job_cards))
    work_orders = dedupe_latest_work_order_snapshots(prune_manufacturing_entries(work_orders))
    return {
        "job_cards": job_cards,
        "work_orders": work_orders,
        "work_order_details": work_order_details,
        "work_order_job_cards": work_order_job_cards,
    }


def is_synthetic_job_card_name(job_card_name):
    token = str(job_card_name or "").strip().upper()
    return "DEMO" in token or "TEST" in token


def save_manufacturing_cache(cache):
    cache = cache or {"job_cards": [], "work_orders": [], "work_order_details": {}, "work_order_job_cards": {}}
    cache["job_cards"] = dedupe_latest_job_card_snapshots(
        prune_manufacturing_entries(cache.get("job_cards") or [])
    )
    cache["job_cards"] = [
        entry for entry in (cache.get("job_cards") or [])
        if not any(is_synthetic_job_card_name(str(candidate.get("name") or "").strip()) for candidate in (entry.get("data") or []))
    ]
    cache["work_orders"] = dedupe_latest_work_order_snapshots(prune_manufacturing_entries(cache.get("work_orders") or []))
    cache["work_order_details"] = cache.get("work_order_details") or {}
    cache["work_order_job_cards"] = cache.get("work_order_job_cards") or {}
    save_json_file(MANUFACTURING_CACHE_FILE, cache)


def _parse_record_timestamp(value):
    text = str(value or "").strip()
    if not text:
        return 0.0
    normalized = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.timestamp()
    except Exception:
        return 0.0


def _extract_numeric_suffix(name):
    text = str(name or "").strip()
    match = re.search(r'(\d+)$', text)
    if not match:
        return -1
    return int(match.group(1))


def _sort_display_key(item):
    timestamp = _parse_record_timestamp((item or {}).get("creation") or (item or {}).get("modified"))
    name = str((item or {}).get("name") or "")
    numeric_suffix = _extract_numeric_suffix(name)
    return (timestamp, numeric_suffix, name)


def sort_job_cards_for_display(rows):
    if not isinstance(rows, list):
        return []
    return sorted(rows, key=_sort_display_key, reverse=True)


def sort_work_orders_for_display(rows):
    if not isinstance(rows, list):
        return []
    return sorted(rows, key=_sort_display_key, reverse=True)


def dedupe_latest_job_card_snapshots(entries):
    latest_by_employee = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        employee_id = str(entry.get("employee_id") or "").strip()
        if not employee_id:
            continue
        current = latest_by_employee.get(employee_id)
        if current is None or str(entry.get("saved_at") or "") >= str(current.get("saved_at") or ""):
            latest_by_employee[employee_id] = entry
    return list(latest_by_employee.values())


def dedupe_latest_work_order_snapshots(entries):
    latest = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if latest is None or str(entry.get("saved_at") or "") >= str(latest.get("saved_at") or ""):
            latest = entry
    return [latest] if latest else []


def prune_manufacturing_entries(entries):
    if not isinstance(entries, list):
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    pruned = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        timestamp = str(entry.get("saved_at") or entry.get("created_at") or entry.get("updated_at") or "")
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        if parsed >= cutoff:
            pruned.append(entry)
    return pruned


def get_pending_manufacturing_job_card_names_for_employee(employee_id):
    employee_id = resolve_employee_id(employee_id)
    if not employee_id:
        return set()

    queue = load_pending_manufacturing_actions()
    pending_names = set()
    for item in queue:
        if not isinstance(item, dict):
            continue
        if str(item.get("employee_id") or "").strip() != employee_id:
            continue
        job_card_name = str(item.get("job_card_name") or "").strip()
        if job_card_name:
            pending_names.add(job_card_name)
    return pending_names


def cache_remote_manufacturing_snapshot(employee_id, job_cards=None, work_orders=None):
    employee_id = (employee_id or "").strip()
    cache = load_manufacturing_cache()
    timestamp = datetime.utcnow().isoformat() + "Z"

    if employee_id:
        employee_entries = [
            entry for entry in cache.get("job_cards") or [] if str(entry.get("employee_id") or "").strip() == employee_id
        ]
        existing_job_cards = []
        if employee_entries:
            existing_job_cards = employee_entries[-1].get("data") or []

        incoming_job_cards = job_cards if isinstance(job_cards, list) else []
        pending_job_card_names = get_pending_manufacturing_job_card_names_for_employee(employee_id)

        merged_job_cards = merge_named_records(
            [],
            incoming_job_cards,
            normalize_job_card_row,
        )

        if incoming_job_cards:
            live_job_card_names = {str(card.get("name") or "").strip() for card in incoming_job_cards if isinstance(card, dict)}
            for candidate in existing_job_cards:
                normalized_candidate = normalize_job_card_row(candidate)
                if not normalized_candidate:
                    continue
                candidate_name = str(normalized_candidate.get("name") or "").strip()
                if not candidate_name:
                    continue
                if candidate_name in live_job_card_names:
                    continue
                if candidate_name in pending_job_card_names:
                    merged_job_cards.append(normalized_candidate)

        cache["job_cards"] = [
            entry for entry in cache.get("job_cards") or [] if str(entry.get("employee_id") or "").strip() != employee_id
        ]
        cache["job_cards"].append(
            {
                "employee_id": employee_id,
                "saved_at": timestamp,
                "data": merge_named_records([], merged_job_cards, normalize_job_card_row),
            }
        )

    existing_work_orders = load_local_work_orders()
    incoming_work_orders = work_orders if isinstance(work_orders, list) else []
    if not incoming_work_orders and existing_work_orders:
        incoming_work_orders = existing_work_orders

    merged_work_orders = merge_named_records(
        [],
        incoming_work_orders,
        normalize_work_order_row,
    )

    cache["work_orders"] = [
        {
            "saved_at": timestamp,
            "data": merged_work_orders,
        }
    ]
    save_manufacturing_cache(cache)


def repair_local_job_card_record(candidate):
    if not isinstance(candidate, dict):
        return None

    job_card_name = str(candidate.get("name") or "").strip()
    if is_synthetic_job_card_name(job_card_name):
        return None

    repaired = dict(candidate)
    if not str(repaired.get("work_order") or "").strip():
        repaired["work_order"] = find_local_work_order_name_for_job_card(job_card_name)
    if not str(repaired.get("operation") or "").strip():
        repaired["operation"] = find_local_operation_for_job_card(job_card_name)
    return repaired


def load_local_job_cards(employee_id):
    employee_id = (employee_id or "").strip()
    cache = load_manufacturing_cache()
    candidates = []
    for entry in cache.get("job_cards") or []:
        if entry.get("employee_id") == employee_id:
            candidates.append(entry)
    if not candidates:
        return []
    candidates.sort(key=lambda item: item.get("saved_at") or "", reverse=True)
    data = candidates[0].get("data") or []
    cleaned = []
    for item in data:
        repaired = repair_local_job_card_record(item)
        if repaired is not None:
            cleaned.append(repaired)
    return sort_job_cards_for_display(cleaned)


def load_local_work_orders():
    cache = load_manufacturing_cache()
    candidates = cache.get("work_orders") or []
    if not candidates:
        return []
    candidates.sort(key=lambda item: item.get("saved_at") or "", reverse=True)
    return sort_work_orders_for_display(candidates[0].get("data") or [])


def load_local_work_order(work_order_name):
    work_order_name = (work_order_name or "").strip()
    if not work_order_name:
        return None
    cache = load_manufacturing_cache()
    details = (cache.get("work_order_details") or {}).get(work_order_name)
    if isinstance(details, dict):
        return details

    for entry in (cache.get("work_orders") or []):
        if not isinstance(entry, dict):
            continue
        for item in entry.get("data") or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("name") or "").strip() == work_order_name:
                return {
                    "name": item.get("name") or work_order_name,
                    "status": item.get("status") or "",
                    "production_item": item.get("production_item") or "",
                    "qty": item.get("qty") or 0,
                    "required_items": [],
                    "custom_assigned_employee": "",
                    "workstation": "",
                }
    return {
        "name": work_order_name,
        "status": "Offline",
        "production_item": "",
        "qty": 0,
        "required_items": [],
        "custom_assigned_employee": "",
        "workstation": "",
    }


def load_local_work_order_job_cards(work_order_name):
    work_order_name = (work_order_name or "").strip()
    if not work_order_name:
        return []
    cache = load_manufacturing_cache()
    candidates = (cache.get("work_order_job_cards") or {}).get(work_order_name) or []
    if not isinstance(candidates, list):
        return []
    return candidates


def load_local_job_card(job_card_name):
    job_card_name = (job_card_name or "").strip()
    if not job_card_name:
        return None
    cache = load_manufacturing_cache()
    for entry in (cache.get("job_cards") or []):
        if not isinstance(entry, dict):
            continue
        for candidate in (entry.get("data") or []):
            if not isinstance(candidate, dict):
                continue
            if str(candidate.get("name") or "").strip() == job_card_name:
                return repair_local_job_card_record(candidate)
    return None


def lookup_clean_job_card_record(job_card_name, employee_id=""):
    job_card_name = (job_card_name or "").strip()
    employee_id = resolve_employee_id(employee_id)
    if not job_card_name:
        return None

    live_candidate = {}
    try:
        live_candidate = get_job_card(job_card_name) or {}
    except (requests.RequestException, ERPNextAPIError):
        live_candidate = {}

    local_candidate = load_local_job_card(job_card_name) or {}
    if not isinstance(live_candidate, dict):
        live_candidate = {}
    if not isinstance(local_candidate, dict):
        local_candidate = {}

    resolved = {
        "name": job_card_name,
        "work_order": str((live_candidate.get("work_order") or local_candidate.get("work_order") or find_local_work_order_name_for_job_card(job_card_name) or "")).strip(),
        "operation": str((live_candidate.get("operation") or local_candidate.get("operation") or find_local_operation_for_job_card(job_card_name) or "")).strip(),
        "status": str((live_candidate.get("status") or local_candidate.get("status") or "Work In Progress")).strip(),
        "custom_assigned_employee": str((live_candidate.get("custom_assigned_employee") or local_candidate.get("custom_assigned_employee") or employee_id or "")).strip(),
        "for_quantity": (live_candidate.get("for_quantity") if live_candidate.get("for_quantity") is not None else local_candidate.get("for_quantity") or 0),
    }

    return normalize_job_card_row(resolved)


def upsert_local_job_card_snapshot(employee_id, job_card_name, work_order_name="", operation="", status="Work In Progress", for_quantity=None):
    employee_id = resolve_employee_id(employee_id)
    job_card_name = (job_card_name or "").strip()
    if not employee_id or not job_card_name:
        return
    if is_synthetic_job_card_name(job_card_name):
        return

    existing_local_job_card = load_local_job_card(job_card_name) or {}
    resolved_operation = (operation or "").strip() or str(existing_local_job_card.get("operation") or "").strip()
    if not resolved_operation:
        resolved_operation = find_local_operation_for_job_card(job_card_name)

    resolved_work_order = (work_order_name or "").strip() or str(existing_local_job_card.get("work_order") or "").strip()
    if not resolved_work_order:
        resolved_work_order = find_local_work_order_name_for_job_card(job_card_name)

    resolved_for_quantity = for_quantity if for_quantity is not None else existing_local_job_card.get("for_quantity") or 0

    cache = load_manufacturing_cache()
    timestamp = datetime.utcnow().isoformat() + "Z"
    normalized_snapshot = normalize_job_card_row(
        {
            "name": job_card_name,
            "work_order": resolved_work_order,
            "operation": resolved_operation,
            "status": (status or "Work In Progress").strip(),
            "custom_assigned_employee": employee_id,
            "for_quantity": resolved_for_quantity,
        }
    )
    if not normalized_snapshot:
        return

    employee_entries = [
        entry for entry in (cache.get("job_cards") or [])
        if str(entry.get("employee_id") or "").strip() == employee_id
    ]
    existing_cards = []
    if employee_entries:
        existing_cards = employee_entries[-1].get("data") or []

    merged_cards = merge_named_records(existing_cards, [normalized_snapshot], normalize_job_card_row)
    cache["job_cards"] = [
        entry for entry in (cache.get("job_cards") or [])
        if str(entry.get("employee_id") or "").strip() != employee_id
    ]
    cache["job_cards"].append(
        {
            "employee_id": employee_id,
            "saved_at": timestamp,
            "data": merged_cards,
        }
    )
    save_manufacturing_cache(cache)


def find_local_work_order_name_for_job_card(job_card_name):
    job_card_name = (job_card_name or "").strip()
    if not job_card_name:
        return ""

    cache = load_manufacturing_cache()
    work_order_job_cards = cache.get("work_order_job_cards") or {}
    if not isinstance(work_order_job_cards, dict):
        return ""

    for work_order_name, rows in work_order_job_cards.items():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("name") or "").strip() == job_card_name:
                return str(work_order_name or "").strip()
    return ""


def find_local_operation_for_job_card(job_card_name):
    job_card_name = (job_card_name or "").strip()
    if not job_card_name:
        return ""

    cache = load_manufacturing_cache()
    work_order_job_cards = cache.get("work_order_job_cards") or {}
    if not isinstance(work_order_job_cards, dict):
        return ""

    for rows in work_order_job_cards.values():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("name") or "").strip() == job_card_name:
                return str(row.get("operation") or "").strip()
    return ""


def cache_remote_work_order_detail(work_order_name, work_order=None, work_order_job_cards=None):
    work_order_name = (work_order_name or "").strip()
    if not work_order_name:
        return

    cache = load_manufacturing_cache()
    detail_cache = cache.get("work_order_details") or {}
    if isinstance(work_order, dict):
        normalized_work_order = normalize_work_order_detail(work_order)
        if normalized_work_order:
            detail_cache[work_order_name] = normalized_work_order
    cache["work_order_details"] = detail_cache

    cards_cache = cache.get("work_order_job_cards") or {}
    if work_order_job_cards is not None:
        normalized_cards = [
            normalize_job_card_row(card)
            for card in (work_order_job_cards if isinstance(work_order_job_cards, list) else [])
            if normalize_job_card_row(card)
        ]
        cards_cache[work_order_name] = normalized_cards
    cache["work_order_job_cards"] = cards_cache
    save_manufacturing_cache(cache)


def load_pending_manufacturing_actions():
    queue = load_json_file(PENDING_MANUFACTURING_ACTIONS_FILE, [])
    if not isinstance(queue, list):
        return []

    deduped = []
    seen = set()
    for item in queue:
        if not isinstance(item, dict):
            continue
        identity = (
            str(item.get("employee_id") or "").strip(),
            str(item.get("action") or "").strip().upper(),
            str(item.get("job_card_name") or "").strip(),
        )
        if identity in seen:
            continue
        seen.add(identity)
        deduped.append(item)

    if len(deduped) != len(queue):
        save_pending_manufacturing_actions(deduped)
    return deduped


def save_pending_manufacturing_actions(queue):
    save_json_file(PENDING_MANUFACTURING_ACTIONS_FILE, queue)


def remove_pending_manufacturing_action(employee_id, action, job_card_name="", work_order_name=""):
    employee_id = resolve_employee_id(employee_id)
    action = (action or "").strip().upper()
    if not employee_id or not action:
        return []

    queue = load_pending_manufacturing_actions()
    remaining = []
    removed = False
    target_job_card = (job_card_name or "").strip()

    for item in queue:
        if not isinstance(item, dict):
            continue

        item_employee = str(item.get("employee_id") or "").strip()
        item_action = str(item.get("action") or "").strip().upper()
        item_job_card = str(item.get("job_card_name") or "").strip()

        matches = item_employee == employee_id and item_action == action and item_job_card == target_job_card

        if matches:
            removed = True
            continue
        remaining.append(item)

    if removed:
        save_pending_manufacturing_actions(remaining)
    return remaining


def enqueue_pending_manufacturing_action(employee_id, action, job_card_name="", work_order_name="", operation="", payload=None):
    employee_id = resolve_employee_id(employee_id)
    action = (action or "").strip().upper()
    if not employee_id or not action:
        return []

    queue = load_pending_manufacturing_actions()
    item = {
        "employee_id": employee_id,
        "action": action,
        "job_card_name": (job_card_name or "").strip(),
        "work_order_name": (work_order_name or "").strip(),
        "operation": (operation or "").strip(),
        "payload": payload or {},
        "created_at": datetime.utcnow().isoformat() + "Z",
        "updated_at": datetime.utcnow().isoformat() + "Z",
        "status": "pending",
    }
    identity = (
        item["employee_id"],
        item["action"],
        item["job_card_name"],
    )

    if action == "FINISH":
        pending_start = next(
            (
                existing for existing in queue
                if str(existing.get("employee_id") or "").strip() == employee_id
                and str(existing.get("action") or "").strip().upper() == "START"
                and str(existing.get("job_card_name") or "").strip() == item["job_card_name"]
            ),
            None,
        )
        if pending_start:
            item["payload"]["_unsynced_start_time"] = (pending_start.get("payload") or {}).get("start_time")
            queue = remove_pending_manufacturing_action(employee_id, "START", job_card_name=item["job_card_name"])
        upsert_local_job_card_snapshot(
            employee_id,
            item["job_card_name"],
            work_order_name=item["work_order_name"],
            status="Completed",
            for_quantity=(item["payload"] or {}).get("for_quantity"),
        )

    updated = False
    for existing in queue:
        existing_identity = (
            str(existing.get("employee_id") or "").strip(),
            str(existing.get("action") or "").strip().upper(),
            str(existing.get("job_card_name") or "").strip(),
        )
        if existing_identity != identity:
            continue

        existing["payload"] = item["payload"]
        existing["work_order_name"] = item["work_order_name"] or existing.get("work_order_name") or ""
        existing["operation"] = item.get("operation") or existing.get("operation") or ""
        existing["updated_at"] = item["updated_at"]
        existing["status"] = "pending"
        updated = True
        break

    if not updated:
        queue.append(item)

    if action == "START":
        upsert_local_job_card_snapshot(
            employee_id,
            item["job_card_name"],
            work_order_name=item.get("work_order_name") or "",
            operation=item.get("operation") or "",
            status="Work In Progress",
            for_quantity=(item["payload"] or {}).get("for_quantity"),
        )
        set_local_manufacturing_state(
            employee_id,
            item["job_card_name"],
            start_time=(item.get("payload") or {}).get("start_time") or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            work_order_name=item.get("work_order_name") or "",
            operation=item.get("operation") or "",
            status="Work In Progress",
            for_quantity=(item["payload"] or {}).get("for_quantity") or 0,
        )
    elif action == "FINISH":
        set_local_manufacturing_state(
            employee_id,
            item["job_card_name"],
            start_time=(item.get("payload") or {}).get("end_time") or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            work_order_name=item.get("work_order_name") or "",
            operation=item.get("operation") or "",
            status="Completed",
            for_quantity=(item["payload"] or {}).get("for_quantity") or 0,
        )

    save_pending_manufacturing_actions(queue)
    return queue


def _apply_pending_manufacturing_start(item):
    employee_id = item.get("employee_id") or ""
    job_card_name = item.get("job_card_name") or ""
    payload = item.get("payload") or {}

    job_card = get_job_card(job_card_name)
    status = str(job_card.get("status") or "").strip().lower()
    if status in {"completed", "cancelled", "closed", "submitted"}:
        return

    ensure_job_card_assignment(job_card_name, employee_id)
    start_time = payload.get("start_time") or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    call_update_job_card(
        job_card_name,
        "start_timer",
        start_time=start_time,
        employees=json.dumps([{"employee": employee_id}]),
    )


def _apply_pending_manufacturing_finish(item):
    employee_id = item.get("employee_id") or ""
    job_card_name = item.get("job_card_name") or ""
    payload = item.get("payload") or {}

    job_card = get_job_card(job_card_name)
    status = str(job_card.get("status") or "").strip().lower()
    if status in {"completed", "cancelled", "closed", "submitted"}:
        return

    ensure_job_card_assignment(job_card_name, employee_id)

    if payload.get("_unsynced_start_time"):
        call_update_job_card(
            job_card_name,
            "start_timer",
            start_time=payload.get("_unsynced_start_time"),
            employees=json.dumps([{"employee": employee_id}]),
        )
        payload.pop("_unsynced_start_time", None)

    call_update_job_card(
        job_card_name,
        "complete_job_card",
        **payload,
    )
    upsert_local_job_card_snapshot(
        employee_id,
        job_card_name,
        work_order_name=str(item.get("work_order_name") or "").strip(),
        operation=str(item.get("operation") or "").strip(),
        status="Completed",
        for_quantity=(payload.get("for_quantity") or 0),
    )
    set_local_manufacturing_state(
        employee_id,
        job_card_name,
        start_time=str(payload.get("end_time") or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")).strip(),
        work_order_name=str(item.get("work_order_name") or "").strip(),
        operation=str(item.get("operation") or "").strip(),
        status="Completed",
        for_quantity=(payload.get("for_quantity") or 0),
    )


def _pending_manufacturing_sync_key(item):
    if not isinstance(item, dict):
        return ("", "", "", "")

    action = str(item.get("action") or "").strip().upper()
    payload = item.get("payload") or {}
    event_time = ""
    if action == "START":
        event_time = str(payload.get("start_time") or item.get("updated_at") or item.get("created_at") or "")
    elif action == "FINISH":
        event_time = str(payload.get("end_time") or item.get("updated_at") or item.get("created_at") or "")
    else:
        event_time = str(item.get("updated_at") or item.get("created_at") or "")

    action_order = 0 if action == "START" else 1 if action == "FINISH" else 2
    return (event_time, action_order, str(item.get("job_card_name") or ""), str(item.get("work_order_name") or ""))


def flush_pending_manufacturing_actions():
    queue = load_pending_manufacturing_actions()
    if not queue:
        return []

    queue = sorted(queue, key=_pending_manufacturing_sync_key)
    remaining = list(queue)
    for item in queue:
        action = str(item.get("action") or "").strip().upper()
        try:
            if action == "START":
                _apply_pending_manufacturing_start(item)
            elif action == "FINISH":
                _apply_pending_manufacturing_finish(item)
            else:
                raise ERPNextAPIError(f"Unsupported pending manufacturing action: {action}")
            item["status"] = "synced"
            item.pop("last_error", None)
            item["updated_at"] = datetime.utcnow().isoformat() + "Z"
            remaining.remove(item)
        except Exception as exc:
            item["status"] = "pending"
            item["last_error"] = f"{type(exc).__name__}: {exc}"
            item["updated_at"] = datetime.utcnow().isoformat() + "Z"

        save_pending_manufacturing_actions(remaining)

    return remaining


def try_flush_pending_manufacturing_actions():
    try:
        return flush_pending_manufacturing_actions()
    except Exception as exc:
        print(f"[try_flush_pending_manufacturing_actions] unexpected failure: {type(exc).__name__}: {exc}")
        return load_pending_manufacturing_actions()


def enqueue_pending_action(employee_id, action):
    employee_id = resolve_employee_id(employee_id)
    action = (action or "").strip().upper()
    if not employee_id or not action:
        return []
    queue = load_pending_actions()
    queue.append(
        {
            "employee_id": employee_id,
            "action": action,
            "created_at": datetime.utcnow().isoformat() + "Z",
            "device_id": kiosk_id,
            "status": "pending",
        }
    )
    save_pending_actions(queue)
    return queue


def flush_pending_actions():
    queue = load_pending_actions()
    if not queue:
        return []

    remaining = []
    for item in queue:
        employee_id = item.get("employee_id") or ""
        action = (item.get("action") or "").strip().upper()
        try:
            _post_employee_checkin_to_erpnext(employee_id, action)
        except (requests.RequestException, ERPNextAPIError):
            remaining.append(item)

    if remaining:
        save_pending_actions(remaining)
    else:
        save_pending_actions([])
    return remaining


def render_page(request: Request, **context):
    base_context = {
        "result": None,
        "employee_id": "",
        "employee_name": "",
        "work_order_name": "",
        "job_cards": [],
        "work_orders": [],
        "work_order": None,
        "work_order_items": [],
        "work_order_job_cards": [],
        "kiosk_id": kiosk_id,
    }
    base_context.update(context)
    return templates.TemplateResponse(request, "page.html", base_context)


@app.get("/jobCard/running", response_class=HTMLResponse)
def running_job_card_page(request: Request, job_card_name: str, employee_id: str):
    job_card_name = job_card_name.strip()
    employee_id = employee_id.strip()

    running = None
    job_card = None
    work_order = None
    work_order_items = []
    resume_mode = False

    try_flush_pending_manufacturing_actions()

    try:
        local_state = get_local_manufacturing_state(employee_id) or {}
        local_state_job = str(local_state.get("job_card_name") or "").strip()
        local_state_status = str(local_state.get("status") or "").strip().lower()
        if local_state_job == job_card_name and local_state_status in {"work in progress", "in progress", "started", "running"}:
            resume_mode = True

        running = get_running_session(job_card_name, employee_id)
        job_card = lookup_clean_job_card_record(job_card_name, employee_id=employee_id) or {}
        work_order_name = str((job_card or {}).get("work_order") or "").strip()
        if not work_order_name:
            work_order_name = find_local_work_order_name_for_job_card(job_card_name)
        work_order = get_work_order(work_order_name) if work_order_name else None
        work_order_items = (work_order or {}).get("required_items", []) or []

        if not work_order_items and work_order_name:
            cached_work_order = load_local_work_order(work_order_name)
            cached_items = (cached_work_order or {}).get("required_items", []) or []
            if cached_items:
                work_order_items = cached_items
                work_order = {
                    **(work_order or {}),
                    **(cached_work_order or {}),
                }

    except (requests.RequestException, ERPNextAPIError):
        resume_mode = True
        local_running = get_local_running_timer(job_card_name, employee_id)
        cached_job_card = load_local_job_card(job_card_name) or {}
        work_order_name = str((cached_job_card or {}).get("work_order") or "").strip()
        if not work_order_name:
            work_order_name = find_local_work_order_name_for_job_card(job_card_name)
        cached_work_order = load_local_work_order(work_order_name)
        cached_work_order_items = (cached_work_order or {}).get("required_items", []) or []
        running = local_running or {"from_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        job_card = cached_job_card or {"name": job_card_name, "work_order": work_order_name}
        work_order = cached_work_order
        work_order_items = cached_work_order_items

    if not running:
        return render_page(
            request,
            result=f"No running timer found for Job Card {job_card_name} and employee {employee_id}.",
            employee_id=employee_id,
        )

    return templates.TemplateResponse(
        request,
        "running.html",
        {
            "request": request,
            "job_card_name": job_card_name,
            "employee_id": employee_id,
            "start_time": running.get("from_time"),
            "job_card": job_card,
            "work_order": work_order,
            "work_order_items": work_order_items,
            "resume_mode": resume_mode,
        },
    )


@app.get("/jobCard/finished", response_class=HTMLResponse)
def finished_job_card_page(
    request: Request,
    job_card_name: str = "",
    employee_id: str = "",
    completed_qty: str = "",
    pending_qty: str = "",
    process_loss_qty: str = "",
    remarks: str = "",
    end_time: str = "",
):
    return templates.TemplateResponse(
        request,
        "finished.html",
        {
            "request": request,
            "job_card_name": job_card_name,
            "employee_id": employee_id,
            "completed_qty": completed_qty,
            "pending_qty": pending_qty,
            "process_loss_qty": process_loss_qty,
            "remarks": remarks,
            "end_time": end_time,
        },
    )


@app.get("/", response_class=HTMLResponse)
def home(request: Request, error: str = "", employee_id: str = ""):
    return templates.TemplateResponse(
        request,
        "login.html",
        {
            "request": request,
            "result": error or None,
            "employee_id": employee_id,
            "kiosk_id": kiosk_id,
        },
    )


@app.post("/logout", response_class=RedirectResponse)
def logout_employee(request: Request):
    response = RedirectResponse(url="/", status_code=303)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return response


@app.post("/login", response_class=RedirectResponse)
def login_employee(request: Request, employee_id: str = Form("")):
    employee_id = employee_id.strip() if employee_id else ""

    if not employee_id:
        return RedirectResponse(url=f"/?error={urlencode({'': 'Please enter your employee ID.'})[1:]}&employee_id={employee_id}", status_code=303)

    try:
        resolved_employee_id = resolve_employee_id(employee_id)
        data = get_employee(resolved_employee_id)
        employee_name = data.get("employee_name") or data.get("name") or employee_id
    except (requests.RequestException, ERPNextAPIError):
        cached = get_cached_employee_record(employee_id) or get_cached_employee_record(resolve_employee_id(employee_id))
        if cached:
            resolved_employee_id = cached.get("name") or cached.get("employee") or employee_id
            employee_name = cached.get("employee_name") or cached.get("name") or employee_id
        else:
            cached_employees = load_employee_cache().get("employees") or []
            if cached_employees:
                return RedirectResponse(
                    url=f"/?error={urlencode({'': 'Employee ID was not found. Please check the ID and try again.'})[1:]}&employee_id={employee_id}",
                    status_code=303,
                )
            return RedirectResponse(
                url=f"/?error={urlencode({'': 'ERPNext is unavailable right now. Please try again in a moment.'})[1:]}&employee_id={employee_id}",
                status_code=303,
            )

    if not resolved_employee_id:
        return RedirectResponse(
            url=f"/?error={urlencode({'': 'Employee ID was not found. Please check the ID and try again.'})[1:]}&employee_id={employee_id}",
            status_code=303,
        )

    response = RedirectResponse(url=f"/employee/dashboard?employee_id={resolved_employee_id}&employee_name={urlencode({'': employee_name})[1:]}", status_code=303)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=resolved_employee_id,
        path="/",
        httponly=True,
        samesite="lax",
        max_age=3600,
    )
    return response


@app.get("/employee/dashboard", response_class=HTMLResponse)
def employee_dashboard(request: Request, employee_id: str = "", employee_name: str = ""):
    employee_id = (employee_id or request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    employee_id = resolve_employee_id(employee_id)
    session_employee_id = request.cookies.get(SESSION_COOKIE_NAME)
    if not employee_id or not session_employee_id or session_employee_id != employee_id:
        return RedirectResponse(url="/", status_code=303)

    try_flush_pending_manufacturing_actions()

    try:
        resolved_name = employee_name.strip() or get_employee_name(employee_id)
    except (requests.RequestException, ERPNextAPIError):
        cached = get_cached_employee_record(employee_id)
        resolved_name = cached.get("employee_name") or cached.get("name") or employee_id if cached else employee_id

    response = templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "request": request,
            "result": f"Welcome, {resolved_name}!",
            "employee_id": employee_id,
            "employee_name": resolved_name,
            "kiosk_id": kiosk_id,
        },
    )
    return no_store_response(response)


@app.get("/employee/manufacturing", response_class=HTMLResponse)
def employee_manufacturing(request: Request, employee_id: str = ""):
    employee_id = (employee_id or request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    employee_id = resolve_employee_id(employee_id)
    session_employee_id = request.cookies.get(SESSION_COOKIE_NAME)
    if not employee_id or not session_employee_id or session_employee_id != employee_id:
        return RedirectResponse(url="/", status_code=303)

    try_flush_pending_manufacturing_actions()

    try:
        employee_name = get_employee_name(employee_id)
        live_job_cards = fetch_job_cards(employee_id)
        live_work_orders = fetch_all_work_orders()
        cache_remote_manufacturing_snapshot(employee_id, job_cards=live_job_cards, work_orders=live_work_orders)

        cached_job_cards = load_local_job_cards(employee_id)
        cached_work_orders = load_local_work_orders()
        job_cards = sort_job_cards_for_display(merge_named_records(cached_job_cards, live_job_cards, normalize_job_card_row))
        work_orders = sort_work_orders_for_display(merge_named_records(cached_work_orders, live_work_orders, normalize_work_order_row))

        for work_order in live_work_orders:
            work_order_name = str(work_order.get("name") or "").strip()
            if not work_order_name:
                continue
            try:
                detail = get_work_order(work_order_name)
                card_rows = fetch_work_order_job_cards(work_order_name)
                cache_remote_work_order_detail(work_order_name, work_order=detail, work_order_job_cards=card_rows)
            except (requests.RequestException, ERPNextAPIError):
                continue

        result = f"Welcome, {employee_name}!"
    except (requests.RequestException, ERPNextAPIError):
        cached = get_cached_employee_record(employee_id)
        employee_name = cached.get("employee_name") or cached.get("name") or employee_id if cached else employee_id
        job_cards = load_local_job_cards(employee_id)
        work_orders = load_local_work_orders()
        result = (
            "ERPNext is unavailable right now. The kiosk is showing the latest offline manufacturing snapshot from the last 2 days."
        )

    response = render_page(
        request,
        result=result,
        employee_id=employee_id,
        employee_name=employee_name,
        job_cards=job_cards,
        work_orders=work_orders,
    )
    return no_store_response(response)


@app.get("/employee/checkin", response_class=HTMLResponse)
def employee_checkin_page(request: Request, employee_id: str = "", result: str = ""):
    employee_id = (employee_id or request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    employee_id = resolve_employee_id(employee_id)
    session_employee_id = request.cookies.get(SESSION_COOKIE_NAME)
    if not employee_id or not session_employee_id or session_employee_id != employee_id:
        return RedirectResponse(url="/", status_code=303)

    try:
        employee_name = get_employee_name(employee_id)
        state = get_employee_current_state(employee_id)
        history = fetch_employee_checkins(employee_id, limit=50, raise_on_error=True)
    except (requests.RequestException, ERPNextAPIError):
        cached = get_cached_employee_record(employee_id)
        employee_name = cached.get("employee_name") or cached.get("name") or employee_id if cached else employee_id
        state = get_local_state(employee_id) or {"state": "Unknown", "detail": "ERPNext is unavailable. Queued actions will retry when online."}
        history = []

    response = templates.TemplateResponse(
        request,
        "employee_checkin.html",
        {
            "request": request,
            "employee_id": employee_id,
            "employee_name": employee_name,
            "result": result,
            "current_state": state.get("state"),
            "current_detail": state.get("detail"),
            "history": history,
            "kiosk_id": kiosk_id,
        },
    )
    return no_store_response(response)


@app.get("/api/job_cards", response_class=JSONResponse)
def api_job_cards(employee_id: str = ""):
    employee_id = resolve_employee_id(employee_id)
    if not employee_id:
        return JSONResponse({"error": "employee_id required"}, status_code=400)
    try:
        live_job_cards = fetch_job_cards(employee_id)
        cache_remote_manufacturing_snapshot(employee_id, job_cards=live_job_cards, work_orders=load_local_work_orders())
        cached_job_cards = load_local_job_cards(employee_id)
        job_cards = sort_job_cards_for_display(merge_named_records(cached_job_cards, live_job_cards, normalize_job_card_row))
        return JSONResponse({"job_cards": job_cards})
    except (requests.RequestException, ERPNextAPIError):
        return JSONResponse({"job_cards": load_local_job_cards(employee_id), "offline": True})


@app.get("/api/work_orders", response_class=JSONResponse)
def api_work_orders():
    try:
        live_work_orders = fetch_all_work_orders()
        cache_remote_manufacturing_snapshot("", work_orders=live_work_orders)
        cached_work_orders = load_local_work_orders()
        work_orders = sort_work_orders_for_display(merge_named_records(cached_work_orders, live_work_orders, normalize_work_order_row))
        return JSONResponse({"work_orders": work_orders})
    except (requests.RequestException, ERPNextAPIError):
        return JSONResponse({"work_orders": load_local_work_orders(), "offline": True})


@app.get("/api/job_status", response_class=JSONResponse)
def api_job_status(job_card_name: str = "", employee_id: str = ""):
    job_card_name = job_card_name.strip()
    employee_id = employee_id.strip()
    if not job_card_name or not employee_id:
        return JSONResponse({"error": "job_card_name and employee_id required"}, status_code=400)

    running = None
    try:
        running = get_running_session(job_card_name, employee_id)
    except (requests.RequestException, ERPNextAPIError):
        running = get_local_running_timer(job_card_name, employee_id)

    if not running:
        running = get_local_running_timer(job_card_name, employee_id)

    return JSONResponse({"running": bool(running), "from_time": running.get("from_time") if running else None})


@app.get("/api/checkin_state", response_class=JSONResponse)
def api_checkin_state(employee_id: str = ""):
    employee_id = resolve_employee_id(employee_id)
    if not employee_id:
        return JSONResponse({"error": "employee_id required"}, status_code=400)

    try:
        state = get_employee_current_state(employee_id)
        try:
            flush_pending_actions()
        except (requests.RequestException, ERPNextAPIError):
            pass
        return JSONResponse({"state": state.get("state"), "detail": state.get("detail")})
    except (requests.RequestException, ERPNextAPIError):
        state = get_local_state(employee_id) or {"state": "Unknown", "detail": "ERPNext is unavailable. Queued attendance actions will retry when online."}
        return JSONResponse({"state": state.get("state"), "detail": state.get("detail")}, status_code=503)


@app.get("/api/pending_actions", response_class=JSONResponse)
def api_pending_actions():
    return JSONResponse({"pending_actions": load_pending_actions()})


@app.post("/api/flush_pending_actions", response_class=JSONResponse)
def api_flush_pending_actions():
    remaining = flush_pending_actions()
    return JSONResponse({"remaining": remaining, "success": not remaining})


@app.get("/api/pending_manufacturing_actions", response_class=JSONResponse)
def api_pending_manufacturing_actions():
    return JSONResponse({"pending_actions": load_pending_manufacturing_actions()})


@app.post("/api/flush_pending_manufacturing_actions", response_class=JSONResponse)
def api_flush_pending_manufacturing_actions():
    remaining = flush_pending_manufacturing_actions()
    return JSONResponse({"remaining": remaining, "success": not remaining})


@app.get("/api/checkin_history", response_class=JSONResponse)
def api_checkin_history(employee_id: str = "", limit: int = 20):
    employee_id = resolve_employee_id(employee_id)
    if not employee_id:
        return JSONResponse({"error": "employee_id required"}, status_code=400)
    try:
        history = fetch_employee_checkins(employee_id, limit=limit)
        return JSONResponse({"history": history})
    except (requests.RequestException, ERPNextAPIError):
        return JSONResponse(
            {
                "history": [],
                "error": "ERPNext is unavailable. Queued attendance actions will retry when online.",
            },
            status_code=503,
        )


@app.post("/api/checkin_action", response_class=JSONResponse)
def api_checkin_action(employee_id: str = Form(...), action: str = Form(...)):
    employee_id = resolve_employee_id(employee_id)
    action = (action or "").strip().upper()
    if not employee_id:
        return JSONResponse({"success": False, "message": "employee_id required"}, status_code=400)

    local_state = get_local_state(employee_id) or {}
    try:
        state_info = get_employee_current_state(employee_id)
        state = state_info.get("state")
    except (requests.RequestException, ERPNextAPIError):
        state = local_state.get("state") or "Unknown"

    error = None
    if state == "Checked Out":
        if action != "CHECK IN":
            error = f"Cannot '{action.title()}' while checked out. Allowed: Check In."
    elif state == "Checked In":
        if action == "CHECK IN":
            error = "Already checked in. Use Check Out or Go Break."
        elif action not in ("CHECK OUT", "GO BREAK"):
            error = f"Invalid action '{action.title()}' while checked in. Allowed: Check Out, Go Break."
    elif state == "On Break":
        if action != "FINISH BREAK":
            error = f"Currently on break. Finish Break before performing '{action.title()}'."
    else:
        if action not in ("CHECK IN", "CHECK OUT"):
            error = f"Cannot perform '{action.title()}' in unknown state. Try Check In or Check Out."

    if error:
        return JSONResponse({"success": False, "message": error}, status_code=400)

    try:
        create_employee_checkin(employee_id, action)
        state_name, detail_prefix = get_action_state(action)
        set_local_state(employee_id, state_name, f"{detail_prefix} at {get_erpnext_now_datetime()}")
        return JSONResponse(
            {
                "success": True,
                "message": f"{action.title()} recorded successfully.",
                "state": state_name,
                "detail": f"{detail_prefix} at {get_erpnext_now_datetime()}",
            }
        )
    except (requests.RequestException, ERPNextAPIError):
        queue = enqueue_pending_action(employee_id, action)
        state_name, detail_prefix = get_action_state(action)
        set_local_state(employee_id, state_name, f"{detail_prefix} queued locally and will sync when ERPNext is online.")
        return JSONResponse(
            {
                "success": True,
                "message": f"{action.title()} queued locally and will sync when ERPNext is online.",
                "state": state_name,
                "detail": f"{detail_prefix} queued locally and will sync when ERPNext is online.",
                "queued": len(queue),
            },
            status_code=200,
        )


@app.post("/employee/checkin/action", response_class=HTMLResponse)
def employee_checkin_action(request: Request, employee_id: str = Form(...), action: str = Form(...)):
    employee_id = resolve_employee_id(employee_id)
    action = (action or "").strip().upper()
    if not employee_id:
        return RedirectResponse(url="/", status_code=303)

    state_info = get_employee_current_state(employee_id)
    state = state_info.get("state")

    error = None
    if state == "Checked Out":
        if action != "CHECK IN":
            error = f"Cannot '{action.title()}' while checked out. Allowed: Check In."
    elif state == "Checked In":
        if action == "CHECK IN":
            error = "Already checked in. Use Check Out or Go Break."
        elif action not in ("CHECK OUT", "GO BREAK"):
            error = f"Invalid action '{action.title()}' while checked in. Allowed: Check Out, Go Break."
    elif state == "On Break":
        if action != "FINISH BREAK":
            error = f"Currently on break. Finish Break before performing '{action.title()}'."
    else:
        if action not in ("CHECK IN", "CHECK OUT"):
            error = f"Cannot perform '{action.title()}' in unknown state. Try Check In or Check Out."

    if error:
        return RedirectResponse(
            url=f"/employee/checkin?{urlencode({'employee_id': employee_id, 'result': error})}",
            status_code=303,
        )

    try:
        create_employee_checkin(employee_id, action)
        message = f"{action.title()} recorded successfully."
    except (requests.RequestException, ERPNextAPIError):
        enqueue_pending_action(employee_id, action)
        state_name, detail_prefix = get_action_state(action)
        set_local_state(employee_id, state_name, f"{detail_prefix} queued locally and will sync when ERPNext is online.")
        message = f"{action.title()} queued locally and will sync when ERPNext is online."

    return RedirectResponse(
        url=f"/employee/checkin?{urlencode({'employee_id': employee_id, 'result': message})}",
        status_code=303,
    )


@app.post("/check", response_class=HTMLResponse)
def check_employee(request: Request, employee_id: str = Form(...)):
    employee_id = employee_id.strip()

    try:
        response = requests.get(
            f"{erpnext_url}/api/resource/Employee/{employee_id}",
            headers=erpnext_headers(),
            timeout=10,
        )
        ensure_success(response)
    except (requests.RequestException, ERPNextAPIError) as exc:
        return render_page(request, result=f"Request failed: {exc}", employee_id=employee_id)

    data = response.json().get("data", {})
    result = f"Employee {employee_id} found: {data.get('employee_name', '')}"

    return render_page(request, result=result, employee_id=employee_id)

@app.post("/jobCard", response_class=HTMLResponse)
def get_job_cards_for_employee(request: Request, employee_id: str = Form(...)):
    employee_id = employee_id.strip()

    try:
        job_cards = fetch_job_cards(employee_id)
    except (requests.RequestException, ERPNextAPIError) as exc:
        return render_page(request, result=f"Request failed: {exc}", employee_id=employee_id)

    result = f"Found {len(job_cards)} Job Card(s) for employee {employee_id}"

    return render_page(request, result=result, employee_id=employee_id, job_cards=job_cards)


@app.post("/jobCard/start", response_class=HTMLResponse)
def start_job_card_from_kiosk(
    request: Request,
    job_card_name: str = Form(...),
    employee_id: str = Form(...),
):
    job_card_name = job_card_name.strip()
    employee_id = employee_id.strip()

    if not employee_id:
        return render_page(request, result="Employee ID is required to start the job.")

    local_active_job = get_local_active_job_for_employee(employee_id)
    if local_active_job and local_active_job == job_card_name:
        cached_job_card = load_local_job_card(job_card_name) or {}
        cached_work_order = str((cached_job_card or {}).get("work_order") or "").strip()
        cached_operation = str((cached_job_card or {}).get("operation") or "").strip()
        cached_for_quantity = (cached_job_card or {}).get("for_quantity") or 0
        saved_running = get_local_running_timer(job_card_name, employee_id)
        start_time = (saved_running or {}).get("from_time") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        set_local_manufacturing_state(
            employee_id,
            job_card_name,
            start_time=start_time,
            work_order_name=cached_work_order,
            operation=cached_operation,
            status="Work In Progress",
            for_quantity=cached_for_quantity,
        )
        return RedirectResponse(
            url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
            status_code=303,
        )

    try:
        active_job = get_active_job_for_employee(employee_id)
        if active_job and active_job != job_card_name:
            return render_page(
                request,
                result=(
                    f"Employee {employee_id} already has an active Job Card ({active_job}). "
                    "Finish or pause it before starting another one."
                ),
                employee_id=employee_id,
                job_cards=fetch_job_cards(employee_id),
            )
        if active_job == job_card_name:
            running = None
            try:
                running = get_running_session(job_card_name, employee_id)
            except (requests.RequestException, ERPNextAPIError):
                running = get_local_running_timer(job_card_name, employee_id)
            if running:
                job_card = lookup_clean_job_card_record(job_card_name, employee_id=employee_id) or {}
                set_local_manufacturing_state(
                    employee_id,
                    job_card_name,
                    start_time=str(running.get("from_time") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")).strip(),
                    work_order_name=str((job_card.get("work_order") or "").strip()),
                    operation=str((job_card.get("operation") or "").strip()),
                    status="Work In Progress",
                    for_quantity=job_card.get("for_quantity") or 0,
                )
            return RedirectResponse(
                url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
                status_code=303,
            )

        job_card = lookup_clean_job_card_record(job_card_name, employee_id=employee_id) or {}
        job_card_status = str(job_card.get("status") or "").strip().lower()
        if job_card_status in {"completed", "cancelled", "closed", "submitted"}:
            raise ERPNextAPIError(
                f"Job Card {job_card_name} is already {job_card.get('status') or 'completed'}. "
                "Please select an active job card to start."
            )

        if active_job == job_card_name:
            return RedirectResponse(
                url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
                status_code=303,
            )

        start_time = get_erpnext_now_datetime()
        ensure_job_card_assignment(job_card_name, employee_id)
        call_update_job_card(
            job_card_name,
            "start_timer",
            start_time=start_time,
            employees=json.dumps([{"employee": employee_id}]),
        )
        upsert_local_job_card_snapshot(
            employee_id,
            job_card_name,
            work_order_name=(job_card.get("work_order") or "").strip(),
            operation=(job_card.get("operation") or "").strip(),
            status="Work In Progress",
            for_quantity=job_card.get("for_quantity") or 0,
        )
        set_local_manufacturing_state(
            employee_id,
            job_card_name,
            start_time=start_time,
            work_order_name=(job_card.get("work_order") or "").strip(),
            operation=(job_card.get("operation") or "").strip(),
            status="Work In Progress",
            for_quantity=job_card.get("for_quantity") or 0,
        )
        remove_pending_manufacturing_action(employee_id, "START", job_card_name=job_card_name)
    except (requests.RequestException, ERPNextAPIError) as exc:
        cached_job_card = load_local_job_card(job_card_name)
        cached_status = str((cached_job_card or {}).get("status") or "").strip().lower()
        if cached_status in {"completed", "cancelled", "closed", "submitted"}:
            remove_pending_manufacturing_action(employee_id, "START", job_card_name=job_card_name)
            return render_page(
                request,
                result=(
                    f"Job Card {job_card_name} is already {cached_job_card.get('status') or 'completed'}. "
                    "Please select an active job card to start."
                ),
                employee_id=employee_id,
                job_cards=load_local_job_cards(employee_id),
                work_orders=load_local_work_orders(),
            )

        start_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        enqueue_pending_manufacturing_action(
            employee_id,
            "START",
            job_card_name=job_card_name,
            work_order_name=(job_card.get("work_order") or "").strip(),
            operation=(job_card.get("operation") or "").strip(),
            payload={
                "start_time": start_time,
                "for_quantity": (job_card.get("for_quantity") or 0),
            },
        )
        set_local_manufacturing_state(
            employee_id,
            job_card_name,
            start_time=start_time,
            work_order_name=(job_card.get("work_order") or "").strip(),
            operation=(job_card.get("operation") or "").strip(),
            status="Work In Progress",
            for_quantity=(job_card.get("for_quantity") or 0),
        )
        return RedirectResponse(
            url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
            status_code=303,
        )

    return RedirectResponse(
        url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
        status_code=303,
    )


@app.post("/jobCard/finish-session", response_class=HTMLResponse)
def finish_job_card_session_from_kiosk(
    request: Request,
    job_card_name: str = Form(...),
    employee_id: str = Form(...),
    completed_qty: str = Form(""),
    pending_qty: str = Form(""),
    process_loss_qty: str = Form(""),
    remarks: str = Form(""),
):
    job_card_name = job_card_name.strip()
    employee_id = employee_id.strip()

    try:
        job_card = lookup_clean_job_card_record(job_card_name, employee_id=employee_id) or {}
        work_order_name = (job_card.get("work_order") or "").strip()
        for_quantity = float(job_card.get("for_quantity") or 0)
        total_completed_qty = float(job_card.get("total_completed_qty") or 0)
        current_pending_qty = float(job_card.get("pending_qty") or 0)
        remaining_qty = max(for_quantity - total_completed_qty - current_pending_qty, 0)

        completed_value = parse_optional_float(completed_qty, default=remaining_qty)
        if completed_value <= 0:
            raise ERPNextAPIError("Completed quantity is required before closing the job.")
        if completed_value > for_quantity:
            raise ERPNextAPIError("Completed quantity cannot exceed the required job quantity.")

        process_loss_value = parse_optional_float(process_loss_qty, default=0)
        pending_value = parse_optional_float(pending_qty, default=max(for_quantity - completed_value - process_loss_value, 0))
        end_time = get_erpnext_now_datetime()

        payload = {
            "qty": completed_value,
            "for_quantity": for_quantity,
            "pending_qty": pending_value,
            "process_loss_qty": process_loss_value,
            "end_time": end_time,
            "auto_submit": 1,
        }
        if remarks.strip():
            payload["remarks"] = remarks.strip()

        ensure_job_card_assignment(job_card_name, employee_id)
        call_update_job_card(job_card_name, "complete_job_card", **payload)
        upsert_local_job_card_snapshot(
            employee_id,
            job_card_name,
            work_order_name=work_order_name,
            operation=(job_card.get("operation") or "").strip(),
            status="Completed",
            for_quantity=for_quantity,
        )
        set_local_manufacturing_state(
            employee_id,
            job_card_name,
            start_time=end_time,
            work_order_name=work_order_name,
            operation=(job_card.get("operation") or "").strip(),
            status="Completed",
            for_quantity=for_quantity,
        )

        job_cards = fetch_job_cards(employee_id)
    except (requests.RequestException, ERPNextAPIError) as exc:
        cached_job_card = load_local_job_card(job_card_name)
        cached_status = str((cached_job_card or {}).get("status") or "").strip().lower()
        if cached_status in {"completed", "cancelled", "closed", "submitted"}:
            remove_pending_manufacturing_action(employee_id, "FINISH", job_card_name=job_card_name)
            return render_page(
                request,
                result=(
                    f"Job Card {job_card_name} is already {cached_job_card.get('status') or 'completed'}. "
                    "Please select an active job card to finish."
                ),
                employee_id=employee_id,
                job_cards=load_local_job_cards(employee_id),
                work_orders=load_local_work_orders(),
            )

        end_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cached_for_quantity = float((cached_job_card or {}).get("for_quantity") or 0)
        payload = {
            "qty": parse_optional_float(completed_qty, default=0),
            "for_quantity": cached_for_quantity,
            "pending_qty": parse_optional_float(pending_qty, default=0),
            "process_loss_qty": parse_optional_float(process_loss_qty, default=0),
            "end_time": end_time,
            "auto_submit": 1,
        }
        if remarks.strip():
            payload["remarks"] = remarks.strip()

        queued_work_order_name = str((cached_job_card or {}).get("work_order") or find_local_work_order_name_for_job_card(job_card_name) or "").strip()
        enqueue_pending_manufacturing_action(
            employee_id,
            "FINISH",
            job_card_name=job_card_name,
            work_order_name=queued_work_order_name,
            payload=payload,
        )
        return render_page(
            request,
            result="Finish queued locally and will sync when ERPNext is online.",
            employee_id=employee_id,
            job_cards=load_local_job_cards(employee_id),
            work_orders=load_local_work_orders(),
        )

    success_params = {
        "job_card_name": job_card_name,
        "employee_id": employee_id,
        "completed_qty": str(completed_value),
        "pending_qty": str(pending_value),
        "process_loss_qty": str(process_loss_value),
        "end_time": end_time,
    }
    if remarks.strip():
        success_params["remarks"] = remarks.strip()
    return RedirectResponse(url=f"/jobCard/finished?{urlencode(success_params)}", status_code=303)


@app.post("/workOrder", response_class=HTMLResponse)
def get_work_order_details(request: Request, work_order_name: str = Form(...), employee_id: str = Form("")):
    work_order_name = work_order_name.strip()
    employee_id = employee_id.strip()

    try:
        work_order = get_work_order(work_order_name)
        work_order_job_cards = fetch_work_order_job_cards(work_order_name)
        cache_remote_work_order_detail(work_order_name, work_order=work_order, work_order_job_cards=work_order_job_cards)
    except (requests.RequestException, ERPNextAPIError) as exc:
        cached_work_order = load_local_work_order(work_order_name)
        cached_job_cards = load_local_work_order_job_cards(work_order_name)
        work_order = cached_work_order or {
            "name": work_order_name,
            "status": "Offline",
            "production_item": "",
            "qty": 0,
            "required_items": [],
            "custom_assigned_employee": "",
            "workstation": "",
        }
        work_order_job_cards = cached_job_cards or []
        required_items = (work_order or {}).get("required_items", []) or []
        return render_page(
            request,
            result=f"Loaded cached Work Order {work_order_name} while ERPNext is offline.",
            employee_id=employee_id,
            work_order_name=work_order_name,
            work_order=work_order,
            work_order_items=required_items,
            work_order_job_cards=work_order_job_cards,
        )

    required_items = work_order.get("required_items", []) or []
    result = f"Loaded Work Order {work_order_name}"

    return render_page(
        request,
        result=result,
        employee_id=employee_id,
        work_order_name=work_order_name,
        work_order=work_order,
        work_order_items=required_items,
        work_order_job_cards=work_order_job_cards,
    )


@app.post("/workOrder/start", response_class=HTMLResponse)
def start_work_order_from_kiosk(
    request: Request,
    work_order_name: str = Form(...),
    employee_id: str = Form(...),
):
    work_order_name = work_order_name.strip()
    employee_id = employee_id.strip()

    if not employee_id:
        return render_page(request, result="Employee ID is required to start the work order.")

    try:
        active_job = get_active_job_for_employee(employee_id)
        if active_job:
            return render_page(
                request,
                result=(
                    f"Employee {employee_id} already has an active Job Card ({active_job}). "
                    "Finish or pause it before starting another work order."
                ),
                employee_id=employee_id,
                job_cards=fetch_job_cards(employee_id),
                work_orders=fetch_all_work_orders(),
            )

        work_order = get_work_order(work_order_name)
        work_order_job_cards = fetch_work_order_job_cards(work_order_name)
        target_job = None
        for job_card in work_order_job_cards:
            cleaned_job_card = lookup_clean_job_card_record(job_card.get("name") or "", employee_id=employee_id) or {}
            status = str(cleaned_job_card.get("status") or job_card.get("status") or "").strip().lower()
            assigned = str(cleaned_job_card.get("custom_assigned_employee") or job_card.get("custom_assigned_employee") or "").strip()
            if status in {"completed", "cancelled", "closed", "submitted"}:
                continue
            if not assigned or assigned == employee_id:
                target_job = cleaned_job_card or job_card
                break

        if not target_job:
            return render_page(
                request,
                result=(
                    f"No startable Job Card found for Work Order {work_order_name}. "
                    "Please open the work order and select a suitable job card."
                ),
                employee_id=employee_id,
                job_cards=fetch_job_cards(employee_id),
                work_orders=fetch_all_work_orders(),
                work_order=work_order,
                work_order_items=(work_order or {}).get("required_items", []) or [],
                work_order_job_cards=work_order_job_cards,
            )

        return templates.TemplateResponse(
            request,
            "work_order_start.html",
            {
                "request": request,
                "result": (
                    f"Manufacturing checklist ready for {work_order_name}. "
                    "Complete the kiosk steps below before starting your session."
                ),
                "employee_id": employee_id,
                "work_order_name": work_order_name,
                "work_order": work_order,
                "work_order_items": (work_order or {}).get("required_items", []) or [],
                "target_job": target_job,
            },
        )
    except (requests.RequestException, ERPNextAPIError) as exc:
        cached_work_order = load_local_work_order(work_order_name)
        cached_job_cards = load_local_work_order_job_cards(work_order_name)
        if not cached_work_order and not cached_job_cards:
            return render_page(
                request,
                result=f"Request failed: {exc}",
                employee_id=employee_id,
                job_cards=load_local_job_cards(employee_id),
                work_orders=load_local_work_orders(),
            )

        target_job = None
        for job_card in cached_job_cards:
            cleaned_job_card = lookup_clean_job_card_record(job_card.get("name") or "", employee_id=employee_id) or {}
            status = str(cleaned_job_card.get("status") or job_card.get("status") or "").strip().lower()
            assigned = str(cleaned_job_card.get("custom_assigned_employee") or job_card.get("custom_assigned_employee") or "").strip()
            if status in {"completed", "cancelled", "closed", "submitted"}:
                continue
            if not assigned or assigned == employee_id:
                target_job = cleaned_job_card or job_card
                break

        if not target_job:
            return render_page(
                request,
                result=(
                    f"No startable Job Card found for Work Order {work_order_name}. "
                    "Please open the work order and select a suitable job card."
                ),
                employee_id=employee_id,
                job_cards=load_local_job_cards(employee_id),
                work_orders=load_local_work_orders(),
                work_order=cached_work_order,
                work_order_items=(cached_work_order or {}).get("required_items", []) or [],
                work_order_job_cards=cached_job_cards,
            )

        return templates.TemplateResponse(
            request,
            "work_order_start.html",
            {
                "request": request,
                "result": (
                    f"Manufacturing checklist ready for {work_order_name}. "
                    "Complete the kiosk steps below before starting your session."
                ),
                "employee_id": employee_id,
                "work_order_name": work_order_name,
                "work_order": cached_work_order,
                "work_order_items": (cached_work_order or {}).get("required_items", []) or [],
                "target_job": target_job,
            },
        )


@app.post("/workOrder/launch", response_class=HTMLResponse)
def launch_work_order_job_card(
    request: Request,
    work_order_name: str = Form(...),
    job_card_name: str = Form(...),
    employee_id: str = Form(...),
    quantity_to_make: str = Form(""),
):
    work_order_name = work_order_name.strip()
    job_card_name = job_card_name.strip()
    employee_id = employee_id.strip()
    quantity_to_make = quantity_to_make.strip()

    if not employee_id:
        return render_page(request, result="Employee ID is required to start the work order.")

    local_active_job = get_local_active_job_for_employee(employee_id)
    if local_active_job and local_active_job == job_card_name:
        cached_job_card = load_local_job_card(job_card_name) or {}
        cached_work_order = str((cached_job_card or {}).get("work_order") or work_order_name).strip()
        cached_operation = str((cached_job_card or {}).get("operation") or "").strip()
        cached_for_quantity = (cached_job_card or {}).get("for_quantity") or 0
        saved_running = get_local_running_timer(job_card_name, employee_id)
        start_time = (saved_running or {}).get("from_time") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        set_local_manufacturing_state(
            employee_id,
            job_card_name,
            start_time=start_time,
            work_order_name=cached_work_order,
            operation=cached_operation,
            status="Work In Progress",
            for_quantity=cached_for_quantity,
        )
        return RedirectResponse(
            url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
            status_code=303,
        )

    try:
        active_job = get_active_job_for_employee(employee_id)
        if active_job and active_job != job_card_name:
            return render_page(
                request,
                result=(
                    f"Employee {employee_id} already has an active Job Card ({active_job}). "
                    "Finish or pause it before starting another work order."
                ),
                employee_id=employee_id,
                job_cards=fetch_job_cards(employee_id),
                work_orders=fetch_all_work_orders(),
            )
        if active_job == job_card_name:
            running = None
            try:
                running = get_running_session(job_card_name, employee_id)
            except (requests.RequestException, ERPNextAPIError):
                running = get_local_running_timer(job_card_name, employee_id)
            if running:
                job_card = lookup_clean_job_card_record(job_card_name, employee_id=employee_id) or {}
                set_local_manufacturing_state(
                    employee_id,
                    job_card_name,
                    start_time=str(running.get("from_time") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")).strip(),
                    work_order_name=str((job_card.get("work_order") or work_order_name).strip()),
                    operation=str((job_card.get("operation") or "").strip()),
                    status="Work In Progress",
                    for_quantity=job_card.get("for_quantity") or 0,
                )
            return RedirectResponse(
                url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
                status_code=303,
            )

        work_order = get_work_order(work_order_name)
        requested_qty = parse_optional_float(quantity_to_make, default=float(work_order.get("qty") or 0))
        if str(work_order.get("status") or "").strip().lower() != "in process":
            response = requests.put(
                f"{erpnext_url}/api/resource/Work Order/{work_order_name}",
                headers=erpnext_headers(),
                data={
                    "status": "In Process",
                    "qty": requested_qty,
                },
                timeout=15,
            )
            ensure_success(response)

        job_card = lookup_clean_job_card_record(job_card_name, employee_id=employee_id) or {}
        job_card_status = str(job_card.get("status") or "").strip().lower()
        if job_card_status in {"completed", "cancelled", "closed", "submitted"}:
            raise ERPNextAPIError(
                f"Job Card {job_card_name} is already {job_card.get('status') or 'completed'}. "
                "Please select an active job card to start."
            )

        ensure_job_card_assignment(job_card_name, employee_id)
        start_time = get_erpnext_now_datetime()
        call_update_job_card(
            job_card_name,
            "start_timer",
            start_time=start_time,
            employees=json.dumps([{"employee": employee_id}]),
        )
        upsert_local_job_card_snapshot(
            employee_id,
            job_card_name,
            work_order_name=job_card.get("work_order") or work_order_name,
            operation=job_card.get("operation") or "",
            status="Work In Progress",
            for_quantity=job_card.get("for_quantity") or 0,
        )
        set_local_manufacturing_state(
            employee_id,
            job_card_name,
            start_time=start_time,
            work_order_name=job_card.get("work_order") or work_order_name,
            operation=job_card.get("operation") or "",
            status="Work In Progress",
            for_quantity=job_card.get("for_quantity") or 0,
        )
        remove_pending_manufacturing_action(employee_id, "START", job_card_name=job_card_name)
    except (requests.RequestException, ERPNextAPIError) as exc:
        cached_job_card = load_local_job_card(job_card_name)
        cached_status = str((cached_job_card or {}).get("status") or "").strip().lower()
        if cached_status in {"completed", "cancelled", "closed", "submitted"}:
            remove_pending_manufacturing_action(employee_id, "START", job_card_name=job_card_name, work_order_name=work_order_name)
            return render_page(
                request,
                result=(
                    f"Job Card {job_card_name} is already {cached_job_card.get('status') or 'completed'}. "
                    "Please select an active job card to start."
                ),
                employee_id=employee_id,
                job_cards=load_local_job_cards(employee_id),
                work_orders=load_local_work_orders(),
            )

        start_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        enqueue_pending_manufacturing_action(
            employee_id,
            "START",
            job_card_name=job_card_name,
            work_order_name=work_order_name,
            payload={
                "start_time": start_time,
                "work_order_name": work_order_name,
                "quantity_to_make": quantity_to_make,
            },
        )
        set_local_manufacturing_state(
            employee_id,
            job_card_name,
            start_time=start_time,
            work_order_name=work_order_name,
            operation=(job_card.get("operation") or "").strip(),
            status="Work In Progress",
            for_quantity=job_card.get("for_quantity") or 0,
        )
        return RedirectResponse(
            url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
            status_code=303,
        )

    return RedirectResponse(
        url=f"/jobCard/running?job_card_name={job_card_name}&employee_id={employee_id}",
        status_code=303,
    )


def parse_optional_float(raw_value, default=0):
    if raw_value is None:
        return default

    text = str(raw_value).strip()
    if text == "":
        return default
    return float(text)


def build_job_card_completion_tags(existing_tags, completion_tag="Job Completed Successfully", remark=""):
    tags = [tag.strip() for tag in str(existing_tags or "").split(",") if tag.strip()]
    if completion_tag not in tags:
        tags.append(completion_tag)
    if remark:
        if remark not in tags:
            tags.append(remark)
    return ", ".join(tags)


def resolve_employee_id(candidate_id):
    candidate_id = (candidate_id or "").strip()
    if not candidate_id:
        return ""

    cached = get_cached_employee_record(candidate_id)
    if cached:
        return cached.get("name") or cached.get("employee") or candidate_id

    try:
        data = get_employee(candidate_id)
        sync_employee_cache_from_erpnext()
        return data.get("name") or data.get("employee") or candidate_id
    except (ERPNextAPIError, requests.RequestException):
        pass

    try:
        resp = requests.get(
            f"{erpnext_url}/api/resource/Employee",
            headers=erpnext_headers(),
            params={
                "filters": json.dumps(
                    [["employee_name", "=", candidate_id]]
                ),
                "fields": '["name","employee_name","employee"]',
                "limit_page_length": 1,
            },
            timeout=15,
        )
        ensure_success(resp)
        rows = resp.json().get("data", []) or []
        if rows:
            sync_employee_cache_from_erpnext()
            return rows[0].get("name") or rows[0].get("employee") or candidate_id
    except (ERPNextAPIError, requests.RequestException):
        pass

    return candidate_id


def get_employee(employee_id):
    response = requests.get(
        f"{erpnext_url}/api/resource/Employee/{employee_id}",
        headers=erpnext_headers(),
        timeout=10,
    )
    ensure_success(response)
    record = response.json().get("data", {})
    update_employee_cache(record)
    return record


def get_employee_name(employee_id):
    try:
        data = get_employee(employee_id)
        return data.get("employee_name") or data.get("name") or employee_id
    except (ERPNextAPIError, requests.RequestException):
        cached = get_cached_employee_record(employee_id)
        if cached:
            return cached.get("employee_name") or cached.get("name") or employee_id
        raise


def fetch_employee_checkins(employee_id, limit=20, raise_on_error=False):
    employee_id = resolve_employee_id(employee_id)
    page_limit = max(int(limit or 20), 50)
    try:
        resp = requests.get(
            f"{erpnext_url}/api/resource/Employee Checkin",
            headers=erpnext_headers(),
            params={
                "filters": json.dumps([["employee", "=", employee_id]]),
                "fields": '["name","employee","log_type","time","custom_break_log"]',
                "limit_page_length": page_limit,
            },
            timeout=15,
        )
        ensure_success(resp)
        history = resp.json().get("data", []) or []
        history.sort(key=lambda row: row.get("time") or "", reverse=True)
        return history
    except (ERPNextAPIError, requests.RequestException):
        if raise_on_error:
            raise
        return []


def get_employee_current_state(employee_id):
    cached = get_local_state(employee_id)

    try:
        history = fetch_employee_checkins(employee_id, limit=100, raise_on_error=True)
        if not history:
            if cached:
                return cached
            return {"state": "Checked Out", "detail": "No check-in history found yet."}

        ordered = sorted(history, key=lambda row: row.get("time") or "", reverse=False)
        state = "Checked Out"
        detail = "No check-in history found yet."

        for row in ordered:
            log_type = str(row.get("log_type") or "").upper()
            custom_break = str(row.get("custom_break_log") or "").upper()
            time = row.get("time") or ""

            if custom_break == "BREAK START":
                state = "On Break"
                detail = f"On break since {time}"
            elif custom_break == "BREAK END":
                state = "Checked In"
                detail = f"Returned from break at {time}"
            elif log_type == "IN":
                state = "Checked In"
                detail = f"Checked in at {time}"
            elif log_type == "OUT":
                state = "Checked Out"
                detail = f"Checked out at {time}"

        return {"state": state, "detail": detail}
    except (ERPNextAPIError, requests.RequestException):
        if cached:
            return cached
        return {
            "state": "Checked Out",
            "detail": "ERPNext is unavailable. No local kiosk attendance state was found, so the kiosk is treating this as a fresh start.",
        }


def get_action_state(action):
    action = (action or "").strip().upper()
    mapping = {
        "CHECK IN": ("Checked In", "Checked in"),
        "CHECK OUT": ("Checked Out", "Checked out"),
        "GO BREAK": ("On Break", "On break"),
        "FINISH BREAK": ("Checked In", "Returned from break"),
    }
    return mapping.get(action, ("Unknown", "Updated"))


def _post_employee_checkin_to_erpnext(employee_id, action):
    employee_id = resolve_employee_id(employee_id)
    action = (action or "").strip().upper()
    mapping = {
        "CHECK IN": "IN",
        "CHECK OUT": "OUT",
        "GO BREAK": "OUT",
        "FINISH BREAK": "IN",
    }
    if action not in mapping:
        raise ERPNextAPIError(f"Unsupported action: {action}")

    payload = {
        "employee": employee_id,
        "log_type": mapping[action],
        "time": get_erpnext_now_datetime(),
    }

    if action == "GO BREAK":
        payload["custom_break_log"] = "Break Start"
    elif action == "FINISH BREAK":
        payload["custom_break_log"] = "Break End"
    else:
        payload["custom_break_log"] = ""

    payload["device_id"] = kiosk_id
    payload["location"] = kiosk_id

    response = requests.post(
        f"{erpnext_url}/api/resource/Employee Checkin",
        headers=erpnext_headers(),
        data=payload,
        timeout=15,
    )
    ensure_success(response)
    return response.json()


def create_employee_checkin(employee_id, action):
    return _post_employee_checkin_to_erpnext(employee_id, action)


def get_work_order(work_order_name):
    response = requests.get(
        f"{erpnext_url}/api/resource/Work Order/{work_order_name}",
        headers=erpnext_headers(),
        timeout=10,
    )
    ensure_success(response)
    return response.json()["data"]


def get_job_card(job_card_name):
    response = requests.get(
        f"{erpnext_url}/api/method/frappe.client.get",
        headers=erpnext_headers(),
        params={
            "doctype": "Job Card",
            "name": job_card_name,
        },
        timeout=10,
    )
    ensure_success(response)
    return response.json().get("message", {})


def ensure_job_card_assignment(job_card_name, employee_id):
    job_card = get_job_card(job_card_name)
    current_assignee = str(job_card.get("custom_assigned_employee") or "").strip()

    if current_assignee and current_assignee != employee_id:
        raise ERPNextAPIError(
            f"Job Card {job_card_name} is already assigned to {current_assignee}."
        )

    if current_assignee == employee_id:
        return

    response = requests.put(
        f"{erpnext_url}/api/resource/Job Card/{job_card_name}",
        headers=erpnext_headers(),
        data={
            "custom_assigned_employee": employee_id,
        },
        timeout=15,
    )
    ensure_success(response)


def fetch_job_cards(employee_id):
    resp = requests.get(
        f"{erpnext_url}/api/resource/Job Card",
        headers=erpnext_headers(),
        params={
            "filters": json.dumps([["custom_assigned_employee", "=", employee_id]]),
            "fields": '["name","work_order","operation","status","custom_assigned_employee","total_time_in_mins","for_quantity","creation","modified"]',
        },
        timeout=15,
    )
    ensure_success(resp)
    return resp.json().get("data", [])


def fetch_all_work_orders():
    resp = requests.get(
        f"{erpnext_url}/api/resource/Work Order",
        headers=erpnext_headers(),
        params={
            "filters": json.dumps([]),
            "fields": '["name","status","production_item","qty","creation","modified"]',
            "limit_page_length": 100,
        },
        timeout=15,
    )
    ensure_success(resp)
    return resp.json().get("data", [])


def fetch_work_order_job_cards(work_order_name, employee_id=""):
    filters = [["work_order", "=", work_order_name]]
    if employee_id:
        filters.append(["custom_assigned_employee", "=", employee_id])

    resp = requests.get(
        f"{erpnext_url}/api/resource/Job Card",
        headers=erpnext_headers(),
        params={
            "filters": json.dumps(filters),
            "fields": '["name","work_order","operation","status","custom_assigned_employee","total_time_in_mins","for_quantity","creation","modified"]',
        },
        timeout=15,
    )
    ensure_success(resp)
    return resp.json().get("data", [])


def get_local_active_job_for_employee(employee_id):
    employee_id = resolve_employee_id(employee_id)
    if not employee_id:
        return None

    local_state = get_local_manufacturing_state(employee_id) or {}
    local_state_job = str(local_state.get("job_card_name") or "").strip()
    local_state_status = str(local_state.get("status") or "").strip().lower()
    if local_state_job and local_state_status in {"work in progress", "in progress", "started", "running"}:
        return local_state_job

    queue = load_pending_manufacturing_actions()
    latest_by_job = {}
    for item in queue:
        if not isinstance(item, dict):
            continue
        if str(item.get("employee_id") or "").strip() != employee_id:
            continue
        action = str(item.get("action") or "").strip().upper()
        if action not in {"START", "FINISH"}:
            continue

        job_card_name = str(item.get("job_card_name") or "").strip()
        if not job_card_name:
            continue

        item_timestamp = str(item.get("updated_at") or item.get("created_at") or "")
        current = latest_by_job.get(job_card_name)
        current_timestamp = str(current.get("updated_at") or "") if isinstance(current, dict) else ""
        if current is None or item_timestamp >= current_timestamp:
            latest_by_job[job_card_name] = {
                "action": action,
                "updated_at": item_timestamp,
            }

    for job_card_name, record in latest_by_job.items():
        if record.get("action") == "START":
            return job_card_name

    cached_cards = load_local_job_cards(employee_id)
    for cached_job in cached_cards:
        if not isinstance(cached_job, dict):
            continue
        status = str(cached_job.get("status") or "").strip().lower()
        if status in {"work in progress", "in progress", "started", "running"}:
            return str(cached_job.get("name") or "").strip()

    return None


def get_active_job_for_employee(employee_id):
    try:
        resp = requests.get(
            f"{erpnext_url}/api/resource/Job Card",
            headers=erpnext_headers(),
            params={
                "filters": json.dumps(
                    [
                        ["custom_assigned_employee", "=", employee_id],
                        ["status", "=", "Work In Progress"],
                    ]
                ),
                "fields": '["name"]',
                "limit_page_length": 1,
            },
            timeout=10,
        )
        ensure_success(resp)
        data = resp.json().get("data", [])
        return data[0]["name"] if data else get_local_active_job_for_employee(employee_id)
    except (requests.RequestException, ERPNextAPIError):
        return get_local_active_job_for_employee(employee_id)


def get_local_running_timer(job_card_name, employee_id):
    job_card_name = (job_card_name or "").strip()
    employee_id = (employee_id or "").strip()
    if not job_card_name or not employee_id:
        return None

    local_state = get_local_manufacturing_state(employee_id) or {}
    state_job = str(local_state.get("job_card_name") or "").strip()
    state_status = str(local_state.get("status") or "").strip().lower()
    if state_job == job_card_name and state_status in {"work in progress", "in progress", "started", "running"}:
        start_time = str(local_state.get("start_time") or "").strip()
        if start_time:
            return {"from_time": start_time}

    queue = load_pending_manufacturing_actions()
    for item in queue:
        if not isinstance(item, dict):
            continue
        if str(item.get("employee_id") or "").strip() != employee_id:
            continue
        if str(item.get("action") or "").strip().upper() != "START":
            continue
        if str(item.get("job_card_name") or "").strip() != job_card_name:
            continue
        payload = item.get("payload") or {}
        start_time = payload.get("start_time") or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        return {"from_time": start_time}
    return None


def get_running_session(job_card_name, employee_id):
    resp = requests.get(
        f"{erpnext_url}/api/method/frappe.client.get",
        headers=erpnext_headers(),
        params={
            "doctype": "Job Card",
            "name": job_card_name,
        },
        timeout=15,
    )
    ensure_success(resp)
    doc = resp.json().get("message", {})
    logs = doc.get("time_logs", []) or []

    running_logs = [
        row
        for row in logs
        if row.get("employee") == employee_id and row.get("from_time") and not row.get("to_time")
    ]
    if not running_logs:
        return get_local_running_timer(job_card_name, employee_id)

    running_logs.sort(key=lambda row: row.get("from_time"))
    return running_logs[-1]


def call_update_job_card(job_card_name, method, **kwargs):
    payload = {
        "job_card": job_card_name,
        "method": method,
    }
    payload.update(kwargs)

    response = requests.post(
        f"{erpnext_url}/api/method/erpnext.manufacturing.doctype.workstation.workstation.update_job_card",
        headers=erpnext_headers(),
        data=payload,
        timeout=15,
    )
    ensure_success(response)
    return response.json()


def get_erpnext_now_datetime():
    try:
        response = requests.get(
            f"{erpnext_url}/api/method/frappe.utils.now",
            headers=erpnext_headers(),
            timeout=10,
        )
        if response.ok:
            payload = response.json()
            if payload.get("message"):
                return payload.get("message")
    except (requests.RequestException, ERPNextAPIError):
        pass

    # Fallback when the site blocks utility methods or is offline.
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def erpnext_headers():
    return {
        "Authorization": f"token {api_key}:{api_secret}",
        "Accept": "application/json",
    }


def ensure_success(response):
    if response.ok:
        return

    message = extract_erpnext_error(response)
    raise ERPNextAPIError(f"{response.status_code}: {message}", status_code=response.status_code)


def extract_erpnext_error(response):
    try:
        payload = response.json()
    except ValueError:
        return response.text.strip() or "Unknown ERPNext error"

    if payload.get("message"):
        msg = payload.get("message")
        if isinstance(msg, dict) and msg.get("message"):
            return msg.get("message")
        if isinstance(msg, str):
            return msg

    server_messages = payload.get("_server_messages")
    if server_messages:
        try:
            decoded = json.loads(server_messages)
            if isinstance(decoded, list) and decoded:
                first = decoded[0]
                parsed_first = json.loads(first) if isinstance(first, str) else first
                if isinstance(parsed_first, dict) and parsed_first.get("message"):
                    return parsed_first["message"]
                return str(first)
        except (ValueError, TypeError, json.JSONDecodeError):
            return str(server_messages)

    exc = payload.get("exc")
    if exc:
        return str(exc)

    return response.text.strip() or "Unknown ERPNext error"


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("test:app", host="0.0.0.0", port=8000, reload=True)