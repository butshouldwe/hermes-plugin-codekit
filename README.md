# hermes-plugin-codekit

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that
tells agents to use [hermes-codekit](https://github.com/butshouldwe/hermes-codekit)
in `execute_code` cells.

Agents in a cell hand-write the same things again and again: YAML parsing
without PyYAML, exact-once text edits, `subprocess` calls that skip Hermes'
approvals. `hermes-codekit` has typed, tested helpers for each, but an agent
uses them only if it knows they exist. This plugin adds one short section,
about 1,000 characters, to each new session's system prompt. It names each
helper with its import line and tells the agent to write the code by hand
when `import codekit` fails.

## What it does and does not do

- Adds one system-prompt section, `codekit`, through
  `register_system_prompt_section`. Hermes freezes it into the prompt when a
  session starts, so the prompt cache stays valid.
- Registers no tools, hooks or commands. Runs no commands, reads no files
  and makes no network calls. Has no settings and stores no data.
- Does not install `hermes-codekit`. Install it in the Python that runs your
  `execute_code` cells (below). Without it, the section only costs prompt
  space: the agent's import fails and it writes the code by hand.

## Install

1. Install the library in the cell interpreter. Find that interpreter by
   running `import sys; print(sys.executable)` in a cell, then:

   ```bash
   <cell-python> -m pip install --user \
     "hermes-codekit @ git+https://github.com/butshouldwe/hermes-codekit@80230a8e6d2d7398996e00109980d61a2abedf01"
   ```

2. Install and enable the plugin for the profile that should get it:

   ```bash
   hermes plugins install https://github.com/butshouldwe/hermes-plugin-codekit --enable
   ```

New sessions get the section. To remove it: `hermes plugins remove codekit`.

## Compatibility

Hermes 0.21.6 or later. The section names helpers from the hermes-codekit
revision pinned in CI; the tests import that revision and resolve every
import, method and error the section names, so the text cannot drift from
the library without failing CI.

## Development

```bash
python -m pip install pytest==9.2.0 pyyaml==6.0.4 \
  "hermes-codekit @ git+https://github.com/butshouldwe/hermes-codekit@80230a8e6d2d7398996e00109980d61a2abedf01"
python -m pytest -q tests
hermes plugins validate .
```

## License

MIT
