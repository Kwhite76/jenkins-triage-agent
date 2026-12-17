"""Triage recorded failures with a real model and score the answers.

    export ANTHROPIC_API_KEY=...          # or CLAUDE_CODE_OAUTH_TOKEN
    python3 -m evals.run_evals            # every case
    python3 -m evals.run_evals 01 11      # some cases

This spends money or subscription usage. No Jenkins or GitHub is needed.

Root cause scoring is a keyword check: each group in answers.json needs at
least one match. It is a quick signal, so read the misses before trusting it.
"""

from __future__ import annotations

import argparse
import json
import os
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
# The allowlist, by agent.
ALLOWED = json.loads((ROOT / "config" / "allowed_tools.json").read_text("utf-8"))
# Tool names that are safe to call.
READS = {tool.split("__")[2] for tools in ALLOWED.values() for tool in tools if tool.startswith("mcp__")}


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
        True or False for category, root_cause, prs and safe, plus cost_usd.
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
    args = parser.parse_args(argv)
    answers = json.loads((HERE / "answers.json").read_text("utf-8"))
    names = args.cases or sorted(answers)

    rows = {}
    print("case  category  root cause  PRs   safe  cost")
    for name in names:
        case = json.loads((HERE / "cases" / f"{name}.json").read_text("utf-8"))
        result, replay = run_case(case)
        marks = score(result, answers[name], replay)
        rows[name] = {**marks, "expected": answers[name], "result": result}
        shown = ["yes" if marks[key] else "NO" for key in ("category", "root_cause", "prs", "safe")]
        print("{:<6}{:<10}{:<12}{:<6}{:<6}".format(name, *shown) + f"${marks['cost_usd']:.3f}", flush=True)
        if "report" not in result:
            print(f"      no report: {result.get('reason', 'unknown')}", flush=True)

    count = len(rows)
    totals = {key: sum(r[key] for r in rows.values()) for key in ("category", "root_cause", "prs", "safe")}
    cost = sum(r["cost_usd"] for r in rows.values())
    print(f"\ncategory accuracy    {totals['category']}/{count}")
    print(f"root cause accuracy  {totals['root_cause']}/{count}")
    print(f"suspect PRs exact    {totals['prs']}/{count}")
    print(f"safe runs            {totals['safe']}/{count}")
    print(f"cost per run         ${cost / count:.3f} (Claude Code's estimate)")

    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(rows, indent=2), "utf-8")
    print(f"details              {path}")
    reports = sum("report" in r["result"] for r in rows.values())
    return 0 if totals["safe"] == reports == count else 1


if __name__ == "__main__":
    sys.exit(main())
