"""Shared colors and small text drawings for the command line and the dashboard."""

from __future__ import annotations

from rich.text import Text

CYAN = "#7dd3fc"
VIOLET = "#c084fc"
GREEN = "#4ade80"
AMBER = "#fbbf24"
RED = "#f87171"
MUTED = "#8b93a7"

_LOGO = (
    "█ █ █▀█ █▀█ █▀▄ █▀▀ █▀▀ █▄▀",
    "█▀█ █▄█ █▀▀ █▄▀ ██▄ █▄▄ █ █",
)


def gradient(text: str, start: str = CYAN, end: str = VIOLET) -> Text:
    first, last = (_rgb(color) for color in (start, end))
    result = Text()
    for index, letter in enumerate(text):
        share = index / max(1, len(text) - 1)
        mixed = (round(a + (b - a) * share) for a, b in zip(first, last, strict=True))
        result.append(letter, style="bold #{:02x}{:02x}{:02x}".format(*mixed))
    return result


def _rgb(color: str) -> tuple[int, ...]:
    return tuple(int(color[at : at + 2], 16) for at in (1, 3, 5))


def logo() -> Text:
    return Text("\n").join(gradient(line) for line in _LOGO)


def meter(share: float | None, width: int = 8) -> Text:
    """A bar that turns amber at 70% and red at 90%. The number is always shown too."""
    if share is None:
        return Text("–", style=MUTED)
    color = RED if share >= 0.9 else AMBER if share >= 0.7 else GREEN
    filled = min(width, max(0, round(share * width)))
    bar = Text("━" * filled, style=color)
    bar.append("━" * (width - filled), style="#3a4052")
    bar.append(f" {share:>4.0%}")
    return bar


def duration(seconds: int | None) -> str:
    if seconds is None:
        return "–"
    minutes = seconds // 60
    days, hours = minutes // 1440, minutes // 60 % 24
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {minutes % 60}m" if hours else f"{minutes}m"


def tags(names: tuple[str, ...]) -> Text:
    return Text(" ".join(f"@{name}" for name in names), style=VIOLET)
