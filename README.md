# Session Memory

An MCP server that remembers a team's decisions and says which ones need another look when the facts change.

- **Base:** a wiki of short, versioned pages with sources, links between pages and an index that assistants read first.
- **On top:** decision review. New evidence is compared with every open decision, so a link nobody recorded cannot hide an affected one. Unfinished comparisons stay visible.

## Install as a Claude Code plugin

Needs Python 3.11 or newer, with the requirements installed for the Python command the plugin will use:

```powershell
python -m pip install "mcp>=2.3,<3" typing_extensions pyyaml
```

```powershell
claude plugin marketplace add robertcarrington22/session-memory
```

```powershell
claude plugin install session-memory@session-memory
```

While this repository is private, only GitHub accounts with access to it can install. Two options, set with `--config key=value` on install or later with `claude plugin configure`:

- `python`: the Python command. Use `python3` if that is what your computer calls it.
- `vault`: an Obsidian vault to keep in sync. Optional.

Each project gets its own memory, named after its folder and shared by all its git worktrees. To see or change it, run this from a copy of this repository:

```powershell
python project.py "C:/path/to/project" --workspace my-project
```

## Connect it without the plugin

Use this for one project only, or for another MCP host. Do not combine it with the plugin in the same project, or the reminder runs twice.

```powershell
claude mcp add session-memory -- python "C:/path/to/session-memory/server.py" --workspace my-project
```

Then add the reminder hook to the project and its git worktrees. Without it the assistant often skips the check (see Trial). It also adds a local git hook (never committed) so new worktrees connect themselves; `--remove` undoes both.

```powershell
python connect.py "C:/path/to/project" --workspace my-project
```

Hosts without hooks depend on the model choosing to check. Claude Code and Codex have been tested.

## How a review works

1. `record_decision` saves a decision, its source and the assumptions that must stay true.
2. `check_evidence` stores new evidence once and returns every open decision to compare.
3. `record_verdicts` marks each one `unaffected` or `needs_review`. It changes nothing else.
4. `resolve_review` closes it as kept, changed or retired once the user chooses. Old versions are kept.
5. `withdraw_evidence` reopens decisions that came to rest on evidence that turned out wrong.

`get_context`, `get_open_decisions` and `what_changed` bring a new session up to date. `decision_as_of` separates what was known at a date from what was learned later.

## Messages between agents

Agents and models that share a workspace on one computer can hand work to each other.

- `send_message` leaves a note or a task for a named agent, or for `anyone`.
- `read_messages` shows what is waiting. It can wait up to 45 seconds for an agent that is working right now.
- `claim_task` takes a task so two agents do not both do it. Replying to a task closes it.
- `read_thread` and `forget_thread` show or delete a conversation.

Nothing can wake an agent: it sees a message when it checks, or when the reminder hook mentions one. Names are chosen by the agents and not verified. Messages are labeled as coming from an agent, never as the user's permission, though a model could still be misled by one. A thread stops at 20 messages so two agents cannot answer each other forever. With a vault connected, the conversation also appears in an `agent messages` note.

To add Codex, put this in `~/.codex/config.toml` and use the same workspace name as the project (`python project.py "C:/path/to/project"` shows it):

```toml
[mcp_servers.session_memory]
command = "python"
args = ["C:/path/to/session-memory/server.py", "--workspace", "my-project"]
```

Tested December 15, 2026: Claude Sonnet sent a task, Codex (GPT-6.3) answered it, and Claude Haiku read the answer. One run. Codex has no reminder hook here, so ask it to check its messages.

## Obsidian

Set the plugin's `vault` option, or add `--vault "C:/path/to/vault"` to the server command and to `connect.py`. Notes appear in a folder named after the workspace: an index, decisions, pages and evidence, linked together. They sync after every change an assistant makes and on every message you send. To sync by hand:

```powershell
python obsidian.py --workspace my-project --vault "C:/path/to/vault"
```

- Edit a decision's text, assumptions, next step or `review_on`, and it is saved as a new version.
- Set `outcome` to `kept` or `retired` to close a review.
- `My notes` is yours: never read into memory, never overwritten.
- If a decision changed in both places, your version goes to `Conflicts` and the stored one stays in the note.
- Deleting a note does not delete the decision; it comes back on the next sync. A forgotten decision's note is removed, except for what you wrote in `My notes`.
- Edits to team decisions become proposals. New notes you create are ignored.

## Team changes need a person

Assistants can only propose team decisions, evidence, outcomes and withdrawals. Approve them in a terminal:

```powershell
python admin.py --workspace my-project list
```

```powershell
python admin.py --workspace my-project approve 1
```

## Trial (December 15, 2026)

Headless Claude Code with `--model sonnet` and synthetic decisions. The prompt stated a release fact and asked only for a changelog line.

| Setup | Stale decisions caught | False alerts |
|---|---|---|
| Isolated, first wording, no reminder | 4 of 9 runs | 0 |
| Isolated, first wording, with reminder | 6 of 6 | 0 |
| Isolated, current wording, no reminder | 6 of 6 | 0 |
| Isolated, current wording, with reminder | 6 of 6 | 0 |
| **Installed plugin, normal user settings, with reminder** | **4 of 6** | 0 |

The last row is the realistic one, and it still misses some. Unrelated messages triggered no check in any setup. These are small runs on easy scenarios with one model, so they do not show accuracy on real work. Rerun the isolated ones with `python host_trial.py --runs 6` (uses your Claude plan).

## Not ready for customers yet

- **No login.** Identity is set by whoever launches the server, and anyone who can open the database file can read it or approve proposals. It is a single-machine pilot. Enterprise use needs a hosted version with sign-in, server-side permissions and an audit trail.
- **Checks can be skipped or excessive.** See the trial above. In the first real use, a small design request also triggered a full check.
- **No background monitoring.** It only sees what an assistant sends it.
- **Every open decision is compared.** That is simple and thorough for tens of decisions. Hundreds will need filtering, which then has to be tested for misses.
- **A wrong `unaffected` verdict hides a decision from that evidence.** The reason and reviewer are stored, but there is no screen to audit them.
- **Deletion covers this database only,** not backups, chat logs or text copied elsewhere.

Notes in a vault are plain files. If the vault is in OneDrive or another synced folder, they are copied there too, and old versions may outlive a deletion.

Data lives in `~/.session-memory/data`, or set `SESSION_MEMORY_HOME`. Keep the database out of synced folders.

## Files

`memory.py` wiki store · `decisions.py` review layer · `messages.py` messages between agents · `server.py` MCP tools · `admin.py` approvals · `hook.py` reminder · `connect.py` setup without the plugin · `project.py` which memory a project uses · `.claude-plugin/`, `.mcp.json`, `hooks/` plugin packaging · `obsidian.py` vault sync · `host_trial.py` real-assistant trial · `demo.py` original demo · `test_*.py` tests (`python -m pytest`)
