"""Claude Code UserPromptSubmit hook: remind the assistant to compare new facts with open decisions.

Prints only counts and fixed text, never stored content. A failure never blocks a prompt.
"""
import argparse


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace")
    parser.add_argument("--reader")
    parser.add_argument("--root")
    parser.add_argument("--vault")
    args = parser.parse_args()
    from memory import account
    from messages import AgentMemory
    from project import setting, workspace_for
    workspace = args.workspace or workspace_for(root=args.root, create=False)
    if not workspace:
        return
    store = AgentMemory(workspace, args.reader or account(), args.root)
    vault = args.vault or setting("VAULT")
    if vault:  # pick up edits made in Obsidian since the last message
        try:
            from obsidian import Vault
            report = Vault(store, vault).sync()
            if report["conflicts"] or report["skipped"]:
                print(f"Obsidian sync: {len(report['conflicts'])} conflicting and {len(report['skipped'])} unreadable "
                      "notes were left for the user. Mention this once.")
        except Exception as error:
            print(f"Obsidian sync did not run ({type(error).__name__}). Mention this once.")
    state = store.open_decisions(limit=1)
    print("Session Memory is this project's record of decisions. When the user makes or states a decision, save it with "
          "record_decision, not only in notes or memory files.")
    if state["total"]:
        print(f"Session Memory holds {state['total']} open decisions ({state['needs_review']} need review, "
              f"{len(state['unfinished_checks'])} unfinished evidence checks). If this message states a new fact that "
              "could change a past decision, call check_evidence and finish record_verdicts as part of this reply, "
              "even if the user asked for something else.")
    waiting = store.waiting()
    if waiting:
        print("Messages from other agents are waiting for: " + ", ".join(f"{k} ({v})" for k, v in sorted(waiting.items())) +
              ". If one of those is you, call read_messages.")
    print("If none of this applies to this message, ignore this note.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
