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
from triage.notify.message import COLORS

from .conftest import REAL

# Every adapter that exists.
KINDS = sorted(m.name for m in pkgutil.iter_modules(adapters.__path__))
# The failed build in these tests.
CTX = make_context("https://jenkins.example/", "shop/api", 42, "acme/shop")
# The fields, in the order every platform must show them.
ORDER = [
    "Build failed", "What happened", "Why it failed", "What changed before it failed",
    "Other recent PRs checked", "Evidence", "Next step",
]  # fmt: skip
# What each platform answers when it takes a message.
SUCCESS = {
    "slack": Response(200, {}, "ok"),
    "discord": Response(200, {}, '{"id": "1"}'),
    "teams": Response(202, {}, ""),
}
# What each platform answers when it is rate limited.
LIMITED = {
    "slack": Response(429, {"Retry-After": "7"}, "rate_limited"),
    "discord": Response(429, {}, '{"message": "slow down", "retry_after": 7.0, "global": false}'),
    "teams": Response(429, {}, ""),
}
# A made-up webhook whose path must never be logged.
WEBHOOK = "https://hook.example/secret-path"


@pytest.fixture(params=KINDS)
def kind(request):
    """Repeat the test for every adapter.

    Args:
        request: pytest's current parameter

    Returns:
        The adapter's name.
    """
    return request.param


@pytest.fixture
def adapter(kind):
    """Load the adapter under test.

    Args:
        kind: the adapter's name

    Returns:
        The adapter.
    """
    return cli.load_adapter(kind)


def strings(value):
    """Walk a payload and find its text.

    Args:
        value: any JSON value

    Yields:
        Every string, in order.
    """
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def decoded(payload):
    """Join a payload's text, with HTML entities undone.

    Args:
        payload: what would be sent

    Returns:
        The text.
    """
    text = "\n".join(strings(payload))
    for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&")):
        text = text.replace(entity, char)
    return text


def shown(payload):
    """Show roughly what a reader sees, with all escaping undone.

    Args:
        payload: what would be sent

    Returns:
        The text.
    """
    text = decoded(payload)
    return re.sub(r"\\([^\w\s]|_)", r"\1", text)


def build(adapter, report):
    """Build the payload for a report.

    Args:
        adapter: the adapter
        report: a valid report

    Returns:
        The payload.
    """
    return adapter.build(message.versions(CTX, report | {"prs_checked": True}))


def test_every_platform_has_fixtures():
    """A new adapter must come with success and rate limit examples."""
    assert set(KINDS) == set(SUCCESS) == set(LIMITED)


def test_normal_result(adapter, report):
    """Every field is shown, in the agreed order."""
    payload = build(adapter, report)
    text = shown(payload)
    spots = [text.index(label) for label in ORDER[1:]]
    assert spots == sorted(spots), "fields are out of order"
    assert text.index("Build failed") < spots[0]
    for expected in (
        CTX.build_url, "shop/api #42", report["summary"], "code", "high", report["root_cause"],
        report["evidence"][0]["excerpt"], "PR #7", report["suspect_prs"][0]["url"],
        report["suspect_prs"][0]["reason"], "PR #6", report["other_prs"][0]["reason"],
        report["suggested_next_step"],
    ):  # fmt: skip
        assert expected in text


def test_very_long_evidence_is_cut_first(adapter, report):
    """Long evidence is shortened and nothing else is."""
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
    """The longest allowed report, in characters that grow when escaped, still fits."""
    report["root_cause"] = char * 1500
    report["suggested_next_step"] = char * 600
    report["evidence"] = [{**report["evidence"][0], "source": char * 900, "excerpt": char * 2000}] * 10
    pr = {**report["suspect_prs"][0], "title": char * 900, "file": char * 900, "reason": char * 500}
    report["suspect_prs"] = [pr] * 5
    report["other_prs"] = [{**report["other_prs"][0], "title": char * 900, "reason": char * 300}] * 10
    report["summary"] = char * 300
    payload = build(adapter, report)
    assert adapter.fits(payload)
    assert CTX.build_url in shown(payload)
    assert root_cause_of(payload).count(char) >= 1500


def root_cause_of(payload):
    """Cut out the root cause part of a message.

    Args:
        payload: what would be sent

    Returns:
        The text between its heading and the next one.
    """
    text = decoded(payload)
    return text[text.index("Why it failed") : text.index("What changed before it failed")]


def slack_blocks(payload):
    """List every block of a Slack message, also those inside attachments.

    Args:
        payload: what would be sent

    Returns:
        The blocks, in display order.
    """
    return payload["blocks"] + [b for a in payload["attachments"] for b in a["blocks"]]


def test_root_cause_is_complete_when_slack_splits_it(report):
    """Splitting over Slack blocks loses nothing and breaks no entity."""
    report["root_cause"] = "<&>" * 500
    slack = cli.load_adapter("slack")
    payload = build(slack, report)
    blocks = slack_blocks(payload)
    assert all(len(b["text"]["text"]) <= 3000 for b in blocks)
    assert not any(re.search(r"&\w*$", b["text"]["text"]) for b in blocks)
    assert root_cause_of(payload).count("<") == 500


def test_special_characters(adapter, report):
    """Quotes, backslashes, Markdown and emoji show as written. Control characters are gone."""
    nasty = 'a < b && c > d "quoted" \\path *bold* _it_ `tick` ``` [x](http://y) | 日本 😀'
    report["root_cause"] = nasty
    report["evidence"][0]["excerpt"] = f"one\n```\n{nasty}\x00\x1b[31m\u202e"
    payload = build(adapter, report)
    assert json.loads(adapter.encode(payload)) == payload
    assert nasty in shown(payload)
    assert not re.search(r"[\x00-\x08\x1b\u202e]", "".join(strings(payload)))


# Every kind of mention on the three platforms.
MENTIONS = (
    "@everyone @here @channel @EVERYONE <!channel> <!here> <!subteam^S1> <@U123> <@&99> <#C1> <at>Bob</at>"
)
# A mention that would still notify someone.
LIVE = re.compile(r"@(everyone|here|channel)|<[@!#]|</?at\b", re.IGNORECASE)


def test_mentions_are_harmless_everywhere(adapter, report):
    """No mention survives in any field on any platform."""
    report["root_cause"] = report["suggested_next_step"] = MENTIONS
    report["evidence"][0].update(source=MENTIONS, excerpt=f"INFO starting\n{MENTIONS}")
    report["suspect_prs"][0].update(title=MENTIONS, file=MENTIONS, reason=MENTIONS)
    report["other_prs"][0].update(title=MENTIONS, reason=MENTIONS)
    report["summary"] = MENTIONS
    payload = build(adapter, report)
    assert "everyone" in shown(payload)
    assert not LIVE.search(shown(payload))


def test_discord_allows_no_mentions(report):
    """Discord is told to notify nobody."""
    assert build(cli.load_adapter("discord"), report)["allowed_mentions"] == {"parse": []}


def test_slack_does_not_auto_link_names(report):
    """Slack is told not to turn plain names into mentions."""
    blocks = slack_blocks(build(cli.load_adapter("slack"), report))
    prose = [b for b in blocks if b["type"] == "section"]
    assert prose and all(b["text"]["verbatim"] is True for b in prose)


def test_teams_puts_untrusted_text_only_where_markdown_is_off(report):
    """The agent's text never reaches a Teams element that reads Markdown."""
    for target in (report["evidence"][0], report["suspect_prs"][0], report["other_prs"][0]):
        for key in ("source", "excerpt", "title", "file", "reason"):
            if key in target:
                target[key] = "UNTRUSTED"
    report["root_cause"] = report["suggested_next_step"] = report["summary"] = "UNTRUSTED"
    card = build(cli.load_adapter("teams"), report)["attachments"][0]["content"]
    elements = card["body"] + [e for box in card["body"] for e in box.get("items", [])]
    markdown = [e["text"] for e in elements if e["type"] == "TextBlock"]
    assert markdown and not any("UNTRUSTED" in t for t in markdown)
    assert "entities" not in card["msteams"]


def test_a_link_cannot_break_out(adapter, report):
    """Brackets in a link can't start a second link."""
    report["evidence"][0]["link"] = "https://jenkins.example/x) [click](https://evil.example/|y>"
    text = "\n".join(strings(build(adapter, report)))
    assert "https://jenkins.example/x%29%20%5Bclick%5D%28https://evil.example/%7Cy%3E" in text


def test_missing_output_message(adapter):
    """The "Triage failed" message has the build link and the reason."""
    payload = adapter.build([message.failed(CTX, "the triage run left no usable result")])
    text = shown(payload)
    assert adapter.fits(payload)
    assert "Triage failed" in text and CTX.build_url in text and "no usable result" in text


class Wire:
    """A fake network that gives these answers in turn.

    Attributes:
        answers: answers still to give
        sent: (address, bytes) of each request
        waits: seconds waited between tries
    """

    def __init__(self, *answers):
        """Set the answers.

        Args:
            answers: Response objects, or exceptions to raise
        """
        self.answers, self.sent, self.waits = list(answers), [], []

    def __call__(self, url, data):
        """Stand in for base.post.

        Args:
            url: the address
            data: the bytes

        Returns:
            The next answer.

        Raises:
            Exception: if the next answer is one
        """
        self.sent.append((url, data))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def send(self, adapter, payload=None):
        """Send a payload over this fake network.

        Args:
            adapter: the adapter
            payload: the payload, or None for a tiny one

        Returns:
            The number of attempts.
        """
        return adapter.send(WEBHOOK, payload or {"a": 1}, transport=self, sleep=self.waits.append)


def test_success_code(kind, adapter):
    """Each platform's own success code is accepted at once."""
    assert Wire(SUCCESS[kind]).send(adapter) == 1


def test_rate_limit_then_success(kind, adapter):
    """After a rate limit, it waits as long as asked and sends the same bytes."""
    wire = Wire(LIMITED[kind], SUCCESS[kind])
    assert wire.send(adapter) == 2
    assert wire.waits[0] >= (1 if kind == "teams" else 7)
    assert wire.sent[0] == wire.sent[1]


def test_temporary_failures_back_off(kind, adapter):
    """Server errors and timeouts are retried with growing waits."""
    wire = Wire(Response(503, {}, ""), TimeoutError(), Response(500, {}, ""), SUCCESS[kind])
    assert wire.send(adapter) == 4
    assert wire.waits == sorted(wire.waits)


def test_gives_up_without_leaking_the_webhook(adapter):
    """After the last try, the error does not contain the webhook URL."""
    wire = Wire(*[OSError(f"cannot reach {WEBHOOK}")] * 4)
    with pytest.raises(SendFailed) as caught:
        wire.send(adapter)
    assert "secret-path" not in str(caught.value)
    assert len(wire.sent) == 4 and len(wire.waits) == 3


@pytest.mark.parametrize("status", [302, 400, 401, 403, 404, 410, 413])
def test_permanent_failures_are_not_retried(adapter, status):
    """Redirects and client errors fail at once."""
    wire = Wire(Response(status, {}, "invalid_payload"))
    with pytest.raises(SendFailed, match=str(status)):
        wire.send(adapter)
    assert wire.waits == []


def test_long_waits_are_capped(adapter, kind):
    """A request to wait a day is cut to the longest wait."""
    wire = Wire(Response(429, {"retry-after": "86400"}, ""), SUCCESS[kind])
    wire.send(adapter)
    assert wire.waits == [base.LONGEST_WAIT]


@pytest.mark.parametrize("webhook", ["", "http://plain.example/x"])
def test_webhook_must_be_https(adapter, webhook):
    """A missing or plain http webhook is refused."""
    with pytest.raises(SendFailed, match="https"):
        adapter.send(webhook, {}, transport=Wire())


# The command line, which ties it together.


# What triage.fix leaves behind after it merged a fix.
FIX = {
    "status": "merged",
    "base": "main",
    "title": "Restore the empty cart check",
    "explanation": "An empty cart counts as no items again.",
    "files": {"src/PriceService.java": "..."},
    "diff": "--- a/src/PriceService.java\n+++ b/src/PriceService.java\n@@ -88 +88 @@\n-sum(x)\n+sum(x or [])",
    "pull": {"number": 8, "url": "https://github.com/acme/shop/pull/8"},
    "test_job": "shop/check",
    "tests": {"job": "shop/check", "build": 5, "url": f"{CTX.build_url[:-3]}5/", "result": "SUCCESS"},
    "review": {"verdict": "approve", "summary": "The test now gets 0.", "concerns": ["No log line."]},
}


def test_fix_opened_message(adapter, report):
    """It says what happened, why, how it is fixed, where, and what comes next, in that order."""
    text = shown(adapter.build(message.fix_opened(CTX, report, FIX, True)))
    expected = [
        "Fix proposed", "shop/api #42", "What happened", report["summary"], "Why it failed",
        report["root_cause"], "What changed before it failed", "PR #7", "Other recent PRs checked",
        "What the fix changes", "PR #8", FIX["title"], FIX["explanation"], "Changed: src/PriceService.java",
        "-sum(x)", "+sum(x or [])", "Next step", "The tests run on it now", "merged at once",
    ]  # fmt: skip
    spots = [text.index(part) for part in expected]
    assert spots == sorted(spots)
    assert FIX["pull"]["url"] in text and CTX.build_url in text
    assert "a person can merge it" in shown(adapter.build(message.fix_opened(CTX, report, FIX, False)))


def test_fix_finished_message(adapter, report):
    """A merge and a fix that waits for a person read differently."""
    text = shown(adapter.build(message.fix_finished(CTX, report, FIX)))
    for part in (
        "Fix merged", report["summary"], report["root_cause"], "PR #7", "PR #8", FIX["explanation"],
        "+sum(x or [])", "The test now gets 0.", "No log line.", "Test build #5",
        "Passed on this fix", "main",
    ):  # fmt: skip
        assert part in text
    held = FIX | {"status": "held", "reason": "the reviewer rejected it"}
    text = shown(adapter.build(message.fix_finished(CTX, report, held)))
    assert "Fix needs a person" in text and "rejected it" in text and "Fix merged" not in text
    failed = held | {"tests": FIX["tests"] | {"result": "FAILURE"}}
    assert "Ended as FAILURE" in shown(adapter.build(message.fix_finished(CTX, report, failed)))
    wrong = held | {"review": FIX["review"] | {"false_claims": ["No docstring changed."]}}
    assert "Wrong in the description: No docstring" in shown(
        adapter.build(message.fix_finished(CTX, report, wrong))
    )
    del held["review"], held["tests"]
    assert "tests did not finish" in shown(adapter.build(message.fix_finished(CTX, report, held)))
    del held["test_job"]
    assert "No test job is set" in shown(adapter.build(message.fix_finished(CTX, report, held)))
    assert "no finished review" in shown(adapter.build(message.fix_finished(CTX, report, held)))


@pytest.mark.parametrize("char", ["&", "<", "*", "\\", "漢", "😀"])
def test_the_longest_fix_messages_fit(adapter, report, char):
    """The root cause and the links survive, whatever the agents wrote."""
    report["root_cause"], report["summary"] = char * 1500, char * 300
    report["suspect_prs"] *= 5
    review = {"summary": char * 800, "false_claims": [char * 300] * 4, "concerns": [char * 300] * 8}
    files = {f"{'x' * 200}{n}": "" for n in range(5)}
    long = FIX | {"title": char * 100, "explanation": char * 1000, "files": files, "review": review}
    long["diff"] = f"+{char * 200}\n" * 50
    payload = adapter.build(message.fix_opened(CTX, report, long, True))
    assert adapter.fits(payload) and FIX["pull"]["url"] in shown(payload)
    assert root_cause_of(payload).count(char) >= 1500
    long |= {"status": "held", "reason": char * 900}
    payload = adapter.build(message.fix_finished(CTX, report, long))
    assert adapter.fits(payload) and FIX["pull"]["url"] in shown(payload)


def every_message(report):
    """Make each kind of message once.

    Args:
        report: a valid report

    Returns:
        The versions of each message, by its title.
    """
    held = FIX | {"status": "held", "reason": "the reviewer rejected it"}
    return {
        "Build failed": message.versions(CTX, report, "flaky is not fixed"),
        "Fix proposed": message.fix_opened(CTX, report, FIX, True),
        "Fix merged": message.fix_finished(CTX, report, FIX),
        "Fix needs a person": message.fix_finished(CTX, report, held),
        "Triage failed": [message.failed(CTX, "timed out")],
    }


def test_every_message_says_what_why_what_changed_and_what_next(report):
    """Readers find the same parts everywhere, each in its own color."""
    for title, versions in every_message(report).items():
        for sections in versions:
            labels = {section.label: section.tone for section in sections}
            assert sections[0].label == title
            assert labels["What happened"] == "problem"
            assert next(tone for label, tone in labels.items() if label.startswith("Why")) == "cause"
            assert labels["What changed before it failed"] == "change" and labels["Next step"] == "next"
            assert title not in ("Fix proposed", "Fix merged") or labels["What the fix changes"] == "good"


def test_titles_are_large_and_sections_are_colored(report):
    """Each platform uses its own way to do that."""
    for title, versions in every_message(report).items():
        sections = next(iter(versions))
        colors = [COLORS[section.tone] for section in sections[1:]]
        discord = cli.load_adapter("discord").render(sections)
        assert re.match(rf"# \S+ {title}\n", discord["content"])
        assert [f"#{e['color']:06X}" for e in discord["embeds"]] == colors
        assert all(e["description"].startswith("## ") for e in discord["embeds"])
        slack = cli.load_adapter("slack").render(sections)
        assert slack["blocks"][0]["type"] == "header" and title in slack["blocks"][0]["text"]["text"]
        assert [a["color"] for a in slack["attachments"]] == colors
        assert all(a["blocks"][0]["type"] == "header" for a in slack["attachments"])
        body = cli.load_adapter("teams").render(sections)["attachments"][0]["content"]["body"]
        assert body[0]["size"] == "ExtraLarge" and title in body[0]["text"]
        boxes = [e for e in body if e["type"] == "Container"]
        assert len(boxes) == len(colors) and len({box["style"] for box in boxes}) >= 4
        assert all(box["items"][0]["size"] == "Large" for box in boxes)


def test_unchecked_pull_requests_are_admitted(adapter, report):
    """If the PRs were never listed, the message says so, whatever the agent claims."""
    text = shown(adapter.build(message.versions(CTX, report)))
    assert "were not checked" in text and "PR #6" not in text
    report |= {"prs_checked": True, "other_prs": []}
    assert "No others needed a closer look" in shown(adapter.build(message.versions(CTX, report)))


def test_mentions_are_harmless_in_fix_messages(adapter, report):
    """No mention survives in what the fixing agents wrote."""
    review = {"summary": MENTIONS, "false_claims": [MENTIONS], "concerns": [MENTIONS]}
    nasty = FIX | {"title": MENTIONS, "explanation": MENTIONS, "files": {MENTIONS: ""}, "review": review}
    for versions in (
        message.fix_opened(CTX, report, nasty, True),
        message.fix_finished(CTX, report, nasty | {"status": "held", "reason": MENTIONS}),
    ):
        text = shown(adapter.build(versions))
        assert "everyone" in text and not LIVE.search(text)


@pytest.fixture
def notify(tmp_path, jenkins_env, monkeypatch):
    """Run the notifier's command line over a fake network.

    Args:
        tmp_path: folder for result.json
        jenkins_env: the base environment
        monkeypatch: undoes the changes after the test

    Returns:
        The function call(result, *extra).
    """
    sent = []

    def fake_post(url, data):
        """Record the request and answer as the platform would.

        Args:
            url: the address
            data: the bytes

        Returns:
            The platform's success answer.

        Raises:
            OSError: for the target named broken
        """
        sent.append((url, json.loads(data)))
        kind = url.split("//")[1].split(".")[0]
        if kind == "broken":
            raise OSError("down")
        return SUCCESS[kind]

    monkeypatch.setattr(base.BaseAdapter.send, "__defaults__", (fake_post, lambda _: None))
    for kind in KINDS:
        monkeypatch.setenv(f"TRIAGE_WEBHOOK_{kind.upper()}_CI", f"https://{kind}.example/hook-secret")

    def call(result, *extra):
        """Write result.json and run the notifier.

        Args:
            result: its contents, raw text, or None for no file
            extra: more command line arguments

        Returns:
            (exit code, requests sent so far).
        """
        path = tmp_path / "result.json"
        if result is not None:
            path.write_text(result if isinstance(result, str) else json.dumps(result))
        # Every platform, whatever the shipped settings use by default.
        config = load_config()
        config["notify"]["default"] = list(config["notify"]["targets"])
        (tmp_path / "triage.json").write_text(json.dumps(config))
        argv = ["--job", "shop/api", "--build", "42", "--repo", "acme/shop", "--result", str(path)]
        argv += ["--config", str(tmp_path / "triage.json"), "--fix", str(tmp_path / "fix.json")]
        return cli.main([*argv, *extra]), sent

    return call


def ok(report):
    """Wrap a report as a successful result.

    Args:
        report: a valid report

    Returns:
        The contents of result.json.
    """
    return {"status": "ok", "context": CTX.as_dict(), "report": report, "prs_checked": True}


def test_sends_to_every_target(notify, report):
    """Every configured target gets the message."""
    code, sent = notify(ok(report))
    assert code == 0 and len(sent) == len(KINDS)


def test_one_broken_target_does_not_stop_the_others(notify, report, monkeypatch, capsys):
    """The other targets still get it, and the log has no webhook in it."""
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
    """A missing, broken or failed result still tells the channel, with the build link."""
    code, sent = notify(result)
    assert code == 0 and len(sent) == len(KINDS)
    for _, payload in sent:
        assert "Triage failed" in shown(payload) and CTX.build_url in shown(payload)


def test_result_from_another_build_is_refused(notify, report):
    """A leftover result is never sent for the wrong build."""
    other = ok(report)
    other["context"]["build_url"] = "https://jenkins.example/job/other/1/"
    _, sent = notify(other)
    assert all("another build" in shown(p) for _, p in sent)


def test_skipped_sends_nothing(notify):
    """A skipped triage stays silent."""
    assert notify({"status": "skipped"}) == (0, [])


def test_secrets_are_removed_before_sending(notify, report):
    """Secrets in the agent's answer never reach a channel."""
    report["root_cause"] = "Login failed with password=hunter22 and jenkins-token-value"
    _, sent = notify(ok(report))
    for _, payload in sent:
        assert "hunter22" not in shown(payload) and "jenkins-token-value" not in shown(payload)


def test_dry_run_writes_exactly_what_would_be_sent(notify, report, tmp_path):
    """Dry run files match the real payloads, and nothing is sent."""
    _, sent = notify(ok(report))
    real = {url.split("//")[1].split(".")[0]: payload for url, payload in sent}
    sent.clear()
    code, sent = notify(ok(report), "--dry-run", str(tmp_path / "dry"))
    assert code == 0 and sent == []
    for kind in KINDS:
        assert json.loads((tmp_path / "dry" / f"{kind}-ci.json").read_bytes()) == real[kind]


def test_list_targets(notify, capsys):
    """The list that the Jenkinsfile reads has the right format."""
    notify(None, "--list-targets")
    lines = capsys.readouterr().out.split("\n")
    assert "slack-ci triage-slack-webhook TRIAGE_WEBHOOK_SLACK_CI" in lines


def test_single_target(notify, report):
    """--target sends to that target only."""
    code, sent = notify(ok(report), "--target", "slack-ci")
    assert code == 0 and [url.split("//")[1].split(".")[0] for url, _ in sent] == ["slack"]


def test_routing():
    """The first matching route wins, and other jobs use the default."""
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


def test_one_jenkins_can_use_fewer_platforms(notify, report, monkeypatch, capsys):
    """TRIAGE_TARGETS limits the targets, and leaving none is an error, not silence."""
    monkeypatch.setenv("TRIAGE_TARGETS", "slack-ci, discord-ci")
    code, sent = notify(ok(report))
    assert code == 0
    assert {url.split("//")[1].split(".")[0] for url, _ in sent} == {"slack", "discord"}
    monkeypatch.setenv("TRIAGE_TARGETS", "nowhere")
    assert notify(ok(report))[0] == 1
    assert "no target is left" in capsys.readouterr().err


def test_shipped_config_is_consistent():
    """config/triage.json names only targets and adapters that exist."""
    notify = load_config(REAL)["notify"]
    used = set(notify["default"]).union(*(r["targets"] for r in notify["routes"]))
    assert used <= set(notify["targets"])
    for target in notify["targets"].values():
        assert target["type"] in KINDS and target["credential_id"]


def test_a_new_platform_needs_only_its_own_file():
    """Adapters are found by file name, and odd names are refused."""
    with pytest.raises(SendFailed, match="no adapter"):
        cli.load_adapter("pager")
    with pytest.raises(SendFailed, match="invalid"):
        cli.load_adapter("../slack")


@pytest.mark.parametrize(
    "fix, outcome, expected",
    [
        (FIX | {"status": "opened"}, [], "Fix proposed"),
        (FIX, ["--outcome"], "Fix merged"),
        (FIX | {"status": "held", "reason": "x"}, ["--outcome"], "Fix needs a person"),
        (FIX | {"status": "opened"}, ["--outcome"], "the last step did not finish"),
        ({"status": "skipped", "reason": "flaky is not fixed"}, [], "flaky is not fixed"),
        ({"status": "failed", "reason": "GitHub answered 403"}, [], "GitHub answered 403"),
        ({"status": "proposed"}, [], "no pull request was opened"),
    ],
    ids=["opened", "merged", "held", "crashed", "skipped", "failed", "dry-run"],
)
def test_fix_json_picks_the_message(notify, report, tmp_path, fix, outcome, expected):
    """Every platform gets the message that fits how far the fix got."""
    (tmp_path / "fix.json").write_text(json.dumps(fix))
    code, sent = notify(ok(report), *outcome)
    assert code == 0 and len(sent) == len(KINDS)
    assert all(expected in shown(payload) for _, payload in sent)


@pytest.mark.parametrize(
    "fix",
    [
        "{broken", "[]", {}, {"status": "skipped", "reason": "off", "quiet": True},
        FIX | {"pull": {"number": 8, "url": "https://evil.example/acme"}}, {"status": "opened"},
        FIX | {"tests": FIX["tests"] | {"url": "https://evil.example/"}},
        FIX | {"tests": {"result": "SUCCESS"}},
    ],
    ids=["broken", "list", "empty", "off", "strange-link", "no-pull", "strange-test-link", "broken-tests"],
)  # fmt: skip
def test_a_useless_fix_json_leaves_the_diagnosis(notify, report, tmp_path, fix):
    """The normal message is sent, without a word about auto-fix, and there is no outcome to send."""
    (tmp_path / "fix.json").write_text(fix if isinstance(fix, str) else json.dumps(fix))
    _, sent = notify(ok(report))
    assert len(sent) == len(KINDS)
    assert all("Build failed" in shown(p) and "Auto-fix" not in shown(p) for _, p in sent)
    sent.clear()
    assert notify(ok(report), "--outcome") == (0, [])


def test_secrets_are_removed_from_fix_messages(notify, report, tmp_path):
    """Secrets in the fixing agents' text never reach a channel."""
    (tmp_path / "fix.json").write_text(json.dumps(FIX | {"title": "password=hunter22 jenkins-token-value"}))
    _, sent = notify(ok(report), "--outcome")
    assert sent and not any("hunter22" in shown(p) or "jenkins-token" in shown(p) for _, p in sent)
