"""Draws docs/dashboard.svg from sample servers: python docs/screenshot.py"""

import asyncio
import os
import tempfile
from pathlib import Path

from hopdeck import ssh, status
from hopdeck.dashboard import Dashboard
from hopdeck.inventory import Host, Inventory

SERVERS = [
    # name, address, user, tags, system, load, memory, disk, uptime in hours
    ("api-1", "203.0.113.10", "deploy", ("prod", "eu"), "Ubuntu 24.04 LTS", 0.42, 0.61, 0.38, 1022),
    ("api-2", "203.0.113.11", "deploy", ("prod", "eu"), "Ubuntu 24.04 LTS", 0.77, 0.72, 0.41, 1022),
    ("backup", "198.51.100.7", "root", ("infra",), "Debian 13", 0.05, 0.18, 0.93, 4410),
    ("db", "203.0.113.20", "postgres", ("prod", "eu"), "Debian 13", 0.31, 0.84, 0.66, 2190),
    ("homelab", "192.168.1.40", "pi", ("home",), "Raspberry Pi OS 13", 0.12, 0.35, 0.22, 77),
    ("staging", "198.51.100.30", "deploy", ("test",), None, 0, 0, 0, 0),
]  # fmt: skip
REPLIES = {
    "api-1": " 14:02:11 up 42 days, 14:12,  1 user,  load average: 1.68, 1.52, 1.49",
    "api-2": " 14:02:11 up 42 days, 14:09,  0 users,  load average: 3.08, 2.71, 2.40",
}


def answer(host: Host, command: str, timeout: float = 60) -> ssh.Result:
    server = next(server for server in SERVERS if server[0] == host.name)
    *_, system, load, memory, disk, hours = server
    if system is None:
        return ssh.Result(host, "", "", 255, 8, "No answer. The server may be off.")
    if command != status.COMMAND:
        return ssh.Result(host, REPLIES[host.name], "", 0, 0.2)
    output = (
        f"os={system}\ncores=1\nload={load}\nuptime={hours * 3600}\n"
        f"disk=/dev/vda1 0 0 0 {round(disk * 100)}% /\n"
        f"MemTotal: 1000\nMemAvailable: {round(1000 - memory * 1000)}\n"
    )
    return ssh.Result(host, output, "", 0, 0.2)


async def draw(target: Path) -> None:
    ssh.run = status.run = answer
    inventory = Inventory()
    for name, address, user, tags, *_ in SERVERS:
        inventory.add(Host(name, address, user, tags=tags))
    inventory.save()
    app = Dashboard(connect=lambda host: 0)
    async with app.run_test(size=(138, 27)) as pilot:
        await pilot.pause(1)
        await pilot.press("space", "space", "x", *"uptime", "enter")
        await pilot.pause(1)
        target.write_text(app.export_screenshot(title="hop"), encoding="utf-8")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        os.environ["HOPDECK_HOME"] = folder
        asyncio.run(draw(Path(__file__).with_name("dashboard.svg")))
