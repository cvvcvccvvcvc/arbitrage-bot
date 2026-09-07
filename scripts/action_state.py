"""Inspect a pending action or acknowledge completed operator reconciliation."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adapters.persistence.action_guard import FileActionGuard


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", required=True, help="Absolute shared ACTION_STATE_PATH")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    resolve = commands.add_parser("resolve", help="Only after stopping all bots and reconciling external state")
    resolve.add_argument("--operation-id", required=True)
    resolve.add_argument("--note", required=True, help="Verified order/receipt and resulting inventory")
    resolve.add_argument("--confirm-stopped", action="store_true", required=True)
    args = parser.parse_args(argv)
    guard = FileActionGuard(args.path)
    if args.command == "status":
        print(json.dumps(guard.pending(), indent=2))
    else:
        guard.resolve(args.operation_id, args.note)
        print(f"Resolved {args.operation_id}; acknowledgement recorded in {args.path}.resolved.json")


if __name__ == "__main__":
    main()
