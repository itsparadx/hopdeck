"""The small program `ssh` runs when it needs a saved password.

The password goes straight from the keychain to ssh. It is never put in a command
line, an environment variable or a file.
"""

from __future__ import annotations

import os
import sys

from hopdeck.credentials import get_password
from hopdeck.errors import HopdeckError

HOST_VARIABLE = "HOPDECK_ASKPASS_HOST"
TARGET_VARIABLE = "HOPDECK_ASKPASS_TARGET"


def answer(prompt: str, name: str, target: str) -> str | None:
    """Answer only the expected server's password prompt.

    A jump host asks through this same program, and must not get the password of the
    server behind it.
    """
    asked = prompt.strip().lower()
    expected = target.lower()
    from_target = asked.startswith((f"{expected}'s password", f"({expected}) "))
    if not name or not target or not from_target or "password" not in asked:
        return None
    return get_password(name)


def main() -> None:
    prompt = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        password = answer(
            prompt, os.environ.get(HOST_VARIABLE, ""), os.environ.get(TARGET_VARIABLE, "")
        )
    except HopdeckError as error:
        sys.exit(f"hopdeck: {error}")
    if password is None:
        sys.exit("hopdeck: no saved password for this prompt")
    sys.stdout.write(password + "\n")
