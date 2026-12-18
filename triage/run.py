"""Run one triage and write result.json. Never posts anything.

result.json always has a "status": ok, failed or skipped.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .context import ROOT, BadInput, Context, link_prefixes, load_config, make_context, triage_enabled
from .dedupe import fingerprint, store
from .evidence import confirm_evidence, load_seen
from .redact import redact
from .report import InvalidReport, check_format, load_schema, validate_report

# The folder with the settings.
CONFIG = ROOT / "config"

# Everything else in the Jenkins environment stays out of the Claude process.
PASS_THROUGH = (
    "PATH", "LANG", "LC_ALL", "TMPDIR",
    "HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy",
    "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
    "ANTHROPIC_BASE_URL", "DOCKER_HOST",
    "GITHUB_PERSONAL_ACCESS_TOKEN", "GITHUB_HOST", "GITHUB_MCP_IMAGE",
)  # fmt: skip
# The two ways to log in to Claude. Exactly one must be set.
AUTH_VARS = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")


class TriageFailed(Exception):
    """The run gave no usable report. The message is safe to show."""


def allowed_tools() -> list[str]:
    """Combine the tools of every agent into one list for --allowedTools.

    Returns:
        Sorted tool names, without duplicates.
    """
    by_agent = json.loads((CONFIG / "allowed_tools.json").read_text("utf-8"))
    return sorted({tool for tools in by_agent.values() for tool in tools})


def build_command(claude: str, ctx: Context, config: dict, mcp_config: Path) -> list[str]:
    """Build the Claude Code command line, with every safety flag.

    Args:
        claude: path or name of the Claude Code program
        ctx: the failed build
        config: the settings from load_config
        mcp_config: file that lists the MCP servers

    Returns:
        The program and its arguments.
    """
    limits = config["claude"]
    fields = {"job": ctx.job, "build": ctx.build, "build_url": ctx.build_url}
    fields |= {"repo": ctx.repo, "commit": ctx.commit}
    return [
        claude,
        "-p", f"/triage-build {json.dumps(fields)}",
        "--model", limits["model"],
        "--permission-mode", "dontAsk",
        "--tools", "Read,Skill,Agent",
        "--allowedTools", ",".join(allowed_tools()),
        "--setting-sources", "project",
        "--settings", str(CONFIG / "claude-settings.json"),
        "--strict-mcp-config",
        "--mcp-config", str(mcp_config),
        "--output-format", "json",
        "--json-schema", json.dumps(load_schema()),
        "--max-turns", str(limits["max_turns"]),
        "--max-budget-usd", str(limits["max_budget_usd"]),
        "--no-session-persistence",
    ]  # fmt: skip


def build_env(home: str, audit_log: Path) -> dict[str, str]:
    """Build the only environment variables that Claude Code gets.

    Args:
        home: empty folder to use as the home folder
        audit_log: file the hooks write to

    Returns:
        The variables, including the login and the Jenkins access header.

    Raises:
        TriageFailed: if a login is missing, or two Claude logins are set
    """
    env = {k: os.environ[k] for k in PASS_THROUGH if os.environ.get(k)}

    auth = [k for k in AUTH_VARS if os.environ.get(k)]
    if len(auth) != 1:
        raise TriageFailed(f"set exactly one of {' or '.join(AUTH_VARS)}")
    env[auth[0]] = os.environ[auth[0]]

    user, token = os.environ.get("JENKINS_USER"), os.environ.get("JENKINS_API_TOKEN")
    if not user or not token:
        raise TriageFailed("JENKINS_USER and JENKINS_API_TOKEN must be set")
    env["JENKINS_MCP_AUTH"] = base64.b64encode(f"{user}:{token}".encode()).decode()
    env["JENKINS_MCP_URL"] = os.environ["JENKINS_URL"].rstrip("/") + "/mcp-server/mcp"

    return env | {
        "HOME": home,
        "CLAUDE_CONFIG_DIR": f"{home}/claude",
        "TRIAGE_AUDIT_LOG": str(audit_log),
        "TRIAGE_SEEN_DIR": f"{home}/seen",
        "CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS": "1",
        "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "1",
        # Subagents start in the background by default. The main agent is then
        # pushed to give its final answer before they have reported back.
        "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "ENABLE_TOOL_SEARCH": "false",
    }


def check_version(claude: str, wanted: str) -> None:
    """Make sure the installed Claude Code is the version that was tested.

    Args:
        claude: path or name of the Claude Code program
        wanted: the version from the settings

    Raises:
        TriageFailed: if it is missing or a different version
    """
    try:
        done = subprocess.run([claude, "--version"], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise TriageFailed("Claude Code is not installed on this node") from None
    found = (done.stdout.split() or ["nothing"])[0]
    if found != wanted:
        raise TriageFailed(f"Claude Code {wanted} is required, found {found}")


def check_mcp_config(mcp_config: Path, env: dict) -> None:
    """Make sure every variable in the MCP config is set and the image is pinned.

    Claude Code keeps an unset ${VAR} as literal text, so this catches it first.

    Args:
        mcp_config: file that lists the MCP servers
        env: the variables from build_env

    Raises:
        TriageFailed: if a variable is missing or the image has no digest
    """
    wanted = set(re.findall(r"\$\{(\w+)", mcp_config.read_text("utf-8")))
    missing = sorted(name for name in wanted if not env.get(name))
    if missing:
        raise TriageFailed(f"not set: {', '.join(missing)}")
    if "GITHUB_MCP_IMAGE" in wanted and not re.search(r"@sha256:[0-9a-f]{64}$", env["GITHUB_MCP_IMAGE"]):
        raise TriageFailed("GITHUB_MCP_IMAGE must be pinned by digest (name@sha256:...)")


def run_claude(command: list[str], env: dict, timeout: int) -> dict:
    """Run Claude Code from this repo and read its JSON answer.

    On a timeout the whole process group is killed, so MCP servers stop too.

    Args:
        command: the command from build_command
        env: the variables from build_env
        timeout: seconds to wait

    Returns:
        The JSON object that Claude Code printed.

    Raises:
        TriageFailed: on a timeout, or if the output is not a JSON object
    """
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        # Kill the whole group, so MCP server processes go too.
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise TriageFailed(f"timed out after {timeout} seconds") from None
    if stderr.strip():
        print(redact(stderr)[-4000:], file=sys.stderr)
    try:
        answer = json.loads(stdout)
        if not isinstance(answer, dict):
            raise ValueError
    except ValueError:
        raise TriageFailed(f"Claude Code gave no JSON (exit code {process.returncode})") from None
    return answer


def check_audit_log(audit_log: Path) -> None:
    """Prove that the hooks ran and Jenkins was reachable.

    Claude Code can skip a broken MCP entry and carry on. A report written without reading the build is a
    guess, so it is rejected here.

    Args:
        audit_log: the file the hooks wrote

    Raises:
        TriageFailed: if the file is missing or shows no successful Jenkins call
    """
    if not audit_log.exists():
        raise TriageFailed("no audit log was written, so the safety hooks may not have run")
    for line in audit_log.read_text("utf-8").splitlines():
        entry = json.loads(line)
        if entry["event"] == "used" and entry["tool"].startswith("mcp__jenkins__"):
            return
    raise TriageFailed("the agent never read anything from Jenkins")


def triage(ctx: Context, config: dict, audit_log: Path, claude: str, mcp_config: Path) -> dict:
    """Run the agent once and check its answer.

    Args:
        ctx: the failed build
        config: the settings from load_config
        audit_log: file the hooks write to
        claude: path or name of the Claude Code program
        mcp_config: file that lists the MCP servers

    Returns:
        A dict with status ok and the report, or status failed and the reason.

    Raises:
        TriageFailed: from the checks before the agent starts, or if it gives no JSON
    """
    limits = config["claude"]
    check_version(claude, limits["version"])
    with tempfile.TemporaryDirectory(prefix="triage-") as home:
        env = build_env(home, audit_log)
        check_mcp_config(mcp_config, env)
        answer = run_claude(build_command(claude, ctx, config, mcp_config), env, limits["timeout_seconds"])
        seen = load_seen(Path(env["TRIAGE_SEEN_DIR"]))

    result = {"cost_usd": answer.get("total_cost_usd"), "turns": answer.get("num_turns")}
    try:
        if answer.get("is_error") or "structured_output" not in answer:
            # On an error, such as a bad login, "result" holds the explanation.
            detail = str(answer.get("result") or "") if answer.get("is_error") else ""
            detail = redact(" ".join(detail.split()))[:200] or answer.get("subtype", "unknown")
            raise TriageFailed(f"Claude Code returned no report ({detail})")
        check_audit_log(audit_log)
        check_format(answer["structured_output"])
        report, removed = confirm_evidence(answer["structured_output"], seen)
        result["excerpt_lines_removed"] = removed
        report = validate_report(report, link_prefixes(config, ctx))
    except (TriageFailed, InvalidReport) as exc:
        return result | {"status": "failed", "reason": str(exc)}
    return result | {"status": "ok", "report": report}


def triage_once(ctx: Context, config: dict, *args) -> dict:
    """Triage, unless this failure was already reported.

    A triage that fails is forgotten, so the next failure is tried again.

    Args:
        ctx: the failed build
        config: the settings from load_config
        args: passed on to triage

    Returns:
        The result from triage, or a dict with status skipped.
    """
    seen = store(config)
    key = fingerprint(ctx) if seen else None
    if not key:
        return triage(ctx, config, *args)
    earlier = seen.claim(key, ctx.build_url)
    if earlier:
        return {"status": "skipped", "reason": f"same failure as {earlier}"}
    try:
        result = triage(ctx, config, *args)
    except BaseException:
        seen.release(key)
        raise
    if result["status"] != "ok":
        seen.release(key)
    return result | {"dedupe_key": key}


def main(argv: list[str] | None = None) -> int:
    """Command line entry point. Always writes result.json unless it crashes.

    Args:
        argv: arguments, or None to use the real command line

    Returns:
        Exit code 0. The outcome is in result.json, not in the exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--repo", default="")
    parser.add_argument("--commit", default="")
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--config", type=Path)
    default_mcp = Path(os.environ.get("TRIAGE_MCP_CONFIG") or CONFIG / "mcp.json")
    parser.add_argument("--mcp-config", type=Path, default=default_mcp)
    parser.add_argument("--claude", default=os.environ.get("CLAUDE_BIN", "claude"))
    args = parser.parse_args(argv)

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    result_path, audit_log = out / "result.json", out / "audit.jsonl"
    # A leftover file from an earlier run must never be mistaken for this one.
    result_path.unlink(missing_ok=True)
    audit_log.unlink(missing_ok=True)

    context: dict = {}
    if not triage_enabled():
        result = {"status": "skipped", "reason": "TRIAGE_ENABLED is off"}
    else:
        try:
            config = load_config(args.config)
            ctx = make_context(
                os.environ.get("JENKINS_URL", ""), args.job, args.build, args.repo, args.commit
            )
            context = ctx.as_dict()
            result = triage_once(ctx, config, audit_log, args.claude, args.mcp_config.resolve())
        except (TriageFailed, BadInput) as exc:
            result = {"status": "failed", "reason": str(exc)}

    result_path.write_text(json.dumps({"context": context, **result}, indent=2), "utf-8")
    print(f"triage {result['status']}: {result.get('reason', result.get('report', {}).get('summary', ''))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
