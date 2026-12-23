"""The prompt section and optional hints name real codekit helpers.

``test_every_named_helper_exists`` imports the hermes-codekit revision pinned in
CI and resolves every import line, method and keyword the section names, so a
renamed helper fails here instead of misleading an agent.
"""
from __future__ import annotations

import importlib
import importlib.util
import ast
import dataclasses
import inspect
import pathlib
import re

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load_plugin():
    spec = importlib.util.spec_from_file_location("codekit_plugin", ROOT / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


plugin = _load_plugin()


class _Ctx:
    def __init__(self):
        self.sections = []

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        self.sections.append((id, content, position, max_chars))

    register_middleware = None  # older plugin contexts lack this API

    def __getattr__(self, name):  # any other registration is a test failure
        raise AssertionError(f"register() called ctx.{name}")


class HintContext(_Ctx):
    def __init__(self, **settings):
        super().__init__()
        self.settings = settings
        self.middleware = {}

    def get_config(self, key, default):
        return self.settings.get(key, default)

    def register_middleware(self, kind, callback):
        assert kind not in self.middleware
        self.middleware[kind] = callback


def test_register_adds_exactly_one_section():
    ctx = _Ctx()
    plugin.register(ctx)
    assert len(ctx.sections) == 1
    sid, content, position, max_chars = ctx.sections[0]
    assert sid == "codekit" and position == "after_memory"
    assert content == plugin.SECTION and len(content) <= max_chars <= 4000


def test_section_is_short():
    # Every new session pays for this text: about 380 tokens today. Raising the
    # cap is a deliberate change, reviewed with the text that needs it.
    assert len(plugin.SECTION) <= 1550


def test_section_adds_no_heading_of_its_own():
    # Hermes frames each section under "## Plugin Context: codekit".
    assert not plugin.SECTION.lstrip().startswith("#")


def test_section_tells_the_agent_what_to_do_without_codekit():
    assert "ImportError" in plugin.SECTION and "by hand" in plugin.SECTION


def _imported_names():
    imports = re.findall(r"from (codekit[\w.]*) import ([\w, ]+)", plugin.SECTION)
    assert len(imports) == 6
    names = {}
    for module, members in imports:
        mod = importlib.import_module(module)
        for name in (m.strip() for m in members.split(",")):
            names[name] = getattr(mod, name)  # AttributeError fails the test
    return names


def test_every_named_error_exists():
    errors = importlib.import_module("codekit.errors")
    shown = set(re.findall(r"`([A-Z][A-Za-z]+)`", plugin.SECTION))
    # Built-in errors the agent must also expect: a missing library, and file-system failures
    # replace_once does not wrap.
    assert {"ImportError", "OSError"} <= shown
    named = shown - {"ImportError", "OSError"}
    assert named == {"YamlSubsetError", "JsonError", "AnchorError", "EditError", "ToolError", "CodekitError"}
    for exc in named:
        assert issubclass(getattr(errors, exc), errors.CodekitError), exc


# --- every call and attribute the section shows must bind to the real API ----------------

_UNKNOWN = object()  # a placeholder argument such as `path` or `repo`


def _type_of(func):
    """What calling ``func`` returns: the class itself, or the annotated return type."""
    if inspect.isclass(func):
        return func
    # Only the return annotation: others name TYPE_CHECKING-only imports.
    hint = inspect.signature(func).return_annotation
    if isinstance(hint, str):
        hint = eval(hint, func.__globals__)  # noqa: S307 - the pinned library's own annotation
    return hint if inspect.isclass(hint) else None  # e.g. tuple[int, int]: nothing to chain on


def _check(node, names, checked):
    """Resolve ``node`` against the real API; return the class its value has, or None."""
    if isinstance(node, ast.Name):
        return names.get(node.id, _UNKNOWN)
    if isinstance(node, ast.Attribute):
        owner = _check(node.value, names, checked)
        assert owner is not _UNKNOWN and owner is not None, ast.unparse(node)
        fields = getattr(owner, "__dataclass_fields__", {})
        assert node.attr in fields or hasattr(owner, node.attr), ast.unparse(node)
        checked.append(ast.unparse(node))
        member = getattr(owner, node.attr, None)
        return member if callable(member) else None
    if isinstance(node, ast.Call):
        func = _check(node.func, names, checked)
        assert func is not _UNKNOWN and callable(func), ast.unparse(node)
        args = [_UNKNOWN] * len(node.args)
        kwargs = {k.arg: _UNKNOWN for k in node.keywords}
        if dataclasses.is_dataclass(func) and node.args and all(
            isinstance(a, ast.Name) and a.id not in names for a in node.args
        ):
            # `RunResult(returncode, output, ...)` lists fields; it is not a constructor call.
            fields = set(func.__dataclass_fields__)
            listed = {a.id for a in node.args}
            assert listed <= fields, (ast.unparse(node), listed - fields)
        else:
            bound = [object()] + args if isinstance(node.func, ast.Attribute) and not inspect.isclass(func) else args
            inspect.signature(func).bind(*bound, **kwargs)  # TypeError fails the test
        checked.append(ast.unparse(node))
        return _type_of(func)
    return None  # literals: strings, lists, None


def test_every_shown_call_binds_to_the_real_api():
    names = _imported_names()
    names["RunResult"] = importlib.import_module("codekit.run").RunResult
    checked = []
    for line in plugin.SECTION.splitlines():
        owner = re.search(r"`(\w+\([^()`]*\))", line)  # the line's leading call, e.g. Git(repo)
        for snippet in re.findall(r"`([^`]+)`", line):
            if snippet.startswith("."):  # `.status()` continues the line's first call
                snippet = owner.group(1) + snippet
            tree = ast.parse(snippet)  # every snippet is code; prose in backticks fails here
            compile(tree, "<SECTION>", "exec")  # also rejects what ast.parse lets through
            for stmt in tree.body:
                if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                    continue  # resolved by _imported_names
                assert isinstance(stmt, (ast.Expr, ast.Assign)), snippet
                _check(stmt.value, names, checked)
            # Each call and attribute in the snippet, nested ones included, must be checked,
            # also inside arguments, which _check does not descend into on its own.
            for node in ast.walk(tree):
                if isinstance(node, (ast.Call, ast.Attribute)):
                    if ast.unparse(node) not in checked:
                        _check(node, names, checked)
                    assert ast.unparse(node) in checked, (snippet, ast.unparse(node))
    # One per shown call or attribute; a parse change that skips snippets fails here.
    assert len(checked) >= 20, checked
    # `run` is said to return RunResult.
    assert _type_of(names["run"]) is names["RunResult"]


def test_frontmatter_attribute_shown_is_the_dict():
    from codekit.data import parse_frontmatter

    attr = re.search(r"parse_frontmatter\(text\)\.(\w+)` is the dict", plugin.SECTION).group(1)
    assert getattr(parse_frontmatter("---\na: 1\n---\nbody\n"), attr) == {"a": 1}


def test_helpers_behave_as_the_section_says(tmp_path):
    from codekit.data import load_yaml
    from codekit.edit import replace_once
    from codekit.errors import AnchorError, YamlSubsetError

    assert load_yaml("a: [1, 2]\n") == {"a": [1, 2]}
    with pytest.raises(YamlSubsetError):
        load_yaml("a: !!python/object x\n")
    p = tmp_path / "f.txt"
    p.write_text("one two two\n")
    with pytest.raises(AnchorError):
        replace_once(str(p), [("one", "1"), ("two", "2")])  # second anchor occurs twice
    assert p.read_text() == "one two two\n"  # nothing applied


def test_json_helpers_behave_as_the_section_says():
    import json

    from codekit.data import loads_json, loads_json_stream
    from codekit.errors import JsonError
    from codekit.run import RunResult

    assert loads_json('{"a": "x\ty"}') == {"a": "x\ty"}  # a raw tab inside a string
    for text, cause in (("", "empty"), ("warning: x\n{}", "does not start with JSON"), ("{}\n{}", "second")):
        with pytest.raises(JsonError, match=cause) as info:
            loads_json(text)
        assert isinstance(info.value, json.JSONDecodeError)
    assert loads_json_stream('{"a": 1}\n{"a": 2}\n') == [{"a": 1}, {"a": 2}]
    done = RunResult(command="x", returncode=0, output='{"ok": true}', stderr=None, backend="local")
    assert done.json() == {"ok": True}


def test_manifest_declares_exact_capabilities():
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert manifest["name"] == "codekit"
    assert manifest["version"] == "0.3.0"
    assert {k: v for k, v in manifest.items() if k.startswith("provides_")} == {
        "provides_middleware": ["tool_execution"],
    }
    assert "requires_env" not in manifest
    assert {k: v["default"] for k, v in manifest["config_schema"].items()} == plugin.DEFAULTS


def test_every_hint_import_and_call_binds_to_the_real_api():
    assert set(plugin._HINTS) == {"yaml", "json", "edit"}
    imported = set()
    checked = []
    for hint in plugin._HINTS.values():
        names = {}
        for snippet in re.findall(r"`([^`]+)`", hint):
            for stmt in ast.parse(snippet).body:
                if isinstance(stmt, (ast.ImportFrom, ast.Import)):
                    for member in stmt.names:
                        if isinstance(stmt, ast.ImportFrom):
                            obj = getattr(importlib.import_module(stmt.module), member.name)
                        else:
                            obj = importlib.import_module(member.name)
                        names[member.name] = obj
                        imported.add(member.name)
                elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                    _check(stmt.value, names, checked)
                else:
                    assert isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Name)
                    assert issubclass(getattr(importlib.import_module("codekit.errors"), stmt.value.id), Exception)
    assert imported == {"codekit", "load_yaml", "parse_frontmatter", "run", "replace_once"}
    assert set(checked) == {"run(cmd)", "run(cmd).json", "run(cmd).json()", "replace_once(path, [(old, new)])"}
