"""Run in the pinned Hermes CI image, once per setting, in a fresh process."""
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory


def check_hints(home, mode):
    os.environ["HERMES_HOME"] = str(home)
    os.environ["TERMINAL_ENV"] = "local"
    plugin_dir = home / "plugins" / "codekit"
    plugin_dir.mkdir(parents=True)
    root = Path(__file__).resolve().parents[1]
    for name in ("__init__.py", "plugin.yaml"):
        shutil.copyfile(root / name, plugin_dir / name)
    settings = {} if mode == "default" else {"hints": True if mode == "true" else mode}
    plugins = {"enabled": ["codekit"], "entries": {"codekit": {"settings": settings}}}
    (home / "config.yaml").write_text(json.dumps({"plugins": plugins}), encoding="utf-8")

    from hermes_cli.plugins import format_system_prompt_sections, render_system_prompt_sections
    from model_tools import handle_function_call

    info = {"session_id": "ci", "model": "m", "provider": "p", "platform": "cli",
            "profile_name": "default", "cwd": str(home)}
    section = format_system_prompt_sections(list(render_system_prompt_sections(info)))
    assert "## Plugin Context: codekit" in section
    assert "from codekit.edit import replace_once" in section

    test_file = home / "fixture.txt"
    test_file.write_text("old content", encoding="utf-8")
    code = f"""\
from pathlib import Path
p = Path({str(test_file)!r})
before = p.read_text(encoding="utf-8")
assert before == "old content"
p.write_text(before.replace("old", "new"), encoding="utf-8")
print(p.read_text(encoding="utf-8"))
"""
    result = json.loads(handle_function_call("execute_code", {"code": code}, task_id="ci", session_id="ci"))
    assert result["status"] == "success", result
    assert type(result["exit_code"]) is int and result["exit_code"] == 0, result
    assert "error" not in result and result["output"] == "new content\n", result
    assert test_file.read_text(encoding="utf-8") == "new content"
    if mode in {"on", "true"}:
        assert "from codekit.edit import replace_once" in result.get("codekit_hint", ""), result
    else:
        assert "codekit_hint" not in result, result
    print(f"{mode}: section rendered; successful direct edit; codekit_hint={'codekit_hint' in result}")


if __name__ == "__main__":
    mode, = sys.argv[1:]
    assert mode in {"default", "off", "on", "true"}
    with TemporaryDirectory(prefix="codekit-ci-") as tmp:
        check_hints(Path(tmp), mode)
