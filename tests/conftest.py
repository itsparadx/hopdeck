from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import keyring
import paramiko
import pytest
from filekeyring import FileKeyring
from sshserver import SSHServer

from hopdeck import credentials, ssh
from hopdeck.inventory import Host, Inventory

Hop = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep tests away from the real host list, SSH config, known servers and keychain."""
    config = tmp_path / "ssh_config"
    known = (tmp_path / "known_hosts").as_posix()
    config.write_text(f'UserKnownHostsFile "{known}"\nGlobalKnownHostsFile none\n')
    monkeypatch.setenv("HOPDECK_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HOPDECK_SSH_CONFIG", str(config))
    monkeypatch.setenv("TEST_KEYRING", str(tmp_path / "keyring.json"))
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "filekeyring.FileKeyring")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parent))
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    previous = keyring.get_keyring()
    keyring.set_keyring(FileKeyring())
    yield
    keyring.set_keyring(previous)


@pytest.fixture(scope="session")
def server_key() -> paramiko.PKey:
    return paramiko.RSAKey.generate(2048)


@pytest.fixture
def server(tmp_path: Path, server_key: paramiko.PKey) -> Iterator[SSHServer]:
    files = tmp_path / "remote"
    files.mkdir()
    running = SSHServer(files, server_key)
    yield running
    running.close()


@pytest.fixture
def web(server: SSHServer) -> Host:
    """A saved host that signs in with a password and is already trusted."""
    host = Host("web", "127.0.0.1", "deploy", server.port, tags=("prod",), uses_password=True)
    inventory = Inventory()
    inventory.add(host)
    inventory.save()
    credentials.set_password("web", server.password)
    key = ssh.unknown_key(host)
    assert key is not None
    ssh.trust(key)
    server.commands.clear()
    return host


@pytest.fixture
def hop() -> Hop:
    """Run the real command in its own process."""

    def run(*args: str, answers: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "hopdeck", *args],
            input=answers,
            capture_output=True,
            encoding="utf-8",
            timeout=20,
            env={**os.environ, "COLUMNS": "140"},
        )

    return run
