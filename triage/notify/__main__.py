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
from ..report import InvalidReport, validate_report
from . import message
from .base import BaseAdapter, SendFailed


def targets_for(job: str, config: dict) -> dict[str, dict]:
    """The targets for this job: the first matching route, or the default."""
    notify = config["notify"]
    names = next(
        (r["targets"] for r in notify.get("routes", []) if fnmatchcase(job, r["jobs"])),
        notify["default"],
    )
    return {name: notify["targets"][name] for name in names}


def load_adapter(kind: str) -> BaseAdapter:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", kind):
        raise SendFailed("invalid target type")
    try:
        return importlib.import_module(f"{__package__}.adapters.{kind}").Adapter()
    except ModuleNotFoundError:
        raise SendFailed(f"there is no adapter for {kind}") from None


def webhook_variable(target: str) -> str:
    return "TRIAGE_WEBHOOK_" + re.sub(r"\W", "_", target).upper()


def read_result(path: Path, ctx: Context, config: dict) -> tuple[dict | None, str]:
    """(report, "") if usable, (None, reason) if not, (None, "") if skipped."""
    try:
        result = json.loads(path.read_text("utf-8"))
        status = result["status"]
        if status == "skipped":
            return None, ""
        if status != "ok":
            return None, str(result.get("reason", "unknown reason"))
        if result["context"]["build_url"] != ctx.build_url:
            return None, "the result belongs to another build"
        return validate_report(result["report"], link_prefixes(config, ctx)), ""
    except InvalidReport as exc:
        return None, str(exc)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None, "the triage run left no usable result"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="triage.notify", description=__doc__)
    parser.add_argument("--job", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--repo", default="")
    parser.add_argument("--result", type=Path, default=Path("out/result.json"))
    parser.add_argument("--config", type=Path)
    parser.add_argument("--dry-run", type=Path, metavar="DIR", help="write payloads here, send nothing")
    parser.add_argument("--target", help="send to this target only")
    parser.add_argument("--list-targets", action="store_true", help="print: name credential-id variable")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    targets = targets_for(args.job, config)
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
    secrets = known_secrets()

    ok = True
    for name, target in targets.items():
        # One broken target must never stop the others.
        try:
            adapter = load_adapter(target["type"])
            if report:
                payload = adapter.build(message.versions(ctx, redact_all(report, secrets)))
            else:
                payload = adapter.build([message.failed(ctx, redact(reason, secrets))])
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
