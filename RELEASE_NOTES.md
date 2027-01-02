**AutoClaudeContinue 1.7.0** is a desktop UI/UX and reliability overhaul: a clearer Home/Tasks/Settings/About layout, safer Quick Send and queue actions, a clearer permission assistant, and accessibility improvements including a System/OpenDyslexic font choice.

**Highlights**

- **Clearer desktop layout:** compact Home overview, Tasks as the main working area, grouped Settings cards, and a practical About page. The Current task card and its action area are hidden when there is no task, and only valid actions for the task's status are shown.
- **Safer Quick Send and queue actions:** Send now names the destination and confirms once, disables while sending, reports only that the request was accepted, and restores on failure. It is blocked while automation is paused or Dry run is on. Duplicate clicks are guarded, and the backend now refuses dry-run sends as an extra safeguard.
- **Better task editor:** Basics, Message, Attachments, and collapsed Schedule & advanced sections; persistent labels, inline validation, dirty-cancel confirmation, safe Markdown toolbar/preview, attachment metadata badges, and reliable scrolling.
- **Permission assistant polish:** starts OFF after restart and after resuming from global pause; explicit observed-button selection before adding an allowlist rule; allowlist list with revoke; history clear; target clear/reselect; preview-only mode still never clicks.
- **Accessibility and appearance:** System UI font is the default with optional OpenDyslexic (saved in settings), keyboard-operable switches and segmented controls, visible focus, larger hit targets, reduced-motion support, and a contained logo. No backdrop filters, `will-change`, or infinite CSS animations.
- **Reliability:** network/server failures show truthful errors and restore controls; task drafts are preserved when saving fails; update checks prevent duplicate requests; update download and SHA-256 verification behavior is unchanged.

**Downloads**

- `AutoClaudeContinue_1.7.0_x64-setup.exe` — Windows installer (recommended).
- `AutoClaudeContinue-1.7.0-windows-x64.zip` — portable build; extract and run `AutoClaudeContinue.exe`.
- `AutoClaudeContinue-1.7.0-source.zip` — tagged source tree.

**Notes**

- Existing builds with the in-app updater (1.5.0 or newer) are offered 1.7.0 automatically. Updates still download and install only after you click Update.
- Backend safety guarantees are preserved: fail-closed sending, queue/idempotency safeguards, privacy-safe queue snapshots (no prompt bodies or attachment paths in logs/events), and the permission policy.
- Native non-image uploads still require manual attach or terminal path mode. Real provider sends and Tauri-only native file pickers/installer relaunch are not exercised by automated/headless verification.
- Requires Windows 10 or 11 with the WebView2 runtime.
- Licensed for noncommercial use only. See `LICENSE` in the source ZIP.
