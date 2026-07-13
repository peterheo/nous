"""Interactive gate-2 review of injected memories, with a durable verdict log.

Usage: python -m harness.eval.review [--database harness.db]
                                     [--judgments data/injection_judgments.jsonl]
                                     [--summary]

Judgments are appended as JSONL: one line per (turn event, memory) pair with
verdict "relevant" | "irrelevant" (covers stale) | "skipped". Only IDs and
verdicts are stored — never memory or turn content.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from harness.ids import utc_now
from harness.store import db, events, memories, sessions

_VERDICTS = {"r": "relevant", "i": "irrelevant", "s": "skipped"}


def load_window(path: str | Path) -> str | None:
    file = Path(path)
    if not file.exists():
        return None
    started_at = str(json.loads(file.read_text(encoding="utf-8"))["started_at"])
    return started_at or None


def load_judged_pairs(path: str | Path) -> set[tuple[str, str]]:
    """Return the (event_id, memory_id) pairs that already have a verdict."""
    judged: set[tuple[str, str]] = set()
    file = Path(path)
    if not file.exists():
        return judged
    for line in file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        data = json.loads(line)
        judged.add((str(data["event_id"]), str(data["memory_id"])))
    return judged


def tally(path: str | Path, *, since: str | None = None) -> dict[str, object]:
    """Summarize verdicts: counts, judged total, and the irrelevant rate."""
    counts = {"relevant": 0, "irrelevant": 0, "skipped": 0}
    file = Path(path)
    if file.exists():
        for line in file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            judgment = json.loads(line)
            if since is not None and str(judgment.get("judged_at", "")) < since:
                continue
            verdict = str(judgment["verdict"])
            if verdict in counts:
                counts[verdict] += 1
    judged = counts["relevant"] + counts["irrelevant"]
    rate = counts["irrelevant"] / judged if judged else 0.0
    return {**counts, "judged": judged, "irrelevant_rate": rate}


def pending_reviews(
    database: db.Database, judged: set[tuple[str, str]], *, since: str | None = None
) -> list[tuple[object, str, list[str]]]:
    """Return (event, user_turn_content, unjudged_memory_ids) per injection turn."""
    pending = []
    for event in events.list_events(database):
        if event.type != "turn_committed":
            continue
        if since is not None and event.created_at < since:
            continue
        memory_ids = event.payload.get("injected_memory_ids") or []
        unjudged = [mid for mid in memory_ids if (event.event_id, mid) not in judged]
        if not unjudged:
            continue
        user_turn, _assistant = sessions.get_turn_pair(
            database,
            session_id=event.session_id,
            user_turn_id=event.payload["user_turn_id"],
            assistant_turn_id=event.payload["assistant_turn_id"],
        )
        pending.append((event, user_turn.content, unjudged))
    return pending


def main() -> None:
    parser = argparse.ArgumentParser(description="Review injected memories for gate 2.")
    parser.add_argument("--database", default="harness.db")
    parser.add_argument("--judgments", default="data/injection_judgments.jsonl")
    parser.add_argument("--window", default="data/gate2_window.json")
    parser.add_argument("--all-history", action="store_true")
    parser.add_argument("--summary", action="store_true", help="print the tally and exit")
    args = parser.parse_args()

    since = None if args.all_history else load_window(args.window)
    if args.summary:
        print(
            json.dumps({"window_started_at": since, **tally(args.judgments, since=since)}, indent=2)
        )
        return

    database = db.Database(args.database)
    judged = load_judged_pairs(args.judgments)
    pending = pending_reviews(database, judged, since=since)
    if not pending:
        print("nothing to review")
        print(
            json.dumps({"window_started_at": since, **tally(args.judgments, since=since)}, indent=2)
        )
        return

    judgments_path = Path(args.judgments)
    judgments_path.parent.mkdir(parents=True, exist_ok=True)
    print(
        f"{len(pending)} turn(s) to review — [r]elevant / [i]rrelevant-or-stale / [s]kip / [q]uit"
    )
    with judgments_path.open("a", encoding="utf-8") as sink:
        for event, user_content, memory_ids in pending:
            print(f"\nyou> {user_content}")
            for memory_id in memory_ids:
                try:
                    memory = memories.get(database, memory_id)
                    label = (
                        f"[{memory.subject_key}] {memory.value}" if memory.value else "(deleted)"
                    )
                except LookupError:
                    label = "(missing)"
                while True:
                    answer = input(f"  injected {label!r} -> ").strip().lower()
                    if answer == "q":
                        print(json.dumps(tally(args.judgments, since=since), indent=2))
                        return
                    if answer in _VERDICTS:
                        break
                sink.write(
                    json.dumps(
                        {
                            "event_id": event.event_id,
                            "judged_at": utc_now(),
                            "memory_id": memory_id,
                            "trace_id": event.trace_id,
                            "verdict": _VERDICTS[answer],
                        },
                        separators=(",", ":"),
                        sort_keys=True,
                    )
                    + "\n"
                )
                sink.flush()
    print(json.dumps(tally(args.judgments, since=since), indent=2))


if __name__ == "__main__":
    main()
