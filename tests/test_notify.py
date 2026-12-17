"""Contract tests: every adapter gets the same fixtures and must keep the same promises.

Adapters are found by looking in the adapters folder, so a new one is tested
as soon as its file exists.
"""

import json
import pkgutil
import re

import pytest

from triage.context import load_config, make_context
from triage.notify import __main__ as cli
from triage.notify import adapters, base, message
from triage.notify.base import Response, SendFailed

KINDS = sorted(m.name for m in pkgutil.iter_modules(adapters.__path__))
CTX = make_context("https://jenkins.example/", "shop/api", 42, "acme/shop")
ORDER = [
    "Build failed", "Category", "Confidence", "Root cause",
    "Top evidence", "Likely related PRs", "Next step",
]  # fmt: skip
SUCCESS = {
    "slack": Response(200, {}, "ok"),
    "discord": Response(200, {}, '{"id": "1"}'),
    "teams": Response(202, {}, ""),
}
LIMITED = {
    "slack": Response(429, {"Retry-After": "7"}, "rate_limited"),
    "discord": Response(429, {}, '{"message": "slow down", "retry_after": 7.0, "global": false}'),
    "teams": Response(429, {}, ""),
}
WEBHOOK = "https://hook.example/secret-path"


@pytest.fixture(params=KINDS)
def kind(request):
    return request.param


@pytest.fixture
def adapter(kind):
    return cli.load_adapter(kind)


def strings(value):
    """Every string in a payload, in order."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def decoded(payload):
    text = "\n".join(strings(payload))
    for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&")):
        text = text.replace(entity, char)
    return text


def shown(payload):
    """Roughly what a reader sees, with escaping undone."""
    text = decoded(payload)
    return re.sub(r"\\([^\w\s]|_)", r"\1", text)


def build(adapter, report):
    return adapter.build(message.versions(CTX, report))


def test_every_platform_has_fixtures():
    assert set(KINDS) == set(SUCCESS) == set(LIMITED)


def test_normal_result(adapter, report):
    payload = build(adapter, report)
    text = shown(payload)
    spots = [text.index(label) for label in ORDER[1:]]
    assert spots == sorted(spots), "fields are out of order"
    assert text.index("Build failed") < spots[0]
    for expected in (
        CTX.build_url, "shop/api #42", "code", "high", report["root_cause"],
        report["evidence"][0]["excerpt"], "PR #7", report["suspect_prs"][0]["url"],
        report["suggested_next_step"],
    ):  # fmt: skip
        assert expected in text


def test_very_long_evidence_is_cut_first(adapter, report):
    report["root_cause"] = "R" * 1500
    report["evidence"] = [{**report["evidence"][0], "excerpt": "long line of log output\n" * 80}] * 10
    payload = build(adapter, report)
    assert adapter.fits(payload)
    text = shown(payload)
    assert text.count("R" * 1500) == 1
    assert CTX.build_url in text
    assert "[shortened]" in text
    assert report["suggested_next_step"] in text and report["suspect_prs"][0]["reason"] in text


@pytest.mark.parametrize("char", ["&", "<", "*", "\\", "`", "é", "漢", "😀", '"', "_"])
def test_worst_case_still_keeps_root_cause_and_link(adapter, report, char):
    """The longest report the schema allows, made of characters that grow when escaped."""
    report["root_cause"] = char * 1500
    report["suggested_next_step"] = char * 600
    report["evidence"] = [{**report["evidence"][0], "source": char * 900, "excerpt": char * 2000}] * 10
    pr = {**report["suspect_prs"][0], "title": char * 900, "file": char * 900, "reason": char * 500}
    report["suspect_prs"] = [pr] * 5
    payload = build(adapter, report)
    assert adapter.fits(payload)
    assert CTX.build_url in shown(payload)
    assert root_cause_of(payload).count(char) >= 1500


def root_cause_of(payload):
    text = decoded(payload)
    return text[text.index("Root cause") : text.index("Top evidence")]


def test_root_cause_is_complete_when_slack_splits_it(report):
    report["root_cause"] = "<&>" * 500
    slack = cli.load_adapter("slack")
    payload = build(slack, report)
    assert all(len(b["text"]["text"]) <= 3000 for b in payload["blocks"])
    assert not any(re.search(r"&\w*$", b["text"]["text"]) for b in payload["blocks"])
    assert root_cause_of(payload).count("<") == 500


def test_special_characters(adapter, report):
    nasty = 'a < b && c > d "quoted" \\path *bold* _it_ `tick` ``` [x](http://y) | 日本 😀'
    report["root_cause"] = nasty
    report["evidence"][0]["excerpt"] = f"one\n```\n{nasty}\x00\x1b[31m\u202e"
    payload = build(adapter, report)
    assert json.loads(adapter.encode(payload)) == payload
    assert nasty in shown(payload)
    assert not re.search(r"[\x00-\x08\x1b\u202e]", "".join(strings(payload)))


MENTIONS = (
    "@everyone @here @channel @EVERYONE <!channel> <!here> <!subteam^S1> <@U123> <@&99> <#C1> <at>Bob</at>"
)
LIVE = re.compile(r"@(everyone|here|channel)|<[@!#]|</?at\b", re.IGNORECASE)


def test_mentions_are_harmless_everywhere(adapter, report):
    report["root_cause"] = report["suggested_next_step"] = MENTIONS
    report["evidence"][0].update(source=MENTIONS, excerpt=f"INFO starting\n{MENTIONS}")
    report["suspect_prs"][0].update(title=MENTIONS, file=MENTIONS, reason=MENTIONS)
    payload = build(adapter, report)
    assert "everyone" in shown(payload)
    assert not LIVE.search(shown(payload))


def test_discord_allows_no_mentions(report):
    assert build(cli.load_adapter("discord"), report)["allowed_mentions"] == {"parse": []}


def test_slack_does_not_auto_link_names(report):
    blocks = build(cli.load_adapter("slack"), report)["blocks"]
    assert all(b["text"]["verbatim"] is True for b in blocks)


def test_teams_puts_untrusted_text_only_where_markdown_is_off(report):
    for target in (report["evidence"][0], report["suspect_prs"][0]):
        for key in ("source", "excerpt", "title", "file", "reason"):
            if key in target:
                target[key] = "UNTRUSTED"
    report["root_cause"] = report["suggested_next_step"] = "UNTRUSTED"
    card = build(cli.load_adapter("teams"), report)["attachments"][0]["content"]
    markdown = [e["text"] for e in card["body"] if e["type"] == "TextBlock"]
    assert markdown and not any("UNTRUSTED" in t for t in markdown)
    assert "entities" not in card["msteams"]


def test_a_link_cannot_break_out(adapter, report):
    report["evidence"][0]["link"] = "https://jenkins.example/x) [click](https://evil.example/|y>"
    text = "\n".join(strings(build(adapter, report)))
    assert "https://jenkins.example/x%29%20%5Bclick%5D%28https://evil.example/%7Cy%3E" in text


def test_missing_output_message(adapter):
    payload = adapter.build([message.failed(CTX, "the triage run left no usable result")])
    text = shown(payload)
    assert adapter.fits(payload)
    assert "Triage failed" in text and CTX.build_url in text and "no usable result" in text


class Wire:
    """A fake network that gives these answers in turn."""

    def __init__(self, *answers):
        self.answers, self.sent, self.waits = list(answers), [], []

    def __call__(self, url, data):
        self.sent.append((url, data))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def send(self, adapter, payload=None):
        return adapter.send(WEBHOOK, payload or {"a": 1}, transport=self, sleep=self.waits.append)


def test_success_code(kind, adapter):
    assert Wire(SUCCESS[kind]).send(adapter) == 1


def test_rate_limit_then_success(kind, adapter):
    wire = Wire(LIMITED[kind], SUCCESS[kind])
    assert wire.send(adapter) == 2
    assert wire.waits[0] >= (1 if kind == "teams" else 7)
    assert wire.sent[0] == wire.sent[1]


def test_temporary_failures_back_off(kind, adapter):
    wire = Wire(Response(503, {}, ""), TimeoutError(), Response(500, {}, ""), SUCCESS[kind])
    assert wire.send(adapter) == 4
    assert wire.waits == sorted(wire.waits)


def test_gives_up_without_leaking_the_webhook(adapter):
    wire = Wire(*[OSError(f"cannot reach {WEBHOOK}")] * 4)
    with pytest.raises(SendFailed) as caught:
        wire.send(adapter)
    assert "secret-path" not in str(caught.value)
    assert len(wire.sent) == 4 and len(wire.waits) == 3


@pytest.mark.parametrize("status", [302, 400, 401, 403, 404, 410, 413])
def test_permanent_failures_are_not_retried(adapter, status):
    wire = Wire(Response(status, {}, "invalid_payload"))
    with pytest.raises(SendFailed, match=str(status)):
        wire.send(adapter)
    assert wire.waits == []


def test_long_waits_are_capped(adapter, kind):
    wire = Wire(Response(429, {"retry-after": "86400"}, ""), SUCCESS[kind])
    wire.send(adapter)
    assert wire.waits == [base.LONGEST_WAIT]


@pytest.mark.parametrize("webhook", ["", "http://plain.example/x"])
def test_webhook_must_be_https(adapter, webhook):
    with pytest.raises(SendFailed, match="https"):
        adapter.send(webhook, {}, transport=Wire())


# The command line, which ties it together.


@pytest.fixture
def notify(tmp_path, jenkins_env, monkeypatch):
    sent = []

    def fake_post(url, data):
        sent.append((url, json.loads(data)))
        kind = url.split("//")[1].split(".")[0]
        if kind == "broken":
            raise OSError("down")
        return SUCCESS[kind]

    monkeypatch.setattr(base.BaseAdapter.send, "__defaults__", (fake_post, lambda _: None))
    for kind in KINDS:
        monkeypatch.setenv(f"TRIAGE_WEBHOOK_{kind.upper()}_CI", f"https://{kind}.example/hook-secret")

    def call(result, *extra):
        path = tmp_path / "result.json"
        if result is not None:
            path.write_text(result if isinstance(result, str) else json.dumps(result))
        argv = ["--job", "shop/api", "--build", "42", "--repo", "acme/shop", "--result", str(path)]
        return cli.main([*argv, *extra]), sent

    return call


def ok(report):
    return {"status": "ok", "context": CTX.as_dict(), "report": report}


def test_sends_to_every_target(notify, report):
    code, sent = notify(ok(report))
    assert code == 0 and len(sent) == len(KINDS)


def test_one_broken_target_does_not_stop_the_others(notify, report, monkeypatch, capsys):
    monkeypatch.setenv("TRIAGE_WEBHOOK_TEAMS_CI", "https://broken.example/hook-secret")
    code, sent = notify(ok(report))
    assert code == 1
    assert {u.split("//")[1].split(".")[0] for u, _ in sent} == {"broken", "slack", "discord"}
    error = capsys.readouterr().err
    assert "teams-ci: FAILED" in error and "hook-secret" not in error


@pytest.mark.parametrize(
    "result",
    [
        None,
        "",
        "{broken",
        "[]",
        {"status": "ok"},
        {"status": "ok", "context": CTX.as_dict(), "report": {"category": "code"}},
        {"status": "failed", "reason": "timed out"},
    ],
    ids=["missing", "empty", "broken", "list", "no-report", "bad-report", "failed"],
)
def test_bad_results_send_triage_failed(notify, result):
    code, sent = notify(result)
    assert code == 0 and len(sent) == len(KINDS)
    for _, payload in sent:
        assert "Triage failed" in shown(payload) and CTX.build_url in shown(payload)


def test_result_from_another_build_is_refused(notify, report):
    other = ok(report)
    other["context"]["build_url"] = "https://jenkins.example/job/other/1/"
    _, sent = notify(other)
    assert all("another build" in shown(p) for _, p in sent)


def test_skipped_sends_nothing(notify):
    assert notify({"status": "skipped"}) == (0, [])


def test_secrets_are_removed_before_sending(notify, report):
    report["root_cause"] = "Login failed with password=hunter22 and jenkins-token-value"
    _, sent = notify(ok(report))
    for _, payload in sent:
        assert "hunter22" not in shown(payload) and "jenkins-token-value" not in shown(payload)


def test_dry_run_writes_exactly_what_would_be_sent(notify, report, tmp_path):
    _, sent = notify(ok(report))
    real = {url.split("//")[1].split(".")[0]: payload for url, payload in sent}
    sent.clear()
    code, sent = notify(ok(report), "--dry-run", str(tmp_path / "dry"))
    assert code == 0 and sent == []
    for kind in KINDS:
        assert json.loads((tmp_path / "dry" / f"{kind}-ci.json").read_bytes()) == real[kind]


def test_list_targets(notify, capsys):
    notify(None, "--list-targets")
    lines = capsys.readouterr().out.split("\n")
    assert "slack-ci triage-slack-webhook TRIAGE_WEBHOOK_SLACK_CI" in lines


def test_single_target(notify, report):
    code, sent = notify(ok(report), "--target", "slack-ci")
    assert code == 0 and [url.split("//")[1].split(".")[0] for url, _ in sent] == ["slack"]


def test_routing():
    config = {
        "notify": {
            "targets": {"a": {"type": "slack"}, "b": {"type": "teams"}},
            "default": ["a"],
            "routes": [{"jobs": "pay/*", "targets": ["b"]}, {"jobs": "*/main", "targets": ["a", "b"]}],
        }
    }
    assert list(cli.targets_for("pay/main", config)) == ["b"]
    assert list(cli.targets_for("shop/main", config)) == ["a", "b"]
    assert list(cli.targets_for("shop/dev", config)) == ["a"]


def test_shipped_config_is_consistent():
    notify = load_config()["notify"]
    used = set(notify["default"]).union(*(r["targets"] for r in notify["routes"]))
    assert used <= set(notify["targets"])
    for target in notify["targets"].values():
        assert target["type"] in KINDS and target["credential_id"]


def test_a_new_platform_needs_only_its_own_file():
    with pytest.raises(SendFailed, match="no adapter"):
        cli.load_adapter("pager")
    with pytest.raises(SendFailed, match="invalid"):
        cli.load_adapter("../slack")
