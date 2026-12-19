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
    """Reads .env. If a key is written twice, the LAST line wins (and a warning says so). Values already in the real environment win over the file."""
    if not os.path.exists(path):
        return
    vals, where = {}, {}
    for no, line in enumerate(open(path, encoding="utf-8"), 1):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        where.setdefault(k, []).append(no)
        vals[k] = v.strip().strip('"').strip("'")
    for k, v in vals.items():
        os.environ.setdefault(k, v)
    for k, nos in where.items():
        if len(nos) > 1:
            print(f"[config] WARNING: {k} is written {len(nos)} times in .env (lines {', '.join(map(str, nos))}) - the LAST one is used. Delete the others.", file=sys.stderr)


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
import collections as _collections
LOG_RING = _collections.deque(maxlen=4000)


_log_seq = [0]


def _ring_add(line: str) -> None:
    with _log_lock:
        for part in str(line).split("\n"):
            _log_seq[0] += 1
            LOG_RING.append((_log_seq[0], part))


def log_tail(after: int = 0, n: int = 300) -> dict:
    """Lines held in memory for the dashboard terminal: newer than `after`, at most n."""
    with _log_lock:
        rows = [(i, t) for i, t in LOG_RING if i > after]
    rows = rows[-n:]
    return {"last": _log_seq[0], "lines": [{"i": i, "t": t} for i, t in rows]}


def _write_file(line: str) -> None:
    _ring_add(line)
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


def env_set(key: str, value: str, path: str = "") -> None:
    """Change ONE line of .env (or add it) and keep every other line, comment and secret exactly as it is.
    The previous file is kept as .env.bak. The running program sees the new value at once."""
    path = path or os.environ.get("ENV_FILE") or os.path.join(HERE, ".env")
    lines = open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []
    idx = [i for i, ln in enumerate(lines) if ln.strip().startswith(key + "=")]
    out, done = [], bool(idx)
    for i, ln in enumerate(lines):
        out.append(f"{key}={value}" if idx and i == idx[-1] else ln)       # the last occurrence is the one that counts
    if not done:
        out.append(f"{key}={value}")
    if os.path.exists(path):
        try:
            import shutil
            shutil.copy2(path, path + ".bak")
        except OSError:
            pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    try:
        if os.path.exists(path):
            os.chmod(tmp, os.stat(path).st_mode & 0o777)
    except OSError:
        pass
    os.replace(tmp, path)
    os.environ[key] = value
