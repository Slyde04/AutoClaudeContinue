# AutoClaudeContinue

A small Windows app that watches **Claude**, **ChatGPT**, and terminal coding
agents for a rate-limit banner, waits until the limit resets (waking the PC if
needed), then sends the message and images you chose.

It is local-only: no account, no cloud calls, and no browser automation. It
reads and drives the desktop apps through Windows UI Automation.

## Requirements

- Windows 10 or Windows 11 with the WebView2 runtime (included with Windows 11)
- Claude Desktop and/or the ChatGPT desktop app (the MSIX / Store builds)
- Windows Terminal when using a terminal target (the default Windows 11 terminal)
- Python 3.10 or newer when running from source (tested with 3.14)
- Node.js 18 or newer and the Rust toolchain when building from source
- The packages in `requirements.txt`

## Install

Run the installer from the release build, then open **AutoClaudeContinue** from
the Start menu or the tray.

A portable build is also produced as
`dist\AutoClaudeContinue-<version>-portable.zip`. Extract it and run
`AutoClaudeContinue.exe`; no installation is required.

To run from source:

```powershell
py -m pip install -r requirements.txt
npm install
npm run dev
```

`npm run dev` starts the Tauri shell and a local Python backend. The older
`pythonw run.pyw` entry point still opens the legacy CustomTkinter window, but
the packaged app uses the Tauri interface.

## Use

Open the target app once and focus it. Windows only exposes its accessibility
tree after the first focus. Then start AutoClaudeContinue.

The interface uses two bundled typefaces: **OpenDyslexic3** for body text and
**Space Grotesk** for headings, labels, and timers. Both load from the app's
own files and are registered privately for the app process, so Windows and
other applications are not changed.

1. On **Home**:
   - Choose **Claude**, **ChatGPT**, **Terminal**, or **Automatic**.
   - Turn **Detection** on or off.
   - Type the message to send in the large composer.
   - Optionally paste an image with `Ctrl+V` or use **Add images…**.
   - Watch the rate-limit timer and the activity log.
   - On a small window, scroll the page to reach every card. The composer keeps
     its full height instead of shrinking.
2. On **Settings**, choose the chat or terminal tab, check interval (default
   **15 minutes**), startup behavior, tray behavior, developer mode, and safety
   options.
3. Under **Settings → Appearance**, choose the **light** or **dark** theme and
   set the **Interface scale** to **90%**, **100%**, **110%**, or **125%**.
   Both choices are saved and restored on the next launch.
4. **Send now** sends the configured message immediately, even while a rate
   limit is pending or detection is paused.

When a limit is found, the app shows the reset time and a live countdown. At
reset time it briefly focuses the app, selects the configured chat, sets the
message through UI Automation, attaches images through a guarded clipboard
paste, and invokes the app's Send button.

### Rate-limit detection

Claude can present a limit as a status-bar message, a banner, a modal, or a
compact side pop. Side pops are common when Claude developer mode is enabled,
and their text is often split across several accessibility text spans. The app
joins nearby spans in small overlay-style groups and also reads toast/alert
containers, so the reset time can still be parsed from those split messages.

In developer mode, the side pop can appear only **after** Send is invoked. The
message is then marked **Failed to send** and Claude restores the text and images
in the composer. The app treats that as an active rate limit, keeps the restored
draft and attachments intact, and does not retry or reset the draft until the
limit clears. On the retry it removes the restored attachments first, so the
configured images are not added twice. A normal send is also rechecked after 30
seconds in case a new limit appears late.

### Claude developer mode

Developer mode makes Claude show richer rate-limit messages, including the side
pop described above. Leave **Claude developer mode** enabled under **Settings >
Claude** so the app expects that layout.

When the setting is enabled, the app silently probes the open Claude window at
startup and whenever Claude opens. After a send is rejected with a restored
draft, it also turns the setting on automatically and logs the change. The probe
never opens UI or takes focus; it only reads the accessibility tree. You can turn
the setting off if you use the standard Claude layout.

ChatGPT uses the same parser for its own banners, such as
`Chat paused until usage resets tomorrow at 1:22 AM`. Terminal agents usually
report plain errors instead; the terminal adapter recognises `429 Too Many
Requests`, quota messages, and retry hints, then reuses the same reset parser.

### Chats

The **Chat** dropdown is filled from the app's sidebar, using the same buttons
you click yourself. The app scrolls the sidebar when the chat is out of view and
verifies the open chat from the document title before sending. It does **not**
type into the search palette, and it never sends when the requested chat cannot
be verified. Leave it on **Current chat** to use whatever is already open.

For a terminal target the same control lists the terminal's tabs. Select a tab
or leave it on **Current tab**, then use **Refresh** after opening or closing
tabs.

### Terminal agents

Choose **Terminal** as the target to continue an agent running in Windows
Terminal (opencode, Claude Code, Codex CLI, and similar). Automatic mode stays
limited to Claude and ChatGPT because terminal output often contains the word
"limit" for unrelated reasons.

The adapter reads the terminal buffer through UI Automation, so polling does not
take focus. It refuses to send while the status line says `esc interrupt` or
another interrupt hint is visible. Two continuation modes are available:

- **Current tab**: leave **Session ID** empty. The message is pasted into the
  selected tab.
- **Restore a session**: enter a **Session ID**. If the terminal is sitting at a
  shell prompt, the app pastes the restore command there. Otherwise it opens a
  new Windows Terminal window, runs the command, waits for the agent UI, then
  pastes the message.

The default restore command is `opencode --session {session_id}`. Change
**Restore command** for another agent, and set **Working directory** when the
session must open in a specific project. **Window title** filters which terminal
the app controls; leave it empty to use any terminal. **Ready wait** controls how
long a restored agent gets before the message is sent.

Images are not attached to terminal sends; the adapter ignores them instead of
retrying forever.

### Images

Images are copied to the clipboard and pasted into the composer. The paste is
refused unless the composer really has keyboard focus, so a stray `Ctrl+V` cannot
land in another window. Up to eight images can be attached.

## Safety behavior

- Polling only reads the accessibility tree. It never focuses, warms up, or
  launches an app.
- Focus is taken only at send time.
- While the PC is locked, or while you are actively using the keyboard and
  mouse, sending is deferred.
- Synthetic typing is not used for the message. The composer is set with
  `ValuePattern.SetValue`, and Send is invoked with `InvokePattern`.
- The Control key is released after every synthetic paste.
- If a send cannot be verified, the app treats it as submitted and waits
  instead of clicking Send again. A second click can land on the Stop button
  and interrupt the response.
- If Claude rejects a send and restores the message and images, that draft is
  preserved rather than treated as delivered or reset.
- If a limit banner is still present after a successful send, it waits for the
  banner to clear instead of sending again.

## Wake timers

The app schedules a Windows waitable timer with `fResume=TRUE` so the PC can
wake from sleep at the reset time. For that to work, enable wake timers:

1. Control Panel → Power Options → Change plan settings → Change advanced power
   settings → Sleep → **Allow wake timers** → **Enable**.
2. Some laptops also have a BIOS/UEFI setting for wake timers.

If the wake timer cannot be created, the app falls back to an ordinary timer.
That still works while the PC is awake, but cannot wake it from sleep.

## Start with Windows

The setting creates a per-user startup entry through the Tauri autostart plugin,
so Task Manager lists the app by its real name. The old Startup-folder shortcut
and the older `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` entry are
removed automatically.

## Diagnostics

```powershell
python -m autoclaude_continue --diagnose
python -m autoclaude_continue --diagnose claude
python -m autoclaude_continue --diagnose chatgpt
python -m autoclaude_continue --diagnose terminal
```

The diagnostic prints whether each window and its UIA tree are available, the
detected limit and reset time, composer/modal state, and the visible sidebar
chats or terminal tabs. It only focuses an app for a warm-up when the tree is
blank; it never sends anything.

Logs and settings:

```
%APPDATA%\AutoClaudeContinue\app.log
%APPDATA%\AutoClaudeContinue\config.json
```

## Build

```powershell
py -m pip install -r requirements-dev.txt
powershell -ExecutionPolicy Bypass -File build.ps1
```

`build.ps1` packages the Python worker as a single executable, places it in
`src-tauri\binaries` with the Rust target-triple suffix Tauri expects, then
compiles the Rust shell and writes the NSIS installer to
`src-tauri\target\release\bundle\nsis`. It also assembles the portable copy
under `dist\AutoClaudeContinue-<version>-portable` and creates the matching
`.zip` next to it.

The steps are also available separately:

```powershell
powershell -ExecutionPolicy Bypass -File build-backend.ps1
npm run build
```

The legacy CustomTkinter window can still be produced with `build-legacy.ps1`;
it is not part of the Tauri installer.

## Limitations

- Claude and ChatGPT are Electron apps. A future UI update can change their
  accessibility trees. Run the diagnostic and check the log if detection stops
  working.
- Terminal support is tested with Windows Terminal. The adapter can find conhost
  windows, but only Windows Terminal exposes the text buffer reliably.
- Terminal detection is explicit-only. Automatic mode intentionally does not
  watch terminal text because ordinary output can mention limits.
- The app does not bypass limits. It waits for the reset and sends a message you
  could have sent yourself.
- Closing to the tray keeps the monitor running. Use the tray menu → **Quit** to
  stop it completely.
- The first diagnostic or manual send may briefly focus an app. Normal polling
  stays in the background.

## License

AutoClaudeContinue is proprietary software owned by **KutaOS**. It is licensed,
not sold. You may install and use it for your own personal use, but you may not
copy, share, upload, publish, resell, rent, or bundle it, or reuse its code,
design, or assets in another product. The full **End User License Agreement** is
included in `LICENSE.txt` and can be read inside the app under **Misc →
License**.

## Uninstall

1. Quit the app from the tray menu.
2. Turn off **Start with Windows** before uninstalling, or remove the
   `AutoClaudeContinue` value under
   `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
3. Uninstall **AutoClaudeContinue** from Windows Settings, then delete
   `%APPDATA%\AutoClaudeContinue` if you also want to remove your settings and
   logs.

## Files

```
run.pyw                     legacy no-console launcher
run.py                      legacy console launcher (debugging)
build.ps1                   Tauri sidecar + installer + portable build
build-backend.ps1           packages the Python worker as a Tauri sidecar
build-legacy.ps1            legacy PyInstaller build
backend_entry.py            sidecar entry point
package.json                Tauri CLI scripts and app version
src-tauri/
  Cargo.toml                Rust shell dependencies
  src/main.rs               window, tray, backend process, startup commands
  tauri.conf.json           bundle, CSP, window, and sidecar configuration
  capabilities/default.json window permissions
  icons/                    application and installer icons
desktop/
  index.html                web UI markup
  styles.css                themes, layout, switches, scaling
  app.js                    API client, state rendering, Tauri bindings
  assets/                   logo, link icons, OpenDyslexic + Space Grotesk fonts
version_info.txt            Windows file/version metadata
LICENSE.txt                 End User License Agreement
autoclaude_continue/
  server.py                 local JSON/SSE API and backend entry point
  automator.py              quiet detect/wait/send state machine
  claude_uia.py             Claude Desktop adapter
  chatgpt_uia.py            ChatGPT desktop adapter
  terminal_uia.py           Windows Terminal adapter and session restore
  apps.py                   adapter registry and launch helpers
  rate_limit.py             reset parser and limit detection
  input_safety.py           lock/idle checks, focus, clipboard, paste guard
  attachments.py            image capture and thumbnails
  autostart.py              legacy Startup-folder shortcut helpers
  resources.py              logo, generated icon, asset paths
  wake.py                   waitable timer with fResume
  config.py                 JSON config and migrations
  gui.py                    legacy CustomTkinter window
  tray.py                   legacy pystray tray icon
tests/
  test_rate_limit.py        parser and pattern tests
  test_claude_limit_detection.py  side-pop and overlay detection tests
  test_terminal_uia.py      terminal text, tabs, and restore tests
  test_config.py            config migration tests
  test_automator_logic.py   probe, waiting, and send behavior tests
```
