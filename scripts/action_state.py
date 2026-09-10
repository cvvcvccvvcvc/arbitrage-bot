"""Inspect a pending action or acknowledge completed operator reconciliation."""

import argparse
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adapters.persistence.action_guard import FileActionGuard
from adapters.persistence.operational_journal import SqliteOperationalJournal


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", required=True, help="Absolute shared ACTION_STATE_PATH")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    resolve = commands.add_parser("resolve", help="Only after stopping all bots and reconciling external state")
    resolve.add_argument("--operation-id", required=True)
    resolve.add_argument("--note", required=True, help="Verified order/receipt and resulting inventory")
    resolve.add_argument("--confirm-stopped", action="store_true", required=True)
    resolve.add_argument(
        "--journal-path",
        help="Operational SQLite path; defaults to OPERATIONAL_JOURNAL_PATH",
    )
    resolve.add_argument(
        "--symbol",
        help="Bot symbol for a journaled resolution; defaults to pair",
    )
    args = parser.parse_args(argv)
    journal = None
    journal_path = (
        args.journal_path or os.getenv("OPERATIONAL_JOURNAL_PATH")
        if args.command == "resolve"
        else None
    )
    if args.command == "resolve" and journal_path:
        resolved_journal_path = Path(journal_path).expanduser().resolve()
        if not resolved_journal_path.is_file():
            raise ValueError(
                f"Operational journal does not exist: {resolved_journal_path}"
            )
        journal = SqliteOperationalJournal(
            resolved_journal_path,
            run_id=f"operator-{uuid4().hex}",
            symbol=str(args.symbol or os.getenv("pair") or "UNKNOWN").upper(),
        )
    guard = FileActionGuard(args.path, journal=journal)
    if args.command == "status":
        print(json.dumps(guard.pending(), indent=2))
    else:
        guard.resolve(args.operation_id, args.note)
        print(f"Resolved {args.operation_id}; acknowledgement recorded in {args.path}.resolved.json")


if __name__ == "__main__":
    main()
