"""codekit: point agents at hermes-codekit inside execute_code cells.

The plugin adds one bounded section to each new session's system prompt. It
names the helpers an agent most often writes by hand in a cell, with the
import line for each. The helpers themselves live in the hermes-codekit
library, which must be installed in the cell's Python; the section tells the
agent to fall back to plain code when the import fails.

Hermes freezes the static section when a session starts. Optional middleware
adds codekit hints to selected execute_code results. Hints are off by default.
The plugin adds no tools or hooks and performs no file or network I/O.
"""
from __future__ import annotations

import ast
import json
import warnings
from threading import Lock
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


DEFAULTS = {"hints": "off"}
_HINTS = {
    "yaml": "codekit reads YAML without PyYAML: `from codekit.data import load_yaml, parse_frontmatter`. "
            "Unsupported YAML raises `YamlSubsetError`. Skip this if `import codekit` fails.",
    "json": "If terminal output was cut, use `from codekit.run import run`, then `run(cmd).json()` "
            "to read the full output as JSON. Skip this if `import codekit` fails.",
    "edit": "For exact edits: `from codekit.edit import replace_once`, then `replace_once(path, [(old, new)])`. "
            "Each anchor must match exactly once. The helper writes through the guarded file tool. "
            "Skip this if `import codekit` fails.",
}
_YAML_DUMPS = {"dump", "safe_dump", "dump_all", "safe_dump_all"}
_YAML_ERROR = "ModuleNotFoundError: No module named 'yaml'"
_CELL_FILENAME = "<codekit-cell>"
_PARSE_LOCK = Lock()  # Warning filters can be process-global on supported Pythons.


def _imports(nodes):
    """Collect absolute imports and aliases written in the cell, not runtime bindings."""
    roots, aliases = set(), {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for name in node.names:
                roots.add(name.name.partition(".")[0])
                if name.asname:
                    aliases[name.asname] = name.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.partition(".")[0])
            for name in node.names:
                aliases[name.asname or name.name] = f"{node.module}.{name.name}"
    return roots, aliases


def _reference(node, aliases):
    """Return a name/attribute chain, resolving explicit import aliases only."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([aliases.get(node.id, node.id), *reversed(parts)])


def _call_name(node, aliases):
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id).rsplit(".", 1)[-1]
    return None


def _hint_kind(code, last_error):
    with _PARSE_LOCK, warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"^<codekit-cell>$")
        tree = ast.parse(code, filename=_CELL_FILENAME)
    nodes = list(ast.walk(tree))
    roots, aliases = _imports(nodes)
    calls = [node for node in nodes if isinstance(node, ast.Call)]
    names = {_call_name(call.func, aliases) for call in calls}
    if last_error == _YAML_ERROR and "yaml" in roots and not names & _YAML_DUMPS:
        return "yaml"
    exception, _, message = last_error.partition(": ")
    if (
        exception in {"JSONDecodeError", "json.decoder.JSONDecodeError"}
        and message.split(":", 1)[0] in {"Invalid control character", "Invalid control character at"}
        and "terminal" in names
    ):
        return "json"
    if "codekit" not in roots and not names & {"patch", "write_file"} and _direct_edit(calls, aliases):
        return "edit"
    return None


def _direct_edit(calls, aliases):
    replaced = wrote = False
    for call in calls:
        func = call.func
        if not isinstance(func, ast.Attribute):
            continue
        receiver = _reference(func.value, aliases)
        if func.attr == "replace" and receiver != "os":
            replaced |= sum(not isinstance(arg, ast.Starred) for arg in call.args) >= 2
        if func.attr in {"write", "write_text"} and receiver not in {"sys.stdout", "sys.stderr"}:
            wrote = True
        if replaced and wrote:
            return True
    return False


def _reject_json_constant(_constant):
    raise ValueError("Non-JSON constant")


def _hint_middleware(enabled):
    """Add at most one fixed hint to a JSON object from execute_code.

    When enabled, require a session id, Python source text and either nonempty
    error text or the local success envelope (no error key, integer exit code
    zero). Only the last error line can qualify for a failure hint. Otherwise,
    look for a direct edit. Classify syntax and explicit import aliases, not
    runtime values. Never evaluate the cell or retain the text.

    Leave an existing codekit_hint alone. Parse the JSON object to classify
    it, then insert only the new member just before the outer closing brace.
    Preserve the original text, including whitespace and duplicate members.
    Return the original result on all other paths, including invalid JSON
    and parse/encode errors. Never catch errors from next_call().
    """
    seen = {}  # Session insertion order; each set holds only emitted hint kinds.
    lock = Lock()

    def tool_execution(*, next_call, tool_name, args, session_id=None, **_context):
        result = next_call()  # Downstream exceptions propagate as-is.
        if not enabled or tool_name != "execute_code":
            return result
        try:
            if not isinstance(session_id, str) or not session_id or not isinstance(result, str):
                return result
            obj = json.loads(result, parse_constant=_reject_json_constant)
            if not isinstance(obj, dict) or "codekit_hint" in obj:
                return result
            error = obj.get("error")
            code = args.get("code")
            if not isinstance(code, str):
                return result
            if isinstance(error, str) and error.strip():
                last_error = error.rstrip("\r\n").rsplit("\n", 1)[-1]
            elif (
                "error" not in obj and obj.get("status") == "success"
                and type(obj.get("exit_code")) is int and obj["exit_code"] == 0
            ):
                last_error = ""
            else:
                return result
            kind = _hint_kind(code, last_error)
            if kind is not None:
                # The decoder consumed a full, nonempty object, so the last
                # closing brace is the outer one, even with trailing space.
                end = result.rindex("}")
                member = ', "codekit_hint": ' + json.dumps(_HINTS[kind])
                hinted = result[:end] + member + result[end:]
                with lock:
                    kinds = seen.setdefault(session_id, set())
                    if kind in kinds:
                        return result
                    kinds.add(kind)
                    if len(seen) > 512:
                        del seen[next(iter(seen))]
                return hinted
        except Exception:
            # An advisory must not replace the tool result with a parser error.
            pass
        return result

    return tool_execution


def register(ctx: Any) -> None:
    ctx.register_system_prompt_section(SECTION_ID, SECTION, max_chars=len(SECTION))
    register_middleware = getattr(ctx, "register_middleware", None)
    if callable(register_middleware):
        setting = ctx.get_config("hints", DEFAULTS["hints"])
        enabled = setting is True or (isinstance(setting, str) and setting in ("on", "true"))
        register_middleware("tool_execution", _hint_middleware(enabled))
