"""Excerpts must match what the tools returned."""

import json

import pytest

from triage.evidence import confirm_evidence, confirm_line, load_seen, save_seen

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
