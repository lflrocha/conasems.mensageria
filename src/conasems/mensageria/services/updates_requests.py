"""Fila local limitada a uma consulta; nenhum comando é recebido da interface."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import time

from . import package_updates as updates

ROOT = updates.STATE.parent
COOLDOWN = 300
MAX_RUN = 1500
MAX_WAIT = 120


def _run_state(root, now):
    try:
        data = updates.read(root / "run.json")
    except FileNotFoundError:
        return None
    if (not isinstance(data, dict) or data.get("state") not in ("running","ok","error")
            or type(data.get("at")) is not int or not 0 < data["at"] <= now+300):
        raise updates.QueryError("format")
    return data


def _pending(root):
    try:
        info = (root/"request.pending").lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise updates.QueryError("format")
    return info.st_mtime


@contextmanager
def _lock(root, *, blocking=False):
    fd = os.open(root/"request.lock", os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise updates.QueryError("format")
        fcntl.flock(fd, fcntl.LOCK_EX|(0 if blocking else fcntl.LOCK_NB))
        yield
    finally:
        os.close(fd)


def status(root=None, now=None):
    root = ROOT if root is None else Path(root)
    now = time.time() if now is None else now
    try:
        state = _run_state(root, now)
        pending = _pending(root)
        if pending is not None:
            return "queued" if -300 <= now-pending <= MAX_WAIT else "delayed"
        if state:
            age = now-state["at"]
            if state["state"]=="running":
                return "running" if age <= MAX_RUN else "interrupted"
            if state["state"]=="error":
                return "error_wait" if age < COOLDOWN else "error"
            if age < COOLDOWN:
                return "cooldown"
        return "ready"
    except (OSError, ValueError, TypeError, updates.QueryError):
        return "unavailable"


def request_refresh(root=None, now=None):
    root = ROOT if root is None else Path(root)
    now = time.time() if now is None else now
    try:
        with _lock(root):
            state = status(root, now)
            if state not in ("ready","error","interrupted"):
                return state
            fd=os.open(root/"request.pending",os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            os.close(fd)
            return "requested"
    except BlockingIOError:
        return "running"
    except (OSError, ValueError, TypeError, updates.QueryError):
        return "unavailable"


def execute(collect, publish, failed, root=None, clock=None):
    """Serializa execução periódica, manual e acionada por PathExists."""
    root = ROOT if root is None else Path(root)
    clock = time.time if clock is None else clock
    with _lock(root, blocking=True):
        updates.publish({"state":"running","at":int(clock())},root/"run.json")
        (root/"request.pending").unlink(missing_ok=True)
        state="error"
        try:
            data=collect()
            publish(data)
            state="error" if failed(data) else "ok"
            return data
        finally:
            updates.publish({"state":state,"at":int(clock())},root/"run.json")
