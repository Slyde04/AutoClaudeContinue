# Handoff — AutoClaudeContinue v1.5.0

Workspace: `D:\Development\WorkFlows\AutoClaudeContinue`

## 2026-12-24 refresh (v1.5.0 re-release)

Shipped on top of v1.5.0 (version stays 1.5.0; tag and GitHub release assets
were refreshed):

- **Claude window discovery fixed.** Claude now titles its window
  `<open chat> — Claude`, so `find_window()` in `autoclaude_continue/claude_uia.py`
  now matches `Claude` anywhere in the window title instead of requiring it as
  a prefix. Regression test `test_chat_titled_window_is_the_app` added in
  `tests/test_window_discovery.py`. Live `python -m autoclaude_continue
  --diagnose claude` found the window, parsed the reset time, and listed 24
  sidebar chats.
- **Desktop UI revamp** (`desktop/index.html`, `desktop/styles.css`, plus
  bundled `desktop/assets/SpaceGrotesk-latin.woff2` and
  `desktop/assets/SpaceGrotesk-OFL.txt`):
  - "Aurora glass" dark theme and "Porcelain" light theme with an
    indigo/violet accent, ambient orbs, glass sidebar/cards, brand badge, and a
    glowing status/countdown hero.
  - Body copy stays OpenDyslexic3; headings, labels, timers, and numerics use
    locally bundled Space Grotesk (weight 500–700, no network requests).
  - Uiverse-inspired controls: segmented target/scale switchers, squishy
    switches, glass primary button with light sweep, pill selects/inputs,
    attachment rows, activity timeline, settings cards, creator/links/license
    panels, dialog, and toast.
  - All existing IDs, `data-*` attributes, classes, and `app.js` behavior were
    preserved; no `app.js` changes were needed. Status color utilities were
    moved after component styles so `text-green`/`text-orange`/`text-blue`
    also apply to `.muted-note`, `.page-note`, and `#status-state`.
  - Responsive: settings rows stack at ≤1000px; verified 940×600, 1080×742,
    and 1920×1080 in both themes with zero horizontal overflow via
    agent-browser. `prefers-reduced-motion`, focus-visible outlines, and the
    existing interface scale behavior are kept.
  - README updated to describe the two bundled typefaces.
- **Verification**: 176 unit tests pass (`python -m unittest discover -s
  tests`). Browser preview tested navigation, theme, target/terminal card,
  switches, scale, presets, attachments add/remove/empty, activity, and the
  license dialog with no console errors.
- **Build (2026-12-24 04:46)**: `build.ps1` succeeded; installer
  `AutoClaudeContinue_1.5.0_x64-setup.exe` (33,717,789 bytes), portable
  `dist\AutoClaudeContinue-1.5.0-portable.zip` (34,466,736 bytes), sidecar
  `acc-backend.exe` (31,293,807 bytes). Both shell and sidecar report
  FileVersion/ProductVersion 1.5.0.
- **Packaged smoke test** (temporary APPDATA, detection off, live config
  untouched): the portable exe opened the new Home UI with the bundled fonts in
  WebView2; Settings listed 24 live Claude chats; selecting Terminal showed the
  Terminal card and hid the Chat row; switching back saved ("Saved just now" in
  green); light theme toggled and persisted to the temporary config; and
  `acc-backend.exe` exited within 5 seconds after the shell was stopped.
- **Release**: `main` and tag `v1.5.0` moved to the refresh commit; the
  existing GitHub release v1.5.0 (Latest) assets were rebuilt and replaced:
  `AutoClaudeContinue_1.5.0_x64-setup.exe`,
  `AutoClaudeContinue-1.5.0-windows-x64.zip`, and
  `AutoClaudeContinue-1.5.0-source.zip`. Tag-triggered workflow 421831936 was
  disabled during the tag force-push and re-enabled afterward.
- The live app was stopped for the rebuild and relaunched from the new portable
  folder with the real `%APPDATA%\AutoClaudeContinue\config.json` unchanged.

## Goal

Ship **v1.5.0** with:

- Real ChatGPT desktop detection, chat selection, auto-send, and rate-limit banner parsing.
- Terminal-agent support: continue the current Windows Terminal chat, or restore a supplied session ID and send `continue`.
- Keep `Automatic` limited to Claude + ChatGPT. Terminal is explicit-only.
- Preserve the existing Tauri/Python architecture, Claude behavior, and portable build flow.

v1.5.0 is committed as `677a487` (not pushed). Post-release UIA fixes are
uncommitted; the portable/installer artifacts were rebuilt from that working
tree on 2026-12-06 15:26.

## Verified current state

- **175 tests pass** with `python -m unittest discover -s tests`. (`pytest` is not installed.)
- Sidebar detection is section-aware in `claude_uia.py` and `chatgpt_uia.py`: collapsed sections expand through the UIA ExpandCollapse pattern, chats nested under section lists are accepted, and section headers, menus, drag handles, and empty-state labels are excluded.
- `_expand_collapsed_sections` now expands only section headings (`_lvj0sd` on Claude, `group/section-toggle` on ChatGPT). It previously invoked the disclosure pattern on every "More options for ..." row button, which opened a row menu and hid the sidebar from UIA. Live-verified on both apps: no menus open, and Claude lists 18 chats / ChatGPT lists 15 (was 3).
- ChatGPT chat listing now walks the detected sidebar subtree instead of the whole window. This includes chats near the top that the old `window top + 300px` cutoff dropped, and it still excludes the main-pane action buttons. `Claim offer` was added to the toolbar-title exclusions so the home screen reports no chat title.
- Claude live: `select_chat("Contoso analytics")` succeeds; the full sidebar list is populated. The previously configured chat `Data analysis project setup` **no longer exists** — Claude's Active, Shared, and Archived tabs and the activity search all confirm it. The app config (`%APPDATA%\AutoClaudeContinue\config.json`) was updated to `chat_name = "Contoso analytics"` on 2026-12-06 15:22.
- `select_chat` now clicks the chat row's inner hyperlink and calls `ScrollItemPattern.ScrollIntoView()` when the row sits outside the sidebar rect. Previously it could click stale off-screen coordinates, producing `Clicked '...', but Claude did not open that chat`. Live-verified with two consecutive switches (9.8–17s each).
- Claude live: `send_message("continue")` posted the message into `Contoso analytics` while the free-message banner was active. The banner blocks Claude's reply, not the submit. One test message was added to that chat on 2026-12-06 ~02:22.
- ChatGPT live: `select_chat` works for both a normal chat and a chat inside a previously collapsed section (about 10s each). Home-screen `_toolbar_title` now returns `""` instead of `"Claim offer"`.
- Desktop UI polish is applied in `desktop/`: sentence-case labels, status app chip, quiet countdown placeholder, SVG icons, 12px minimum meta text, contrast-safe tokens, 1180px content cap, visible focus, themed selection/caret, and reduced-motion support. Verified at 940/1180/1920 in dark and light.
- `impeccable detect --changed` reports only the intentional 2px inset on segmented controls.
- Packaged smoke test (2026-12-06 15:27, detection disabled so nothing was sent): the portable exe reports version 1.5.0, the main window renders the Home screen, `acc-backend.exe` and WebView2 start as child processes, and the backend exits within a few seconds when the shell is stopped. The smoke test restored the config afterwards.
- Sidecar: `src-tauri\binaries\acc-backend-x86_64-pc-windows-msvc.exe`
- Installer: `src-tauri\target\release\bundle\nsis\AutoClaudeContinue_1.5.0_x64-setup.exe` (33,690,948 bytes / 32.13 MiB)
- Portable: `dist\AutoClaudeContinue-1.5.0-portable\` and `dist\AutoClaudeContinue-1.5.0-portable.zip` (34,438,546 bytes)
- EXE metadata reports `FileVersion` / `ProductVersion` **1.5.0** for both the shell and sidecar.
- `PORTABLE.txt` includes the Windows Terminal requirement.
- No `autoclaudecontinue` or `acc-backend` process is currently running.
- Old v1.2.0 install and old 1.2.0 portable artifacts still exist; do not confuse them with the 1.5.0 build.

Version bumped in: `autoclaude_continue/__init__.py`, `package.json`, `package-lock.json`, `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml`, `src-tauri/Cargo.lock` (app entry only), `version_info.txt`, `desktop/index.html`, `desktop/app.js`.

Uncommitted work since `677a487`:

- `autoclaude_continue/claude_uia.py` — split limit-banner joining, section-header-only expansion, and the scroll-into-view/link click path for chat rows.
- `autoclaude_continue/chatgpt_uia.py` — sidebar-subtree chat listing, ChatGPT section headings, and the `Claim offer` title exclusion.
- `tests/test_claude_limit_detection.py`, `tests/test_sidebar_sections.py` — regression coverage (175 tests total).
- `HANDOFF.md` — this file.

## Remaining work

1. **Finish the packaged UI smoke test**
   - Startup, Home render, version, and backend cleanup are verified.
   - Still worth checking: tray icon/menu, target switching, chat picker contents, Terminal settings card, tab refresh, and settings persistence.
2. **Optional ChatGPT send test**
   - Text-only ChatGPT selection is verified. A live send was not attempted to avoid disturbing the open conversations; test when a disposable chat is available.
3. **Optional review before commit**
   - Review the full diff since `677a487`. The user asked to commit/push only when requested.
4. **Optional cleanup**
   - The PyInstaller build warns that `UIAutomationClient_VC140_X86.dll` / `X64.dll` are not found, but the sidecar was built and live UIA tests passed. Treat as benign unless the packaged app fails to read UIA trees.

## Important implementation context

- Terminal adapter: `autoclaude_continue/terminal_uia.py`
  - Finds Windows Terminal via `CASCADIA_HOSTING_WINDOW_CLASS` (plus conhost/mintty candidates).
  - Reads the buffer through UIA `TextPattern`; polls without taking focus.
  - Detects processing via `esc interrupt` and similar status-line markers; refuses to send while processing.
  - Detects terminal limits (`429 Too Many Requests`, quota/rate-limit messages) and reuses `rate_limit.py` reset parsing.
  - Current-tab mode pastes the message into the selected tab.
  - Session mode: if the terminal is at a shell prompt, pastes the restore command there; otherwise launches `wt.exe -w new powershell.exe -NoExit -Command <restore>`, waits for the agent UI, then pastes the message.
  - Default restore command: `opencode --session {session_id}`.
  - Terminal attachments are ignored with a log message.
- Terminal config fields: `terminal_title`, `terminal_tab`, `terminal_session_id`, `terminal_restore_command`, `terminal_working_dir`, `terminal_ready_seconds`.
- `Automatic` in `apps.py` returns only `(CLAUDE, CHATGPT)`; terminal is intentionally excluded from automatic scanning.
- `automator.py` passes config to config-aware adapters, uses `config.terminal_tab` for terminal selection, and skips the Claude probe for terminal targets.
- ChatGPT adapter: `autoclaude_continue/chatgpt_uia.py`; pause-banner context fix joins the reset headline to the longer limit text.
- Shared UIA snapshot now carries `raw_text` in `claude_uia.py`.
- Config reads with `encoding="utf-8-sig"` so PowerShell-written BOM configs are not silently ignored. Regression test added in `tests/test_config.py`.
- `__main__.py` includes Terminal in `--diagnose` (all) and supports `--diagnose terminal`. This is source-only; the packaged sidecar runs `server.main` and does not expose the diagnostic CLI.

## Live test context

- Windows Terminal title used earlier: `OC | Claude Desktop rate-limit auto-continue`
- Live opencode session used for terminal tests: look it up with `opencode session list` (the local test session was named around the `OC | Claude Desktop rate-limit auto-continue` terminal).
- Claude's limit banner appears as both `You are out of free messages until 3:00 AM` and `Your free messages return at 3:00 AM`; `scan_window` parses both. The banner does not disable submitting a message, only the reply.
- ChatGPT composer is named `Ask ChatGPT`; the send button is `Send`. Chat selection takes ~6–10s, send ~12.8s.
- ChatGPT home can expose a `Claim offer` promo button in the toolbar-title region; it is excluded from title detection.
- Claude's UIA tree is often sparse (about 120 nodes) right after focus changes. One `Esc` plus a 0.7–3s wait rebuilds it to ~1300+ nodes; `select_chat` and `send_message` need that full tree.
- `find_window()` can return a minimized ChatGPT at `(-32000, -32000, ...)`; restore/focus before using bounding rects.
- Do not run `wt --help`; it opens a Help tab. Close it with `Ctrl+Shift+W` if it happens.

## Useful commands

```powershell
# Tests
python -m unittest discover -s tests

# Rebuild everything
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1

# Inspect versions
(Get-Item 'src-tauri\target\release\autoclaudecontinue.exe').VersionInfo
(Get-Item 'dist\AutoClaudeContinue-1.5.0-portable\acc-backend.exe').VersionInfo

# Start the portable build
.\dist\AutoClaudeContinue-1.5.0-portable\AutoClaudeContinue.exe

# Source diagnostic
python -m autoclaude_continue --diagnose terminal
```

Browser preview (if UI verification is needed):

```powershell
$root = "$env:TEMP\opencode\acc-preview"
New-Item -ItemType Directory -Force -Path "$root\AutoClaudeContinue" | Out-Null
# Write config.json as UTF-8 without BOM (or rely on the utf-8-sig reader)
$env:APPDATA = $root
$env:PYTHONPATH = "$env:USERPROFILE\AppData\Roaming\Python\Python314\site-packages"
python -m autoclaude_continue.server --port 47999 --no-token --ui-dir desktop
```

Use the `agent-browser` skill for the preview. The config BOM issue is fixed, but using `UTF8Encoding($false)` still avoids surprises.

## Suggested skills for the next agent

- **agent-browser** — if doing the packaged-UI or browser-preview smoke test.
- **code-review** — review the v1.5.0 diff before the user asks for a commit.
- **diagnosing-bugs** — if the terminal or ChatGPT smoke test fails.
- **tdd** — if a smoke-test finding needs a regression test first.
