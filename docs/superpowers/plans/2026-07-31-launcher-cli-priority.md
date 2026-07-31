# Launcher CLI Priority Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make graphical desktop launches prefer the updater-recorded and user-managed Codex CLI over a stale ambient or system-wide CLI.

**Architecture:** Change only the source launcher template and its existing shell smoke-test harness. Automatic discovery will search explicit Homebrew, active NVM, cached/user-managed locations, ambient `PATH`, and fixed system locations in that order; all existing post-selection trust, health, repair, and blocking gates remain intact.

**Tech Stack:** Bash, Python fixture extraction embedded in `tests/scripts_smoke.sh`, Debian package builder, Electron launcher runtime.

## Global Constraints

- Explicit `CODEX_CLI_PATH` remains authoritative.
- Do not modify or delete `/usr/local/bin/codex` as part of the fix.
- Do not patch generated `codex-app/start.sh`; regenerate it from `launcher/start.sh.template`.
- Preserve bounded version probes and synchronous repair/blocking for a selected npm CLI missing its Linux optional dependency.
- Keep optional Linux features disabled.

---

### Task 1: Prefer user-managed CLI discovery

**Files:**
- Modify: `tests/scripts_smoke.sh:6850`
- Modify: `launcher/start.sh.template:1880`

**Interfaces:**
- Consumes: `find_codex_cli`, `cached_codex_cli_path`, and `find_fnm_codex_cli` from `launcher/start.sh.template`.
- Produces: `find_codex_cli`, which prints the selected executable path to stdout and returns zero, or returns nonzero when no executable candidate exists.

- [ ] **Step 1: Add the failing NVM-over-ambient regression fixture**

In `test_launcher_cli_resolution_policy`, create a fake graphical `PATH` CLI and a fake NVM CLI. Add an `nvm.sh` that prepends the fake NVM bin directory, then assert that `find_codex_cli` selects NVM:

```bash
local nvm_home="$workspace/nvm-home"
local nvm_bin="$nvm_home/.nvm/versions/node/v22.22.2/bin"
mkdir -p "$nvm_bin"
printf '#!/usr/bin/env bash\nprintf "codex-cli 0.146.0\\n"\n' > "$nvm_bin/codex"
printf 'export PATH="${NVM_TEST_BIN:?}:$PATH"\n' > "$nvm_home/.nvm/nvm.sh"
chmod +x "$nvm_bin/codex"
selected_cli="$(env -i PATH="$path_cli_bin:$clean_tool_path" HOME="$nvm_home" NVM_TEST_BIN="$nvm_bin" "$launcher_probe" find)"
[ "$selected_cli" = "$nvm_bin/codex" ] || fail "CLI lookup must prefer active NVM over an ambient PATH hit, got $selected_cli"
```

Update the existing user-managed fixture assertion so that
`$fake_home/.npm-global/bin/codex` is expected to beat `$path_cli_bin/codex`.

- [ ] **Step 2: Run the smoke suite and verify RED**

Run:

```bash
bash tests/scripts_smoke.sh
```

Expected: FAIL because current `find_codex_cli` returns the ambient
`$path_cli_bin/codex` before initializing NVM or checking user-managed paths.

- [ ] **Step 3: Implement the minimal discovery-order change**

In `find_codex_cli`, keep the explicit Homebrew block first. Initialize NVM
next and return its active `codex` when present. Search cached and user-managed
candidates next:

```bash
local candidate
for candidate in \
    "$(cached_codex_cli_path || true)" \
    "$HOME/.bun/bin/codex" \
    "$HOME/.codex-cli-npm/bin/codex" \
    "$HOME/.npm-global/bin/codex" \
    "${XDG_CONFIG_HOME:-$HOME/.config}/nvm/versions/node/current/bin/codex" \
    "${XDG_CONFIG_HOME:-$HOME/.config}/nvm/versions/node"/*/bin/codex \
    "$HOME/.nvm/versions/node/current/bin/codex" \
    "$HOME/.nvm/versions/node"/*/bin/codex \
    "$(find_fnm_codex_cli || true)" \
    "$HOME/.local/share/pnpm/codex" \
    "$HOME/.linuxbrew/bin/codex" \
    "/home/linuxbrew/.linuxbrew/bin/codex" \
    "$HOME/.local/bin/codex"
do
    if [ -x "$candidate" ]; then
        echo "$candidate"
        return 0
    fi
done
```

After that loop, check `command -v codex`, then check only the two fixed system
paths in a final loop. Do not change `CODEX_CLI_PATH` handling or the later
preflight routing.

- [ ] **Step 4: Verify GREEN and launcher syntax**

Run:

```bash
bash -n launcher/start.sh.template
bash tests/scripts_smoke.sh
```

Expected: both exit zero, including the new NVM precedence regression and all
existing CLI trust, timeout, optional-dependency, and routing assertions.

- [ ] **Step 5: Commit the tested source change**

```bash
git add launcher/start.sh.template tests/scripts_smoke.sh
git commit -m "fix(launcher): prefer user-managed Codex CLI"
```

---

### Task 2: Rebuild, reinstall, and verify the desktop path

**Files:**
- Regenerate: `codex-app/`
- Create: `dist/codex-desktop_<version>_amd64.deb`
- Verify: `/opt/codex-desktop/start.sh`
- Verify: `/usr/share/applications/codex-desktop.desktop`

**Interfaces:**
- Consumes: the updated `launcher/start.sh.template` and existing verified `Codex.dmg`.
- Produces: an installed Debian package whose desktop entry launches the regenerated `/opt/codex-desktop/start.sh`.

- [ ] **Step 1: Regenerate the Linux application**

Run:

```bash
./install.sh ./Codex.dmg
```

Expected: candidate acceptance is `accepted` or `accepted_with_warnings`, all
required-upstream patches pass, and `codex-app/start.sh` contains the new
discovery order.

- [ ] **Step 2: Build and inspect the Debian package**

Run:

```bash
./scripts/build-deb.sh
dpkg-deb -I "$(ls -t dist/codex-desktop_*_amd64.deb | head -1)"
dpkg-deb -c "$(ls -t dist/codex-desktop_*_amd64.deb | head -1)" | sed -n '1,80p'
```

Expected: package metadata is valid and the payload contains
`/opt/codex-desktop/start.sh`, `/usr/bin/codex-desktop`, the desktop entry, and
the update manager.

- [ ] **Step 3: Replace the installed package**

Use graphical PolicyKit elevation so the user never sends a password through
chat:

```bash
pkexec apt install -y --no-install-recommends "$(ls -t dist/codex-desktop_*_amd64.deb | head -1)"
```

Expected: apt installs the newly built version with zero removals and no
dependency failure.

- [ ] **Step 4: Verify installed integrity and updater service**

Run:

```bash
dpkg-query -W -f='${db:Status-Status} ${Version} ${Architecture}\n' codex-desktop
dpkg -V codex-desktop
desktop-file-validate /usr/share/applications/codex-desktop.desktop
systemctl --user enable --now codex-update-manager.service
systemctl --user is-enabled codex-update-manager.service
systemctl --user is-active codex-update-manager.service
```

Expected: installed amd64 package, empty `dpkg -V` output, valid desktop file,
and updater service `enabled` plus `active`.

- [ ] **Step 5: Reproduce the desktop environment and verify runtime**

Launch `/usr/bin/codex-desktop` without `CODEX_CLI_PATH`, using the graphical
session's normal `PATH`, and bound it with a timeout:

```bash
timeout --signal=INT --kill-after=5s 35s env -u CODEX_CLI_PATH /usr/bin/codex-desktop --new-instance
```

While it runs, inspect the newest launcher log and X11 window tree. Expected:

```text
Using CODEX_CLI_PATH=/home/zyc/.nvm/versions/node/v22.22.2/lib/node_modules/@openai/codex/bin/codex.js (version 0.146.0)
initialize_handshake_result ... outcome=success
... next=connected ...
window ready-to-show appearance=primary
```

The newest launch segment must not contain the `/usr/local` missing optional
dependency error, and no app process may remain after the timeout.

- [ ] **Step 6: Record final verification state**

Run:

```bash
git status --short --branch
/usr/bin/codex-update-manager diagnose
```

Expected: only intentional local commits/source changes, updater diagnostics
report `ok`, installed metadata exists, and the stopped-app webview probe is
the only expected offline runtime observation.
