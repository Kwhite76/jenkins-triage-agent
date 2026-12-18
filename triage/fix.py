"""Auto-fix: turn a diagnosed failure into a reviewed and merged pull request.

Four commands, run one after the other by the Jenkinsfile. Each gets only the
logins it needs, so no step that runs an agent can write to GitHub:

    propose   the fixing agent suggests a change      Claude, read-only tokens
    open      the change is committed and a PR opened  write token, no Claude
    review    a second agent approves or rejects it    Claude, read-only tokens
    merge     it is merged, or held for a person       write token, no Claude

They pass out/fix.json along. Its status is skipped, failed, proposed, opened,
merged or held.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from .change import UnsafeChange, apply_edits, changed_lines, make_diff
from .context import BadInput, Context, link_prefixes, load_config, make_context
from .github import GitHub, GitHubError
from .redact import redact, redact_all
from .report import InvalidReport, check_format, defang, load_schema
from .run import CONFIG, TriageFailed, ask_claude, check_audit_log, make_prompt, read_output

# Marks our own commits, so a failed fix never starts another fix.
TRAILER = "Auto-fix-by: jenkins-triage-agent"
# From least to most sure.
CONFIDENCE = ("low", "medium", "high")


def autofix_enabled() -> bool:
    """Read auto-fix's own off switch. Set AUTOFIX_ENABLED=false in Jenkins to stop it.

    Returns:
        False if it is switched off.
    """
    return os.environ.get("AUTOFIX_ENABLED", "true").strip().lower() not in {"false", "0", "no", "off"}


def is_listed(ctx: Context, settings: dict) -> bool:
    """Check if auto-fix is turned on for the repo.

    Args:
        ctx: the failed build
        settings: the autofix part of triage.json

    Returns:
        True if the repo is in the list.
    """
    return ctx.repo.lower() in {repo.lower() for repo in settings["repos"]}


def branch_name(ctx: Context) -> str:
    """Name the fix branch after the failing commit, so each commit gets one try.

    Args:
        ctx: the failed build

    Returns:
        The branch name.
    """
    return f"autofix/{ctx.commit[:12].lower()}"


def why_not(report: dict, settings: dict) -> str | None:
    """Check the diagnosis before any agent or GitHub call is made.

    Args:
        report: the checked triage report
        settings: the autofix part of triage.json

    Returns:
        Why this failure is not for auto-fix, or None if it is.
    """
    if report["category"] not in settings["categories"]:
        return f"{report['category']} failures are not fixed automatically"
    if CONFIDENCE.index(report["confidence"]) < CONFIDENCE.index(settings["min_confidence"]):
        return f"the diagnosis has only {report['confidence']} confidence"
    return None


def check_repo(ctx: Context, github: GitHub) -> tuple[str, str] | str:
    """Check that the repo is in a state where a fix makes sense.

    Args:
        ctx: the failed build
        github: a client that can read

    Returns:
        (branch to fix, its newest commit), or a sentence that says why not.
    """
    base = github.default_branch()
    head = github.head(base)
    if not ctx.commit or not head.startswith(ctx.commit.lower()):
        return f"the failed commit is not the newest one on {base}"
    if TRAILER in github.commit(head)["message"]:
        return "the failing commit is itself an automatic fix, so a person should look"
    if github.has_pull(branch_name(ctx)):
        return "a fix was already tried for this commit"
    return base, head


def propose(ctx: Context, report: dict, config: dict, out: Path, claude: str, mcp_config: Path) -> dict:
    """Ask the fixing agent for a change and check it. Nothing is written to GitHub.

    Args:
        ctx: the failed build
        report: the checked triage report
        config: the settings from load_config
        out: folder for the audit log
        claude: path or name of the Claude Code program
        mcp_config: file that lists the MCP servers

    Returns:
        The new contents of fix.json.
    """
    settings = config["autofix"]
    if not autofix_enabled() or not is_listed(ctx, settings):
        # Nobody asked for auto-fix here, so the message does not mention it.
        return {"status": "skipped", "reason": "auto-fix is off for this repo", "quiet": True}
    reason = why_not(report, settings)
    if reason:
        return {"status": "skipped", "reason": reason}
    github = GitHub(ctx.repo, os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", ""))
    state = check_repo(ctx, github)
    if isinstance(state, str):
        return {"status": "skipped", "reason": state}
    base, head = state

    wanted = ("category", "root_cause", "evidence", "suspect_prs", "suggested_next_step")
    known = {key: report[key] for key in wanted}
    place = {"job": ctx.job, "build": ctx.build, "repo": ctx.repo, "branch": base, "commit": head}
    audit_log = out / "audit-fixer.jsonl"
    prompt = make_prompt("fix-build", place | {"failure": known})
    answer, _ = ask_claude(prompt, load_schema("fix"), "fixer", config, audit_log, claude, mcp_config)
    fix = {"cost_usd": answer.get("total_cost_usd") or 0}
    proposal = read_output(answer)
    check_format(proposal, "fix")
    check_audit_log(audit_log, "github")
    links = link_prefixes(config, ctx)
    explanation = defang(redact(proposal["explanation"]), links)
    if not proposal["can_fix"] or not proposal["edits"]:
        return fix | {"status": "skipped", "reason": f"no safe fix was found. {explanation}"}
    changes = apply_edits(
        proposal["edits"], report["category"], settings, lambda path: github.read_file(path, head)
    )
    title = break_references(defang(redact(proposal["title"]), links))
    return fix | {
        "status": "proposed",
        "base": base,
        "base_sha": head,
        "branch": branch_name(ctx),
        "title": title or f"Fix {ctx.job} #{ctx.build}",
        "explanation": explanation,
        "files": {change.path: change.new for change in changes},
        "changed_lines": changed_lines(changes),
        "diff": make_diff(changes),
    }


def break_references(text: str) -> str:
    """Stop text from notifying anyone or closing an issue on GitHub.

    Args:
        text: text from an agent, already without secrets

    Returns:
        The text on one line, with an invisible character after each @ and #.
    """
    return re.sub(r"([@#])(?=\w)", "\\1\u200b", " ".join(text.split()))


def quiet_text(text: str) -> str:
    """Make agent text safe for a description or comment, where GitHub also reads HTML.

    Args:
        text: text from an agent, already without secrets

    Returns:
        The text on one line, with HTML shown as written.
    """
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return break_references(text)


def describe(ctx: Context, report: dict, fix: dict, auto_merge: bool) -> str:
    """Write the pull request's description.

    Args:
        ctx: the failed build
        report: the checked triage report
        fix: the contents of fix.json
        auto_merge: whether an approved fix is merged

    Returns:
        Markdown.
    """
    files = "\n".join(f"- `{path}`" for path in fix["files"])
    then = "merges it at once if it approves" if auto_merge else "gives its verdict, and a person merges it"
    return f"""{quiet_text(report["summary"])}

**Failed build:** [{ctx.job} #{ctx.build}]({ctx.build_url})
**Category:** {report["category"]} ({report["confidence"]} confidence)

### Why it failed

{quiet_text(report["root_cause"])}

### How this fixes it

{quiet_text(fix["explanation"])}

### Files

{files}

---

Written by the Jenkins triage agent. A second agent reviews it and {then}.
**No tests have run on this change.**
"""


def open_pull(ctx: Context, report: dict, fix: dict, config: dict, github: GitHub) -> dict:
    """Commit the checked change to a new branch and open a pull request.

    Args:
        ctx: the failed build
        report: the checked triage report
        fix: the contents of fix.json, with status proposed
        config: the settings from load_config
        github: a client that can write

    Returns:
        The new contents of fix.json.
    """
    if github.head(fix["base"]) != fix["base_sha"]:
        return fix | {"status": "skipped", "reason": f"{fix['base']} changed while the fix was being written"}
    message = f"{fix['title']}\n\nFixes the failure in {ctx.job} #{ctx.build}.\n\n{TRAILER}"
    sha = github.push(fix["branch"], fix["base_sha"], fix["files"], message)
    body = describe(ctx, report, fix, config["autofix"]["auto_merge"])
    pull = github.open_pull(fix["branch"], fix["base"], fix["title"], body)
    return fix | {"status": "opened", "sha": sha, "pull": pull}


def review(
    ctx: Context, report: dict, fix: dict, config: dict, out: Path, claude: str, mcp_config: Path
) -> dict:
    """Ask a second agent to review the change. It does not see the fixer's reasons.

    Args:
        ctx: the failed build
        report: the checked triage report
        fix: the contents of fix.json, with status opened
        config: the settings from load_config
        out: folder for the audit log
        claude: path or name of the Claude Code program
        mcp_config: file that lists the MCP servers

    Returns:
        The new contents of fix.json, with a review.
    """
    fields = {
        "job": ctx.job,
        "build": ctx.build,
        "repo": ctx.repo,
        "base_commit": fix["base_sha"],
        "failure": {key: report[key] for key in ("category", "root_cause", "evidence")},
        "diff": fix["diff"],
    }
    audit_log = out / "audit-reviewer.jsonl"
    prompt = make_prompt("review-fix", fields)
    answer, _ = ask_claude(prompt, load_schema("review"), "reviewer", config, audit_log, claude, mcp_config)
    cost = (fix.get("cost_usd") or 0) + (answer.get("total_cost_usd") or 0)
    verdict = read_output(answer)
    check_format(verdict, "review")
    check_audit_log(audit_log, "github")
    links = link_prefixes(config, ctx)
    verdict = redact_all(verdict)
    verdict["summary"] = defang(verdict["summary"], links)
    verdict["concerns"] = [defang(concern, links) for concern in verdict["concerns"]]
    return fix | {"review": verdict, "cost_usd": cost}


def merge(fix: dict, config: dict, github: GitHub, pause: float = 3) -> dict:
    """Merge an approved fix. Anything else stays open for a person.

    GitHub merges only if the pull request still ends at the commit that was reviewed.

    Args:
        fix: the contents of fix.json, with status opened
        config: the settings from load_config
        github: a client that can write
        pause: seconds to wait before another try, while GitHub prepares the merge

    Returns:
        The new contents of fix.json, with status merged or held.
    """
    verdict = fix.get("review")
    if not verdict:
        return hold(fix, fix.get("reason") or "the review did not finish", github)
    approved = verdict["verdict"] == "approve"
    heading = f"**Automatic review: {'approved' if approved else 'rejected'}**"
    lines = [heading, "", quiet_text(verdict["summary"]), ""]
    lines += [f"- {quiet_text(concern)}" for concern in verdict["concerns"]]
    github.comment(fix["pull"]["number"], "\n".join(lines))
    if not approved:
        return hold(fix, "the reviewer rejected it", github)
    if not (config["autofix"]["auto_merge"] and autofix_enabled()):
        return hold(fix, "the reviewer approved it, and automatic merging is off", github)
    if github.head(fix["base"]) != fix["base_sha"]:
        return hold(fix, f"{fix['base']} changed after the review", github)
    title = f"{fix['title']} (#{fix['pull']['number']})"
    for attempt in range(1, 4):
        try:
            merged = github.merge(fix["pull"]["number"], fix["sha"], title, TRAILER)
            return fix | {"status": "merged", "merge_sha": merged}
        except GitHubError as exc:
            # 405 can mean "not ready yet", just after the pull request was opened.
            if exc.status != 405 or attempt == 3:
                return hold(fix, f"GitHub did not allow the merge ({exc})", github)
            time.sleep(pause)
    return hold(fix, "the merge did not finish", github)


def hold(fix: dict, reason: str, github: GitHub) -> dict:
    """Leave the pull request open and say why.

    Args:
        fix: the contents of fix.json
        reason: why it was not merged
        github: a client that can write

    Returns:
        The new contents of fix.json, with status held.
    """
    text = f"Not merged: {quiet_text(reason)}. A person needs to look at this."
    try:
        github.comment(fix["pull"]["number"], text)
    except GitHubError as exc:
        print(f"no comment added: {exc}", file=sys.stderr)
    return fix | {"status": "held", "reason": reason}


def run_step(args: argparse.Namespace, config: dict, ctx: Context, fix: dict) -> dict:
    """Run one of the four commands.

    Args:
        args: the command line
        config: the settings from load_config
        ctx: the failed build
        fix: the contents of fix.json so far

    Returns:
        Its new contents.

    Raises:
        TriageFailed: if the diagnosis disappeared between two steps
    """
    path = args.out / "result.json"
    result = json.loads(path.read_text("utf-8")) if path.exists() else {}
    if result.get("status") != "ok" or result["context"]["build_url"] != ctx.build_url:
        if args.step != "propose":
            raise TriageFailed("the diagnosis is gone")
        return {"status": "skipped", "reason": "there is no diagnosis to work from", "quiet": True}
    report = redact_all(result["report"])
    if args.step == "propose":
        return propose(ctx, report, config, args.out, args.claude, args.mcp_config.resolve())
    if args.step == "review":
        return review(ctx, report, fix, config, args.out, args.claude, args.mcp_config.resolve())
    writer = GitHub(ctx.repo, os.environ.get("AUTOFIX_GITHUB_TOKEN", ""))
    if args.step == "open":
        return open_pull(ctx, report, fix, config, writer)
    return merge(fix, config, writer)


# The status that each command starts from. Any other status means there is nothing to do.
STARTS_FROM = {"propose": None, "open": "proposed", "review": "opened", "merge": "opened"}
# Problems that are expected now and then. Their messages are safe to show.
EXPECTED = (TriageFailed, InvalidReport, UnsafeChange, GitHubError, BadInput)


def main(argv: list[str] | None = None) -> int:
    """Command line entry point. The outcome is in fix.json, not in the exit code.

    Args:
        argv: arguments, or None to use the real command line

    Returns:
        Exit code 0.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("step", choices=[*STARTS_FROM, "status"])
    parser.add_argument("--job", default="")
    parser.add_argument("--build", default="")
    parser.add_argument("--repo", default="")
    parser.add_argument("--commit", default="")
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--config", type=Path)
    default_mcp = Path(os.environ.get("TRIAGE_MCP_CONFIG") or CONFIG / "mcp.json")
    parser.add_argument("--mcp-config", type=Path, default=default_mcp)
    parser.add_argument("--claude", default=os.environ.get("CLAUDE_BIN", "claude"))
    args = parser.parse_args(argv)
    args.out = args.out.resolve()
    path = args.out / "fix.json"

    if args.step == "propose":
        path.unlink(missing_ok=True)
    fix = json.loads(path.read_text("utf-8")) if path.exists() else {}
    if args.step == "status":
        print(fix.get("status", "none"))
        return 0
    if args.step != "propose" and fix.get("status") != STARTS_FROM[args.step]:
        print(f"auto-fix {args.step}: nothing to do")
        return 0
    try:
        config = load_config(args.config)
        ctx = make_context(os.environ.get("JENKINS_URL", ""), args.job, args.build, args.repo, args.commit)
        fix = run_step(args, config, ctx, fix)
    except EXPECTED as exc:
        # An opened pull request stays "opened", so that merge still runs and explains.
        fix["reason"] = redact(str(exc))
        if args.step in ("propose", "open"):
            fix["status"] = "failed"
    path.write_text(json.dumps(fix, indent=2), "utf-8")
    print(f"auto-fix {args.step}: {fix['status']}. {fix.get('reason') or fix.get('title', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
