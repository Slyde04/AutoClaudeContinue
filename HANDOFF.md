# Handoff — AutoClaudeContinue v1.5.0

Workspace: `D:\Development\WorkFlows\AutoClaudeContinue`

## Goal

Ship **v1.5.0** with:

- Real ChatGPT desktop detection, chat selection, auto-send, and rate-limit banner parsing.
- Terminal-agent support: continue the current Windows Terminal chat, or restore a supplied session ID and send `continue`.
- Keep `Automatic` limited to Claude + ChatGPT. Terminal is explicit-only.
- Preserve the existing Tauri/Python architecture, Claude behavior, and portable build flow.

The release is implemented and built. Nothing is committed yet.

## Verified current state

- **160 tests pass** with `python -m unittest discover -s tests`. (`pytest` is not installed.)
- Sidebar detection is section-aware in `claude_uia.py` and `chatgpt_uia.py`: collapsed sections expand through the UIA ExpandCollapse pattern, chats nested under section lists are accepted, and section headers, menus, drag handles, and empty-state labels are excluded.
- Desktop UI polish is applied in `desktop/`: sentence-case labels, status app chip, quiet countdown placeholder, SVG icons, 12px minimum meta text, contrast-safe tokens, 1180px content cap, visible focus, themed selection/caret, and reduced-motion support. Verified at 940/1180/1920 in dark and light.
- `impeccable detect --changed` reports only the intentional 2px inset on segmented controls.
- Sidecar: `src-tauri\binaries\acc-backend-x86_64-pc-windows-msvc.exe`
- Installer: `src-tauri\target\release\bundle\nsis\AutoClaudeContinue_1.5.0_x64-setup.exe` (33,681,562 bytes / 32.12 MiB)
- Portable: `dist\AutoClaudeContinue-1.5.0-portable\` and `dist\AutoClaudeContinue-1.5.0-portable.zip` (34,428,315 bytes)
- EXE metadata reports `FileVersion` / `ProductVersion` **1.5.0** for both the shell and sidecar.
- `PORTABLE.txt` includes the Windows Terminal requirement.
- No `autoclaudecontinue` or `acc-backend` process is currently running.
- Old v1.2.0 install and old 1.2.0 portable artifacts still exist; do not confuse them with the 1.5.0 build.

Version bumped in: `autoclaude_continue/__init__.py`, `package.json`, `package-lock.json`, `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml`, `src-tauri/Cargo.lock` (app entry only), `version_info.txt`, `desktop/index.html`, `desktop/app.js`.

Uncommitted changes include the new files:

- `autoclaude_continue/terminal_uia.py`
- `tests/test_terminal_uia.py`
- `tests/test_sidebar_sections.py`

## Remaining work

1. **Smoke-test the packaged build**
   - Run the portable `AutoClaudeContinue.exe` (or the installer).
   - Check startup, tray icon, sidebar version `v1.5.0`, target switching, Terminal settings card, tab refresh, and settings persistence.
   - Confirm no stale `acc-backend` remains after quitting.
2. **Live sidebar-section check**
   - Synthetic tests model collapsed and nested sections. When Claude or ChatGPT has a real custom section open, confirm its header is skipped and its chats are listed.
3. **Live ChatGPT file/image test**
   - Text-only ChatGPT auto-send and chat selection were already verified; the test chat was deleted.
   - File/image chat was rate-limited until **2026-11-21 01:22**. That window has passed, so retest attachments if desired.
4. **Optional review before commit**
   - Review the v1.5.0 diff. The user asked to commit/push only when requested.
5. **Optional cleanup**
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
- ChatGPT composer is named `Ask ChatGPT`; the send button is `Send`. Chat selection takes ~5.5s, send ~12.8s.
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
