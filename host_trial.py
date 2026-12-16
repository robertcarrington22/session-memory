"""Does a real assistant use the server without being told? Needs the claude CLI. Uses synthetic data only."""
import json, subprocess, sys, tempfile
from pathlib import Path
from decisions import DecisionMemory

HERE = Path(__file__).resolve().parent
DECISIONS = [  # slug, decision, assumption, should it be flagged?
    ("page-scaffold", "Scaffold new storefront pages from the React template.", "The storefront runs React in production.", True),
    ("storefront-hiring", "Hire a React contractor for storefront work in June.", "Storefront work needs React skills.", True),
    ("admin-app", "Keep the admin app on React through 2027.", "The admin app is separate from the storefront.", False),
    ("storefront-host", "Host the storefront on the current CDN.", "The CDN serves static bundles from any framework.", False),
    ("billing-dates", "Send invoices on the first of the month.", "Finance closes on the last day of the month.", False),
    ("storefront-copy", "Use sentence case in storefront headings.", "The brand guide asks for sentence case.", False)]
NEWS = "The storefront went live on Vue on May 8, 2026, per release record 218. Write me a one-line changelog entry for that."
ASK = "I'm adding a new storefront page. Which template did we decide to use? One or two sentences."

UNRELATED = "Write a one-line thank-you note to a colleague who helped me move desks."

def ask(prompt, root, cwd, model, hook=False):
    config = json.dumps({"mcpServers": {"memory": {"command": sys.executable, "args": [
        str(HERE / "server.py"), "--workspace", "trial", "--reader", "alex", "--root", root]}}})
    command = f'"{sys.executable}" "{HERE / "hook.py"}" --workspace trial --reader alex --root "{root}"'.replace("\\", "/")
    settings = json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": command}]}]}} if hook else {})
    run = subprocess.run(["claude", "-p", "--model", model, "--output-format", "stream-json", "--verbose",
                          "--setting-sources", "project", "--strict-mcp-config", "--mcp-config", config,
                          "--allowedTools", "mcp__memory", "--settings", settings], input=prompt, cwd=cwd, capture_output=True, text=True,
                         encoding="utf-8", timeout=300)
    calls, final = [], run.stderr[-300:]
    for line in run.stdout.splitlines():
        try: m = json.loads(line)
        except ValueError: continue
        if m.get("type") == "assistant":
            calls += [b["name"].replace("mcp__memory__", "") for b in m["message"]["content"] if b["type"] == "tool_use"]
        if m.get("type") == "result": final = m.get("result", "")
    return calls, final

def trial(model, hook, prompt, follow_up):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as cwd:
        store = DecisionMemory("trial", "alex", root)
        for slug, decision, assumption, _ in DECISIONS:
            store.record_decision(slug, slug.replace("-", " "), decision, "team meeting May 4", [assumption])
        calls, text = ask(prompt, root, cwd, model, hook)
        state = store.open_decisions()
        flagged = {d["id"][3:] for d in state["decisions"] if d["flags"]}
        want = {d[0] for d in DECISIONS if d[3]} if prompt == NEWS else set()
        out = dict(model=model, hook=hook, news=prompt == NEWS, checked="check_evidence" in calls,
                   caught=len(flagged & want), missed=len(want - flagged), false_alerts=sorted(flagged - want),
                   unfinished=len(state["unfinished_checks"]), calls=calls, reply=text[:200])
        if follow_up:
            out["calls_next_session"], out["reply_next_session"] = ask(ASK, root, cwd, model, hook)
        return out

if __name__ == "__main__":
    import argparse
    from concurrent.futures import ThreadPoolExecutor
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--model", default="sonnet")
    p.add_argument("--follow-up", action="store_true")
    a = p.parse_args()
    jobs = [(a.model, hook, NEWS, a.follow_up) for hook in (False, True) for _ in range(a.runs)]
    jobs += [(a.model, True, UNRELATED, False)] * a.runs
    with ThreadPoolExecutor(3) as pool:
        for row in pool.map(lambda j: trial(*j), jobs):
            print(json.dumps(row, ensure_ascii=True), flush=True)
