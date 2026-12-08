import argparse
import json
import re
import sys
import time
from urllib.request import urlopen
from urllib.parse import urlsplit
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import NoSuchWindowException
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.edge.service import Service as EdgeService


def _find_local_msedgedriver(build):
    cache_root = Path.home() / ".cache" / "selenium" / "msedgedriver" / "win64"
    if not cache_root.exists():
        return None

    candidates = [p for p in cache_root.glob(f"{build}.*/msedgedriver.exe")
                  if p.parent.name.rpartition(".")[2].isdigit()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: int(p.parent.name.rpartition(".")[2]))


class StageTimer:
    def __init__(self, path=None):
        self.path = path
        self.stage = None

    def start(self, stage):
        self.finish()
        self.stage = stage
        self.started = time.monotonic()
        self.record("started")

    def record(self, status):
        if self.path:
            with self.path.open("a", encoding="utf-8") as stream:
                print(json.dumps(dict(stage=self.stage, status=status, started=self.started,
                                      seconds=round(time.monotonic() - self.started, 3))), file=stream)

    def finish(self, status="finished"):
        if self.stage:
            self.record(status)
            self.stage = None


class ProbeService(EdgeService):
    def start(self):
        super().start()
        self.timer.start("edge_connect")


def _create_driver(options, timer):
    def connect(path=None):
        timer.start("driver_start")
        try:
            service = ProbeService(executable_path=path)
            service.timer = timer
            driver = webdriver.Edge(service=service, options=options)
        except Exception:
            timer.finish("failed")
            raise
        timer.finish()
        return driver

    address = options.experimental_options["debuggerAddress"]
    timer.start("edge_devtools")
    try:
        with urlopen(f"http://{address}/json/version", timeout=3) as response:
            browser = json.load(response).get("Browser", "")
    except Exception:
        timer.finish("failed")
        raise
    timer.finish()
    version = re.search(r"/(\d+\.\d+\.\d+)\.\d+$", browser)
    cached = _find_local_msedgedriver(version[1]) if version else None
    if cached:
        try:
            return connect(str(cached))
        except Exception:
            pass
    return connect()


def select_youngrim_tab(driver, port):
    """Select the OMS page without activating Edge's internal or worker targets."""
    with urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as response:
        targets = json.load(response)
    for target in targets:
        if not isinstance(target, dict) or target.get("type") != "page":
            continue
        url = urlsplit(target.get("url", ""))
        if url.hostname == "door.yl.co.kr" and url.path.startswith("/oms/"):
            try:
                driver.switch_to.window(target["id"])
                return True
            except NoSuchWindowException:
                continue
    return False


def probe_details(port, timeout_sec, require_youngrim, timer=None):
    timer = timer or StageTimer()
    last_error = None
    driver = None
    for debugger_host in ("127.0.0.1", "localhost", "[::1]"):
        options = EdgeOptions()
        options.add_experimental_option("debuggerAddress", f"{debugger_host}:{port}")
        try:
            driver = _create_driver(options, timer)
            break
        except Exception as exc:
            last_error = exc

    if driver is None:
        raise last_error

    try:
        timer.start("youngrim_tab_check")
        selected = require_youngrim and select_youngrim_tab(driver, port)
        driver.set_page_load_timeout(timeout_sec)
        driver.set_script_timeout(timeout_sec)

        if require_youngrim and not selected:
            for handle in driver.window_handles:
                try:
                    driver.switch_to.window(handle)
                    if "door.yl.co.kr/oms/" in str(driver.current_url or ""):
                        break
                except NoSuchWindowException:
                    continue

        current_url = str(driver.current_url or "")
        title = str(driver.title or "")
        page_text_excerpt = driver.execute_script(
            "return (document.body?.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 2000)"
        )

        if require_youngrim and "door.yl.co.kr/oms/" not in current_url:
            timer.finish("failed")
            return {
                "ok": False,
                "error_type": "youngrim_tab_not_found",
                "message": f"attached but unexpected url={current_url or 'blank'} title={title or 'blank'}",
                "current_url": current_url or None,
                "title": title or None,
                "page_text_excerpt": page_text_excerpt,
            }

        return {
            "ok": True,
            "error_type": None,
            "message": f"attach ok url={current_url or 'blank'} title={title or 'blank'}",
            "current_url": current_url or None,
            "title": title or None,
            "page_text_excerpt": page_text_excerpt,
        }
    except Exception:
        timer.finish("failed")
        raise
    finally:
        timer.finish()
        try:
            driver.quit()
        except Exception:
            pass


def probe(port, timeout_sec, require_youngrim):
    details = probe_details(port, timeout_sec, require_youngrim)
    return details["ok"], details["message"]


def main():
    parser = argparse.ArgumentParser(description="Probe Selenium attach against an existing Edge debugger session")
    parser.add_argument("--port", type=int, default=9333)
    parser.add_argument("--timeout-sec", type=float, default=15.0)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--sleep-sec", type=float, default=2.0)
    parser.add_argument("--require-youngrim", action="store_true")
    parser.add_argument("--dump-json", action="store_true")
    parser.add_argument("--timing-log", type=Path)
    args = parser.parse_args()

    retries = max(1, args.retries)
    last_error = "unknown"
    last_payload = None

    for attempt in range(1, retries + 1):
        try:
            payload = probe_details(args.port, args.timeout_sec, args.require_youngrim, StageTimer(args.timing_log))
            payload["attempt"] = attempt
            last_payload = payload
            if payload["ok"]:
                if args.dump_json:
                    print(json.dumps(payload, ensure_ascii=False))
                else:
                    print(f"OK attempt={attempt} {payload['message']}")
                return 0
            last_error = payload["message"]
        except Exception as exc:
            last_error = str(exc)
            last_payload = {
                "ok": False,
                "error_type": "selenium_attach_failed",
                "attempt": attempt,
                "error": last_error,
            }

        if attempt < retries:
            time.sleep(args.sleep_sec)

    if args.dump_json:
        payload = last_payload or {"ok": False, "error": last_error}
        payload.setdefault("ok", False)
        payload.setdefault("message", last_error)
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(f"FAIL {last_error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
