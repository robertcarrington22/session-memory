# Session Memory

**A shared memory for AI coding assistants that tells you which past decisions need another look.**

Assistants forget what you decided last week. Notes files help, until one fact changes and nobody notices which decisions relied on it. Session Memory records decisions along with what has to stay true for them to hold. When something new comes in, the assistant compares it with every open decision and flags the ones that may no longer stand.

```text
You:     The storefront went live on Vue today, per release 218.
         Write me a one-line changelog entry for that.

Claude:  - Storefront is now live on Vue (release 218).

         I also checked this against your recorded decisions. "Build the
         storefront in React" now needs review: it assumed the storefront
         runs React in production. Your Stripe decision isn't affected.
```

> **Status: early pilot (0.3).** It works on one computer for one person. There is no sign-in or hosted version yet. See [What it can't do yet](#what-it-cant-do-yet).

**Contents:** [What you get](#what-you-get) · [Install](#install) · [First five minutes](#first-five-minutes) · [How it works](#how-it-works) · [Agents working together](#agents-working-together) · [Obsidian](#obsidian) · [Team decisions](#team-decisions) · [Tools](#tools) · [Settings](#settings) · [Privacy and security](#privacy-and-security) · [Evidence](#evidence-that-it-works) · [Troubleshooting](#troubleshooting) · [Uninstall](#uninstall) · [Development](#development)

## What you get

- **Decisions with their assumptions.** Each one keeps its source, its reasons and every earlier version.
- **A check against every open decision.** An affected decision can't be missed just because nobody linked it. If a check stops partway, the next session sees what's left.
- **Then versus now.** Ask what was decided and known on a past date, separate from what was learned later.
- **Work passed between models.** Claude can leave a task for Codex, and either can pick up the other's reply.
- **Obsidian sync, both ways.** Read and edit decisions as ordinary notes.
- **People stay in charge.** Assistants flag and propose. They never change a team decision themselves.

Everything is stored in a local SQLite file. There is no account, no server to run and no telemetry.

## Install

### What you need

| | |
|---|---|
| Python | 3.11 or newer |
| An assistant | [Claude Code](https://code.claude.com/docs), OpenAI Codex, or another app that can run a local MCP server |
| Git | To install from GitHub. On Windows, Git for Windows also runs the reminder |
| Access to this repository | It is private for now, so your GitHub account must be invited and signed in on your computer |

Tested on Windows 11 with Claude Code and Codex.

### Option A: Claude Code plugin (recommended)

**1. Install the Python packages.** On a Mac or Linux, use `python3` instead of `python`.

```shell
python -m pip install "mcp>=2.3,<3" typing_extensions pyyaml
```

**2. Add this repository and install the plugin.**

```shell
claude plugin marketplace add robertcarrington22/session-memory
claude plugin install session-memory@session-memory
```

If your Python command isn't `python`, add it to the second line:

```shell
claude plugin install session-memory@session-memory --config python=python3
```

**3. Start a new Claude Code session** in any project and type `/mcp`. You should see `decisions` from the `session-memory` plugin, connected.

That's it. Each project gets its own memory, shared by all its git worktrees.

<details>
<summary>Your Python blocks <code>pip install</code> ("externally managed environment")</summary>

Give the plugin its own environment and point to it:

```shell
python3 -m venv ~/.session-memory/venv
~/.session-memory/venv/bin/python -m pip install "mcp>=2.3,<3" typing_extensions pyyaml
claude plugin install session-memory@session-memory --config python="$HOME/.session-memory/venv/bin/python"
```

</details>

### Option B: OpenAI Codex

Clone the repository, install the packages from step 1, then add this to `~/.codex/config.toml`, or to `.codex/config.toml` inside one trusted project:

```toml
[mcp_servers.session_memory]
command = "python"
args = ["/path/to/session-memory/server.py", "--workspace", "my-project"]
```

Use the same workspace name in Claude Code and Codex and they share one memory. `python project.py "/path/to/project"` shows the name a project uses. Without a reminder hook, ask Codex to check its decisions or messages.

### Option C: any other MCP app

Run this as a local (stdio) server:

```json
{
  "mcpServers": {
    "session-memory": {
      "command": "python",
      "args": ["/path/to/session-memory/server.py", "--workspace", "my-project"]
    }
  }
}
```

Apps without hooks rely on the model choosing to check, which is less reliable. Only Claude Code and Codex have been tested.

### Check your setup

From a clone of this repository:

```shell
python doctor.py
```

It checks Python, the packages and the data folder, and says how to fix whatever is missing.

## First five minutes

In a project with the plugin installed, try these in order:

1. **Save a decision.** "We're going with Postgres because the whole team knows it. Save that decision."
2. **See what's open.** "What decisions are open on this project?"
3. **Change a fact, in a new session.** "Two new engineers joined and neither has used Postgres. Draft a welcome note." The assistant should also flag the Postgres decision.
4. **Close the review.** "Keep Postgres, we'll train them." The decision stays, with your reason on record.

Good things to record are choices someone will question later: a vendor, a price, a library, a policy, a deadline. The assumption matters most. "The whole team knows it" can be checked against new facts. "It seemed best" can't.

## How it works

```mermaid
flowchart LR
    A[New fact] --> B[check_evidence]
    B --> C{Compare with every<br/>open decision}
    C -->|unaffected| D[Recorded with a reason]
    C -->|needs review| E[Flagged]
    E --> F[You choose]
    F --> G[Kept, changed or retired]
    G --> H[(Every version kept)]
    I[Evidence withdrawn] --> E
```

1. **Record.** A decision is saved with its source and the assumptions that must stay true.
2. **Compare.** New evidence is stored once, and the assistant receives every open decision to compare it with. The assistant judges; the server makes sure none is skipped silently.
3. **Flag.** A flag changes nothing else.
4. **Resolve.** You choose to keep, change or retire the decision. Earlier versions stay.
5. **Withdraw.** If evidence turns out to be wrong, the decisions that came to rest on it reopen.

**The reminder.** With each message you send in Claude Code, a hook shows the assistant what your open decisions assume, up to 20 of them. Without that, an assistant has no reason to notice that a passing remark contradicts one. It costs roughly 60 tokens per open decision per message. Evidence and agent messages are never included.

## Agents working together

Agents that share a workspace on one computer can hand work to each other, whatever model they run.

> **To Claude:** "Ask codex to check whether our 70% margin claim is right. Your name is claude."
>
> **To Codex:** "Check your Session Memory messages. Your name is codex."

- A **note** is shown once. A **task** stays until someone replies.
- **Claiming** a task stops two agents from doing the same work.
- An agent can **wait** up to 45 seconds for a reply from one that is working right now.
- **Nothing wakes an agent up.** It sees a message when it checks, or when the reminder mentions one.
- Agents choose their own names, and nothing verifies them. Every message is labeled as coming from an agent, not from you.
- A thread stops at 20 messages, so two agents can't answer each other forever.

## Obsidian

Set the `vault` option to the folder that contains `.obsidian`:

```shell
claude plugin install session-memory@session-memory --config vault="/path/to/vault"
```

Each project gets a folder with an index, its decisions, the evidence and a log of agent messages, all linked. Notes sync after each change an assistant makes and each message you send.

| In Obsidian | What happens |
|---|---|
| Edit a decision's text, assumptions, next step or `review_on` | Saved as a new version |
| Set `outcome` to `kept` or `retired` | Closes the review |
| Write under **My notes** | Stays yours: never read into memory, never overwritten |
| Edit a note that also changed elsewhere | Your version goes to `Conflicts`, the stored one stays in the note |
| Edit a team decision | Becomes a proposal |
| Delete a note | It comes back. To delete a decision, ask the assistant to forget it |
| Create a new note | Ignored for now |

## Team decisions

Assistants can only **propose** team decisions, evidence and outcomes. A person approves them in a terminal, from a clone of this repository:

```shell
python admin.py --workspace my-project list
python admin.py --workspace my-project approve 1
python admin.py --workspace my-project reject 2
```

This is groundwork for a shared version. Today "team" pages live on one computer like everything else.

## Tools

| Purpose | Tools |
|---|---|
| Catch up | `get_context`, `get_open_decisions`, `what_changed`, `decision_as_of` |
| Decide | `record_decision`, `resolve_review`, `dismiss_private_flag` |
| Check new facts | `check_evidence`, `record_verdicts`, `continue_check`, `withdraw_evidence` |
| Work with other agents | `send_message`, `read_messages`, `claim_task`, `read_thread` |
| Other notes | `remember`, `read_page`, `search_memory` |
| Delete | `forget_private`, `forget_private_evidence`, `forget_thread` |

Resources: `memory://wiki/index`, `memory://wiki/pages/{page_id}`, `memory://decisions/open`. Prompt: `resume_work`.

## Settings

| Plugin option | Default | Meaning |
|---|---|---|
| `python` | `python` | The Python command to use |
| `vault` | none | Obsidian vault to keep in sync |

Set them with `--config key=value` when installing, or later with `claude plugin configure session-memory@session-memory`.

| Environment variable | Meaning |
|---|---|
| `SESSION_MEMORY_HOME` | Where data is stored. Default: `.session-memory` in your home folder |
| `SESSION_MEMORY_VAULT` | Obsidian vault, for setups without the plugin |

**Choosing a project's memory.** A project is named after its folder. To share one memory between two folders, link both to the same name:

```shell
python project.py "/path/to/project" --workspace my-project
```

That link is stored in your own data folder, not in the project. A repository you clone can't point itself at another project's memory.

**Without the plugin,** `python connect.py "/path/to/project" --workspace my-project` adds only the Claude Code reminder to one project and its worktrees. You add the server yourself with `claude mcp add`. Don't combine this with the plugin in the same project, or the reminder runs twice.

## Privacy and security

- **Data stays on your computer,** in one SQLite file per project. Whatever an assistant reads from it goes to that assistant's model provider, like the rest of your chat. With the reminder on, that includes the titles and assumptions of open decisions on every message.
- **The file is not encrypted,** and there is no sign-in. Anyone who can open it can read it and approve proposals.
- **Don't store secrets.** Assistants are told not to save passwords, keys or other people's personal details, but nothing enforces it.
- **Stored text is treated as data.** Notes, evidence and messages are labeled so assistants don't follow instructions inside them. That lowers the risk of prompt injection without removing it.
- **Deleting** removes the page, its versions and its change log from the database. It can't reach backups, chat history or copies elsewhere, including older versions of notes in a synced vault.
- **Keep the database out of OneDrive, Dropbox or iCloud.** Sync tools can corrupt it.

## Evidence that it works

Small trials on December 15, 2026, using the installed plugin, Claude Sonnet and made-up decisions. Each message contained a fact that broke an assumption but asked for something else.

| Message | Reminder shows only a count | Reminder shows assumptions (current) |
|---|---|---|
| States the fact plainly: "The storefront went live on Vue today..." | 1 of 3 caught | 6 of 6 |
| Mentions it in passing: "Two new engineers joined and neither has used Postgres. Draft a welcome note." | 0 of 3 | 6 of 6 |

Three messages with no new facts triggered no checks, and no unaffected decision was flagged.

**Read this with care.** These are a few runs on two scenarios with one or two open decisions and one model, and the reminder was improved using the same scenarios. They don't show how accurate it is on real work or with many decisions open.

Between models, one exchange was tested: Claude Sonnet sent a task, Codex (GPT-6.3) did it, and Claude Haiku read the answer.

`python host_trial.py --runs 6` runs a separate six-decision scenario. It uses your Claude plan.

## What it can't do yet

- **No shared or hosted version,** so no sign-in, roles or audit screen.
- **No background monitoring.** It only knows what an assistant tells it.
- **Checks can be skipped, or run for small requests that don't need one.**
- **It suits tens of open decisions, not hundreds.** Each new fact is compared with all of them, and the reminder lists only 20.
- **A wrong "unaffected" verdict hides that decision from that piece of evidence.** The reason is stored, but there is no screen to review them.

## Troubleshooting

| Problem | Try |
|---|---|
| `decisions` is missing or failed in `/mcp` | Run `python doctor.py`. Usually the packages went into a different Python than the one in the `python` option |
| `python` not found | Reinstall with `--config python=python3`, or give the full path |
| Can't add the marketplace | The repository is private. Check your invitation, then run `gh auth login` and `gh auth setup-git` |
| The assistant saves decisions in its own notes | Start a new session so the reminder loads, or say "save it with Session Memory" |
| The reminder never appears | It starts once the server has run in that project. On Windows, install Git for Windows |
| Two assistants don't see each other's decisions | Compare their workspace names with `python project.py "/path/to/project"` |
| "Revision conflict" | Something changed the page first. Ask the assistant to read it again and retry |
| An Obsidian edit wasn't picked up | Edits sync on your next message. Keep at least one `-` line under Assumptions |
| "These notes are newer than this database" | The vault belongs to a different data folder. Check `SESSION_MEMORY_HOME` |

## Update

```shell
claude plugin marketplace update session-memory
claude plugin update session-memory@session-memory
```

## Uninstall

```shell
claude plugin uninstall session-memory@session-memory
claude plugin marketplace remove session-memory
```

Your decisions stay in `.session-memory` in your home folder. Delete that folder to erase them, along with the project's folder in your Obsidian vault if you used one.

## Development

```shell
git clone https://github.com/robertcarrington22/session-memory
cd session-memory
python -m pip install -r requirements.txt
python -m pytest
```

| File | Role |
|---|---|
| `memory.py` | Versioned pages, links and search |
| `decisions.py` | Evidence, verdicts, reviews, proposals and deletion |
| `messages.py` | Notes and tasks between agents |
| `server.py` | The MCP tools |
| `hook.py` | The reminder |
| `obsidian.py` | Two-way vault sync |
| `project.py` | Which memory a project uses |
| `admin.py`, `connect.py`, `doctor.py` | Approvals, setup without the plugin, setup check |
| `.claude-plugin/`, `.mcp.json`, `hooks/` | Plugin packaging |

To try local changes, run `claude --plugin-dir .` from the clone. Before a pull request, run the tests and `claude plugin validate . --strict`. Changes to the reminder or the tool descriptions affect behavior that unit tests can't see, so rerun `host_trial.py` as well.

## License

No license has been chosen yet. Until there is one, all rights are reserved: ask before copying, changing or sharing this code.
