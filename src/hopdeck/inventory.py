"""The saved list of hosts. It never contains passwords."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterator
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

import platformdirs

from hopdeck.errors import HopdeckError

# None of these may start with "-", so a value can never be read as an ssh option.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_ADDRESS = re.compile(r"[A-Za-z0-9_:][A-Za-z0-9_.:%-]*")
_USER = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.@\\+$-]*")
_JUMP = re.compile(r"[A-Za-z0-9_.\[][A-Za-z0-9_.:@,%\[\]-]*")

EVERY_HOST = "all"


@dataclass(frozen=True)
class Host:
    name: str
    address: str
    user: str | None = None
    port: int | None = None
    key: str | None = None
    jump: str | None = None
    tags: tuple[str, ...] = ()
    uses_password: bool = False

    def __post_init__(self) -> None:
        _check("name", self.name, _NAME)
        if self.name == EVERY_HOST:
            raise HopdeckError(f'"{EVERY_HOST}" means every host, so it cannot be a name.')
        _check("address", self.address, _ADDRESS)
        if self.user is not None:
            _check("user", self.user, _USER)
        if self.jump is not None:
            _check("jump host", self.jump, _JUMP)
        for tag in self.tags:
            _check("tag", tag, _NAME)
        if self.port is not None and (
            not isinstance(self.port, int) or not 1 <= self.port <= 65535
        ):
            raise HopdeckError(f"Port must be a number from 1 to 65535, not {self.port!r}.")

    @property
    def target(self) -> str:
        return f"{self.user}@{self.address}" if self.user else self.address

    @property
    def label(self) -> str:
        return f"{self.target}:{self.port}" if self.port else self.target

    def to_dict(self) -> dict[str, Any]:
        values = asdict(self)
        values["tags"] = list(self.tags)
        return {key: value for key, value in values.items() if value not in (None, [], False)}

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> Host:
        known = {field.name for field in fields(cls)}
        kept = {key: value for key, value in values.items() if key in known}
        kept["tags"] = tuple(kept.get("tags", ()))
        return cls(**kept)


def _check(what: str, value: object, pattern: re.Pattern[str]) -> None:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise HopdeckError(f"{value!r} is not a valid {what}.")


def default_path() -> Path:
    home = os.environ.get("HOPDECK_HOME")
    folder = Path(home) if home else platformdirs.user_config_path("hopdeck", appauthor=False)
    return folder / "hosts.json"


class Inventory:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_path()
        self._hosts: dict[str, Host] = {}
        self._load()

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError as error:
            raise HopdeckError(f"Could not read {self.path}: {error.strerror}.") from error
        try:
            for values in json.loads(text)["hosts"]:
                host = Host.from_dict(values)
                self._hosts[host.name] = host
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise HopdeckError(f"{self.path} is damaged: {error}. Fix or move it.") from error

    def save(self) -> None:
        """Write to a temporary file first, so a crash cannot leave a half-written list."""
        text = json.dumps({"version": 1, "hosts": [host.to_dict() for host in self]}, indent=2)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".hosts-")
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    stream.write(text + "\n")
                Path(temporary).replace(self.path)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as error:
            raise HopdeckError(f"Could not save {self.path}: {error.strerror}.") from error

    def __iter__(self) -> Iterator[Host]:
        return iter(sorted(self._hosts.values(), key=lambda host: host.name.lower()))

    def __len__(self) -> int:
        return len(self._hosts)

    def __contains__(self, name: object) -> bool:
        return name in self._hosts

    def get(self, name: str) -> Host:
        if name not in self._hosts:
            raise HopdeckError(f'There is no host called "{name}". See them all with: hop ls')
        return self._hosts[name]

    def add(self, host: Host) -> None:
        if host.name in self._hosts:
            raise HopdeckError(
                f'"{host.name}" already exists. Change it with: hop edit {host.name}'
            )
        self._hosts[host.name] = host

    def replace(self, name: str, host: Host) -> None:
        self.get(name)
        if host.name != name and host.name in self._hosts:
            raise HopdeckError(f'"{host.name}" already exists.')
        del self._hosts[name]
        self._hosts[host.name] = host

    def remove(self, name: str) -> Host:
        host = self.get(name)
        del self._hosts[name]
        return host

    def select(self, selector: str) -> list[Host]:
        """Find hosts from "web,db", "@tag" or "all", without repeats."""
        found: dict[str, Host] = {}
        for part in filter(None, (piece.strip() for piece in selector.split(","))):
            if part == EVERY_HOST:
                matches = list(self)
            elif part.startswith("@"):
                matches = [host for host in self if part[1:] in host.tags]
                if not matches:
                    raise HopdeckError(f'No host has the tag "{part[1:]}".')
            else:
                matches = [self.get(part)]
            found.update((host.name, host) for host in matches)
        if not found:
            raise HopdeckError("No hosts to use. Add one with: hop add NAME USER@ADDRESS")
        return list(found.values())
