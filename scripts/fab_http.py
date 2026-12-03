from contextlib import closing, contextmanager
from datetime import timezone
from email.utils import parsedate_to_datetime
import fcntl
from os import getuid
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
from time import sleep, time as clock


ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I | re.ASCII)
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")
FAB = "https://www.fab.com"
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def fetch(url, cookies=None):
    with tempfile.TemporaryDirectory() as folder:
        headers = Path(folder) / "headers"
        body = Path(folder) / "body"
        result = subprocess.run(
            ["curl", "-q", "--silent", "--show-error", "--compressed", "--proto", "=https",
             "--connect-timeout", "10", "--max-time", "25", "--max-filesize", "3000000",
             "--dump-header", str(headers), "--output", str(body), "--write-out", "%{http_code}",
             "--user-agent", USER_AGENT,
             "--header", "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
             *(["--cookie", str(cookies.resolve())] if cookies else []),
             "--header", "Accept-Language: en-US,en;q=0.9", url],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        response_headers = {}
        if headers.exists():
            for line in headers.read_text(encoding="iso-8859-1").splitlines():
                if line.startswith("HTTP/"):
                    response_headers.clear()
                elif ":" in line:
                    key, value = line.split(":", 1)
                    response_headers[key.lower()] = value.strip()
        status = int(result.stdout) if result.stdout.isdecimal() else 0
        html = body.read_text(encoding="utf-8", errors="replace") if body.exists() else ""
        return status, response_headers, html, result.returncode, result.stderr.strip()


def retry_delay(value):
    if value and value.isascii() and value.isdecimal() and len(value) < 12:
        return max(5, int(value))
    if value:
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(5, retry_at.timestamp() - clock())
        except (ValueError, OverflowError, TypeError):
            pass
    return 15 * 60


def get_state(db, key, default):
    row = db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_state(db, key, value):
    with db:
        db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, str(value)))


def wait_until(deadline):
    while True:
        remaining = deadline - clock()
        if remaining <= 0:
            return
        sleep(min(remaining, 60))


@contextmanager
def session(cookies, interval):
    if cookies and not cookies.is_file():
        raise ValueError("cookie file does not exist")
    rate_dir = Path(tempfile.gettempdir()) / f"fab-metadata-updater-{getuid()}"
    rate_dir.mkdir(mode=0o700, exist_ok=True)
    with (rate_dir / "run.lock").open("a") as lock, closing(sqlite3.connect(rate_dir / "rate.sqlite3")) as rate:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("another Fab updater is running") from error
        rate.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        def request(url):
            limited = False
            retries = 0
            while True:
                wait_until(max(float(get_state(rate, "last_request", 0)) + interval,
                               float(get_state(rate, "cooldown_until", 0))))
                set_state(rate, "last_request", clock())
                status, headers, body, code, error = fetch(url, cookies)
                if status in (401, 403) or headers.get("cf-mitigated") == "challenge":
                    raise PermissionError("Fab access blocked")
                if status == 429:
                    delay = retry_delay(headers.get("retry-after"))
                    set_state(rate, "cooldown_until", clock() + delay)
                    print(f"Rate limited. Cooldown {delay:.0f}s.", flush=True)
                    if limited:
                        raise PermissionError("repeated rate limit")
                    limited = True
                    continue
                if code in (6, 7, 18, 28, 52, 55, 56) or 500 <= status < 600:
                    if retries < 2:
                        retries += 1
                        print(f"Retry {retries}/2 (HTTP {status}, curl {code})", flush=True)
                        wait_until(clock() + 5 * 2 ** retries)
                        continue
                if code:
                    raise OSError(f"curl failed ({code}): {error}")
                return status, headers, body
        yield request
