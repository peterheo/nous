# Agent Arrow-Key Approval Selection

## Purpose

Make interactive approval gates selectable with arrow keys instead of requiring a number to be
entered into the conversation, without changing confirmation authority or non-interactive behavior.

## Implementation

- `Console.choose` renders a compact terminal menu, reads keypresses in cbreak mode, redraws the
  selection in place, and restores the prior terminal attributes in a `finally` block.
- Up/Down (plus J/K) move through the options and Enter accepts the highlighted option. Existing
  Y/N/C and single-digit shortcuts still work.
- The safe default is `No, keep it waiting`; a bare Enter therefore never approves an external
  action.
- Non-TTY output, redirected stdin, and injected line readers fall back to the prior numbered prompt.
  This preserves scripts and test harnesses while removing numbers from the normal interactive UX.
- Escape sequences are read from the terminal file descriptor rather than buffered text input so a
  complete arrow-key sequence is consumed reliably.

## Boundaries

No dependency, server endpoint, confirmation rule, disclosure content, or durable task behavior
changed. The menu only changes how the existing three confirmation outcomes are selected.
