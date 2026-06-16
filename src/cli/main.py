"""CLI interface for the Cognitive Agent Harness."""

from __future__ import annotations

import asyncio
import sys

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.text import Text

from src.pipeline import Pipeline, PipelineResult
from src.observability.metrics import metrics

console = Console()
pipeline = Pipeline()


def display_result(result: PipelineResult):
    tier_colors = {"simple": "green", "standard": "yellow", "complex": "red"}
    color = tier_colors.get(result.tier, "white")

    stats = Text()
    stats.append(f"[{result.tier.upper()}]", style=color)
    stats.append(f"  {result.latency_ms:.0f}ms  ", style="dim")
    stats.append(f"{result.tokens_used} tokens  ", style="dim")
    stats.append(f"{result.memories_injected} memories", style="dim")

    console.print(Panel(
        result.response,
        title=stats,
        border_style=color,
    ))

    if result.transparency_note:
        console.print(Text(result.transparency_note, style="dim italic"))


async def repl(session_id: str | None = None):
    console.print(Panel(
        "[bold blue]Cognitive Agent Harness[/bold blue]\n"
        "Commands: /new (new session), /stats, /quit\n"
        "Type your message and press Enter.",
        title="[bold]Welcome",
        border_style="blue",
    ))

    while True:
        try:
            user_input = Prompt.ask("\n[bold cyan]You[/bold cyan]").strip()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[dim]Goodbye.[/dim]")
            break

        if not user_input:
            continue

        if user_input == "/quit" or user_input == "/exit":
            console.print("\n[dim]Goodbye.[/dim]")
            break

        if user_input == "/new":
            session_id = None
            console.print("[dim]Started new session.[/dim]")
            continue

        if user_input == "/stats":
            report = metrics.report()
            console.print(Panel(
                str(report),
                title="[bold]Metrics",
                border_style="cyan",
            ))
            continue

        try:
            result = await pipeline.process(user_input, session_id)
            session_id = result.session_id
            display_result(result)
        except Exception as e:
            console.print(f"[red]Error: {e}[/red]")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "eval":
        from eval.runner import run_eval
        run_eval()
        return

    try:
        asyncio.run(repl())
    except KeyboardInterrupt:
        console.print("\n[dim]Goodbye.[/dim]")


if __name__ == "__main__":
    main()
