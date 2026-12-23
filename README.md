# hermes-plugin-codekit

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that
tells agents to use [hermes-codekit](https://github.com/butshouldwe/hermes-codekit)
in `execute_code` cells.

Agents in a cell hand-write the same things again and again: YAML parsing
without PyYAML, exact-once text edits, `subprocess` calls that skip Hermes'
approvals. `hermes-codekit` has typed, tested helpers for each, but an agent
uses them only if it knows they exist. This plugin adds one short section,
about 1,100 characters, to each new session's system prompt. It names each
helper with its import line and tells the agent to write the code by hand
when `import codekit` fails.

## What it does and does not do

- Adds one system-prompt section, `codekit`, through
  `register_system_prompt_section`. Hermes freezes it into the prompt when a
  session starts, so the prompt cache stays valid.
- Optionally adds one `codekit_hint` field to an `execute_code` result.
  Hints are off by default. They name helpers for a missing PyYAML import,
  a JSON control-character error after a `terminal()` call, or a direct file
  edit that uses text replacement. Other result fields are unchanged.
- Registers one `tool_execution` middleware. With hints off, it returns
  every result untouched.
- Registers no tools, hooks or commands. Runs no commands, reads or writes
  no files, and makes no network calls. When hints are on, the plugin reads
  cell code in memory and stores none of it. It remembers only session IDs
  and the kinds of hint already shown, for up to 512 sessions in memory.
- Does not install `hermes-codekit`. Install it in the Python that runs your
  `execute_code` cells (below). Without it, the section only costs prompt
  space: the agent's import fails and it writes the code by hand.

## Turn on hints

Set `plugins.entries.codekit.settings.hints` in your Hermes configuration:

```yaml
plugins:
  entries:
    codekit:
      settings:
        hints: "on"
```

Use `"off"` or omit the setting to disable hints. The prompt section is the
same in either mode. The plugin reads the setting when Hermes loads it.

## Install

1. Install the library in the Python that runs your cells. Find it by
   running `import sys; print(sys.executable)` in a cell. Then:

   - **A virtualenv** (Hermes project mode), with or without pip in it:

     ```bash
     uv pip install --python <cell-python> "hermes-codekit @ git+https://github.com/butshouldwe/hermes-codekit@2af75bf508edb0910951a1202977caac06044f65"
     ```

   - **A Python that is not a virtualenv and accepts user installs**, such
     as the bundled Python a Hermes install runs cells in:

     ```bash
     <cell-python> -m pip install --user "hermes-codekit @ git+https://github.com/butshouldwe/hermes-codekit@2af75bf508edb0910951a1202977caac06044f65"
     ```

   - **An externally managed system Python** (PEP 668) refuses both. Run
     cells in a virtualenv instead.

2. Install and enable the plugin for the profile that should get it:

   ```bash
   hermes plugins install https://github.com/butshouldwe/hermes-plugin-codekit --enable
   ```

New sessions get the section. To remove it: `hermes plugins remove codekit`.

## Compatibility

Hermes 0.21.6 or later. The section names helpers from the hermes-codekit
revision pinned in CI; the tests import that revision, resolve every import
and error the section names, and bind every call and attribute it shows to
the real signatures and fields. They check names and signatures, not
behaviour such as which error a race raises.

## Development

```bash
python -m pip install pytest==9.2.0 pyyaml==6.0.4 \
  "hermes-codekit @ git+https://github.com/butshouldwe/hermes-codekit@2af75bf508edb0910951a1202977caac06044f65"
python -m pytest -q tests
hermes plugins validate .
```

## License

MIT
