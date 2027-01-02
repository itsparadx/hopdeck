import asyncio

from textual.widgets import DataTable, Input, RichLog, Static

from hopdeck.dashboard import Dashboard
from hopdeck.inventory import Host, Inventory

HEALTH = (
    "os=Debian 13\ncores=2\nload=1.00\nuptime=3700\ndisk=/dev/a 1 1 1 95% /\n"
    "MemTotal: 100\nMemAvailable: 60\n"
)


def add(*hosts):
    inventory = Inventory()
    for host in hosts:
        inventory.add(host)
    inventory.save()


async def until(pilot, check, seconds=15):
    for _ in range(seconds * 20):
        if check():
            return
        await pilot.pause(0.05)
    raise AssertionError("This did not happen in time.")


def cells(app, name):
    return [str(cell) for cell in app.query_one(DataTable).get_row(name)]


async def test_health_appears_and_commands_run(server, web):
    server.handler = lambda command: (HEALTH if "os-release" in command else "pong\n", "", 0)
    app = Dashboard(connect=lambda host: 0)
    async with app.run_test(size=(140, 40)) as pilot:
        await until(pilot, lambda: "Debian 13" in cells(app, "web"))
        row = cells(app, "web")
        assert any("50%" in cell for cell in row)
        assert any("40%" in cell for cell in row)
        assert any("95%" in cell for cell in row)
        assert "1h 1m" in row

        await pilot.press("x", *"ping", "enter")
        output = app.query_one(RichLog)
        await until(pilot, lambda: any("pong" in line.text for line in output.lines))
        assert server.commands[-1] == "ping"
        await pilot.press("escape")
        assert not output.display


async def test_offline_hosts_say_why(server, web):
    server.close()
    app = Dashboard(connect=lambda host: 0)
    async with app.run_test(size=(140, 40)) as pilot:
        await until(pilot, lambda: "offline" in cells(app, "web"))
        assert "1 offline" in str(app.query_one("#summary", Static).content)


async def test_filtering_and_marking(monkeypatch):
    monkeypatch.setattr("hopdeck.ssh.on_all", lambda hosts, action: iter(()))
    add(Host("db", "a", tags=("prod",)), Host("lab", "b"), Host("web", "c", tags=("prod",)))
    app = Dashboard(connect=lambda host: 0)
    async with app.run_test(size=(140, 40)) as pilot:
        table = app.query_one(DataTable)
        await pilot.press("slash", *"@prod", "enter")
        assert [key.value for key in table.rows] == ["db", "web"]
        await pilot.press("space", "space")
        assert [host.name for host in app._targets()] == ["db", "web"]
        await pilot.press("x")
        assert "db, web" in app.query_one(Input).placeholder
        await pilot.press("escape", "escape", "escape")
        assert table.row_count == 3
        assert app._marked == set()


async def test_enter_connects_to_the_highlighted_host(monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr("hopdeck.ssh.on_all", lambda hosts, action: iter(()))
    monkeypatch.setattr(Dashboard, "suspend", lambda self: nullcontext())
    add(Host("db", "a"), Host("web", "b"))
    connected = []
    app = Dashboard(connect=lambda host: connected.append(host.name) or 0)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.press("down", "enter")
        await pilot.pause()
    assert connected == ["web"]


async def test_no_hosts_shows_how_to_start():
    app = Dashboard(connect=lambda host: 0)
    async with app.run_test(size=(100, 30)) as pilot:
        await asyncio.sleep(0)
        assert app.query_one("#empty").display
        await pilot.press("enter", "space", "x", "r")
        assert app.is_running
