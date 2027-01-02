"""These run the real `ssh` and `scp` programs against a real server."""

import getpass
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import paramiko
import pytest

from hopdeck import askpass, credentials, ssh, status
from hopdeck.errors import HopdeckError
from hopdeck.inventory import Host


def make_private(path: Path) -> None:
    if os.name == "nt":
        only_me = ["/inheritance:r", "/grant:r", f"{getpass.getuser()}:F"]
        # Python may also add "OWNER RIGHTS" to the file itself, which Windows' ssh refuses.
        only_me += ["/remove:g", "*S-1-3-4"]
        subprocess.run(["icacls", str(path), *only_me], check=True, capture_output=True)
    else:
        path.chmod(0o600)


def permissions(path: Path) -> str:
    if os.name != "nt":
        return oct(path.stat().st_mode)
    return subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout


def test_running_a_command_with_a_saved_password(server, web):
    server.handler = lambda command: ("héllo\n", "careful\n", 3)
    result = ssh.run(web, "deploy --now")
    assert (result.stdout, result.stderr.strip(), result.code) == ("héllo\n", "careful", 3)
    assert result.error is None
    assert not result.ok
    assert server.commands == ["deploy --now"]


def test_running_a_command_with_a_key(server, web, tmp_path):
    path = tmp_path / "id_rsa"
    key = paramiko.RSAKey.generate(2048)
    key.write_private_key_file(str(path))
    make_private(path)
    server.authorized_keys.append(key)
    result = ssh.run(replace(web, key=str(path), uses_password=False), "uptime")
    assert result.ok, f"{result.error}\n{result.stderr}\n{permissions(path)}"
    assert server.password_attempts == []


def test_a_wrong_password_is_tried_once(server, web):
    credentials.set_password("web", "wrong")
    result = ssh.run(web, "uptime")
    assert "Sign-in refused" in result.error
    assert server.password_attempts == ["wrong"]


def test_an_unknown_server_never_gets_the_password(server, web, tmp_path):
    (tmp_path / "known_hosts").unlink()
    result = ssh.run(web, "uptime")
    assert "hop trust web" in result.error
    assert server.password_attempts == []


def test_a_changed_server_key_is_refused(server, web):
    server.host_key = paramiko.RSAKey.generate(2048)
    result = ssh.run(web, "uptime")
    assert "key has changed" in result.error
    assert server.password_attempts == []
    with pytest.raises(HopdeckError, match="key has changed"):
        ssh.unknown_key(web)


def test_trusting_shows_the_real_fingerprint_and_keeps_other_servers(server, web, tmp_path):
    known = tmp_path / "known_hosts"
    known.write_text("other.example.com ssh-ed25519 AAAA")
    key = ssh.unknown_key(web)
    assert key.fingerprint.startswith(server.host_key.fingerprint)
    assert key.known_hosts == known
    assert ssh.unknown_key(web) is not None, "looking must not be the same as trusting"
    ssh.trust(key)
    assert ssh.unknown_key(web) is None
    assert known.read_text().startswith("other.example.com ssh-ed25519 AAAA\n")


def test_a_host_that_refuses_connections(server, web):
    server.close()
    result = ssh.run(web, "uptime")
    assert result.error and not result.ok


def test_a_slow_command_is_stopped(server, web):
    import time

    server.handler = lambda command: (time.sleep(6), ("", "", 0))[1]
    result = ssh.run(web, "sleep", timeout=2)
    assert "Stopped after 2 seconds" in result.error
    assert result.seconds < 5


def test_one_bad_host_does_not_stop_the_others(server, web):
    bad = replace(web, name="bad")  # It has no saved password.
    results = {result.host.name: result for result in ssh.run_on_all([bad, web], "uptime")}
    assert results["web"].ok
    assert results["bad"].error


@pytest.mark.parametrize("name", ["notes.txt", "with space.txt"])
def test_copying_both_ways(server, web, tmp_path, name):
    local = tmp_path / name
    local.write_bytes(b"hello\x00" * 50_000)
    assert ssh.upload(web, local, "/up.bin") == 0
    assert (tmp_path / "remote" / "up.bin").read_bytes() == local.read_bytes()

    back = tmp_path / "back.bin"
    assert ssh.download(web, "/up.bin", back) == 0
    assert back.read_bytes() == local.read_bytes()


def test_uploading_a_missing_file(web):
    with pytest.raises(HopdeckError, match="does not exist"):
        ssh.upload(web, Path("missing.txt"), "/")


def test_the_password_only_answers_the_right_prompt():
    credentials.set_password("web", "secret")

    def ask(prompt):
        return askpass.answer(prompt, "web", "deploy@10.0.0.1")

    assert ask("deploy@10.0.0.1's password: ") == "secret"
    assert ask("(deploy@10.0.0.1) Password: ") == "secret"
    assert ask("deploy@gate's password: ") is None
    assert ask("deploy@10.0.0.11's password: ") is None
    assert ask("Are you sure you want to continue connecting (yes/no)? ") is None
    assert ask("Enter passphrase for key '/home/me/.ssh/id_rsa': ") is None
    assert ask("(deploy@10.0.0.1) Verification code: ") is None


@pytest.mark.parametrize(
    ("setting", "path"),
    [
        ("/home/a b/known_hosts /home/a b/known_hosts2", "/home/a b/known_hosts"),
        ("/home/a b/known_hosts", "/home/a b/known_hosts"),
        ("/dev/null", "/dev/null"),
    ],
)
def test_finding_the_known_hosts_file(setting, path):
    assert ssh._first_path(setting) == path


@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
def test_git_for_windows_paths_are_understood():
    setting = "/c/Users/a b/.ssh/known_hosts /c/Users/a b/.ssh/known_hosts2"
    assert ssh._first_path(setting) == "c:/Users/a b/.ssh/known_hosts"


def test_ssh_messages_become_advice():
    host = Host("web", "10.0.0.1")
    assert "firewall" in ssh.explain(host, "ssh: connect to host x port 22: Connection timed out")
    assert "Check the address" in ssh.explain(host, "Could not resolve hostname x: unknown")
    assert ssh.explain(host, "first\nsomething odd\n") == "something odd"
    unsafe = "WARNING: UNPROTECTED PRIVATE KEY FILE!\nPermission denied (publickey)."
    assert "other users can read it" in ssh.explain(host, unsafe)
    assert ssh.explain(host, "") == "ssh could not connect."


def test_reading_linux_health():
    health = status.parse(
        "os=Ubuntu 26.04 LTS\ncores=4\nload=2.00 1.5 1.0 1/200 999\nuptime=93784.5 1.0\n"
        "disk=/dev/vda1 100 90 10 91% /\nMemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 250 kB\n"
    )
    assert health == status.Health("Ubuntu 26.04 LTS", 0.5, 0.75, 0.91, 93784)


def test_reading_macos_health():
    health = status.parse(
        "os=Darwin 25.0\ncores=8\nload={ 4.00 2.0 1.0 }\nuptime=\ndisk=/dev/disk1 9 1 8 12% /\n"
    )
    assert health == status.Health("Darwin 25.0", 0.5, None, 0.12, None)


def test_strange_health_output_is_not_a_crash():
    assert status.parse("This account is not available: sorry\n\n= :") == status.Health()
