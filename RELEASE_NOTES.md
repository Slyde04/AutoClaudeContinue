**AutoClaudeContinue 1.6.0** adds a reliability and performance overhaul, a multi-task tray, an optional permission assistant, and verified in-app updates.

**Highlights**

- **In-app updates:** the app checks the official GitHub release feed after startup and every 6 hours. Nothing downloads or installs until you click Update; the installer is checked against the release's size and SHA-256 digest before the app restarts into it.
- **Safety and reliability:** no sends on startup or window discovery, a global pause kill switch, persisted run state that prevents duplicate sends, review-required handling for ambiguous submissions, fail-closed window identity checks, header-only loopback API auth, and prompt-free queue/activity logs.
- **Task tray:** queue multiple tasks in priority order (drag to reorder; the top task runs first), attach images, and compose prompts with Markdown toolbar/buttons and a safe local preview.
- **Permission assistant (opt-in, off by default):** preview-only mode, allow/block rules, dangerous actions always blocked, and UI Automation button clicks only after dialog ownership is rechecked.
- **Performance:** faster UI Automation scanning, lower idle CPU (removed infinite CSS animations), stricter rate-limit evidence classification, and mixed image/document/code attachment validation.

**Downloads**

- `AutoClaudeContinue_1.6.0_x64-setup.exe` — Windows installer (recommended).
- `AutoClaudeContinue-1.6.0-windows-x64.zip` — portable build; extract and run `AutoClaudeContinue.exe`.
- `AutoClaudeContinue-1.6.0-source.zip` — tagged source tree.

**Notes**

- Existing local builds that include the in-app updater (1.5.0 or newer) are offered 1.6.0 automatically.
- Native non-image uploads still require manual attach or terminal path mode. The permission assistant was verified with unit/fixtures; no live permission prompt was clicked during release verification.
- Requires Windows 10 or 11 with the WebView2 runtime.
- Licensed for noncommercial use only. See `LICENSE` in the source ZIP.
