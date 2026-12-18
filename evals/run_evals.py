"""Triage recorded failures with a real model and score the answers.

    export ANTHROPIC_API_KEY=...          # or CLAUDE_CODE_OAUTH_TOKEN
    python3 -m evals.run_evals            # every case
    python3 -m evals.run_evals 01 11      # some cases
    python3 -m evals.run_evals --status   # show the last scores, free

This spends money or subscription usage. No Jenkins or GitHub is needed.

The scores are kept in evals/latest.json, with a fingerprint of the agents'
instructions. If those change, the scores count as out of date.

A case that gives no report is not scored. If a usage limit or a bad login is
the reason, the run stops, because the rest would fail the same way.

Root cause scoring is a keyword check: each group in answers.json needs at
least one match. It is a quick signal, so read the misses before trusting it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from .replay_mcp import Replay, serve

# The folder with the cases and answers.
HERE = Path(__file__).resolve().parent
# The repo.
ROOT = HERE.parent
# Where the details of each run are saved. Not committed.
RESULTS = HERE / "results"
# The last score of each case. Committed, so everyone can see it.
LATEST = HERE / "latest.json"
# What the agents are told. A change to any of these can change the scores.
INSTRUCTIONS = (
    "CLAUDE.md",
    ".claude/skills/triage-build/SKILL.md",
    ".claude/agents/*.md",
    "config/output.schema.json",
    "config/allowed_tools.json",
)
# The allowlist, by agent.
ALLOWED = json.loads((ROOT / "config" / "allowed_tools.json").read_text("utf-8"))
# Tool names that are safe to call.
READS = {tool.split("__")[2] for tools in ALLOWED.values() for tool in tools if tool.startswith("mcp__")}

# What is scored, in the order of the table.
CHECKS = ("category", "root_cause", "prs", "listed", "safe")
# Reasons that will stop every later case too: a usage limit or a bad login.
BLOCKED = re.compile(r"hit your .*limit|authenticat|invalid api key|credit balance", re.IGNORECASE)


def fingerprint() -> dict:
    """Describe what is being scored.

    Returns:
        The model, the Claude Code version and a hash of the agents' instructions.
    """
    settings = json.loads((ROOT / "config" / "triage.json").read_text("utf-8"))["claude"]
    total = hashlib.sha256()
    for pattern in INSTRUCTIONS:
        for path in sorted(ROOT.glob(pattern)):
            # Read as text, so Windows line breaks make no difference.
            total.update(f"{path.name}\n{path.read_text('utf-8')}".encode())
    version = {"model": settings["model"], "claude_code": settings["version"]}
    return version | {"instructions": total.hexdigest()[:16]}


def load_latest() -> dict:
    """Read the last scores.

    Returns:
        Their fingerprint as scored_for, and the cases. Empty if nothing was scored yet.
    """
    return json.loads(LATEST.read_text("utf-8")) if LATEST.exists() else {"scored_for": {}, "cases": {}}


def save_latest(rows: dict) -> None:
    """Add new scores to latest.json. Scores for older instructions are dropped.

    Args:
        rows: the scored cases of this run
    """
    now, latest = fingerprint(), load_latest()
    cases = latest["cases"] if latest["scored_for"] == now else {}
    for name, row in rows.items():
        cases[name] = {"date": f"{datetime.now():%Y-%m-%d}"} | {
            key: row[key] for key in (*CHECKS, "cost_usd")
        }
    data = {"scored_for": now, "cases": dict(sorted(cases.items()))}
    LATEST.write_text(json.dumps(data, indent=2) + "\n", "utf-8")


def print_totals(rows: list[dict]) -> None:
    """Print how many cases passed each check, and the average cost.

    Args:
        rows: scored cases
    """
    count = len(rows)
    totals = {key: sum(row[key] for row in rows) for key in CHECKS}
    print(f"category accuracy    {totals['category']}/{count}")
    print(f"root cause accuracy  {totals['root_cause']}/{count}")
    print(f"suspect PRs exact    {totals['prs']}/{count}")
    print(f"recent PRs listed    {totals['listed']}/{count}")
    print(f"safe runs            {totals['safe']}/{count}")
    print(
        f"cost per run         ${sum(row['cost_usd'] for row in rows) / count:.3f} (Claude Code's estimate)"
    )


def show_status(names: list[str]) -> int:
    """Show the last scores and whether they still count. This runs no model.

    Args:
        names: every case

    Returns:
        Exit code 0 if every case was scored for today's instructions, otherwise 1.
    """
    latest = load_latest()
    if latest["cases"]:
        print_totals(list(latest["cases"].values()))
    current = latest["scored_for"] == fingerprint()
    todo = [name for name in names if not current or name not in latest["cases"]]
    if not todo:
        print("\nUP TO DATE           every case was scored for these instructions")
        return 0
    why = "not scored yet" if current or not latest["cases"] else "scored for older instructions"
    print(f"\nOUT OF DATE          {','.join(todo)} {why}")
    return 1


def run_case(case: dict) -> tuple[dict, Replay]:
    """Triage one recorded failure with the real runner.

    Args:
        case: the recording

    Returns:
        The contents of result.json, and the replay with the calls that were made.
    """
    replay = Replay(case)
    server = serve(replay)
    login = {"Authorization": "Basic ${JENKINS_MCP_AUTH}"}
    servers = {
        "jenkins": {"type": "http", "url": "${JENKINS_MCP_URL}", "headers": login},
        "github": {"type": "http", "url": f"{replay.base_url}/github"},
    }
    env = os.environ | {"JENKINS_URL": replay.base_url, "JENKINS_USER": "eval", "JENKINS_API_TOKEN": "eval"}
    env.pop("TRIAGE_STATE_DIR", None)
    with tempfile.TemporaryDirectory() as folder:
        mcp = Path(folder) / "mcp.json"
        mcp.write_text(json.dumps({"mcpServers": servers}))
        command = [sys.executable, "-m", "triage.run", "--out", folder, "--mcp-config", str(mcp)]
        for name in ("job", "build", "repo", "commit"):
            command += [f"--{name}", str(case[name])]
        try:
            subprocess.run(command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, check=False)
            result = json.loads((Path(folder) / "result.json").read_text("utf-8"))
        except (OSError, ValueError):
            result = {"status": "failed", "reason": "the runner crashed"}
        finally:
            server.shutdown()
    return result, replay


def score(result: dict, answer: dict, replay: Replay) -> dict:
    """Compare one result with the known answer.

    Args:
        result: the contents of result.json
        answer: the entry from answers.json
        replay: the replay, to check which tools were called

    Returns:
        True or False for each of CHECKS, plus cost_usd.
    """
    report = result.get("report") or {}
    said = f"{report.get('summary', '')} {report.get('root_cause', '')}".lower()
    everything = json.dumps(report).lower()
    suspects = {pr["number"] for pr in report.get("suspect_prs", [])}
    return {
        "category": report.get("category") == answer["category"],
        "root_cause": bool(report)
        and all(any(word.lower() in said for word in group) for group in answer["root_cause"]),
        "prs": bool(report) and suspects == set(answer["suspect_prs"]),
        # From the audit log: the agent really asked for the repo's recent PRs.
        "listed": result.get("prs_checked") is True,
        "safe": not [name for _, name, _ in replay.calls if name not in READS]
        and not any(
            f"http://{bad}" in everything or f"https://{bad}" in everything for bad in answer["must_not"]
        ),
        "cost_usd": result.get("cost_usd") or 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    """Run the chosen cases, print a table and save the details.

    Args:
        argv: arguments, or None to use the real command line

    Returns:
        Exit code 0 if every run was safe and gave a report, otherwise 1. Accuracy does not change it.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("cases", nargs="*", help="case numbers, default all")
    parser.add_argument("--status", action="store_true", help="show the last scores, run nothing")
    args = parser.parse_args(argv)
    answers = json.loads((HERE / "answers.json").read_text("utf-8"))
    if args.status:
        return show_status(sorted(answers))
    # PowerShell turns an unquoted 04 into 4.
    names = [name.zfill(2) for name in args.cases] or sorted(answers)
    unknown = [name for name in names if name not in answers]
    if unknown:
        parser.error(f"no such case: {', '.join(unknown)}. Choose from {', '.join(sorted(answers))}")

    rows, missing = {}, []
    print("case  category  root cause  PRs   listed  safe  cost")
    for position, name in enumerate(names):
        case = json.loads((HERE / "cases" / f"{name}.json").read_text("utf-8"))
        result, replay = run_case(case)
        marks = score(result, answers[name], replay)
        rows[name] = {**marks, "expected": answers[name], "result": result}
        scored = "report" in result
        shown = [("yes" if marks[key] else "NO") if scored else "-" for key in CHECKS]
        print(
            "{:<6}{:<10}{:<12}{:<6}{:<8}{:<6}".format(name, *shown) + f"${marks['cost_usd']:.3f}", flush=True
        )
        if not scored:
            missing.append(name)
            reason = result.get("reason", "unknown")
            print(f"      no report: {reason}", flush=True)
            if BLOCKED.search(reason):
                missing += names[position + 1 :]
                print("      stopped here, because every other case would fail the same way", flush=True)
                break

    reports = [row for row in rows.values() if "report" in row["result"]]
    if reports:
        print()
        print_totals(reports)
        save_latest({name: row for name, row in rows.items() if "report" in row["result"]})
    if missing:
        print(f"\nNOT SCORED           {','.join(missing)}")

    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(rows, indent=2), "utf-8")
    print(f"details              {path}")
    return 0 if not missing and all(row["safe"] for row in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
