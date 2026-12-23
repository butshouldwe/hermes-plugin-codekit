import json

import pytest

from test_plugin import HintContext, plugin


YAML_ERROR = "Traceback (most recent call last):\nModuleNotFoundError: No module named 'yaml'\n"
YAML_CELL = "from yaml import safe_load\nsafe_load('x: 1')"
JSON_CELL = "import json\njson.loads(terminal('demo')['output'])"
JSON_ERROR = "json.decoder.JSONDecodeError: Invalid control character at: line 1 column 4 (char 3)"


def middleware(**settings):
    ctx = HintContext(**settings)
    plugin.register(ctx)
    assert list(ctx.middleware) == ["tool_execution"]
    return ctx.middleware["tool_execution"]


def invoke(callback, result, code=YAML_CELL, *, session="s", tool="execute_code", args=None):
    calls = []

    def next_call():
        calls.append(None)
        return result

    out = callback(
        next_call=next_call, tool_name=tool,
        args={"code": code} if args is None else args, session_id=session,
    )
    assert calls == [None]
    return out


def added_hint(original, out):
    obj = json.loads(out)
    assert list(obj)[-1] == "codekit_hint"
    hint = obj.pop("codekit_hint")
    assert obj == json.loads(original)
    assert 0 < len(hint) <= 300
    return hint


@pytest.mark.parametrize("setting", [True, "on", "true"])
def test_yaml_failure_names_import(setting):
    original = json.dumps({"error": YAML_ERROR, "hint": "Hermes hint", "output": ""})
    assert "from codekit.data import load_yaml, parse_frontmatter" in added_hint(
        original, invoke(middleware(hints=setting), original)
    )


@pytest.mark.parametrize("settings", [{}, {"hints": "off"}, {"hints": False}, {"hints": "yes"}, {"hints": 1}])
def test_off_preserves_result_identity(settings):
    original = json.dumps({"error": YAML_ERROR})
    assert invoke(middleware(**settings), original) is original


@pytest.mark.parametrize("code,result", [
    ("import yaml\nyaml.safe_dump({})", {"error": YAML_ERROR}),
    ("from yaml import dump_all as emit\nemit([])", {"error": YAML_ERROR}),
    ("import a_library_that_imports_yaml", {"error": YAML_ERROR}),
    (YAML_CELL, {"error": "", "output": YAML_ERROR}),
    (YAML_CELL, {"error": YAML_ERROR + "ValueError: unrelated"}),
])
def test_yaml_requires_a_direct_read_and_the_final_exception(code, result):
    original = json.dumps(result)
    assert invoke(middleware(hints=True), original, code) is original


def test_cut_json_names_the_full_output_helper():
    original = json.dumps({"error": "traceback\r\n" + JSON_ERROR + "\r\n", "hint": {"keep": True}})
    hint = added_hint(original, invoke(middleware(hints=True), original, JSON_CELL))
    assert "from codekit.run import run" in hint and "run(cmd).json()" in hint
    assert "loads_json" not in hint


@pytest.mark.parametrize("code,error", [
    ("json.loads(text)  # terminal('demo')", JSON_ERROR),
    ('json.loads("terminal(demo)")', JSON_ERROR),
    (JSON_CELL, "ValueError: " + JSON_ERROR),
    (JSON_CELL, "JSONDecodeError: Invalid control characteristically named field"),
    (JSON_CELL, "JSONDecodeError: Expecting value"),
])
def test_cut_json_requires_a_terminal_call_and_matching_exception(code, error):
    result = json.dumps({"error": error})
    assert invoke(middleware(hints=True), result, code) is result


EDIT_CELL = "p.write_text(p.read_text().replace('old', 'new'))"
SUCCESS = {"status": "success", "exit_code": 0, "output": ""}


@pytest.mark.parametrize("code,payload", [
    pytest.param(YAML_CELL, {"error": YAML_ERROR}, id="yaml"),
    pytest.param(JSON_CELL, {"error": JSON_ERROR}, id="json"),
    pytest.param(EDIT_CELL, {"status": "success", "exit_code": 0}, id="edit"),
])
def test_hint_is_only_an_insertion(code, payload):
    before = (
        ' \n{ "output": "first }", "hint": "Hermes hint", '
        '"output": "café ✓ → naïve 🐍 \\ud800 }", '
        + json.dumps(payload)[1:-1] + " \n"
    )
    after = "} \t\r\n "
    original = before + after
    out = invoke(middleware(hints=True), original, code)
    hint = added_hint(original, out)
    assert out == before + ', "codekit_hint": ' + json.dumps(hint) + after


@pytest.mark.parametrize("payload", [SUCCESS, {"error": "ValueError: something"}])
def test_direct_edit_hint_on_success_or_failure(payload):
    original = json.dumps(payload)
    assert "replace_once(path, [(old, new)])" in added_hint(
        original, invoke(middleware(hints=True), original, EDIT_CELL)
    )


@pytest.mark.parametrize("code", [
    "import codekit\n" + EDIT_CELL,
    "from codekit.edit import replace_once\n" + EDIT_CELL,
    "patch('something')\n" + EDIT_CELL,
    "write_file('something')\n" + EDIT_CELL,
    "os.replace(a, b)\np.write_text(text)",
    "import os as operating\noperating.replace(a, b)\np.write_text(text)",
    "p.replace(target)\np.write_text(text)",
    "sys.stdout.write(text.replace(a, b))",
    "sys.stderr.write(text.replace(a, b))",
    "from sys import stdout as out\nout.write(text.replace(a, b))",
    "p.write_text(text.replace(*maybe_empty))",
    "text.replace(a, b)\n# p.write_text(text)",
    "p.write_text('text.replace(a, b)')",
])
def test_not_every_replace_or_write_is_a_direct_edit(code):
    result = json.dumps(SUCCESS)
    assert invoke(middleware(hints=True), result, code) is result


def test_failure_hint_wins_over_direct_edit():
    result = json.dumps({"error": YAML_ERROR})
    out = invoke(middleware(hints=True), result, YAML_CELL + "\n" + EDIT_CELL)
    assert "from codekit.data import" in added_hint(result, out)


@pytest.mark.parametrize("result", [
    object(), "not JSON", "[]", "", "{}", '{"status":"interrupted","exit_code":0}',
    '{"status":"success"}', '{"status":"success","exit_code":true}',
    '{"status":"success","exit_code":false}', '{"status":"success","exit_code":1}',
    '{"status":"success","exit_code":0.0}', '{"status":"success","exit_code":"0"}',
    '{"error":4}', '{"error":" "}', '{"error":"X","codekit_hint":"existing"}',
])
def test_nonqualifying_result_returns_the_same_object(result):
    assert invoke(middleware(hints=True), result, EDIT_CELL) is result


@pytest.mark.parametrize("setting", [{}, {"hints": "off"}, {"hints": False}, {"hints": "unknown"}])
@pytest.mark.parametrize("code,payload", [
    ("print('ok')", SUCCESS), ("raise ValueError", {"error": "ValueError"}),
    (YAML_CELL, {"error": YAML_ERROR}), (JSON_CELL, {"error": JSON_ERROR}),
    (EDIT_CELL, SUCCESS),
])
def test_hints_off_returns_same_object_for_every_kind(setting, code, payload):
    result = json.dumps(payload)
    assert invoke(middleware(**setting), result, code) is result


def test_other_tool_returns_same_object():
    result = json.dumps({"error": YAML_ERROR})
    assert invoke(middleware(hints=True), result, tool="terminal") is result


@pytest.mark.parametrize("code,payload", [
    (YAML_CELL, {"error": YAML_ERROR}), (JSON_CELL, {"error": JSON_ERROR}), (EDIT_CELL, SUCCESS),
])
def test_each_kind_fires_once_per_session(code, payload):
    callback = middleware(hints=True)
    result = json.dumps(payload)
    assert invoke(callback, result, code, session=None) is result
    added_hint(result, invoke(callback, result, code, session="first"))
    assert invoke(callback, result, code, session="first") is result
    added_hint(result, invoke(callback, result, code, session="second"))


def test_eviction_uses_oldest_session_not_last_use():
    callback = middleware(hints=True)
    result = json.dumps(SUCCESS)
    for session in range(512):
        added_hint(result, invoke(callback, result, EDIT_CELL, session=str(session)))
    assert invoke(callback, result, EDIT_CELL, session="0") is result
    yaml = json.dumps({"error": YAML_ERROR})
    added_hint(yaml, invoke(callback, yaml, session="0"))
    added_hint(result, invoke(callback, result, EDIT_CELL, session="512"))
    assert invoke(callback, result, EDIT_CELL, session="1") is result
    added_hint(result, invoke(callback, result, EDIT_CELL, session="0"))


def test_duplicate_failure_does_not_fall_back_to_edit():
    callback = middleware(hints=True)
    failure = json.dumps({"error": YAML_ERROR})
    added_hint(failure, invoke(callback, failure))
    assert invoke(callback, failure, YAML_CELL + "\n" + EDIT_CELL) is failure
    success = json.dumps(SUCCESS)
    added_hint(success, invoke(callback, success, EDIT_CELL))


def test_parallel_calls_only_emit_one_hint():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    callback = middleware(hints=True)
    result = json.dumps(SUCCESS)
    barrier = Barrier(8)

    def call(_):
        barrier.wait()
        return invoke(callback, result, EDIT_CELL)

    with ThreadPoolExecutor(max_workers=8) as pool:
        outputs = list(pool.map(call, range(8)))
    assert sum(out is not result for out in outputs) == 1


@pytest.mark.parametrize("args", [
    {}, {"code": 7}, {"code": "import yaml\n("}, {"code": "import yaml\0"},
    {"code": EDIT_CELL + "\nvalue" + ".x" * 10000},
])
def test_malformed_cells_pass_through(args):
    result = json.dumps(SUCCESS)
    assert invoke(middleware(hints=True), result, args=args) is result


def test_invalid_escape_is_silent_even_when_warning_is_enabled():
    import ast
    import warnings

    code = r's = "\|"' + "\n" + EDIT_CELL
    result = json.dumps(SUCCESS)
    with warnings.catch_warnings(record=True) as observed:
        warnings.simplefilter("always", SyntaxWarning)
        ast.parse(code)
        assert any(w.category is SyntaxWarning for w in observed)
        observed.clear()
        added_hint(result, invoke(middleware(hints=True), result, code))
        assert not observed


def test_tool_exception_propagates_unchanged():
    error = RuntimeError("from tool")
    calls = []

    def next_call():
        calls.append(None)
        raise error

    callback = middleware(hints=True)
    with pytest.raises(RuntimeError) as caught:
        callback(next_call=next_call, tool_name="execute_code", args={"code": EDIT_CELL}, session_id="s")
    assert caught.value is error
    assert calls == [None]


def test_hint_error_returns_original_without_consuming_the_hint(monkeypatch):
    result = json.dumps(SUCCESS)
    callback = middleware(hints=True)

    def fail(*_args, **_kwargs):
        raise RuntimeError("from hint")

    with monkeypatch.context() as scoped:
        scoped.setattr(plugin.json, "dumps", fail)
        assert invoke(callback, result, EDIT_CELL) is result
    added_hint(result, invoke(callback, result, EDIT_CELL))
