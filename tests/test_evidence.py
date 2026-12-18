"""Excerpts must match what the tools returned."""

import json

import pytest

from triage.evidence import confirm_evidence, confirm_line, confirm_pulls, load_seen, save_seen

# A tool answer as Claude Code passes it on: JSON packed inside text.
ANSWER = [
    {
        "type": "text",
        "text": json.dumps({"lines": ["  at Foo.bar(Foo.java:88)", "token=abc123 rejected", "x"]}),
    }
]
# A second answer, with a diff.
DIFF = {"files": [{"patch": "@@ -1 +1 @@\\n-    retries = 3\\n+    retries = None".replace("\\\\n", "\\n")}]}


@pytest.fixture
def seen(tmp_path):
    """Save both answers, as the audit hook does.

    Args:
        tmp_path: folder for the saved text

    Returns:
        Everything the agent was shown.
    """
    save_seen(tmp_path / "seen", ANSWER)
    save_seen(tmp_path / "seen", DIFF)
    return load_seen(tmp_path / "seen")


@pytest.mark.parametrize(
    "line, kept",
    [
        ("at Foo.bar(Foo.java:88)", "at Foo.bar(Foo.java:88)"),
        ("\tat   Foo.bar(Foo.java:88)", "\tat   Foo.bar(Foo.java:88)"),
        ("12: at Foo.bar(Foo.java:88)", "at Foo.bar(Foo.java:88)"),
        ("12 | at Foo.bar(Foo.java:88)", "at Foo.bar(Foo.java:88)"),
        ("token=[REDACTED] rejected", "token=[REDACTED] rejected"),
        ("at Foo.bar(...)", "at Foo.bar(...)"),
        ("+    retries = None", "+    retries = None"),
        ("at Foo.baz(Foo.java:88)", None),
        ("60 FAILURE; 61 SUCCESS", None),
        ("[REDACTED]", None),
        ("...", None),
    ],
)
def test_lines(seen, line, kept):
    """Spacing, line numbers and removed secrets are forgiven. Different words are not."""
    assert confirm_line(line, seen) == kept


def test_invented_lines_and_items_are_dropped(seen, report):
    """Real lines stay, invented ones go, and an item with nothing left goes too."""
    real = report["evidence"][0] | {"excerpt": "invented\nat Foo.bar(Foo.java:88)"}
    report["evidence"] = [real, real | {"excerpt": "all invented"}]
    clean, removed = confirm_evidence(report, seen)
    assert [e["excerpt"] for e in clean["evidence"]] == ["at Foo.bar(Foo.java:88)"]
    assert removed == 2


def test_nothing_read_means_nothing_confirmed(tmp_path, report):
    """Without a record of what was read, no evidence counts."""
    clean, _ = confirm_evidence(report, load_seen(tmp_path / "missing"))
    assert clean["evidence"] == []


@pytest.mark.parametrize(
    "answer, kept",
    [
        ([{"type": "text", "text": json.dumps([{"number": 7, "title": "x"}])}], True),
        ("see https://github.com/acme/shop/pull/7", True),
        ("Simplify totals (#7)", True),
        ("PR number 77, #71 and /pull/70", False),
        ("build 7 failed", False),
    ],
)
def test_invented_pull_requests_are_dropped(tmp_path, report, answer, kept):
    """A PR that no tool returned can't be listed, as a suspect or as checked."""
    report["other_prs"] = [report["other_prs"][0] | {"number": 7}]
    save_seen(tmp_path, answer)
    clean = confirm_pulls(report, load_seen(tmp_path))
    assert bool(clean["suspect_prs"]) is kept and bool(clean["other_prs"]) is kept
