"""Runs the system's own `ssh` and `scp`, so SSH config, agents and jump hosts all work."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from hopdeck import askpass
from hopdeck.errors import HopdeckError
from hopdeck.inventory import Host

CONNECT_TIMEOUT = 8
MAX_PARALLEL = 32
SSH_FAILED = 255


class NotTrustedError(HopdeckError):
    def __init__(self, host: Host) -> None:
        super().__init__(f"Server key not trusted yet. Check it with: hop trust {host.name}")


@dataclass(frozen=True)
class Result:
    host: Host
    stdout: str
    stderr: str
    code: int
    seconds: float
    error: str | None = None
    """Why ssh itself failed. A command that ran but returned an error leaves this empty."""

    @property
    def ok(self) -> bool:
        return self.code == 0 and self.error is None


def _program(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise HopdeckError(f"Could not find `{name}`. Install the OpenSSH client first.")
    return found


def _config_options() -> list[str]:
    config = os.environ.get("HOPDECK_SSH_CONFIG")
    return ["-F", str(Path(config).expanduser().absolute())] if config else []


def _options(host: Host, *, interactive: bool) -> list[str]:
    """Options that mean the same to both `ssh` and `scp`."""
    options = [*_config_options(), "-o", f"ConnectTimeout={CONNECT_TIMEOUT}"]
    if host.port:
        options += ["-o", f"Port={host.port}"]
    if host.key:
        options += ["-i", str(Path(host.key).expanduser()), "-o", "IdentitiesOnly=yes"]
    if host.jump:
        options += ["-J", host.jump]
    if host.uses_password:
        # Questions go to askpass here, which cannot approve a server key. So require a known one.
        options += ["-o", "PreferredAuthentications=password,keyboard-interactive"]
        options += ["-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1"]
        options += ["-o", "StrictHostKeyChecking=yes"]
    elif not interactive:
        options += ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes"]
    return options


def _settings(host: Host) -> dict[str, str]:
    """What ssh will really use for this host after reading the SSH config."""
    command = [_program("ssh"), *_options(host, interactive=True), "-G", "--", host.target]
    done = subprocess.run(
        command, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=15
    )
    if done.returncode:
        raise HopdeckError(done.stderr.strip() or "ssh could not read its settings.")
    pairs = (line.split(" ", 1) for line in done.stdout.splitlines() if " " in line)
    settings: dict[str, str] = {}
    for key, value in pairs:
        settings.setdefault(key.lower(), value)
    return settings


def _askpass_program() -> str:
    name = "hopdeck-askpass.exe" if os.name == "nt" else "hopdeck-askpass"
    for folder in (Path(sys.executable).parent, Path(sysconfig.get_path("scripts"))):
        if (folder / name).is_file():
            return str(folder / name)
    found = shutil.which(name)
    if not found:
        raise HopdeckError("Could not find hopdeck-askpass. Reinstall Hopdeck.")
    return found


def _environment(host: Host) -> dict[str, str]:
    environment = dict(os.environ)
    if host.uses_password:
        settings = _settings(host)
        environment["SSH_ASKPASS"] = _askpass_program()
        environment["SSH_ASKPASS_REQUIRE"] = "force"
        environment[askpass.HOST_VARIABLE] = host.name
        environment[askpass.TARGET_VARIABLE] = f"{settings['user']}@{settings['hostname']}"
    return environment


def explain(host: Host, stderr: str) -> str:
    """Turn ssh's own error output into one line that says what to do."""
    text = stderr.lower()
    if "identification has changed" in text:
        return (
            "The server key has changed. Someone may be intercepting the connection. "
            "If you expected this, remove the old key with ssh-keygen -R."
        )
    if "host key verification failed" in text:
        return str(NotTrustedError(host))
    if "unprotected private key" in text:
        return "ssh ignored the key file because other users can read it. Make it private to you."
    if "permission denied" in text or "too many authentication failures" in text:
        fix = f"hop password {host.name}" if host.uses_password else "your SSH key and user name"
        return f"Sign-in refused. Check {fix}."
    if "could not resolve" in text:
        return f"Could not find {host.address}. Check the address."
    if "timed out" in text or "timeout" in text:
        return "No answer. The server may be off or blocked by a firewall."
    if "connection refused" in text:
        return "Connection refused. Check the port and that SSH is running."
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1] if lines else "ssh could not connect."


def _capture(command: list[str], host: Host, timeout: float, cwd: Path | None = None) -> Result:
    started = time.monotonic()
    try:
        done = subprocess.run(
            command,
            env=_environment(host),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        message = f"Stopped after {timeout:g} seconds without finishing."
        return Result(host, "", "", SSH_FAILED, time.monotonic() - started, message)
    return Result(host, done.stdout, done.stderr, done.returncode, time.monotonic() - started)


def run(host: Host, command: str, timeout: float = 60) -> Result:
    options = _options(host, interactive=False)
    result = _capture([_program("ssh"), *options, "--", host.target, command], host, timeout)
    if result.code == SSH_FAILED and result.error is None:
        message = explain(host, result.stderr)
        return Result(host, result.stdout, result.stderr, SSH_FAILED, result.seconds, message)
    return result


def run_on_all(hosts: Iterable[Host], command: str, timeout: float = 60) -> Iterator[Result]:
    """Run on every host at once and yield each result as soon as it is ready."""
    return on_all(hosts, lambda host: run(host, command, timeout))


def on_all(hosts: Iterable[Host], action: Callable[[Host], Result]) -> Iterator[Result]:
    hosts = list(hosts)
    with ThreadPoolExecutor(max_workers=max(1, min(MAX_PARALLEL, len(hosts)))) as pool:
        jobs = {pool.submit(action, host): host for host in hosts}
        for job in as_completed(jobs):
            try:
                yield job.result()
            except HopdeckError as error:
                yield Result(jobs[job], "", "", SSH_FAILED, 0, str(error))


def connect(host: Host) -> int:
    """Open a full terminal on the host and return ssh's exit code."""
    options = _options(host, interactive=True)
    return subprocess.call([_program("ssh"), *options, "--", host.target], env=_environment(host))


@dataclass(frozen=True)
class ServerKey:
    fingerprint: str
    lines: str
    known_hosts: Path


def unknown_key(host: Host) -> ServerKey | None:
    """Get the server's key if it still needs approval, or None if it is already trusted."""
    ssh = _program("ssh")
    # No way to sign in is offered, so this only ever gets as far as checking the key.
    base = [ssh, *_config_options(), "-o", "BatchMode=yes", "-o", "PreferredAuthentications=none"]
    base += ["-o", f"ConnectTimeout={CONNECT_TIMEOUT}"]
    if host.port:
        base += ["-o", f"Port={host.port}"]
    if host.jump:
        base += ["-J", host.jump]
    end = ["--", host.target, "true"]
    plain = Host(name=host.name, address=host.address)

    probe = _capture([*base, "-o", "StrictHostKeyChecking=yes", *end], plain, 30)
    text = probe.stderr.lower()
    if "identification has changed" in text:
        raise HopdeckError(explain(host, probe.stderr))
    if probe.code == 0 or "permission denied" in text:
        return None
    if "host key verification failed" not in text:
        raise HopdeckError(probe.error or explain(host, probe.stderr))

    with tempfile.TemporaryDirectory() as folder:
        found = Path(folder) / "known_hosts"
        # A relative path, because some Windows builds of ssh reject quotes around a full one.
        fetch = ["-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={found.name}"]
        _capture([*base, *fetch, *end], plain, 30, cwd=Path(folder))
        if not found.is_file():
            raise HopdeckError("Could not read the server's key.")
        lines = found.read_text(encoding="utf-8")
        shown = subprocess.run(
            [_program("ssh-keygen"), "-l", "-f", str(found)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if shown.returncode:
            raise HopdeckError("Could not read the server's key.")
    parts = shown.stdout.split()
    fingerprint = f"{parts[1]} {parts[-1]}"
    return ServerKey(fingerprint, lines, _known_hosts_path(host))


def _known_hosts_path(host: Host) -> Path:
    setting = _settings(host).get("userknownhostsfile", "~/.ssh/known_hosts")
    return Path(_first_path(setting)).expanduser()


def _first_path(setting: str) -> str:
    """ssh lists several files on one line, unquoted even with spaces, and writes to the first."""
    if os.name == "nt":
        # Git for Windows writes C:/Users as /c/Users.
        setting = re.sub(r"(^| )/([A-Za-z])/", r"\1\2:/", setting)
    parts = setting.split(" ")
    for end in range(1, len(parts) + 1):
        candidate = " ".join(parts[:end])
        if Path(candidate).expanduser().is_file():
            return candidate
    default = re.fullmatch(r"(.+) \1\d", setting)
    return default[1] if default else setting


def trust(key: ServerKey) -> None:
    try:
        key.known_hosts.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        existing = key.known_hosts.read_bytes() if key.known_hosts.exists() else b""
        with key.known_hosts.open("ab") as stream:
            if existing and not existing.endswith(b"\n"):
                stream.write(b"\n")
            stream.write(key.lines.encode())
    except OSError as error:
        raise HopdeckError(f"Could not save to {key.known_hosts}: {error.strerror}.") from error


def _remote(host: Host, path: str) -> str:
    address = f"[{host.address}]" if ":" in host.address else host.address
    return f"{host.user}@{address}:{path}" if host.user else f"{address}:{path}"


def _local(path: Path) -> tuple[Path, str]:
    """Split into a folder to run in and a relative name.

    Otherwise scp could read the colon in a Windows path as a host name.
    """
    path = path.expanduser().absolute()
    return (path, ".") if path.is_dir() and not path.name else (path.parent, f"./{path.name}")


def _copy(host: Host, source: str, destination: str, folder: Path, recursive: bool) -> int:
    options = _options(host, interactive=True) + (["-r"] if recursive else [])
    command = [_program("scp"), *options, "--", source, destination]
    return subprocess.call(command, env=_environment(host), cwd=folder)


def upload(host: Host, source: Path, destination: str) -> int:
    if not source.expanduser().exists():
        raise HopdeckError(f"{source} does not exist.")
    folder, name = _local(source)
    return _copy(host, name, _remote(host, destination), folder, source.expanduser().is_dir())


def download(host: Host, source: str, destination: Path, recursive: bool = False) -> int:
    folder, name = _local(destination)
    if not folder.is_dir():
        raise HopdeckError(f"{folder} does not exist.")
    return _copy(host, _remote(host, source), name, folder, recursive)
