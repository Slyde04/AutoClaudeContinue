/* global module */
/* Pure UI decisions shared by the desktop frontend and the frontend tests. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.ACCLogic = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const PAGE_META = {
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

  const FONT_FAMILIES = ["system", "opendyslexic"];

  function normalizeFont(value) {
    const cleaned = String(value || "")
      .trim()
      .toLowerCase();
    return FONT_FAMILIES.includes(cleaned) ? cleaned : "system";
  }

  const TASK_ACTIONS = [
    {
      key: "pause",
      id: "task-action-pause",
      label: "Pause",
      className: "btn btn-outline btn-small",
    },
    {
      key: "takeover",
      id: "task-action-takeover",
      label: "Take over",
      className: "btn btn-soft btn-small",
    },
    {
      key: "complete",
      id: "task-action-complete",
      label: "Mark complete",
      className: "btn btn-soft btn-small",
    },
    {
      key: "cancel",
      id: "task-action-cancel",
      label: "Cancel task",
      className: "btn btn-danger-soft btn-small",
    },
    {
      key: "resume",
      id: "task-action-resume",
      label: "Resume reviewed",
      className: "btn btn-primary btn-small",
    },
  ];

  // Mirrors the explicit transition table in run_state.py so the card only
  // offers actions the backend can actually accept for the current status.
  const TASK_ACTIONS_BY_STATUS = {
    draft: ["pause", "takeover", "complete", "cancel"],
    queued: ["pause", "takeover", "complete", "cancel"],
    waiting_for_limit: ["pause", "takeover", "complete", "cancel"],
    ready: ["pause", "takeover", "complete", "cancel"],
    sending: ["pause", "takeover", "complete", "cancel"],
    submitted_unconfirmed: ["pause", "takeover", "complete", "cancel"],
    submitted_confirmed: ["pause", "takeover", "complete", "cancel"],
    waiting_for_response: ["pause", "takeover", "complete", "cancel"],
    needs_user_review: [
      "pause",
      "takeover",
      "complete",
      "cancel",
      "resume",
    ],
    paused: ["complete", "cancel", "resume"],
    failed: ["pause", "takeover", "complete", "cancel", "resume"],
    response_complete: [],
    response_completed: [],
    cancelled: [],
  };

  function taskActionsFor(status, hasTask) {
    if (!hasTask) return [];
    const keys = TASK_ACTIONS_BY_STATUS[String(status || "")] || [];
    return TASK_ACTIONS.filter((action) => keys.includes(action.key)).map(
      (action) => ({ ...action }),
    );
  }

  function taskNextAction(task, active, paused) {
    const status = String((task && task.status) || "");
    if (paused && active) {
      return "Automation paused — resume automation before continuing.";
    }
    switch (status) {
      case "draft":
      case "queued":
        return "Waiting for the scheduler.";
      case "waiting_for_limit":
        return "Waiting for the rate-limit window to reset.";
      case "ready":
        return "Ready to send when the target app is idle.";
      case "sending":
        return "Confirming the submission — do not interact with the app.";
      case "submitted_unconfirmed":
        return "Submission unconfirmed — review the chat before resuming.";
      case "submitted_confirmed":
      case "waiting_for_response":
        return "Waiting for the agent to finish responding.";
      case "response_complete":
        return "Response complete — review the answer in the app, then start a new task if needed.";
      case "needs_user_review":
        return task && task.resume_requires_opt_in
          ? "Review required — resume reviewed, mark complete, or cancel."
          : "Review required, then resume, mark complete, or cancel.";
      case "paused":
        return "Paused — use Resume reviewed when you are ready.";
      case "failed":
        return "Failed — resume reviewed or cancel.";
      case "cancelled":
        return "Cancelled — no further action.";
      default:
        return "No active task.";
    }
  }

  const QUEUE_ACTIVE_STATUSES = new Set([
    "queued",
    "waiting_limit",
    "waiting_response",
    "ready",
    "sending",
  ]);
  const QUEUE_SENDABLE_STATUSES = new Set(["queued", "waiting_limit", "ready"]);

  function queueNextStep(job, paused, dryRun) {
    const status = String((job && job.status) || "draft");
    if (status === "completed") return "Completed — no further action.";
    if (status === "cancelled") return "Cancelled — no further action.";
    if (dryRun) {
      return "Dry run mode is on — this task will not be sent.";
    }
    if (paused) {
      return "Automation is paused — resume automation before this task can run.";
    }
    switch (status) {
      case "draft":
        return "Draft — resume it when you are ready to queue it.";
      case "queued":
        return "Queued — waiting for its turn in the task tray.";
      case "waiting_limit":
        return "Waiting for the rate-limit window to reset.";
      case "waiting_response":
        return "Waiting for the agent to finish its response.";
      case "ready":
        return "Ready — sends when the target app is idle and verified.";
      case "sending":
        return "Sending now — confirm the submission in the app.";
      case "paused":
        return "Paused — resume it when you are ready.";
      case "needs_review":
        return "Needs review — check the app, then resume, complete, or cancel.";
      case "failed":
        return "Failed — resume reviewed or cancel.";
      default:
        return "No action needed.";
    }
  }

  function queueJobActionPlan(job, context) {
    const options = context || {};
    const status = String((job && job.status) || "draft");
    const paused = Boolean(options.paused);
    const dryRun = Boolean(options.dryRun);
    const index = Number(options.index) || 0;
    const total = Number(options.total) || 0;

    const quick = [
      {
        action: "reorder",
        direction: "up",
        id: "up",
        label: "Up",
        ariaLabel: "Move task up",
        className: "btn btn-ghost btn-tiny",
        disabled: index <= 0,
      },
      {
        action: "reorder",
        direction: "down",
        id: "down",
        label: "Down",
        ariaLabel: "Move task down",
        className: "btn btn-ghost btn-tiny",
        disabled: total > 0 && index >= total - 1,
      },
    ];

    const more = [
      {
        action: "edit",
        label: "Edit",
        className: "btn btn-outline btn-small",
        disabled: status === "sending",
      },
      {
        action: "duplicate",
        label: "Duplicate",
        className: "btn btn-soft btn-small",
        disabled: false,
      },
    ];

    if (QUEUE_SENDABLE_STATUSES.has(status)) {
      more.push({
        action: "send_now",
        label: "Send now",
        className: "btn btn-primary btn-small",
        disabled: paused || dryRun,
        confirm: true,
        title: paused
          ? "Resume automation first."
          : dryRun
            ? "Dry run mode never sends."
            : "Submit this task now.",
      });
    }

    if (
      [
        "draft",
        "queued",
        "waiting_limit",
        "waiting_response",
        "ready",
        "needs_review",
        "failed",
      ].includes(status)
    ) {
      more.push({
        action: "pause",
        label: "Pause",
        className: "btn btn-outline btn-small",
        disabled: false,
      });
    }

    if (["draft", "paused", "needs_review", "failed"].includes(status)) {
      more.push({
        action: "resume",
        label: "Resume",
        className: "btn btn-primary btn-small",
        disabled: false,
      });
    }

    const danger = [];
    if (status !== "completed" && status !== "cancelled") {
      danger.push(
        {
          action: "complete",
          label: "Mark complete",
          className: "btn btn-soft btn-small",
          disabled: false,
          confirm: true,
        },
        {
          action: "cancel",
          label: "Cancel task",
          className: "btn btn-danger-soft btn-small",
          disabled: false,
          confirm: true,
        },
      );
    }
    danger.push({
      action: "delete",
      label: "Delete",
      className: "btn btn-danger-soft btn-small",
      disabled: status === "sending",
      confirm: true,
    });

    return { quick, more, danger };
  }

  function validateQueueForm(values) {
    const source = values || {};
    const errors = {};
    const name = String(source.name || "").trim();
    if (!name) {
      errors.name = "Enter a task name.";
    } else if (name.length > 80) {
      errors.name = "Keep the task name to 80 characters or fewer.";
    }
    const prompt = String(source.prompt || "").trim();
    if (!prompt) {
      errors.prompt = "Write the message or image prompt for this task.";
    } else if (prompt.length > 50000) {
      errors.prompt = "Message is too long (50,000 characters maximum).";
    }
    const maxContRaw = String(source.maxCont ?? "").trim();
    const maxCont = Number(maxContRaw);
    if (
      !/^-?\d+$/.test(maxContRaw) ||
      !Number.isInteger(maxCont) ||
      maxCont < 0 ||
      maxCont > 20
    ) {
      errors.maxCont = "Use a whole number from 0 to 20.";
    }
    const maxRetriesRaw = String(source.maxRetries ?? "").trim();
    const maxRetries = Number(maxRetriesRaw);
    if (
      !/^-?\d+$/.test(maxRetriesRaw) ||
      !Number.isInteger(maxRetries) ||
      maxRetries < 0 ||
      maxRetries > 10
    ) {
      errors.maxRetries = "Use a whole number from 0 to 10.";
    }
    return errors;
  }

  const QUEUE_FIELD_ORDER = ["name", "prompt", "maxCont", "maxRetries"];

  function firstInvalidQueueField(errors) {
    const source = errors || {};
    for (const key of QUEUE_FIELD_ORDER) {
      if (source[key]) return key;
    }
    return "";
  }

  function queueFormSnapshot(values) {
    const source = values || {};
    return {
      name: String(source.name || "").trim(),
      provider: String(source.provider || "claude"),
      chat: String(source.chat || "").trim(),
      chatId: String(source.chatId || "").trim(),
      scheduling: String(source.scheduling || "when_ready"),
      completion: String(source.completion || "after_submit"),
      maxCont: String(source.maxCont ?? "").trim(),
      maxRetries: String(source.maxRetries ?? "").trim(),
      autoCont: Boolean(source.autoCont),
      enabled: Boolean(source.enabled),
      prompt: String(source.prompt || "").trim(),
      contPrompt: String(source.contPrompt || "").trim(),
      attachments: Array.isArray(source.attachments)
        ? source.attachments.slice()
        : [],
    };
  }

  function isQueueFormDirty(initial, current) {
    return (
      JSON.stringify(queueFormSnapshot(initial)) !==
      JSON.stringify(queueFormSnapshot(current))
    );
  }

  function attentionGuidance(state, paused) {
    if (paused) {
      return "Automation is paused. Resume automation when you are ready to run tasks or sends.";
    }
    const key = String((state && state.state) || "");
    switch (key) {
      case "starting":
        return "Connecting to the automation engine…";
      case "disabled":
        return "Detection is off. Turn Detection on when you want the app to watch for limits.";
      case "error":
        return "Automatic sending needs attention. Check that the target app is open, then run Check status.";
      case "not_found":
        return "The target app is not open. Open it, then run Check status.";
      case "not_ready":
        return "The target app could not be read. Bring it into view, then run Check status.";
      case "unverified":
        return "Confirm the window identity before sending.";
      case "needs_review":
        return "A task needs your review. Open Tasks to resume, complete, or cancel it.";
      case "possible_limit":
        return "A limit may be active. Wait for the reset timer or verify it in the app before sending.";
      case "paused":
        return "A task is paused. Resume it from the task card or task tray when ready.";
      case "ready":
        return "Ready to send when the target app is idle.";
      case "idle":
        return "Monitoring in the background. Nothing is needed from you.";
      default:
        return "No action needed right now.";
    }
  }

  function queueSummaryText(jobs, context) {
    const list = Array.isArray(jobs) ? jobs : [];
    const options = context || {};
    if (!list.length) {
      return "No tasks yet. Create a task to choose what to send and where.";
    }
    const activeCount = list.filter((job) =>
      QUEUE_ACTIVE_STATUSES.has(String(job && job.status)),
    ).length;
    const parts = [`${list.length} task${list.length === 1 ? "" : "s"}`];
    if (activeCount) parts.push(`${activeCount} active`);
    if (options.paused) parts.push("automation paused");
    else if (options.dryRun) parts.push("dry run");
    if (options.awaitingAdvance) parts.push("holding for auto-advance");
    if (list.length > 1) {
      parts.push(
        options.orderPolicy === "eligible_first"
          ? "first eligible task runs first"
          : "top task runs first",
      );
    }
    return parts.join(" · ");
  }

  return {
    PAGE_META,
    FONT_FAMILIES,
    normalizeFont,
    TASK_ACTIONS_BY_STATUS,
    taskActionsFor,
    taskNextAction,
    QUEUE_ACTIVE_STATUSES,
    QUEUE_SENDABLE_STATUSES,
    queueNextStep,
    queueJobActionPlan,
    validateQueueForm,
    firstInvalidQueueField,
    queueFormSnapshot,
    isQueueFormDirty,
    attentionGuidance,
    queueSummaryText,
  };
});
