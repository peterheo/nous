"""Canonical durable tool-observation envelope."""

from __future__ import annotations

from typing import Any

# Receipts written before 2026-07-28 carried reconciliation evidence *inside*
# ``output``, wrapping the tool's own payload: ``{"result": …,
# "reconciliation": …}`` on a completed verdict and ``{"reconciliation": …}``
# alone on a did-not-happen one. Evidence is a sibling of ``output`` now, so an
# evidence path no longer depends on a tool's confirmation policy. Stored
# receipts never change shape, so readers accept both generations; matching on
# the exact key set is what keeps a tool that legitimately returns a ``result``
# field (``calculator``) from being unwrapped as if it were a wrapper.
_LEGACY_WRAPPER_KEYS = ({"result", "reconciliation"}, {"reconciliation"})


def receipt_envelope(
    *,
    tool_id: str,
    ok: bool,
    output: Any = None,
    error: str | None = None,
    truncated: bool = False,
    reconciliation: Any = None,
) -> dict[str, Any]:
    return {
        "error": error,
        "ok": ok,
        "output": output,
        "reconciliation": reconciliation,
        "tool_id": tool_id,
        "truncated": truncated,
    }


def _legacy_wrapper(receipt: Any) -> dict[str, Any] | None:
    output = receipt.get("output") if isinstance(receipt, dict) else None
    if isinstance(output, dict) and any(output.keys() == keys for keys in _LEGACY_WRAPPER_KEYS):
        return output
    return None


def tool_output(receipt: Any) -> Any:
    """The tool's own payload, whichever envelope generation wrote the receipt."""
    if not isinstance(receipt, dict):
        return None
    wrapper = _legacy_wrapper(receipt)
    return wrapper.get("result") if wrapper is not None else receipt.get("output")


def reconciliation_evidence(receipt: Any) -> Any:
    """What the verify handler observed, from the top level or the legacy wrapper."""
    if not isinstance(receipt, dict):
        return None
    if receipt.get("reconciliation") is not None:
        return receipt["reconciliation"]
    wrapper = _legacy_wrapper(receipt)
    return wrapper.get("reconciliation") if wrapper is not None else None
