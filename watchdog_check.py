import argparse
import json
import os
import re
import subprocess
import sys
import time
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from operating_schedule import is_operating_time
import ego_oms


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
LOGS_DIR = BASE_DIR / "logs"
STATE_FILE = BASE_DIR / "v10_state.json"
PID_FILE = LOGS_DIR / "run_server.pid"
LOCK_FILE = LOGS_DIR / "v11.lock"
HEALTH_STATUS_FILE = LOGS_DIR / "health_status.json"
WATCHDOG_STATE_FILE = LOGS_DIR / "watchdog_alert_state.json"
WATCHDOG_RECOVERY_STATE_FILE = LOGS_DIR / "watchdog_recovery_state.json"
WATCHDOG_HEALTH_EXTENSIONS_FILE = LOGS_DIR / "watchdog_health_extensions.json"
PID_PROBE_STATE_FILE = LOGS_DIR / "watchdog_pid_probe_state.json"
RESTART_CLEAN_BAT = BASE_DIR / "RESTART_CLEAN.bat"
ALERT_EMAIL_SCRIPT = BASE_DIR / "send_alert_email.py"
ATTACH_PROBE_SCRIPT = BASE_DIR / "edge_attach_probe.py"

SERVER_PORT = int(os.getenv("RUN_SERVER_LOCK_PORT", "5081"))
EDGE_PORT = int(os.getenv("BROWSER_DEBUG_PORT", "9333"))
APP_LOG_STALE_MIN = int(os.getenv("WATCHDOG_APP_LOG_STALE_MIN", "15"))
HEALTH_STALE_MIN = int(os.getenv("WATCHDOG_HEALTH_STALE_MIN", "10"))
READY_STALE_MIN = int(os.getenv("WATCHDOG_READY_STALE_MIN", "10"))
ALERT_COOLDOWN_MIN = int(os.getenv("WATCHDOG_ALERT_COOLDOWN_MIN", "30"))
AUTO_RECOVER = os.getenv("WATCHDOG_AUTO_RECOVER", "true").lower() == "true"
RECOVERY_COOLDOWN_MIN = int(os.getenv("WATCHDOG_RECOVERY_COOLDOWN_MIN", "30"))
RECOVERY_GRACE_MIN = float(os.getenv("WATCHDOG_RECOVERY_GRACE_MIN", "3"))
MONITOR_WEBAPP_URL = os.getenv(
    "MONITOR_WEBAPP_URL",
    "https://script.google.com/macros/s/AKfycbw2u655TMN5MHz4udSKBFW9n69joOofTxPhbxCg6aJFIPqRR70SWJJMxzDSkQVvnNB0_g/exec",
)
RESTART_CLEAN_TIMEOUT_SEC = int(os.getenv("WATCHDOG_RESTART_CLEAN_TIMEOUT_SEC", "420"))
ATTACH_FAILURE_THRESHOLD = int(os.getenv("WATCHDOG_ATTACH_FAILURE_THRESHOLD", "3"))
SERVER_DOWN_RESTART_MIN = int(os.getenv("WATCHDOG_SERVER_DOWN_RESTART_MIN", "10"))
HALF_ALIVE_RESTART_MIN = int(os.getenv("WATCHDOG_HALF_ALIVE_RESTART_MIN", "15"))
# No upload heartbeat is emitted by the server. Document completion is progress;
# ordinary app-log activity alone must not extend an upload indefinitely.
UPLOAD_STALL_MIN = 10
UPLOAD_MAX_MIN = 30
CLOCK_SKEW_SEC = 60

LOGIN_URL_TOKENS = (
    "/oms/login.jsp",
    "login.jsp?returl=",
)
LOGGED_IN_URL_TOKENS = (
    "/oms/main.jsp",
    "/oms/estimate_list.jsp",
    "/oms/estimate_doc.jsp",
    "/oms/trans_doc.jsp",
)
APPROVAL_TEXT_PATTERNS = (
    "새로운 기기에서 접속했습니다",
    "기기 승인",
    "관리자 승인",
    "승인 요청",
    "본인 확인",
)
APPROVAL_TITLE_PATTERNS = (
    "기기 승인",
    "본인확인",
    "승인",
)
HEALTH_EXTENSION_FIELDS = (
    "browser_attach_ok",
    "browser_attach_error_type",
    "browser_last_attach_ok_at",
    "browser_last_attach_fail_at",
    "browser_consecutive_attach_failures",
    "attach_listener_pids",
    "browser_login_state",
    "browser_approval_state",
    "browser_last_probe_url",
    "browser_last_probe_title",
    "half_alive_since",
    "server_down_since",
)


def now():
    return datetime.now()


def read_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        return ""


def parse_iso(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed
    except Exception:
        return None


def iso_or_none(dt):
    return dt.isoformat() if isinstance(dt, datetime) else None


def run_command(args, timeout_sec=10):
    try:
        if str(ATTACH_PROBE_SCRIPT) in args:
            # A driver descendant can retain inherited pipe handles on Windows.
            # Files let the parent collect output without waiting for pipe EOF.
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                proc = subprocess.run(args, stdout=out, stderr=err, timeout=timeout_sec, check=False)
                out.seek(0)
                err.seek(0)
                return subprocess.CompletedProcess(args, proc.returncode,
                                                   out.read().decode("utf-8", "replace"),
                                                   err.read().decode("utf-8", "replace"))
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout_sec, check=False)
    except Exception as exc:
        result = subprocess.CompletedProcess(args, 1, "", str(exc))
        result.error_type = "timeout" if isinstance(exc, subprocess.TimeoutExpired) else "execution_error"
        return result


def native_pid_probe(pid):
    """Read process identity through Windows, without another shell process."""
    import ctypes
    from ctypes import wintypes
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
        handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            error = ctypes.get_last_error()
            return {"state": "absent"} if error == 87 else {
                "state": "unknown", "error_type": "access_denied" if error == 5 else "native_query_error"}
        try:
            exit_code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return {"state": "unknown", "error_type": "native_query_error"}
            if exit_code.value != 259:  # STILL_ACTIVE
                return {"state": "absent"}
            times = [wintypes.FILETIME() for _ in range(4)]
            size = wintypes.DWORD(32768)
            image = ctypes.create_unicode_buffer(size.value)
            if (not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times))
                    or not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size))):
                return {"state": "unknown", "error_type": "native_metadata_error"}
            ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            started = datetime.fromtimestamp((ticks - 116444736000000000) / 10000000)
            return {"state": "alive", "pid": pid, "name": Path(image.value).stem,
                    "started_at": started.isoformat()}
        finally:
            kernel.CloseHandle(handle)
    except Exception:
        return {"state": "unknown", "error_type": "native_execution_error"}


def probe_pid(pid_text):
    try:
        pid = int(str(pid_text).strip())
        if pid <= 0:
            raise ValueError()
    except Exception:
        return {"state": "unknown", "error_type": "invalid_pid", "source": "validation"}
    # Exit 3 and an explicit payload distinguish absence from shell failure.
    command = (
        f"try {{ $p=Get-Process -Id {pid} -ErrorAction Stop; "
        "@{state='alive';pid=$p.Id;name=$p.ProcessName;started_at=$p.StartTime.ToString('o')} "
        "| ConvertTo-Json -Compress; exit 0 } catch { "
        "if ($_.FullyQualifiedErrorId -like 'NoProcessFoundForGivenId*') { "
        "Write-Output '{\"state\":\"absent\"}'; exit 3 } "
        "else { Write-Output '{\"state\":\"unknown\"}'; exit 4 } }"
    )
    result = run_command(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    )
    try:
        payload = json.loads(result.stdout)
        if not isinstance(payload, dict):
            raise ValueError()
    except (ValueError, TypeError):
        payload = {}
    if (result.returncode == 0 and payload.get("state") == "alive"
            and payload.get("pid") == pid and parse_iso(payload.get("started_at"))
            and isinstance(payload.get("name"), str)):
        return {key: payload[key] for key in ("state", "pid", "name", "started_at")} | {"source": "powershell"}
    absent = result.returncode == 3 and payload.get("state") == "absent"
    error_type = getattr(result, "error_type", None) or (
        "process_absent" if absent else "query_failed" if result.returncode else "invalid_query_payload")
    native = native_pid_probe(pid)
    state = native.get("state", "unknown")
    # Contradictory independent observations are never silently called healthy.
    if absent and state != "absent":
        state = "conflict" if state == "alive" else "unknown"
    return dict(native, state=state, source="native_fallback", query_error_type=error_type)


def is_pid_alive(pid_text):
    state = probe_pid(pid_text).get("state")
    return True if state == "alive" else False if state == "absent" else None


def validate_pid_evidence(merged_state):
    """One uncertain cycle needs independent fresh evidence; never grace absence."""
    probe = merged_state.get("pid_probe")
    if not isinstance(probe, dict):  # Compatibility with callers supplying runtime fixtures.
        return
    pid_text = merged_state.get("pid_file")
    current = now()
    state = probe.get("state", "unknown")
    health = merged_state.get("health") or {}
    if state != "alive":
        merged_state["server_listener_pid"] = listener_pid(SERVER_PORT)
        latest = load_json(HEALTH_STATUS_FILE)
        health = latest if isinstance(latest, dict) else {}
        merged_state["app_log_age_min"] = file_age_minutes(Path(merged_state["app_log_path"])) if merged_state.get("app_log_path") else merged_state.get("app_log_age_min")
    listener = merged_state.get("server_listener_pid")
    heartbeat = parse_iso(health.get("timestamp"))
    previous = load_json(PID_PROBE_STATE_FILE)
    previous = previous if isinstance(previous, dict) else {}
    try:
        unknown_count = (int(previous.get("unknown_count") or 0) if previous.get("pid") == pid_text else 0)
    except (TypeError, ValueError):
        unknown_count = 1  # Corrupt persistence must not grant fresh grace repeatedly.
    failure = None
    evidence = state
    started = parse_iso(probe.get("started_at"))
    file_time = merged_state.get("pid_file_mtime")
    if state == "alive":
        name = str(probe.get("name") or "").lower()
        previous_started = parse_iso(previous.get("started_at"))
        same_pid_file = previous.get("pid") == pid_text and previous.get("pid_file_mtime") == (file_time.isoformat() if file_time else None)
        if (probe.get("pid") != int(pid_text) or name not in {"python", "pythonw"}
                or not started or not file_time or started > file_time + timedelta(seconds=2)
                or (started - current).total_seconds() > CLOCK_SKEW_SEC
                or (listener is not None and str(listener) != pid_text)
                or (health.get("pid") is not None and str(health.get("pid")) != pid_text)
                or (same_pid_file and previous_started and abs((started - previous_started).total_seconds()) > 2)):
            failure = f"run_server.pid identity conflict: pid={pid_text}"
        unknown_count = 0
    elif state == "absent":
        failure = (f"run_server.pid probe conflict: pid={pid_text}" if str(listener) == pid_text
                   else f"run_server.pid stale: pid={pid_text}")
        unknown_count = 0
    elif state == "conflict":
        failure = f"run_server.pid probe conflict: pid={pid_text}"
        unknown_count = 0
    else:
        unknown_count += 1
        age = (current - heartbeat).total_seconds() if heartbeat else None
        app_age = merged_state.get("app_log_age_min")
        coherent = (str(listener) == pid_text and str(health.get("pid")) == pid_text
                    and health.get("running") is True and age is not None and -CLOCK_SKEW_SEC <= age <= 120
                    and app_age is not None and -1 <= app_age <= 2
                    and file_time is not None and heartbeat >= file_time)
        if coherent and unknown_count == 1:
            evidence = "uncertain_with_fresh_heartbeat"
        else:
            failure = f"run_server.pid probe uncertain: pid={pid_text} count={unknown_count}"
    merged_state["pid_alive"] = True if state == "alive" and not failure else False if state == "absent" else None
    merged_state["pid_failure"] = failure
    merged_state["pid_evidence"] = evidence
    # Only safe metadata, never command stdout/stderr, image paths or arguments.
    safe = {"pid": pid_text, "state": state, "source": probe.get("source"), "checked_at": current.isoformat(),
            "query_error_type": probe.get("query_error_type"), "error_type": probe.get("error_type"),
            "unknown_count": unknown_count, "started_at": probe.get("started_at") or previous.get("started_at"),
            "pid_file_mtime": file_time.isoformat() if file_time else None, "evidence": evidence}
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=PID_PROBE_STATE_FILE.parent,
                                         prefix=".pid-probe-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(safe, handle, indent=2)
        os.replace(temporary, PID_PROBE_STATE_FILE)
    except OSError:
        merged_state["pid_failure"] = "run_server.pid probe state persistence failed"
        safe["error_type"] = "state_persistence_error"
    finally:
        if temporary and temporary.exists():
            temporary.unlink()
    if state != "alive" or probe.get("query_error_type") or failure:
        append_log("PID probe: " + json.dumps(safe, ensure_ascii=True))


def listener_pid(port):
    result = run_command(["netstat", "-ano"])
    for line in (result.stdout or "").splitlines():
        if f":{port}" not in line or "LISTENING" not in line.upper():
            continue
        parts = line.split()
        if parts:
            return parts[-1]
    return None


def file_age_minutes(path):
    if not path.exists():
        return None
    modified = datetime.fromtimestamp(path.stat().st_mtime)
    return (now() - modified).total_seconds() / 60


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def refresh_upload_snapshot(merged_state):
    """Read a stable pair without writing or importing the running server.

    Server JSON writes truncate in place. Retry brief partial/concurrent writes,
    but expose persistent corruption instead of reusing an old success snapshot.
    """
    health = state = None
    for attempt in range(3):
        try:
            health_text = HEALTH_STATUS_FILE.read_text(encoding="utf-8")
            state_text = STATE_FILE.read_text(encoding="utf-8")
            health = json.loads(health_text)
            state = json.loads(state_text)
            if (health_text == HEALTH_STATUS_FILE.read_text(encoding="utf-8")
                    and state_text == STATE_FILE.read_text(encoding="utf-8")):
                break
        except (OSError, ValueError):
            pass
        health = state = None
        if attempt < 2:
            time.sleep(0.02)
    if health is None:
        # A missing/corrupt document state must not hide a separately stable,
        # explicit upload_error in the server's health file.
        try:
            health_text = HEALTH_STATUS_FILE.read_text(encoding="utf-8")
            candidate = json.loads(health_text)
            if health_text == HEALTH_STATUS_FILE.read_text(encoding="utf-8"):
                health = candidate
        except (OSError, ValueError):
            pass
    valid_health = isinstance(health, dict) and isinstance(health.get("status"), str)
    valid_state = (isinstance(state, dict)
                   and all(isinstance(state.get(t), dict) for t in ("estimate", "ledger"))
                   and all(isinstance(item, dict) and isinstance(item.get("status"), str)
                           and isinstance(item.get("timestamps", {}), dict)
                           for t in ("estimate", "ledger") for item in state[t].values()))
    merged_state["health"] = health if valid_health else {}
    merged_state["upload_state"] = state if valid_state else None
    merged_state["now_ts"] = now()
    merged_state["upload_snapshot_errors"] = []
    if not valid_health:
        merged_state["upload_snapshot_errors"].append("health_status.json missing or invalid")
    if not valid_state:
        merged_state["upload_snapshot_errors"].append("v10_state.json missing or invalid; remaining_ready=unknown")
    remaining = (sum(item.get("status") == "READY" for t in ("estimate", "ledger")
                     for item in state[t].values()) if valid_state else None)
    merged_state["remaining_ready_count"] = remaining
    return merged_state


def upload_failure(merged_state):
    health = merged_state.get("health") or {}
    status = health.get("status")
    if status not in {"upload_started", "upload_error"}:
        return None, False
    remaining = merged_state.get("remaining_ready_count")
    suffix = f"status={status} remaining_ready={remaining if remaining is not None else 'unknown'}"
    # Explicit errors must be visible even if every document left READY already.
    if status == "upload_error":
        return f"upload not completed: {suffix}", False
    started = parse_iso(health.get("timestamp"))
    current = merged_state["now_ts"]
    if started is None:
        return f"upload not completed: {suffix}; upload timestamp invalid", False
    if (started - current).total_seconds() > CLOCK_SKEW_SEC:
        return f"upload not completed: {suffix}; upload clock ahead", False
    progress = started
    for items in (merged_state.get("upload_state") or {}).values():
        for item in items.values():
            completed = parse_iso((item.get("timestamps") or {}).get("COMPLETED"))
            if completed and completed >= started:
                if (completed - current).total_seconds() > CLOCK_SKEW_SEC:
                    return f"upload not completed: {suffix}; progress clock ahead", False
                progress = max(progress, completed)
    total_min = max(0, (current - started).total_seconds() / 60)
    idle_min = max(0, (current - progress).total_seconds() / 60)
    if total_min >= UPLOAD_MAX_MIN or idle_min >= UPLOAD_STALL_MIN:
        return f"upload not completed: {suffix} idle={idle_min:.1f}min total={total_min:.1f}min", False
    return None, True


def ready_stale_items():
    state = load_json(STATE_FILE) or {}
    stale = []
    cutoff = now() - timedelta(minutes=READY_STALE_MIN)
    for key, item in state.get("estimate", {}).items():
        if item.get("status") != "READY":
            continue
        ready_at = parse_iso((item.get("timestamps") or {}).get("READY"))
        if ready_at and ready_at < cutoff:
            stale.append({"key": key, "ready_at": ready_at.isoformat()})
    return stale


def is_recovery_window(current=None):
    current = current or now()
    # Scheduled start/stop and recovery share the daily operating window.
    # Legacy recovery-window environment settings must not restart a planned stop.
    return is_operating_time(current)


def minutes_since(start_ts, current=None):
    current = current or now()
    if not start_ts:
        return None
    return round((current - start_ts).total_seconds() / 60, 1)


def fetch_json(url, timeout_sec=5):
    with urllib.request.urlopen(url, timeout=timeout_sec) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def probe_edge_devtools_state(port=EDGE_PORT):
    state = {
        "port_open": False,
        "devtools_ok": False,
        "tabs": [],
        "youngrim_tabs": [],
        "error": None,
    }

    owner_pid = listener_pid(port)
    if not owner_pid:
        state["error"] = f"port {port} not listening"
        return state

    state["port_open"] = True
    try:
        version = fetch_json(f"http://127.0.0.1:{port}/json/version", timeout_sec=5)
        tabs = fetch_json(f"http://127.0.0.1:{port}/json/list", timeout_sec=5)
        if not isinstance(tabs, list):
            state["error"] = "json/list did not return a list"
            return state
        browser = str(version.get("Browser") or "")
        websocket_url = str(version.get("webSocketDebuggerUrl") or "")
        if not websocket_url or ("edge" not in browser.lower() and "edg/" not in browser.lower()):
            state["error"] = f"unexpected browser payload: {browser or 'missing Browser'}"
            return state

        state["tabs"] = [
            {"url": str(tab.get("url") or ""), "title": str(tab.get("title") or "")}
            for tab in tabs
        ]
        state["youngrim_tabs"] = [
            tab for tab in state["tabs"]
            if "door.yl.co.kr/oms/" in tab["url"]
        ]
        state["devtools_ok"] = True
        return state
    except Exception as exc:
        state["error"] = str(exc)
        return state


def check_login_status(devtools_state):
    youngrim_urls = [tab["url"] for tab in devtools_state.get("youngrim_tabs", [])]
    login_required = any(any(token in url for token in LOGIN_URL_TOKENS) for url in youngrim_urls)
    logged_in_candidate = any(any(token in url for token in LOGGED_IN_URL_TOKENS) for url in youngrim_urls)

    if login_required and not logged_in_candidate:
        return {
            "login_required": True,
            "browser_login_state": "login_page_only",
            "reason": "only login-style Youngrim tabs found",
        }
    if logged_in_candidate:
        return {
            "login_required": False,
            "browser_login_state": "logged_in_candidate",
            "reason": "main/list/doc Youngrim tab found",
        }
    return {
        "login_required": False,
        "browser_login_state": "unknown",
        "reason": "no decisive Youngrim tab pattern",
    }


def check_approval_status_via_attach(port=EDGE_PORT, require_youngrim=True, timeout_sec=20):
    if not ATTACH_PROBE_SCRIPT.exists():
        return {
            "attach_ok": False,
            "approval_required_suspected": False,
            "login_required": False,
            "probe_url": None,
            "probe_title": None,
            "matched_text": None,
            "error_type": "probe_unavailable",
            "error": f"missing {ATTACH_PROBE_SCRIPT.name}",
        }

    command = [
        sys.executable,
        "-X", "utf8",
        str(ATTACH_PROBE_SCRIPT),
        "--port",
        str(port),
        "--timeout-sec",
        "10",
        "--retries",
        "1",
        "--sleep-sec",
        "1",
    ]
    if require_youngrim:
        command.append("--require-youngrim")
    command.append("--dump-json")
    with tempfile.TemporaryDirectory() as directory:
        trace = Path(directory) / "stages.jsonl"
        command.extend(["--timing-log", str(trace)])
        launched = time.monotonic()
        result = run_command(command, timeout_sec=timeout_sec)
        stopped = time.monotonic()
        if getattr(result, "error_type", None) == "timeout":
            # Keep the alert signature independent of the per-run trace filename.
            result.stderr = f"Edge attach probe timed out after {timeout_sec} seconds"
            stopped = min(stopped, launched + timeout_sec)
        pending = None
        lines = read_text(trace).splitlines()
        if not lines and getattr(result, "error_type", None) == "timeout":
            append_log(f"attach_stage=probe_startup status=timeout seconds={timeout_sec:.3f}")
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue  # The child can be stopped during its final write.
            pending = event if event["status"] == "started" else None
            if pending is None:
                append_log(f"attach_stage={event['stage']} status={event['status']} seconds={event['seconds']:.3f}")
        if pending:
            reason = getattr(result, "error_type", "interrupted")
            append_log(f"attach_stage={pending['stage']} status={reason} seconds={stopped - pending['started']:.3f}")
    try:
        payload = json.loads((result.stdout or "").strip())
    except Exception as exc:
        if result.returncode != 0:
            return {
                "attach_ok": False,
                "approval_required_suspected": False,
                "login_required": False,
                "probe_url": None,
                "probe_title": None,
                "matched_text": None,
                "error_type": "selenium_attach_failed",
                "error": (result.stdout or result.stderr or "attach probe failed").strip()[:500],
            }
        return {
            "attach_ok": False,
            "approval_required_suspected": False,
            "login_required": False,
            "probe_url": None,
            "probe_title": None,
            "matched_text": None,
            "error_type": "invalid_probe_output",
            "error": f"invalid attach json: {exc}",
        }

    current_url = str(payload.get("current_url") or "")
    title = str(payload.get("title") or "")
    page_text = str(payload.get("page_text_excerpt") or "")

    if result.returncode != 0:
        return {
            "attach_ok": False,
            "approval_required_suspected": False,
            "login_required": any(token in current_url for token in LOGIN_URL_TOKENS),
            "probe_url": current_url or None,
            "probe_title": title or None,
            "matched_text": None,
            "error_type": str(payload.get("error_type") or "selenium_attach_failed"),
            "error": str(payload.get("error") or payload.get("message") or "attach probe failed")[:500],
        }

    matched_text = None
    approval_required_suspected = False
    for token in APPROVAL_TEXT_PATTERNS:
        if token in page_text:
            matched_text = token
            approval_required_suspected = True
            break
    if not approval_required_suspected:
        for token in APPROVAL_TITLE_PATTERNS:
            if token in title:
                matched_text = token
                approval_required_suspected = True
                break

    login_required = any(token in current_url for token in LOGIN_URL_TOKENS)

    return {
        "attach_ok": bool(payload.get("ok")),
        "approval_required_suspected": approval_required_suspected,
        "login_required": login_required,
        "probe_url": current_url or None,
        "probe_title": title or None,
        "matched_text": matched_text,
        "error_type": None,
        "error": None,
    }


def is_half_alive(runtime_state):
    return bool(runtime_state.get("edge_listener_pid")) and not bool(runtime_state.get("server_listener_pid"))


def collect_runtime_state():
    current = now()
    today = current.strftime("%Y%m%d")
    app_log = LOGS_DIR / f"app_{today}.json"
    pid_text = read_text(PID_FILE)
    pid_probe = probe_pid(pid_text) if pid_text else {"state": "absent", "source": "pid_file_missing"}
    pid_alive = True if pid_probe.get("state") == "alive" else False if pid_probe.get("state") == "absent" else None
    health = load_json(HEALTH_STATUS_FILE)
    health = dict(health) if isinstance(health, dict) else {}
    extensions = load_json(WATCHDOG_HEALTH_EXTENSIONS_FILE)
    if isinstance(extensions, dict):
        health.update({key: extensions[key] for key in HEALTH_EXTENSION_FIELDS if key in extensions})
    backend = "ego" if ego_oms.ENABLED else "edge"
    if pid_alive and str(health.get("pid")) == str(pid_text):
        backend = health.get("browser_backend", "edge")
    return {
        "now_ts": current,
        "today": today,
        "app_log_path": str(app_log),
        "app_log_name": app_log.name,
        "app_log_exists": app_log.exists(),
        "app_log_age_min": file_age_minutes(app_log) if app_log.exists() else None,
        "pid_file": pid_text,
        "pid_alive": pid_alive,
        "pid_probe": pid_probe,
        "pid_file_mtime": datetime.fromtimestamp(PID_FILE.stat().st_mtime) if PID_FILE.exists() else None,
        "server_listener_pid": listener_pid(SERVER_PORT),
        "browser_backend": backend,
        "edge_listener_pid": None if backend == "ego" else listener_pid(EDGE_PORT),
        "lock_file": read_text(LOCK_FILE),
        "health": health,
        "in_recovery_window": is_recovery_window(current),
    }


def merge_runtime_and_browser_state(runtime_state, browser_probe, login_state, approval_state):
    merged = dict(runtime_state)
    merged.update(
        {
            "devtools_ok": browser_probe.get("devtools_ok", False),
            "devtools_error": browser_probe.get("error"),
            "browser_tabs": browser_probe.get("tabs", []),
            "youngrim_tabs": browser_probe.get("youngrim_tabs", []),
            "browser_attach_ok": approval_state.get("attach_ok", False),
            "browser_login_state": login_state.get("browser_login_state", "unknown"),
            "login_required": bool(login_state.get("login_required") or approval_state.get("login_required")),
            "approval_required_suspected": approval_state.get("approval_required_suspected", False),
            "browser_last_probe_url": approval_state.get("probe_url"),
            "browser_last_probe_title": approval_state.get("probe_title"),
            "browser_probe_matched_text": approval_state.get("matched_text"),
            "browser_attach_error_type": approval_state.get("error_type"),
            "browser_attach_error": approval_state.get("error"),
        }
    )
    return merged


def latest_list_queries(log_path, since, until):
    latest = {}
    if not log_path:
        return latest
    try:
        with Path(log_path).open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if " actionable rows found (" not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                stamp = parse_iso(record.get("timestamp"))
                if not stamp or not since < stamp <= until:
                    continue
                match = re.match(
                    r"^\[Download\] (\d+) actionable rows found "
                    r"\(https?://door\.yl\.co\.kr/oms/(estimate|ledger)_list\.jsp(?:\?[^)]*)?\) filters=(.*)$",
                    record.get("message", ""),
                )
                if record.get("func") == "_download_from_page_impl" and match:
                    # An empty list is valid when the OMS date filter was rendered.
                    if int(match[1]) or re.search(r"'start_date': '\d{4}-\d{2}-\d{2}'", match[3]):
                        latest[match[2]] = max(stamp, latest.get(match[2], stamp))
    except OSError:
        pass
    return latest


def list_query_succeeded_since(log_path, since, until):
    return bool(since and latest_list_queries(log_path, since, until))


def update_timers(merged_state):
    previous = merged_state.get("health") if isinstance(merged_state.get("health"), dict) else {}
    current = merged_state["now_ts"]

    previous_server_down_since = parse_iso(previous.get("server_down_since"))
    previous_half_alive_since = parse_iso(previous.get("half_alive_since"))
    previous_attach_failures = int(previous.get("browser_consecutive_attach_failures") or 0)
    previous_attach_ok = previous.get("browser_attach_ok")
    listener_pids = [merged_state.get("server_listener_pid"), merged_state.get("edge_listener_pid")]
    if merged_state.get("browser_backend") == "ego":
        listener_pids = [merged_state.get("server_listener_pid"), "ego", merged_state.get("ego_pid")]
    merged_state["attach_listener_pids"] = listener_pids

    if merged_state.get("server_listener_pid"):
        server_down_since = None
    else:
        server_down_since = previous_server_down_since or current

    if is_half_alive(merged_state):
        half_alive_since = previous_half_alive_since or current
    else:
        half_alive_since = None

    if merged_state.get("browser_attach_ok"):
        attach_failures = 0
        last_attach_ok_at = current
        last_attach_fail_at = parse_iso(previous.get("browser_last_attach_fail_at"))
    else:
        if (previous_attach_ok is False and previous.get("attach_listener_pids") == listener_pids
                and not list_query_succeeded_since(merged_state.get("app_log_path"),
                                                   parse_iso(previous.get("browser_last_attach_fail_at")), current)):
            attach_failures = previous_attach_failures + 1
        else:
            attach_failures = 1
        last_attach_ok_at = parse_iso(previous.get("browser_last_attach_ok_at"))
        last_attach_fail_at = current

    merged_state["server_down_since"] = server_down_since
    merged_state["half_alive_since"] = half_alive_since
    merged_state["server_down_minutes"] = minutes_since(server_down_since, current)
    merged_state["half_alive_minutes"] = minutes_since(half_alive_since, current)
    merged_state["browser_consecutive_attach_failures"] = attach_failures
    merged_state["browser_last_attach_ok_at"] = last_attach_ok_at
    merged_state["browser_last_attach_fail_at"] = last_attach_fail_at


def persist_health_extensions(merged_state):
    # The server owns health_status.json and writes in place. Never race its
    # completion transition by rewriting that file from a watchdog process.
    base = {}
    base.update(
        {
            "browser_attach_ok": merged_state.get("browser_attach_ok"),
            "browser_attach_error_type": merged_state.get("browser_attach_error_type"),
            "browser_last_attach_ok_at": iso_or_none(merged_state.get("browser_last_attach_ok_at")),
            "browser_last_attach_fail_at": iso_or_none(merged_state.get("browser_last_attach_fail_at")),
            "browser_consecutive_attach_failures": merged_state.get("browser_consecutive_attach_failures"),
            "attach_listener_pids": merged_state.get("attach_listener_pids"),
            "browser_login_state": merged_state.get("browser_login_state"),
            "browser_approval_state": "suspected" if merged_state.get("approval_required_suspected") else "clear",
            "browser_last_probe_url": merged_state.get("browser_last_probe_url"),
            "browser_last_probe_title": merged_state.get("browser_last_probe_title"),
            "half_alive_since": iso_or_none(merged_state.get("half_alive_since")),
            "server_down_since": iso_or_none(merged_state.get("server_down_since")),
        }
    )
    WATCHDOG_HEALTH_EXTENSIONS_FILE.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")


def collect_failures_from_merged_state(merged_state):
    failures = list(merged_state.get("upload_snapshot_errors") or [])
    pid_text = merged_state.get("pid_file")
    server_listener = merged_state.get("server_listener_pid")
    edge_listener = merged_state.get("edge_listener_pid")
    app_log_age = merged_state.get("app_log_age_min")
    health = merged_state.get("health") if isinstance(merged_state.get("health"), dict) else {}
    upload_problem, upload_in_progress = upload_failure(merged_state)

    if not pid_text:
        failures.append("run_server.pid missing")
    elif "pid_failure" in merged_state:
        if merged_state["pid_failure"]:
            failures.append(merged_state["pid_failure"])
    elif merged_state.get("pid_alive") is False:
        failures.append(f"run_server.pid stale: pid={pid_text}")

    if not server_listener:
        failures.append(f"server port {SERVER_PORT} not listening")

    if is_half_alive(merged_state):
        failures.append(f"half-alive state: Edge port {EDGE_PORT} pid={edge_listener}, server port {SERVER_PORT} down")

    lock_text = merged_state.get("lock_file")
    lock_pid_alive = (merged_state.get("pid_alive") if lock_text == pid_text else
                      is_pid_alive(lock_text) if lock_text else False)
    health_time = parse_iso(health.get("timestamp"))
    health_is_fresh = bool(health_time and merged_state["now_ts"] - health_time <= timedelta(minutes=HEALTH_STALE_MIN))
    app_log_is_fresh = bool(app_log_age is not None and app_log_age <= APP_LOG_STALE_MIN)
    pid_problem = bool(pid_text and merged_state.get("pid_alive") is False)
    server_problem = not bool(server_listener)
    recovery_grace = recent_recovery_grace_state(merged_state["now_ts"])

    # A stale lock by itself can appear briefly during watchdog-triggered restarts.
    # Treat it as a failure only when another runtime signal also looks unhealthy.
    if (
        lock_text
        and lock_pid_alive is False
        and not recovery_grace["active"]
        and (pid_problem or server_problem or not app_log_is_fresh or not health_is_fresh)
    ):
        failures.append(f"v11.lock stale: pid={lock_text}")

    if not merged_state.get("app_log_exists"):
        failures.append(f"missing app log: {merged_state['app_log_name']}")
    elif app_log_age is not None and app_log_age > APP_LOG_STALE_MIN:
        failures.append(f"app log stale: {merged_state['app_log_name']} age={app_log_age:.1f}min")

    if not health:
        if "health_status.json missing or invalid" not in failures:
            failures.append("health_status.json missing or invalid")
    elif health_time and merged_state["now_ts"] - health_time > timedelta(minutes=HEALTH_STALE_MIN) and not upload_in_progress:
        age_min = (merged_state["now_ts"] - health_time).total_seconds() / 60
        failures.append(f"health_status stale: age={age_min:.1f}min status={health.get('status')}")

    if upload_problem:
        failures.append(upload_problem)
    if health and not health_time:
        failures.append("health_status timestamp missing or invalid")
    elif health_time and (health_time - merged_state["now_ts"]).total_seconds() > CLOCK_SKEW_SEC:
        failures.append("health_status clock ahead")

    for page in health.get("download_pages") or []:
        actionable = int(page.get("actionable_rows") or 0)
        accounted = int(page.get("downloaded") or 0) + int(page.get("skipped_existing") or 0) + int(page.get("missing_detail_url") or 0)
        if actionable > accounted:
            failures.append(f"unaccounted actionable rows: url={page.get('url')} actionable={actionable} accounted={accounted}")

    if merged_state.get("login_required"):
        failures.append("login_required: Youngrim browser is on login.jsp/returl")

    if merged_state.get("approval_required_suspected"):
        failures.append("approval_required_suspected: possible new-device/admin approval page")

    if merged_state.get("browser_backend") == "ego" and not merged_state.get("browser_attach_ok"):
        failures.append(f"Ego Lite probe failed: {merged_state.get('browser_attach_error')}")
    elif edge_listener and not merged_state.get("browser_attach_ok"):
        attach_error = str(merged_state.get("browser_attach_error") or "unknown attach failure")
        if merged_state.get("browser_attach_error_type") == "youngrim_tab_not_found":
            failures.append(f"edge attach probe found no usable Youngrim tab: {attach_error}")
        else:
            failures.append(f"edge Selenium attach failed on port {EDGE_PORT}: {attach_error}")

    # Use the same stable state snapshot, including ledger documents. While an
    # upload is demonstrably within its budget, READY age alone is not a failure.
    cutoff = merged_state["now_ts"] - timedelta(minutes=READY_STALE_MIN)
    stale_ready = []
    for items in (merged_state.get("upload_state") or {}).values():
        for item in items.values():
            ready_at = parse_iso((item.get("timestamps") or {}).get("READY"))
            if item.get("status") == "READY" and ready_at and ready_at < cutoff:
                stale_ready.append(item)
    if stale_ready and not upload_in_progress:
        failures.append(f"READY files stale: count={len(stale_ready)}")

    return failures


def should_block_force_restart(login_state, approval_state):
    if login_state.get("login_required"):
        return True, "login_required"
    if approval_state.get("approval_required_suspected"):
        return True, "approval_required_suspected"
    return False, ""


def should_force_restart(merged_state):
    if merged_state.get("browser_consecutive_attach_failures", 0) < ATTACH_FAILURE_THRESHOLD:
        return False, "attach_failures_below_threshold"
    if (merged_state.get("server_down_minutes") or 0) < SERVER_DOWN_RESTART_MIN:
        return False, "server_down_too_short"
    if is_half_alive(merged_state) and (merged_state.get("half_alive_minutes") or 0) < HALF_ALIVE_RESTART_MIN:
        return False, "half_alive_too_short"
    return True, "force_restart_threshold_met"


def is_recoverable_failure(failures):
    prefixes = (
        "run_server.pid missing",
        "run_server.pid stale",
        f"server port {SERVER_PORT} not listening",
        "half-alive state",
        "v11.lock stale",
        "missing app log",
        "health_status stale",
        "READY files stale",
        "upload not completed",
        "edge Selenium attach failed",
        "Ego Lite probe failed",
    )
    return any(item.startswith(prefixes) for item in failures)


def recovery_cooldown_active():
    state = load_json(WATCHDOG_RECOVERY_STATE_FILE) or {}
    last_attempt = parse_iso(state.get("last_attempt_at"))
    if not last_attempt:
        return False
    return now() - last_attempt < timedelta(minutes=RECOVERY_COOLDOWN_MIN)


def recent_recovery_grace_state(current=None):
    current = current or now()
    state = load_json(WATCHDOG_RECOVERY_STATE_FILE) or {}
    last_attempt = parse_iso(state.get("last_attempt_at"))
    if not last_attempt or not state.get("ok"):
        return {"active": False, "minutes_since": None, "reason": state.get("reason")}

    elapsed = current - last_attempt
    return {
        "active": elapsed < timedelta(minutes=RECOVERY_GRACE_MIN),
        "minutes_since": round(elapsed.total_seconds() / 60, 2),
        "reason": state.get("reason"),
    }


def decide_recovery_action(merged_state, failures, block_force_restart, block_reason):
    if not merged_state.get("in_recovery_window"):
        return {"action": "noop", "reason": "outside_operating_hours"}
    if not AUTO_RECOVER:
        return {"action": "alert_only", "reason": "disabled"}
    if not is_recoverable_failure(failures):
        return {"action": "alert_only", "reason": "not_recoverable"}
    if recovery_cooldown_active():
        return {"action": "alert_only", "reason": "cooldown"}
    if block_force_restart:
        return {"action": "alert_only", "reason": block_reason}

    if (merged_state.get("browser_backend") == "ego"
            and merged_state.get("browser_consecutive_attach_failures", 0) >= 2
            and not merged_state.get("browser_attach_ok")):
        return {"action": "restart_server_only", "reason": "ensure_ego_started"}

    if merged_state.get("server_listener_pid") and merged_state.get("browser_attach_ok"):
        return {"action": "noop", "reason": "healthy"}

    if not merged_state.get("server_listener_pid") and merged_state.get("browser_attach_ok"):
        return {"action": "restart_server_only", "reason": "edge_ok_server_down"}

    allow_force_restart, force_reason = should_force_restart(merged_state)
    if allow_force_restart:
        return {"action": "force_restart_edge", "reason": force_reason}

    if is_half_alive(merged_state):
        return {"action": "full_restart_clean", "reason": "half_alive_recoverable"}

    if not merged_state.get("server_listener_pid"):
        return {"action": "full_restart_clean", "reason": "server_down_recoverable"}

    return {"action": "alert_only", "reason": "unclassified_failure"}


def save_recovery_state(ok, reason, returncode=None):
    WATCHDOG_RECOVERY_STATE_FILE.write_text(
        json.dumps(
            {
                "last_attempt_at": now().isoformat(),
                "ok": ok,
                "reason": reason,
                "returncode": returncode,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def attempt_recovery(decision):
    if not is_recovery_window():
        append_log("recovery_skipped reason=outside_operating_hours")
        return False
    reason = decision["reason"]
    action = decision["action"]
    append_log(f"recovery_start action={action} reason={reason}")

    if action == "restart_server_only":
        fallback = run_command(["C:\\Windows\\System32\\schtasks.exe", "/Run", "/TN", "V10_AutoStart"])
        append_log(
            f"{action} returncode={fallback.returncode} stdout={fallback.stdout[-500:]} stderr={fallback.stderr[-500:]}"
        )
        ok = fallback.returncode == 0
        save_recovery_state(ok, reason, fallback.returncode)
        return ok

    if action in {"full_restart_clean", "force_restart_edge"}:
        result = run_command(["cmd", "/c", str(RESTART_CLEAN_BAT)], timeout_sec=RESTART_CLEAN_TIMEOUT_SEC)
        append_log(f"recovery_done returncode={result.returncode} stdout={result.stdout[-500:]} stderr={result.stderr[-500:]}")
        if result.returncode == 0:
            save_recovery_state(True, reason, result.returncode)
            return True

        if not is_recovery_window():
            append_log("recovery_fallback_skipped reason=outside_operating_hours")
            return False
        fallback = run_command(["C:\\Windows\\System32\\schtasks.exe", "/Run", "/TN", "V10_AutoStart"])
        append_log(
            "recovery_fallback_autostart "
            f"returncode={fallback.returncode} stdout={fallback.stdout[-500:]} stderr={fallback.stderr[-500:]}"
        )
        ok = fallback.returncode == 0
        save_recovery_state(ok, f"{reason}; fallback_autostart", fallback.returncode)
        return ok

    save_recovery_state(False, reason, None)
    return False


def should_send_alert(signature):
    state = load_json(WATCHDOG_STATE_FILE) or {}
    last_signature = state.get("signature")
    last_sent = parse_iso(state.get("last_sent_at"))
    if signature != last_signature:
        return True
    if not last_sent:
        return True
    return now() - last_sent >= timedelta(minutes=ALERT_COOLDOWN_MIN)


def save_alert_state(signature):
    WATCHDOG_STATE_FILE.write_text(
        json.dumps({"signature": signature, "last_sent_at": now().isoformat()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def send_alert(message):
    if not MONITOR_WEBAPP_URL:
        return False, "MONITOR_WEBAPP_URL empty"
    data = urllib.parse.urlencode(
        {"system": "youngrim_automation", "status": "abnormal", "message": message}
    ).encode("utf-8")
    try:
        with urllib.request.urlopen(MONITOR_WEBAPP_URL, data=data, timeout=20) as response:
            return True, response.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return False, str(exc)


def send_email_alert(message, failures, merged_state):
    if not ALERT_EMAIL_SCRIPT.exists():
        return False, f"missing {ALERT_EMAIL_SCRIPT.name}"

    latest = {}
    until = merged_state.get("now_ts") or now()
    for path in sorted(LOGS_DIR.glob("app_????????.json"), reverse=True):
        for kind, stamp in latest_list_queries(path, datetime.min, until).items():
            latest.setdefault(kind, stamp.strftime("%Y-%m-%d %H:%M:%S"))
        if len(latest) == 2:
            break
    subject = "[Youngrim Automation] Abnormal state"
    body_lines = [
        "Watchdog abnormal-state decision",
        "",
        f"{'Ego Lite' if merged_state.get('browser_backend') == 'ego' else 'Edge'} 연결 연속 실패 횟수: {merged_state.get('browser_consecutive_attach_failures', 0)}회",
        f"마지막 원장 조회 완료: {latest.get('ledger', '기록 없음')}",
        f"마지막 견적 조회 완료: {latest.get('estimate', '기록 없음')}",
        message,
        "",
        f"last_health_status={merged_state.get('health', {}).get('status')}",
        f"server_listener_pid={merged_state.get('server_listener_pid')}",
        f"edge_listener_pid={merged_state.get('edge_listener_pid')}",
        f"pid_file={merged_state.get('pid_file')}",
        f"app_log_age_min={merged_state.get('app_log_age_min')}",
        f"browser_login_state={merged_state.get('browser_login_state')}",
        f"approval_required_suspected={merged_state.get('approval_required_suspected')}",
        f"browser_last_probe_url={merged_state.get('browser_last_probe_url')}",
        f"browser_last_probe_title={merged_state.get('browser_last_probe_title')}",
        "",
        "failures:",
        *[f"- {item}" for item in failures],
    ]
    body = "\n".join(body_lines)[:4000]

    result = run_command(
        [
            sys.executable,
            str(ALERT_EMAIL_SCRIPT),
            "--system",
            "Youngrim Automation",
            "--status",
            "Abnormal",
            "--subject",
            subject,
            "--message",
            body,
        ]
    )
    detail = f"returncode={result.returncode} stdout={result.stdout[-500:]} stderr={result.stderr[-500:]}"
    return result.returncode == 0, detail


def append_log(line):
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    path = LOGS_DIR / f"watchdog_{now().strftime('%Y%m%d')}.log"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"[{now().isoformat(timespec='seconds')}] {line}\n")


def main():
    parser = argparse.ArgumentParser(description="Youngrim automation watchdog")
    parser.add_argument("--no-alert", action="store_true", help="Only print/check, do not send alert")
    args = parser.parse_args()

    if not is_recovery_window():
        message = "OK: outside_operating_hours (daily 06:00-17:00); monitoring and recovery skipped"
        append_log(message)
        print(message)
        return 0

    runtime_state = collect_runtime_state()
    using_ego = runtime_state.get("browser_backend") == "ego"
    browser_probe = {} if using_ego else probe_edge_devtools_state()
    if using_ego:
        approval_state = ego_oms.watchdog_probe()
        runtime_state["ego_pid"] = ego_oms.browser_pid()
        if approval_state.get("probe_url"):
            browser_probe = {"devtools_ok": True, "youngrim_tabs": [{"url": approval_state["probe_url"]}]}
    else:
        approval_state = check_approval_status_via_attach(require_youngrim=True) if runtime_state.get("edge_listener_pid") else {
        "attach_ok": False,
        "approval_required_suspected": False,
        "login_required": False,
        "probe_url": None,
        "probe_title": None,
        "matched_text": None,
        "error_type": "port_not_listening",
        "error": "port not listening",
    }

    login_state = check_login_status(browser_probe)
    merged_state = merge_runtime_and_browser_state(runtime_state, browser_probe, login_state, approval_state)
    update_timers(merged_state)
    persist_health_extensions(merged_state)
    refresh_upload_snapshot(merged_state)
    validate_pid_evidence(merged_state)
    failures = collect_failures_from_merged_state(merged_state)

    # Probes may have started before closing time and finished afterwards.
    if not is_recovery_window():
        append_log("OK: outside_operating_hours after probes; alert and recovery skipped")
        return 0

    context = {
        "browser_backend": merged_state.get("browser_backend"),
        "ego_pid": merged_state.get("ego_pid"),
        "pid_file": merged_state.get("pid_file"),
        "pid_alive": merged_state.get("pid_alive"),
        "pid_probe_version": 2,
        "pid_probe_source": merged_state.get("pid_probe", {}).get("source"),
        "pid_evidence": merged_state.get("pid_evidence"),
        "server_listener_pid": merged_state.get("server_listener_pid"),
        "edge_listener_pid": merged_state.get("edge_listener_pid"),
        "app_log": merged_state.get("app_log_path"),
        "app_log_age_min": merged_state.get("app_log_age_min"),
        "health_status": merged_state.get("health", {}).get("status"),
        "remaining_ready_count": merged_state.get("remaining_ready_count"),
        "browser_login_state": merged_state.get("browser_login_state"),
        "approval_required_suspected": merged_state.get("approval_required_suspected"),
        "browser_attach_ok": merged_state.get("browser_attach_ok"),
        "browser_consecutive_attach_failures": merged_state.get("browser_consecutive_attach_failures"),
        "server_down_minutes": merged_state.get("server_down_minutes"),
        "half_alive_minutes": merged_state.get("half_alive_minutes"),
        "browser_last_probe_url": merged_state.get("browser_last_probe_url"),
        "browser_last_probe_title": merged_state.get("browser_last_probe_title"),
    }
    recovery_grace = recent_recovery_grace_state(merged_state["now_ts"])
    context["recovery_grace_active"] = recovery_grace["active"]
    context["recovery_grace_minutes_since"] = recovery_grace["minutes_since"]
    context["recent_recovery_reason"] = recovery_grace["reason"]

    if not failures:
        message = "OK: watchdog check passed"
        append_log(message)
        print(message)
        print(json.dumps(context, ensure_ascii=False, indent=2))
        return 0

    message = " | ".join(failures)
    signature = "\n".join(sorted(failures))
    append_log(f"FAIL: {message}")
    print("FAIL")
    print(message)
    print(json.dumps(context, ensure_ascii=False, indent=2))

    block_force_restart, block_reason = should_block_force_restart(login_state, approval_state)
    decision = decide_recovery_action(merged_state, failures, block_force_restart, block_reason)

    if args.no_alert:
        append_log("alert_and_recovery_skipped=no_alert")
        append_log(f"recovery_skipped reason={decision['reason']}")
        return 2

    if recovery_grace["active"] and decision["action"] in {"noop", "alert_only"}:
        append_log(
            "alert_suppressed=recovery_grace "
            f"minutes_since={recovery_grace['minutes_since']} reason={recovery_grace['reason']}"
        )
        return 2

    should_alert = decision["action"] != "noop_with_counter" and should_send_alert(signature)
    # Also revalidate when alerts are on cooldown: recovery must not use an old
    # upload failure. Runtime/browser failures remain independently actionable.
    refresh_upload_snapshot(merged_state)
    if merged_state.get("pid_failure"):
        # Reconfirm a negative/uncertain identity immediately before any alert
        # or recovery, rather than reusing the pre-browser process query.
        merged_state["pid_probe"] = probe_pid(merged_state.get("pid_file"))
        merged_state["server_listener_pid"] = listener_pid(SERVER_PORT)
        validate_pid_evidence(merged_state)
    failures = collect_failures_from_merged_state(merged_state)
    if not failures:
        append_log("OK: latest state cleared failures before alert")
        return 0
    message = " | ".join(failures)
    signature = "\n".join(sorted(failures))
    context["health_status"] = merged_state.get("health", {}).get("status")
    context["remaining_ready_count"] = merged_state.get("remaining_ready_count")
    decision = decide_recovery_action(merged_state, failures, block_force_restart, block_reason)
    attach_prefixes = (
        "Ego Lite probe failed:",
        "edge Selenium attach failed on port ",
        "edge attach probe found no usable Youngrim tab:",
    )
    if (all(item.startswith(attach_prefixes) for item in failures)
            and merged_state.get("browser_consecutive_attach_failures", 0) < 2):
        append_log("alert_suppressed=first_attach_failure awaiting_next_check")
        return 2
    if should_alert:
        ok, response = send_alert(message[:1500])
        append_log(f"alert_sent={ok} response={response[:500]}")
        mail_ok, mail_detail = send_email_alert(message[:1500], failures, merged_state)
        append_log(f"alert_email_sent={mail_ok} response={mail_detail[:500]}")
        save_alert_state(signature)
    elif decision["action"] == "noop_with_counter":
        append_log("alert_suppressed=outside_window_attach_fail_grace")
    else:
        append_log("alert_suppressed=cooldown")

    if decision["action"] in {"restart_server_only", "full_restart_clean", "force_restart_edge"}:
        recovery_ok = attempt_recovery(decision)
        print(f"recovery_attempted={recovery_ok}")
    elif decision["action"] not in {"noop", "noop_with_counter"}:
        append_log(f"recovery_skipped reason={decision['reason']}")

    return 2


if __name__ == "__main__":
    sys.exit(main())
