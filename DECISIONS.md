# Decisions

## M1

The pre-existing `src/` tree implements an older architecture, includes features beyond the
current stop lines, and contains uncommitted user work. It is retained unchanged to avoid
destroying user changes, excluded from Ruff, and not imported by the new `harness/` package.
The normative implementation follows `BUILD_SPEC.md` alongside it. No dependency deviation was
made; project metadata now contains only the allowlisted runtime and development dependencies.

