# Handoff — AutoClaudeContinue v1.7.0

Workspace: `D:\Development\WorkFlows\AutoClaudeContinue`

## 2027-01-02 UI/UX and reliability overhaul (fixes.md) — v1.7.0 release

Status: implemented, verified, and **released as v1.7.0** (commit `5ffbcb2`, annotated tag `v1.7.0`, GitHub release published 2027-01-02 via workflow run `53280107474`). Source frontend + headless Python sidecar were smoke-tested on a disposable temp APPDATA (`C:\Users\maysa\AppData\Local\Temp\opencode\acc-ia-smoke-2`, port 8791, `dry_run=true`, permission preview-only); the live app on the host was not replaced. Untracked `Overhaul.md`, `fixes.md`, and `acc-*.png` screenshots were left untouched/out of the release commit.

### What changed

- **Desktop IA:** `desktop/index.html` now has compact Home (status, overview, task tray, attention, activity, compact permission card, collapsed quick send/setup/rules/history), Tasks as the main working area, Settings in grouped two-column cards, and practical-first About. Legacy contract IDs/tokens and existing APIs/routes are preserved.
- **Shared pure UI logic:** new `desktop/ui-logic.js` (`globalThis.ACCLogic`) centralizes page metadata, per-status task actions, queue action plans/next-step text, queue form validation/dirty snapshots, attention guidance, and queue summary text; `tests/frontend_logic.test.js` + Python wrapper cover it.
- **Task/quick-send defects:** no-task Current task card and action area are hidden; only valid per-status actions render. Quick Send `Send now` is disabled with truthful titles during dry-run/global pause, guards in the handler, confirms destination, disables while pending, reports only that a send was requested, and restores on failure. Queue actions have duplicate-click guards; backend `POST /api/send`, `queue_action("send_now")`, and `Automator._tick` manual requests now refuse/block dry-run sends; dry-run queue preview truthfully emits `dry_run`.
- **Queue form/composer:** sections (Basics, Message, Attachments, collapsed Schedule & advanced), persistent labels, inline errors, dirty-cancel confirmation, internal form scroll with non-sticky footer, left-aligned text inputs; edit fetch includes attachment metadata (Missing/Unsupported/Image badges) without exposing queue prompt bodies or attachment paths in snapshots/events/logs; markdown toolbars/preview remain safe DOM-only.
- **Permission assistant:** starts OFF after restart; meta strip visibility fixed; observed prompt button selection never preselects; emergency pause shown only while watching; explicit scan/select/scope/confirm/enable/disable/emergency-pause/clear-target flows; seeded allowlist rule list + revoke; history clear; global pause leaves it OFF after resume; async busy guard.
- **Accessibility/visual:** system UI font default with opt-in OpenDyslexic persisted via backward-compatible `Config.font_family` (`system`/`opendyslexic`); switches expose `role="switch"`/`aria-checked` with Space/Enter; segmented controls expose `aria-pressed`; 36px+ hit targets (46×36 switch hit area); contained/non-distorted logo, no backdrop filters/infinite animations/will-change; Settings chat controls now wrap cleanly; text inputs left-aligned.

### Verification (2027-01-02)

| Check | Result |
| --- | --- |
| `python -m unittest discover -s tests` | **375 tests OK** (adds config/server/automator font+dry-run guards, desktop contracts, frontend logic wrapper) |
| `cargo test --manifest-path src-tauri\Cargo.toml` | **5 passed, 0 failed** |
| `node --test tests\frontend_logic.test.js` | **12 passed, 0 failed** |
| `node --check desktop\app.js` | OK |
| `python -m compileall -q autoclaude_continue tests` | OK |

**Browser smoke** (source frontend + `python -m autoclaude_continue.server --no-token --ui-dir desktop --port 8791`, temp APPDATA; `ACC_DISABLE_UPDATE_CHECK=1`; no real sends; permission preview-only true):

- Navigation/active state/page scrolling/focus, dialog Escape + backdrop + focus return, theme/font/scale persistence across reload/restart (font System ↔ OpenDyslexic, light/dark, scale 100).
- Quick Send: dry-run and paused states disable `Send now` with truthful titles; backend `/api/send` returns 400 and does not change message; config dry-run never opens composer/send. Draft autosave, presets, markdown toolbar/preview/XSS safety, attachments metadata/remove/add, provider note verified.
- Tasks: New task form opens reliably with healthy backend (original isolated-preview report was unavailable-backend state, not reproducible here); validation inline errors/focus, dirty-cancel confirm, API-failure preserves draft and restores submit; create/edit/duplicate/delete/complete/cancel/pause/resume/Up/Down/drag-drop reorder persisted after reload; order policy and auto-advance switches via Enter/Space update backend and persist; Send-now disabled in dry-run; history/details readable; duplicate-click guard and simulated network failure restore state without changing queue.
- Permission assistant: Reload/restart OFF, target scan/select/scope/confirm, meta strip shown, Space/Enter toggle, preview-only watching summary/emergency pause, target clear (confirm cancel/accept), no-target toggle reset, global pause/resume leaves OFF, clear history, seeded rule listed and revoked/persisted; backend refusals verified when no target. Observed prompt → add-rule live flow and target-window-loss live watcher were not triggered (no real permission dialog or closing a user window); backend tests cover policy/target loss and UI contracts cover the explicit selection behavior.
- About: update check duplicate clicks produce one request and restore on failure; current/latest version; data/log endpoint actions returned success on temp data (Explorer/editor may have opened on host temp files); link destinations YouTube/Discord verified; license dialog loads text, closes via button/Escape/backdrop, returns focus.
- Error/console: simulated `/api/detection`, `/api/update/check`, `/api/queue/action` network failures show error toasts and restore controls; clean reload produced zero page errors and zero console output; backend log had no tracebacks/500s; scan found no prompt bodies or attachments paths in logs/queue snapshots/events (full edit fetch intentionally returns stored prompt/attachment list).
- **Responsive/theme/font matrix:** all 16 combinations of 1200×900, 1000×700, 900×600, 760×600 × (dark/light) × (system/OpenDyslexic) audited with every page/disclosure + open queue form: zero document/body/page horizontal overflow, zero clipped controls, zero under-36px interactive controls, contained logo; sidebar rail switches at ≤860px. Screenshots saved as `acc-final-*.png` (Home/Tasks/new task/Settings/About; both themes/fonts; all sizes).
- **Not live-verified (limitations):** packaged Tauri/WebView2-specific native file/image pickers and cancellation, tray events, native zoom (`130%`/125% scale), packaged installer/update download/verify/install/relaunch, and true end-to-end provider sends/true result or queue Send-now confirm path (audit forbids real sends; dry-run/paused blocking, fetch-confirm simulation, backend guards, and tests cover what is safe). Live rate-limit countdown and identity-confirmation appearance were not triggered (covered by automator/contract tests). No GPU/animation issues observed; reduced-motion CSS remains.

### Release v1.7.0 (published 2027-01-02)

- Version bumped consistently to **1.7.0** (`package.json`, `package-lock.json`, `src-tauri/Cargo.toml`, `src-tauri/Cargo.lock`, `src-tauri/tauri.conf.json`, `autoclaude_continue/__init__.py`, `version_info.txt`, `desktop/app.js`, `desktop/index.html`); `RELEASE_NOTES.md` updated for 1.7.0.
- Local pre-release build: `powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1` built `AutoClaudeContinue_1.7.0_x64-setup.exe` and `dist\AutoClaudeContinue-1.7.0-portable.zip`; portable exes report FileVersion/ProductVersion `1.7.0`; packaged portable sidecar smoke (`...\smoke_portable_sidecar_170.py`, output `...\acc-release-smoke-170.json`) returned `version="1.7.0"`, auth enforced (401 without token), queue reorder/privacy intact, and `update_check` showed `up_to_date` vs latest 1.6.0 before publishing.
- First workflow run (`53279842978`) failed in `Run tests` on GitHub's Windows runner because its temp directory resolves through a junction, so attachment safety checks rejected test fixtures under `TemporaryDirectory()`. Fixed test-only (commit `5ffbcb2`) by placing attachment fixtures in a temporary directory under the repository path; tag `v1.7.0` was moved to `5ffbcb2` before any release existed. Workflow run `53280107474` then passed tests + build + publish (6m12s, success).
- Published release: https://github.com/Slyde04/AutoClaudeContinue/releases/tag/v1.7.0 — **Latest**, non-draft, non-prerelease, published `2027-01-02T09:50:27Z`; `main` at `5ffbcb2`, annotated tag `v1.7.0` pushed (`a986f1c5d8482fde089f75a487c7230a6fe0f326`).
- Published assets (from `gh release view` and unauthenticated `/releases/latest`):

| Asset | Bytes | GitHub SHA-256 digest |
| --- | ---: | --- |
| `AutoClaudeContinue_1.7.0_x64-setup.exe` | 24,016,717 | `sha256:3968d85ad909e47c7505036aae1e811abdfbf9d6bc3e3956db6e2df000e32962` |
| `AutoClaudeContinue-1.7.0-windows-x64.zip` | 25,002,227 | `sha256:8374d48e35910f3e93b5cf3a9052536a3db8708858d5650ee464cbdee5d697e7` |
| `AutoClaudeContinue-1.7.0-source.zip` | 7,909,096 | `sha256:911b4d086585cbce78f9a13191000c81a30074c050317da5e5f3ba1db268e254` |

- **Real autoupdate path verified** (`...\verify_real_update_170.py`, output `...\acc-real-update-verify-170.json`): `UpdateChecker(current_version="1.6.0")` returned `status="available"`, `latest_version="1.7.0"`, `asset_name="AutoClaudeContinue_1.7.0_x64-setup.exe"`, size 24,016,717, digest `sha256:3968…2962`; `download()` returned `status="ready"`, `downloaded=true` in 3.46 s, downloaded file 24,016,717 bytes with SHA-256 `3968d85a…2962` matching release digest, manifest written with version/asset/size/digest/release URL. `UpdateChecker(current_version="1.7.0")` returned `up_to_date`; `UpdateChecker(current_version="1.5.0")` also saw `available` for 1.7.0. Existing 1.5.0/1.6.0 builds with the in-app updater will offer 1.7.0 on the next background check (6-hour interval) or **Check for updates**; install still requires clicking **Update**, and live install/relaunch was not executed on the host app.
- **CI vs local build:** GitHub Actions produced different binary sizes/digests than the local build; the published workflow artifacts and their GitHub digests were verified via the updater download above. Local build artifacts remain only in ignored build/dist folders and were not uploaded.

## 2026-12-31 Stage B queue, Stage C permission assistant, task-tray UI, and v1.6.0 release

Status: implemented, verified, and **released as v1.6.0** (commit `a83c3a7`, tag `v1.6.0`, GitHub release published 2026-12-31). Release and live update verification are recorded below; the running 1.5.0 portable instance was left untouched.

### Stage B — multi-task queue

- `autoclaude_continue/queue.py`: persisted `queue.json` (schema v1, atomic replace + `.bak`), up to 100 jobs, prompt required (max 50k), names max 80 chars, per-job provider/chat/chat_id, prompt + continuation prompt, scheduling (`when_ready`/`manual`), completion policy (`after_submit` default / `after_response`), auto-continuation, max continuations/retries, attachment list, status transitions and per-job history.
- Privacy: queue snapshots/events expose only `prompt_hash`, hash-derived `prompt_label` (`Prompt <8 hex>`), attachment metadata/count and `attachment_manifest_hash` — never prompt bodies or attachment paths. Full prompt/attachment paths are returned only by `GET /api/queue/job?job_id=...` for editing. The queue file stays in the local app data dir, not in logs/activity.
- Scheduler: strict sequential by default (a stopped/paused job holds later jobs; top card runs first); `eligible_first` only takes effect with explicit `auto_advance=true`. `QueueStore.add_job` defaults to `completion_policy="after_submit"`.
- `automator.py` integration: queue candidates gated by verified target window, leases/mutex per window, kill switch pauses the queue and blocks sending; `SENDING` transition happens before irreversible send; ambiguous post-send outcomes become `NEEDS_USER_REVIEW` (monitoring only, never retried blindly); `request_send` only for sendable states; queue-send failures handled and recorded.
- Server routes: `GET /api/queue`, `GET /api/queue/job`, `POST /api/queue/action` (`add`, `edit`, `update`, `duplicate`, `pause`, `resume`, `cancel`, `complete`, `delete`, `reorder`, `send_now`), `POST /api/queue/dry-run`; `reorder` accepts `direction: up|down` or `index: N` (final slot index after removing the dragged job; out-of-range index is a no-op). Bootstrap/SSE include prompt-free queue snapshot and `queue` events.
- UI: task tray card list, summary/meta strip, next-step preview, add/edit form, status/priority badges, history, per-job actions.

### Stage C — guarded permission assistant (opt-in)

- `autoclaude_continue/permission_assistant.py`: pure policy + `PermissionStore` + runtime `PermissionAssistant`. Dangerous categories are blocked before the allowlist is consulted; override/instruction text is treated as `UNKNOWN` and asks the user; ownership/scope mismatch asks; preview-only mode records `would_approve` and never clicks; `handle_dialog` rechecks latest stop flags, fresh dialog state, and policy immediately before clicking. Runtime enabled/watching state is never loaded from disk (starts OFF). `stop_for_target_loss` records `outcome="stopped", reason="target_window_lost"` and disables watching. Global kill switch forces OFF and `set_enabled(True)` raises while paused.
- `autoclaude_continue/permission_uia.py`: window verification/listing and owned-dialog scanning; clicks only through UIA `InvokePattern` on a uniquely matching button after ownership recheck — never screen coordinates.
- Server: watch thread scans only while enabled/watching and target is live/verified; each open `(hwnd, fingerprint)` dialog evaluated once until closed/changed; snapshot key `permission`; replaceable event `permission_assistant`; `GET /api/permission`; `POST /api/permission/action` with `targets`, `confirm_target`, `clear_target`, `enable` (re-verifies live target via `target_still_valid`), `emergency_pause`, `add_rule`, `revoke_rule`, `clear_history`. Kill switch surfaces `state="paused"`, `paused_by="global_kill_switch"`, `enabled=false`; clearing the kill switch leaves the assistant OFF.
- UI: Permission assistant card with target selection/confirmation, enable switch, preview-only toggle, emergency pause, observed dialogs, allow/block rules, and history; displays `NEEDS_REVIEW/ask_user` etc. truthfully.

### Task tray + Markdown composer (requested UI)

- **New** replaces "Add job": `#queue-add-toggle` reads "New"; the task form opens above the card list, focuses the task name, and is titled "New task"/"Edit task"; button reads "Create task"/"Save changes". Copy is task-card oriented ("Task tray", "Top task runs first").
- Task cards remain cards: each is `draggable` with a drag handle `↕`; dragstart/dragover/drop use before/after midpoint detection with drop-marker classes, compute the final slot index, and call the existing `POST /api/queue/action` `reorder` with `index`. Up/Down buttons remain as accessible fallback. The top card shows a "Runs first" badge and order 1. Drag/drop messages respect the ordering policy (strict sequential says top task runs first; `eligible_first` says first eligible task runs first).
- **New chat destination**: form helper `#queue-use-current-chat` ("Use current / new chat") clears destination chat and chat ID and explains that the task will use whichever chat is open when it runs — open a new chat in the provider first. There is no provider create-new-chat API in this backend, so the app does not claim to create one.
- **Images**: `#queue-pick-images` ("Add images…") invokes Tauri `pick_images` (image filter: png/jpg/jpeg/webp/gif/bmp); existing files picker and "Use current attachments" remain. Image attachments auto-upload where supported; documents/code still pause the task for manual attach (same limitation as before).
- **Markdown composers** on `#message-box`, `#queue-prompt`, `#queue-cont-prompt`: toolbar with Bold, Italic, Heading, Bullet list, Numbered list, Inline code, Quote, and Preview toggle; `Shift+Enter` always inserts a plain newline; `Enter` in a bullet/numbered list continues the list (`- ` / `2. `) and clears the marker on an empty item; Enter elsewhere behaves normally. Preview is optional and updates while typing.
- **Safe Markdown rendering**: parser builds DOM via `createElement`/`textContent` only — no `innerHTML`, `outerHTML`, `insertAdjacentHTML`, or `document.write`. Supports headings, bold, italic, strikethrough, inline code, fenced code blocks, bullet/numbered lists, blockquotes, horizontal rules, and paragraphs; raw HTML is shown as literal text; only `http(s)` links render as anchors and they are non-navigating labels with the URL in `title` (no `href`, so `javascript:`/other schemes stay plain text). Preview is capped at 20,000 characters.
- All existing queue/API privacy and Stage B/C tests remain; no external/CDN assets and no infinite CSS animations were added.

### Verification (2026-12-31)

**Automated**

| Command | Result |
| --- | --- |
| `python -m unittest discover -s tests` | **360 tests OK** (15.85 s); adds `test_queue.py` (21 tests incl. reorder index semantics), `test_stage_b_automator.py`, `test_permission_assistant.py`, `QueueApiTests`/`PermissionApiTests` (including drag-slot reorder API test), and task-tray/Markdown desktop contracts |
| `cargo test --manifest-path src-tauri\Cargo.toml` | **5 passed, 0 failed** |
| `node --check desktop/app.js` | OK |
| `python -m compileall -q autoclaude_continue tests` | OK |

**Browser preview** (source backend, temp APPDATA `...\acc-preview-bc`, `detection_enabled=false`, `automation_paused=true`, `permission_assistant_preview_only=true`, 940×600, no token only for loopback preview):

- No page/console errors; `scrollWidth=clientWidth=940`; all three Markdown composers initialised (`data-md-ready="1"`).
- Created three tasks through the New form; cards showed draggable=true, order badges 1/2/3, and "Runs first" on the top card. `Use current / new chat` cleared destination and updated the hint; `Add images…` showed the desktop-only toast in browser preview.
- Reordering: synthetic DragEvent test moved Task Three before Task One → server order `[Task Three, Task One, Task Two]`; drop-after moved Task Three after Task Two → `[Task One, Task Two, Task Three]`. Real Chromium mouse drag (agent-browser drag from Task Two handle to Task One head) moved Task Two before Task One → `[Task Two, Task One, Task Three]`; order persisted after reload and in `GET /api/queue` (`priority_index` 0,1,2); "Runs first" moved to Task Two. Screenshots: `...\acc-task-tray-empty.png`, `...\acc-task-tray-three.png`, `...\acc-task-tray-new-top.png`, `...\acc-task-new-form.png`.
- Markdown keyboard: typing `- first`, Enter, `second`, Shift+Enter, `line two` in `#queue-prompt` produced `- first\n- second\nline two` (Enter continued bullet, Shift+Enter did not). Same Shift+Enter/list behavior confirmed in `#message-box`.
- Toolbar: bold wrapped selection (`hello **world**`), bullet/numbered/heading/quote prefix operations worked on multi-line selections.
- Preview: rendered `<h1>`, `<strong>`, `<em>`, `<ul>/<ol>/<li>`, inline `<code>`, fenced `<pre><code>`, `<blockquote>`, `<hr>`; raw `<script>…</script>` and `<img src=x onerror=…>` appeared as escaped text (0 script/img nodes, `window.__xss` undefined); `[safe](https://example.com)` became an anchor with no `href` and `title` URL; `[bad](javascript:…)` stayed literal text.

**Sidecar smoke of rebuilt 1.5.0 binary** (`...\smoke_sidecar_newui.ps1`, output `...\acc-sidecar-smoke-task-tray.json`; new sidecar `--port <free> --token …`, temp APPDATA, paused/detection off, update checks disabled):

- `ready=true`, unauthenticated `/api/bootstrap` → 401, version 1.5.0; bootstrap keys include `queue` and `permission`.
- Created 3 jobs via API; `reorder` index 0 → `[C,A,B]` with priorities `[0,1,2]`; index 2 → `[A,B,C]`; out-of-range index 99 unchanged. Queue responses omit prompt bodies; explicit job fetch returns the prompt; `GET /api/permission` reports `state="paused"`, `enabled=false`. Process tree stopped with no leftover.

**Build (v1.6.0)**

- Version bumped consistently to **1.6.0** (`package.json`, `package-lock.json`, `src-tauri/Cargo.toml`, `src-tauri/Cargo.lock`, `src-tauri/tauri.conf.json`, `autoclaude_continue/__init__.py`, `version_info.txt`, `desktop/app.js`, `desktop/index.html`). Full test suite re-run after the bump: **360 tests OK**; cargo **5 passed**; `node --check` and `compileall` OK.
- `powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1` succeeded (exit 0). Because the portable output is versioned `AutoClaudeContinue-1.6.0-portable`, it built alongside the still-running 1.5.0 portable instance (PID 19080 + backend PIDs 3696/5068) without touching or stopping it; no live `%APPDATA%` data was read or written.
- Earlier leftover smoke sidecars (`acc-backend-x86_64-pc-windows-msvc.exe --token smoke-task-tray-token`, PIDs 1280/5524/26316/20548) were stopped; only the user's live 1.5.0 processes remain.
- `package-lock.json` changes only the two version fields (no dependency changes).
- `.github/workflows/release.yml` was stale (built the legacy CustomTkinter app and would have hijacked a tag push); it now builds the Tauri app, NSIS installer, and portable zip on manual `workflow_dispatch` for an existing tag and publishes the three release assets. `RELEASE_NOTES.md` is the release body source.

Built v1.6.0 artifacts:

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `src-tauri\target\release\autoclaudecontinue.exe` (same bytes as portable copy) | 10,567,680 | `6DF5FF748287FDD9101C151D029A53B96DADD93A4004A45D5C1BC100284FDC41` |
| `src-tauri\binaries\acc-backend-x86_64-pc-windows-msvc.exe` (same bytes as portable `acc-backend.exe`) | 31,515,213 | `A038FE0CB6A0E9DA960EF776FEA281406EDF37F88607EB5F6120CB5F384014B9` |
| `src-tauri\target\release\bundle\nsis\AutoClaudeContinue_1.6.0_x64-setup.exe` | 34,009,842 | `3783BAEC053D20E82CE147BFF9DD3DCCBF94425A73B20FF23DC12D1277C9260B` |
| `dist\AutoClaudeContinue-1.6.0-portable.zip` | 34,762,681 | `6DEBA09D501C45E29A53042DA903DB194B2025AB73CAD54A6E2BF310B8049842` |

Both portable exes report FileVersion 1.6.0 / ProductVersion 1.6.0.

**Portable sidecar smoke (v1.6.0)** (`...\smoke_portable_sidecar_160.py`, output `...\acc-release-smoke-160.json`; `dist\AutoClaudeContinue-1.6.0-portable\acc-backend.exe --port <free> --token …`, temp APPDATA, paused/detection off, update checks disabled):

- `ready=true`; unauthenticated `/api/bootstrap` → 401; authenticated `/api/bootstrap` → 200 with `version="1.6.0"`, `automation_paused=true`, `detection_enabled=false`, `permission.state="paused"`, initial update state `idle`.
- Created 3 queue jobs; reorder `index:0` moved the third to the top (`[Three, One, Two]`, priorities `[0,1,2]`); queue snapshot contained no prompt bodies.
- Live `POST /api/update/check` before publishing v1.6.0 returned `status="up_to_date"`, current `1.6.0`, latest `1.5.0`; after publishing, the same check returned `up_to_date`, current/latest `1.6.0`; process tree exited and no test sidecars remain.

**Release v1.6.0 (published)**

- Commit `a83c3a7` pushed to `main`; annotated tag `v1.6.0` pushed; GitHub release published 2026-12-31T15:19:39Z as **Latest** (non-draft, non-prerelease): https://github.com/Slyde04/AutoClaudeContinue/releases/tag/v1.6.0
- `.github/workflows/release.yml` is manual `workflow_dispatch` for an existing tag (tests + `build.ps1` + package/publish); pushing the tag did not trigger the old legacy workflow.
- Published assets (verified via `gh release view` and unauthenticated `/releases/latest`; GitHub `digest` values match the local build):

| Asset | Bytes | GitHub SHA-256 digest |
| --- | ---: | --- |
| `AutoClaudeContinue_1.6.0_x64-setup.exe` | 34,009,842 | `sha256:3783baec053d20e82ce147bff9dd3dccbf94425a73b20ff23dc12d1277c9260b` |
| `AutoClaudeContinue-1.6.0-windows-x64.zip` | 34,762,681 | `sha256:6deba09d501c45e29a53042da903db194b2025ab73cad54a6e2bf310b8049842` |
| `AutoClaudeContinue-1.6.0-source.zip` | 7,885,475 | `sha256:4b9f9c6ed6b90450120f073c05ea6d7ed674f2ca8f46384a8fceb414998f2960` |

- **Real autoupdate path** (`...\verify_real_update_160.py`, output `...\acc-real-update-verify-160.json`, temp data dir): `UpdateChecker(current_version="1.5.0")` checked the live GitHub API and returned `status="available"`, `latest_version="1.6.0"`, `asset_name="AutoClaudeContinue_1.6.0_x64-setup.exe"`, size 34,009,842, digest `sha256:3783…6b`. `download()` returned `status="ready"`, `downloaded=true` in 5.68 s; the downloaded installer is 34,009,842 bytes with SHA-256 `3783…6b` matching the release digest and local installer, and `verified_update.json` contains the matching version/name/size/digest/release URL. `UpdateChecker(current_version="1.6.0")` and the portable sidecar `/api/update/check` return `up_to_date` with latest `1.6.0`.
- Note: the first unauthenticated `/releases/latest` request immediately after publishing briefly returned cached v1.5.0; a retry returned v1.6.0. The app's startup/6-hour check retries normally.
- The user's running portable 1.5.0 instance was left untouched. Its shell/backend hashes (`4B11E468…BD99` / `3FB2293A…3004`) match the Stage A 1.5.0 build that includes the in-app updater, so it will show v1.6.0 on the next background check or when the user clicks **Check for updates** (portable 1.6.0 was built alongside it in a separate folder).
- **Live install/relaunch was not executed** on the user's running app: Tauri `install_update` (`/S /R /UPDATE` spawn, quit, backend restart on failure) remains covered by Rust unit tests and code review only; the real release check, download, SHA-256 verification, and manifest path were executed against the published installer.

**Not verified for this build (truthful)**

- **Packaged app smoke** (portable shell + WebView2 + new sidecar with temp APPDATA) was **not run** for 1.6.0 because the user's live 1.5.0 portable instance is still running; Tauri's single-instance plugin would hand a second launch to the live window. The rebuilt sidecar was smoke-tested directly, and the frontend source was verified in Chromium; the Tauri shell/WebView2 UI for the task tray/Markdown UI remains unverified in a packaged window.
- **Image picker (`pick_images`)** is wired and its command exists in `src-tauri/src/main.rs`, but the native file dialog was not exercised in the packaged app; browser preview only confirms the graceful "available in the desktop app" toast.
- **Native non-image uploads** remain images-only for Claude/ChatGPT; documents/code still require manual attach or terminal path mode (unchanged limitation).
- **Live provider actions** (sends, permission dialog handling, UIA upload, real new chat creation) were not run. Permission assistant behavior is covered by unit/fixture tests and static server wiring only; no real permission prompt was clicked. The backend has no provider "create new chat" action; the UI helper only targets the chat that is open when the task runs.
- **HKCU Run**: the live portable instance itself removed the legacy debug autostart entry at startup (see `%APPDATA%\AutoClaudeContinue\shell.log`, 2026-12-30 1:25:16 PM); no startup entry was restored or changed in this pass.

### Files (2026-12-31 work)

- Added: `autoclaude_continue/queue.py`, `autoclaude_continue/permission_assistant.py`, `autoclaude_continue/permission_uia.py`, `tests/test_queue.py`, `tests/test_stage_b_automator.py`, `tests/test_permission_assistant.py`.
- Modified for Stage B/C + task-tray UI: `automator.py`, `server.py`, `config.py`, `desktop/index.html`, `desktop/app.js`, `desktop/styles.css`, `tests/test_desktop_contract.py`, `tests/test_server.py`, `tests/test_queue.py`. (Stage C server tests live in `tests/test_server.py` `PermissionApiTests`.)

## 2026-12-30 Stage A reliability/performance overhaul + in-app updater (uncommitted)

Status (historical, superseded by the 2026-12-31 v1.6.0 release work above): implemented and verified locally; version stayed 1.5.0 during that pass; changes were uncommitted on top of `7e43cbb` on `main`.

### Fixed bugs and root causes

| Problem | Root cause | Fix |
| --- | --- | --- |
| Unsolicited send after startup/window open | `automator.py` started with `_probe_pending = True`, re-armed it when Claude opened, and ran the normal `_send_continue` path | Removed the startup/open send probe. `claude_dev_mode` is still accepted in config for migration and now only gates the dev hint text; it never triggers a send. Passive detection only; UI states “Limit status unknown until a send is attempted”. |
| Duplicate sends after restart/crash | `_answered`, `_last_sent`, pending limit and retry state were process-local memory only | Added `autoclaude_continue/run_state.py`: atomic, versioned (`schema_version: 1`) `run_state.json` in the app data dir with a backup, validated `TaskStatus` transitions, per-task history, prompt-free records (hashes/identities only), startup reconciliation and explicit reviewed resume. |
| Ambiguous/crashed submission retried blindly | Send failures could fall back into the pending/schedule loop | Send result is three-way (confirmed / submitted-unconfirmed / failed); ambiguous exceptions move the task to `NEEDS_USER_REVIEW`; clean non-submissions clear `submission_attempted`. Confirmed sends are never repeated; manual sends supersede other unsubmitted tasks. |
| Stale/new-episode sends | Dedup was keyed only by app/reset episode; old tasks could be forgotten across limit windows | Active task lookup/re-use is keyed to provider + chat + message hash + attachment manifest hash; completed/cancelled/paused/needs-review/manual-intervention states block across new limit windows; active tasks are re-keyed on episode change rather than duplicated. |
| Manual user action ignored or overwritten | No reliable comparison of chat/composer/conversation state, or it marked a chat switch as “answered” | Composer edits, chat switches, manual submissions, manual completion and busy responses pause/mark the affected task `needs_user_review`; chat-switch baseline no longer sets `_answered`; busy app defers without sending or clicking; takeover/cancel/mark-complete/resume-reviewed controls added. |
| Unverified window identity treated as match | `process_info.window_belongs_to()` fell back to accepting unreadable process identity | Identity verification is fail-closed: PID + executable + HWND, cached 30 s and invalidated on change; unreadable/mismatched windows report `unverified` and block automation until explicit one-session `confirm_window_identity` (which refuses a readable clearly-different executable). |
| Global pause did not stop everything | Pause semantics were split across paths | `automation_paused` is a persisted global kill switch: blocks all automation including Send now, cancels schedules, moves pending work to PAUSED, and only explicit resume clears it; individually paused/taken-over tasks are not auto-resumed when global pause clears. Read-only Check status remains available. |
| Local API exposed token in URLs and allowed broad origins | `EventSource` cannot send headers, so the token was in query strings; CORS was permissive with wildcard/private-network access | Header-only `X-ACC-Token` auth; strict loopback Host validation; only Tauri/loopback origins; no wildcard/private-network CORS; `--no-token` is an explicit local preview opt-in. Frontend uses authenticated fetch-streaming SSE; thumbnails/license fetched with headers; SSE hub queues are bounded/coalesced and cleaned up on teardown. |
| Unsafe/opaque attachment handling | Image-only clipboard workflow with no mixed-file validation or capability reporting | `attachments.py` validates mixed images/documents/code (extensions, existence, size/count, canonical path containment, symlinks/traversal rejected) and returns metadata/provider warnings without reading/executing contents. Automatic native upload remains images-only; non-image files pause the task for manual attach, or use terminal’s explicit “include file paths” mode with quoting. |
| Transcript/limit false positives | Broad regex/raw-text matching could treat transcript or sidebar mentions as actionable rate limits | `rate_limit.py` classifies evidence by source/confidence (provider banner/modal/toast/status region/terminal output vs transcript/sidebar/settings); transcript mentions yield only non-actionable “Possible limit — verify manually” and never schedule/send; past reset timestamps do not loop; diagnostics carry source/rule/confidence without prompt bodies. |
| Idle CPU burned by the frontend | Baseline measured the WebView2 GPU process at ~17–18% of one core (~4.8% machine CPU) continuously while idle. `desktop/styles.css` had three full-screen 460–660 px aurora orbs animating on `will-change: transform` and status dots breathing in an infinite loop | Removed all infinite CSS animations and `will-change` GPU layers; aurora orbs remain as static gradient decoration and one-shot page/dialog transitions are kept. Contract regression test `test_no_continuous_css_animations_while_idle` forbids `drift-*`/`dot-breathe`/`infinite` animations. Packaged idle WebView2 GPU-process CPU fell to ~0.15–0.23% of one core across the 15-min run (~0.49% in an earlier 60 s check; see metrics below). |
| Slow idle/scan/UIA polling | Repeated full tree walks, O(n²) grouped-limit bounding-box recomputation, whole-tree transcript regex scans, per-pattern regex iteration | Cached `_TextGroup` bounds + early exit, recent 120-node reverse possible-limit window shared by Claude/ChatGPT, combined precompiled `_ANY_LIMIT_RE`, adaptive/slow passive polling, verified snapshot reuse in sends, visibility-aware countdown, incremental DOM/cached thumbnails, bounded SSE. |

### In-app update (new request)

Automatic **check** (no silent download/install), explicit update button, verified install:

- `autoclaude_continue/updater.py`: checks `https://api.github.com/repos/Slyde04/AutoClaudeContinue/releases/latest` (stable releases only), requires the exact installer asset `AutoClaudeContinue_<version>_x64-setup.exe`, a strict `https://github.com/Slyde04/AutoClaudeContinue/releases/download/...` URL, a `sha256:` asset digest, a plausible size (≤150 MB), and bounded/sanitized release notes.
- Background check starts 2 s after backend start and repeats every 6 h. Disable with `ACC_DISABLE_UPDATE_CHECK=1` (also `true`/`yes`). Download happens only on explicit user click (`POST /api/update/download`), verifies size and SHA-256 streaming, stores under `<data_dir>/updates/`, and writes `verified_update.json` atomically (`version`, `asset_name`, `asset_size`, `asset_digest`, `release_url`). Errors are safe strings (no local paths/host details). Update checking never touches the automator or sends anything.
- `POST /api/update/check` → `{"ok": true, "update": state}`; SSE `type: "update"` and bootstrap `update` keep the UI current. UI: Home `#update-banner` (version + Update button) and Misc `#update-card` (`#update-current`, `#update-latest`, `#update-status`, `#update-check`, `#update-install-card`). Clicking Update downloads, verifies, then invokes the Tauri command automatically; the button shows “Downloading…” / “Installing…”.
- Rust `install_update` (`src-tauri/src/main.rs`): takes no path arguments; re-validates manifest fields, filename, strict `d.d.d` version, size ≤150 MB, and re-hashes SHA-256; stops the backend, spawns the installer with `/S /R /UPDATE`, marks quitting and exits after 350 ms; on spawn failure it restarts the backend and returns an error. `sha2 = "0.11"` added; dead production `sha256_hex` removed (test-only copy remains). Build is warning-free.
- Verified live: sidecar `POST /api/update/check` against GitHub returned `up_to_date` for current `1.5.0` on 2026-12-30T00:26:37Z (also `2026-12-29T23:45:54Z` earlier); browser preview with a mock release verified the v1.5.1 banner, card, download/manifest/status flow, and final 940×600 layout (`acc-update-banner-final.png`, `acc-update-banner.png`, `acc-update-ready.png`, `acc-update-misc.png`).

### Stage A UI / UX changes

`desktop/index.html`, `desktop/styles.css`, `desktop/app.js` (still vanilla JS/CSS, local fonts/assets, no CDN):

- Home states: Monitoring, Possible limit, Waiting, Ready, Sending, Submitted, Agent responding, Complete, Paused, Needs review, Unverified; dev hint “Limit status unknown until a send is attempted” (no probe claim).
- Prominent global pause/kill banner (`#paused-banner`, Resume automation) with unmistakable paused state; Send now blocked while paused.
- Task card shows target app, chat, prompt label (never full prompt in activity), attachment count, next action, status; separate actions Pause, Take over, Mark complete, Cancel, Resume reviewed.
- Separate read-only **Check status** and submitting **Send now** controls; read-only results panel.
- **Verify selected chat**, **Refresh chat list**, identity confirmation card for unverified windows.
- Mixed attachment list with filename/type/size/remove and provider compatibility note; file picker and drag/drop (Tauri events); terminal path-mode switch.
- Responsive verified at 940×600 (dark/light) in browser preview, including after the final static-aurora CSS cleanup; keyboard/focus styles and `prefers-reduced-motion` retained; countdown updates only while visible/relevant; authenticated SSE reconnect with backoff.

### Secure/safe defaults

- Stable defaults preserved: target `claude`, `claude_dev_mode` accepted for migration but only affects dev hint text, `preserve_drafts`, `defer_when_active`, `pause_when_locked`, polling default 900 s, startup config is source of truth for autostart reconciliation (stale Run entry does not flip config to true).
- Global automation starts only when the user has not paused (`automation_paused` false by default) — existing behavior preserved; nothing sends on startup/restore/window discovery.
- New config fields: `attachments_max_files` (default 8, bounded), `attachments_max_file_mb` (default 25, bounded), `terminal_include_file_paths` (default false). `schema_version` 2 migration keeps existing settings.
- Update checking is the only periodic outbound request; it reads release metadata only. `ACC_DISABLE_UPDATE_CHECK=1` turns it off. No telemetry/cloud relay added.

### Verification (2026-12-30)

**Automated checks**

| Command | Result |
| --- | --- |
| `python -m unittest discover -s tests` | **289 tests OK** (8.79 s); includes new run-state, attachment, updater, server/security, UI-contract, limit-evidence, and Stage A automator tests |
| `cargo test --manifest-path src-tauri\Cargo.toml` | **5 passed, 0 failed** (version/asset/manifest/SHA-256 installer validation) |
| `cargo build --release --manifest-path src-tauri\Cargo.toml` | exit 0, **0 warnings** |
| `node --check desktop/app.js` | exit 0 |
| `python -m compileall -q autoclaude_continue tests` | exit 0 |
| `powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1` | succeeded 2026-12-30 05:05–05:06 local |

Rebuilt local artifacts (version stays **1.5.0**, not committed/tagged/published):

| Artifact | Bytes | Version | SHA-256 |
| --- | ---: | --- | --- |
| `src-tauri\target\release\autoclaudecontinue.exe` (also portable copy) | 10,550,784 | 1.5.0 | `4B11E46852819A10449766065ACC30839EF8BA15AAE5D6E8CA96B667526DBD99` |
| `src-tauri\binaries\acc-backend-x86_64-pc-windows-msvc.exe` (same as portable `acc-backend.exe`) | 31,419,635 | 1.5.0 | `3FB2293AD62E84C9102629D67F7A58A8343449220901B240D758311E7E4F3004` |
| `src-tauri\target\release\bundle\nsis\AutoClaudeContinue_1.5.0_x64-setup.exe` | 33,898,354 | 1.5.0 | `2CCFE0F0E281AA2A2A5715AAAEA41E543CC6F69770E07D25ACDC7ED9F49A6E20` |
| `dist\AutoClaudeContinue-1.5.0-portable.zip` | 34,649,621 | — | `53930DD0290942936BEB4444B796FF920D667E3DE14B59ADEC34166106431EA0` |

**Packaged portable smoke** (`...\smoke_packaged_debug.ps1`, output `...\acc-packaged-smoke.json`; temp APPDATA, `automation_paused=true`, `detection_enabled=false`, `ACC_DISABLE_UPDATE_CHECK=1`):

- Window title `AutoClaudeContinue`; backend `acc-backend.exe --port 62621` (2 backend processes) + 6 WebView2 processes. Stopping the shell made the backend exit in 720 ms; no leftover descendants.
- Temp config stayed paused with detection off; `run_state.json` had 0 tasks and no active task; no `updates` dir; live `%APPDATA%` files unchanged; HKCU Run restored to the original debug entry.
- Backend log showed only startup/listen/`Monitoring started`; no send or probe occurred.

**Sidecar smoke** (`...\smoke_sidecar.ps1 -DoUpdateCheck`, output `...\acc-sidecar-smoke.json`; portable `acc-backend.exe --port <free> --token ...`, temp APPDATA):

- Request without token: 401. `/api/bootstrap`: 200, version 1.5.0, paused state, 0 tasks/active null, update state idle.
- Live `POST /api/update/check`: `ok:true`, `status:"up_to_date"`, current/latest 1.5.0, `checked_at=2026-12-30T00:26:37+00:00`; no update directory created; process stopped cleanly.
- `GET /` returns 404 by design because Tauri embeds `desktop/`; the sidecar only serves UI with `--ui-dir`. This smoke does not claim sidecar-served HTML.

**Final browser preview** (`acc_update_stub.py` mock-updater backend, temp data, 940×600): Home rendered with the static aurora; v1.5.1 update banner (`You have v1.5.0...`, `Update to v1.5.1`) visible; width 940 / height 600; no horizontal overflow; after settling `document.getAnimations()` running list was empty; screenshot `...\acc-update-banner-final.png`. Earlier preview checks in this pass (before the animation-removal CSS cleanup, which changed only animation/will-change declarations) covered 940×600 dark/light, pause/resume, Send now blocked while paused, mixed attachments, read-only Check status, stub task actions, settings, license dialog, and the update mock flow/Misc card (`acc-update-banner.png`, `acc-update-ready.png`, `acc-update-misc.png`).

### Before/after measurements

**Conditions.** Baseline = pristine HEAD `7e43cbb` copy in `...\acc-baseline`; current = this working tree. Same host and desktop session for each pair: Windows 10 Pro 10.0.19045, Intel Core i5-4570 @ 3.20 GHz (4 cores / 4 logical processors), 17,075,163,136 bytes RAM, High performance power plan, AC power (`on_battery=false`), GPUs Parsec Virtual Display Adapter / NVIDIA GeForce GT 730 / Intel HD Graphics 4600. Foreground apps observed around measurement: claude, deskdive, Media Player, opera, QUANT, RustyFiles, SystemSettings, shell/app runtime surfaces (`...\acc-env-info.json`); apps were not closed for the runs, so ambient OS/app activity is not identical second-to-second. Packaged runs launched the portable shell with its window shown normally (not minimized/tray), no user interaction, temp APPDATA with `automation_paused=true`, `detection_enabled=false`, `ACC_DISABLE_UPDATE_CHECK=1`; baseline and current were run sequentially for 15 min each (baseline 04:48:41–05:03:42, current 05:07:59–05:23:00 local). Data files: `acc-metrics-baseline-packaged-final.json`, `acc-metrics-current-packaged.json`, `acc-metrics-baseline-source.json`, `acc-metrics-current-source.json`, `acc-bench-send-baseline.json`, `acc-bench-send-current.json`, `acc-bench-uia-baseline.json`, `acc-bench-uia-current.json` (all under `C:\Users\maysa\AppData\Local\Temp\opencode`).

#### Packaged idle (shell + sidecar + 6 WebView2 processes = 10 processes)

CPU sampled at 5 s, 60 s, 300 s, 900 s from User+Kernel time deltas. Machine % = one-core % / 4 logical processors. Each cell is baseline → current.

| Interval | Total CPU (one core) | Total CPU (machine) | WebView2 GPU process (one core) | WebView2 renderer (one core) |
| --- | --- | --- | --- | --- |
| 5–60 s | 21.014% → 0.457% | 5.254% → 0.114% | 18.619% → 0.228% | 2.309% → 0.086% |
| 60–300 s | 18.821% → 0.371% | 4.705% → 0.093% | 17.174% → 0.189% | 1.569% → 0.091% |
| 300–900 s (5–15 min) | 19.183% → 0.253% | 4.796% → 0.063% | 17.417% → 0.146% | 1.742% → 0.089% |

- **Target check:** current is 0.114% machine CPU over the 60 s interval after startup, and 0.064–0.093% over the 5-min/10-min intervals — well inside the 0–2% target; the 15-min run showed no persistent spikes (cumulative CPU 4.67 s at 5 s, 4.92 s at 60 s, 5.81 s at 300 s, 7.33 s at 900 s; baseline was 177.11 s at 900 s). Baseline GPU process was 17.2–18.6% of one core throughout due to the infinite CSS animations; current is 0.15–0.23%.
- Remaining categories over the same intervals (current): shell 0%, backend 0/0.006/0.005%, WebView2 browser 0.086/0.078/0.005%, utility 0.028/0/0.005%, crashpad/other ≤0.029%. Baseline shell/backend were ~0%; WebView2 browser 0.029/0.059/0.008%, utility 0/0.020/0.008%.
- **Memory** (sum of processes; WS includes shared pages so private is the sharper number):

| Time | Baseline WS / private (MiB) | Current WS / private (MiB) |
| --- | --- | --- |
| 5 s | 415.8 / 403.3 | 425.2 / 375.9 |
| 1 min | 421.6 / 288.0 | 428.0 / 304.3 |
| 5 min | 421.1 / 294.4 | 424.7 / 285.7 |
| 15 min | 426.3 / 293.8 | 430.5 / 290.8 |

15-minute split (baseline → current, WS / private MiB):

| Category | Processes | Baseline | Current |
| --- | ---: | --- | --- |
| Shell (`AutoClaudeContinue.exe`) | 1 | 23.0 / 4.3 | 23.1 / 4.4 |
| Sidecar (`acc-backend.exe`, PyInstaller bootloader + child) | 2 | 52.1 / 34.8 | 53.3 / 36.2 |
| WebView2 browser | 1 | 117.4 / 41.6 | 120.6 / 41.1 |
| WebView2 renderer | 1 | 76.6 / 38.6 | 78.3 / 43.6 |
| WebView2 GPU | 1 | 79.0 / 143.9 | 78.0 / 135.5 |
| WebView2 utility (network, storage) | 2 | 55.5 / 21.6 | 54.5 / 21.2 |
| WebView2 crashpad/other | 1 | 10.7 / 2.6 | 10.6 / 2.6 |
| conhost helper | 1 | 12.1 / 6.3 | 12.1 / 6.3 |
| **Total** | **10** | **426.3 / 293.8** | **430.5 / 290.8** |

- Memory is effectively unchanged (+4.2 MiB summed WS, −3.0 MiB private at 15 min); neither run shows monotonic growth over 15 min. The current build's 60 s private figure (304.3 MiB) includes a one-time startup peak that settles to 285.7–290.8 MiB by 5–15 min.
- Backend exit after shell stop: 765 ms baseline, 790 ms current; no leftover processes after either run.

#### Source backend idle (no UI, 60 s)

| Metric | Baseline | Current |
| --- | --- | --- |
| CPU delta over ~60.8 s | 0.000 s (0.000% one core, 0.000% machine) | 0.0156 s (0.026% one core, 0.0064% machine) |
| Working set start → end | 36.40 → 36.40 MB | 38.48 → 38.71 MB |
| Private start → end | 26.97 → 27.00 MB | 28.59 → 28.61 MB |
| `/api/bootstrap` HTTP status | 200 | 200 |

Current adds ~2.3 MB WS / 1.6 MB private (run-state + updater modules) with negligible CPU; both are effectively idle. Source baseline/current used separate temp roots; detection was disabled and no sends occurred.

#### UIA scan + chat listing (synthetic fixture trees)

120 measured iterations after 10 warmups, same fixtures for both builds. These measure Python fixture traversal only (no COM/UIA latency, no live provider windows). Node counts are traversed nodes; detection results were identical (`composer_present=true`, `limit_found=false`, `tree_ready=true`, 14 chats found, 676 Claude text nodes / 675 ChatGPT text nodes).

| Workload | Baseline median / p95 | Current median / p95 | Change |
| --- | --- | --- | --- |
| Claude `scan_window` | 86.03 / 87.40 ms | 16.86 / 17.69 ms | **5.1× faster** |
| Claude `list_sidebar_chats` | 0.551 / 0.657 ms | 0.552 / 0.698 ms | unchanged |
| ChatGPT `scan_window` | 10.92 / 11.58 ms | 4.10 / 4.70 ms | **2.7× faster** |
| ChatGPT `list_sidebar_chats` | 0.636 / 0.789 ms | 0.634 / 0.783 ms | unchanged |

#### Mocked send critical path

200 iterations after 10 warmups; synthetic past-due limit resolved to a confirmed send through a fake adapter, with `focus_is_safe` patched to safe. No live send occurred.

| Phase (median / p95) | Baseline | Current |
| --- | --- | --- |
| `focus` | 0.0002 / 0.0003 ms | 0.0002 / 0.0003 ms |
| `scan` | 0.0056 / 0.0076 ms | 0.0097 / 0.0110 ms |
| `select_chat` | 0.0005 / 0.0007 ms | 0.0000 / 0.0000 ms |
| `send_verify` | 0.0003 / 0.0003 ms | 0.0003 / 0.0005 ms |
| `scan_calls` | 2 / 2 | 2 / 2 |
| Outer total | 2.460 / 3.265 ms | 11.775 / 12.729 ms |

- The current automator's `_last_phase_timings` total (focus + scan + select + send_verify) was 1.909 ms median / 2.179 ms p95. The outer current total includes the new durable run-state work (task creation/transitions, multiple atomic JSON writes + backup, event publication) that the baseline did not persist. That is a deliberate crash-safety cost; it stays sub-12 ms on the worker thread and is negligible next to real Windows UI automation/send latency (seconds), which was not measured live to avoid touching real chats.

### Commands used / useful next time

```powershell
# Tests and static checks (from repo root)
python -m unittest discover -s tests
cargo test --manifest-path src-tauri\Cargo.toml
cargo build --release --manifest-path src-tauri\Cargo.toml
node --check desktop/app.js
python -m compileall -q autoclaude_continue tests

# Full rebuild (sidecar, shell, NSIS installer, portable zip)
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1

# Source preview on loopback with token disabled (explicit local-preview opt-in), no update checks
$env:ACC_DISABLE_UPDATE_CHECK = "1"
python -m autoclaude_continue --no-token --ui-dir desktop --port 8765

# Live read-only diagnostics (per provider)
python -m autoclaude_continue --diagnose claude

# Packaged / sidecar smokes (temp APPDATA; restore HKCU Run; check live APPDATA unchanged)
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\maysa\AppData\Local\Temp\opencode\smoke_packaged_debug.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\maysa\AppData\Local\Temp\opencode\smoke_sidecar.ps1 -DoUpdateCheck

# Idle measurements (temp APPDATA, paused + detection disabled + update checks disabled; 15 min each)
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\maysa\AppData\Local\Temp\opencode\measure_packaged.ps1 `
  -PortableDir D:\Development\WorkFlows\AutoClaudeContinue\dist\AutoClaudeContinue-1.5.0-portable `
  -Label current -OutFile C:\Users\maysa\AppData\Local\Temp\opencode\acc-metrics-current-packaged.json `
  -SampleSpec '5,60,300,900'
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\maysa\AppData\Local\Temp\opencode\measure_source_idle.ps1 `
  -RepoDir D:\Development\WorkFlows\AutoClaudeContinue -Label current `
  -OutFile C:\Users\maysa\AppData\Local\Temp\opencode\acc-metrics-current-source.json -DurationSeconds 60

# Benchmarks (synthetic fixtures / fake adapter; no live provider apps or chats)
$env:PYTHONPATH = 'C:\Users\maysa\AppData\Roaming\Python\Python314\site-packages'
python C:\Users\maysa\AppData\Local\Temp\opencode\bench_uia.py D:\Development\WorkFlows\AutoClaudeContinue
python C:\Users\maysa\AppData\Local\Temp\opencode\bench_send_current.py D:\Development\WorkFlows\AutoClaudeContinue 200
```

### Known limitations / unimplemented scope (truthful)

- Superseded note: Stage B, Stage C, the task tray, and the v1.6.0 release build are described in the 2026-12-31 section above. Artifact hashes and the packaged smoke in this Stage A section describe the earlier 2026-12-30 build; the v1.6.0 build has new hashes and rebuilt portable folder/zip.
- Non-image/document attachments are **not automatically uploaded** by Claude/ChatGPT; they require manual attach (task pauses) or terminal path mode. Native provider file-attach UIA flows + post-attach verification were not implemented.
- Live send benchmarks (10 real sends per provider) were **not** run to avoid touching real chats; send-phase timings above are mocked critical-path measurements, and UIA timings use synthetic fixtures (Python traversal only, no COM/UIA latency). No live provider diagnostics were re-run after the changes; existing Claude/ChatGPT/terminal fixtures cover detection. Baseline/current idle runs were sequential rather than interleaved; other desktop apps remained open, so small differences are within ambient noise, but the ~4.8% → ~0.1% machine CPU and GPU-process 17.4% → 0.15% changes are far larger than that noise.
- The **real live update install/relaunch was not executed end-to-end** (no newer GitHub release exists and we did not replace the running app). Validation covers Python updater tests (release validation, digest/size/redirect checks, safe errors, manifest write), Rust unit tests for manifest/hash validation, live GitHub `up_to_date` check, and mock preview of download/manifest/status; the actual Tauri `install_update` spawn/quit path is covered by code review/unit tests only.
- Manual verification still open: real tray hide/show behavior, multi-monitor DPI changes, sleep/resume, Windows lock/unlock, and packaged hidden-to-tray CPU reduction were not measured in this pass (all idle runs used a normally shown window). Countdown is visibility-aware by code/contract test, but the packaged hidden-tray CPU delta is unquantified.
- WebView2 GPU-process CPU was measured as part of the WebView2 tree; hardware GPU engine counters were not available/verified on this machine, so this is process CPU, not GPU-engine utilization.
- Sidecar `GET /` is 404 by design (Tauri embeds `desktop/`); only `--ui-dir` source preview serves HTML from the backend.
- `package-lock.json` line-ending-only changes from `build.ps1`'s `npm install` were reverted; no dependency changes were made except Rust `sha2` (build-time).

> Older sections below (2026-12-24 refresh and earlier) are historical. Where they
> conflict with the 2026-12-30 Stage A section (test counts, artifact sizes, live
> state, UI motion/animations), the 2026-12-30 section is authoritative.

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
