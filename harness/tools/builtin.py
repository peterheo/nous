"""Workspace-rooted, read-only builtin tool registration."""

from __future__ import annotations

from harness.tools import vcs
from harness.tools.compute import (
    _WEEKDAYS,
    add_duration,
    calculate,
    get_current_time,
    next_occurrence,
)
from harness.tools.files import file_info, grep_files, list_directory, read_file, search_files
from harness.tools.registry import ToolRegistry, ToolSpec


def build_registry(
    *,
    write_file_max_bytes: int | None = None,
    allowed_hosts: tuple[str, ...] = (),
    code_enabled: bool = False,
    command_timeout_s: int = 300,
    command_output_limit_bytes: int = 200_000,
) -> ToolRegistry:
    registry = ToolRegistry(allowed_hosts=set(allowed_hosts))
    registry.register(
        ToolSpec(
            tool_id="add_duration",
            description=(
                "Add a relative duration to a timezone-aware RFC3339/ISO 8601 timestamp, such as "
                "3 minutes to the iso8601 value in the CURRENT INSTANT block, or to the output of "
                "get_current_time where that tool is offered. Use this instead of calculate for "
                "duration arithmetic; to reach a specific wall-clock time or weekday, use "
                "next_occurrence instead. The result is returned at receipt path output.iso8601 "
                "and its weekday name at output.weekday."
            ),
            input_schema={
                "type": "object",
                "required": ["timestamp", "amount", "unit"],
                "additionalProperties": False,
                "properties": {
                    "timestamp": {
                        "type": "string",
                        "maxLength": 128,
                        "description": "Timezone-aware RFC3339/ISO 8601 timestamp.",
                    },
                    "amount": {
                        "type": "integer",
                        "description": "Signed whole-number duration, bounded to 365 days.",
                    },
                    "unit": {
                        "type": "string",
                        "enum": ["seconds", "minutes", "hours", "days"],
                    },
                },
            },
            handler=add_duration,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="calculate",
            description=(
                "Evaluate numeric-only arithmetic using numbers, parentheses, +, -, *, /, //, %, "
                "and **. Never use this for dates, times, timestamps, or durations; use "
                "add_duration instead. The numeric answer is returned at receipt path "
                "output.result."
            ),
            input_schema={
                "type": "object",
                "required": ["expression"],
                "additionalProperties": False,
                "properties": {"expression": {"type": "string", "maxLength": 256}},
            },
            handler=calculate,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="file_info",
            description="Inspect the type, size, and modification time of a workspace path.",
            input_schema={
                "type": "object",
                "required": ["path"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"}
                },
            },
            handler=file_info,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="get_current_time",
            description=(
                "Get the current host-local time or UTC time; the timezone-aware timestamp is "
                "returned at receipt path output.iso8601, its IANA timezone at output.timezone, "
                "its date at output.date, and its weekday name at output.weekday."
            ),
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {"zone": {"type": "string", "enum": ["local", "UTC"]}},
            },
            handler=get_current_time,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="list_directory",
            description=(
                "List immediate files and subdirectories inside a workspace directory. "
                "sort='name' (default) lists alphabetically; sort='modified' lists files "
                "changed in the last 24 hours first, newest to oldest, then everything older "
                "alphabetically, and adds output.entries[].modified_at."
            ),
            input_schema={
                "type": "object",
                "required": ["path"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"},
                    "sort": {"type": "string", "enum": ["name", "modified"]},
                },
            },
            handler=list_directory,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="next_occurrence",
            description=(
                "Resolve the first instant strictly after a timezone-aware timestamp that lands "
                "on a 24-hour wall-clock time, optionally on a named weekday. Use this for "
                "requests like 'next Friday at 2pm' or 'tomorrow at 09:00' instead of chaining "
                "add_duration offsets. The resolved timestamp is returned at receipt path "
                "output.iso8601 and its weekday name at output.weekday."
            ),
            input_schema={
                "type": "object",
                "required": ["timestamp", "time"],
                "additionalProperties": False,
                "properties": {
                    "timestamp": {
                        "type": "string",
                        "maxLength": 128,
                        "description": (
                            "Timezone-aware RFC3339/ISO 8601 timestamp to search after: the "
                            "iso8601 value in the CURRENT INSTANT block, or the output of "
                            "get_current_time where that tool is offered."
                        ),
                    },
                    "time": {
                        "type": "string",
                        "maxLength": 8,
                        "description": "Target 24-hour wall-clock time, HH:MM or HH:MM:SS.",
                    },
                    "weekday": {"type": "string", "enum": list(_WEEKDAYS)},
                    "timezone": {
                        "type": "string",
                        "maxLength": 128,
                        "description": (
                            "IANA timezone, normally the timezone named in the CURRENT TIME block "
                            "or output.timezone from get_current_time. Pass it so dates crossing "
                            "daylight-saving transitions retain wall time."
                        ),
                    },
                },
            },
            handler=next_occurrence,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="read_file",
            description=(
                "Read a UTF-8 text file inside the configured workspace. Returns the text at "
                "receipt path output.content, the file's length at output.total_lines, and the "
                "window actually read at output.start_line and output.line_count. Pass start_line "
                "and max_lines to read one window of a large file; when more remains, "
                "output.next_start_line gives the start_line to pass next. Use search_files to "
                "find a path first — a guessed path fails with invalid_input:file_not_found."
            ),
            input_schema={
                "type": "object",
                "required": ["path"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"},
                    "start_line": {
                        "type": "integer",
                        "description": "First line to read, 1-based. Defaults to the file start.",
                    },
                    "max_lines": {
                        "type": "integer",
                        "description": "How many lines to return. Defaults to the whole file.",
                    },
                },
            },
            handler=read_file,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="search_files",
            description=(
                "Find files in the configured workspace, by name or by content. With glob alone, "
                "returns the matching paths at receipt path output.paths — this is how to locate "
                "a file whose contents you do not know. With pattern, returns the matching lines "
                "at output.matches, each carrying path, line, and text; pattern is matched as "
                "plain case-sensitive text, not a regular expression. output.truncated marks a "
                "result cut short by the walk limits."
            ),
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "pattern": {
                        "type": "string",
                        "maxLength": 4096,
                        "description": "Literal text to find in file contents. Omit to search by "
                        "name alone.",
                    },
                    "glob": {
                        "type": "string",
                        "maxLength": 4096,
                        "format": "workspace_glob",
                        "description": "Filename or path pattern, such as *.toml or src/*.py.",
                    },
                },
            },
            handler=search_files,
            parallel_safe=True,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="grep_files",
            description=(
                "Search workspace file contents with a Python regular expression pattern "
                "(search_files' pattern is literal text, not a regex). Matching lines are "
                "returned at receipt path output.matches, each carrying path, line, and text; "
                "output.files_matched counts the distinct files that matched, and "
                "output.truncated marks a result cut short by the scan limits. .git, "
                "__pycache__, node_modules, and .venv are not searched. To find a file by name "
                "rather than by content, use search_files with glob alone."
            ),
            input_schema={
                "type": "object",
                "required": ["pattern"],
                "additionalProperties": False,
                "properties": {
                    "pattern": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 512,
                        "description": "A Python regular expression to match against each line.",
                    },
                    "glob": {
                        "type": "string",
                        "maxLength": 4096,
                        "format": "workspace_glob",
                        "description": "Filename or path filter, such as *.py.",
                    },
                    "path": {
                        "type": "string",
                        "maxLength": 4096,
                        "format": "workspace_path",
                        "description": "Subtree to search. Defaults to the whole workspace.",
                    },
                    "ignore_case": {
                        "type": "boolean",
                        "description": "Match case-insensitively. Defaults to false.",
                    },
                    "max_matches": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 200,
                        "description": "Ceiling on returned matches. Defaults to 50.",
                    },
                    "context_lines": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 5,
                        "description": "Lines of context to include either side of each match.",
                    },
                },
            },
            handler=grep_files,
            timeout_s=10.0,
            parallel_safe=True,
        )
    )
    if write_file_max_bytes is not None:
        from harness.tools.write import register_write_file

        register_write_file(registry, max_bytes=write_file_max_bytes)
        # Phase 13 §4: with `[code].enabled = false` the tool is not registered
        # at all, so a task cannot reach it however its plan is written. The
        # switch gates the capability, not merely the offer.
        if code_enabled:
            from harness.tools.code import register_edit_file
            from harness.tools.patch import register_apply_patch
            from harness.tools.sandbox import register_run_command

            register_edit_file(registry, max_bytes=write_file_max_bytes)
            register_apply_patch(registry)
            # Registers only if a sandbox can actually be created here (§6.4.3).
            # A missing or refused `bwrap` leaves the tool absent rather than
            # degraded: there is no second execution path to fall back to.
            register_run_command(
                registry,
                timeout_s=command_timeout_s,
                output_limit_bytes=command_output_limit_bytes,
            )
            # Absent git means an absent tool, never a degraded one — the same
            # shape as `register_run_command`'s `sandbox.available()` gate.
            if vcs.available():
                from harness.tools.project_diff import register_project_diff

                register_project_diff(registry)
    return registry
