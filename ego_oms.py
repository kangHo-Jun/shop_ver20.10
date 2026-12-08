"""Youngrim's interactive-user Ego Lite adapter and scheduler readiness probe."""
import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urlsplit


MAIN = "http://door.yl.co.kr/oms/main.jsp"
ROOT = Path(__file__).resolve().parent
ENABLED = (ROOT / "ego.enabled").is_file()


def read_page(url, *, include_html=False):
    target = urlsplit(url)
    if target.scheme not in {"http", "https"} or target.hostname != "door.yl.co.kr" or not target.path.startswith("/oms/"):
        raise ValueError("Unexpected Youngrim document URL")
    cli = shutil.which("ego-browser") or str(Path.home() / ".local/share/ego/active_version_dir/ego-browser.exe")
    script = """
const task = await taskSpace('Youngrim OMS ' + process.pid);
try {
    const page = task.page('p1');
    await page.goto(URL_ARG);
    const doc = await page.evaluate(withHtml => ({
        url: location.href, title: document.title,
        login: [...document.querySelectorAll('input[type=password]')].some(
            input => input.getClientRects().length && !input.id.startsWith('pwchg_')
        ) || /로그인 후 이용/.test(document.body.innerText),
        approval: /관리자 승인|기기 인증이 필요/.test(document.body.innerText),
        html: withHtml ? document.documentElement.outerHTML : ''
    }), HTML_ARG);
    console.log('OMS_RESULT=' + Buffer.from(JSON.stringify(doc)).toString('base64'));
} finally {
    await task.finish({keep: []});
}
""".replace("URL_ARG", json.dumps(url)).replace("HTML_ARG", json.dumps(include_html))
    # The Windows CLI sends console.log to stderr. Feed source and EOF together.
    # A descendant retaining a pipe handle must not prolong communicate() on Windows.
    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as output:
        source.write(script.encode())
        source.seek(0)
        result = subprocess.run([cli, "nodejs"], stdin=source, stdout=output,
                                stderr=subprocess.STDOUT, timeout=40, creationflags=subprocess.CREATE_NO_WINDOW)
        output.seek(0)
        lines = output.read().splitlines()
    for line in lines:
        if result.returncode == 0 and line.startswith(b"OMS_RESULT="):
            return json.loads(base64.b64decode(line.partition(b"=")[2], validate=True))
    error = next((s for s in reversed(lines) if s.strip() and not s.startswith(b"OMS_RESULT=")), b"no result")
    raise RuntimeError("Ego Lite probe failed: " + error[:240].decode(errors="replace"))


def check_document(doc, url):
    if doc["approval"] or doc["login"] or urlsplit(doc["url"]).path != urlsplit(url).path or urlsplit(doc["url"]).hostname != "door.yl.co.kr":
        raise ConnectionError("Youngrim OMS authentication or requested document unavailable")


class EgoBrowser:
    def get(self, url):
        doc = read_page(url, include_html=True)
        check_document(doc, url)
        self.current_url = doc["url"]
        self.page_source = doc["html"]


def watchdog_probe():
    try:
        doc = read_page(MAIN)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"attach_ok": False, "error": str(exc), "error_type": "ego_probe_failed"}
    return {"attach_ok": True, "probe_url": doc["url"], "probe_title": doc["title"],
            "login_required": doc["login"] or doc["url"].split("?")[0] != MAIN,
            "approval_required_suspected": doc["approval"]}


def browser_pid():
    command = ("Get-CimInstance Win32_Process -Filter \"Name='ego.exe'\" | "
               "Where-Object { $_.SessionId -eq (Get-Process -Id $PID).SessionId "
               "-and $_.CommandLine -and $_.CommandLine -notmatch '--type=' } | "
               "Select-Object -First 1 -ExpandProperty ProcessId")
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-Command", command],
                                capture_output=True, timeout=8)
        return int(result.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def ensure_started():
    # Opening the installed application is idempotent in the scheduler's user session.
    exe = Path(os.environ["ProgramFiles"]) / "Citro Labs/ego lite/Application/ego.exe"
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    subprocess.Popen([str(exe), "--no-startup-window"], startupinfo=startup,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for attempt in range(2):
        try:
            doc = read_page(MAIN)
            break
        except (RuntimeError, subprocess.TimeoutExpired):
            if attempt:
                raise
            time.sleep(2)
    check_document(doc, MAIN)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", action="store_true")
    if parser.parse_args().start:
        ensure_started()
    else:
        check_document(read_page(MAIN), MAIN)
    print("Ego Lite: Youngrim OMS ready")
