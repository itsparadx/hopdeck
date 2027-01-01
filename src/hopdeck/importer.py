"""Brings in hosts from an SSH config or from Nexa, Hopdeck's old name."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from hopdeck.credentials import get_password
from hopdeck.errors import HopdeckError
from hopdeck.inventory import Host

NEXA_SERVICE = "ssh_manager"


@dataclass(frozen=True)
class Found:
    host: Host
    password: str | None = None


def read(path: Path) -> list[Found]:
    try:
        text = path.expanduser().read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise HopdeckError(f"Could not read {path}: {error}") from error
    return _from_nexa(text) if text.lstrip().startswith("{") else _from_ssh_config(text)


def _from_ssh_config(text: str) -> list[Found]:
    """Keep only each alias. ssh reads the rest from the config itself, so it stays in sync."""
    names: dict[str, None] = {}
    for line in text.splitlines():
        match = re.match(r"\s*host(?:\s+|\s*=\s*)(.+)", line, re.IGNORECASE)
        for name in match[1].split("#")[0].split() if match else ():
            if not any(mark in name for mark in "*?!"):
                names[name.strip('"')] = None
    return [Found(Host(name=name, address=name)) for name in names]


def _from_nexa(text: str) -> list[Found]:
    try:
        systems = json.loads(text)
        found = []
        for name, info in systems.items():
            user = info.get("username") or None
            password = get_password(f"{name}_{user}", NEXA_SERVICE) if user else None
            host = Host(
                name=re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-."),
                address=str(info["host"]).strip(),
                user=user,
                port=int(info["port"]) if info.get("port") else None,
                uses_password=password is not None,
            )
            found.append(Found(host, password))
        return found
    except (ValueError, KeyError, AttributeError, TypeError) as error:
        raise HopdeckError(f"This is not a Nexa systems.json file ({error}).") from error
