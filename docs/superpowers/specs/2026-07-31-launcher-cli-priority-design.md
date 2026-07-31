# Launcher CLI Priority Design

## Problem

The desktop entry launches `/usr/bin/codex-desktop` with the graphical
session's `PATH`. On the affected host, `command -v codex` resolves first to
`/usr/local/bin/codex`, an old npm installation whose required
`@openai/codex-linux-x64` optional dependency is missing. A newer working CLI
exists under NVM, but `find_codex_cli` returns the ambient `PATH` result before
it checks persisted and user-managed install locations. The launcher then
correctly blocks startup because the selected CLI is known to be unusable.

## Chosen Design

Keep explicit `CODEX_CLI_PATH` behavior unchanged. For automatic discovery,
prefer trusted user-specific knowledge and install locations over an ambient
`PATH` hit:

1. `HOMEBREW_PREFIX`, when explicitly supplied.
2. NVM initialization and its active `codex` command.
3. The updater's cached CLI path and known user-managed locations, including
   Bun, the managed npm prefix, npm-global, NVM/FNM, pnpm, Linuxbrew, and
   `~/.local/bin`.
4. The ambient `command -v codex` result.
5. Fixed system paths such as `/usr/local/bin/codex` and `/usr/bin/codex`.

This ordering allows a working NVM or updater-selected CLI to win over a stale
system-wide npm installation without silently rewriting or deleting the
system installation. Once a path is selected, the existing canonical-path
validation, bounded version probe, missing-optional-dependency detection, and
synchronous repair/blocking policy remain unchanged.

## Alternatives Rejected

- Reinstall or remove `/usr/local/bin/codex`: requires administrator changes,
  fixes only this host, and leaves the launcher vulnerable to the same
  conflict elsewhere.
- Pin the versioned NVM path in the desktop entry: fixes only this host and
  becomes stale when the active Node version changes.
- Probe every candidate before selection: more general, but adds repeated
  process launches and bounded timeouts to desktop startup. Existing
  post-selection validation remains the appropriate health gate.

## Error Handling And Compatibility

- An explicit `CODEX_CLI_PATH` remains authoritative and still fails with the
  existing actionable error if invalid or broken.
- If the preferred automatic candidate is broken, the existing preflight
  attempts the bounded repair and blocks Electron if repair fails.
- Users who intentionally want a system CLI while NVM is installed can select
  it explicitly with `CODEX_CLI_PATH`.
- No optional Linux feature is enabled and no generated launcher is edited
  directly; the durable change stays in `launcher/start.sh.template`.

## Tests And Acceptance

Extend `test_launcher_cli_resolution_policy` in `tests/scripts_smoke.sh` with
a regression fixture where the ambient `PATH` contains a stale global CLI and
NVM exposes a working CLI. Before the production change, the test must fail by
selecting the ambient path. After the change, it must select the NVM path.
Existing tests must continue to prove that explicit overrides, GUI-only known
locations, canonical-path validation, bounded probes, and synchronous repair
routing retain their behavior.

Acceptance requires:

- Shell syntax and the launcher CLI policy test pass.
- The generated app and Debian package are rebuilt from source.
- The Debian package is reinstalled successfully.
- A launch with the same environment as the desktop entry, without setting
  `CODEX_CLI_PATH`, selects the working NVM CLI, reaches the CLI initialized
  and connected states, and displays the primary window.
