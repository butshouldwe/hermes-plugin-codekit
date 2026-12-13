# Security

`hermes-plugin-codekit` is pre-1.0. Only the latest `main` receives fixes.

## Report a vulnerability

Report it privately through GitHub's private vulnerability reporting:
<https://github.com/butshouldwe/hermes-plugin-codekit/security/advisories/new>.
Do not open a public issue for a vulnerability.

## Scope

The plugin adds static text to the system prompt and does nothing else. In
scope: anything that makes it register a tool, hook or command, run code at
session time, or read or send data. A problem in the helpers themselves
belongs to [hermes-codekit](https://github.com/butshouldwe/hermes-codekit/security).

## Response timeline

From the receipt of the report: acknowledgement within 7 days; for high and
critical reports a fix or mitigation plan within 30 days; coordinated public
disclosure within 90 days.
