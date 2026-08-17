"""`edit_file` semantics — `BUILD_SPEC_PHASE13.md` §6.3.

Whole-file overwrite is the wrong instrument for code: a local 27B model
rewriting a 900-line module silently drops things, and `write_file` gives it no
way to say "change this one line". `edit_file` is exact-string replacement with
a uniqueness requirement, so an ambiguous edit is refused rather than applied
somewhere the model did not mean.

Two properties carry the design and both are asserted here:

*A refused edit mutates nothing.* The count is checked before the write, so
`edit_no_match` and `edit_match_not_unique` leave the file byte-identical. An
edit that half-applied would be worse than one that never ran.

*The same function computes the edit twice over.* `apply_edit` is called by the
prepare step, which hashes the result into `intent_hash` for crash recovery,
and by the handler, which writes it. If those disagreed, a reconciled write
would differ from the write that was intended.
"""

from __future__ import annotations

import pytest

from harness.tools.code import apply_edit, edit_file, match_diagnostics
from harness.tools.registry import ToolInputError

MODULE = """def greet(name):
    return f"hello {name}"


def farewell(name):
    return f"bye {name}"
"""


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "app.py").write_text(MODULE)
    return tmp_path


def test_a_unique_match_is_replaced(tree):
    result = edit_file(
        tree,
        {"path": "app.py", "old_text": 'f"hello {name}"', "new_text": 'f"HELLO {name}"'},
    )

    assert result["path"] == "app.py"
    assert result["replacements"] == 1
    assert 'f"HELLO {name}"' in (tree / "app.py").read_text()
    assert 'f"bye {name}"' in (tree / "app.py").read_text(), "unrelated code was rewritten"


def test_a_missing_match_is_refused_and_mutates_nothing(tree):
    with pytest.raises(ToolInputError) as error:
        edit_file(tree, {"path": "app.py", "old_text": "not present", "new_text": "x"})

    assert error.value.reason == "edit_no_match"
    assert (tree / "app.py").read_text() == MODULE


def test_an_ambiguous_match_is_refused_and_mutates_nothing(tree):
    """`return f"` appears twice. Replacing "the first one" is exactly the
    silent wrong edit this tool exists to prevent."""
    with pytest.raises(ToolInputError) as error:
        edit_file(tree, {"path": "app.py", "old_text": "    return f", "new_text": "    yield f"})

    assert error.value.reason == "edit_match_not_unique"
    assert (tree / "app.py").read_text() == MODULE


def test_a_deliberate_multiple_replacement_is_allowed_when_counted(tree):
    """Ambiguity is the fault, not multiplicity. A model that says how many it
    expects has demonstrated it knows what it is changing."""
    result = edit_file(
        tree,
        {
            "path": "app.py",
            "old_text": "    return f",
            "new_text": "    yield f",
            "expect_count": 2,
        },
    )

    assert result["replacements"] == 2
    assert "return f" not in (tree / "app.py").read_text()


def test_a_wrong_expected_count_is_refused(tree):
    with pytest.raises(ToolInputError) as error:
        edit_file(
            tree,
            {
                "path": "app.py",
                "old_text": "    return f",
                "new_text": "    yield f",
                "expect_count": 3,
            },
        )

    assert error.value.reason == "edit_match_not_unique"
    assert (tree / "app.py").read_text() == MODULE


def test_a_missing_file_is_named_as_such(tree):
    with pytest.raises(ToolInputError) as error:
        edit_file(tree, {"path": "absent.py", "old_text": "a", "new_text": "b"})

    assert error.value.reason == "file_not_found"


def test_an_applied_edit_cannot_apply_twice(tree):
    """Why `edit_file` needs no idempotency key of its own: its precondition is
    the old text being present, which its own success removes. A retry after an
    interrupted edit fails closed instead of double-applying."""
    arguments = {"path": "app.py", "old_text": "hello", "new_text": "HELLO"}
    edit_file(tree, arguments)

    with pytest.raises(ToolInputError) as error:
        edit_file(tree, arguments)
    assert error.value.reason == "edit_no_match"


def test_a_no_op_edit_is_refused(tree):
    """`old_text == new_text` writes the file back unchanged and spends a
    round. OpenCode refuses it for the same reason; there is nothing the
    replacement could achieve."""
    with pytest.raises(ToolInputError) as error:
        edit_file(tree, {"path": "app.py", "old_text": "hello", "new_text": "hello"})

    assert error.value.reason == "edit_no_change"
    assert (tree / "app.py").read_text() == MODULE


# ---------------------------------------------------------------------------
# Shadow measurement: what a relaxed matcher *would* have done
# ---------------------------------------------------------------------------


def test_diagnostics_name_the_tier_that_would_have_rescued_a_miss():
    """The measurement this exists for. A model that flattens indentation is
    the commonest edit failure, and the question is how often it happens *here*
    rather than in someone else's harness with a bigger model."""
    text = "def f():\n    if x:\n        return 1\n"
    flattened = "if x:\n    return 1"

    report = match_diagnostics(text, flattened, 1)

    assert report["exact"] == 0
    assert report["indentation_flexible"] == 1
    assert report["rescued_by"] == "indentation_flexible"


def test_diagnostics_report_no_rescue_when_the_model_is_simply_wrong():
    """Case B: the quoted tokens differ from the file. No layout relaxation
    should claim this, because the model's `new_text` was written against code
    that does not exist."""
    text = "def f():\n    return DEFAULT_PROTECTED_GLOBS\n"
    wrong = "def f():\n    return DEFAULTS"

    report = match_diagnostics(text, wrong, 1)

    assert report["exact"] == 0
    assert report["indentation_flexible"] == 0
    assert report["line_trimmed"] == 0
    assert report["rescued_by"] is None


def test_diagnostics_report_no_rescue_for_an_ambiguous_quote():
    """Relaxation only ever adds matches, so it can never disambiguate. Worth
    measuring separately: an ambiguity rate is a prompt problem, a miss rate is
    a matching problem, and the fixes are different."""
    text = "def a():\n    return None\n\ndef b():\n    return None\n"

    report = match_diagnostics(text, "    return None", 1)

    assert report["exact"] == 2
    assert report["rescued_by"] is None


def test_diagnostics_carry_no_quoted_text():
    """The payload is durable and `old_text` is drawn from a source file, so it
    can carry a credential. Derived facts only — the same rule as
    `events` recording a secret's pattern name and never its value."""
    secret = 'AWS_SECRET_ACCESS_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"'
    report = match_diagnostics(f"config = 1\n{secret}\n", secret, 1)

    flattened = repr(report)
    assert "wJalrXUtnFEMI" not in flattened
    assert "AWS_SECRET" not in flattened
    assert all(isinstance(value, int | str | type(None)) for value in report.values())


def test_apply_edit_is_the_single_computation(tree):
    """The handler must not compute the result differently from the prepare
    step that hashed it. Same input, same bytes."""
    text = (tree / "app.py").read_text()
    expected = apply_edit(text, "hello", "HELLO", 1)

    edit_file(tree, {"path": "app.py", "old_text": "hello", "new_text": "HELLO"})
    assert (tree / "app.py").read_text() == expected
