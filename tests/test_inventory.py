import json

import pytest

from hopdeck.errors import HopdeckError
from hopdeck.inventory import Host, Inventory


def saved(*hosts: Host) -> Inventory:
    inventory = Inventory()
    for host in hosts:
        inventory.add(host)
    inventory.save()
    return inventory


def test_hosts_survive_saving_and_loading():
    host = Host(
        "web", "10.0.0.1", "deploy", 2222, "/keys/id", "jump@gate:22", ("prod", "eu"), False
    )
    saved(host)
    assert list(Inventory()) == [host]


def test_saving_leaves_no_temporary_files():
    inventory = saved(Host("web", "10.0.0.1"))
    assert [path.name for path in inventory.path.parent.iterdir()] == ["hosts.json"]


@pytest.mark.parametrize("address", ["-oProxyCommand=calc", "", "a b", "host;rm", "a\nb"])
def test_an_address_cannot_become_an_ssh_option_or_a_command(address):
    with pytest.raises(HopdeckError):
        Host("web", address)


@pytest.mark.parametrize("field", ["user", "jump"])
def test_user_and_jump_cannot_become_ssh_options(field):
    with pytest.raises(HopdeckError):
        Host("web", "10.0.0.1", **{field: "-oProxyCommand=calc"})


@pytest.mark.parametrize("port", [0, 65536, "22"])
def test_bad_ports_are_refused(port):
    with pytest.raises(HopdeckError):
        Host("web", "10.0.0.1", port=port)


@pytest.mark.parametrize("address", ["::1", "fe80::1%eth0", "my_host.example.com", "10.0.0.1"])
def test_normal_addresses_are_accepted(address):
    assert Host("web", address).address == address


def test_selecting_hosts():
    inventory = saved(
        Host("web", "a", tags=("prod",)), Host("db", "b", tags=("prod",)), Host("lab", "c")
    )

    def names(selector):
        return [host.name for host in inventory.select(selector)]

    assert names("web,lab") == ["web", "lab"]
    assert names("@prod") == ["db", "web"]
    assert names("web,@prod") == ["web", "db"]
    assert names("all") == ["db", "lab", "web"]
    for selector in ("nope", "@nope", "", ","):
        with pytest.raises(HopdeckError):
            inventory.select(selector)


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"hosts": [{}]}', '{"hosts": [1]}', "{"])
def test_a_damaged_file_is_reported_and_kept(text):
    inventory = saved(Host("web", "a"))
    inventory.path.write_text(text)
    with pytest.raises(HopdeckError):
        Inventory()
    assert inventory.path.read_text() == text


def test_passwords_are_never_in_the_file():
    inventory = saved(Host("web", "a", uses_password=True))
    values = json.loads(inventory.path.read_text())["hosts"][0]
    assert values == {"name": "web", "address": "a", "uses_password": True}
