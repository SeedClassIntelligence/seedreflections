"""Unified CLI-Anything REPL skin for SeedReflections (Dark Console styling)."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Iterable, Sequence

import click


def _supports_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


class ReplSkin:
    """Branded, dependency-light terminal skin following CLI-Anything HARNESS.md conventions."""

    def __init__(self, software: str = "seedreflections", version: str = "2.0.0"):
        self.software = software
        self.version = version
        self.color = _supports_color()

    def _style(self, text: str, *, fg: str | None = None, bold: bool = False, dim: bool = False) -> str:
        if not self.color:
            return text
        return click.style(text, fg=fg, bold=bold, dim=dim)

    def skill_path(self) -> Path | None:
        """Prefer repo-root canonical skill if present, else packaged cli_anything/.../skills/SKILL.md."""
        pkg_skill = Path(__file__).resolve().parents[1] / "skills" / "SKILL.md"
        repo_skill = Path(__file__).resolve().parents[4] / "skills" / f"cli-anything-{self.software}" / "SKILL.md"
        if repo_skill.is_file():
            return repo_skill
        if pkg_skill.is_file():
            return pkg_skill
        return None

    def print_banner(self, server_url: str = "") -> None:
        title = f"SeedReflections CLI v{self.version}"
        sub = "Agent-Native Workspace, SeedBridge, Review & Artifacts"
        skill = self.skill_path()
        click.echo(self._style("╭" + "─" * 62 + "╮", fg="green"))
        click.echo(self._style("│ ", fg="green") + self._style(title.ljust(60), fg="bright_white", bold=True) + self._style(" │", fg="green"))
        click.echo(self._style("│ ", fg="green") + self._style(sub.ljust(60), fg="cyan") + self._style(" │", fg="green"))
        if server_url:
            line = f"Server: {server_url}"[:60]
            click.echo(self._style("│ ", fg="green") + self._style(line.ljust(60), dim=True) + self._style(" │", fg="green"))
        if skill:
            sline = f"Skill:  {skill}"
            if len(sline) > 60:
                sline = "Skill:  ..." + str(skill)[-49:]
            click.echo(self._style("│ ", fg="green") + self._style(sline.ljust(60), dim=True) + self._style(" │", fg="green"))
        click.echo(self._style("╰" + "─" * 62 + "╯", fg="green"))
        click.echo(self._style("Type 'help' for commands, '<cmd> --json' for structured output, or 'exit' to quit.\n", dim=True))

    def print_goodbye(self) -> None:
        click.echo(self._style("Goodbye from SeedReflections.", fg="green"))

    def success(self, message: str) -> None:
        click.echo(f"{self._style('✓', fg='green', bold=True)} {message}")

    def error(self, message: str) -> None:
        click.echo(f"{self._style('✗', fg='red', bold=True)} {message}", err=True)

    def warning(self, message: str) -> None:
        click.echo(f"{self._style('⚠', fg='yellow', bold=True)} {message}")

    def info(self, message: str) -> None:
        click.echo(f"{self._style('●', fg='cyan')} {message}")

    def status(self, key: str, value: str) -> None:
        click.echo(f"  {self._style(key + ':', dim=True)} {value}")

    def table(self, headers: Sequence[str], rows: Iterable[Sequence[object]], max_col: int = 48) -> None:
        str_rows = [[self._truncate(str(c), max_col) for c in row] for row in rows]
        widths = [len(h) for h in headers]
        for row in str_rows:
            for idx, val in enumerate(row):
                if idx < len(widths):
                    widths[idx] = max(widths[idx], len(val))
        header_line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
        sep_line = "  ".join("─" * widths[i] for i in range(len(headers)))
        click.echo(self._style(header_line, fg="bright_white", bold=True))
        click.echo(self._style(sep_line, dim=True))
        if not str_rows:
            click.echo(self._style("  (no items)", dim=True))
            return
        for row in str_rows:
            click.echo("  ".join(row[i].ljust(widths[i]) for i in range(len(headers))))

    def help(self, commands: dict[str, str]) -> None:
        click.echo(self._style("Commands:", fg="bright_white", bold=True))
        pad = max((len(k) for k in commands), default=12) + 2
        for name, desc in commands.items():
            click.echo(f"  {self._style(name.ljust(pad), fg='green')}{desc}")

    @staticmethod
    def _truncate(text: str, limit: int) -> str:
        clean = " ".join(text.splitlines()).strip()
        if len(clean) <= limit:
            return clean
        return clean[: max(1, limit - 1)] + "…"
