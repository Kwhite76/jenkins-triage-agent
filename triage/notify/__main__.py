"""Check result.json, remove secrets and send it to each configured target.

Exit code 0 means every target accepted the message.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path

from ..context import BadInput, Context, link_prefixes, load_config, make_context
from ..redact import known_secrets, redact, redact_all
from ..report import InvalidReport, is_allowed_link, validate_report
from . import message
from .base import BaseAdapter, SendFailed


def targets_for(job: str, config: dict) -> dict[str, dict]:
    """Pick the targets for a job: the first matching route, or the default.

    If TRIAGE_TARGETS is set, only the targets it names are used. That lets one
    Jenkins use fewer platforms without changing the settings file.

    Args:
        job: full job name
        config: the settings from load_config

    Returns:
        Target settings by target name.
    """
    notify = config["notify"]
    names = next(
        (r["targets"] for r in notify.get("routes", []) if fnmatchcase(job, r["jobs"])),
        notify["default"],
    )
    only = {name.strip() for name in os.environ.get("TRIAGE_TARGETS", "").split(",") if name.strip()}
    return {name: notify["targets"][name] for name in names if not only or name in only}


def load_adapter(kind: str) -> BaseAdapter:
    """Find an adapter by its file name, so a new platform needs no list to update.

    Args:
        kind: the target's type, such as slack

    Returns:
        The adapter.

    Raises:
        SendFailed: if there is no such adapter
    """
    if not re.fullmatch(r"[a-z][a-z0-9_]*", kind):
        raise SendFailed("invalid target type")
    try:
        return importlib.import_module(f"{__package__}.adapters.{kind}").Adapter()
    except ModuleNotFoundError:
        raise SendFailed(f"there is no adapter for {kind}") from None


def webhook_variable(target: str) -> str:
    """Name the environment variable that holds a target's webhook.

    Args:
        target: target name, such as slack-ci

    Returns:
        The variable name, such as TRIAGE_WEBHOOK_SLACK_CI.
    """
    return "TRIAGE_WEBHOOK_" + re.sub(r"\W", "_", target).upper()


def read_result(path: Path, ctx: Context, config: dict) -> tuple[dict | None, str]:
    """Read result.json without trusting it.

    Args:
        path: the file from the runner
        ctx: the failed build
        config: the settings from load_config

    Returns:
        (report, "") if usable, (None, reason) if not, and (None, "") if triage was skipped.
    """
    try:
        result = json.loads(path.read_text("utf-8"))
        status = result["status"]
        if status == "skipped":
            return None, ""
        if status != "ok":
            return None, str(result.get("reason", "unknown reason"))
        if result["context"]["build_url"] != ctx.build_url:
            return None, "the result belongs to another build"
        report = validate_report(result["report"], link_prefixes(config, ctx))
        # The harness sets this from the audit log. The agent has no say in it.
        return report | {"prs_checked": result.get("prs_checked") is True}, ""
    except InvalidReport as exc:
        return None, str(exc)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None, "the triage run left no usable result"


def read_fix(path: Path, ctx: Context, config: dict) -> dict:
    """Read fix.json, if auto-fix ran, without trusting it.

    Args:
        path: the file from triage.fix
        ctx: the failed build
        config: the settings from load_config

    Returns:
        Its contents without secrets, or an empty dict if it is missing or can't be used.
    """
    try:
        fix = redact_all(json.loads(path.read_text("utf-8")))
        fix["status"] = str(fix["status"])
        if fix["status"] in ("opened", "merged", "held"):
            number, url = int(fix["pull"]["number"]), str(fix["pull"]["url"])
            if not is_allowed_link(url, link_prefixes(config, ctx)):
                return {}
            fix["pull"] = {"number": number, "url": url}
            fix.setdefault("reason", "the last step did not finish")
            if fix.get("tests"):
                number, url = int(fix["tests"]["build"]), str(fix["tests"]["url"])
                if not is_allowed_link(url, link_prefixes(config, ctx)):
                    return {}
                fix["tests"] = {"build": number, "url": url, "result": str(fix["tests"]["result"])}
        return fix
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def explain_no_fix(fix: dict) -> str:
    """Say why a diagnosis comes without a pull request.

    Args:
        fix: the result of read_fix

    Returns:
        One or two sentences, or empty if auto-fix is not used here.
    """
    if not fix or fix.get("quiet"):
        return ""
    if fix["status"] == "proposed":
        return "A fix was written, but no pull request was opened."
    return f"No pull request: {fix.get('reason', 'unknown reason')}"


def main(argv: list[str] | None = None) -> int:
    """Command line entry point: check, redact, route and send.

    One broken target never stops the others.

    Args:
        argv: arguments, or None to use the real command line

    Returns:
        Exit code 0 if every target accepted the message, otherwise 1.
    """
    parser = argparse.ArgumentParser(prog="triage.notify", description=__doc__)
    parser.add_argument("--job", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--repo", default="")
    parser.add_argument("--result", type=Path, default=Path("out/result.json"))
    parser.add_argument("--fix", type=Path, default=Path("out/fix.json"))
    parser.add_argument("--outcome", action="store_true", help="send how the auto-fix ended")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--dry-run", type=Path, metavar="DIR", help="write payloads here, send nothing")
    parser.add_argument("--target", help="send to this target only")
    parser.add_argument("--list-targets", action="store_true", help="print: name credential-id variable")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    targets = targets_for(args.job, config)
    if not targets:
        print("no target is left for this job, check TRIAGE_TARGETS and the routes", file=sys.stderr)
        return 1
    if args.list_targets:
        for name, target in targets.items():
            print(name, target["credential_id"], webhook_variable(name))
        return 0
    if args.target:
        targets = {args.target: targets[args.target]}

    try:
        ctx = make_context(os.environ.get("JENKINS_URL", ""), args.job, args.build, args.repo)
    except BadInput as exc:
        print(f"cannot build a message: {exc}", file=sys.stderr)
        return 1
    report, reason = read_result(args.result, ctx, config)
    if not report and not reason:
        print("triage was skipped, nothing to send")
        return 0
    if args.outcome and not report:
        lost = "The diagnosis can't be read any more. The pull request has it."
        report = {"summary": lost, "root_cause": lost, "suspect_prs": [], "other_prs": []}
    secrets = known_secrets()
    fix = read_fix(args.fix, ctx, config)
    if args.outcome and fix.get("status") not in ("opened", "merged", "held"):
        print("there was no pull request, nothing to send")
        return 0

    def sections():
        """Pick the message: the end of a fix, a new fix, a diagnosis or a failed triage.

        Returns:
            Versions of the message, longest first.
        """
        if args.outcome:
            return message.fix_finished(ctx, redact_all(report, secrets), fix)
        if not report:
            return [message.failed(ctx, redact(reason, secrets))]
        clean = redact_all(report, secrets)
        if fix.get("status") in ("opened", "merged", "held"):
            return message.fix_opened(ctx, clean, fix, config["autofix"]["auto_merge"])
        return message.versions(ctx, clean, explain_no_fix(fix))

    ok = True
    for name, target in targets.items():
        # One broken target must never stop the others.
        try:
            adapter = load_adapter(target["type"])
            payload = adapter.build(sections())
            if args.dry_run:
                args.dry_run.mkdir(parents=True, exist_ok=True)
                (args.dry_run / f"{name}.json").write_bytes(adapter.encode(payload))
                print(f"{name}: written, not sent")
                continue
            tries = adapter.send(os.environ.get(webhook_variable(name), ""), payload)
            print(f"{name}: accepted on attempt {tries}")
        except SendFailed as exc:
            ok = False
            print(f"{name}: FAILED, {exc}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"{name}: FAILED, unexpected {type(exc).__name__}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
