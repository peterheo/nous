"""A tool failure must name what the caller can change (invariant 13).

`gateway._failure_reason` flattened every non-network exception to the single
string `execution_error`, so the reasons the builtins raise to say what is
wrong — `file_too_large`, `invalid_timezone`, `duration_out_of_range` — never
reached the model. `read_file` is 0 for 3 in production because of it: on
2026-08-10 the model guessed a path three times, got `execution_error` three
times, and spent every one of `max_tool_rounds` learning nothing, which is the
CLAUDE.md trap about a refusal that does not name the legal alternative.

The reasons are a closed vocabulary rather than exception text, because the
flattening was also what kept arbitrary messages — paths, provider bodies — out
of model-visible output. Both properties are asserted here.

Pure module: no database, no gateway instance, no tool dispatch.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.tools import builtin
from harness.tools.egress import EgressDenied
from harness.tools.gateway import _failure_reason
from harness.tools.registry import TOOL_INPUT_REASONS, ToolInputError


def test_a_named_input_fault_reaches_the_caller_as_its_reason():
    """The one thing the model can act on is which argument was wrong."""
    assert _failure_reason(ToolInputError("file_not_found")) == "invalid_input:file_not_found"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # The narrower families keep their own names, in the original order.
        (TimeoutError(), "timeout"),
        (EgressDenied("host_not_allowlisted"), "host_not_allowlisted"),
        # Everything unclassified stays opaque: an exception message can carry a
        # filesystem path or a provider body, and this string is model-visible.
        (RuntimeError("/home/peter/.ssh/id_ed25519 is unreadable"), "execution_error"),
        (ValueError("s3://bucket/key?X-Amz-Signature=deadbeef"), "execution_error"),
    ],
)
def test_only_the_closed_vocabulary_is_ever_surfaced(error, expected):
    assert _failure_reason(error) == expected


def test_an_unregistered_reason_cannot_smuggle_text_through_the_named_path():
    """`ToolInputError` is the harness's own type, so the risk is not a hostile
    caller but a future builtin raising a message instead of a reason. The
    vocabulary is closed at the boundary, not merely by convention."""
    assert _failure_reason(ToolInputError("cannot open /etc/shadow")) == "execution_error"


@pytest.mark.parametrize(
    ("call", "reason"),
    [
        # One representative per class of thing the caller got wrong: the path,
        # the timestamp, the timezone, and the expression.
        (
            lambda workspace: builtin.read_file(workspace, {"path": "no-such-file.txt"}),
            "file_not_found",
        ),
        (
            lambda workspace: builtin.add_duration(
                workspace, {"timestamp": "2026-08-16T10:00:00", "amount": 1, "unit": "hours"}
            ),
            "timezone_required",
        ),
        (
            lambda workspace: builtin.next_occurrence(
                workspace,
                {
                    "timestamp": "2026-08-16T10:00:00+00:00",
                    "time": "09:00",
                    "timezone": "Mars/Olympus",
                },
            ),
            "invalid_timezone",
        ),
        (
            lambda workspace: builtin.calculate(workspace, {"expression": "seven plus one"}),
            "invalid_expression",
        ),
    ],
)
def test_each_builtin_states_its_fault_in_that_vocabulary(tmp_path: Path, call, reason):
    with pytest.raises(ToolInputError) as raised:
        call(tmp_path)

    assert raised.value.reason == reason
    assert reason in TOOL_INPUT_REASONS, "a reason outside the set is flattened away at the gateway"
