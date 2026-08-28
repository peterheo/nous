"""`apply_patch` — parser and handler, Phase 13 §6.3.

Strict matching only: an update hunk's context-and-removed block reuses
`edit_file`'s exact-substring match (`harness.tools.code.apply_edit`), so a
mismatch fails the same way `edit_file`'s does. What is specific to this
module is the marker-line parser and multi-file atomicity — both covered here;
`edit_file`'s own match semantics stay covered by `test_edit_file.py`.
"""

from __future__ import annotations

import pytest

from harness.tools.patch import apply_patch
from harness.tools.registry import ToolInputError


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "app.py").write_text("print('hi')\nprint('bye')\n")
    return tmp_path


def test_a_single_hunk_update_applies(tree):
    patch_text = (
        "*** Begin Patch\n"
        "*** Update File: app.py\n"
        "@@\n"
        "-print('hi')\n"
        "+print('HELLO')\n"
        "*** End Patch"
    )

    result = apply_patch(tree, {"patch_text": patch_text})

    assert result == {
        "files_changed": 1,
        "additions": 1,
        "removals": 1,
        "details": [{"path": "app.py", "action": "update"}],
    }
    assert (tree / "app.py").read_text() == "print('HELLO')\nprint('bye')\n"


def test_add_file_creates_a_new_file(tree):
    patch_text = "*** Begin Patch\n*** Add File: new.py\n+print('new')\n*** End Patch"

    result = apply_patch(tree, {"patch_text": patch_text})

    assert result["details"] == [{"path": "new.py", "action": "add"}]
    assert result["additions"] == 1
    assert (tree / "new.py").read_text() == "print('new')\n"


def test_delete_file_removes_it(tree):
    patch_text = "*** Begin Patch\n*** Delete File: app.py\n*** End Patch"

    result = apply_patch(tree, {"patch_text": patch_text})

    assert result["details"] == [{"path": "app.py", "action": "delete"}]
    assert result["removals"] == 2, "app.py had two lines when deleted"
    assert not (tree / "app.py").exists()


def test_a_multi_file_patch_applies_every_action(tree):
    patch_text = (
        "*** Begin Patch\n"
        "*** Update File: app.py\n"
        "@@\n"
        "-print('hi')\n"
        "+print('HELLO')\n"
        "*** Add File: new.py\n"
        "+added\n"
        "*** End Patch"
    )

    result = apply_patch(tree, {"patch_text": patch_text})

    assert result["files_changed"] == 2
    assert (tree / "app.py").read_text().startswith("print('HELLO')")
    assert (tree / "new.py").read_text() == "added\n"


def test_the_same_path_twice_in_one_patch_is_rejected(tree):
    patch_text = (
        "*** Begin Patch\n"
        "*** Update File: app.py\n"
        "@@\n"
        "-print('hi')\n"
        "+print('HELLO')\n"
        "*** Update File: app.py\n"
        "@@\n"
        "-print('bye')\n"
        "+print('later')\n"
        "*** End Patch"
    )

    with pytest.raises(ToolInputError) as error:
        apply_patch(tree, {"patch_text": patch_text})

    assert error.value.reason == "duplicate_path_in_patch"


def test_a_context_mismatch_is_refused_and_the_whole_patch_mutates_nothing(tree):
    """Atomicity: a failing hunk on the *second* file must not leave the
    *first* file's already-computed update written to disk."""
    (tree / "other.py").write_text("x = 1\n")
    patch_text = (
        "*** Begin Patch\n"
        "*** Update File: app.py\n"
        "@@\n"
        "-print('hi')\n"
        "+print('HELLO')\n"
        "*** Update File: other.py\n"
        "@@\n"
        "-not present anywhere\n"
        "+irrelevant\n"
        "*** End Patch"
    )

    with pytest.raises(ToolInputError) as error:
        apply_patch(tree, {"patch_text": patch_text})

    assert error.value.reason == "edit_no_match"
    assert (tree / "app.py").read_text() == "print('hi')\nprint('bye')\n"
    assert (tree / "other.py").read_text() == "x = 1\n"


def test_an_ambiguous_hunk_match_is_refused(tree):
    (tree / "app.py").write_text("print('hi')\nprint('hi')\n")
    patch_text = (
        "*** Begin Patch\n"
        "*** Update File: app.py\n"
        "@@\n"
        "-print('hi')\n"
        "+print('HELLO')\n"
        "*** End Patch"
    )

    with pytest.raises(ToolInputError) as error:
        apply_patch(tree, {"patch_text": patch_text})

    assert error.value.reason == "edit_match_not_unique"


def test_missing_begin_marker_is_rejected(tree):
    patch_text = "*** Update File: app.py\n-print('hi')\n+print('bye')\n*** End Patch"

    with pytest.raises(ToolInputError) as error:
        apply_patch(tree, {"patch_text": patch_text})

    assert error.value.reason == "invalid_patch_format"


def test_missing_end_marker_is_rejected(tree):
    patch_text = "*** Begin Patch\n*** Update File: app.py\n-print('hi')\n+print('bye')\n"

    with pytest.raises(ToolInputError) as error:
        apply_patch(tree, {"patch_text": patch_text})

    assert error.value.reason == "invalid_patch_format"


def test_an_empty_patch_is_rejected(tree):
    patch_text = "*** Begin Patch\n*** End Patch"

    with pytest.raises(ToolInputError) as error:
        apply_patch(tree, {"patch_text": patch_text})

    assert error.value.reason == "empty_patch"


def test_updating_a_missing_file_is_named_as_such(tree):
    patch_text = "*** Begin Patch\n*** Update File: absent.py\n-a\n+b\n*** End Patch"

    with pytest.raises(ToolInputError) as error:
        apply_patch(tree, {"patch_text": patch_text})

    assert error.value.reason == "file_not_found"


def test_adding_a_file_that_already_exists_is_refused(tree):
    patch_text = "*** Begin Patch\n*** Add File: app.py\n+overwrite\n*** End Patch"

    with pytest.raises(ToolInputError) as error:
        apply_patch(tree, {"patch_text": patch_text})

    assert error.value.reason == "file_already_exists"
