"""Adapters for existing result logs and executable commands."""
import hashlib
import json
import os
import re
import signal
import subprocess
import time

from .store import observe, transaction

# Read in bounded batches. The anchor detects in-place truncation and regrowth.
BATCH = 1024 * 1024


def position(stream, offset):
    stream.seek(max(0, offset - 64))
    anchor = hashlib.sha256(stream.read(min(offset, 64))).hexdigest()
    stat = os.fstat(stream.fileno())
    return [stat.st_dev, stat.st_ino, offset, anchor]


def initial_cursor(path):
    with open(path, "rb") as stream:
        return position(stream, stream.seek(0, 2))


def poll_log(db, name):
    with transaction(db):
        job = db.execute("SELECT * FROM jobs WHERE name=? AND kind='log'", (name,)).fetchone()
        if not job:
            return
        cfg = json.loads(job["config"])
        now = time.time()
        try:
            with open(cfg["path"], "rb") as stream:
                cursor = json.loads(job["cursor"])
                offset = cursor[2]
                if position(stream, offset) != cursor:
                    offset = 0
                stream.seek(offset)
                chunk = stream.read(BATCH)
                end = chunk.rfind(b"\n") + 1
                if not end and len(chunk) == BATCH:
                    raise ValueError("log line exceeds 1 MiB")
                heartbeat = job["heartbeat"]
                for line in chunk[:end].decode(errors="replace").splitlines():
                    failed = re.search(cfg["failure"], line)
                    if failed or re.search(cfg["success"], line):
                        observe(db, name, not failed, "failure marker in log" if failed else "success marker in log", now)
                        heartbeat = now
                cursor = position(stream, offset + end)
                db.execute("UPDATE jobs SET cursor=?, heartbeat=? WHERE name=?",
                           (json.dumps(cursor), heartbeat, name))
                if cfg["stale"] and now - heartbeat >= cfg["stale"]:
                    observe(db, name, False, "no result within the configured silence limit", now)
        except (OSError, ValueError) as exc:
            observe(db, name, False, f"log check failed: {exc}", now)


def run_command(db, name):
    job = db.execute("SELECT * FROM jobs WHERE name=? AND kind='command'", (name,)).fetchone()
    if not job:
        raise ValueError("unknown command job")
    cfg = json.loads(job["config"])
    try:
        proc = subprocess.Popen(cfg["argv"], cwd=cfg["cwd"], start_new_session=os.name == "posix")
        try:
            code = proc.wait(timeout=cfg["timeout"])
            detail = f"exit status {code}"
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.wait()
            code, detail = 1, "command timed out"
    except OSError as exc:
        code, detail = 1, f"launch failed: {exc}"
    with transaction(db):
        current = db.execute("SELECT config,heartbeat FROM jobs WHERE name=?", (name,)).fetchone()
        if current and tuple(current) == (job["config"], job["heartbeat"]):
            observe(db, name, code == 0, detail, time.time())
    return 0 if code == 0 else 1
