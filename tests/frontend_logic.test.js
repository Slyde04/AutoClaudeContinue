"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const logic = require("../desktop/ui-logic.js");

test("no task renders no task actions and hides the action area", () => {
  assert.deepEqual(logic.taskActionsFor("", false), []);
  assert.deepEqual(logic.taskActionsFor("paused", false), []);
  assert.deepEqual(logic.taskActionsFor("needs_user_review", false), []);
});

test("task actions follow valid backend transitions", () => {
  const keys = (status) =>
    logic.taskActionsFor(status, true).map((action) => action.key);

  for (const status of [
    "draft",
    "queued",
    "waiting_for_limit",
    "ready",
    "sending",
    "submitted_unconfirmed",
    "submitted_confirmed",
    "waiting_for_response",
  ]) {
    assert.deepEqual(keys(status), ["pause", "takeover", "complete", "cancel"]);
  }
  assert.deepEqual(keys("needs_user_review"), [
    "pause",
    "takeover",
    "complete",
    "cancel",
    "resume",
  ]);
  assert.deepEqual(keys("paused"), ["complete", "cancel", "resume"]);
  assert.deepEqual(keys("failed"), [
    "pause",
    "takeover",
    "complete",
    "cancel",
    "resume",
  ]);
  assert.deepEqual(keys("response_complete"), []);
  assert.deepEqual(keys("cancelled"), []);
  assert.deepEqual(keys("unknown_status"), []);
});

test("every dynamic task action has a unique button id and all are reachable", () => {
  const seen = new Map();
  for (const [status, actions] of Object.entries(logic.TASK_ACTIONS_BY_STATUS)) {
    const visible = logic.taskActionsFor(status, true);
    assert.equal(visible.length, actions.length, status);
    for (const action of visible) {
      assert.match(action.id, /^task-action-[a-z]+$/);
      if (!seen.has(action.key)) seen.set(action.key, action);
    }
  }
  assert.deepEqual(
    Array.from(seen.keys()).sort(),
    ["cancel", "complete", "pause", "resume", "takeover"],
  );
  assert.equal(new Set(Array.from(seen.values()).map((a) => a.id)).size, 5);
});

test("task next-step copy explains paused and review states", () => {
  assert.match(
    logic.taskNextAction({ status: "ready" }, true, true),
    /resume automation/i,
  );
  assert.match(
    logic.taskNextAction({ status: "needs_user_review" }, true, false),
    /review/i,
  );
  assert.doesNotMatch(
    logic.taskNextAction({ status: "response_complete" }, true, false),
    /mark complete/i,
  );
});

test("queue action plan exposes all actions and respects status gates", () => {
  const base = { paused: false, dryRun: false, index: 1, total: 3 };
  const allActions = (plan) => [
    ...plan.quick.map((item) => item.direction || item.action),
    ...plan.more.map((item) => item.action),
    ...plan.danger.map((item) => item.action),
  ];

  const ready = logic.queueJobActionPlan({ status: "ready" }, base);
  assert.deepEqual(
    ready.more.map((item) => item.action),
    ["edit", "duplicate", "send_now", "pause"],
  );
  assert.deepEqual(
    ready.danger.map((item) => item.action),
    ["complete", "cancel", "delete"],
  );
  assert.equal(ready.quick[0].disabled, false);
  assert.equal(ready.quick[1].disabled, false);

  const first = logic.queueJobActionPlan(
    { status: "ready" },
    { ...base, index: 0 },
  );
  assert.equal(first.quick[0].disabled, true);
  const last = logic.queueJobActionPlan(
    { status: "ready" },
    { ...base, index: 2 },
  );
  assert.equal(last.quick[1].disabled, true);

  const pausedSend = logic.queueJobActionPlan(
    { status: "queued" },
    { ...base, paused: true },
  ).more.find((item) => item.action === "send_now");
  assert.equal(pausedSend.disabled, true);
  const drySend = logic.queueJobActionPlan(
    { status: "queued" },
    { ...base, dryRun: true },
  ).more.find((item) => item.action === "send_now");
  assert.equal(drySend.disabled, true);

  const pausedJob = logic.queueJobActionPlan({ status: "paused" }, base);
  assert.ok(pausedJob.more.some((item) => item.action === "resume"));
  assert.ok(!pausedJob.more.some((item) => item.action === "pause"));
  assert.ok(!pausedJob.more.some((item) => item.action === "send_now"));

  const sending = logic.queueJobActionPlan({ status: "sending" }, base);
  assert.equal(
    sending.more.find((item) => item.action === "edit").disabled,
    true,
  );
  assert.equal(
    sending.danger.find((item) => item.action === "delete").disabled,
    true,
  );
  assert.ok(!sending.more.some((item) => item.action === "send_now"));

  const completed = logic.queueJobActionPlan({ status: "completed" }, base);
  assert.deepEqual(allActions(completed).sort(), [
    "delete",
    "down",
    "duplicate",
    "edit",
    "up",
  ]);
  const cancelled = logic.queueJobActionPlan({ status: "cancelled" }, base);
  assert.deepEqual(cancelled.danger.map((item) => item.action), ["delete"]);

  const needsReview = logic.queueJobActionPlan(
    { status: "needs_review" },
    base,
  );
  assert.ok(needsReview.more.some((item) => item.action === "pause"));
  assert.ok(needsReview.more.some((item) => item.action === "resume"));
});

test("queue next-step sentences cover every status and attention mode", () => {
  for (const status of [
    "draft",
    "queued",
    "waiting_limit",
    "waiting_response",
    "ready",
    "sending",
    "paused",
    "needs_review",
    "failed",
    "completed",
    "cancelled",
  ]) {
    const text = logic.queueNextStep({ status }, false, false);
    assert.ok(text.length > 8, status);
    assert.match(text, /[.!]$/, status);
  }
  assert.match(
    logic.queueNextStep({ status: "queued" }, true, false),
    /paused/i,
  );
  assert.match(
    logic.queueNextStep({ status: "queued" }, false, true),
    /dry run/i,
  );
  assert.match(
    logic.queueNextStep({ status: "completed" }, true, true),
    /completed/i,
  );
});

test("queue form validation reports inline field errors in focus order", () => {
  const errors = logic.validateQueueForm({
    name: "   ",
    prompt: "",
    maxCont: "21",
    maxRetries: "-1",
  });
  assert.deepEqual(Object.keys(errors).sort(), [
    "maxCont",
    "maxRetries",
    "name",
    "prompt",
  ]);
  assert.equal(logic.firstInvalidQueueField(errors), "name");

  const promptOnly = logic.validateQueueForm({
    name: "Continue project",
    prompt: "",
    maxCont: "1",
    maxRetries: "3",
  });
  assert.equal(logic.firstInvalidQueueField(promptOnly), "prompt");

  const advancedOnly = logic.validateQueueForm({
    name: "Continue project",
    prompt: "Continue",
    maxCont: "not-a-number",
    maxRetries: "11",
  });
  assert.deepEqual(Object.keys(advancedOnly).sort(), ["maxCont", "maxRetries"]);
  assert.equal(logic.firstInvalidQueueField(advancedOnly), "maxCont");

  assert.deepEqual(
    logic.validateQueueForm({
      name: "Continue project",
      prompt: "Continue",
      maxCont: "0",
      maxRetries: "0",
    }),
    {},
  );
  assert.ok(
    logic.validateQueueForm({
      name: "x".repeat(81),
      prompt: "x".repeat(50001),
      maxCont: "1",
      maxRetries: "3",
    }).name,
  );
});

test("queue form dirty detection catches meaningful edits only", () => {
  const initial = {
    name: "Continue",
    provider: "claude",
    chat: "",
    chatId: "",
    scheduling: "when_ready",
    completion: "after_submit",
    maxCont: "1",
    maxRetries: "3",
    autoCont: false,
    enabled: true,
    prompt: "Continue the task",
    contPrompt: "",
    attachments: ["C:/tmp/a.png"],
  };
  assert.equal(logic.isQueueFormDirty(initial, { ...initial }), false);
  assert.equal(
    logic.isQueueFormDirty(initial, { ...initial, name: "Continue " }),
    false,
  );
  assert.equal(
    logic.isQueueFormDirty(initial, { ...initial, name: "Renamed" }),
    true,
  );
  assert.equal(
    logic.isQueueFormDirty(initial, { ...initial, prompt: "Different" }),
    true,
  );
  assert.equal(
    logic.isQueueFormDirty(initial, { ...initial, autoCont: true }),
    true,
  );
  assert.equal(
    logic.isQueueFormDirty(initial, {
      ...initial,
      attachments: ["C:/tmp/a.png", "C:/tmp/b.png"],
    }),
    true,
  );
});

test("font preference normalisation is backwards compatible", () => {
  assert.equal(logic.normalizeFont(undefined), "system");
  assert.equal(logic.normalizeFont(""), "system");
  assert.equal(logic.normalizeFont("system"), "system");
  assert.equal(logic.normalizeFont(" OpenDyslexic "), "opendyslexic");
  assert.equal(logic.normalizeFont("comic-sans"), "system");
});

test("route metadata defines Home, Tasks, Settings and About", () => {
  assert.deepEqual(Object.keys(logic.PAGE_META), [
    "home",
    "tasks",
    "settings",
    "about",
  ]);
  assert.equal(logic.PAGE_META.tasks[0], "Tasks");
  assert.equal(logic.PAGE_META.about[0], "About");
  assert.ok(!("misc" in logic.PAGE_META));
});

test("attention guidance gives a safe next step for key error states", () => {
  assert.match(logic.attentionGuidance({ state: "error" }, false), /Check status/);
  assert.match(
    logic.attentionGuidance({ state: "needs_review" }, false),
    /Open Tasks/,
  );
  assert.match(
    logic.attentionGuidance({ state: "unverified" }, false),
    /Confirm the window identity/,
  );
  assert.match(logic.attentionGuidance({ state: "idle" }, true), /paused/i);
  assert.match(
    logic.attentionGuidance({ state: "not_found" }, false),
    /Open it/,
  );
});

test("queue summary mentions paused, dry-run and order only when relevant", () => {
  assert.match(logic.queueSummaryText([], {}), /No tasks yet/);
  const one = [{ status: "queued" }];
  const single = logic.queueSummaryText(one, {});
  assert.match(single, /1 task/);
  assert.doesNotMatch(single, /runs first/);
  const two = [{ status: "queued" }, { status: "paused" }];
  assert.match(
    logic.queueSummaryText(two, { orderPolicy: "sequential" }),
    /top task runs first/,
  );
  assert.match(
    logic.queueSummaryText(two, { orderPolicy: "eligible_first" }),
    /first eligible task runs first/,
  );
  assert.match(logic.queueSummaryText(two, { paused: true }), /paused/);
  assert.match(logic.queueSummaryText(two, { dryRun: true }), /dry run/);
});
