"""Find your own Claude login, and ask for it the first time.

Nothing in this repo comes with a login, so everyone uses their own. It is
looked for in this order:

1. ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN, if one is set
2. the file that an earlier run saved in your home folder, outside the repo
3. you, if this runs in a terminal

On Windows, local/setup.ps1 asks instead. To replace a saved login:

    python3 -m local.login
"""

from __future__ import annotations

import getpass
import os
import re
import sys
from pathlib import Path

from triage.run import AUTH_VARS

# What to ask for, by the number to type: the variable, what it looks like and how to get it.
CHOICES = {
    "1": (
        "CLAUDE_CODE_OAUTH_TOKEN",
        r"sk-ant-oat[\w-]{80,}",
        'Run "claude setup-token" in another terminal, sign in, and copy the whole token it prints.',
    ),
    "2": (
        "ANTHROPIC_API_KEY",
        r"sk-ant-api[\w-]{80,}",
        "Create a key in the Claude Console. Give it a spending limit if others will use it too.",
    ),
}


def login_file() -> Path:
    """Say where the login is saved.

    Returns:
        A file in the home folder, outside every repo.
    """
    home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(home) / "jenkins-triage" / "login.env"


def ask() -> bool:
    """Ask for a login, save it and use it for this run. What is typed is never shown.

    Returns:
        True if there is a login now.
    """
    print("How should the agent log in to Claude? It uses your own plan or API credit.")
    print("  1  Claude subscription")
    print("  2  API key from the Claude Console")
    choice = CHOICES.get(input("Type 1 or 2: ").strip())
    if not choice:
        print("Nothing was saved. Run this again and type 1 or 2.")
        return False
    name, pattern, how = choice
    print(how)
    value = re.sub(r"\s", "", getpass.getpass("Paste it here (it stays hidden): "))
    if not re.fullmatch(pattern, value):
        print("That is not the whole login. Nothing was saved.")
        return False
    path = login_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    # Created for its owner only, so nobody can read it in between.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(f"{name}={value}\n")
    for other in AUTH_VARS:
        os.environ.pop(other, None)
    os.environ[name] = value
    print(f"Saved in {path}")
    return True


def ensure_login() -> bool:
    """Make sure that a login is set, and ask for one if needed and possible.

    Returns:
        False if there is none. It has then said what to do.
    """
    if any(os.environ.get(name) for name in AUTH_VARS):
        return True
    path = login_file()
    if path.exists():
        name, _, value = path.read_text("utf-8").strip().partition("=")
        if name in AUTH_VARS and value:
            os.environ[name] = value
            return True
    if sys.stdin.isatty():
        return ask()
    print(f"No Claude login. Run this in a terminal to be asked for one, or set {' or '.join(AUTH_VARS)}.")
    return False


if __name__ == "__main__":
    sys.exit(0 if ask() else 1)
