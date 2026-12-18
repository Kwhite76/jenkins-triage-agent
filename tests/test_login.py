"""Everyone uses their own Claude login, and is asked for it once."""

import re
import stat

import pytest

from local import login
from triage.run import AUTH_VARS, ROOT

# The right shape, but not a real login.
TOKEN = "sk-ant-oat01-" + "x" * 90
# The same for an API key.
KEY = "sk-ant-api03-" + "y" * 90


@pytest.fixture
def person(monkeypatch, tmp_path):
    """Give a test someone at the keyboard, with an empty home folder.

    Args:
        monkeypatch: undoes the change after the test
        tmp_path: the home folder

    Returns:
        The function answers(choice, secret), which sets what they type.
    """
    for name in AUTH_VARS:
        # Set first, so that whatever the code sets is undone too.
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)

    def answers(choice, secret):
        """Set what the person types.

        Args:
            choice: the number
            secret: what they paste
        """
        monkeypatch.setattr("builtins.input", lambda _: choice)
        monkeypatch.setattr(login.getpass, "getpass", lambda _: secret)

    answers("", "")
    return answers


@pytest.mark.parametrize("choice, secret, name", [("1", TOKEN, AUTH_VARS[1]), ("2", KEY, AUTH_VARS[0])])
def test_asked_once_and_remembered(person, monkeypatch, capsys, choice, secret, name):
    """The first run asks, and the next one finds the saved login without showing it."""
    person(choice, f" {secret[:40]}\n{secret[40:]} ")
    assert login.ensure_login() and login.os.environ[name] == secret
    assert stat.S_IMODE(login.login_file().stat().st_mode) == 0o600
    assert secret not in capsys.readouterr().out
    monkeypatch.setenv(name, "")
    person("", "")
    assert login.ensure_login() and login.os.environ[name] == secret


def test_a_login_that_is_set_wins(person, monkeypatch):
    """Nobody is asked, and nothing is saved."""
    monkeypatch.setenv(AUTH_VARS[0], KEY)
    assert login.ensure_login() and not login.login_file().exists()


@pytest.mark.parametrize("choice, secret", [("3", TOKEN), ("1", TOKEN[:50]), ("1", KEY), ("2", "")])
def test_a_wrong_answer_saves_nothing(person, choice, secret):
    """A cut or mixed-up login would only fail later, with a worse message."""
    person(choice, secret)
    assert not login.ensure_login() and not login.login_file().exists()


def test_without_a_terminal_it_says_what_to_do(person, monkeypatch, capsys):
    """A server must never wait for someone to type."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert not login.ensure_login()
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().out


def test_the_repo_has_no_login():
    """No file here holds something that looks like a Claude login."""
    folders = "triage evals tests local config vars docs openspec .claude .github".split()
    files = [path for folder in folders for path in (ROOT / folder).rglob("*")]
    files = [path for path in (*files, *ROOT.iterdir()) if path.is_file() and path.suffix != ".pyc"]
    assert len(files) > 100
    looks = re.compile(rb"sk-ant-(oat|api)\d\d-[\w-]{40,}")
    assert not [path for path in files if looks.search(path.read_bytes())]
