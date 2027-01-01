import json
import shutil
import subprocess

import pytest

from hopdeck import credentials
from hopdeck.importer import NEXA_SERVICE
from hopdeck.inventory import Host, Inventory


def test_adding_a_host_with_a_password_and_connecting(hop, server):
    added = hop(
        "add", "web", "deploy@127.0.0.1", "-p", str(server.port), "--password",
        answers=server.password + "\n",
    )  # fmt: skip
    assert added.returncode == 0, added.stderr
    assert server.password not in added.stdout + added.stderr
    assert credentials.get_password("web") == server.password

    refused = hop("web", answers="n\n")
    assert refused.returncode == 1
    assert server.password_attempts == []

    connected = hop("web", answers="y\n")
    assert connected.returncode == 0, connected.stderr
    assert "ran: <shell>" in connected.stdout
    assert "SHA256:" in connected.stderr


def test_running_on_one_host_acts_like_ssh(hop, server, web):
    server.handler = lambda command: ("out\n", "err\n", 7)
    result = hop("run", "web", "--", "ls", "-la", "/srv")
    assert (result.returncode, result.stdout, result.stderr.strip()) == (7, "out\n", "err")
    assert server.commands == ["ls -la /srv"]


def test_running_on_many_hosts(hop, server, web):
    inventory = Inventory()
    inventory.add(Host("bad", "127.0.0.1", "nobody", server.port, tags=("prod",)))
    inventory.save()
    result = hop("run", "@prod", "uptime", "-p")
    assert result.returncode == 1
    assert "ran: uptime -p" in result.stdout
    assert "1 of 2 succeeded" in result.stdout

    rows = json.loads(hop("run", "--json", "@prod", "uptime").stdout)
    assert [(row["host"], row["ok"]) for row in rows] == [("bad", False), ("web", True)]


@pytest.mark.skipif(not shutil.which("sh"), reason="needs a POSIX shell")
def test_status_runs_the_real_health_script(hop, server, web):
    def shell(command):
        done = subprocess.run(
            [shutil.which("sh"), "-c", command], capture_output=True, encoding="utf-8"
        )
        return done.stdout, done.stderr, done.returncode

    server.handler = shell
    result = hop("status", "--json")
    assert result.returncode == 0, result.stdout
    row = json.loads(result.stdout)[0]
    assert row["os"]
    assert 0 <= row["disk"] <= 1
    assert row["load"] is not None


def test_status_explains_offline_hosts(hop, server, web):
    server.close()
    result = hop("status")
    assert result.returncode == 1
    assert "offline" in result.stdout
    assert "web:" in result.stderr


def test_copying(hop, web, tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("hello")
    assert hop("cp", str(source), "web:/b.txt").returncode == 0
    assert (tmp_path / "remote" / "b.txt").read_text() == "hello"
    assert hop("cp", "web:/b.txt", str(tmp_path / "c.txt")).returncode == 0
    assert (tmp_path / "c.txt").read_text() == "hello"
    assert "no host called" in hop("cp", str(source), "typo:/b.txt").stderr


def test_renaming_moves_the_password(hop, web):
    assert hop("edit", "web", "--name", "www", "--tag", "eu").returncode == 0
    assert credentials.get_password("www") == "correct horse"
    assert credentials.get_password("web") is None
    assert Inventory().get("www").tags == ("eu",)


def test_switching_to_a_key_forgets_the_password(hop, web, tmp_path):
    key = tmp_path / "id"
    key.write_text("key")
    assert hop("edit", "web", "--key", str(key)).returncode == 0
    assert credentials.get_password("web") is None
    assert not Inventory().get("web").uses_password


def test_removing_a_host_asks_and_forgets_the_password(hop, web):
    assert hop("rm", "web", answers="n\n").returncode == 1
    assert "web" in Inventory()
    assert hop("rm", "web", answers="y\n").returncode == 0
    assert "web" not in Inventory()
    assert credentials.get_password("web") is None


def test_importing_from_nexa_brings_passwords(hop, tmp_path):
    import keyring

    file = tmp_path / "systems.json"
    file.write_text(
        json.dumps(
            {
                "my server": {"username": "root", "host": "10.0.0.1", "port": "2222"},
                "plain": {"username": "me", "host": "10.0.0.2", "port": ""},
            }
        )
    )
    keyring.set_password(NEXA_SERVICE, "my server_root", "old secret")
    result = hop("import", str(file))
    assert result.returncode == 0, result.stderr
    assert list(Inventory()) == [
        Host("my-server", "10.0.0.1", "root", 2222, uses_password=True),
        Host("plain", "10.0.0.2", "me"),
    ]
    assert credentials.get_password("my-server") == "old secret"
    assert keyring.get_password(NEXA_SERVICE, "my server_root") == "old secret"


def test_importing_from_ssh_config_skips_patterns_and_repeats(hop, tmp_path):
    config = tmp_path / "config"
    config.write_text("Host web db # main\n  User me\nHost *\nHost=lab\nHost !x *.corp\n")
    assert hop("import", str(config)).returncode == 0
    assert [host.name for host in Inventory()] == ["db", "lab", "web"]
    again = hop("import", str(config))
    assert "Added 0 hosts" in again.stdout
    assert "left alone: web, db, lab" in again.stderr


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["to", "nope"], "no host called"),
        (["add", "web", "-oProxyCommand=x"], ""),
        (["add", "web", "me@host;reboot"], "not a valid address"),
        (["add", "web", "me@host", "-i", "missing"], "does not exist"),
        (["import", "missing"], "Could not read"),
        (["edit", "nope", "-p", "1"], "no host called"),
        ([], "needs a terminal"),
    ],
)
def test_mistakes_get_one_clear_message(hop, args, message):
    result = hop(*args)
    assert result.returncode != 0
    assert message in result.stderr
    assert "Traceback" not in result.stderr


def test_an_empty_list_says_how_to_start(hop):
    result = hop("ls")
    assert result.returncode == 0
    assert "hop add web" in result.stdout
    assert json.loads(hop("ls", "--json").stdout) == []
