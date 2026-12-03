"""codekit: point agents at hermes-codekit inside execute_code cells.

The plugin adds one bounded section to each new session's system prompt. It
names the helpers an agent most often writes by hand in a cell, with the
import line for each. The helpers themselves live in the hermes-codekit
library, which must be installed in the cell's Python; the section tells the
agent to fall back to plain code when the import fails.

The section is static text: the plugin registers no tools and no hooks, runs
no commands and makes no network calls. Hermes freezes the section into the
session prompt when the session starts, so the prompt cache stays valid.
"""
from __future__ import annotations

from typing import Any

SECTION_ID = "codekit"

SECTION = """\
The `codekit` library may be installed in execute_code cells. Prefer it to hand-written code:
- `from codekit.data import load_yaml, parse_frontmatter`: YAML and frontmatter without PyYAML, which cells lack. `parse_frontmatter(text).meta` is the dict. Unsupported YAML raises `YamlSubsetError`.
- `from codekit.data import loads_json, loads_json_stream`: use for command output instead of plain json.loads. `loads_json(text)` takes one document, allows raw control characters, and raises `JsonError` (a JSONDecodeError) naming the cause: empty input, text before the JSON, a second document. `loads_json_stream(text)` reads JSON Lines; `run(cmd).json()` uses `loads_json`.
- `from codekit.edit import replace_once`: `replace_once(path, [(old, new), ...])`. Each anchor must occur exactly once, or it raises `AnchorError` and writes nothing. A detected concurrent change raises `EditError`, or `ToolError` when Hermes blocks the write; all three subclass `CodekitError`. File-system failures raise `OSError`.
- `from codekit.run import run`: `run(cmd, cwd=None, timeout=None)` returns `RunResult(returncode, output, stderr, timed_out)` and goes through the guarded `terminal` tool, one tool call each.
- `from codekit.git import Git`: `Git(repo).ahead_behind("origin/main")`, `.status()`, `.changed_files(base)`, `.show(rev, path)`.
- `from codekit.hermes.kanban import Board`: read-only kanban, `Board().tasks(status="ready")`.
If `import codekit` raises `ImportError`, it is not installed here: write the code by hand."""


def register(ctx: Any) -> None:
    ctx.register_system_prompt_section(SECTION_ID, SECTION, max_chars=len(SECTION))
