"""Approve or reject team changes. Run by a person in a terminal; deliberately not an MCP tool."""
import argparse
import json

from decisions import DecisionMemory
from memory import account

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--root")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    for name in ("approve", "reject", "delete-evidence"):
        sub.add_parser(name).add_argument("id", type=int)
    page = sub.add_parser("delete-page")
    page.add_argument("slug")
    page.add_argument("revision", type=int)
    args = parser.parse_args()
    store = DecisionMemory(args.workspace, account(), args.root)
    try:
        if args.command == "list":
            out = store.proposals()
        elif args.command == "delete-evidence":
            out = store.forget_evidence(args.id, team=True)
        elif args.command == "delete-page":
            out = store.forget(args.slug, args.revision, team=True)
        else:
            out = store.decide_proposal(args.id, args.command == "approve")
    except ValueError as error:
        raise SystemExit(f"Not done: {error}")
    print(json.dumps(out, indent=2))
