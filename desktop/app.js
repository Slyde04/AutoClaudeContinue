/* global window, document, fetch, URL, TextDecoder, AbortController, Blob, setTimeout, clearTimeout */

(() => {
  "use strict";

  const TAURI = window.__TAURI__;
  const invoke = TAURI && TAURI.core ? TAURI.core.invoke : null;
  const ACCLogic = window.ACCLogic || {};

  const STATE_LABELS = {
    starting: "Starting",
    disabled: "Detection paused",
    dry_run: "Dry run",
    waiting: "Waiting",
    sending: "Sending",
    sent: "Submitted",
    submitted_unconfirmed: "Submitted",
    idle: "Monitoring",
    not_found: "App not found",
    not_ready: "Not readable",
    error: "Needs attention",
    deferred: "Waiting",
    stopped: "Stopped",
    paused: "Paused",
    possible_limit: "Possible limit",
    needs_review: "Needs review",
    unverified: "Unverified",
    ready: "Ready",
    responding: "Agent responding",
    waiting_for_response: "Agent responding",
    complete: "Complete",
    cancelled: "Cancelled",
  };

  const STATE_TERMINAL = new Set([
    "sent",
    "submitted_unconfirmed",
    "error",
    "not_found",
    "not_ready",
    "deferred",
    "waiting",
    "stopped",
    "idle",
    "paused",
    "possible_limit",
    "needs_review",
    "unverified",
    "ready",
    "complete",
    "cancelled",
  ]);

  const TASK_STATUS_LABELS = {
    draft: "Draft",
    queued: "Queued",
    waiting_for_limit: "Waiting",
    ready: "Ready",
    sending: "Sending",
    submitted_unconfirmed: "Submitted",
    submitted_confirmed: "Submitted",
    waiting_for_response: "Agent responding",
    response_complete: "Complete",
    response_completed: "Complete",
    needs_user_review: "Needs review",
    paused: "Paused",
    cancelled: "Cancelled",
    failed: "Needs review",
  };

  const TASK_STATUS_CLASS = {
    draft: "is-active",
    queued: "is-active",
    waiting_for_limit: "is-waiting",
    ready: "is-active",
    sending: "is-sending",
    submitted_unconfirmed: "is-active",
    submitted_confirmed: "is-active",
    waiting_for_response: "is-sending",
    response_complete: "is-complete",
    response_completed: "is-complete",
    needs_user_review: "is-review",
    paused: "is-paused",
    cancelled: "is-review",
    failed: "is-review",
  };

  const STATUS_CHECK_LABELS = {
    ready: "Ready",
    limit: "Limit active",
    possible_limit: "Possible limit",
    responding: "Responding",
    unverified: "Unverified",
    not_ready: "Not readable",
    not_found: "Not found",
  };

  const QUEUE_STATUS_LABELS = {
    draft: "Draft",
    queued: "Queued",
    waiting_limit: "Waiting for limit",
    waiting_response: "Agent responding",
    ready: "Ready",
    sending: "Sending",
    completed: "Completed",
    paused: "Paused",
    cancelled: "Cancelled",
    needs_review: "Needs review",
    failed: "Needs review",
  };

  const QUEUE_STATUS_CLASS = {
    draft: "is-active",
    queued: "is-active",
    waiting_limit: "is-waiting",
    waiting_response: "is-sending",
    ready: "is-active",
    sending: "is-sending",
    completed: "is-complete",
    paused: "is-paused",
    cancelled: "is-review",
    needs_review: "is-review",
    failed: "is-review",
  };

  const QUEUE_ACTIVE_STATUSES = new Set([
    "queued",
    "waiting_limit",
    "waiting_response",
    "ready",
    "sending",
  ]);
  const QUEUE_SENDABLE_STATUSES = new Set([
    "queued",
    "waiting_limit",
    "ready",
  ]);

  const EMPTY_QUEUE = {
    jobs: [],
    count: 0,
    awaiting_advance: false,
    advance_gate_job_id: null,
    order_policy: "sequential",
    circuits: {},
  };

  const PAGE_META = ACCLogic.PAGE_META || {
    home: [
      "Home",
      "Is automation running, what task is active, and what happens next?",
    ],
    tasks: ["Tasks", "Create, order, and manage the tasks the app will send."],
    settings: [
      "Settings",
      "Target, timing, safety, and accessibility preferences.",
    ],
    about: ["About", "Updates, app files, license, and creator links."],
  };

  const APP_LABELS = {
    claude: "Claude",
    chatgpt: "ChatGPT",
    terminal: "Terminal",
    auto: "Automatic",
  };
  const UI_SCALES = [90, 100, 110, 125];

  const ui = {
    apiBase: "",
    token: "",
    version: "1.7.0",
    config: null,
    state: null,
    activity: [],
    chats: [],
    chatAppLabel: "",
    page: "home",
    eventAbort: null,
    eventReconnectTimer: null,
    eventRetryMs: 1000,
    bootstrapDone: false,
    sendPending: false,
    sendTimer: null,
    messageTimer: null,
    settingsTimer: null,
    toastTimer: null,
    chatsTimer: null,
    countdownTimer: null,
    startupSynced: false,
    lastAttachments: "",
    lastPresets: "",
    lastChats: "",
    lastRunStateKey: "",
    lastStatusKey: "",
    lastMessageSaved: 0,
    runState: { active_task_id: null, tasks: [] },
    queue: EMPTY_QUEUE,
    queuePlan: null,
    lastQueueKey: "",
    lastQueuePlanKey: "",
    queueFormOpen: false,
    queueFormInitial: null,
    queueFormDirty: false,
    queueSubmitting: false,
    queueActionsPending: new Set(),
    queueEditAttachments: [],
    queueEditMetadata: [],
    lastHomeKey: "",
    queueDragJobId: "",
    permission: null,
    permissionBusy: false,
    permissionTargets: [],
    lastPermissionObservedKey: "",
    lastPermissionRulesKey: "",
    lastPermissionHistoryKey: "",
    attachmentMetadata: [],
    providerCapabilities: {},
    statusResults: [],
    chatsVerified: null,
    identityNotice: "",
    update: null,
    updateBusy: false,
    updateChecking: false,
    updateInstalling: false,
  };

  const thumbCache = new Map();
  const thumbPending = new Map();

  const $ = (id) => document.getElementById(id);

  function setText(id, text) {
    const element = $(id);
    if (element) element.textContent = text;
  }

  function dotClass(color) {
    return `dot-${["green", "orange", "red", "blue", "gray"].includes(color) ? color : "gray"}`;
  }

  function textClass(color) {
    return `text-${["green", "orange", "red", "blue", "gray"].includes(color) ? color : "gray"}`;
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function basename(path) {
    const parts = String(path).split(/[\\/]/);
    return parts[parts.length - 1] || String(path);
  }

  function truncate(text, length) {
    return text.length <= length ? text : `${text.slice(0, length - 1)}…`;
  }

  /* -------------------------------------------------------------------------
     Markdown composer (safe DOM rendering, never injects HTML)
  ------------------------------------------------------------------------- */

  const MARKDOWN_SAFE_URL = /^https?:\/\//i;
  const MARKDOWN_INLINE_RE =
    /`([^`\n]+)`|\*\*(?=\S)([\s\S]*?\S)\*\*|__(?=\S)([\s\S]*?\S)__|~~(?=\S)([\s\S]*?\S)~~|\*(?=\S)([^*\n]*?\S)\*|_(?=\S)([^_\n]*?\S)_|\[([^\]\n]+)\]\(([^)\s]+)\)/g;
  const MARKDOWN_PREVIEW_LIMIT = 20000;
  const MARKDOWN_LIST_PATTERNS = {
    heading: /^#{1,4}\s+/,
    bullet: /^\s*[-*+]\s+/,
    numbered: /^\s*\d+[.)]\s+/,
    quote: /^>\s?/,
  };

  function appendInlineMarkdown(parent, text) {
    const source = String(text || "");
    const pattern = new RegExp(MARKDOWN_INLINE_RE.source, "g");
    let lastIndex = 0;
    let match;
    while ((match = pattern.exec(source)) !== null) {
      if (match.index > lastIndex) {
        parent.appendChild(
          document.createTextNode(source.slice(lastIndex, match.index)),
        );
      }
      const [
        full,
        code,
        boldStar,
        boldUnderscore,
        strike,
        italicStar,
        italicUnderscore,
        linkLabel,
        linkUrl,
      ] = match;
      if (code !== undefined) {
        const node = document.createElement("code");
        node.textContent = code;
        parent.appendChild(node);
      } else if (boldStar !== undefined || boldUnderscore !== undefined) {
        const node = document.createElement("strong");
        appendInlineMarkdown(
          node,
          boldStar !== undefined ? boldStar : boldUnderscore,
        );
        parent.appendChild(node);
      } else if (strike !== undefined) {
        const node = document.createElement("del");
        appendInlineMarkdown(node, strike);
        parent.appendChild(node);
      } else if (italicStar !== undefined || italicUnderscore !== undefined) {
        const node = document.createElement("em");
        appendInlineMarkdown(
          node,
          italicStar !== undefined ? italicStar : italicUnderscore,
        );
        parent.appendChild(node);
      } else if (linkLabel !== undefined) {
        if (MARKDOWN_SAFE_URL.test(linkUrl)) {
          const link = document.createElement("a");
          link.className = "md-link";
          link.textContent = linkLabel;
          link.title = linkUrl;
          parent.appendChild(link);
        } else {
          parent.appendChild(document.createTextNode(full));
        }
      }
      lastIndex = match.index + full.length;
      if (!full.length) pattern.lastIndex += 1;
    }
    if (lastIndex < source.length) {
      parent.appendChild(document.createTextNode(source.slice(lastIndex)));
    }
  }

  function markdownLineStartsBlock(line) {
    return (
      /^\s*```/.test(line) ||
      /^#{1,4}\s+/.test(line) ||
      /^\s*>\s?/.test(line) ||
      /^\s*[-*+]\s+/.test(line) ||
      /^\s*\d+[.)]\s+/.test(line) ||
      /^\s*([-*_])(\s*\1){2,}\s*$/.test(line)
    );
  }

  function renderMarkdownInto(container, source) {
    container.textContent = "";
    const lines = String(source || "")
      .replace(/\r\n?/g, "\n")
      .split("\n");
    let index = 0;
    const appendParagraph = (paragraphLines) => {
      const paragraph = document.createElement("p");
      paragraphLines.forEach((line, lineIndex) => {
        if (lineIndex) paragraph.appendChild(document.createElement("br"));
        appendInlineMarkdown(paragraph, line);
      });
      container.appendChild(paragraph);
    };
    while (index < lines.length) {
      const line = lines[index];
      if (!line.trim()) {
        index += 1;
        continue;
      }
      if (/^\s*```/.test(line)) {
        const codeLines = [];
        index += 1;
        while (index < lines.length && !/^\s*```/.test(lines[index])) {
          codeLines.push(lines[index]);
          index += 1;
        }
        if (index < lines.length) index += 1;
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        container.appendChild(pre);
        continue;
      }
      const heading = /^(#{1,4})\s+(.*)$/.exec(line);
      if (heading) {
        const node = document.createElement(`h${heading[1].length}`);
        appendInlineMarkdown(node, heading[2].trim());
        container.appendChild(node);
        index += 1;
        continue;
      }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
        container.appendChild(document.createElement("hr"));
        index += 1;
        continue;
      }
      if (/^\s*>\s?/.test(line)) {
        const quote = document.createElement("blockquote");
        let first = true;
        while (index < lines.length && /^\s*>\s?/.test(lines[index])) {
          if (!first) quote.appendChild(document.createElement("br"));
          first = false;
          appendInlineMarkdown(quote, lines[index].replace(/^\s*>\s?/, ""));
          index += 1;
        }
        container.appendChild(quote);
        continue;
      }
      if (/^\s*[-*+]\s+/.test(line)) {
        const list = document.createElement("ul");
        while (index < lines.length && /^\s*[-*+]\s+/.test(lines[index])) {
          const item = document.createElement("li");
          appendInlineMarkdown(
            item,
            lines[index].replace(/^\s*[-*+]\s+/, ""),
          );
          list.appendChild(item);
          index += 1;
        }
        container.appendChild(list);
        continue;
      }
      if (/^\s*\d+[.)]\s+/.test(line)) {
        const list = document.createElement("ol");
        while (index < lines.length && /^\s*\d+[.)]\s+/.test(lines[index])) {
          const item = document.createElement("li");
          appendInlineMarkdown(
            item,
            lines[index].replace(/^\s*\d+[.)]\s+/, ""),
          );
          list.appendChild(item);
          index += 1;
        }
        container.appendChild(list);
        continue;
      }
      const paragraphLines = [];
      while (
        index < lines.length &&
        lines[index].trim() &&
        !markdownLineStartsBlock(lines[index])
      ) {
        paragraphLines.push(lines[index]);
        index += 1;
      }
      if (paragraphLines.length) {
        appendParagraph(paragraphLines);
      } else {
        appendParagraph([line]);
        index += 1;
      }
    }
    if (!container.childNodes.length) {
      const empty = document.createElement("span");
      empty.className = "muted-note";
      empty.textContent = "Nothing to preview yet.";
      container.appendChild(empty);
    }
  }

  function refreshMarkdownPreview(textarea, force = false) {
    if (!textarea) return;
    const wrapper = textarea.closest(".markdown-composer");
    const preview = wrapper ? wrapper.querySelector(".markdown-preview") : null;
    if (!preview) return;
    if (!force && preview.hidden) return;
    const source = String(textarea.value || "");
    if (source.length > MARKDOWN_PREVIEW_LIMIT) {
      renderMarkdownInto(
        preview,
        `${source.slice(0, MARKDOWN_PREVIEW_LIMIT)}\n\n_Preview truncated…_`,
      );
    } else {
      renderMarkdownInto(preview, source);
    }
  }

  function notifyComposerInput(textarea) {
    refreshMarkdownPreview(textarea);
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function insertMarkdownText(textarea, text) {
    const start = textarea.selectionStart ?? textarea.value.length;
    const end = textarea.selectionEnd ?? start;
    textarea.setRangeText(text, start, end, "end");
    notifyComposerInput(textarea);
  }

  function wrapMarkdownSelection(textarea, before, after, placeholder) {
    const start = textarea.selectionStart ?? textarea.value.length;
    const end = textarea.selectionEnd ?? start;
    const selected = textarea.value.slice(start, end);
    const inner = selected || placeholder;
    textarea.setRangeText(`${before}${inner}${after}`, start, end, "select");
    textarea.setSelectionRange(
      start + before.length,
      start + before.length + inner.length,
    );
    notifyComposerInput(textarea);
  }

  function prefixMarkdownLines(textarea, prefix, pattern) {
    const start = textarea.selectionStart ?? 0;
    const end = textarea.selectionEnd ?? start;
    const value = textarea.value;
    const lineStart = value.lastIndexOf("\n", Math.max(0, start - 1)) + 1;
    let lineEnd = value.indexOf("\n", end);
    if (lineEnd === -1) lineEnd = value.length;
    const lines = value.slice(lineStart, lineEnd).split("\n");
    const allPrefixed = lines.every((line) => pattern.test(line));
    const next = lines
      .map((line) => {
        const clean = line.replace(pattern, "");
        return allPrefixed ? clean : `${prefix}${clean}`;
      })
      .join("\n");
    textarea.setRangeText(next, lineStart, lineEnd, "end");
    textarea.setSelectionRange(lineStart, lineStart + next.length);
    notifyComposerInput(textarea);
  }

  function applyMarkdownAction(textarea, action) {
    if (!textarea) return;
    if (action === "bold") {
      wrapMarkdownSelection(textarea, "**", "**", "bold text");
    } else if (action === "italic") {
      wrapMarkdownSelection(textarea, "*", "*", "italic text");
    } else if (action === "code") {
      wrapMarkdownSelection(textarea, "`", "`", "code");
    } else if (action === "heading") {
      prefixMarkdownLines(textarea, "## ", MARKDOWN_LIST_PATTERNS.heading);
    } else if (action === "bullet") {
      prefixMarkdownLines(textarea, "- ", MARKDOWN_LIST_PATTERNS.bullet);
    } else if (action === "numbered") {
      prefixMarkdownLines(textarea, "1. ", MARKDOWN_LIST_PATTERNS.numbered);
    } else if (action === "quote") {
      prefixMarkdownLines(textarea, "> ", MARKDOWN_LIST_PATTERNS.quote);
    }
    textarea.focus();
  }

  function handleMarkdownKeydown(event) {
    if (event.key !== "Enter" || event.isComposing) return;
    const textarea = event.target;
    if (!textarea || textarea.tagName !== "TEXTAREA") return;
    if (event.shiftKey) {
      // Shift+Enter always inserts a plain line break, even inside a list.
      event.preventDefault();
      insertMarkdownText(textarea, "\n");
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    if (start !== end) return;
    const value = textarea.value;
    const lineStart = value.lastIndexOf("\n", Math.max(0, start - 1)) + 1;
    const lineEndIndex = value.indexOf("\n", start);
    const beforeCaret = value.slice(
      lineStart,
      start,
    );
    const bullet = /^(\s*)([-*+])\s+(.*)$/.exec(beforeCaret);
    const numbered = /^(\s*)(\d+)([.)])\s+(.*)$/.exec(beforeCaret);
    if (!bullet && !numbered) return;
    event.preventDefault();
    const content = bullet ? bullet[3] : numbered[4];
    if (!content.trim()) {
      const markerEnd = bullet
        ? lineStart + bullet[1].length + bullet[2].length + 1
        : lineStart +
          numbered[1].length +
          numbered[2].length +
          numbered[3].length +
          1;
      if (start >= markerEnd) {
        textarea.setRangeText("", lineStart, markerEnd, "end");
        notifyComposerInput(textarea);
      }
      return;
    }
    const indent = bullet ? bullet[1] : numbered[1];
    const marker = bullet
      ? bullet[2]
      : `${Number(numbered[2]) + 1}${numbered[3]}`;
    textarea.setRangeText(
      `\n${indent}${marker} `,
      start,
      end,
      "end",
    );
    notifyComposerInput(textarea);
  }

  function setupMarkdownComposer(textarea) {
    if (!textarea || textarea.dataset.mdReady === "1") return;
    const wrapper = textarea.closest(".markdown-composer");
    if (!wrapper) return;
    textarea.dataset.mdReady = "1";
    const preview = wrapper.querySelector(".markdown-preview");
    const toolbar = wrapper.querySelector(".markdown-toolbar");
    if (toolbar) {
      toolbar.querySelectorAll("[data-md-action]").forEach((button) => {
        button.addEventListener("click", () => {
          const action = button.dataset.mdAction;
          if (action === "preview") {
            if (!preview) return;
            const show = preview.hidden;
            preview.hidden = !show;
            button.setAttribute("aria-pressed", show ? "true" : "false");
            button.classList.toggle("is-active", show);
            button.title = show ? "Hide formatted preview" : "Show formatted preview";
            if (show) refreshMarkdownPreview(textarea, true);
            return;
          }
          applyMarkdownAction(textarea, action);
        });
      });
    }
    textarea.addEventListener("keydown", handleMarkdownKeydown);
    textarea.addEventListener("input", () => refreshMarkdownPreview(textarea));
    refreshMarkdownPreview(textarea, true);
  }

  function setupMarkdownComposers() {
    document
      .querySelectorAll(".markdown-composer textarea.markdown-input")
      .forEach((textarea) => setupMarkdownComposer(textarea));
  }

  /* -------------------------------------------------------------------------
     API
  ------------------------------------------------------------------------- */

  async function resolveApi() {
    if (invoke) {
      try {
        const info = await invoke("api_config");
        if (info && info.port) {
          ui.apiBase = `http://127.0.0.1:${info.port}`;
          ui.token = info.token || "";
          return;
        }
      } catch (error) {
        console.warn("api_config failed", error);
      }
    }
    ui.apiBase = window.location.origin;
    // The API token is header-only and injected by the desktop shell via
    // api_config.  Preview mode runs the local server with --no-token.
    ui.token = "";
  }

  function authHeaders(extra = {}) {
    const headers = { ...extra };
    if (ui.token) headers["X-ACC-Token"] = ui.token;
    return headers;
  }

  async function api(path, options = {}) {
    const method = options.method || "GET";
    const headers = authHeaders();
    let body;
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.body);
    }
    const response = await fetch(`${ui.apiBase}${path}`, {
      method,
      headers,
      body,
      cache: "no-store",
    });
    if (!response.ok) {
      let detail = response.statusText;
      try {
        const payload = await response.json();
        if (payload && payload.error) detail = payload.error;
      } catch (_error) {
        /* keep the status text */
      }
      throw new Error(detail || `HTTP ${response.status}`);
    }
    return response.json();
  }

  async function bootstrapWithRetry() {
    let lastError = null;
    for (let attempt = 0; attempt < 90; attempt += 1) {
      try {
        return await api("/api/bootstrap");
      } catch (error) {
        lastError = error;
        if (attempt === 0) {
          setStartingState();
        }
        await sleep(350);
      }
    }
    throw lastError || new Error("The automation engine did not answer.");
  }

  function setStartingState() {
    renderState({
      state: "starting",
      title: "Starting AutoClaudeContinue",
      detail: "Waking up the automation engine.",
      color: "gray",
      app_label: "",
      reset_at: null,
      retry_at: null,
    });
  }

  /* -------------------------------------------------------------------------
     Boot
  ------------------------------------------------------------------------- */

  async function init() {
    bindStaticHandlers();
    setupMarkdownComposers();
    bindPageNavigation();
    await resolveApi();
    try {
      const snapshot = await bootstrapWithRetry();
      await applySnapshot(snapshot);
      bindTrayEvents();
      connectEvents();
    } catch (error) {
      console.error(error);
      renderState({
        state: "error",
        title: "Backend unavailable",
        detail:
          "The automation engine did not start. Check %APPDATA%\\AutoClaudeContinue\\app.log and relaunch the app.",
        color: "red",
        app_label: "",
        reset_at: null,
        retry_at: null,
      });
      showToast("The automation engine did not start.", true);
    }
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        tickCountdown();
        scheduleCountdown();
      } else if (ui.countdownTimer) {
        clearTimeout(ui.countdownTimer);
        ui.countdownTimer = null;
      }
    });
    window.addEventListener("focus", () => {
      tickCountdown();
      scheduleCountdown();
    });
    tickCountdown();
    scheduleCountdown();
    window.addEventListener("beforeunload", closeEventStream);
  }

  function bindTrayEvents() {
    const eventApi = TAURI && TAURI.event;
    if (!eventApi) return;
    eventApi.listen("tray-send-now", () => sendNow()).catch(() => {});
    eventApi
      .listen("tray-toggle-detection", (event) => {
        setDetection(event.payload === true);
      })
      .catch(() => {});
    eventApi
      .listen("tauri://drag-enter", () => {
        const zone = $("attachment-drop");
        if (zone) zone.classList.add("is-dragover");
      })
      .catch(() => {});
    eventApi
      .listen("tauri://drag-leave", () => {
        const zone = $("attachment-drop");
        if (zone) zone.classList.remove("is-dragover");
      })
      .catch(() => {});
    eventApi
      .listen("tauri://drag-drop", (event) => {
        const zone = $("attachment-drop");
        if (zone) zone.classList.remove("is-dragover");
        const paths =
          event && event.payload && Array.isArray(event.payload.paths)
            ? event.payload.paths
            : [];
        if (paths.length) addPaths(paths);
      })
      .catch(() => {});
  }

  async function applySnapshot(snapshot) {
    ui.bootstrapDone = true;
    ui.version = snapshot.version || ui.version;
    ui.config = snapshot.config || {};
    ui.state = snapshot.state || null;
    ui.activity = Array.isArray(snapshot.activity) ? snapshot.activity.slice() : [];
    ui.chats = Array.isArray(snapshot.chats) ? snapshot.chats.slice() : [];
    ui.chatAppLabel = snapshot.chat_app_label || "";
    ui.runState = snapshot.run_state || { active_task_id: null, tasks: [] };
    ui.queue = normalizeQueue(snapshot.queue);
    ui.permission = normalizePermission(snapshot.permission);
    ui.attachmentMetadata = Array.isArray(snapshot.attachment_metadata)
      ? snapshot.attachment_metadata.slice()
      : [];
    ui.providerCapabilities = snapshot.provider_capabilities || {};
    ui.update = snapshot.update || null;

    $("version-label").textContent = `v${ui.version}`;
    $("license-subtitle").textContent = `AutoClaudeContinue v${ui.version} by KutaOS`;

    applyTheme(ui.config.theme || "dark", false);
    applyScale(ui.config.ui_scale || 100, false);
    applyFont(ui.config.font_family || "system", false);
    renderConfig(ui.config);
    renderState(ui.state);
    renderRunState();
    renderActivity();
    renderAttachments(true);
    renderPresets(true);
    renderChats(true);
    renderStatusCheckResults();
    renderUpdate();
    setCloseToTray(ui.config.minimize_to_tray !== false);
    await syncStartup(ui.config);
  }

  function closeEventStream() {
    if (ui.eventReconnectTimer) {
      clearTimeout(ui.eventReconnectTimer);
      ui.eventReconnectTimer = null;
    }
    if (ui.eventAbort) {
      try {
        ui.eventAbort.abort();
      } catch (_error) {
        /* already closed */
      }
      ui.eventAbort = null;
    }
  }

  function connectEvents() {
    closeEventStream();
    const controller = new AbortController();
    ui.eventAbort = controller;
    const headers = authHeaders({ Accept: "text/event-stream" });
    fetch(`${ui.apiBase}/api/events`, {
      method: "GET",
      headers,
      cache: "no-store",
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok || !response.body) {
          throw new Error(`Event stream HTTP ${response.status}`);
        }
        ui.eventRetryMs = 1000;
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let eventName = "message";
        let dataLines = [];
        const dispatch = () => {
          if (!dataLines.length) return;
          const raw = dataLines.join("\n");
          const kind = eventName || "message";
          eventName = "message";
          dataLines = [];
          let payload;
          try {
            payload = JSON.parse(raw);
          } catch (error) {
            console.warn("Bad event payload", error);
            return;
          }
          handleEvent(kind, payload);
        };
        const consumeLine = (line) => {
          if (line === "") {
            dispatch();
            return;
          }
          if (line.startsWith(":")) return;
          if (line.startsWith("event:")) {
            eventName = line.slice(6).trim() || "message";
            return;
          }
          if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trimStart());
          }
        };
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          let index = buffer.indexOf("\n");
          while (index >= 0) {
            const line = buffer.slice(0, index).replace(/\r$/, "");
            buffer = buffer.slice(index + 1);
            consumeLine(line);
            index = buffer.indexOf("\n");
          }
        }
        buffer += decoder.decode();
        if (buffer) consumeLine(buffer.replace(/\r$/, ""));
        consumeLine("");
        throw new Error("Event stream closed");
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        if (ui.eventAbort === controller) ui.eventAbort = null;
        console.debug("Event stream reconnecting", error);
        const delay = ui.eventRetryMs;
        ui.eventRetryMs = Math.min(ui.eventRetryMs * 2, 10000);
        ui.eventReconnectTimer = setTimeout(connectEvents, delay);
      });
  }

  function handleEvent(kind, payload) {
    if (kind === "hello") {
      const snapshot = payload.snapshot || {};
      if (!snapshot.config) return;
      ui.config = snapshot.config;
      ui.state = snapshot.state || ui.state;
      ui.activity = Array.isArray(snapshot.activity)
        ? snapshot.activity.slice()
        : ui.activity;
      ui.chats = Array.isArray(snapshot.chats) ? snapshot.chats.slice() : ui.chats;
      ui.chatAppLabel = snapshot.chat_app_label || ui.chatAppLabel;
      ui.version = snapshot.version || ui.version;
      ui.runState = snapshot.run_state || ui.runState;
      if (snapshot.queue) {
        ui.queue = normalizeQueue(snapshot.queue);
      }
      if (snapshot.permission) {
        ui.permission = normalizePermission(snapshot.permission);
      }
      if (Array.isArray(snapshot.attachment_metadata)) {
        ui.attachmentMetadata = snapshot.attachment_metadata.slice();
      }
      if (snapshot.provider_capabilities) {
        ui.providerCapabilities = snapshot.provider_capabilities;
      }
      if (snapshot.update) {
        ui.update = snapshot.update;
      }
      ui.eventRetryMs = 1000;
      $("version-label").textContent = `v${ui.version}`;
      renderState(ui.state);
      renderRunState();
      renderActivity();
      renderConfig(ui.config);
      renderChats(true);
      renderAttachments(true);
      renderQueue();
      renderUpdate();
      return;
    }

    if (kind === "state") {
      renderState(payload);
      return;
    }

    if (kind === "chats") {
      ui.chats = Array.isArray(payload.chats) ? payload.chats : [];
      ui.chatAppLabel = payload.app_label || "";
      setChatsBusy(false);
      renderChats();
      return;
    }

    if (kind === "draft_reset") {
      if (ui.config) {
        ui.config.message = payload.message || "continue";
        ui.config.saved_messages = payload.saved_messages || ui.config.saved_messages;
        ui.config.attachments = payload.attachments || [];
      }
      $("message-box").value = payload.message || "continue";
      $("message-box").dataset.dirty = "0";
      refreshMarkdownPreview($("message-box"), true);
      renderPresets(true);
      renderAttachments(true);
      showMessageSaved("Sent message saved as a preset", "green", 2200);
      return;
    }

    if (kind === "log") {
      appendActivity({
        time: timeStamp(),
        message: payload.message || "",
        level: payload.level || "info",
      });
      return;
    }

    if (kind === "dev_mode") {
      if (ui.config) ui.config.claude_dev_mode = Boolean(payload.enabled);
      setSwitch($("dev-mode-switch"), Boolean(payload.enabled));
      appendActivity({
        time: timeStamp(),
        message: "Claude developer mode detected and enabled.",
      });
      showToast("Claude developer mode detected and enabled.");
      return;
    }

    if (kind === "config") {
      const next = payload.config || {};
      const previous = ui.config || {};
      ui.config = next;
      if (
        previous.app_target !== next.app_target ||
        previous.chat_name !== next.chat_name ||
        previous.terminal_tab !== next.terminal_tab
      ) {
        ui.chatsVerified = null;
        ui.statusResults = [];
        ui.lastStatusKey = "";
        renderStatusCheckResults();
      }
      if (Array.isArray(payload.attachment_metadata)) {
        ui.attachmentMetadata = payload.attachment_metadata.slice();
      }
      if (payload.provider_capabilities) {
        ui.providerCapabilities = payload.provider_capabilities;
      }
      if (previous.theme !== next.theme) {
        applyTheme(next.theme || "dark", false);
      }
      if (Number(previous.ui_scale) !== Number(next.ui_scale)) {
        applyScale(next.ui_scale || 100, false);
      }
      if (
        String(previous.font_family || "system") !==
        String(next.font_family || "system")
      ) {
        applyFont(next.font_family || "system", false);
      }
      if (Boolean(previous.minimize_to_tray) !== Boolean(next.minimize_to_tray)) {
        setCloseToTray(next.minimize_to_tray !== false);
      }
      renderConfig(next, { preserveFocus: true });
      return;
    }

    if (kind === "run_state") {
      ui.runState = payload.run_state || payload;
      if (!ui.runState || !Array.isArray(ui.runState.tasks)) {
        ui.runState = { active_task_id: null, tasks: [] };
      }
      renderRunState();
      return;
    }

    if (kind === "queue") {
      ui.queue = normalizeQueue(payload.queue || payload);
      renderQueue();
      return;
    }

    if (kind === "queue_plan") {
      ui.queuePlan = payload.plan || null;
      renderQueuePlan();
      return;
    }

    if (kind === "permission_assistant") {
      ui.permission = normalizePermission(payload.permission || payload);
      renderPermissionAssistant();
      return;
    }

    if (kind === "status_check") {
      ui.statusResults = Array.isArray(payload.results) ? payload.results : [];
      renderStatusCheckResults();
      return;
    }

    if (kind === "chat_verification") {
      ui.chatsVerified = payload;
      renderChatHintNote();
      showToast(payload.message || "Chat verification finished.", !payload.ok);
      return;
    }

    if (kind === "update") {
      ui.update = payload.update || payload || null;
      renderUpdate();
      return;
    }

    if (kind === "identity_confirmed") {
      if (payload.ok) {
        const label = payload.label || APP_LABELS[payload.app] || "app";
        ui.identityNotice = `Identity confirmed for ${label} (this session).`;
        showToast(ui.identityNotice);
      } else {
        ui.identityNotice = "";
        showToast("Could not confirm the window identity.", true);
      }
      return;
    }
  }

  /* -------------------------------------------------------------------------
     Rendering
  ------------------------------------------------------------------------- */

  function renderConfig(config, options = {}) {
    if (!config) return;
    const preserveFocus = options.preserveFocus !== false;

    document.querySelectorAll("[data-target]").forEach((button) => {
      const active = button.dataset.target === (config.app_target || "claude");
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });

    const terminalTarget = (config.app_target || "claude") === "terminal";
    const terminalCard = $("terminal-card");
    if (terminalCard) terminalCard.hidden = !terminalTarget;
    const chatRow = $("chat-row");
    if (chatRow) chatRow.hidden = terminalTarget;

    setSwitch($("detection-switch"), config.detection_enabled !== false);
    $("detection-label").textContent =
      config.detection_enabled !== false ? "Detection on" : "Detection off";

    setSwitch($("dev-mode-switch"), config.claude_dev_mode !== false);
    setSwitch($("startup-switch"), Boolean(config.start_with_windows));
    setSwitch($("tray-switch"), config.minimize_to_tray !== false);
    setSwitch($("launch-switch"), Boolean(config.launch_if_missing));
    setSwitch($("drafts-switch"), config.preserve_drafts !== false);
    setSwitch($("active-switch"), config.defer_when_active !== false);
    setSwitch($("locked-switch"), config.pause_when_locked !== false);
    setSwitch($("light-switch"), (config.theme || "dark") === "light");
    setSwitch($("terminal-paths-switch"), Boolean(config.terminal_include_file_paths));

    const messageBox = $("message-box");
    if (
      typeof config.message === "string" &&
      messageBox.dataset.dirty !== "1" &&
      (!preserveFocus || document.activeElement !== messageBox) &&
      messageBox.value !== config.message
    ) {
      messageBox.value = config.message;
    }
    refreshMarkdownPreview(messageBox);

    setInputWhenIdle(
      $("interval-input"),
      String(Math.max(1, Math.round((config.poll_seconds || 900) / 60))),
      preserveFocus,
    );
    setInputWhenIdle(
      $("wake-input"),
      String(config.wake_early_seconds ?? 10),
      preserveFocus,
    );
    setInputWhenIdle(
      $("grace-input"),
      String(config.active_grace_seconds ?? 20),
      preserveFocus,
    );
    setInputWhenIdle(
      $("terminal-title-input"),
      String(config.terminal_title ?? ""),
      preserveFocus,
    );
    setInputWhenIdle(
      $("terminal-session-input"),
      String(config.terminal_session_id ?? ""),
      preserveFocus,
    );
    setInputWhenIdle(
      $("terminal-command-input"),
      String(config.terminal_restore_command ?? ""),
      preserveFocus,
    );
    setInputWhenIdle(
      $("terminal-dir-input"),
      String(config.terminal_working_dir ?? ""),
      preserveFocus,
    );
    setInputWhenIdle(
      $("terminal-ready-input"),
      String(config.terminal_ready_seconds ?? 12),
      preserveFocus,
    );
    setInputWhenIdle(
      $("attachments-files-input"),
      String(config.attachments_max_files ?? 8),
      preserveFocus,
    );
    setInputWhenIdle(
      $("attachments-mb-input"),
      String(config.attachments_max_file_mb ?? 25),
      preserveFocus,
    );

    document.querySelectorAll("[data-scale]").forEach((button) => {
      const active =
        Number(button.dataset.scale) === Number(config.ui_scale || 100);
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });

    applyFont(config.font_family || "system", false);

    if (invoke) {
      invoke("set_tray_detection", {
        enabled: config.detection_enabled !== false,
      }).catch(() => {});
    }

    renderPausedState();
    renderProviderNote();
    renderPresets();
    renderChats();
    renderAttachments();
    renderRunState();
    renderQueue();
    renderPermissionAssistant();
    tickCountdown();
    scheduleCountdown();
  }

  function currentProvider() {
    const target = String((ui.config && ui.config.app_target) || "claude")
      .trim()
      .toLowerCase();
    return target === "auto" ? "claude" : target;
  }

  function renderPausedState() {
    const paused = Boolean(ui.config && ui.config.automation_paused);
    const banner = $("paused-banner");
    if (banner) banner.hidden = !paused;
    const button = $("pause-automation");
    if (button) {
      button.textContent = paused ? "Automation paused" : "Pause automation";
      button.classList.toggle("is-paused", paused);
      button.setAttribute("aria-pressed", paused ? "true" : "false");
      button.title = paused
        ? "Automation is paused. Use Resume automation to allow scheduling and sending."
        : "Emergency kill switch: pauses monitoring and all automatic or manual sends.";
    }
    const send = $("send-now");
    if (send && !ui.sendPending) {
      const blocked = sendBlockedReason();
      send.disabled = Boolean(blocked);
      send.title = blocked || "Submits your message now.";
    }
  }

  function sendBlockedReason() {
    if (ui.config && ui.config.automation_paused) {
      return "Resume automation before sending.";
    }
    if (ui.config && ui.config.dry_run) {
      return "Dry run mode never sends. Turn off Dry run before sending.";
    }
    return "";
  }

  function currentSendDestination() {
    const target = String((ui.config && ui.config.app_target) || "claude")
      .trim()
      .toLowerCase();
    const label =
      target === "auto" ? "the selected app" : APP_LABELS[target] || target;
    if (target === "terminal") {
      const tab = String((ui.config && ui.config.terminal_tab) || "").trim();
      return tab
        ? `${label} — terminal tab "${tab}"`
        : `${label} — active terminal tab`;
    }
    const chat = String((ui.config && ui.config.chat_name) || "").trim();
    return chat
      ? `${label} — chat "${chat}"`
      : `${label} — currently open chat`;
  }

  function renderProviderNote() {
    const note = $("attachment-provider-note");
    if (!note) return;
    const provider = currentProvider();
    const capability = (ui.providerCapabilities || {})[provider];
    if (!capability) {
      note.textContent =
        "Images and documents are validated locally; packaging depends on the target app.";
      return;
    }
    const parts = [];
    if (capability.images) parts.push("images upload natively");
    if (capability.documents) parts.push("documents upload natively");
    if (!parts.length) {
      parts.push("automatic native upload is not available");
    }
    note.textContent = `${capability.label || APP_LABELS[provider] || provider}: ${parts.join("; ")}. ${capability.note || ""}`.trim();
  }

  function setInputWhenIdle(input, value, preserveFocus) {
    if (!input) return;
    if (preserveFocus && document.activeElement === input) return;
    if (input.value !== value) input.value = value;
  }

  function setSwitch(element, value) {
    if (!element) return;
    const state = value ? "true" : "false";
    element.setAttribute("aria-checked", state);
    const inner = element.querySelector(".switch");
    if (inner) inner.setAttribute("aria-checked", state);
  }

  function isSwitchOn(element) {
    return element.getAttribute("aria-checked") === "true";
  }

  function renderPresets(force = false) {
    if (!ui.config) return;
    const values = ["", ...(ui.config.saved_messages || [])];
    const key = JSON.stringify(values);
    if (!force && key === ui.lastPresets) return;
    ui.lastPresets = key;
    const select = $("preset-select");
    select.innerHTML = "";
    values.forEach((value, index) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = index === 0 ? "Presets" : value;
      select.appendChild(option);
    });
    select.value = "";
  }

  function renderChats(force = false) {
    if (!ui.config) return;
    const current = ui.config.chat_name || "";
    const tab = ui.config.terminal_tab || "";
    const values = ["", ...ui.chats];
    if (current && !values.includes(current)) values.splice(1, 0, current);
    if (tab && !values.includes(tab)) values.splice(1, 0, tab);
    const key = JSON.stringify([values, current, tab]);
    if (!force && key === ui.lastChats) {
      updateChatHint();
      return;
    }
    ui.lastChats = key;
    fillSelect($("chat-select"), values, current, "Current chat");
    fillSelect($("terminal-tab-select"), values, tab, "Current tab");
    updateChatHint();
  }

  function fillSelect(select, values, selected, firstLabel) {
    if (!select) return;
    select.innerHTML = "";
    values.forEach((value, index) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = index === 0 ? firstLabel : value;
      select.appendChild(option);
    });
    select.value = selected;
  }

  function updateChatHint() {
    const terminal = Boolean(ui.config && ui.config.app_target === "terminal");
    const hint = terminal ? $("terminal-tab-hint") : $("chat-hint");
    if (!hint) return;
    if (ui.chats.length) {
      hint.textContent = terminal
        ? `${ui.chats.length} terminal tabs found.`
        : `${ui.chats.length} chats found in the sidebar.`;
    } else if (terminal) {
      hint.textContent = ui.chatAppLabel
        ? `${ui.chatAppLabel} is open, but no tabs were readable.`
        : "Use the currently active terminal tab, or refresh to list tabs.";
    } else if (ui.config && ui.config.chat_name) {
      hint.textContent = `Using "${ui.config.chat_name}" from your settings.`;
    } else if (ui.chatAppLabel) {
      hint.textContent = `${ui.chatAppLabel} is open, but no sidebar chats were readable.`;
    } else {
      hint.textContent =
        "Use the currently open chat, or refresh to list chats.";
    }
    if (ui.chatsVerified && ui.chatsVerified.message) {
      hint.textContent = `${hint.textContent} ${ui.chatsVerified.message}`;
    }
  }

  function renderChatHintNote() {
    updateChatHint();
  }

  function attachmentInfo(path, index) {
    const metadata = Array.isArray(ui.attachmentMetadata)
      ? ui.attachmentMetadata
      : [];
    const match =
      metadata.find((item) => item && item.path === path) || metadata[index];
    if (match && match.path === path) return match;
    const name = basename(path);
    const dot = name.lastIndexOf(".");
    const extension = dot > 0 ? name.slice(dot).toLowerCase() : "";
    const imageExtensions = [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"];
    return {
      path,
      name,
      extension,
      kind: imageExtensions.includes(extension) ? "image" : "document",
      size: 0,
      size_label: "",
      exists: true,
      supported: true,
    };
  }

  function formatSize(bytes) {
    const value = Number(bytes) || 0;
    if (value <= 0) return "";
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${Math.round(value / 1024)} KB`;
    return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  }

  function thumbKey(path) {
    return `${ui.apiBase}|${path}`;
  }

  function loadThumbnail(path) {
    const key = thumbKey(path);
    if (thumbCache.has(key)) return Promise.resolve(thumbCache.get(key));
    if (thumbPending.has(key)) return thumbPending.get(key);
    const promise = fetch(
      `${ui.apiBase}/api/attachment-thumb?path=${encodeURIComponent(path)}`,
      { headers: authHeaders(), cache: "no-store" },
    )
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return response.blob();
      })
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        thumbCache.set(key, url);
        thumbPending.delete(key);
        return url;
      })
      .catch((error) => {
        thumbPending.delete(key);
        throw error;
      });
    thumbPending.set(key, promise);
    return promise;
  }

  function releaseThumbnail(path) {
    const key = thumbKey(path);
    const url = thumbCache.get(key);
    if (url) {
      URL.revokeObjectURL(url);
      thumbCache.delete(key);
    }
    thumbPending.delete(key);
  }

  function renderAttachments(force = false) {
    if (!ui.config) return;
    const attachments = Array.isArray(ui.config.attachments)
      ? ui.config.attachments
      : [];
    const provider = currentProvider();
    const capability = (ui.providerCapabilities || {})[provider] || {};
    const metadataKey = (ui.attachmentMetadata || []).map((item) =>
      item
        ? [item.path, item.exists, item.supported, item.kind, item.size].join("|")
        : "",
    );
    const key = JSON.stringify([attachments, metadataKey, provider, Boolean(capability.images), Boolean(capability.documents)]);
    if (!force && key === ui.lastAttachments) return;
    ui.lastAttachments = key;

    // Drop cached blob URLs for attachments that are no longer configured.
    const active = new Set(attachments);
    Array.from(thumbCache.keys()).forEach((key) => {
      const separator = key.indexOf("|");
      const path = separator >= 0 ? key.slice(separator + 1) : key;
      if (!active.has(path)) {
        const url = thumbCache.get(key);
        if (url) URL.revokeObjectURL(url);
        thumbCache.delete(key);
      }
    });

    const list = $("attachment-list");
    const empty = $("images-empty");
    list.innerHTML = "";

    const limitLabel = $("attachment-limit-label");
    if (limitLabel) {
      limitLabel.textContent = `Optional, up to ${ui.config.attachments_max_files || 8}`;
    }

    if (!attachments.length) {
      empty.hidden = false;
      list.hidden = true;
      $("attachment-hint").textContent = "Attachments are optional.";
      $("attachment-hint").className = "muted-note";
      return;
    }

    empty.hidden = true;
    list.hidden = false;
    let problemCount = 0;
    attachments.forEach((path, index) => {
      const info = attachmentInfo(path, index);
      const kind = info.kind || "document";
      const exists = info.exists !== false;
      const supported = info.supported !== false;
      const isImage = kind === "image";
      if (!exists || !supported) problemCount += 1;

      const row = document.createElement("div");
      row.className = "attachment-row";
      row.dataset.kind = kind;

      if (isImage) {
        const thumb = document.createElement("img");
        thumb.className = "attachment-thumb is-missing";
        thumb.alt = "";
        thumb.addEventListener("load", () => thumb.classList.remove("is-missing"));
        thumb.addEventListener("error", () => thumb.classList.add("is-missing"));
        loadThumbnail(path)
          .then((url) => {
            if (!thumb.isConnected) return;
            thumb.src = url;
          })
          .catch(() => thumb.classList.add("is-missing"));
        row.appendChild(thumb);
      } else {
        const icon = document.createElement("span");
        icon.className = "attachment-kind-icon";
        icon.setAttribute("aria-hidden", "true");
        icon.textContent =
          kind === "code"
            ? "CODE"
            : kind === "image"
              ? "IMG"
              : kind === "document"
                ? "DOC"
                : "FILE";
        row.appendChild(icon);
      }

      const meta = document.createElement("div");
      meta.className = "attachment-meta";

      const top = document.createElement("div");
      top.className = "attachment-meta-top";

      const name = document.createElement("span");
      name.className = "attachment-name";
      name.textContent = truncate(info.name || basename(path), 30);
      name.title = info.name || basename(path);
      top.appendChild(name);

      const extension =
        info.extension || (basename(path).includes(".") ? `.${basename(path).split(".").pop()}` : "");
      if (extension) {
        const ext = document.createElement("span");
        ext.className = "attachment-ext";
        ext.textContent = extension.replace(/^\./, "") || "file";
        top.appendChild(ext);
      }

      const badge = document.createElement("span");
      badge.className = "attachment-badge";
      let subText = "";
      const size = formatSize(info.size) || info.size_label || "";
      if (!exists) {
        badge.textContent = "Missing";
        badge.classList.add("is-warn");
        subText = "File not found on disk.";
      } else if (
        kind === "unsupported" ||
        provider === "terminal" ||
        (isImage && !supported)
      ) {
        badge.textContent = "Unsupported";
        badge.classList.add("is-warn");
        subText =
          provider === "terminal"
            ? "Terminal agents cannot receive attachments. Enable file paths in prompt instead."
            : "This file type cannot be attached.";
      } else if (isImage) {
        const native = capability.images !== false;
        badge.textContent = native ? "Image" : "Manual attach";
        badge.classList.add(native ? "is-ok" : "is-warn");
        subText = [size, "Uploads with the message"].filter(Boolean).join(" · ");
      } else {
        badge.textContent = "Manual attach";
        badge.classList.add("is-warn");
        subText = [size, kind === "code" ? "Code file" : "Document", "Upload manually when prompted"]
          .filter(Boolean)
          .join(" · ");
      }
      top.appendChild(badge);
      meta.appendChild(top);

      const sub = document.createElement("span");
      sub.className = `attachment-sub${!exists || !supported ? " is-warn" : ""}`;
      sub.textContent = subText;
      meta.appendChild(sub);
      row.appendChild(meta);

      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "attachment-remove";
      remove.title = "Remove attachment";
      remove.setAttribute("aria-label", `Remove ${info.name || basename(path)}`);
      remove.innerHTML =
        '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>';
      remove.addEventListener("click", () => removeAttachment(path));
      row.appendChild(remove);

      list.appendChild(row);
    });

    const count = attachments.length;
    $("attachment-hint").textContent = `${count} file${count === 1 ? "" : "s"} attached.`;
    $("attachment-hint").className =
      problemCount > 0 ? "muted-note text-orange" : "muted-note";
  }

  function renderState(state) {
    if (!state) return;
    ui.state = state;
    const color = state.color || "gray";
    const label = STATE_LABELS[state.state] || titleCase(state.state || "idle");

    $("status-dot").className = `dot ${dotClass(color)}`;
    $("status-state").textContent = label;
    $("status-state").className = textClass(color);
    $("status-title").textContent = state.title || "";
    $("status-detail").textContent = state.detail || "";
    $("status-app").textContent = state.app_label || "AutoClaudeContinue";

    const sidebarStatus = $("sidebar-status");
    sidebarStatus.textContent = label;
    sidebarStatus.className = textClass(color);
    $("sidebar-dot").className = `dot ${dotClass(color)}`;

    if (state.retry_at) {
      $("status-reset").textContent = "Reset passed — retrying";
    } else if (state.reset_at) {
      $("status-reset").textContent = state.estimated
        ? "Estimated reset time"
        : "Wake timer armed";
    } else if (state.state === "idle") {
      $("status-reset").textContent = "No reset scheduled";
    } else if (state.state === "disabled") {
      $("status-reset").textContent = "Detection is paused";
    } else if (state.state === "paused") {
      $("status-reset").textContent = "Automation is paused";
    } else if (state.state === "sent" || state.state === "submitted_unconfirmed") {
      $("status-reset").textContent = "Message delivered";
    } else if (state.state === "needs_review") {
      $("status-reset").textContent = "Waiting for your review";
    } else if (state.state === "unverified") {
      $("status-reset").textContent = "Window identity unverified";
    } else if (state.state === "ready") {
      $("status-reset").textContent = "Ready to send";
    } else if (state.state === "possible_limit") {
      $("status-reset").textContent = "Possible limit — verify manually";
    } else {
      $("status-reset").textContent = "No reset scheduled";
    }

    if (ui.sendPending && STATE_TERMINAL.has(state.state)) {
      resetSendButton();
    }
    tickCountdown();
    scheduleCountdown();
    renderHomeOverview();
  }

  function shortHash(value) {
    const text = String(value || "");
    return text ? text.slice(0, 8) : "—";
  }

  function selectedTask() {
    const runState = ui.runState || { active_task_id: null, tasks: [] };
    const tasks = Array.isArray(runState.tasks) ? runState.tasks : [];
    if (runState.active_task_id) {
      const active = tasks.find((task) => task && task.id === runState.active_task_id);
      if (active) return { task: active, active: true };
    }
    if (tasks.length) return { task: tasks[tasks.length - 1], active: false };
    return { task: null, active: false };
  }

  function taskNextAction(task, active, paused) {
    if (typeof ACCLogic.taskNextAction === "function") {
      return ACCLogic.taskNextAction(task, active, paused);
    }
    return "No active task.";
  }

  const TASK_ACTION_BUTTONS = [
    { key: "pause", id: "task-action-pause" },
    { key: "takeover", id: "task-action-takeover" },
    { key: "complete", id: "task-action-complete" },
    { key: "cancel", id: "task-action-cancel" },
    { key: "resume", id: "task-action-resume" },
  ];

  function renderRunState() {
    const runState = ui.runState || { active_task_id: null, tasks: [] };
    const key = JSON.stringify([
      runState.active_task_id,
      runState.tasks,
      Boolean(ui.config && ui.config.automation_paused),
      ui.identityNotice,
    ]);
    if (key === ui.lastRunStateKey) return;
    ui.lastRunStateKey = key;

    const { task, active } = selectedTask();
    const paused = Boolean(ui.config && ui.config.automation_paused);
    const status = task ? String(task.status || "") : "";
    const label = task
      ? TASK_STATUS_LABELS[status] || titleCase(status)
      : "Idle";
    const card = $("task-card");
    if (card) card.hidden = !task;
    const pill = $("task-card-status");
    if (pill) {
      pill.textContent = label;
      pill.className = `task-status ${task ? TASK_STATUS_CLASS[status] || "" : "task-status-idle"}`;
    }
    const subtitle = $("task-card-subtitle");
    if (subtitle) {
      subtitle.textContent = task
        ? `${active ? "Active task" : "Latest task"} · ${shortHash(task.id)}`
        : "No active task";
    }
    setText(
      "task-card-provider",
      task ? APP_LABELS[String(task.provider || "").toLowerCase()] || task.provider || "—" : "—",
    );
    setText("task-card-chat", task ? task.chat_name || "Current chat" : "—");
    setText(
      "task-card-prompt",
      task ? `Prompt ${shortHash(task.message_hash)}` : "—",
    );
    setText(
      "task-card-attachments",
      task ? String(Number(task.attachment_count) || 0) : "0",
    );
    setText("task-card-next", taskNextAction(task, active, paused));
    let reason = task && task.last_reason ? String(task.last_reason) : "";
    if (ui.identityNotice) {
      reason = reason ? `${reason} · ${ui.identityNotice}` : ui.identityNotice;
    }
    setText("task-card-reason", reason);

    const actions =
      typeof ACCLogic.taskActionsFor === "function"
        ? ACCLogic.taskActionsFor(status, Boolean(task))
        : [];
    const allowed = new Set(actions.map((action) => action.key));
    const actionArea = card ? card.querySelector(".task-actions") : null;
    TASK_ACTION_BUTTONS.forEach(({ key: actionKey, id }) => {
      const button = $(id);
      if (!button) return;
      const visible = Boolean(task) && allowed.has(actionKey);
      button.hidden = !visible;
      button.disabled = !visible;
    });
    if (actionArea) actionArea.hidden = !task || allowed.size === 0;
    renderHomeOverview();
  }

  async function taskAction(action) {
    const { task } = selectedTask();
    if (!task) {
      showToast("There is no task to update.");
      return;
    }
    try {
      await api("/api/tasks/action", {
        method: "POST",
        body: { action, task_id: task.id },
      });
      showToast(`Task ${String(action).replace(/_/g, " ")} requested.`);
    } catch (error) {
      showToast(`Could not update the task: ${error.message}`, true);
    }
  }

  const HOME_ATTENTION_ACTIONS = {
    disabled: { action: "detection-on", label: "Turn detection on" },
    error: { action: "check-status", label: "Check status" },
    not_found: { action: "check-status", label: "Check status" },
    not_ready: { action: "check-status", label: "Check status" },
    unverified: { action: "confirm-identity", label: "Confirm window identity" },
    needs_review: { action: "open-tasks", label: "Open tasks" },
    possible_limit: { action: "check-status", label: "Check status" },
    paused: { action: "open-tasks", label: "Open tasks" },
  };

  function renderHomeOverview() {
    if (!ui.config) return;
    const state = ui.state || {};
    const paused = Boolean(ui.config.automation_paused);
    const dryRun = Boolean(ui.config.dry_run);
    const queue = ui.queue || EMPTY_QUEUE;
    const jobs = sortedQueueJobs();
    const activeJob =
      jobs.find((job) => job && job.status === "sending") ||
      jobs.find((job) => job && QUEUE_ACTIVE_STATUSES.has(job.status)) ||
      null;

    const summary =
      typeof ACCLogic.queueSummaryText === "function"
        ? ACCLogic.queueSummaryText(jobs, {
            paused,
            dryRun,
            awaitingAdvance: queue.awaiting_advance,
            orderPolicy:
              (ui.config && ui.config.queue_order) ||
              queue.order_policy ||
              "sequential",
          })
        : "No tasks yet. Create a task to choose what to send and where.";
    setText("home-queue-summary", summary);
    setText(
      "home-queue-active",
      activeJob
        ? `${activeJob.name || "Task"} · ${
            QUEUE_STATUS_LABELS[activeJob.status] ||
            titleCase(activeJob.status || "")
          }`
        : "None",
    );
    setText(
      "home-queued-count",
      String(jobs.filter((job) => job && job.status === "queued").length),
    );
    setText("home-queue-mode", paused ? "Paused" : dryRun ? "Dry run" : "Normal");

    const badgeText = paused
      ? "Automation paused"
      : !ui.bootstrapDone
        ? "Connecting to automation…"
        : dryRun
          ? "Dry run mode · never sends"
          : `Connected · ${STATE_LABELS[state.state] || "Monitoring"}`;
    setText("header-badge-text", badgeText);

    const identityButton = $("identity-confirm");
    if (identityButton) identityButton.hidden = state.state !== "unverified";

    const attention = $("home-attention");
    if (!attention) return;
    const info =
      paused || state.state === "starting"
        ? null
        : HOME_ATTENTION_ACTIONS[state.state] || null;
    if (!info) {
      attention.hidden = true;
      attention.dataset.action = "";
      return;
    }
    const guidance =
      typeof ACCLogic.attentionGuidance === "function"
        ? ACCLogic.attentionGuidance(state, paused)
        : "";
    let title = "Needs attention";
    if (state.state === "disabled") title = "Detection is off";
    if (state.state === "unverified") title = "Window identity unverified";
    if (state.state === "needs_review") title = "Review required";
    if (state.state === "possible_limit") title = "Possible limit";
    if (state.state === "not_found") title = "Target app not open";
    if (state.state === "not_ready") title = "Target app not readable";
    if (state.state === "paused") title = "Task paused";
    attention.dataset.action = info.action;
    setText("home-attention-title", title);
    setText("home-attention-text", guidance);
    const actionButton = $("home-attention-action");
    if (actionButton) actionButton.textContent = info.label;
    attention.hidden = false;
  }

  async function handleHomeAttentionAction() {
    const panel = $("home-attention");
    const action = panel && panel.dataset.action;
    if (action === "detection-on") {
      await setDetection(true);
    } else if (action === "confirm-identity") {
      await confirmIdentity();
    } else if (action === "open-tasks") {
      showPage("tasks");
    } else if (action === "check-status") {
      await checkStatus();
    }
  }

  async function checkStatus() {
    try {
      await api("/api/check-status", { method: "POST", body: {} });
      showToast("Read-only status check requested.");
    } catch (error) {
      showToast(`Could not check status: ${error.message}`, true);
    }
  }

  function renderStatusCheckResults() {
    const container = $("status-check-results");
    if (!container) return;
    const results = Array.isArray(ui.statusResults) ? ui.statusResults : [];
    const key = JSON.stringify(results);
    if (key === ui.lastStatusKey) return;
    ui.lastStatusKey = key;
    container.innerHTML = "";
    if (!results.length) {
      container.hidden = true;
      return;
    }
    container.hidden = false;
    results.forEach((item) => {
      const row = document.createElement("div");
      row.className = "status-check-row";
      const badge = document.createElement("span");
      const status = String(item.status || "not_found");
      badge.className = `status-check-badge is-${status}`;
      badge.textContent = STATUS_CHECK_LABELS[status] || titleCase(status);
      const detail = document.createElement("span");
      detail.className = "status-check-detail";
      const label = item.label || APP_LABELS[item.app] || item.app || "App";
      const chat = item.chat_title ? ` · Chat: ${item.chat_title}` : "";
      detail.textContent = `${label}${chat} — ${item.detail || ""}`;
      row.append(badge, detail);
      container.appendChild(row);
    });
  }

  async function setAutomationPaused(paused) {
    try {
      const result = await api("/api/automation", {
        method: "POST",
        body: { paused: Boolean(paused) },
      });
      if (result && result.config) {
        ui.config = result.config;
        renderConfig(result.config, { preserveFocus: true });
      }
      showToast(paused ? "Automation paused." : "Automation resumed.");
    } catch (error) {
      showToast(`Could not change automation: ${error.message}`, true);
      if (ui.config) renderConfig(ui.config, { preserveFocus: true });
    }
  }

  async function verifyChat() {
    try {
      await api("/api/chats/verify", { method: "POST", body: {} });
      showToast("Verifying the selected chat (read-only)…");
    } catch (error) {
      showToast(`Could not verify the chat: ${error.message}`, true);
    }
  }

  async function confirmIdentity() {
    try {
      await api("/api/identity/confirm", { method: "POST", body: {} });
      showToast("Checking window identity…");
    } catch (error) {
      showToast(`Could not confirm window identity: ${error.message}`, true);
    }
  }

  /* -------------------------------------------------------------------------
     Stage B: task queue
  ------------------------------------------------------------------------- */

  function normalizeQueue(queue) {
    const source = queue && typeof queue === "object" ? queue : {};
    return {
      jobs: Array.isArray(source.jobs) ? source.jobs.slice() : [],
      count: Number(source.count) || 0,
      awaiting_advance: Boolean(source.awaiting_advance),
      advance_gate_job_id: source.advance_gate_job_id || null,
      order_policy: source.order_policy || "sequential",
      circuits:
        source.circuits && typeof source.circuits === "object"
          ? source.circuits
          : {},
    };
  }

  function formatQueueTime(value) {
    const date = value instanceof Date ? value : parseDate(value);
    if (!date) return "—";
    return date.toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function queueProviderLabel(provider) {
    return APP_LABELS[String(provider || "").toLowerCase()] || provider || "—";
  }

  function queueDestination(job) {
    const chat = String((job && job.chat_name) || "").trim();
    const id = String((job && job.chat_id) || "").trim();
    if (chat && id) return `${chat} (${id})`;
    if (chat) return chat;
    if (id) return id;
    return "Current chat";
  }

  function sortedQueueJobs() {
    const jobs = Array.isArray(ui.queue && ui.queue.jobs) ? ui.queue.jobs : [];
    return jobs
      .slice()
      .sort(
        (a, b) =>
          (Number(a && a.priority_index) || 0) -
          (Number(b && b.priority_index) || 0),
      );
  }

  function queueNextEligibleLabel(jobs) {
    const active = jobs.filter(
      (job) => job && QUEUE_ACTIVE_STATUSES.has(job.status),
    );
    if (!active.length) return "—";
    const now = Date.now();
    let earliest = null;
    for (const job of active) {
      const date = parseDate(job.next_eligible_at);
      if (!date || date.getTime() <= now) return "Now";
      if (!earliest || date.getTime() < earliest.date.getTime()) {
        earliest = { job, date };
      }
    }
    if (!earliest) return "Now";
    return `${earliest.job.name || "Job"} · ${formatQueueTime(earliest.date)}`;
  }

  function queueLastTransitionLabel(jobs) {
    let latest = null;
    for (const job of jobs) {
      if (!job) continue;
      const date = parseDate(job.last_transition_at || job.updated_at);
      if (!date) continue;
      if (!latest || date.getTime() > latest.date.getTime()) {
        latest = { job, date };
      }
    }
    if (!latest) return "—";
    const job = latest.job;
    const statusLabel =
      QUEUE_STATUS_LABELS[job.status] || titleCase(job.status || "");
    const reason = String(job.last_reason || "").trim();
    const detail = reason
      ? `${job.name || "Job"} → ${statusLabel} (${reason})`
      : `${job.name || "Job"} → ${statusLabel}`;
    return `${detail} · ${formatQueueTime(latest.date)}`;
  }

  function renderQueue() {
    if (!ui.config) return;
    setSwitch(
      $("queue-auto-advance-switch"),
      Boolean(ui.config.queue_auto_advance),
    );
    setSwitch($("queue-dry-mode-switch"), Boolean(ui.config.dry_run));
    const order = $("queue-order");
    if (order && document.activeElement !== order) {
      order.value =
        ui.config.queue_order === "eligible_first"
          ? "eligible_first"
          : "sequential";
    }
    renderQueueList();
    renderQueuePlan();
    renderHomeOverview();
  }

  function renderQueueList() {
    const list = $("queue-list");
    if (!list) return;
    const queue = ui.queue || EMPTY_QUEUE;
    const jobs = sortedQueueJobs();
    const paused = Boolean(ui.config && ui.config.automation_paused);
    const dryRun = Boolean(ui.config && ui.config.dry_run);
    const orderPolicy =
      (ui.config && ui.config.queue_order) ||
      queue.order_policy ||
      "sequential";
    const strictOrder = orderPolicy !== "eligible_first";
    const key = JSON.stringify([
      jobs,
      paused,
      dryRun,
      queue.awaiting_advance,
      queue.advance_gate_job_id,
      orderPolicy,
    ]);
    if (key === ui.lastQueueKey) return;
    ui.lastQueueKey = key;

    const activeCount = jobs.filter((job) =>
      QUEUE_ACTIVE_STATUSES.has(job.status),
    ).length;
    $("queue-summary").textContent =
      typeof ACCLogic.queueSummaryText === "function"
        ? ACCLogic.queueSummaryText(jobs, {
            paused,
            dryRun,
            awaitingAdvance: queue.awaiting_advance,
            orderPolicy,
          })
        : jobs.length
          ? `${jobs.length} task${jobs.length === 1 ? "" : "s"}`
          : "No tasks yet. Create a task to choose what to send and where.";

    const priorityHint = $("queue-priority-hint");
    if (priorityHint) {
      const showHint = jobs.length > 1;
      priorityHint.hidden = !showHint;
      priorityHint.textContent = "";
      if (showHint) {
        priorityHint.appendChild(
          document.createTextNode("Up/Down or drag to reorder — "),
        );
        const priorityStrong = document.createElement("strong");
        priorityStrong.textContent = strictOrder
          ? "top task runs first"
          : "first eligible task runs first";
        priorityHint.appendChild(priorityStrong);
      }
    }

    const pill = $("queue-status-pill");
    if (pill) {
      let label = "Idle";
      let cls = "task-status task-status-idle";
      if (paused) {
        label = "Paused";
        cls = "task-status is-paused";
      } else if (dryRun) {
        label = "Dry run";
        cls = "task-status is-waiting";
      } else if (jobs.some((job) => job.status === "sending")) {
        label = "Sending";
        cls = "task-status is-sending";
      } else if (queue.awaiting_advance) {
        label = "Awaiting advance";
        cls = "task-status is-waiting";
      } else if (jobs.some((job) => job.status === "waiting_limit")) {
        label = "Waiting";
        cls = "task-status is-waiting";
      } else if (jobs.some((job) => job.status === "waiting_response")) {
        label = "Responding";
        cls = "task-status is-sending";
      } else if (
        jobs.some(
          (job) => job.status === "needs_review" || job.status === "failed",
        )
      ) {
        label = "Needs review";
        cls = "task-status is-review";
      } else if (activeCount) {
        label = "Queued";
        cls = "task-status is-active";
      }
      pill.textContent = label;
      pill.className = cls;
    }

    const active =
      jobs.find((job) => job.status === "sending") ||
      jobs.find((job) => QUEUE_ACTIVE_STATUSES.has(job.status)) ||
      null;
    $("queue-active-job").textContent = active
      ? `${active.name || "Job"} · ${queueProviderLabel(active.provider)} · ${
          QUEUE_STATUS_LABELS[active.status] || titleCase(active.status || "")
        }`
      : "—";
    $("queue-next-eligible").textContent = queueNextEligibleLabel(jobs);
    $("queue-last-transition").textContent = queueLastTransitionLabel(jobs);

    list.innerHTML = "";
    if (!jobs.length) {
      const empty = document.createElement("div");
      empty.className = "queue-empty";
      const title = document.createElement("strong");
      title.textContent = "No tasks yet";
      const copy = document.createElement("p");
      copy.textContent =
        "Create your first task to choose what to send, where it goes, and when it runs. Nothing is sent until you create and enable a task.";
      const create = document.createElement("button");
      create.type = "button";
      create.className = "btn btn-primary btn-small";
      create.dataset.queueAction = "new";
      create.textContent = "New task";
      empty.append(title, copy, create);
      list.appendChild(empty);
      return;
    }
    jobs.forEach((job, index) => {
      list.appendChild(
        queueJobRow(job, index, jobs.length, paused, dryRun, strictOrder),
      );
    });
  }

  function queueMetaItem(label, value) {
    const item = document.createElement("div");
    item.className = "queue-meta-item";
    const term = document.createElement("span");
    term.className = "queue-meta-label";
    term.textContent = label;
    const detail = document.createElement("span");
    detail.className = "queue-meta-value";
    detail.textContent = value;
    item.append(term, detail);
    return item;
  }

  function queueActionButton(label, className, action, job, options = {}) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `btn btn-small ${className}`;
    button.textContent = label;
    if (options.title) button.title = options.title;
    if (options.ariaLabel) button.setAttribute("aria-label", options.ariaLabel);
    if (options.disabled) button.disabled = true;
    button.dataset.queueAction = action;
    if (job && job.id) button.dataset.jobId = job.id;
    if (options.direction) button.dataset.direction = options.direction;
    return button;
  }

  function queueActionPlanFor(job, index, total, paused, dryRun) {
    if (typeof ACCLogic.queueJobActionPlan === "function") {
      return ACCLogic.queueJobActionPlan(job, {
        paused,
        dryRun,
        index,
        total,
      });
    }
    return { quick: [], more: [], danger: [] };
  }

  async function onQueueListClick(event) {
    const button =
      event.target && event.target.closest
        ? event.target.closest("button[data-queue-action]")
        : null;
    if (!button) return;
    const action = button.dataset.queueAction || "";
    if (action === "new") {
      openQueueForm(null);
      return;
    }
    const jobId = button.dataset.jobId || "";
    const job = sortedQueueJobs().find((item) => item && item.id === jobId);
    if (!job) {
      showToast("That task is no longer in the task tray.", true);
      return;
    }
    const name = job.name || "Untitled task";
    const paused = Boolean(ui.config && ui.config.automation_paused);
    const dryRun = Boolean(ui.config && ui.config.dry_run);
    const strictOrder =
      !ui.config || ui.config.queue_order !== "eligible_first";

    if (action === "edit") {
      editQueueJob(jobId);
      return;
    }
    if (action === "duplicate") {
      queueJobAction("duplicate", jobId, {}, { toast: "Task duplicated as a draft." });
      return;
    }
    if (action === "reorder") {
      const direction = button.dataset.direction === "down" ? "down" : "up";
      queueJobAction(
        "reorder",
        jobId,
        { direction },
        {
          toast: strictOrder
            ? "Task priority updated — top task runs first."
            : "Task priority updated — first eligible task runs first.",
        },
      );
      return;
    }
    if (action === "send_now") {
      if (paused) {
        showToast("Resume automation before sending a task.", true);
        return;
      }
      if (dryRun) {
        showToast("Dry run mode never sends.", true);
        return;
      }
      const message = `Send "${name}" now? This submits the prompt to ${queueProviderLabel(job.provider)} — ${queueDestination(job)}.`;
      if (!window.confirm(message)) return;
      queueJobAction("send_now", jobId, {}, { toast: "Task send requested." });
      return;
    }
    if (action === "pause") {
      queueJobAction("pause", jobId, {}, { toast: "Task paused." });
      return;
    }
    if (action === "resume") {
      queueJobAction("resume", jobId, {}, { toast: "Task resumed." });
      return;
    }
    if (action === "complete") {
      if (
        !window.confirm(
          `Mark "${name}" complete? Completed tasks cannot be resumed.`,
        )
      ) {
        return;
      }
      queueJobAction("complete", jobId, {}, { toast: "Task marked complete." });
      return;
    }
    if (action === "cancel") {
      if (
        !window.confirm(
          `Cancel "${name}"? Cancelled tasks cannot be resumed.`,
        )
      ) {
        return;
      }
      queueJobAction("cancel", jobId, {}, { toast: "Task cancelled." });
      return;
    }
    if (action === "delete") {
      if (
        !window.confirm(
          `Delete "${name}" from the task tray? This also removes its stored prompt and attachment list.`,
        )
      ) {
        return;
      }
      queueJobAction("delete", jobId, {}, { toast: "Task deleted." });
    }
  }

  function clearQueueDropMarkers() {
    document
      .querySelectorAll(".queue-item.is-drop-before, .queue-item.is-drop-after")
      .forEach((node) => {
        node.classList.remove("is-drop-before", "is-drop-after");
      });
  }

  function finishQueueDrag() {
    ui.queueDragJobId = "";
    clearQueueDropMarkers();
    document.querySelectorAll(".queue-item.is-dragging").forEach((node) => {
      node.classList.remove("is-dragging");
    });
  }

  function queueDragOver(event, article, job) {
    if (!ui.queueDragJobId || ui.queueDragJobId === job.id) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    const rect = article.getBoundingClientRect();
    const before = event.clientY < rect.top + rect.height / 2;
    clearQueueDropMarkers();
    article.classList.add(before ? "is-drop-before" : "is-drop-after");
  }

  function queueDrop(event, article, job) {
    const dragId =
      ui.queueDragJobId ||
      (event.dataTransfer && event.dataTransfer.getData("text/plain")) ||
      "";
    if (!dragId || dragId === job.id) return;
    event.preventDefault();
    const rect = article.getBoundingClientRect();
    const before =
      article.classList.contains("is-drop-before") ||
      (!article.classList.contains("is-drop-after") &&
        event.clientY < rect.top + rect.height / 2);
    clearQueueDropMarkers();
    finishQueueDrag();
    const jobs = sortedQueueJobs();
    const remaining = jobs.filter((item) => item && item.id !== dragId);
    const targetIndex = remaining.findIndex(
      (item) => item && item.id === job.id,
    );
    if (targetIndex < 0) return;
    const nextIndex = targetIndex + (before ? 0 : 1);
    const currentIndex = jobs.findIndex((item) => item && item.id === dragId);
    if (nextIndex === currentIndex) return;
    const strictOrder =
      !ui.config || ui.config.queue_order !== "eligible_first";
    queueJobAction(
      "reorder",
      dragId,
      { index: nextIndex },
      {
        toast: strictOrder
          ? "Task priority updated — top task runs first."
          : "Task priority updated — first eligible task runs first.",
      },
    );
  }

  function queueJobRow(job, index, total, paused, dryRun, strictOrder) {
    const status = String(job.status || "draft");
    const name = job.name || "Untitled task";
    const article = document.createElement("article");
    article.className = `queue-item is-${status}`;
    article.dataset.jobId = job.id || "";
    article.draggable = true;
    article.addEventListener("dragstart", (event) => {
      if (!event.dataTransfer) return;
      ui.queueDragJobId = job.id || "";
      event.dataTransfer.effectAllowed = "move";
      try {
        event.dataTransfer.setData("text/plain", job.id || "");
      } catch (_error) {
        /* ignore */
      }
      article.classList.add("is-dragging");
    });
    article.addEventListener("dragover", (event) =>
      queueDragOver(event, article, job),
    );
    article.addEventListener("dragleave", (event) => {
      if (event.relatedTarget && article.contains(event.relatedTarget)) return;
      article.classList.remove("is-drop-before", "is-drop-after");
    });
    article.addEventListener("drop", (event) =>
      queueDrop(event, article, job),
    );
    article.addEventListener("dragend", finishQueueDrag);

    const header = document.createElement("div");
    header.className = "queue-item-head";
    const titleWrap = document.createElement("div");
    titleWrap.className = "queue-item-title";
    const dragHandle = document.createElement("span");
    dragHandle.className = "queue-drag-handle";
    dragHandle.textContent = "↕";
    dragHandle.title = "Drag to change priority";
    dragHandle.setAttribute("aria-hidden", "true");
    const orderBadge = document.createElement("span");
    orderBadge.className = "queue-order-badge";
    orderBadge.textContent = String(index + 1);
    orderBadge.title =
      index === 0 && strictOrder
        ? "Priority 1 — runs first"
        : `Priority ${index + 1}`;
    const title = document.createElement("strong");
    title.className = "queue-item-name";
    title.textContent = name;
    title.title = name;
    titleWrap.append(dragHandle, orderBadge, title);
    if (index === 0 && strictOrder && total > 1) {
      const firstBadge = document.createElement("span");
      firstBadge.className = "queue-first-badge";
      firstBadge.textContent = "Runs first";
      titleWrap.appendChild(firstBadge);
    }
    const pill = document.createElement("span");
    pill.className = `task-status ${QUEUE_STATUS_CLASS[status] || "task-status-idle"}`;
    pill.textContent = QUEUE_STATUS_LABELS[status] || titleCase(status);
    header.append(titleWrap, pill);

    const summary = document.createElement("div");
    summary.className = "queue-item-summary";
    const providerChip = document.createElement("span");
    providerChip.className = "queue-chip";
    providerChip.textContent = queueProviderLabel(job.provider);
    const destinationChip = document.createElement("span");
    destinationChip.className = "queue-chip queue-destination";
    destinationChip.textContent = `Destination: ${queueDestination(job)}`;
    summary.append(providerChip, destinationChip);

    const nextStep = document.createElement("p");
    nextStep.className = "queue-next-step";
    nextStep.textContent =
      typeof ACCLogic.queueNextStep === "function"
        ? ACCLogic.queueNextStep(job, paused, dryRun)
        : "";
    article.append(header, summary, nextStep);

    const plan = queueActionPlanFor(job, index, total, paused, dryRun);
    const actions = document.createElement("div");
    actions.className = "queue-item-actions";

    plan.quick.forEach((item) => {
      actions.appendChild(
        queueActionButton(item.label, item.className, item.action, job, {
          direction: item.direction,
          disabled: item.disabled,
          title: item.ariaLabel,
          ariaLabel: `${item.ariaLabel}: ${name}`,
        }),
      );
    });

    if (plan.more.length) {
      const moreDetails = document.createElement("details");
      moreDetails.className = "queue-menu queue-more";
      const moreSummary = document.createElement("summary");
      moreSummary.textContent = "More";
      const moreBody = document.createElement("div");
      moreBody.className = "queue-menu-body";
      plan.more.forEach((item) => {
        moreBody.appendChild(
          queueActionButton(item.label, item.className, item.action, job, {
            disabled: item.disabled,
            title: item.title,
          }),
        );
      });
      moreDetails.append(moreSummary, moreBody);
      actions.appendChild(moreDetails);
    }

    if (plan.danger.length) {
      const dangerDetails = document.createElement("details");
      dangerDetails.className = "queue-menu queue-danger";
      const dangerSummary = document.createElement("summary");
      dangerSummary.textContent = "Danger zone";
      const dangerBody = document.createElement("div");
      dangerBody.className = "queue-menu-body";
      plan.danger.forEach((item) => {
        dangerBody.appendChild(
          queueActionButton(item.label, item.className, item.action, job, {
            disabled: item.disabled,
            title: item.title,
          }),
        );
      });
      dangerDetails.append(dangerSummary, dangerBody);
      actions.appendChild(dangerDetails);
    }
    article.appendChild(actions);

    const details = document.createElement("details");
    details.className = "queue-details";
    const detailsSummary = document.createElement("summary");
    detailsSummary.textContent = "Details";
    const meta = document.createElement("div");
    meta.className = "queue-meta-strip";
    const promptLabelText = String(job.prompt_label || "")
      .trim()
      .replace(/^Prompt\s+/i, "");
    meta.append(
      queueMetaItem("Provider", queueProviderLabel(job.provider)),
      queueMetaItem("Destination", queueDestination(job)),
      queueMetaItem(
        "Prompt",
        promptLabelText
          ? `Prompt ${promptLabelText}`
          : `Prompt ${shortHash(job.prompt_hash)}`,
      ),
      queueMetaItem(
        "Attachments",
        String(Number(job.attachment_count) || 0),
      ),
    );
    const eligibleDate = parseDate(job.next_eligible_at);
    let eligibleText = eligibleDate ? formatQueueTime(eligibleDate) : "Now / when verified";
    if (job.next_eligible_reason) {
      eligibleText = `${eligibleText} · ${job.next_eligible_reason}`;
    }
    meta.append(queueMetaItem("Next eligible", eligibleText));
    const submitted = job.last_submitted_at
      ? `${formatQueueTime(job.last_submitted_at)} · ${shortHash(job.last_submitted_message_hash)} · ${titleCase(job.last_response_state || "unknown")}`
      : "Not submitted";
    meta.append(queueMetaItem("Last submitted", submitted));
    const continuationText = job.auto_continuation
      ? `On · ${Number(job.continuations_sent) || 0}/${Number(job.max_continuations) || 0} used`
      : `Off · ${Number(job.continuations_sent) || 0} sent`;
    const retryText = `${Number(job.retry_count) || 0}/${Number(job.max_retries) || 0}`;
    meta.append(
      queueMetaItem(
        "Submissions",
        `${Number(job.submissions) || 0} · ${continuationText} · retries ${retryText}`,
      ),
    );
    details.append(detailsSummary, meta);

    const reason = String(job.last_reason || "").trim();
    if (reason) {
      const reasonNode = document.createElement("p");
      reasonNode.className = "queue-item-reason muted-note";
      reasonNode.textContent = `${reason} · ${formatQueueTime(job.last_transition_at)}`;
      details.appendChild(reasonNode);
    }
    article.appendChild(details);

    const history = Array.isArray(job.history) ? job.history : [];
    if (history.length) {
      const historyDetails = document.createElement("details");
      historyDetails.className = "queue-history";
      const historySummary = document.createElement("summary");
      historySummary.textContent = `History (${history.length})`;
      const listNode = document.createElement("ol");
      listNode.className = "queue-history-list";
      history.slice(-20).forEach((entry) => {
        if (!entry) return;
        const row = document.createElement("li");
        const from = entry.from ? `${entry.from} → ` : "";
        row.textContent = `${formatQueueTime(entry.at)} · ${from}${entry.to || ""}${entry.reason ? ` · ${entry.reason}` : ""}`;
        listNode.appendChild(row);
      });
      historyDetails.append(historySummary, listNode);
      article.appendChild(historyDetails);
    }
    return article;
  }

  function renderQueuePlan() {
    const panel = $("queue-plan");
    if (!panel) return;
    const plan = ui.queuePlan;
    if (!plan) {
      panel.hidden = true;
      return;
    }
    const key = JSON.stringify(plan);
    if (key === ui.lastQueuePlanKey) return;
    ui.lastQueuePlanKey = key;
    panel.hidden = false;
    panel.innerHTML = "";
    const label = document.createElement("strong");
    label.textContent = `Next planned step (${titleCase(plan.action || "idle")})`;
    const detail = document.createElement("span");
    const subject = plan.job_name
      ? `${plan.job_name}${plan.provider ? ` · ${queueProviderLabel(plan.provider)}` : ""}${plan.chat_name ? ` · ${plan.chat_name}` : ""}: `
      : "";
    detail.textContent = `${subject}${plan.detail || ""}`;
    const note = document.createElement("span");
    note.className = "muted-note";
    note.textContent = "Preview only — nothing was focused or sent.";
    panel.append(label, detail, note);
  }

  function setQueueActionButtonsBusy(action, jobId, busy) {
    document.querySelectorAll("button[data-queue-action]").forEach((button) => {
      if (
        button.dataset.queueAction !== action ||
        (button.dataset.jobId || "") !== (jobId || "")
      ) {
        return;
      }
      if (busy) {
        if (!button.disabled) {
          button.dataset.busyDisabled = "1";
          button.disabled = true;
        }
      } else if (button.dataset.busyDisabled === "1") {
        delete button.dataset.busyDisabled;
        button.disabled = false;
      }
    });
  }

  async function queueJobAction(action, jobId, extra = {}, options = {}) {
    const key = `${action}:${jobId || ""}`;
    if (ui.queueActionsPending.has(key)) return null;
    ui.queueActionsPending.add(key);
    setQueueActionButtonsBusy(action, jobId, true);
    const body = { action, ...extra };
    if (jobId) body.job_id = jobId;
    try {
      const result = await api("/api/queue/action", {
        method: "POST",
        body,
      });
      if (result && result.queue) {
        ui.queue = normalizeQueue(result.queue);
        renderQueue();
      }
      if (options.toast) showToast(options.toast);
      return result;
    } catch (error) {
      showToast(`Could not update the queue: ${error.message}`, true);
      return null;
    } finally {
      ui.queueActionsPending.delete(key);
      setQueueActionButtonsBusy(action, jobId, false);
    }
  }

  async function previewQueue() {
    try {
      const result = await api("/api/queue/dry-run", {
        method: "POST",
        body: {},
      });
      if (result && result.queue) ui.queue = normalizeQueue(result.queue);
      ui.queuePlan = result && result.plan ? result.plan : null;
      ui.lastQueuePlanKey = "";
      renderQueue();
    } catch (error) {
      showToast(`Could not preview the queue: ${error.message}`, true);
    }
  }

  const QUEUE_CHAT_DEFAULT_HINT =
    "Leave empty to use whichever chat is already open in the provider app when the task runs. AutoClaudeContinue does not create a new chat — open one in the provider app first if you want a fresh chat.";

  const QUEUE_FIELD_IDS = {
    name: "queue-name",
    prompt: "queue-prompt",
    maxCont: "queue-max-cont",
    maxRetries: "queue-max-retries",
  };

  const QUEUE_ERROR_IDS = {
    name: "queue-name-error",
    prompt: "queue-prompt-error",
    maxCont: "queue-max-cont-error",
    maxRetries: "queue-max-retries-error",
  };

  function queueFormValues() {
    const value = (id) => {
      const element = $(id);
      return element ? element.value : "";
    };
    const checked = (id) => {
      const element = $(id);
      return Boolean(element && element.checked);
    };
    return {
      name: value("queue-name"),
      provider: value("queue-provider"),
      chat: value("queue-chat"),
      chatId: value("queue-chat-id"),
      scheduling: value("queue-scheduling"),
      completion: value("queue-completion"),
      maxCont: value("queue-max-cont"),
      maxRetries: value("queue-max-retries"),
      autoCont: checked("queue-auto-cont"),
      enabled: checked("queue-enabled"),
      prompt: value("queue-prompt"),
      contPrompt: value("queue-cont-prompt"),
      attachments: Array.isArray(ui.queueEditAttachments)
        ? ui.queueEditAttachments.slice()
        : [],
    };
  }

  function queueFormSnapshot() {
    const values = queueFormValues();
    if (typeof ACCLogic.queueFormSnapshot === "function") {
      return ACCLogic.queueFormSnapshot(values);
    }
    return values;
  }

  function updateQueueFormDirty() {
    if (!ui.queueFormOpen) {
      ui.queueFormDirty = false;
      return;
    }
    ui.queueFormDirty =
      typeof ACCLogic.isQueueFormDirty === "function" && ui.queueFormInitial
        ? ACCLogic.isQueueFormDirty(ui.queueFormInitial, queueFormValues())
        : false;
  }

  function setQueueFormFeedback(text, tone = "") {
    const feedback = $("queue-form-feedback");
    if (!feedback) return;
    feedback.textContent = text || "";
    feedback.className = `form-feedback${tone ? ` is-${tone}` : ""}`;
  }

  function clearQueueFormErrors() {
    Object.values(QUEUE_ERROR_IDS).forEach((id) => {
      const error = $(id);
      if (!error) return;
      error.textContent = "";
      error.hidden = true;
    });
    Object.values(QUEUE_FIELD_IDS).forEach((id) => {
      const field = $(id);
      if (field) field.removeAttribute("aria-invalid");
    });
  }

  function clearQueueFieldError(fieldId) {
    const key = Object.keys(QUEUE_FIELD_IDS).find(
      (name) => QUEUE_FIELD_IDS[name] === fieldId,
    );
    if (!key) return;
    const error = $(QUEUE_ERROR_IDS[key]);
    if (error) {
      error.textContent = "";
      error.hidden = true;
    }
    const field = $(fieldId);
    if (field) field.removeAttribute("aria-invalid");
    const feedback = $("queue-form-feedback");
    if (feedback && feedback.classList.contains("is-error")) {
      setQueueFormFeedback("");
    }
  }

  function showQueueFormErrors(errors) {
    clearQueueFormErrors();
    Object.entries(errors || {}).forEach(([key, message]) => {
      const error = $(QUEUE_ERROR_IDS[key]);
      if (error) {
        error.textContent = message;
        error.hidden = false;
      }
      const field = $(QUEUE_FIELD_IDS[key]);
      if (field) field.setAttribute("aria-invalid", "true");
    });
  }

  function updateQueueAttachmentsLabel() {
    const label = $("queue-attachments-label");
    if (!label) return;
    const files = Array.isArray(ui.queueEditAttachments)
      ? ui.queueEditAttachments
      : [];
    if (!files.length) {
      label.textContent = "No images or files attached to this task.";
    } else {
      const names = files.slice(0, 4).map((path) => basename(path));
      const more = files.length > 4 ? ` +${files.length - 4} more` : "";
      label.textContent = `${files.length} attached: ${names.join(", ")}${more}`;
    }
    const maxFiles =
      (ui.config && Number(ui.config.attachments_max_files)) || 8;
    const maxMb =
      (ui.config && Number(ui.config.attachments_max_file_mb)) || 25;
    setText(
      "queue-attachment-limits",
      `Up to ${maxFiles} files, ${maxMb} MB each.`,
    );
    const list = $("queue-attachment-list");
    if (!list) return;
    list.innerHTML = "";
    if (!files.length) {
      list.hidden = true;
      return;
    }
    list.hidden = false;
    const providerSelect = $("queue-provider");
    const formProvider = providerSelect ? providerSelect.value : "";
    files.forEach((path, index) => {
      const baseInfo = attachmentInfo(path, index);
      const meta = Array.isArray(ui.queueEditMetadata)
        ? ui.queueEditMetadata[index]
        : null;
      const info =
        meta && (!meta.name || meta.name === basename(path))
          ? { ...baseInfo, ...meta, path }
          : baseInfo;
      const item = document.createElement("div");
      item.className = "queue-attachment-item";
      const name = document.createElement("span");
      name.className = "queue-attachment-name";
      name.textContent = basename(path);
      name.title = path;
      const badge = document.createElement("span");
      badge.className = "attachment-badge";
      const kind = info.kind || "document";
      if (info.exists === false) {
        badge.textContent = "Missing";
        badge.classList.add("is-warn");
        badge.title = "File not found on disk.";
      } else if (
        kind === "unsupported" ||
        formProvider === "terminal" ||
        (kind === "image" && info.supported === false)
      ) {
        badge.textContent = "Unsupported";
        badge.classList.add("is-warn");
        badge.title =
          formProvider === "terminal"
            ? "This provider cannot receive attachments."
            : "This file type cannot be attached.";
      } else if (kind === "image") {
        badge.textContent = "Image";
        badge.classList.add("is-ok");
        badge.title = "Uploads with the message.";
      } else {
        badge.textContent = "Manual attach";
        badge.classList.add("is-warn");
        badge.title = "Pauses the task so you can attach it in the app.";
      }
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "btn btn-ghost btn-tiny";
      remove.textContent = "Remove";
      remove.setAttribute(
        "aria-label",
        `Remove ${basename(path)} from this task`,
      );
      remove.addEventListener("click", () => {
        const next = ui.queueEditAttachments.filter(
          (_item, itemIndex) => itemIndex !== index,
        );
        ui.queueEditAttachments = next;
        if (Array.isArray(ui.queueEditMetadata)) {
          ui.queueEditMetadata.splice(index, 1);
        }
        updateQueueAttachmentsLabel();
        updateQueueFormDirty();
      });
      item.append(name, badge, remove);
      list.appendChild(item);
    });
  }

  function openQueueForm(job = null, metadata = null) {
    const form = $("queue-form");
    if (!form) return;
    if (!ui.config) {
      showToast(
        "The automation engine is not connected yet. Try again in a moment.",
        true,
      );
      return;
    }
    if (ui.queueFormOpen && ui.queueFormDirty) {
      if (!window.confirm("Discard unsaved changes to this task?")) return;
    }
    ui.queueSubmitting = false;
    clearQueueFormErrors();
    setQueueFormFeedback("");
    const editing = Boolean(job && job.id);
    const queueJobEntry = editing
      ? sortedQueueJobs().find((item) => item && item.id === job.id)
      : null;
    const jobMetadata = editing
      ? Array.isArray(metadata)
        ? metadata
        : Array.isArray(job.attachment_metadata)
          ? job.attachment_metadata
          : queueJobEntry && Array.isArray(queueJobEntry.attachment_metadata)
            ? queueJobEntry.attachment_metadata
            : []
      : [];
    ui.queueEditMetadata = jobMetadata.slice();
    const terminal = (ui.config.app_target || "claude") === "terminal";
    $("queue-edit-id").value = editing ? job.id : "";
    const formTitle = $("queue-form-title");
    if (formTitle) formTitle.textContent = editing ? "Edit task" : "New task";
    const chatHint = $("queue-chat-hint");
    if (chatHint) chatHint.textContent = QUEUE_CHAT_DEFAULT_HINT;
    $("queue-name").value = editing ? job.name || "" : "";
    const defaultProvider = currentProvider();
    $("queue-provider").value = editing
      ? String(job.provider || "claude")
      : ["claude", "chatgpt", "terminal"].includes(defaultProvider)
        ? defaultProvider
        : "claude";
    $("queue-chat").value = editing
      ? job.chat_name || ""
      : terminal
        ? ui.config.terminal_tab || ""
        : ui.config.chat_name || "";
    $("queue-chat-id").value = editing ? job.chat_id || "" : "";
    $("queue-scheduling").value = editing
      ? job.scheduling_policy || "when_ready"
      : "when_ready";
    $("queue-completion").value = editing
      ? job.completion_policy || "after_submit"
      : "after_submit";
    $("queue-max-cont").value = String(
      editing ? job.max_continuations ?? 1 : ui.config.queue_max_continuations ?? 1,
    );
    $("queue-max-retries").value = String(
      editing ? job.max_retries ?? 3 : ui.config.queue_max_retries ?? 3,
    );
    $("queue-auto-cont").checked = Boolean(editing && job.auto_continuation);
    $("queue-enabled").checked = true;
    $("queue-enabled").disabled = editing;
    $("queue-prompt").value = editing ? job.prompt || "" : "";
    $("queue-cont-prompt").value = editing ? job.continuation_prompt || "" : "";
    ui.queueEditAttachments =
      editing && Array.isArray(job.attachments) ? job.attachments.slice() : [];
    updateQueueAttachmentsLabel();
    refreshMarkdownPreview($("queue-prompt"), true);
    refreshMarkdownPreview($("queue-cont-prompt"), true);
    const advanced = $("queue-advanced");
    if (advanced) {
      const customAdvanced =
        editing &&
        (job.scheduling_policy === "manual" ||
          job.completion_policy === "after_response" ||
          Boolean(job.auto_continuation) ||
          Boolean(job.chat_id) ||
          Number(job.max_continuations) !==
            Number(ui.config.queue_max_continuations ?? 1) ||
          Number(job.max_retries) !== Number(ui.config.queue_max_retries ?? 3));
      advanced.open = Boolean(customAdvanced);
    }
    const save = $("queue-save");
    if (save) {
      save.disabled = false;
      save.textContent = editing ? "Save changes" : "Create task";
    }
    const cancel = $("queue-cancel-edit");
    if (cancel) cancel.disabled = false;
    form.hidden = false;
    ui.queueFormOpen = true;
    ui.queueFormInitial = queueFormSnapshot();
    ui.queueFormDirty = false;
    const toggle = $("queue-add-toggle");
    if (toggle) {
      toggle.textContent = "Close form";
      toggle.setAttribute("aria-expanded", "true");
    }
    const scrollArea = form.querySelector(".queue-form-scroll");
    if (scrollArea) scrollArea.scrollTop = 0;
    const nameInput = $("queue-name");
    if (nameInput) nameInput.focus({ preventScroll: true });
    form.scrollIntoView({ block: "nearest" });
  }

  function closeQueueForm(force = false) {
    if (ui.queueSubmitting && !force) return false;
    if (!force && ui.queueFormOpen && ui.queueFormDirty) {
      if (!window.confirm("Discard unsaved changes to this task?")) return false;
    }
    const form = $("queue-form");
    if (form) form.hidden = true;
    ui.queueFormOpen = false;
    ui.queueFormDirty = false;
    ui.queueFormInitial = null;
    ui.queueSubmitting = false;
    ui.queueEditAttachments = [];
    ui.queueEditMetadata = [];
    clearQueueFormErrors();
    setQueueFormFeedback("");
    const toggle = $("queue-add-toggle");
    if (toggle) {
      toggle.textContent = "New";
      toggle.setAttribute("aria-expanded", "false");
    }
    return true;
  }

  async function editQueueJob(jobId) {
    try {
      const result = await api(
        `/api/queue/job?job_id=${encodeURIComponent(jobId)}`,
      );
      if (!result || !result.job) throw new Error("Job not found");
      openQueueForm(
        result.job,
        Array.isArray(result.job.attachment_metadata)
          ? result.job.attachment_metadata
          : null,
      );
    } catch (error) {
      showToast(`Could not load the job: ${error.message}`, true);
    }
  }

  async function submitQueueForm(event) {
    if (event) event.preventDefault();
    if (!ui.config || !ui.queueFormOpen || ui.queueSubmitting) return;
    const id = $("queue-edit-id").value.trim();
    const values = queueFormValues();
    const errors =
      typeof ACCLogic.validateQueueForm === "function"
        ? ACCLogic.validateQueueForm(values)
        : {};
    if (Object.keys(errors).length) {
      showQueueFormErrors(errors);
      setQueueFormFeedback(
        "Fix the highlighted fields before saving.",
        "error",
      );
      const firstKey =
        typeof ACCLogic.firstInvalidQueueField === "function"
          ? ACCLogic.firstInvalidQueueField(errors) ||
            Object.keys(errors)[0]
          : Object.keys(errors)[0];
      if (firstKey === "maxCont" || firstKey === "maxRetries") {
        const advanced = $("queue-advanced");
        if (advanced) advanced.open = true;
      }
      const firstField = $(QUEUE_FIELD_IDS[firstKey]);
      if (firstField) firstField.focus();
      return;
    }
    showQueueFormErrors({});
    ui.queueSubmitting = true;
    const save = $("queue-save");
    const cancel = $("queue-cancel-edit");
    const originalSaveLabel = save ? save.textContent : "";
    if (save) {
      save.disabled = true;
      save.textContent = "Saving…";
    }
    if (cancel) cancel.disabled = true;
    setQueueFormFeedback("Saving…", "info");
    const maxCont = Number.parseInt(values.maxCont, 10);
    const maxRetries = Number.parseInt(values.maxRetries, 10);
    const payload = {
      action: id ? "update" : "add",
      name: values.name.trim(),
      provider: values.provider,
      chat_name: values.chat.trim(),
      chat_id: values.chatId.trim(),
      prompt: values.prompt.trim(),
      continuation_prompt: values.contPrompt.trim(),
      attachments: ui.queueEditAttachments.slice(),
      scheduling_policy: values.scheduling,
      completion_policy: values.completion,
      auto_continuation: values.autoCont,
      max_continuations: Number.isFinite(maxCont) ? maxCont : 1,
      max_retries: Number.isFinite(maxRetries) ? maxRetries : 3,
    };
    if (id) {
      payload.job_id = id;
    } else {
      payload.enabled = values.enabled;
    }
    try {
      const result = await api("/api/queue/action", {
        method: "POST",
        body: payload,
      });
      if (result && result.queue) ui.queue = normalizeQueue(result.queue);
      ui.queueSubmitting = false;
      if (save) {
        save.disabled = false;
        save.textContent = originalSaveLabel;
      }
      if (cancel) cancel.disabled = false;
      setQueueFormFeedback(
        id ? "Saved — task updated." : "Saved — task added to the task tray.",
        "ok",
      );
      ui.queueFormDirty = false;
      ui.queueFormInitial = null;
      closeQueueForm(true);
      renderQueue();
      showToast(id ? "Task updated." : "Task added to the task tray.");
    } catch (error) {
      ui.queueSubmitting = false;
      if (save) {
        save.disabled = false;
        save.textContent = originalSaveLabel;
      }
      if (cancel) cancel.disabled = false;
      setQueueFormFeedback(`Could not save: ${error.message}`, "error");
      showToast(`Could not save the task: ${error.message}`, true);
    }
  }

  function addQueueAttachmentPaths(paths) {
    if (!Array.isArray(paths)) return;
    const existing = new Set(ui.queueEditAttachments);
    let added = 0;
    paths.forEach((path) => {
      if (typeof path === "string" && path && !existing.has(path)) {
        existing.add(path);
        ui.queueEditAttachments.push(path);
        added += 1;
      }
    });
    if (added && Array.isArray(ui.queueEditMetadata)) {
      for (let index = 0; index < added; index += 1) {
        ui.queueEditMetadata.push(null);
      }
    }
    updateQueueAttachmentsLabel();
    updateQueueFormDirty();
  }

  function useCurrentAttachmentsForQueue() {
    const attachments = Array.isArray(ui.config && ui.config.attachments)
      ? ui.config.attachments
      : [];
    addQueueAttachmentPaths(attachments);
  }

  function useCurrentChatForQueue() {
    $("queue-chat").value = "";
    $("queue-chat-id").value = "";
    const hint = $("queue-chat-hint");
    if (hint) {
      hint.textContent =
        "Destination cleared: this task uses whichever chat is already open when it runs. AutoClaudeContinue does not create a new chat — open one in the provider app first if you want a fresh chat.";
    }
    updateQueueFormDirty();
    $("queue-chat").focus();
  }

  async function pickQueueImages() {
    if (!invoke) {
      showToast("Image picking is available in the desktop app.");
      return;
    }
    try {
      const paths = await invoke("pick_images");
      if (!Array.isArray(paths) || !paths.length) return;
      addQueueAttachmentPaths(paths);
    } catch (error) {
      showToast(`Could not open the image picker: ${error.message}`, true);
    }
  }

  async function pickQueueFiles() {
    if (!invoke) {
      showToast("File picking is available in the desktop app.");
      return;
    }
    try {
      const paths = await invoke("pick_files");
      if (!Array.isArray(paths) || !paths.length) return;
      addQueueAttachmentPaths(paths);
    } catch (error) {
      showToast(`Could not open the file picker: ${error.message}`, true);
    }
  }

  /* -------------------------------------------------------------------------
     Stage C: guarded permission assistant
  ------------------------------------------------------------------------- */

  const PERMISSION_STATE_LABELS = {
    off: "Off",
    watching: "Watching",
    paused: "Paused",
  };

  const PERMISSION_OUTCOME_LABELS = {
    approved: "Approved",
    would_approve: "Would approve (preview)",
    ask_user: "Asked you",
    blocked: "Blocked",
    paused: "Paused",
    off: "Off",
    stopped: "Stopped",
  };

  function normalizePermission(permission) {
    const source =
      permission && typeof permission === "object" ? permission : {};
    const target =
      source.target && typeof source.target === "object"
        ? source.target
        : null;
    return {
      state: String(source.state || "off"),
      paused_by: String(source.paused_by || ""),
      enabled: Boolean(source.enabled),
      emergency_paused: Boolean(source.emergency_paused),
      global_paused: Boolean(source.global_paused),
      preview_only: source.preview_only !== false,
      watching: Boolean(source.watching),
      target,
      target_confirmed: Boolean(source.target_confirmed),
      watched_app: String(source.watched_app || ""),
      watched_window: String(source.watched_window || ""),
      watched_project: String(source.watched_project || ""),
      last_decision:
        source.last_decision && typeof source.last_decision === "object"
          ? source.last_decision
          : null,
      last_observed:
        source.last_observed && typeof source.last_observed === "object"
          ? source.last_observed
          : null,
      profiles: Array.isArray(source.profiles) ? source.profiles.slice() : [],
      history: Array.isArray(source.history) ? source.history.slice() : [],
    };
  }

  function permissionDecisionText(decision) {
    if (!decision) return "—";
    const outcome =
      PERMISSION_OUTCOME_LABELS[decision.outcome] || titleCase(decision.outcome || "");
    const category = permissionCategoryLabel(decision.category);
    const reason = String(decision.reason || "").trim();
    const time = decision.at ? ` · ${formatQueueTime(decision.at)}` : "";
    return `${outcome} · ${category}${reason ? ` · ${reason}` : ""}${time}`;
  }

  function permissionCategoryLabel(value) {
    const key = String(value || "unknown");
    return titleCase(key);
  }

  function renderPermissionAssistant() {
    const card = $("permission-card");
    if (!card) return;
    const permission = normalizePermission(ui.permission);
    const previewOnly = Boolean(
      ui.config && ui.config.permission_assistant_preview_only !== false,
    );
    const previewBox = $("permission-preview-only");
    if (previewBox) previewBox.checked = previewOnly;

    const pill = $("permission-state-pill");
    if (pill) {
      const state = permission.state || "off";
      pill.textContent = PERMISSION_STATE_LABELS[state] || titleCase(state);
      pill.className = `task-status ${
        state === "watching"
          ? "is-active"
          : state === "paused"
            ? "is-paused"
            : "task-status-idle"
      }`;
    }

    const toggle = $("permission-toggle");
    if (toggle) {
      setSwitch(toggle, permission.enabled);
      toggle.title = permission.enabled
        ? "Turn the permission assistant off."
        : "Turn the permission assistant on for the confirmed target window.";
    }
    const emergency = $("permission-emergency");
    if (emergency) {
      emergency.hidden = permission.state !== "watching";
    }

    const summary = $("permission-summary");
    if (summary) {
      let text = "Off by default. Only explicit, low-risk, allowlisted prompts can be approved.";
      if (permission.state === "watching") {
        text = previewOnly
          ? "Watching in preview-only mode — permission prompts are identified, never clicked."
          : "Watching the confirmed window. Only exact allowlisted low-risk prompts can be approved.";
      } else if (permission.state === "paused") {
        text =
          permission.paused_by === "global_kill_switch"
            ? "Paused by the global kill switch. It stays off after resuming until you turn it on again."
            : "Emergency paused. Confirm the target and turn it on explicitly to resume.";
      } else if (permission.target_confirmed) {
        text =
          "Target confirmed. Turn the toggle on to start watching that exact window.";
      }
      summary.textContent = text;
    }

    const watching = $("permission-watching");
    if (watching) {
      const active = permission.state === "watching";
      watching.hidden = !active;
      if (active) {
        const app = queueProviderLabel(permission.watched_app);
        const project = permission.watched_project
          ? ` · project ${permission.watched_project}`
          : "";
        $("permission-watching-text").textContent = `Watching ${app} — ${
          permission.watched_window || "confirmed window"
        }${project}${previewOnly ? " (preview only)" : ""}`;
      }
    }

    const metaStrip = $("permission-meta-strip");
    if (metaStrip) {
      metaStrip.hidden = !(
        permission.target_confirmed ||
        permission.watched_app ||
        permission.state === "watching" ||
        permission.state === "paused"
      );
    }
    $("permission-watched-app").textContent = permission.watched_app
      ? queueProviderLabel(permission.watched_app)
      : "—";
    $("permission-watched-window").textContent =
      permission.watched_window || "—";
    $("permission-watched-project").textContent =
      permission.watched_project || "—";
    $("permission-last-decision").textContent = permissionDecisionText(
      permission.last_decision,
    );

    const projectInput = $("permission-project");
    if (
      projectInput &&
      document.activeElement !== projectInput &&
      permission.watched_project &&
      !projectInput.value.trim()
    ) {
      projectInput.value = permission.watched_project;
    }

    renderPermissionObserved(permission);
    renderPermissionRules(permission);
    renderPermissionHistory(permission);
  }

  function renderPermissionObserved(permission) {
    const panel = $("permission-observed");
    if (!panel) return;
    const observed = permission.last_observed;
    if (!observed || !observed.app) {
      panel.hidden = true;
      ui.lastPermissionObservedKey = "";
      const addButton = $("permission-add-rule");
      if (addButton) addButton.disabled = true;
      return;
    }
    panel.hidden = false;
    const key = JSON.stringify(observed);
    if (key === ui.lastPermissionObservedKey) return;
    ui.lastPermissionObservedKey = key;
    const buttons = Array.isArray(observed.buttons)
      ? observed.buttons.slice()
      : [];
    $("permission-observed-meta").textContent = `${
      queueProviderLabel(observed.app)
    } · ${observed.project || "no project"} · ${formatQueueTime(
      observed.at,
    )}`;
    $("permission-observed-text").textContent =
      observed.prompt_label || "(empty prompt label)";
    const select = $("permission-rule-button");
    select.innerHTML = "";
    if (!buttons.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "No buttons observed";
      select.appendChild(option);
    } else {
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Choose exact button label…";
      select.appendChild(placeholder);
      buttons.forEach((label) => {
        const option = document.createElement("option");
        option.value = label;
        option.textContent = label;
        select.appendChild(option);
      });
      // Never preselect a button label: adding a rule must be explicit.
      select.value = "";
    }
    const addButton = $("permission-add-rule");
    if (addButton) addButton.disabled = !select.value;
    const fingerprint = String(observed.fingerprint || "");
    $("permission-observed-fingerprint").textContent = fingerprint
      ? `Dialog fingerprint ${fingerprint.slice(0, 16)}… · rule matches this exact layout, prompt text, and button.`
      : "No dialog fingerprint available.";
  }

  function flattenPermissionRules(permission) {
    const rows = [];
    (permission.profiles || []).forEach((profile) => {
      if (!profile || !Array.isArray(profile.rules)) return;
      profile.rules.forEach((rule) => {
        if (!rule) return;
        rows.push({
          ...rule,
          app: profile.app || rule.app || "",
          project: profile.project || rule.project || "",
        });
      });
    });
    return rows;
  }

  function renderPermissionRules(permission) {
    const list = $("permission-rules");
    if (!list) return;
    const rules = flattenPermissionRules(permission);
    const key = JSON.stringify(rules);
    if (key === ui.lastPermissionRulesKey) return;
    ui.lastPermissionRulesKey = key;
    list.innerHTML = "";
    if (!rules.length) {
      const empty = document.createElement("div");
      empty.className = "permission-empty";
      empty.textContent =
        "No allowlist rules. Every permission prompt asks you until you add an explicit narrow rule.";
      list.appendChild(empty);
      return;
    }
    rules.forEach((rule) => {
      const row = document.createElement("article");
      row.className = "permission-item";
      const head = document.createElement("div");
      head.className = "permission-item-head";
      const title = document.createElement("strong");
      title.textContent = `${queueProviderLabel(rule.app)} · ${
        rule.project || "no project"
      }`;
      const meta = document.createElement("span");
      meta.className = "muted-note";
      meta.textContent = `Rule ${shortHash(rule.id)} · ${
        rule.created_at ? formatQueueTime(rule.created_at) : ""
      }`;
      head.append(title, meta);
      const body = document.createElement("p");
      body.className = "permission-item-body";
      body.textContent = `Allow “${rule.operation_label || ""}” → click “${
        rule.button_label || ""
      }” (low-risk read-only only)`;
      const actions = document.createElement("div");
      actions.className = "permission-item-actions";
      const revoke = document.createElement("button");
      revoke.type = "button";
      revoke.className = "btn btn-danger-soft btn-tiny";
      revoke.textContent = "Revoke";
      revoke.addEventListener("click", () =>
        revokePermissionRule(rule.id, title.textContent),
      );
      actions.appendChild(revoke);
      row.append(head, body, actions);
      list.appendChild(row);
    });
  }

  function renderPermissionHistory(permission) {
    const list = $("permission-history");
    if (!list) return;
    const history = Array.isArray(permission.history)
      ? permission.history.slice().reverse()
      : [];
    const key = JSON.stringify(history);
    if (key === ui.lastPermissionHistoryKey) return;
    ui.lastPermissionHistoryKey = key;
    list.innerHTML = "";
    if (!history.length) {
      const empty = document.createElement("div");
      empty.className = "permission-empty";
      empty.textContent = "No approval decisions recorded yet.";
      list.appendChild(empty);
      return;
    }
    history.slice(0, 60).forEach((entry) => {
      if (!entry) return;
      const row = document.createElement("div");
      row.className = "permission-history-row";
      const outcome =
        PERMISSION_OUTCOME_LABELS[entry.outcome] ||
        titleCase(entry.outcome || "");
      const parts = [
        formatQueueTime(entry.at),
        queueProviderLabel(entry.app),
        entry.project || "no project",
        permissionCategoryLabel(entry.category),
        outcome,
        entry.matched_rule ? `rule ${shortHash(entry.matched_rule)}` : "",
        entry.reason || "",
      ].filter(Boolean);
      row.textContent = parts.join(" · ");
      list.appendChild(row);
    });
  }

  async function permissionAction(action, payload = {}) {
    if (ui.permissionBusy) return null;
    ui.permissionBusy = true;
    try {
      const result = await api("/api/permission/action", {
        method: "POST",
        body: { action, ...payload },
      });
      if (result && result.permission) {
        ui.permission = normalizePermission(result.permission);
        renderPermissionAssistant();
      }
      return result;
    } finally {
      ui.permissionBusy = false;
    }
  }

  async function scanPermissionTargets() {
    try {
      const result = await permissionAction("targets");
      if (!result) return;
      const targets = Array.isArray(result && result.targets)
        ? result.targets
        : [];
      ui.permissionTargets = targets;
      const select = $("permission-target-window");
      const previous = select.value;
      select.innerHTML = "";
      if (!targets.length) {
        const option = document.createElement("option");
        option.value = "";
        option.textContent = "No verified windows found";
        select.appendChild(option);
        showToast("No verified Claude, ChatGPT, or terminal windows found.", true);
        return;
      }
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Select a verified window…";
      select.appendChild(placeholder);
      targets.forEach((target) => {
        const option = document.createElement("option");
        option.value = `${target.app}:${target.window_handle}`;
        option.dataset.app = target.app || "";
        option.dataset.windowHandle = String(target.window_handle || "");
        option.textContent = `${queueProviderLabel(target.app)} — ${
          target.title || "Untitled"
        } (${target.process_name || "verified"})`;
        select.appendChild(option);
      });
      if (Array.from(select.options).some((opt) => opt.value === previous)) {
        select.value = previous;
      }
      showToast(`Found ${targets.length} verified window${targets.length === 1 ? "" : "s"}.`);
    } catch (error) {
      showToast(`Could not scan windows: ${error.message}`, true);
    }
  }

  async function confirmPermissionTarget() {
    const select = $("permission-target-window");
    const selected = select.options[select.selectedIndex];
    const project = $("permission-project").value.trim();
    if (!selected || !selected.value) {
      showToast("Scan and select a verified target window first.", true);
      return;
    }
    if (!project) {
      showToast("Enter a project/workspace scope for the allowlist.", true);
      $("permission-project").focus();
      return;
    }
    try {
      const result = await permissionAction("confirm_target", {
        app: selected.dataset.app,
        window_handle: Number(selected.dataset.windowHandle),
        project,
      });
      if (!result) return;
      showToast(
        "Target window confirmed. Turn the Permission assistant toggle on to start watching.",
      );
    } catch (error) {
      showToast(`Could not confirm the target: ${error.message}`, true);
    }
  }

  async function togglePermissionAssistant(enabled) {
    const toggle = $("permission-toggle");
    const permission = normalizePermission(ui.permission);
    if (enabled && !permission.target_confirmed) {
      setSwitch(toggle, false);
      showToast("Confirm a verified target window first.", true);
      return;
    }
    try {
      const result = await permissionAction("enable", { enabled });
      if (!result) {
        setSwitch(toggle, permission.enabled);
        return;
      }
      if (enabled) {
        const previewOnly = Boolean(
          ui.config && ui.config.permission_assistant_preview_only !== false,
        );
        showToast(
          previewOnly
            ? "Permission assistant watching in preview-only mode (never clicks)."
            : "Permission assistant watching the confirmed window.",
        );
      } else {
        showToast("Permission assistant turned off.");
      }
    } catch (error) {
      setSwitch(toggle, !enabled);
      showToast(`Could not change the permission assistant: ${error.message}`, true);
    }
  }

  async function emergencyPausePermission() {
    try {
      const result = await permissionAction("emergency_pause");
      if (!result) return;
      showToast("Permission assistant emergency paused.");
    } catch (error) {
      showToast(`Could not pause the permission assistant: ${error.message}`, true);
    }
  }

  async function clearPermissionTarget() {
    if (
      !window.confirm(
        "Clear the confirmed permission assistant target and stop watching?",
      )
    ) {
      return;
    }
    try {
      const result = await permissionAction("clear_target");
      if (!result) return;
      showToast("Permission assistant target cleared.");
    } catch (error) {
      showToast(`Could not clear the target: ${error.message}`, true);
    }
  }

  async function addPermissionRuleFromObserved() {
    const permission = normalizePermission(ui.permission);
    const observed = permission.last_observed;
    if (!observed || !observed.app) {
      showToast("Observe a permission prompt before adding a rule.", true);
      return;
    }
    const buttonLabel = $("permission-rule-button").value;
    if (!buttonLabel) {
      showToast("Select the exact button label to allow.", true);
      return;
    }
    const operationLabel = String(observed.prompt_label || "").trim();
    if (!operationLabel) {
      showToast("The observed prompt has no readable label.", true);
      return;
    }
    const summary = `Allow “${truncate(operationLabel, 120)}” with button “${buttonLabel}” for ${
      queueProviderLabel(observed.app)
    } · ${observed.project || "no project"}?`;
    if (!window.confirm(summary)) return;
    try {
      const result = await permissionAction("add_rule", {
        app: observed.app,
        project: observed.project || "",
        operation_label: operationLabel,
        button_label: buttonLabel,
        dialog_fingerprint: observed.fingerprint || "",
      });
      if (!result) return;
      showToast("Narrow allowlist rule added.");
    } catch (error) {
      showToast(`Could not add the rule: ${error.message}`, true);
    }
  }

  async function revokePermissionRule(ruleId, label) {
    if (!ruleId) return;
    if (!window.confirm(`Revoke allowlist rule for ${label || "this scope"}?`)) {
      return;
    }
    try {
      const result = await permissionAction("revoke_rule", { rule_id: ruleId });
      if (!result) return;
      showToast("Allowlist rule revoked.");
    } catch (error) {
      showToast(`Could not revoke the rule: ${error.message}`, true);
    }
  }

  async function clearPermissionHistory() {
    if (!window.confirm("Clear the permission assistant approval history?")) {
      return;
    }
    try {
      const result = await permissionAction("clear_history");
      if (!result) return;
      showToast("Permission approval history cleared.");
    } catch (error) {
      showToast(`Could not clear the history: ${error.message}`, true);
    }
  }

  function renderActivity() {
    const list = $("activity-list");
    list.innerHTML = "";
    if (!ui.activity.length) {
      const empty = document.createElement("div");
      empty.className = "activity-empty";
      empty.textContent = "Nothing yet. The app will log what it does here.";
      list.appendChild(empty);
      return;
    }
    ui.activity.slice(-120).forEach((entry) => {
      list.appendChild(activityRow(entry));
    });
    list.scrollTop = list.scrollHeight;
  }

  function activityRow(entry) {
    const row = document.createElement("div");
    row.className = "activity-row";
    const time = document.createElement("span");
    time.className = "activity-time";
    time.textContent = entry.time || timeStamp();
    const message = document.createElement("span");
    message.textContent = entry.message || "";
    row.append(time, message);
    return row;
  }

  function appendActivity(entry) {
    if (!entry || !entry.message) return;
    ui.activity.push(entry);
    if (ui.activity.length > 120) ui.activity = ui.activity.slice(-120);
    const list = $("activity-list");
    const empty = list.querySelector(".activity-empty");
    if (empty) empty.remove();
    const nearBottom =
      list.scrollHeight - list.scrollTop - list.clientHeight < 48;
    list.appendChild(activityRow(entry));
    while (list.children.length > 120) list.removeChild(list.firstElementChild);
    if (nearBottom) list.scrollTop = list.scrollHeight;
  }

  function tickCountdown() {
    const label = $("countdown");
    const caption = $("countdown-caption");
    const state = ui.state || {};
    const paused = Boolean(ui.config && ui.config.automation_paused);
    if (state.state === "disabled") {
      label.textContent = "Paused";
      label.className = "countdown is-quiet text-gray";
      caption.textContent = "detection is off";
      return;
    }
    if (state.state === "starting" || !ui.bootstrapDone) {
      label.textContent = "—";
      label.className = "countdown is-quiet";
      caption.textContent = "starting";
      return;
    }
    if (paused || state.state === "paused") {
      label.textContent = "Paused";
      label.className = "countdown is-quiet text-red";
      caption.textContent = "automation paused";
      return;
    }

    let target = parseDate(state.reset_at);
    const retry = parseDate(state.retry_at);
    let retrying = false;
    if (target && target.getTime() <= Date.now() && retry) {
      target = retry;
      retrying = true;
    }

    if (!target) {
      label.textContent = "—";
      const quietTone =
        state.state === "error" ||
        state.state === "needs_review" ||
        state.state === "unverified"
          ? "text-red"
          : state.state === "not_found" ||
              state.state === "not_ready" ||
              state.state === "paused"
            ? "text-gray"
            : state.state === "possible_limit"
              ? "text-orange"
              : state.state === "ready" || state.state === "complete"
                ? "text-green"
                : "";
      label.className = `countdown is-quiet ${quietTone}`;
      const captions = {
        idle: "no active limit",
        sent: "message submitted",
        submitted_unconfirmed: "submission unverified",
        sending: "sending now",
        not_found: "waiting for the app",
        not_ready: "waiting for the app",
        error: "needs attention",
        deferred: "waiting",
        starting: "starting",
        paused: "automation paused",
        possible_limit: "possible limit — verify manually",
        needs_review: "needs your review",
        unverified: "window identity unverified",
        ready: "ready to send",
        responding: "agent responding",
        waiting_for_response: "agent responding",
        complete: "complete",
        cancelled: "cancelled",
        stopped: "stopped",
      };
      caption.textContent = captions[state.state] || "no active limit";
      return;
    }

    const remaining = Math.floor((target.getTime() - Date.now()) / 1000);
    if (remaining <= 0) {
      label.textContent = "Ready";
      label.className = "countdown text-green";
      caption.textContent = "checking the app now";
      return;
    }

    const hours = Math.floor(remaining / 3600);
    const minutes = Math.floor((remaining % 3600) / 60);
    const seconds = remaining % 60;
    label.textContent = hours
      ? `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`
      : `${pad(minutes)}:${pad(seconds)}`;
    label.className = "countdown";
    caption.textContent = retrying ? "retrying after reset" : "until reset";
  }

  function scheduleCountdown() {
    if (ui.countdownTimer) {
      clearTimeout(ui.countdownTimer);
      ui.countdownTimer = null;
    }
    if (document.visibilityState !== "visible") return;
    if (!ui.bootstrapDone || !ui.state) return;
    const paused = Boolean(ui.config && ui.config.automation_paused);
    if (paused) return;
    const state = ui.state;
    const active =
      Boolean(state.reset_at || state.retry_at) ||
      ["waiting", "sending", "starting", "possible_limit"].includes(state.state);
    if (!active) return;
    ui.countdownTimer = setTimeout(() => {
      ui.countdownTimer = null;
      tickCountdown();
      scheduleCountdown();
    }, 1000);
  }

  function parseDate(value) {
    if (!value) return null;
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function pad(value) {
    return String(value).padStart(2, "0");
  }

  function timeStamp() {
    const now = new Date();
    return `${pad(now.getHours())}:${pad(now.getMinutes())}`;
  }

  function titleCase(value) {
    return String(value || "")
      .replace(/_/g, " ")
      .replace(/\b\w/g, (letter) => letter.toUpperCase());
  }

  /* -------------------------------------------------------------------------
     Config writes
  ------------------------------------------------------------------------- */

  async function saveConfig(changes, options = {}) {
    if (!ui.config) return null;
    try {
      const result = await api("/api/config", { method: "POST", body: changes });
      if (result && result.config) {
        ui.config = result.config;
        if (!options.silent) renderConfig(result.config, { preserveFocus: true });
      }
      if (!options.silent) settingsSaved();
      return result ? result.config : null;
    } catch (error) {
      console.error(error);
      showToast(`Could not save: ${error.message}`, true);
      if (ui.config) renderConfig(ui.config, { preserveFocus: true });
      return null;
    }
  }

  function settingsSaved() {
    const status = $("settings-status");
    status.textContent = "Saved just now";
    status.className = "page-note text-green";
    if (ui.settingsTimer) clearTimeout(ui.settingsTimer);
    ui.settingsTimer = setTimeout(() => {
      status.textContent = "Changes save automatically";
      status.className = "page-note";
    }, 2200);
  }

  function showMessageSaved(text, color = "green", ms = 1600) {
    const note = $("message-saved");
    note.textContent = text;
    note.className = `muted-note ${color === "green" ? "text-green" : color === "accent" ? "text-blue" : ""}`;
    ui.lastMessageSaved += 1;
    const token = ui.lastMessageSaved;
    setTimeout(() => {
      if (token !== ui.lastMessageSaved) return;
      note.textContent = "Draft saves automatically";
      note.className = "muted-note";
    }, ms);
  }

  async function saveDraft(immediate = false) {
    if (!ui.config) return;
    const value = $("message-box").value.trim();
    if (!value) return;
    if (ui.messageTimer) {
      clearTimeout(ui.messageTimer);
      ui.messageTimer = null;
    }
    if (!immediate) {
      ui.messageTimer = setTimeout(() => saveDraft(true), 700);
      return;
    }
    if (value === ui.config.message) {
      showMessageSaved("Saved just now", "green");
      return;
    }
    const config = await saveConfig({ message: value }, { silent: true });
    if (config) {
      ui.config.message = config.message;
      if ($("message-box").value.trim() === config.message) {
        $("message-box").dataset.dirty = "0";
      }
      showMessageSaved("Saved just now", "green");
    }
  }

  function resetSendButton() {
    ui.sendPending = false;
    if (ui.sendTimer) {
      clearTimeout(ui.sendTimer);
      ui.sendTimer = null;
    }
    const button = $("send-now");
    button.textContent = "Send now";
    renderPausedState();
  }

  async function sendNow() {
    if (ui.sendPending) return;
    const blocked = sendBlockedReason();
    if (blocked) {
      showToast(blocked, true);
      renderPausedState();
      return;
    }
    const message = $("message-box").value.trim();
    if (!message) {
      showToast("Write a message before sending.");
      return;
    }
    if (
      !window.confirm(
        `Send this message now to ${currentSendDestination()}? It will be submitted once.`,
      )
    ) {
      return;
    }
    ui.sendPending = true;
    const button = $("send-now");
    button.disabled = true;
    button.textContent = "Sending…";
    if (ui.sendTimer) clearTimeout(ui.sendTimer);
    ui.sendTimer = setTimeout(resetSendButton, 120000);
    try {
      const result = await api("/api/send", {
        method: "POST",
        body: { message },
      });
      if (result && result.config) {
        ui.config = result.config;
        renderConfig(result.config, { preserveFocus: true });
      }
      showToast("Send requested — watch the status panel for the result.");
    } catch (error) {
      showToast(`Could not send: ${error.message}`, true);
      resetSendButton();
    }
  }

  async function setDetection(enabled) {
    setSwitch($("detection-switch"), enabled);
    $("detection-label").textContent = enabled ? "Detection on" : "Detection off";
    try {
      const result = await api("/api/detection", {
        method: "POST",
        body: { enabled },
      });
      if (result && result.config) {
        ui.config = result.config;
        renderConfig(result.config, { preserveFocus: true });
      }
    } catch (error) {
      setSwitch($("detection-switch"), !enabled);
      $("detection-label").textContent = !enabled ? "Detection on" : "Detection off";
      if (invoke) {
        invoke("set_tray_detection", { enabled: !enabled }).catch(() => {});
      }
      showToast(`Could not change detection: ${error.message}`, true);
    }
  }

  function setChatsBusy(busy) {
    ["refresh-chats", "refresh-terminal-tabs"].forEach((id) => {
      const button = $(id);
      if (!button) return;
      button.disabled = busy;
      button.textContent = busy ? "Reading…" : "Refresh";
    });
  }

  async function refreshChats(silent = false) {
    const terminal = Boolean(ui.config && ui.config.app_target === "terminal");
    const hint = terminal ? $("terminal-tab-hint") : $("chat-hint");
    if (!silent) {
      setChatsBusy(true);
      if (hint) {
        hint.textContent = terminal
          ? "Reading terminal tabs…"
          : "Reading the sidebar…";
      }
      if (ui.chatsTimer) clearTimeout(ui.chatsTimer);
      ui.chatsTimer = setTimeout(() => setChatsBusy(false), 5000);
    }
    try {
      await api("/api/chats/refresh", { method: "POST", body: {} });
    } catch (error) {
      if (!silent) showToast(`Could not read chats: ${error.message}`, true);
    }
  }

  function applyAttachmentResult(result) {
    if (!ui.config || !result) return;
    if (Array.isArray(result.attachments)) {
      ui.config.attachments = result.attachments.slice();
    }
    if (Array.isArray(result.metadata)) {
      ui.attachmentMetadata = result.metadata.slice();
    }
    if (result.provider) {
      const provider = result.provider.provider || currentProvider();
      ui.providerCapabilities = {
        ...(ui.providerCapabilities || {}),
        [provider]: result.provider,
      };
    }
    if (Array.isArray(result.metadata) || result.provider) {
      renderProviderNote();
    }
    renderAttachments(true);
  }

  function attachmentProblemText(result) {
    const errors = Array.isArray(result.errors) ? result.errors : [];
    if (!errors.length) return "";
    return errors
      .slice(0, 3)
      .map((item) => `${item.name || "File"}: ${item.reason || "not accepted"}`)
      .join(" ");
  }

  async function addPaths(paths) {
    if (!Array.isArray(paths) || !paths.length) return;
    try {
      const result = await api("/api/attachments", {
        method: "POST",
        body: { action: "add", paths },
      });
      applyAttachmentResult(result);
      const problems = attachmentProblemText(result);
      if (result.message) {
        $("attachment-hint").textContent = problems
          ? `${result.message} ${problems}`
          : result.message;
        $("attachment-hint").className = result.added && !problems
          ? "muted-note text-green"
          : result.added
            ? "muted-note text-orange"
            : "muted-note text-orange";
        if (result.added) showToast(result.message);
        else if (problems) showToast(problems, true);
      } else if (problems) {
        $("attachment-hint").textContent = problems;
        $("attachment-hint").className = "muted-note text-orange";
        showToast(problems, true);
      } else {
        $("attachment-hint").textContent = "No new attachments added.";
        $("attachment-hint").className = "muted-note text-orange";
      }
    } catch (error) {
      showToast(`Could not add attachments: ${error.message}`, true);
    }
  }

  async function pickFiles() {
    if (!invoke) {
      showToast("File picking is available in the desktop app.");
      return;
    }
    try {
      const paths = await invoke("pick_files");
      if (Array.isArray(paths) && paths.length) await addPaths(paths);
    } catch (error) {
      showToast(`Could not open the file picker: ${error.message}`, true);
    }
  }

  async function pasteImages() {
    try {
      const result = await api("/api/attachments", {
        method: "POST",
        body: { action: "paste" },
      });
      applyAttachmentResult(result);
      const text = result.message || "No image found on the clipboard.";
      $("attachment-hint").textContent = text;
      $("attachment-hint").className = result.added
        ? "muted-note text-green"
        : "muted-note";
    } catch (error) {
      showToast(`Could not read the clipboard: ${error.message}`, true);
    }
  }

  async function removeAttachment(path) {
    try {
      const result = await api("/api/attachments", {
        method: "POST",
        body: { action: "remove", path },
      });
      applyAttachmentResult(result);
      releaseThumbnail(path);
      $("attachment-hint").textContent = "Attachment removed.";
      $("attachment-hint").className = "muted-note";
    } catch (error) {
      showToast(`Could not remove the attachment: ${error.message}`, true);
    }
  }

  /* -------------------------------------------------------------------------
     Appearance
  ------------------------------------------------------------------------- */

  function applyTheme(theme, persist = false) {
    const value = theme === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = value;
    setSwitch($("light-switch"), value === "light");
    if (invoke) {
      invoke("set_window_theme", { theme: value }).catch(() => {});
    }
    if (persist) {
      saveConfig({ theme: value }, { silent: true });
      appendActivity({
        time: timeStamp(),
        message:
          value === "light" ? "Light theme enabled." : "Dark theme enabled.",
      });
    }
  }

  function applyScale(scale, persist = false) {
    const value = UI_SCALES.includes(Number(scale)) ? Number(scale) : 100;
    document.documentElement.style.setProperty("--ui-scale", value / 100);
    document.querySelectorAll("[data-scale]").forEach((button) => {
      const active = Number(button.dataset.scale) === value;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    if (invoke) {
      invoke("apply_ui_scale", { scale: value }).catch(() => {});
    }
    if (persist) {
      saveConfig({ ui_scale: value }, { silent: true });
      appendActivity({
        time: timeStamp(),
        message: `Interface scale set to ${value}%.`,
      });
    }
  }

  function applyFont(font, persist = false) {
    const value =
      typeof ACCLogic.normalizeFont === "function"
        ? ACCLogic.normalizeFont(font)
        : String(font || "system").toLowerCase() === "opendyslexic"
          ? "opendyslexic"
          : "system";
    document.documentElement.dataset.font = value;
    document.querySelectorAll("button[data-font]").forEach((button) => {
      const active = button.dataset.font === value;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    if (persist) {
      saveConfig({ font_family: value }, { silent: true }).then((saved) => {
        if (saved) settingsSaved();
      });
      appendActivity({
        time: timeStamp(),
        message:
          value === "opendyslexic"
            ? "OpenDyslexic text font enabled."
            : "System text font enabled.",
      });
    }
  }

  async function setCloseToTray(enabled) {
    if (!invoke) return;
    try {
      await invoke("set_close_to_tray", { enabled: Boolean(enabled) });
    } catch (error) {
      console.warn("Could not set close-to-tray", error);
    }
  }

  async function syncStartup(config) {
    if (!invoke || ui.startupSynced) return;
    ui.startupSynced = true;
    try {
      const enabled = Boolean(await invoke("startup_enabled"));
      const wanted = Boolean(config.start_with_windows);
      if (wanted && !enabled) {
        const ok = await invoke("set_startup", { enabled: true });
        if (!ok) {
          config.start_with_windows = false;
          if (ui.config) ui.config.start_with_windows = false;
          setSwitch($("startup-switch"), false);
          await saveConfig({ start_with_windows: false }, { silent: true });
        } else {
          setSwitch($("startup-switch"), true);
        }
      } else if (!wanted && enabled) {
        // Config is the source of truth: a stale native autostart entry left
        // behind by a reset or migration is disabled, never re-enabled.
        try {
          await invoke("set_startup", { enabled: false });
        } catch (error) {
          console.warn("Could not disable stale startup entry", error);
        }
        setSwitch($("startup-switch"), false);
      } else {
        setSwitch($("startup-switch"), wanted);
      }
    } catch (error) {
      console.warn("Could not read the startup setting", error);
    }
  }

  async function toggleStartup(enabled) {
    if (!invoke) {
      showToast("Startup is controlled by the desktop app.");
      setSwitch($("startup-switch"), !enabled);
      return;
    }
    try {
      const result = await invoke("set_startup", { enabled });
      if (Boolean(result) !== Boolean(enabled)) {
        throw new Error("The startup entry could not be updated.");
      }
      await saveConfig({ start_with_windows: enabled }, { silent: true });
      settingsSaved();
    } catch (error) {
      setSwitch($("startup-switch"), !enabled);
      showToast(error.message, true);
    }
  }

  /* -------------------------------------------------------------------------
     Event binding
  ------------------------------------------------------------------------- */

  function bindPageNavigation() {
    document.querySelectorAll(".nav-item").forEach((button) => {
      button.addEventListener("click", () => showPage(button.dataset.page));
    });
  }

  function showPage(page) {
    if (!PAGE_META[page]) return;
    ui.page = page;
    document.querySelectorAll(".nav-item").forEach((button) => {
      const active = button.dataset.page === page;
      button.classList.toggle("is-active", active);
      if (active) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
    document.querySelectorAll(".page").forEach((section) => {
      section.classList.toggle("is-active", section.id === `page-${page}`);
    });
    setText("page-title", PAGE_META[page][0]);
    setText("page-subtitle", PAGE_META[page][1]);
    if (page === "settings" && !ui.chats.length) {
      refreshChats(true);
    } else if (page === "tasks") {
      renderQueue();
    } else if (page === "about") {
      renderUpdate();
    }
  }

  function bindSwitchKeyboard(element) {
    if (!element) return;
    element.addEventListener("keydown", (event) => {
      if (event.key !== " " && event.key !== "Enter") return;
      event.preventDefault();
      element.click();
    });
  }

  function bindSwitch(id, handler) {
    const element = $(id);
    if (!element) return;
    element.addEventListener("click", () => {
      const next = !isSwitchOn(element);
      setSwitch(element, next);
      handler(next);
    });
    bindSwitchKeyboard(element);
  }

  function bindStaticHandlers() {
    bindSwitch("detection-switch", (value) => setDetection(value));
    bindSwitch("dev-mode-switch", (value) =>
      saveConfig({ claude_dev_mode: value }),
    );
    bindSwitch("startup-switch", (value) => toggleStartup(value));
    bindSwitch("tray-switch", (value) => {
      saveConfig({ minimize_to_tray: value });
      setCloseToTray(value);
    });
    bindSwitch("launch-switch", (value) =>
      saveConfig({ launch_if_missing: value }),
    );
    bindSwitch("drafts-switch", (value) =>
      saveConfig({ preserve_drafts: value }),
    );
    bindSwitch("active-switch", (value) =>
      saveConfig({ defer_when_active: value }),
    );
    bindSwitch("locked-switch", (value) =>
      saveConfig({ pause_when_locked: value }),
    );
    bindSwitch("light-switch", (value) =>
      applyTheme(value ? "light" : "dark", true),
    );
    bindSwitch("terminal-paths-switch", (value) =>
      saveConfig({ terminal_include_file_paths: value }),
    );

    document.querySelectorAll("[data-target]").forEach((button) => {
      button.addEventListener("click", async () => {
        const target = button.dataset.target;
        if (!APP_LABELS[target]) return;
        await saveConfig({ app_target: target });
        appendActivity({
          time: timeStamp(),
          message: `Target app set to ${APP_LABELS[target]}.`,
        });
        refreshChats(true);
      });
    });

    document.querySelectorAll("[data-scale]").forEach((button) => {
      button.addEventListener("click", () => {
        applyScale(Number(button.dataset.scale), true);
      });
    });

    document.querySelectorAll("button[data-font]").forEach((button) => {
      button.addEventListener("click", () => {
        applyFont(button.dataset.font, true);
      });
    });

    $("home-new-task").addEventListener("click", () => {
      showPage("tasks");
      openQueueForm(null);
    });
    $("home-open-tasks").addEventListener("click", () => showPage("tasks"));
    $("home-open-tasks-card").addEventListener("click", () => showPage("tasks"));
    $("home-attention-action").addEventListener(
      "click",
      handleHomeAttentionAction,
    );
    $("send-now").addEventListener("click", sendNow);
    $("check-status").addEventListener("click", checkStatus);
    $("pause-automation").addEventListener("click", () => {
      setAutomationPaused(!(ui.config && ui.config.automation_paused));
    });
    $("paused-resume").addEventListener("click", () => setAutomationPaused(false));
    $("task-action-pause").addEventListener("click", () => taskAction("pause"));
    $("task-action-takeover").addEventListener("click", () => taskAction("takeover"));
    $("task-action-complete").addEventListener("click", () => taskAction("mark_complete"));
    $("task-action-cancel").addEventListener("click", () => taskAction("cancel"));
    $("task-action-resume").addEventListener("click", () => taskAction("resume_reviewed"));
    bindSwitch("queue-auto-advance-switch", (value) =>
      saveConfig({ queue_auto_advance: value }),
    );
    bindSwitch("queue-dry-mode-switch", (value) =>
      saveConfig({ dry_run: value }),
    );
    $("queue-order").addEventListener("change", (event) => {
      saveConfig({
        queue_order:
          event.target.value === "eligible_first"
            ? "eligible_first"
            : "sequential",
      });
    });
    $("queue-add-toggle").addEventListener("click", () => {
      if (ui.queueFormOpen) closeQueueForm();
      else openQueueForm(null);
    });
    $("queue-cancel-edit").addEventListener("click", () => closeQueueForm());
    $("queue-list").addEventListener("click", onQueueListClick);
    $("queue-form").addEventListener("submit", submitQueueForm);
    const onQueueFormEdit = (event) => {
      updateQueueFormDirty();
      if (event.target && event.target.id) {
        clearQueueFieldError(event.target.id);
      }
    };
    $("queue-form").addEventListener("input", onQueueFormEdit);
    $("queue-form").addEventListener("change", onQueueFormEdit);
    $("queue-provider").addEventListener("change", updateQueueAttachmentsLabel);
    $("queue-dry-run").addEventListener("click", previewQueue);
    $("queue-use-current-chat").addEventListener("click", useCurrentChatForQueue);
    $("queue-pick-images").addEventListener("click", pickQueueImages);
    $("queue-pick-files").addEventListener("click", pickQueueFiles);
    $("queue-attach-current").addEventListener(
      "click",
      useCurrentAttachmentsForQueue,
    );
    $("queue-clear-attachments").addEventListener("click", () => {
      ui.queueEditAttachments = [];
      ui.queueEditMetadata = [];
      updateQueueAttachmentsLabel();
      updateQueueFormDirty();
    });
    $("permission-toggle").addEventListener("click", () => {
      if (ui.permissionBusy) return;
      const toggle = $("permission-toggle");
      const next = !isSwitchOn(toggle);
      setSwitch(toggle, next);
      togglePermissionAssistant(next);
    });
    bindSwitchKeyboard($("permission-toggle"));
    $("permission-emergency").addEventListener(
      "click",
      emergencyPausePermission,
    );
    $("permission-rule-button").addEventListener("change", (event) => {
      const addButton = $("permission-add-rule");
      if (addButton) addButton.disabled = !event.target.value;
    });
    $("permission-refresh-targets").addEventListener(
      "click",
      scanPermissionTargets,
    );
    $("permission-confirm-target").addEventListener(
      "click",
      confirmPermissionTarget,
    );
    $("permission-clear-target").addEventListener(
      "click",
      clearPermissionTarget,
    );
    $("permission-preview-only").addEventListener("change", (event) => {
      saveConfig({ permission_assistant_preview_only: Boolean(event.target.checked) });
    });
    $("permission-add-rule").addEventListener(
      "click",
      addPermissionRuleFromObserved,
    );
    $("permission-clear-history").addEventListener(
      "click",
      clearPermissionHistory,
    );
    $("verify-chat").addEventListener("click", verifyChat);
    $("identity-confirm").addEventListener("click", confirmIdentity);
    $("update-check").addEventListener("click", checkForUpdates);
    $("update-install").addEventListener("click", startUpdate);
    $("update-install-card").addEventListener("click", startUpdate);

    $("message-box").addEventListener("input", () => {
      $("message-box").dataset.dirty = "1";
      saveDraft(false);
    });
    $("message-box").addEventListener("blur", () => saveDraft(true));

    $("preset-select").addEventListener("change", (event) => {
      const value = event.target.value;
      if (!value) return;
      $("message-box").value = value;
      $("message-box").dataset.dirty = "0";
      refreshMarkdownPreview($("message-box"), true);
      saveConfig({ message: value }, { silent: true });
      showMessageSaved("Preset loaded", "accent", 1400);
      event.target.value = "";
    });

    $("save-preset").addEventListener("click", async () => {
      const text = $("message-box").value.trim();
      if (!text) return;
      const saved = ui.config ? ui.config.saved_messages || [] : [];
      const next = saved.includes(text) ? saved : [...saved, text];
      await saveConfig({ message: text, saved_messages: next });
      renderPresets(true);
      showMessageSaved("Preset saved", "green", 1600);
    });

    $("refresh-chats").addEventListener("click", () => refreshChats(false));
    $("chat-select").addEventListener("change", (event) => {
      const name = event.target.value;
      saveConfig({ chat_name: name });
      appendActivity({
        time: timeStamp(),
        message: name
          ? `Chat set to "${name}".`
          : "Using the currently open chat.",
      });
    });

    $("refresh-terminal-tabs").addEventListener("click", () =>
      refreshChats(false),
    );
    $("terminal-tab-select").addEventListener("change", (event) => {
      const name = event.target.value;
      saveConfig({ terminal_tab: name });
      appendActivity({
        time: timeStamp(),
        message: name
          ? `Terminal tab set to "${name}".`
          : "Using the active terminal tab.",
      });
    });

    [
      ["terminal-title-input", "terminal_title", "Terminal window title"],
      ["terminal-session-input", "terminal_session_id", "Terminal session"],
      [
        "terminal-command-input",
        "terminal_restore_command",
        "Terminal restore command",
      ],
      [
        "terminal-dir-input",
        "terminal_working_dir",
        "Terminal working directory",
      ],
    ].forEach(([id, field, label]) => {
      const input = $(id);
      if (!input) return;
      input.addEventListener("change", async () => {
        await saveConfig({ [field]: input.value.trim() });
        appendActivity({
          time: timeStamp(),
          message: `${label} updated.`,
        });
      });
      input.addEventListener("keydown", submitOnEnter);
    });

    $("terminal-ready-input").addEventListener("change", async () => {
      const value = Number.parseInt($("terminal-ready-input").value, 10);
      if (!Number.isFinite(value) || value < 3 || value > 120) {
        $("terminal-ready-input").value = String(
          ui.config ? ui.config.terminal_ready_seconds ?? 12 : 12,
        );
        showToast("Ready wait must be 3–120 seconds.", true);
        return;
      }
      await saveConfig({ terminal_ready_seconds: value });
    });
    $("terminal-ready-input").addEventListener("keydown", submitOnEnter);

    $("paste-images").addEventListener("click", pasteImages);
    $("add-images").addEventListener("click", pickFiles);

    $("attachments-files-input").addEventListener("change", async () => {
      const input = $("attachments-files-input");
      const value = Number.parseInt(input.value, 10);
      if (!Number.isFinite(value) || value < 1 || value > 20) {
        input.value = String((ui.config && ui.config.attachments_max_files) || 8);
        showToast("Attachment limit must be 1–20 files.", true);
        return;
      }
      await saveConfig({ attachments_max_files: value });
    });
    $("attachments-files-input").addEventListener("keydown", submitOnEnter);
    $("attachments-mb-input").addEventListener("change", async () => {
      const input = $("attachments-mb-input");
      const value = Number.parseInt(input.value, 10);
      if (!Number.isFinite(value) || value < 1 || value > 100) {
        input.value = String((ui.config && ui.config.attachments_max_file_mb) || 25);
        showToast("Maximum attachment size must be 1–100 MB.", true);
        return;
      }
      await saveConfig({ attachments_max_file_mb: value });
    });
    $("attachments-mb-input").addEventListener("keydown", submitOnEnter);

    const dropZone = $("attachment-drop");
    if (dropZone) {
      const clearDrag = () => dropZone.classList.remove("is-dragover");
      ["dragenter", "dragover"].forEach((eventName) => {
        dropZone.addEventListener(eventName, (event) => {
          event.preventDefault();
          dropZone.classList.add("is-dragover");
        });
      });
      ["dragleave", "dragend", "drop"].forEach((eventName) => {
        dropZone.addEventListener(eventName, clearDrag);
      });
      dropZone.addEventListener("drop", async (event) => {
        event.preventDefault();
        clearDrag();
        const files = event.dataTransfer && event.dataTransfer.files;
        const paths = [];
        if (files && files.length) {
          for (const file of files) {
            if (file && typeof file.path === "string" && file.path) {
              paths.push(file.path);
            }
          }
        }
        if (paths.length) {
          await addPaths(paths);
        } else if (invoke) {
          await pickFiles();
        } else {
          showToast("Dropped files need the desktop app to read their paths.", true);
        }
      });
    }

    $("clear-activity").addEventListener("click", () => {
      ui.activity = [];
      renderActivity();
    });

    document.querySelectorAll("[data-url]").forEach((button) => {
      button.addEventListener("click", () => openUrl(button.dataset.url));
    });

    document.querySelectorAll("[data-open]").forEach((button) => {
      button.addEventListener("click", () => openTarget(button.dataset.open));
    });

    $("read-license").addEventListener("click", showLicense);
    $("license-close").addEventListener("click", () => {
      $("license-dialog").close();
    });
    $("license-dialog").addEventListener("click", (event) => {
      if (event.target === $("license-dialog")) $("license-dialog").close();
    });

    $("interval-input").addEventListener("change", saveNumericSettings);
    $("wake-input").addEventListener("change", saveNumericSettings);
    $("grace-input").addEventListener("change", saveNumericSettings);
    $("interval-input").addEventListener("keydown", submitOnEnter);
    $("wake-input").addEventListener("keydown", submitOnEnter);
    $("grace-input").addEventListener("keydown", submitOnEnter);

    document.addEventListener("keydown", (event) => {
      if (
        (event.ctrlKey || event.metaKey) &&
        event.key.toLowerCase() === "v"
      ) {
        const tag = (event.target && event.target.tagName) || "";
        if (tag !== "TEXTAREA" && tag !== "INPUT") {
          event.preventDefault();
          pasteImages();
        }
      }
    });
  }

  function submitOnEnter(event) {
    if (event.key === "Enter") {
      event.preventDefault();
      event.target.blur();
    }
  }

  async function saveNumericSettings() {
    if (!ui.config) return;
    const minutes = Number.parseInt($("interval-input").value, 10);
    if (!Number.isFinite(minutes) || minutes < 1 || minutes > 1440) {
      $("interval-input").value = String(
        Math.max(1, Math.round((ui.config.poll_seconds || 900) / 60)),
      );
      showToast("Check interval must be 1–1440 minutes.", true);
      return;
    }
    const wake = Number.parseInt($("wake-input").value, 10);
    if (!Number.isFinite(wake) || wake < 0 || wake > 300) {
      $("wake-input").value = String(ui.config.wake_early_seconds ?? 10);
      showToast("Wake early must be 0–300 seconds.", true);
      return;
    }
    const grace = Number.parseInt($("grace-input").value, 10);
    if (!Number.isFinite(grace) || grace < 0 || grace > 3600) {
      $("grace-input").value = String(ui.config.active_grace_seconds ?? 20);
      showToast("Idle grace must be 0–3600 seconds.", true);
      return;
    }
    await saveConfig({
      poll_seconds: minutes * 60,
      wake_early_seconds: wake,
      active_grace_seconds: grace,
    });
  }

  async function openUrl(url) {
    if (!url) return;
    try {
      await api("/api/open-url", { method: "POST", body: { url } });
    } catch (error) {
      window.open(url, "_blank", "noopener");
    }
  }

  async function openTarget(target) {
    try {
      await api("/api/open", { method: "POST", body: { target } });
    } catch (error) {
      showToast(`Could not open that folder: ${error.message}`, true);
    }
  }

  async function showLicense() {
    const dialog = $("license-dialog");
    const body = $("license-body");
    try {
      const response = await fetch(`${ui.apiBase}/api/license`, {
        headers: authHeaders(),
        cache: "no-store",
      });
      body.textContent = response.ok
        ? await response.text()
        : "The license text could not be loaded.";
    } catch (error) {
      body.textContent = "The license text could not be loaded.";
    }
    dialog.showModal();
    body.scrollTop = 0;
    body.focus();
  }

  /* -------------------------------------------------------------------------
     Updates
  ------------------------------------------------------------------------- */

  function versionLabel(value) {
    const text = String(value || "").trim();
    if (!text) return "";
    return text.startsWith("v") ? text : `v${text}`;
  }

  function renderUpdate() {
    const state = ui.update || {};
    const current = versionLabel(state.current_version || ui.version);
    const latest = versionLabel(state.latest_version);
    const installing = ui.updateInstalling;
    const downloading = ui.updateBusy || state.status === "downloading";
    const checking = ui.updateChecking || state.status === "checking";
    const ready = Boolean(state.downloaded) && !downloading && !installing;
    const available = Boolean(state.available && state.latest_version);
    const error = String(state.error || "");

    if ($("update-current")) $("update-current").textContent = current || "—";
    if ($("update-latest")) $("update-latest").textContent = latest || "—";

    let status = "Updates are checked automatically.";
    let isError = false;
    if (checking) {
      status = "Checking for updates…";
    } else if (installing) {
      status = `Installing ${latest}… The app will close and restart when the installer finishes.`;
    } else if (downloading) {
      status = `Downloading ${latest} and verifying its SHA-256 digest…`;
    } else if (available) {
      if (error) {
        status = `Update ${latest} is available, but the last attempt failed: ${error}`;
        isError = true;
      } else if (ready) {
        status = `${latest} is downloaded and verified. The app will close, install it, and restart.`;
      } else {
        status = `${latest} is available. You have ${current || "an older version"}.`;
      }
    } else if (state.status === "up_to_date") {
      status = `You're on the latest version (${current || "unknown"}).`;
    } else if (state.status === "error") {
      status = error
        ? `Couldn't check for updates: ${error}`
        : "Couldn't check for updates.";
      isError = true;
    }

    const statusNode = $("update-status");
    if (statusNode) {
      statusNode.textContent = status;
      statusNode.classList.toggle("is-error", isError);
    }

    const banner = $("update-banner");
    if (banner) banner.hidden = !available;
    if (available) {
      if ($("update-banner-version")) {
        $("update-banner-version").textContent = latest;
      }
      if ($("update-banner-message")) {
        let message;
        if (installing) {
          message = "Installing the update now. The app will restart when it finishes.";
        } else if (downloading) {
          message = "Downloading and verifying the installer…";
        } else if (error) {
          message = `You have ${current}. Last attempt failed: ${error}`;
        } else if (ready) {
          message = `Downloaded and verified. You have ${current}.`;
        } else {
          message = `You have ${current}. Downloads are verified before they install.`;
        }
        $("update-banner-message").textContent = message;
      }
    }

    const installLabel = installing
      ? "Installing…"
      : downloading
        ? "Downloading…"
        : ready
          ? `Install ${latest}`
          : `Update to ${latest}`;
    for (const id of ["update-install", "update-install-card"]) {
      const button = $(id);
      if (!button) continue;
      button.hidden = !available;
      button.textContent = installLabel;
      button.disabled = !available || installing || downloading || checking;
    }
    const check = $("update-check");
    if (check) {
      check.disabled = checking || downloading || installing;
      check.textContent = checking ? "Checking…" : "Check for updates";
    }
  }

  async function checkForUpdates() {
    if (ui.updateChecking || ui.updateBusy || ui.updateInstalling) return;
    ui.updateChecking = true;
    renderUpdate();
    try {
      const result = await api("/api/update/check", { method: "POST", body: {} });
      if (result && result.update) ui.update = result.update;
    } catch (error) {
      showToast(`Could not check for updates: ${error.message}`, true);
    } finally {
      ui.updateChecking = false;
      renderUpdate();
    }
  }

  async function startUpdate() {
    if (ui.updateBusy || ui.updateChecking || ui.updateInstalling) return;
    const state = ui.update || {};
    if (!state.available || !state.latest_version) return;
    if (state.downloaded) {
      await installUpdate();
      return;
    }
    ui.updateBusy = true;
    ui.update = { ...state, status: "downloading", error: "" };
    renderUpdate();
    let next = null;
    try {
      const result = await api("/api/update/download", {
        method: "POST",
        body: {},
      });
      next = result && result.update ? result.update : null;
      if (!result || !result.ok || !next || !next.downloaded) {
        ui.update = next || { ...state, status: "available" };
        showToast(
          (next && next.error) || "The update could not be downloaded.",
          true,
        );
        return;
      }
      ui.update = next;
    } catch (error) {
      ui.update = { ...(ui.update || state), status: "available" };
      showToast(`The update could not be downloaded: ${error.message}`, true);
      return;
    } finally {
      ui.updateBusy = false;
      renderUpdate();
    }
    if (next && next.downloaded) await installUpdate();
  }

  async function installUpdate() {
    const state = ui.update || {};
    if (!state.downloaded || ui.updateInstalling) return;
    if (!invoke) {
      showToast("Update downloaded. Installing is available in the desktop app.");
      return;
    }
    ui.updateInstalling = true;
    renderUpdate();
    try {
      await invoke("install_update");
      showToast("Installing update. The app will restart when it finishes.");
    } catch (error) {
      ui.updateInstalling = false;
      renderUpdate();
      const message =
        error && error.message ? error.message : String(error || "");
      showToast(message || "Could not start the update installer.", true);
    }
  }

  function showToast(message, isError = false) {
    const toast = $("toast");
    toast.textContent = message;
    toast.className = `toast is-visible${isError ? " is-error" : ""}`;
    if (ui.toastTimer) clearTimeout(ui.toastTimer);
    ui.toastTimer = setTimeout(() => {
      toast.className = "toast";
    }, 2600);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
