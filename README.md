<p align="center">
  <img src="https://raw.githubusercontent.com/ai-nikolai/SuperAgent/main/superagent/web/favicon.svg" width="84" alt="SuperAgent crescent logo">
</p>

<h1 align="center">SuperAgent</h1>

<p align="center">
  <a href="https://github.com/ai-nikolai/SuperAgent/actions/workflows/ci.yml"><img src="https://github.com/ai-nikolai/SuperAgent/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="https://pypi.org/project/superagent-desktop/"><img src="https://img.shields.io/pypi/v/superagent-desktop?label=pypi&color=d95d4c" alt="PyPI version"></a>
  <a href="https://pypi.org/project/superagent-desktop/"><img src="https://img.shields.io/pypi/pyversions/superagent-desktop" alt="Python versions"></a>
  <a href="https://github.com/ai-nikolai/SuperAgent/stargazers"><img src="https://img.shields.io/github/stars/ai-nikolai/SuperAgent?style=flat&logo=github" alt="GitHub stars"></a>
  <a href="https://github.com/ai-nikolai/SuperAgent/blob/main/LICENSE"><img src="https://img.shields.io/github/license/ai-nikolai/SuperAgent?color=d95d4c" alt="License"></a>
</p>

A minimal, local-first desktop app for [mini-code](../mini-code-cli). SuperAgent
wraps mini-code's headless NDJSON protocol (`mini-code --protocol`) in a quiet,
fast web UI served from your own machine and shown in a native window.

## Screenshots

| Chat — solar night theme | Chat — light theme |
| --- | --- |
| ![Chat in the solar night theme](https://raw.githubusercontent.com/ai-nikolai/SuperAgent/main/docs/screenshots/chat-dark.jpg) | ![Chat in the light theme](https://raw.githubusercontent.com/ai-nikolai/SuperAgent/main/docs/screenshots/chat-light.jpg) |

| Context drawer | New session |
| --- | --- |
| ![Context drawer showing session info, tokens and context window](https://raw.githubusercontent.com/ai-nikolai/SuperAgent/main/docs/screenshots/context-drawer-dark.jpg) | ![New session options dialog](https://raw.githubusercontent.com/ai-nikolai/SuperAgent/main/docs/screenshots/new-session-dark.jpg) |

| Session settings | Global model providers |
| --- | --- |
| ![Full session settings menu with strategies and options](https://raw.githubusercontent.com/ai-nikolai/SuperAgent/main/docs/screenshots/session-settings-dark.jpg) | ![Global model providers configuration](https://raw.githubusercontent.com/ai-nikolai/SuperAgent/main/docs/screenshots/model-providers-dark.jpg) |

- **Minimal Python dependencies** — stdlib HTTP/SSE server + vanilla
  HTML/CSS/JS UI, plus a pinned `mini-code-cli` runtime installed from PyPI so
  `pip install superagent-desktop` works without a separate mini-code install.
- **Native window, not a browser tab** — on macOS SuperAgent compiles a tiny
  cached `WKWebView` shell with the system Swift toolchain; `pywebview` and a
  standalone Chromium `--app` window are supported as alternatives.
- **Local and remote hosts** — every conversation is a mini-code process
  speaking the same JSON protocol over a local pipe or `ssh -T`. Sessions,
  tools, permissions and files live on the host that owns the project. SSH
  hosts can authenticate with keys/agent or a saved password/passphrase
  (handled through `SSH_ASKPASS`, never returned to the browser).
- **Home and combined settings** — click **SuperAgent** in the top-left to
  open the home page: a settings hub with entries for session settings, model
  providers, hosts & SSH, updates and appearance, plus a summary of the active
  session.
- **Automatic reconnect** — if a local process crashes or an SSH connection
  drops, SuperAgent restarts it with `--restore-session <id>` and restores the
  transcript from mini-code's persisted session.
- **Full session settings** — every mini-code setting in one menu: model and
  connection, generation limits, plan strategy and verification/nudge options,
  compaction strategy, tool/permission flags, runtime recovery strategy, todo
  tracking and scratchpad, each with a plain-language description and strategy
  explanations. Saving settings while a turn is running pauses mini-code at the
  next safe boundary, applies the changes, and resumes the turn.
- **Global model providers** — save any number of reusable OpenAI-compatible
  endpoints (name, base URL, model, API key) with a default for new sessions;
  pick one when starting a chat; in an active session the composer has a
  provider selector and refresh button to switch providers live and reload
  provider definitions. Switching provider in a session, or editing
  Model/Server URL/API key in Session settings, makes that provider the new
  default for subsequent sessions (provider records are updated to match).
  Keys stay local in the 0600 config file and are never returned to the
  browser.
- **Host-grouped sessions** — the sidebar always shows every configured host
  with its saved sessions in collapsible sections (including hosts with no
  sessions or a connection error). Each session has an archive action that
  hides it from the sidebar and a delete action with confirmation; deleting
  the active session closes it cleanly. The **Archived** button in the
  sessions header shows a searchable list of archived sessions with
  **Unarchive** and **Open** actions. The sidebar footer has three compact
  buttons for **Hosts**, **Providers** and **Updates**, while **Session
  settings** sits next to **Context** in the top bar.
- **Theme picker** — Appearance opens a list of themes (System, Light, Solar
  Night) instead of cycling through them.
- **In-app updates** — the **Update** button in the sidebar footer checks for
  updates, highlights when a newer version is available, and installs it in
  place. Pip installs use PyPI; standalone binaries and desktop apps check
  GitHub Releases, download the matching build, verify `SHA256SUMS.txt`,
  replace the executable or `SuperAgent.app` bundle, and restart. The open
  window reloads into the new version.
- **Transcript polish** — user and assistant messages carry local timestamps
  and render markdown (headings, lists, tables, task lists, links, code blocks,
  blockquotes); streaming assistant text also renders markdown live.
- **Display modes** — session settings (Display group last) offer `normal`,
  `verbose`, and `collapsed`. Collapsed hides persistent tool cards and shows
  one live workings line that overwrites itself as work proceeds, then only the
  text output.
- **Crescent app icon** — solar crescent icon in the favicon, UI, macOS
  Dock/WKWebView shell, Windows/Linux executable icon and single-file builds.
- **Interactive mini-code commands** — slash commands open proper windows
  instead of dumping text into the transcript: `/help` opens a command window
  with a Close button, `/settings` opens the session settings modal,
  `/context`/`/plan`/`/todo`/`/background` open the matching context drawer tab,
  and `/history` opens a recorded-turn window.
- **Really minimal UI** — a session rail, streaming transcript with tool cards
  and diffs, inline permission prompts, a context drawer (plan, todos,
  background tasks, tokens, context window) and context-aware settings overlays.

## Requirements

- Python **3.10+**.
- mini-code (`mini-code-cli`) for local or remote sessions.
  - SuperAgent pins the released `mini-code-cli` version in `pyproject.toml`
    and installs it as a normal dependency; local sessions use that package.
  - If you keep this repository next to `mini-code-cli/`, SuperAgent detects
    the sibling checkout automatically for development; you can also point it
    at a checkout with `MINI_CODE_PATH=/path/to/mini-code-cli` or a host's
    `mini_code_source`.
  - SSH hosts still need mini-code installed remotely, or uploaded via the
    **Install mini-code** button (which builds a zipapp from the local checkout
    or the installed pinned package).
- macOS: Xcode Command Line Tools (for `swiftc`) to build the native window. If
  `swiftc` is unavailable, SuperAgent falls back to `pywebview` (optional
  extra), a Chromium `--app` window, or the default browser.

## Install with curl (single-file command)

On macOS or Linux, install the standalone single-file app (no Python required)
with one command:

```bash
curl -fsSL https://nikolairozanov.com/install.sh | sh
```

It downloads the matching single-file build from GitHub Releases into
`~/.local/bin/superagent` and verifies it with `--version`. Options:

```bash
# install a specific release
curl -fsSL https://nikolairozanov.com/install.sh | sh -s -- --version 0.1.23
# install somewhere else
curl -fsSL https://nikolairozanov.com/install.sh | sh -s -- --dir "$HOME/bin"
```

Or set `SUPERAGENT_VERSION` / `SUPERAGENT_INSTALL_DIR`. On Windows (PowerShell):

```powershell
irm https://nikolairozanov.com/install.ps1 | iex
```

The scripts are also mirrored at the repository root (`install.sh`,
`install.ps1`), and releases are built for Linux x86_64, macOS arm64, macOS
x86_64 and Windows x64 by `.github/workflows/release.yml`.

Desktop app bundles (with the crescent app icon) are attached to every GitHub
release at https://github.com/ai-nikolai/SuperAgent/releases/latest:

- **macOS** — `SuperAgent-<version>-macos-arm64.dmg` / `SuperAgent-<version>-macos-x86_64.dmg`
  (or the matching `.zip`); open the DMG and drag **SuperAgent.app** to
  Applications.
- **Linux** — `SuperAgent-<version>-linux-x86_64.tar.gz` (extract and run
  `./install-desktop.sh` to add the app menu entry + icon) or
  `SuperAgent-<version>-linux-x86_64.deb`.
- **Windows** — `SuperAgent-<version>-windows-x64.zip`; unzip and run
  `SuperAgent.exe` (icon embedded in the executable).

Every release also publishes `SHA256SUMS.txt` for verifying downloads.

### Code signing / verification

`scripts/package_desktop.py` uses a **Developer ID Application** identity from
the local keychain when present (or `SUPERAGENT_SIGN_IDENTITY`) and signs the
macOS app with the hardened runtime. If notarization credentials are supplied it
also runs `notarytool`, notarizes and staples the app/DMG. Without a Developer
ID + notarization, macOS Gatekeeper reports the app as unverified and the first
launch needs right-click → **Open** (or
`xattr -dr com.apple.quarantine /Applications/SuperAgent.app`).

To enable signed + notarized macOS releases in GitHub Actions, add these
repository secrets:

- `MACOS_CERTIFICATE_P12` — base64-encoded Developer ID `.p12`
- `MACOS_CERTIFICATE_PASSWORD` — password for the `.p12`
- `MACOS_KEYCHAIN_PASSWORD` — any temporary keychain password
- `APPLE_ID`, `APPLE_APP_PASSWORD`, `APPLE_TEAM_ID` — or
  `APP_STORE_CONNECT_API_KEY`, `APP_STORE_CONNECT_KEY_ID`,
  `APP_STORE_CONNECT_ISSUER_ID` for App Store Connect API-key notarization.

Windows SmartScreen verification requires an Authenticode certificate
(`signtool`) and cannot be solved by the same Apple Developer ID; Linux
`.tar.gz`/`.deb` artifacts can be verified with `SHA256SUMS.txt`.

## Install from PyPI

The PyPI distribution is named **`superagent-desktop`** (the `superagent`
name on PyPI has a pending PEP 541 release request); it installs the
`superagent` command:

```bash
pipx install superagent-desktop
# or
pip install --user superagent-desktop
superagent
```

## Run from a checkout

```bash
cd SuperAgent
python3.12 -m superagent
```

The app opens a native window with the local UI. Useful flags:

```bash
superagent --server-only          # serve only; prints the URL with ?token=…
superagent --port 8765            # pick a port (default: random free port)
superagent --shell chromium       # auto | webkit | pywebview | chromium | browser | none
superagent --version
```

`python -m superagent` works without installing the package. To install the
`superagent` command itself:

```bash
pipx install .                # isolated app install (recommended)
# or
pip install --user .
```

On Homebrew Python (PEP 668), use `--break-system-packages` with `--user`:
`python3.12 -m pip install --user --break-system-packages .`. If pip places
the script in `~/Library/Python/3.12/bin` on macOS (not on `PATH` by default),
symlink it into `~/.local/bin`:

```bash
ln -s ~/Library/Python/3.12/bin/superagent ~/.local/bin/superagent
superagent --version
```

## Single-file app build

Build a self-contained executable (bundles Python, the web UI, the pinned
mini-code runtime, and — on macOS — the prebuilt WKWebView window shell):

```bash
python -m pip install -e ".[build]"
python scripts/build_app.py
python scripts/package_desktop.py   # optional desktop bundle in dist/desktop/
./dist/superagent --version
```

The result is a single file: **`dist/superagent`** (`dist/superagent.exe` on
Windows). The build script smoke-tests both `--version` and the bundled
mini-code worker (`superagent --mini-code-worker ...`). On Linux/Windows the
app uses `pywebview`, a standalone Chromium `--app` window, or the browser if
available.

### CI

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs
on every push, pull request and manual dispatch:

- **test** — the full suite on Python 3.10, 3.12 and 3.13, plus installing
  the package and checking the `superagent` command;
- **package** — builds the sdist + wheel and runs `twine check`;
- **build-app** — builds the single-file executable on Linux, macOS and
  Windows with PyInstaller and uploads each artifact (`superagent-linux`,
  `superagent-macos`, `superagent-windows`).

## Using it

1. Pick a **host** in the sidebar (Local or an SSH host) and click **New
   session**.
2. Choose the working directory (mini-code's `--allowed-dir`) and session
   options:
   - **Shell execution** (`--enable-shell`)
   - **Auto mode** (`--auto-mode`, on by default — otherwise mini-code stops
     after each tool step)
   - **Plan mode** (`--plan`), **Ask permission** (`--ask-permission`),
     **Todo tracking** (`--dynamic-todo-tracking`), **Sub-agents**,
     **Background tasks**, **Scratchpad**
   - optional model / server URL / API key overrides
3. Chat. Tool calls appear as collapsible cards with parameters and results;
   edit/write calls show a diff-style preview. When a permission is needed,
   a card appears above the composer with **Allow / Always allow / Deny** (and
   choices/inputs for other prompts). **Always allow <tool> this session**
   approves only that tool for the rest of the session (never persisted and
   never a blanket Sudo/Ask-permission change); destructive DENY-tier commands
   are still refused. Git commands always ask for confirmation, even in sudo
   mode. When a shell command times out, a choice card offers to raise the shell
   timeout to the next step (120s → 300s → 600s, capped at 600s) and retry.
4. Use the **Context** drawer for the plan/goal, todo list, background tasks,
   token usage, context-window occupancy and a context breakdown by category
   (system prompt, skill.md files, user prompts, assistant messages, tool-call
   arguments, reasoning, overhead and tool outputs split per tool). Use the
   sidebar footer **Hosts**, **Providers** and **Updates** buttons, or the
   top-bar **Session settings** button, to manage SSH hosts, global model
   endpoints and mini-code's per-session settings
   (generation limits, plan strategy + strict verification + nudge options,
   compaction strategy, shell/subagent/skill/permission flags, runtime
   recovery strategy, todo tracking, scratchpad and display). Sessions in the
   sidebar are grouped by host under collapsible headers (all hosts stay
   visible), and each session can be deleted from its row.
5. Slash commands like `/help`, `/plan`, `/context`, `/todo`, `/background`,
   `/history`, `/reset`, `/image` work in the composer just as in the CLI.

Everything in the transcript is persisted by mini-code on the host after every
turn. Closing/reopening the window keeps live processes alive while the server
is running; after a server restart, the session rail lists saved sessions on
each host and clicking one resumes it with `--restore-session`.

## Remote SSH hosts

Add a host from the **Hosts** panel (gear icon next to the host picker):

- **SSH target**: `user@host` or an `~/.ssh/config` alias.
- **Port / identity file / extra ssh options** (e.g. `-o ProxyJump=bastion`).
- **SSH password / key passphrase**: optional; stored locally in `config.json`
  (mode 0600) and supplied to `ssh` via SuperAgent's `SSH_ASKPASS` helper.
  Leave it blank to use keys/the ssh agent.
- **Working directory**: a path on the remote machine (used as
  `--allowed-dir`). `~/...` is resolved on the remote side.
- **Python**: remote interpreter name/path (default auto-detects
  `python3`, `python3.13`, ...).
- **mini-code command override**: leave blank for auto-detection.

SuperAgent uses the system `ssh` client with `ConnectTimeout=10`,
`ServerAliveInterval=15`/`ServerAliveCountMax=3`,
`StrictHostKeyChecking=accept-new` and a shared `ControlMaster` socket
(`ControlPath` in `/tmp`), so multiple sessions to one host reuse a single
connection. With no saved password it uses `BatchMode=yes`; when a password or
key passphrase is saved it switches to `BatchMode=no` with one password
prompt backed by `SSH_ASKPASS`. How to run mini-code remotely is probed once:

1. an installed `mini-code` executable;
2. an importable `python -m mini_code_cli` module;
3. an uploaded zero-dependency zipapp at
   `~/.local/share/superagent/mini_code.pyz`.

Click **Install mini-code** to package your local mini-code checkout into a
single-file zipapp and upload it with `ssh ... 'cat > …'`; mini-code has no
runtime dependencies, so this is all the remote host needs besides Python 3.
**Test connection** verifies SSH, the working directory and that mini-code
starts. When ssh asks for a password, key passphrase, or an interactive
challenge (OTP/2FA/keyboard-interactive), a dynamic **SSH authentication**
prompt appears in SuperAgent; you can optionally remember the password for
that host. If the server rejects authentication, the error also notes whether
a password is saved for the host.

SSH sessions in the sidebar have an **export** button (`⇩`) that copies the
remote session (transcript, history and model settings) into the **Local**
host's session store. You choose a local working directory for tools when
resuming the exported copy; the remote session is left untouched.

Each remote session spawns `ssh -T <options> <target> '<cd workdir && exec
mini-code --protocol --allowed-dir "$WD" ...>'`. Sessions are stored under the
remote host's `~/.cache/mini/sessions`, so the **Sessions** rail for that host
lists remote sessions too (via `mini-code --list-sessions`). If the SSH
connection drops, the chat automatically retries and resumes the remote
session with `--restore-session`.

Environment variables for a host (e.g. `MINI_CODE_API_KEY`) live in
`~/.config/superagent/config.json` under the host's `environment` mapping;
they are exported on the remote command line / passed in the local process
environment and are not returned by the API. By default SuperAgent also
augments `PATH` with common tool locations (`~/.local/bin`, `~/.cargo/bin`,
`/opt/homebrew/bin`, `/usr/local/bin`, `/opt/local/bin`, etc.) for both local
and SSH sessions, so GUI-launched apps can find tools like git, node and
Homebrew utilities.

## Architecture

```
superagent/
  __main__.py    CLI: starts the local server and the native shell
  config.py      ~/.config/superagent/config.json (hosts, providers, preferences,
                 last session, UI preferences) + ~/.cache/superagent/sessions/
                 (one JSON record per session SuperAgent opened)
  hosts.py       local / SSH spawn specs, SSH probe + ControlMaster options,
                 remote zero-dependency zipapp builder/uploader, session list
  protocol.py    NDJSON ProtocolConnection over a subprocess
  manager.py     Chat/Session manager: transcript/state snapshots, permissions,
                 command correlation, auto-reconnect, SSE fan-out, session
                 records so a new install restores the last session and its
                 settings (mini-code owns the transcript in ~/.cache/mini)
  server.py      ThreadingHTTPServer + SSE, token auth, static web UI
  shell.py       native window launchers (macOS WKWebView Swift shell,
                 pywebview, Chromium --app, browser fallback)
  updater.py     PyPI version check + pip self-update + relaunch hook
  _vendor/       generated platform assets (build-time WKWebView shell)
  web/           index.html, styles.css, app.js (vanilla ES module)
scripts/
  build_app.py   PyInstaller single-file app build + smoke tests
  app_entry.py   frozen-app launcher
  generate_icons.py  stdlib generator for icon.png / .ico / .icns
docs/screenshots/ real UI screenshots used in this README
```

- The HTTP server binds `127.0.0.1` and requires a random per-launch token
  (passed in the shell URL and sent as `X-SuperAgent-Token` / SSE `?token=`).
- One `Chat` owns one `mini-code --protocol` process. The backend keeps a
  canonical transcript so an SSE client can attach late or after a page reload.
- Blocking interactions (`permission.request`, `choice.request`,
  `input.request`) are explicit protocol request/response pairs with ids; the
  UI answers via `POST /api/chats/<id>/respond`.
- Cancellation is cooperative (`POST /api/chats/<id>/cancel`); mini-code
  repairs interrupted tool batches before persisting so the session stays valid.
- Model output is streamed (OpenAI SSE streaming via mini-code's protocol
  `assistant.delta` / `reasoning.delta` events) with a non-stream fallback for
  servers that ignore `stream: true`.
- Extra tools can be added to mini-code via `--tools-dir` in a host's
  **Hosts → Extra mini-code CLI args (advanced)** setting. External tools use
  the same schema, permission, timeout and transcript pipeline as built-ins.
  MCP support is intentionally deferred.

## Tests

```bash
cd SuperAgent
python3.12 -m unittest discover -s tests -v
```

The test suite covers the HTTP API/SSE/auth, streaming chat flow, permissions,
cancel + auto-reconnect, full session settings, archived sessions, global
model providers, update checking/install/relaunch scheduling, external tool
providers (via mini-code's tests), zipapp building, the installed mini-code
runtime, and a simulated SSH
host (a fake `ssh` binary executing the remote command) including remote
installation, probing, sessions and reconnect. It runs against the installed
pinned `mini-code-cli` distribution when no sibling checkout is present.

## Theming

The **Solar** palette — Solar Light (warm paper, teal accent) and Solar Night
(dark red-brown, ember accent) — is documented token by token in
[docs/THEME.md](docs/THEME.md). The macOS window title bar is painted with
`--bg`, so it follows the theme rather than the system grey.

## Releasing

See [docs/RELEASING.md](docs/RELEASING.md) for the release checklist: the
mini-code pin, tagging, the GitHub release artifacts, the manual PyPI upload
(and trusted publishing), the website sync, and macOS signing/notarization.

## License

AGPL-3.0-only, matching mini-code-cli (`LICENSE`).
