# The Solar palette

SuperAgent has two themes, both defined as CSS custom properties in
[`superagent/web/styles.css`](../superagent/web/styles.css):

- **Solar Light** (`:root`) — warm paper surfaces, deep teal accent.
- **Solar Night** (`@media (prefers-color-scheme: dark)` and
  `[data-theme="dark"]`) — dark red-brown surfaces, ember accent.

`System` (the default, `data-theme` unset) follows the operating system.

## Core colours

| Token | Solar Light | Solar Night | Used for |
| --- | --- | --- | --- |
| `--bg` | `#f7f6f2` | `#140c0b` | window + top bar background |
| `--bg-elevated` | `#ffffff` | `#1c1210` | modals, cards |
| `--sidebar-bg` | `#efede7` | `#0e0807` | session rail |
| `--panel` | `#ffffff` | `#1c1210` | drawers, prompt cards |
| `--code-bg` | `#f1efe9` | `#100908` | code blocks |
| `--border` | `#e3e0d7` | `#2d1b17` | hairline borders |
| `--border-strong` | `#cfc9bc` | `#472a23` | hover / focus borders |
| `--text` | `#1c1e21` | `#f4e8e2` | body copy |
| `--text-soft` | `#40444a` | `#dcc6bd` | secondary copy |
| `--muted` | `#6c7077` | `#aa9187` | labels, meta |
| `--faint` | `#969aa1` | `#7c6258` | disabled, hints |
| `--accent` | `#0f766e` | `#e8704f` | primary actions, the crescent mark |
| `--accent-hover` | `#0b5f59` | `#f58c6b` | accent hover |
| `--accent-soft` | `rgba(15,118,110,.10)` | `rgba(232,112,79,.15)` | accent washes |
| `--user-bg` | `#e9ebe6` | `#271815` | user message bubbles |
| `--danger` | `#b42318` | `#ff6f61` | errors, DENY |
| `--warn` | `#a15c07` | `#f2b45f` | warnings, ASK |
| `--ok` | `#067647` | `#9ccf87` | success |
| `--info` | `#175cd3` | `#e6b37a` | informational notes |

The accent carries the theme's name: **teal** by day, **ember** by night. The
crescent logo (favicon, sidebar brand, About panel, app icon) inherits it via
`currentColor`.

## The native window chrome

The macOS `WKWebView` shell (`superagent/shell.py`) paints its title bar with
`--bg` so the window chrome matches the page instead of showing the system grey:

- the window is created with `titlebarAppearsTransparent = true` and a Solar
  light background, and
- on every `applyTheme()` the web UI posts
  `{theme: "light" | "dark", background: "<--bg>"}` to the `theme` script
  message handler, which sets `window.backgroundColor` and
  `NSAppearance(named: .aqua / .darkAqua)` (so the traffic lights and title text
  keep contrast).

Anything that changes `--bg` therefore moves the title bar with it — there is no
second place to edit. `window.matchMedia("(prefers-color-scheme: dark)")` is
watched so *System* repaints the chrome when the OS appearance changes.

## Adding or changing a colour

1. Edit the token in **both** blocks of `styles.css` (`:root` and the dark
   media query); a token present in only one theme silently falls back to the
   light value in the other.
2. Never hard-code a hex in a component rule — use the token, or the theme stops
   matching.
3. If the new colour is part of the app's core surface, add it to the table
   above.
