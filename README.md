# SuperAgent

A minimal, local-first desktop app for [mini-code](../mini-code-cli). SuperAgent
wraps mini-code's headless NDJSON protocol (`mini-code --protocol`) in a quiet,
fast web UI served from your own machine and shown in a native window.

- **Zero required Python dependencies** — stdlib HTTP/SSE server + vanilla
  HTML/CSS/JS UI, with a bundled compatible mini-code runtime fallback so
  `pip install superagent-desktop` works without a separate mini-code install.
- **Native window, not a browser tab** — on macOS SuperAgent compiles a tiny
  cached `WKWebView` shell with the system Swift toolchain; `pywebview` and a
  standalone Chromium `--app` window are supported as alternatives.
- **Local and remote hosts** — every conversation is a mini-code process
  speaking the same JSON protocol over a local pipe or `ssh -T`. Sessions,
  tools, permissions and files live on the host that owns the project.
- **Automatic reconnect** — if a local process crashes or an SSH connection
  drops, SuperAgent restarts it with `--restore-session <id>` and restores the
  transcript from mini-code's persisted session.
- **Really minimal UI** — a session rail, streaming transcript with tool cards
  and diffs, inline permission prompts, a context drawer (plan, todos,
  background tasks, tokens, context window) and session settings.

## Requirements

- Python **3.10+**.
- mini-code (`mini-code-cli`) for local or remote sessions.
  - SuperAgent ships a vendored compatible mini-code runtime
    (`superagent/_vendor/mini_code_cli`) used automatically as a fallback, so
    a plain install can start local sessions immediately.
  - If you keep this repository next to `mini-code-cli/`, SuperAgent detects
    the sibling checkout automatically; you can also point it at a checkout
    with `MINI_CODE_PATH=/path/to/mini-code-cli` or a host's `mini_code_source`.
  - SSH hosts still need mini-code installed remotely, or uploaded via the
    **Install mini-code** button (which builds a zipapp from the local checkout
    or the bundled runtime).
- macOS: Xcode Command Line Tools (for `swiftc`) to build the native window. If
  `swiftc` is unavailable, SuperAgent falls back to `pywebview` (optional
  extra), a Chromium `--app` window, or the default browser.

## Install from PyPI

The PyPI distribution is named **`superagent-desktop`** (the `superagent`
name on PyPI was already taken); it installs the `superagent` command:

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
   - optional model / server URL / API key / extra CLI args overrides
3. Chat. Tool calls appear as collapsible cards with parameters and results;
   edit/write calls show a diff-style preview. When a permission is needed,
   a card appears above the composer with **Allow / Deny** (and choices/inputs
   for other prompts).
4. Use the **Context** drawer for the plan/goal, todo list, background tasks,
   token usage and context-window occupancy. **Session settings** edits
   mini-code's per-session settings (model, URL, API key, plan, shell,
   subagents, compaction, ...).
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
- **Working directory**: a path on the remote machine (used as
  `--allowed-dir`). `~/...` is resolved on the remote side.
- **Python**: remote interpreter name/path (default auto-detects
  `python3`, `python3.13`, ...).
- **mini-code command override**: leave blank for auto-detection.

SuperAgent uses the system `ssh` client with `BatchMode=yes`,
`ConnectTimeout=10`, `ServerAliveInterval=15`/`ServerAliveCountMax=3` and a
shared `ControlMaster` socket (`ControlPath` in `/tmp`), so multiple sessions
to one host reuse a single connection. How to run mini-code remotely is
probed once:

1. an installed `mini-code` executable;
2. an importable `python -m mini_code_cli` module;
3. an uploaded zero-dependency zipapp at
   `~/.local/share/superagent/mini_code.pyz`.

Click **Install mini-code** to package your local mini-code checkout into a
single-file zipapp and upload it with `ssh ... 'cat > …'`; mini-code has no
runtime dependencies, so this is all the remote host needs besides Python 3.
**Test connection** verifies SSH, the working directory and that mini-code
starts.

Each remote session spawns `ssh -T <options> <target> '<cd workdir && exec
mini-code --protocol --allowed-dir "$WD" ...>'`. Sessions are stored under the
remote host's `~/.cache/mini/sessions`, so the **Sessions** rail for that host
lists remote sessions too (via `mini-code --list-sessions`). If the SSH
connection drops, the chat automatically retries and resumes the remote
session with `--restore-session`.

Environment variables for a host (e.g. `MINI_CODE_API_KEY`) live in
`~/.config/superagent/config.json` under the host's `environment` mapping;
they are exported on the remote command line / passed in the local process
environment and are not returned by the API.

## Architecture

```
superagent/
  __main__.py    CLI: starts the local server and the native shell
  config.py      ~/.config/superagent/config.json (hosts, preferences)
  hosts.py       local / SSH spawn specs, SSH probe + ControlMaster options,
                 remote zero-dependency zipapp builder/uploader, session list
  protocol.py    NDJSON ProtocolConnection over a subprocess
  manager.py     Chat/Session manager: transcript/state snapshots, permissions,
                 command correlation, auto-reconnect, SSE fan-out
  server.py      ThreadingHTTPServer + SSE, token auth, static web UI
  shell.py       native window launchers (macOS WKWebView Swift shell,
                 pywebview, Chromium --app, browser fallback)
  web/           index.html, styles.css, app.js (vanilla ES module)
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
- Extra tools can be added to mini-code via `--tools-dir` (or host extra CLI
  args): `--tools-dir /path/to/tools` in a host's **Extra CLI args**. External
  tools use the same schema, permission, timeout and transcript pipeline as
  built-ins. MCP support is intentionally deferred.

## Tests

```bash
cd SuperAgent
python3.12 -m unittest discover -s tests -v
```

The test suite covers the HTTP API/SSE/auth, streaming chat flow, permissions,
cancel + auto-reconnect, external tool providers (via mini-code's tests),
zipapp building, and a simulated SSH host (a fake `ssh` binary executing the
remote command) including remote installation, probing and sessions. It uses
the sibling `mini-code-cli` checkout; tests skip or fail early if it is absent.

## License

AGPL-3.0-only, matching mini-code-cli (`LICENSE`).
