"""Reads a server's health with one short command and no software on the server."""

from __future__ import annotations

from dataclasses import dataclass

from hopdeck.inventory import Host
from hopdeck.ssh import Result, run

# No single quotes inside: the whole script is wrapped in them, which every login shell accepts.
_SCRIPT = """
[ -r /etc/os-release ] && . /etc/os-release
echo "os=${PRETTY_NAME:-$(uname -sr)}"
echo "cores=$(getconf _NPROCESSORS_ONLN 2>/dev/null)"
echo "load=$(cat /proc/loadavg 2>/dev/null || sysctl -n vm.loadavg 2>/dev/null)"
echo "uptime=$(cat /proc/uptime 2>/dev/null)"
echo "disk=$(df -Pk / 2>/dev/null | tail -n 1)"
grep -E "^Mem(Total|Available|Free):" /proc/meminfo 2>/dev/null
true
"""
COMMAND = f"sh -c '{_SCRIPT.strip()}'"


@dataclass(frozen=True)
class Health:
    os: str | None = None
    load: float | None = None
    """Average load over the last minute as a share of all cores. 1.0 is fully busy."""
    memory: float | None = None
    disk: float | None = None
    uptime: int | None = None


def parse(output: str) -> Health:
    values: dict[str, str] = {}
    for line in output.splitlines():
        mark = min((at for at in (line.find("="), line.find(":")) if at > 0), default=0)
        if mark:
            values.setdefault(line[:mark], line[mark + 1 :].strip())

    load = _number(values.get("load", "").strip("{} "))
    cores = _number(values.get("cores", ""))
    total = _number(values.get("MemTotal", ""))
    free = _number(values.get("MemAvailable") or values.get("MemFree", ""))
    uptime = _number(values.get("uptime", ""))
    return Health(
        os=values.get("os") or None,
        load=load / cores if load is not None and cores else None,
        memory=1 - free / total if free is not None and total else None,
        disk=_disk(values.get("disk", "")),
        uptime=int(uptime) if uptime is not None else None,
    )


def _number(text: str) -> float | None:
    try:
        return float(text.split()[0])
    except (ValueError, IndexError):
        return None


def _disk(line: str) -> float | None:
    for part in line.split():
        if part.endswith("%") and part[:-1].isdigit():
            return int(part[:-1]) / 100
    return None


def check(host: Host) -> Result:
    return run(host, COMMAND, timeout=20)
