"""CLI entry point. Cron or another scheduler controls polling and execution."""
import argparse
import os
import re
import smtplib
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from . import jobs, mail, store

STAMP = r"^\S+\s+"


def positive(value):
    value = int(value)
    if value < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def parser():
    cli = argparse.ArgumentParser(prog="noroshi")
    legacy_db = Path.home() / ".keepalive-monitor/jobs.sqlite3"
    default_db = Path.home() / ".noroshi/jobs.sqlite3"
    if legacy_db.is_file() and not default_db.exists():
        default_db = legacy_db
    cli.add_argument("--db", default=os.getenv("KA_DB", str(default_db)))
    subs = cli.add_subparsers(dest="action", required=True)
    log = subs.add_parser("attach-log", help="watch new complete lines in an existing file")
    log.add_argument("name")
    log.add_argument("path", type=Path)
    log.add_argument("--failure", default=STAMP + r"(?:FAIL|ERROR)\b")
    log.add_argument("--success", default=STAMP + r"OK\b")
    log.add_argument("--stale-after", type=positive, metavar="SECONDS")
    cmd = subs.add_parser("attach-command", help="register a trusted executable and arguments")
    cmd.add_argument("--timeout", type=positive, default=300)
    cmd.add_argument("--cwd", type=Path, default=Path.cwd())
    cmd.add_argument("name")
    cmd.add_argument("argv", nargs=argparse.REMAINDER)
    for action in ("run", "detach"):
        subs.add_parser(action).add_argument("name")
    for action in ("list", "check", "test-email"):
        subs.add_parser(action)
    return cli


def execute(db, args):
    if args.action.startswith("attach"):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", args.name):
            raise ValueError("job names must use 1–128 letters, digits, dots, underscores or hyphens")
    if args.action == "attach-log":
        path = args.path.expanduser().resolve()
        for pattern in (args.failure, args.success):
            re.compile(pattern)
        if not path.is_file():
            raise ValueError("expected an existing log file")
        cfg = dict(path=str(path), failure=args.failure, success=args.success, stale=args.stale_after)
        store.attach(db, args.name, "log", cfg, jobs.initial_cursor(path))
    elif args.action == "attach-command":
        if not args.argv or not args.cwd.is_dir():
            raise ValueError("provide a command and an existing working directory")
        cfg = dict(argv=args.argv, timeout=args.timeout, cwd=str(args.cwd.resolve()))
        store.attach(db, args.name, "command", cfg)
    elif args.action == "detach":
        if not db.execute("DELETE FROM jobs WHERE name=?", (args.name,)).rowcount:
            raise ValueError("unknown job")
    elif args.action == "run":
        return jobs.run_command(db, args.name)
    elif args.action == "check":
        for row in db.execute("SELECT name FROM jobs WHERE kind='log' ORDER BY name").fetchall():
            jobs.poll_log(db, row["name"])
        mail.deliver(db)
    elif args.action == "test-email":
        mail.send(dict(name="SMTP test (simulated failure)", created=time.time(), reason="Manual delivery test"))
    elif args.action == "list":
        print("JOB\tTYPE\tSTATE\tQUEUED\tLAST RESULT")
        for row in db.execute("""SELECT name,kind,health,(SELECT count(*) FROM alerts
                                 WHERE alerts.name=jobs.name),detail FROM jobs ORDER BY name"""):
            print(*row, sep="\t")
    return 0


def main():
    args = parser().parse_args()
    try:
        with closing(store.connect(args.db)) as db:
            return execute(db, args)
    except sqlite3.IntegrityError:
        print("job already exists", file=sys.stderr)
    except (ValueError, OSError, sqlite3.Error, re.error, smtplib.SMTPException, KeyError) as exc:
        print(f"noroshi: {exc}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
