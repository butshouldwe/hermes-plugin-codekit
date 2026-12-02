"""The prompt section names real codekit helpers, and register() adds only it.

``test_every_named_helper_exists`` imports the hermes-codekit revision pinned in
CI and resolves every import line, method and keyword the section names, so a
renamed helper fails here instead of misleading an agent.
"""
from __future__ import annotations

import importlib
import importlib.util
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

    def __getattr__(self, name):  # any other registration is a test failure
        raise AssertionError(f"register() called ctx.{name}")


def test_register_adds_exactly_one_section():
    ctx = _Ctx()
    plugin.register(ctx)
    assert len(ctx.sections) == 1
    sid, content, position, max_chars = ctx.sections[0]
    assert sid == "codekit" and position == "after_memory"
    assert content == plugin.SECTION and len(content) <= max_chars <= 4000


def test_section_is_short():
    # Every new session pays for this text: about 260 tokens today. Raising the
    # cap is a deliberate change, reviewed with the text that needs it.
    assert len(plugin.SECTION) <= 1100


def test_section_adds_no_heading_of_its_own():
    # Hermes frames each section under "## Plugin Context: codekit".
    assert not plugin.SECTION.lstrip().startswith("#")


def test_section_tells_the_agent_what_to_do_without_codekit():
    assert "ImportError" in plugin.SECTION and "by hand" in plugin.SECTION


def test_every_named_helper_exists():
    imports = re.findall(r"from (codekit[\w.]*) import ([\w, ]+)", plugin.SECTION)
    assert len(imports) == 5
    names = {}
    for module, members in imports:
        mod = importlib.import_module(module)
        for name in (m.strip() for m in members.split(",")):
            names[name] = getattr(mod, name)  # AttributeError fails the test
    errors = importlib.import_module("codekit.errors")
    named = set(re.findall(r"`([A-Z][A-Za-z]+)`", plugin.SECTION)) - {"ImportError"}
    assert named == {"YamlSubsetError", "AnchorError", "EditError"}
    for exc in named:
        assert issubclass(getattr(errors, exc), errors.CodekitError), exc
    git = names["Git"]
    for method in re.findall(r"\.(\w+)\(", plugin.SECTION.split("codekit.git import Git")[1].split("\n")[0]):
        assert callable(getattr(git, method)), method
    # Keyword arguments shown in the section must exist on the real callables.
    for shown, func in (("run(cmd, ", names["run"]), ("Board().tasks(", names["Board"].tasks)):
        call = plugin.SECTION.split(shown, 1)[1].split(")", 1)[0]
        keywords = re.findall(r"(\w+)=", call)
        assert keywords, shown
        assert set(keywords) <= set(inspect.signature(func).parameters), (shown, keywords)
    fields = set(importlib.import_module("codekit.run").RunResult.__dataclass_fields__)
    assert {"returncode", "output", "stderr", "timed_out"} <= fields
    assert hasattr(names["parse_frontmatter"]("---\na: 1\n---\n"), "meta")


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


def test_manifest_declares_no_capabilities():
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert manifest["name"] == "codekit"
    assert not any(k.startswith("provides_") for k in manifest)
    assert "requires_env" not in manifest and "config_schema" not in manifest
