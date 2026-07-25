"""Operator commands for append-only exclusions and current-DB rebuilds."""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

from harness.config import EmbeddingSettings, LLMSettings, load
from harness.llm.client import LLMClient
from harness.store import sessions
from harness.store.db import Database, initialize
from harness.tools.builtin import build_registry
from training.harvest.consent import (
    DEFAULT_CONSENTS_PATH,
    load_consents,
    set_consent,
)
from training.harvest.exclusions import (
    DEFAULT_EXCLUSIONS_PATH,
    append_exclusion,
    load_exclusions,
    sync_memory_deletions,
)
from training.harvest.ner import LocalNERClient, process_with_ner
from training.harvest.pipeline import harvest_current_database
from training.harvest.rebuild import rebuild_extraction_corpus
from training.harvest.source import source_opt_in_inputs, write_label_queue


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m training.harvest.cli")
    parser.add_argument("--consents", type=Path, default=DEFAULT_CONSENTS_PATH)
    parser.add_argument("--exclusions", type=Path, default=DEFAULT_EXCLUSIONS_PATH)
    commands = parser.add_subparsers(dest="command", required=True)

    consent = commands.add_parser("consent")
    consent.add_argument("--database", type=Path, required=True)
    consent.add_argument("--session-id", required=True)
    state = consent.add_mutually_exclusive_group(required=True)
    state.add_argument("--grant", action="store_true")
    state.add_argument("--revoke", action="store_true")

    exclude = commands.add_parser("exclude")
    identifiers = exclude.add_mutually_exclusive_group(required=True)
    identifiers.add_argument("--session-id")
    identifiers.add_argument("--memory-id")
    identifiers.add_argument("--event-id")
    exclude.add_argument("--reason", default="operator_request")

    sync = commands.add_parser("sync-deletions")
    sync.add_argument("--database", type=Path, required=True)

    rebuild = commands.add_parser("rebuild")
    rebuild.add_argument("--database", type=Path, required=True)
    rebuild.add_argument("--labels", type=Path, required=True)
    rebuild.add_argument("--output", type=Path, required=True)
    rebuild.add_argument("--session-id", action="append", required=True)
    rebuild.add_argument("--ner-url")
    rebuild.add_argument("--ner-model", default="local")

    queue = commands.add_parser("build-queue")
    queue.add_argument("--database", type=Path, required=True)
    queue.add_argument("--config", type=Path, default=Path("config.toml"))
    queue.add_argument("--output", type=Path, required=True)
    queue.add_argument("--session-id", action="append", required=True)
    queue.add_argument("--ner-url", default="http://127.0.0.1:11434")
    queue.add_argument("--ner-model", default="local")
    queue.add_argument("--allow-ner-fallback", action="store_true")

    harvest = commands.add_parser("harvest")
    harvest.add_argument("--database", type=Path, required=True)
    harvest.add_argument("--config", type=Path, default=Path("config.toml"))
    harvest.add_argument("--labels", type=Path, required=True)
    harvest.add_argument("--output", type=Path, required=True)
    harvest.add_argument("--audit", type=Path, required=True)
    harvest.add_argument("--session-id", action="append", required=True)
    harvest.add_argument("--ner-url", default="http://127.0.0.1:11434")
    harvest.add_argument("--ner-model", default="local")
    harvest.add_argument("--allow-ner-fallback", action="store_true")
    harvest.add_argument("--production-url", required=True)
    harvest.add_argument("--production-model", required=True)
    harvest.add_argument("--production-scale-zero-confirmed", action="store_true")
    harvest.add_argument("--stronger-url")
    harvest.add_argument("--stronger-model")
    harvest.add_argument("--successful-sample-percent", type=int, default=10)
    harvest.add_argument("--allow-pending-labels", action="store_true")
    return parser


def _local_url(value: str, label: str) -> str:
    host = (urlsplit(value).hostname or "").casefold()
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError(f"{label} must be a loopback-local URL")
    return value


def _registry(config):
    return build_registry(
        write_file_max_bytes=config.agent.write_file_max_bytes,
        allowed_hosts=config.egress.allowed_hosts,
    )


def _llm(base_url: str, model: str, timeout_s: float) -> LLMClient:
    return LLMClient(
        LLMSettings(
            base_url=_local_url(base_url, "model endpoint"), model=model, timeout_s=timeout_s
        ),
        EmbeddingSettings(),
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "exclude":
        appended = append_exclusion(
            args.exclusions,
            reason=args.reason,
            session_id=args.session_id,
            memory_id=args.memory_id,
            event_id=args.event_id,
        )
        print("appended" if appended else "already excluded")
        return 0
    database = Database(args.database)
    if args.command == "consent":
        sessions.get(database, args.session_id)
        changed = set_consent(
            args.consents,
            session_id=args.session_id,
            opted_in=args.grant,
        )
        state = "opted in" if args.grant else "opted out"
        print(f"{state}" if changed else f"already {state}")
        return 0
    if args.command == "sync-deletions":
        print(f"appended {sync_memory_deletions(database, args.exclusions)} deletion exclusions")
        return 0
    if args.command == "build-queue":
        config = load(args.config)
        initialize(database, vector_dimension=config.embeddings.dimension)
        ner = LocalNERClient(
            base_url=_local_url(args.ner_url, "NER endpoint"),
            model=args.ner_model,
        )
        sync_memory_deletions(database, args.exclusions)
        exclusions = load_exclusions(args.exclusions)
        consents = load_consents(args.consents)
        allowed_sessions = [
            session_id for session_id in args.session_id if session_id not in exclusions.session_ids
        ]

        def processor(text: str):
            return process_with_ner(
                text,
                ner,
                require_ner=not args.allow_ner_fallback,
            )

        report = source_opt_in_inputs(
            database,
            allowed_sessions,
            consents=consents,
            settings=config.context,
            registry=_registry(config),
            processor=processor,
        )
        report = type(report)(
            tuple(
                source
                for source in report.inputs
                if not exclusions.contains_any(source.queue_record())
            ),
            report.dropped,
        )
        write_label_queue(str(args.output), report)
        print(
            json.dumps(
                {
                    "queued": len(report.inputs),
                    "dropped": report.dropped,
                    "output": str(args.output),
                },
                sort_keys=True,
            )
        )
        return 0
    if args.command == "harvest":
        config = load(args.config)
        if not args.production_scale_zero_confirmed:
            raise ValueError(
                "--production-scale-zero-confirmed is required; point the production URL "
                "at a server with the adapter detached"
            )
        initialize(database, vector_dimension=config.embeddings.dimension)
        production = _llm(
            args.production_url,
            args.production_model,
            config.llm.timeout_s,
        )
        stronger = (
            _llm(args.stronger_url, args.stronger_model, config.llm.timeout_s)
            if args.stronger_url and args.stronger_model
            else None
        )
        ner = LocalNERClient(
            base_url=_local_url(args.ner_url, "NER endpoint"),
            model=args.ner_model,
        )
        report = asyncio.run(
            harvest_current_database(
                database=database,
                session_ids=args.session_id,
                settings=config.context,
                registry=_registry(config),
                ner=ner,
                labels_path=args.labels,
                output_path=args.output,
                audit_path=args.audit,
                consents_path=args.consents,
                exclusions_path=args.exclusions,
                production_llm=production,
                production_model=args.production_model,
                stronger_llm=stronger,
                stronger_model=args.stronger_model,
                successful_sample_percent=args.successful_sample_percent,
                require_ner=not args.allow_ner_fallback,
                allow_pending_labels=args.allow_pending_labels,
            )
        )
        print(json.dumps(asdict(report), sort_keys=True))
        return 0
    ner = LocalNERClient(base_url=args.ner_url, model=args.ner_model) if args.ner_url else None
    report = rebuild_extraction_corpus(
        database=database,
        session_ids=args.session_id,
        labels_path=args.labels,
        output_path=args.output,
        consents_path=args.consents,
        exclusions_path=args.exclusions,
        ner_client=ner,
    )
    print(
        f"read={report.read} written={report.written} "
        f"excluded={report.excluded} dropped={report.dropped}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
