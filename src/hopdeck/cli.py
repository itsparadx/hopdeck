"""The `hop` command."""

from __future__ import annotations

import json
import sys
from contextlib import suppress
from dataclasses import asdict, replace
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text
from typer.core import TyperGroup

from hopdeck import __version__, credentials, importer, look, ssh, status
from hopdeck.errors import HopdeckError
from hopdeck.inventory import EVERY_HOST, Host, Inventory

out = Console(highlight=False)
err = Console(stderr=True, highlight=False)


class HostShortcut(TyperGroup):
    """Lets `hop web` mean `hop to web` when there is a host called "web"."""

    def resolve_command(self, ctx: Any, args: list[str]) -> Any:
        if args and self.get_command(ctx, args[0]) is None and args[0] in Inventory():
            args = ["to", *args]
        return super().resolve_command(ctx, args)


app = typer.Typer(
    cls=HostShortcut,
    help="All your SSH servers on one deck. Run without a command to open the dashboard.",
    context_settings={"help_option_names": ["-h", "--help"]},
    pretty_exceptions_enable=False,
    add_completion=True,
)


def _host_names(incomplete: str) -> list[str]:
    with suppress(HopdeckError):
        return [host.name for host in Inventory() if host.name.startswith(incomplete)]
    return []


Name = Annotated[
    str, typer.Argument(help="Name of the host.", autocompletion=_host_names, show_default=False)
]
Hosts = Annotated[
    str,
    typer.Argument(
        help="Hosts to use: web, or web,db, or @tag, or all.",
        autocompletion=_host_names,
        metavar="HOSTS",
    ),
]
Json = Annotated[bool, typer.Option("--json", help="Print JSON for scripts.")]
Port = Annotated[int | None, typer.Option("--port", "-p", help="SSH port.", min=1, max=65535)]
Key = Annotated[Path | None, typer.Option("--key", "-i", help="Private key file to use.")]
Jump = Annotated[str | None, typer.Option("--jump", "-J", help="Connect through this host.")]
Tags = Annotated[list[str] | None, typer.Option("--tag", "-t", help="Tag. Repeat for more.")]


def done(message: str) -> None:
    out.print(Text("✓ ", style=look.GREEN).append(message, style="default"))


def note(message: str) -> None:
    err.print(Text(message, style=look.MUTED))


def _show_version(value: bool) -> None:
    if value:
        out.print(f"hopdeck {__version__}")
        raise typer.Exit


@app.callback(invoke_without_command=True)
def start(
    ctx: typer.Context,
    version: Annotated[
        bool, typer.Option("--version", callback=_show_version, is_eager=True, help="Show version.")
    ] = False,
) -> None:
    if ctx.invoked_subcommand is None:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise HopdeckError("The dashboard needs a terminal. For scripts, use: hop status")
        from hopdeck.dashboard import Dashboard

        Dashboard(connect=_connect).run()


def _split_target(target: str) -> tuple[str | None, str]:
    user, mark, address = target.rpartition("@")
    return (user if mark else None), address


def _key(path: Path | None) -> str | None:
    if path is None:
        return None
    full = path.expanduser().absolute()
    if not full.is_file():
        raise HopdeckError(f"Key file {path} does not exist.")
    return str(full)


def _ask_password(host: Host) -> str:
    if sys.stdin.isatty():
        password: str = typer.prompt(f"Password for {host.target}", hide_input=True, err=True)
        return password
    password = sys.stdin.readline().rstrip("\r\n")
    if not password:
        raise HopdeckError("No password was given.")
    return password


@app.command()
def add(
    name: Annotated[str, typer.Argument(help="Short name, such as web.")],
    target: Annotated[str, typer.Argument(help="user@address, or an SSH config alias.")],
    port: Port = None,
    key: Key = None,
    jump: Jump = None,
    tag: Tags = None,
    password: Annotated[
        bool, typer.Option("--password", help="Ask for a password and keep it in the keychain.")
    ] = False,
) -> None:
    """Add a host."""
    if password and key:
        raise HopdeckError("Use either --key or --password, not both.")
    user, address = _split_target(target)
    host = Host(name, address, user, port, _key(key), jump, tuple(tag or ()), password)
    inventory = Inventory()
    inventory.add(host)
    if password:
        credentials.set_password(name, _ask_password(host))
    inventory.save()
    done(f"Added {name} ({host.label}). Connect with: hop {name}")


@app.command()
def edit(
    name: Name,
    target: Annotated[str | None, typer.Option("--target", help="New user@address.")] = None,
    rename: Annotated[str | None, typer.Option("--name", help="New name.")] = None,
    port: Port = None,
    key: Key = None,
    jump: Jump = None,
    tag: Tags = None,
    clear: Annotated[
        list[str] | None, typer.Option(help="Empty this: port, key, jump or tags. Repeatable.")
    ] = None,
) -> None:
    """Change a host. Anything you leave out stays the same."""
    inventory = Inventory()
    old = inventory.get(name)
    changes: dict[str, Any] = {}
    for field in clear or ():
        if field not in ("port", "key", "jump", "tags"):
            raise HopdeckError(f'Cannot clear "{field}". Use port, key, jump or tags.')
        changes[field] = () if field == "tags" else None
    if target:
        changes["user"], changes["address"] = _split_target(target)
    if key:
        changes.update(key=_key(key), uses_password=False)
    given = {"name": rename, "port": port, "jump": jump, "tags": tuple(tag) if tag else None}
    changes.update({field: value for field, value in given.items() if value})
    if not changes:
        raise HopdeckError("Nothing to change. See the options with: hop edit --help")

    new = replace(old, **changes)
    inventory.replace(name, new)
    saved = credentials.get_password(name) if old.uses_password else None
    if saved is not None and new.uses_password and new.name != name:
        credentials.set_password(new.name, saved)
    inventory.save()
    if old.uses_password and (new.name != name or not new.uses_password):
        credentials.delete_password(name)
    done(f"Updated {new.name} ({new.label}).")


@app.command("rm")
def remove(
    name: Name,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask first.")] = False,
) -> None:
    """Remove a host and its saved password."""
    inventory = Inventory()
    host = inventory.get(name)
    if not yes:
        typer.confirm(f"Remove {name} ({host.label})?", abort=True, err=True)
    inventory.remove(name)
    inventory.save()
    if host.uses_password:
        credentials.delete_password(name)
    done(f"Removed {name}.")


@app.command("ls")
def list_hosts(
    hosts: Hosts = EVERY_HOST,
    as_json: Json = False,
) -> None:
    """List your hosts."""
    inventory = Inventory()
    chosen = inventory.select(hosts) if len(inventory) or hosts != EVERY_HOST else []
    if as_json:
        print(json.dumps([host.to_dict() for host in chosen], indent=2))
        return
    if not chosen:
        _welcome()
        return
    table = _table("Host", "Address", "Sign-in", "Tags")
    for host in chosen:
        sign_in = "password" if host.uses_password else Path(host.key).name if host.key else "ssh"
        via = f"{sign_in} via {host.jump}" if host.jump else sign_in
        table.add_row(
            Text(host.name, style=f"bold {look.CYAN}"), host.label, via, look.tags(host.tags)
        )
    out.print(table)


def _welcome() -> None:
    out.print(look.logo())
    out.print("\nNo hosts yet. Add one:\n")
    out.print(Text("  hop add web deploy@203.0.113.10", style=look.CYAN))
    out.print("\nOr bring in the hosts from your SSH config:\n")
    out.print(Text("  hop import", style=look.CYAN))


def _table(*headings: str) -> Table:
    table = Table(box=None, pad_edge=False, padding=(0, 3, 0, 0), header_style=look.MUTED)
    for heading in headings:
        table.add_column(heading)
    return table


def _trust(host: Host) -> bool:
    """Show an unknown server's fingerprint and let the user decide. True if it is trusted."""
    key = ssh.unknown_key(host)
    if key is None:
        return True
    err.print(f"First connection to [bold]{host.name}[/] ({host.label}).")
    err.print("Its key fingerprint is:")
    err.print(Text(f"  {key.fingerprint}", style=look.CYAN))
    if not typer.confirm("Does this match the server, and do you trust it?", err=True):
        return False
    ssh.trust(key)
    return True


def _connect(host: Host) -> int:
    if not _trust(host):
        note("Not connected.")
        return 1
    err.print(look.gradient(f"→ {host.name}"), Text(host.label, style=look.MUTED))
    return ssh.connect(host)


@app.command()
def to(name: Name) -> None:
    """Connect to a host. The short form is: hop NAME"""
    raise typer.Exit(_connect(Inventory().get(name)))


@app.command()
def trust(hosts: Hosts) -> None:
    """Check and accept the key of servers you have not used before."""
    failed = False
    for host in Inventory().select(hosts):
        try:
            if _trust(host):
                done(f"{host.name} is trusted.")
            else:
                failed = True
        except HopdeckError as error:
            failed = True
            _problem(f"{host.name}: {error}")
    raise typer.Exit(int(failed))


@app.command(context_settings={"ignore_unknown_options": True, "allow_interspersed_args": False})
def run(
    hosts: Hosts,
    command: Annotated[list[str], typer.Argument(help="Command to run.", show_default=False)],
    timeout: Annotated[float, typer.Option(help="Seconds to wait for each host.", min=1)] = 60,
    as_json: Json = False,
) -> None:
    """Run a command on many hosts at once. Put options before HOSTS."""
    chosen = Inventory().select(hosts)
    if command and command[0] == "--":
        command = command[1:]
    line = " ".join(command)
    results = ssh.run_on_all(chosen, line, timeout)

    if as_json:
        finished = sorted(results, key=lambda result: result.host.name.lower())
        print(json.dumps([_result_dict(result) for result in finished], indent=2))
        raise typer.Exit(int(not all(result.ok for result in finished)))

    if len(chosen) == 1:
        result = next(iter(results))
        sys.stdout.write(result.stdout)
        sys.stdout.flush()
        if result.error:
            _problem(f"{result.host.name}: {result.error}")
        else:
            sys.stderr.write(result.stderr)
        raise typer.Exit(result.code)

    good = 0
    for result in results:
        good += result.ok
        out.print(_heading(result))
        for text in (result.stdout, "" if result.error else result.stderr):
            if text.strip():
                out.print(Text.from_ansi(text.rstrip()))
        out.print()
    color = look.GREEN if good == len(chosen) else look.AMBER
    out.print(Text(f"{good} of {len(chosen)} succeeded", style=color))
    raise typer.Exit(int(good != len(chosen)))


def _heading(result: ssh.Result) -> Text:
    heading = Text("● ", style=look.GREEN if result.ok else look.RED)
    heading.append(result.host.name, style="bold")
    if result.error:
        heading.append(f"  {result.error}", style=look.RED)
    elif result.code:
        heading.append(f"  exit code {result.code}", style=look.RED)
    heading.append(f"  {result.seconds:.1f}s", style=look.MUTED)
    return heading


def _result_dict(result: ssh.Result) -> dict[str, Any]:
    return {
        "host": result.host.name,
        "ok": result.ok,
        "code": result.code,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "seconds": round(result.seconds, 3),
        "error": result.error,
    }


@app.command("status")
def show_status(hosts: Hosts = EVERY_HOST, as_json: Json = False) -> None:
    """Show load, memory, disk and uptime for your hosts."""
    chosen = Inventory().select(hosts)
    if as_json:
        results = list(ssh.on_all(chosen, status.check))
    else:
        with err.status(f"Checking {len(chosen)} hosts"):
            results = list(ssh.on_all(chosen, status.check))
    results.sort(key=lambda result: result.host.name.lower())
    good = all(result.ok for result in results)

    if as_json:
        rows = [
            {
                "host": result.host.name,
                "ok": result.ok,
                "error": result.error,
                **asdict(status.parse(result.stdout)),
            }
            for result in results
        ]
        print(json.dumps(rows, indent=2))
        raise typer.Exit(int(not good))

    table = _table("", "Host", "System", "Load", "Memory", "Disk", "Up")
    for result in results:
        name = Text(result.host.name, style="bold")
        if not result.ok:
            table.add_row(Text("●", style=look.RED), name, Text("offline", style=look.RED))
            continue
        health = status.parse(result.stdout)
        table.add_row(
            Text("●", style=look.GREEN),
            name,
            Text(health.os or "–"),
            look.meter(health.load),
            look.meter(health.memory),
            look.meter(health.disk),
            look.duration(health.uptime),
        )
    out.print(table)
    for result in results:
        if not result.ok:
            _problem(f"{result.host.name}: {result.error or 'The status check failed.'}")
    raise typer.Exit(int(not good))


@app.command("cp")
def copy(
    source: Annotated[str, typer.Argument(help="A local path, or NAME:PATH on a host.")],
    destination: Annotated[str, typer.Argument(help="A local path, or NAME:PATH on a host.")],
    recursive: Annotated[
        bool, typer.Option("--recursive", "-r", help="Download a whole folder.")
    ] = False,
) -> None:
    """Copy files to or from a host."""
    inventory = Inventory()
    from_host, from_path = _split_path(source, inventory)
    to_host, to_path = _split_path(destination, inventory)
    if from_host and to_host:
        raise HopdeckError("Copying between two hosts is not supported. Copy here first.")
    host = from_host or to_host
    if host is None:
        raise HopdeckError("One side must be on a host, such as web:/var/log/app.log")
    if not _trust(host):
        raise typer.Exit(1)
    if from_host:
        code = ssh.download(host, from_path, Path(to_path), recursive)
    else:
        code = ssh.upload(host, Path(from_path), to_path)
    if code:
        raise HopdeckError("The copy did not finish.")
    done(f"Copied {source} to {destination}.")


def _split_path(value: str, inventory: Inventory) -> tuple[Host | None, str]:
    name, mark, path = value.partition(":")
    if mark and name in inventory:
        return inventory.get(name), path
    is_windows_drive = len(name) == 1 and path[:1] in ("\\", "/")
    if mark and not is_windows_drive and not Path(value).exists():
        inventory.get(name)
    return None, value


@app.command()
def password(
    name: Name,
    clear: Annotated[bool, typer.Option("--clear", help="Forget it and use SSH keys.")] = False,
) -> None:
    """Save or forget the password for a host."""
    inventory = Inventory()
    host = inventory.get(name)
    if clear:
        credentials.delete_password(name)
    else:
        credentials.set_password(name, _ask_password(host))
    inventory.replace(name, replace(host, uses_password=not clear, key=host.key if clear else None))
    inventory.save()
    done(f"{'Forgot' if clear else 'Saved'} the password for {name}.")


@app.command("import")
def import_hosts(
    file: Annotated[Path, typer.Argument(help="An SSH config, or systems.json from Nexa.")] = Path(
        "~/.ssh/config"
    ),
) -> None:
    """Bring in hosts from your SSH config or from Nexa."""
    inventory = Inventory()
    added, skipped = [], []
    for found in importer.read(file):
        if found.host.name in inventory:
            skipped.append(found.host.name)
            continue
        inventory.add(found.host)
        if found.password is not None:
            credentials.set_password(found.host.name, found.password)
        added.append(found.host.name)
    inventory.save()
    done(f"Added {len(added)} {'host' if len(added) == 1 else 'hosts'}.")
    if skipped:
        note(f"Already there, so left alone: {', '.join(skipped)}")


def _problem(message: str) -> None:
    err.print(Text("✗ ", style=look.RED).append(message, style="default"))


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        # Older Windows consoles and pipes may not use UTF-8, and would fail on ● or ━.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        app()
    except HopdeckError as error:
        _problem(str(error))
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
