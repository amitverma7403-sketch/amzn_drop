"""
common.py - settings loader + logging, shared by every other file.

* reads .env next to the program (values already set in the real environment win)
* log(): prints to the screen AND appends to tracker.log. The log is capped at 16 MB in total:
  when tracker.log reaches 8 MB it becomes tracker.log.1 (the previous .1 is deleted), so at most 16 MB of history is kept.
"""
import datetime
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_env(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env(os.path.join(HERE, ".env"))


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_f(name: str, default: float) -> float:
    try:
        return float(env(name, str(default)))
    except ValueError:
        return default


IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

LOG_FILE = env("LOG_FILE", os.path.join(HERE, "tracker.log"))
LOG_MAX_MB = env_f("LOG_MAX_MB", 16)             # total size kept on disk (current file + one backup)
_log_lock = threading.Lock()


def _write_file(line: str) -> None:
    if not LOG_FILE or LOG_FILE.lower() in ("off", "none"):
        return
    try:
        with _log_lock:
            half = int(LOG_MAX_MB * 1024 * 1024 / 2)
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) >= half:
                backup = LOG_FILE + ".1"
                if os.path.exists(backup):
                    os.remove(backup)
                os.replace(LOG_FILE, backup)
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass                                     # never let logging crash the tracker


def log(msg: str) -> None:
    line = f"{datetime.datetime.now(IST):%d %b %H:%M:%S} | {msg}"
    try:
        print(line, flush=True)
    except (UnicodeEncodeError, OSError):
        print(line.encode("ascii", "replace").decode(), flush=True)
    _write_file(line)


def log_exception(where: str) -> None:
    """Writes the current exception's traceback to the log file (and one line to the screen)."""
    import traceback
    log(f"[error] {where}: {sys.exc_info()[1]!r}")
    _write_file(traceback.format_exc().rstrip())