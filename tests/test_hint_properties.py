"""Generated contract checks for the public registration and middleware seam.

Run directly to get a verdict file for mutation checks, or with pytest.
"""
import json
import os
from pathlib import Path
import random
import runpy
import string
import sys


ROOT = Path(__file__).resolve().parents[1]
EDIT = "p.write_text(text.replace('a', 'b'))"
YAML = "ModuleNotFoundError: No module named 'yaml'"
JSON = "json.decoder.JSONDecodeError: Invalid control character at: line 1 column 3 (char 2)"
SUCCESS = {"status": "success", "exit_code": 0}
SIGNATURES = {
    "yaml": "from codekit.data import load_yaml, parse_frontmatter",
    "json": "from codekit.run import run",
    "edit": "from codekit.edit import replace_once",
}


def _callback(setting):
    class Context:
        def register_system_prompt_section(self, *args, **kwargs):
            pass

        def get_config(self, key, default):
            return setting if key == "hints" else default

        def register_middleware(self, name, callback):
            assert name == "tool_execution"
            self.callback = callback

    ctx = Context()
    _register(ctx)
    return ctx.callback


_register = runpy.run_path(str(ROOT / "__init__.py"))["register"]


def _verdict(text):
    if path := os.environ.get("CODEKIT_PROP_VERDICT"):
        with open(path, "x", encoding="utf-8") as stream:
            stream.write(text + "\n")


def _require(condition, label):
    if not condition:
        _verdict(f"fail {label}")
        raise AssertionError(label)


def _cases(rng):
    ending = rng.choice(["", "\n", "\r\n", "\n\n"])
    trace = "Traceback (most recent call last):\n"
    yaml = {"error": trace + YAML + ending}
    cut = {"error": trace + JSON + ending}
    yaml_cell = rng.choice(["import yaml", "import yaml as y", "from yaml import safe_load",
                            "from yaml.loader import SafeLoader"])
    terminal = rng.choice(["terminal('echo x')", "t.terminal('echo x')"])
    dump = rng.choice(["yaml.dump({})", "yaml.safe_dump({})", "dump_all([])", "safe_dump_all([])"])
    writer = rng.choice(["p.write_text(text)", "f.write(text)", "open(p, 'w').write(text)"])
    suffix = rng.choice(["", "\n# replace, write, import yaml", "\npass"])
    edit = "text.replace('a', 'b')\n" + writer + suffix
    miss = None
    return [
        ("yaml", yaml_cell + suffix, yaml),
        ("json", terminal + suffix, cut),
        ("edit", edit, SUCCESS),
        ("edit", edit, {"error": "ValueError: fixture"}),
        ("yaml", yaml_cell + "\n" + edit, yaml),
        ("json", terminal + "\n" + edit, cut),
        (miss, yaml_cell + "\n" + dump, yaml),
        (miss, yaml_cell, {"error": YAML + "\nValueError: last line"}),
        (miss, "from .yaml import loader\n# import yaml", yaml),
        (miss, yaml_cell, {"error": "", "output": YAML}),
        (miss, "output = 'terminal(x)'", cut),
        (miss, terminal, {"error": "TestError: Invalid control character at: line 1 column 3 (char 2)"}),
        (miss, terminal, {"error": "JSONDecodeError: Expecting value"}),
        (miss, edit, {"status": "success", "exit_code": rng.choice([False, True, 0.0, 1, "0", None])}),
        (miss, edit, {"status": "success"}),
        (miss, edit, {"status": "interrupted", "exit_code": 0}),
        (miss, edit, {**SUCCESS, "codekit_hint": "already present"}),
        (miss, "os.replace(a, b)\n" + writer, SUCCESS),
        (miss, "p.replace(target)\n" + writer, SUCCESS),
        (miss, "text.replace(a, b)\nsys.stdout.write(text)", SUCCESS),
        (miss, "text.replace(a, b)\nsys.stderr.write(text)", SUCCESS),
        (miss, "import codekit.edit\n" + edit, SUCCESS),
        (miss, "patch('a')\n" + edit, SUCCESS),
        (miss, "write_file('a')\n" + edit, SUCCESS),
        (miss, "from yaml import (\0", yaml),
    ]


def test_hint_input_contract():
    seed = int(os.environ.get("CODEKIT_PROP_SEED", str(random.SystemRandom().getrandbits(64))))
    count = int(os.environ.get("CODEKIT_PROP_CASES", "40"))
    print(f"codekit hint seed={seed} rounds={count}", file=sys.stderr)
    assert count >= 1
    rng = random.Random(seed)
    alphabet = string.ascii_letters + "\u00b2\u0663\u2028\U0001f40d\n\r\x00\t\\$'"
    callback = _callback(True)
    gate_settings = (True, "on", "true", False, "off", "yes", 1, None, {"on": True})
    label_counts = {None: 0, **dict.fromkeys(SIGNATURES, 0)}

    def check(handler, label, kind, code, result, *, parts=None, session="session", tool="execute_code"):
        calls = []

        def next_call():
            calls.append(None)
            return result

        out = handler(next_call=next_call, tool_name=tool, args={"code": code}, session_id=session)
        _require(calls == [None], label + ":invoke-once")
        if kind is None:
            _require(out is result, label + ":unchanged")
        else:
            try:
                decoded = json.loads(out)
            except (TypeError, ValueError):
                _require(False, label + ":valid-output-json")
            _require(isinstance(decoded, dict) and bool(decoded) and list(decoded)[-1] == "codekit_hint",
                     label + ":last-key")
            hint = decoded.pop("codekit_hint")
            _require(type(hint) is str and len(hint) <= 300 and SIGNATURES[kind] in hint,
                     label + ":expected-hint")
            _require(decoded == json.loads(result), label + ":preserve-payload")
            if parts is not None:
                before, after = parts
                insertion = ', "codekit_hint": ' + json.dumps(hint)
                _require(out == before + insertion + after, label + ":preserve-original-text")

    for i in range(count):
        noise = "".join(rng.choices(alphabet, k=rng.randrange(65)))
        for j, (kind, code, payload) in enumerate(_cases(rng)):
            # Construct the split independently of the middleware. The first
            # hint member and the closing braces inside strings must survive.
            body = json.dumps({"hint": [noise, {"__proto__": "constructor"}], **payload},
                              ensure_ascii=rng.choice([True, False]))
            before = rng.choice(["", " ", "\r\n"]) + '{"hint":"shadow } \\ud800",' + body[1:-1]
            before += rng.choice(["", " ", "\n\t"])
            after = "}" + rng.choice(["", " ", "\r\n", "\t\n "])
            check(callback, f"case-{i}-{j}", kind, code, before + after,
                  parts=(before, after), session=f"{i}-{j}")
            label_counts[kind] += 1
        success = json.dumps(SUCCESS)
        for j, setting in enumerate(gate_settings):
            kind = "edit" if j < 3 else None
            check(_callback(setting), f"setting-{i}-{j}", kind, EDIT, success)
        check(callback, "other-tool", None, EDIT, success, tool="terminal")
        check(callback, "no-session", None, EDIT, success, session=None)
        check(callback, "fuzz-source", None, "# " + repr(noise) + "\npass", success)
        check(callback, "fuzz-malformed-source", None, "((" + noise, success)
        check(callback, "fuzz-result", None, EDIT, "not JSON " + noise)
        for constant in ("NaN", "Infinity", "-Infinity"):
            bad_result = success[:-1] + ', "output": ' + constant + '}'
            check(callback, f"non-json-constant-{constant}", None, EDIT, bad_result,
                  session=f"non-json-{i}-{constant}")
    for label in [None, *SIGNATURES]:
        _require(label_counts[label] >= count * 2, f"label-coverage-{label}")
    _verdict(f"pass {count}")


if __name__ == "__main__":
    test_hint_input_contract()
