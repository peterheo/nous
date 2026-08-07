"""Template and schedule lifecycle (invariants 5–7).

One over the directory's 20-function budget, for the template-to-message-class
binding: it is the only field whose absence silently disables a whole phase
rather than failing, because `pending_message_action` joins on it and a null
join yields no message instead of an error.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from harness.config import AgentSettings
from harness.store import events, schedules
from tests.support.clock import utc
from tests.support.crash import Crash, crash_now

DEFAULTS = AgentSettings().budget_snapshot()
NOON = utc("2026-03-02T12:00:00Z")


def make_template(database, trace_id, **kwargs):
    kwargs.setdefault("name", "daily-review")
    kwargs.setdefault("goal_template", "Review the day")
    kwargs.setdefault("purpose", "A standing daily review")
    kwargs.setdefault("budget_overrides", None)
    return schedules.create_template(
        database, budget_defaults=DEFAULTS, trace_id=trace_id, **kwargs
    )


def test_a_template_is_created_and_audited(database, trace_id):
    template = make_template(database, trace_id)

    assert schedules.get_template(database, "daily-review") == template
    assert [e.type for e in events.list_events(database)] == ["task_template_created"]


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"name": ""}, "invalid template name"),
        ({"name": "-leading-dash"}, "invalid template name"),
        ({"name": "a" * 200}, "invalid template name"),
        ({"goal_template": "   "}, "must not be empty"),
        ({"purpose": "   "}, "must not be empty"),
        # An override is a reduction: a template cannot vote itself more room.
        ({"budget_overrides": {"max_steps": DEFAULTS["max_steps"] + 1}}, "budget"),
    ],
)
def test_an_invalid_template_is_refused_and_writes_nothing(database, trace_id, kwargs, match):
    with pytest.raises(ValueError, match=match):
        make_template(database, trace_id, **kwargs)

    assert schedules.list_templates(database) == []


def test_template_creation_is_atomic_with_its_event(database, trace_id):
    with pytest.raises(Crash):
        make_template(database, trace_id, after_change=crash_now)

    assert schedules.list_templates(database) == []
    assert events.list_events(database) == []


def test_a_schedule_computes_its_first_fire_and_needs_a_live_template(database, trace_id):
    template = make_template(database, trace_id)

    created = schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="0 12 * * *",
        enabled=True,
        trace_id=trace_id,
        now=utc("2026-03-02T09:00:00Z"),
    )
    assert created.next_fire_at == "2026-03-02T12:00:00Z"

    with pytest.raises(schedules.TemplateNotFound):
        schedules.create_schedule(
            database,
            template_id="template_missing",
            cron_expr="0 12 * * *",
            enabled=True,
            trace_id=trace_id,
            now=NOON,
        )


def test_only_the_skip_overlap_policy_is_supported(database, trace_id):
    template = make_template(database, trace_id)

    with pytest.raises(ValueError, match="overlap_policy"):
        schedules.create_schedule(
            database,
            template_id=template.template_id,
            cron_expr="0 12 * * *",
            enabled=True,
            trace_id=trace_id,
            now=NOON,
            overlap_policy="queue",
        )


def test_a_live_schedule_pins_its_template_against_removal(database, trace_id):
    template = make_template(database, trace_id)
    schedule = schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="0 12 * * *",
        enabled=True,
        trace_id=trace_id,
        now=NOON,
    )

    with pytest.raises(schedules.TemplateHasLiveSchedules):
        schedules.remove_template(database, template.template_id, trace_id=trace_id)
    assert schedules.get_template(database, template.template_id).disabled_at is None

    schedules.remove_schedule(database, schedule.schedule_id, trace_id=trace_id)
    schedules.remove_template(database, template.template_id, trace_id=trace_id)
    assert schedules.get_template(database, template.template_id).disabled_at is not None


def test_the_due_scan_needs_an_aware_timestamp_and_honours_enablement(database, trace_id):
    """A naive timestamp silently means "local time", which is how a
    scheduler fires an hour early twice a year."""
    template = make_template(database, trace_id)
    schedule = schedules.create_schedule(
        database,
        template_id=template.template_id,
        cron_expr="0 12 * * *",
        enabled=True,
        trace_id=trace_id,
        now=NOON - timedelta(hours=1),
    )

    with pytest.raises(ValueError, match="timezone-aware"):
        schedules.due_schedules(database, datetime(2026, 3, 2, 12, 0, 0))

    assert schedules.due_schedules(database, NOON - timedelta(seconds=1)) == []
    assert [s.schedule_id for s in schedules.due_schedules(database, NOON)] == [
        schedule.schedule_id
    ]

    schedules.set_enabled(database, schedule.schedule_id, False, trace_id=trace_id)
    assert schedules.due_schedules(database, NOON + timedelta(days=2)) == []


def test_the_operator_can_bind_a_template_to_a_message_class(database, trace_id):
    """The whole path, because the store half alone was never the gap.

    `create_template` validated `message_class_id` and the API model carried
    it from the day Phase 11 landed, but `harness/cli/schedule.py` never put
    it in the request body. Every template therefore had a null class, and
    `pending_message_action` joins on that column — so a scheduled task could
    never surface a message however many classes were ratified, and the whole
    initiative path was unreachable from the only surface an operator has.

    Asserted through the CLI against the real app for that reason: each layer
    was individually correct and the seam between them was not.
    """
    from fastapi.testclient import TestClient

    from harness.api.app import create_app
    from harness.cli import schedule as schedule_cli
    from harness.config import EmbeddingSettings, ScheduleSettings, Settings
    from harness.llm.fake import FakeLLM
    from harness.store import initiative

    initiative.ratify_class(
        database,
        class_id="schedule_digest",
        priority="timely",
        daily_budget=2,
        trace_id=trace_id,
    )
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        schedules=ScheduleSettings(enabled=True),
    )
    client = TestClient(create_app(settings=settings, database=database, llm=FakeLLM()))

    schedule_cli.execute(
        [
            "template-add",
            "mail-watch",
            "--goal",
            "Check for new mail",
            "--purpose",
            "Watch the mailbox",
            "--message-class",
            "schedule_digest",
        ],
        client=client,
    )

    assert schedules.get_template(database, "mail-watch").message_class_id == "schedule_digest"
