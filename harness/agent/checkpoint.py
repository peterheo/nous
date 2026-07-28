"""LangGraph checkpoint adapter backed by Nous' transactional SQLite store."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from harness.context.assemble import ContextItem
from harness.store import graph_checkpoints
from harness.store.db import Database
from harness.store.tasks import Action, PlanStep, Task

GRAPH_CHECKPOINT_SCHEMA_VERSION = 3


class CheckpointCompatibilityError(RuntimeError):
    """A persisted graph snapshot cannot safely run under this graph schema."""


class CheckpointResumeError(RuntimeError):
    """A confirmed action has no matching durable graph interrupt."""


class NousSQLiteSaver(BaseCheckpointSaver[int]):
    """Persist complete LangGraph snapshots through Nous' one write path."""

    def __init__(self, database: Database) -> None:
        serializer = JsonPlusSerializer(
            allowed_msgpack_modules=[Task, PlanStep, Action, ContextItem]
        )
        super().__init__(serde=serializer)
        self.database = database

    @staticmethod
    def _identity(config: RunnableConfig) -> tuple[str, str]:
        configurable = config["configurable"]
        return str(configurable["thread_id"]), str(configurable.get("checkpoint_ns", ""))

    @staticmethod
    def _schema_mismatch(
        row: graph_checkpoints.StoredCheckpoint,
    ) -> CheckpointCompatibilityError:
        """Build the one refusal both resume paths raise.

        The text is a tested contract, so the two sites that refuse a resume
        must not be able to drift apart.
        """
        return CheckpointCompatibilityError(
            "graph checkpoint schema mismatch for "
            f"{row.task_id}: stored={row.schema_version}, "
            f"runtime={GRAPH_CHECKPOINT_SCHEMA_VERSION}; resume refused"
        )

    def _load(self, row: graph_checkpoints.StoredCheckpoint) -> CheckpointTuple:
        if row.schema_version != GRAPH_CHECKPOINT_SCHEMA_VERSION:
            raise self._schema_mismatch(row)
        checkpoint = self.serde.loads_typed((row.checkpoint_type, row.checkpoint))
        metadata = self.serde.loads_typed((row.metadata_type, row.metadata))
        writes = graph_checkpoints.list_writes(
            self.database,
            task_id=row.task_id,
            checkpoint_ns=row.checkpoint_ns,
            checkpoint_id=row.checkpoint_id,
        )
        config: RunnableConfig = {
            "configurable": {
                "thread_id": row.task_id,
                "checkpoint_ns": row.checkpoint_ns,
                "checkpoint_id": row.checkpoint_id,
            }
        }
        parent_config: RunnableConfig | None = None
        if row.parent_checkpoint_id is not None:
            parent_config = {
                "configurable": {
                    "thread_id": row.task_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.parent_checkpoint_id,
                }
            }
        return CheckpointTuple(
            config=config,
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=[
                (
                    write.write_task_id,
                    write.channel,
                    self.serde.loads_typed((write.value_type, write.value)),
                )
                for write in writes
            ],
        )

    async def aprepare_thread(self, thread_id: str, *, suspended_confirmation: bool) -> None:
        """Reset incompatible boundary state, but never a suspended approval.

        A completed bounded iteration can be reconstructed from Nous' durable
        task rows. An approval interrupt cannot: deleting it would separate a
        confirmed effect from the continuation whose identity it established.
        """
        row = graph_checkpoints.get(
            self.database,
            task_id=thread_id,
            checkpoint_ns="",
        )
        if row is None or row.schema_version == GRAPH_CHECKPOINT_SCHEMA_VERSION:
            return
        if suspended_confirmation:
            raise self._schema_mismatch(row)
        graph_checkpoints.delete_thread(self.database, thread_id)

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        task_id, checkpoint_ns = self._identity(config)
        row = graph_checkpoints.get(
            self.database,
            task_id=task_id,
            checkpoint_ns=checkpoint_ns,
            checkpoint_id=get_checkpoint_id(config),
        )
        return self._load(row) if row is not None else None

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        task_id = None
        checkpoint_ns = None
        checkpoint_id = None
        if config is not None:
            configurable = config["configurable"]
            task_id = str(configurable["thread_id"])
            checkpoint_ns = configurable.get("checkpoint_ns")
            checkpoint_id = get_checkpoint_id(config)
        before_checkpoint_id = get_checkpoint_id(before) if before is not None else None
        emitted = 0
        for row in graph_checkpoints.list_rows(
            self.database,
            task_id=task_id,
            checkpoint_ns=checkpoint_ns,
            checkpoint_id=checkpoint_id,
            before_checkpoint_id=before_checkpoint_id,
            limit=limit if not filter else None,
        ):
            item = self._load(row)
            if filter and not all(item.metadata.get(key) == value for key, value in filter.items()):
                continue
            if filter and limit is not None and emitted >= limit:
                break
            emitted += 1
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions,
    ) -> RunnableConfig:
        del new_versions
        task_id, checkpoint_ns = self._identity(config)
        checkpoint_type, checkpoint_bytes = self.serde.dumps_typed(checkpoint)
        metadata_type, metadata_bytes = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )
        graph_checkpoints.put(
            self.database,
            task_id=task_id,
            checkpoint_ns=checkpoint_ns,
            checkpoint_id=checkpoint["id"],
            parent_checkpoint_id=config["configurable"].get("checkpoint_id"),
            schema_version=GRAPH_CHECKPOINT_SCHEMA_VERSION,
            checkpoint_type=checkpoint_type,
            checkpoint=checkpoint_bytes,
            metadata_type=metadata_type,
            metadata=metadata_bytes,
        )
        return {
            "configurable": {
                "thread_id": task_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id, checkpoint_ns = self._identity(config)
        checkpoint_id = str(config["configurable"]["checkpoint_id"])
        stored: list[graph_checkpoints.StoredWrite] = []
        for index, (channel, value) in enumerate(writes):
            value_type, value_bytes = self.serde.dumps_typed(value)
            stored.append(
                graph_checkpoints.StoredWrite(
                    write_task_id=task_id,
                    task_path=task_path,
                    write_index=WRITES_IDX_MAP.get(channel, index),
                    channel=channel,
                    value_type=value_type,
                    value=value_bytes,
                )
            )
        graph_checkpoints.put_writes(
            self.database,
            task_id=thread_id,
            checkpoint_ns=checkpoint_ns,
            checkpoint_id=checkpoint_id,
            writes=stored,
        )

    async def adelete_thread(self, thread_id: str) -> None:
        graph_checkpoints.delete_thread(self.database, thread_id)
