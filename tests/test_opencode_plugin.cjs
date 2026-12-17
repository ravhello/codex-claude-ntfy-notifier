const test = require("node:test")
const assert = require("node:assert/strict")
const { readFile } = require("node:fs/promises")
const { join } = require("node:path")

const modulePromise = readFile(join(__dirname, "..", "src", "opencode-ntfy.js")).then((data) =>
  import(`data:text/javascript;base64,${data.toString("base64")}`))

const sid = "ses_root_1"
const child = "ses_child_1"
const user = "msg_user_1"
const first = "msg_tool_1"
const last = "msg_final_1"
const questionID = "frm_question_1"
const cwd = "C:\\work\\project"
const TIME = 1700000000000

function native(type, seq, session = sid, fields = {}) {
  return { id: `evt_${session}_${seq}`, type, created: TIME + seq, data: { sessionID: session, ...fields },
    durable: { aggregateID: session, seq, version: 1 } }
}

function message(type, id, fields = {}) { return { type, id, ...fields } }
function idleMessage(event, outcome) {
  return message("idle", event.id.replace(/^evt_/, "msg_"), { outcome, time: { created: event.created },
    ...(outcome === "failed" ? { error: { type: "provider.rate-limit", message: "PRIVATE_TERMINAL_DETAIL" } } : {}) })
}
function start(seq, session = sid) { return native("session.execution.started", seq, session) }
function done(seq, session = sid) { return native("session.execution.succeeded", seq, session) }
function failed(seq, session = sid) {
  return native("session.execution.failed", seq, session, { error: { type: "provider.rate-limit", message: "PRIVATE_PROVIDER_DETAIL" } })
}
function step(seq, id, session = sid) { return native("session.step.started", seq, session, { assistantMessageID: id }) }
function ended(seq, id, finish = "stop", session = sid) { return native("session.step.ended", seq, session, { assistantMessageID: id, finish }) }
function text(seq, id, value, ordinal = 0, session = sid) { return native("session.text.ended", seq, session, { assistantMessageID: id, ordinal, text: value }) }
function realForm(fields = {}) {
  return { id: questionID, sessionID: sid, title: "never send these private questions",
    metadata: { kind: "question", tool: { messageID: "msg_question_1", id: "call_actual" } },
    state: { status: "pending" }, ...fields }
}
function created(form) { return { type: "form.created", data: { form } } }

async function fixture(options = {}) {
  const { createOpenCodeNotifier } = await modulePromise
  const state = new Map()
  const history = new Map()
  const forms = new Map()
  const packets = []
  const context = { session: {
    get: async ({ sessionID }) => state.get(sessionID),
    context: async ({ sessionID }) => history.get(sessionID),
    wait: async () => {},
    form: { get: async ({ sessionID, formID }) => forms.get(`${sessionID}/${formID}`) },
  } }
  function settled(seq, { sessionID = sid, outcome = "succeeded", title = "Titolo corrente", busy = 1, parent } = {}) {
    state.set(sessionID, { id: sessionID, ...(parent ? { parentID: parent } : {}), title,
      outcome, location: { directory: cwd }, time: { busy: TIME + busy, idle: TIME + seq } })
  }
  const notifier = createOpenCodeNotifier(context, async (notice) => { packets.push(notice); return true },
    { failureGraceMs: 0, ...options })
  return { state, history, forms, packets, context, notifier, settled }
}

test("only execution success delivers the stopped model step opening once with current title", async () => {
  const f = await fixture({ failureGraceMs: 900, sleep: () => { throw new Error("success must not wait for failure grace") } })
  const n = f.notifier
  for (const event of [start(1), step(2, first), text(3, first, "Interim result never copied"), ended(4, first, "tool-calls"),
    step(5, last), text(6, last, "second paragraph", 1), text(7, last, "Risposta verificata è 汉字", 0), ended(8, last)]) {
    n.observe(event)
  }
  await n.drain()
  assert.deepEqual(f.packets, [])
  f.settled(9, { title: "Titolo rinominato" })
  const terminal = done(9)
  n.observe(terminal)
  n.observe(terminal)
  await n.drain()
  n.observe(terminal)
  await n.drain()
  assert.deepEqual(f.packets, [{ kind: "complete", session_id: sid, event_id: terminal.id,
    title: "Titolo rinominato", cwd, preview: "Risposta verificata è 汉字\n\nsecond paragraph" }])
})

test("session errors, step/retry failures, interrupts and child session success stay quiet", async () => {
  const f = await fixture()
  const n = f.notifier
  f.settled(12, { sessionID: child, busy: 8, parent: sid })
  for (const event of [start(1), step(2, first), text(3, first, "UNSAFE PARTIAL"), native("session.step.failed", 4, sid, { assistantMessageID: first }),
    native("session.retry.scheduled", 5), native("session.error", 6), native("session.execution.interrupted", 7),
    start(8, child), step(9, last, child), text(10, last, "CHILD BODY", 0, child), ended(11, last, "stop", child), done(12, child)]) {
    n.observe(event)
  }
  await n.drain()
  assert.deepEqual(f.packets, [])
})

test("native root execution failed yields generic input only and invalid terminal identity is rejected", async () => {
  const f = await fixture()
  const n = f.notifier
  f.settled(10, { outcome: "failed" })
  const event = failed(10)
  f.history.set(sid, [idleMessage(event, "failed")])
  n.observe({ ...event, durable: { ...event.durable, aggregateID: child } })
  n.observe({ ...event, id: "not_a_valid_id" })
  n.observe(event)
  await n.drain()
  assert.deepEqual(f.packets, [{ kind: "failure", session_id: sid, event_id: event.id, title: "Titolo corrente", cwd, preview: "" }])
})

test("an immediate empty follow-up execution supersedes a failure before it is enqueued", async () => {
  let markStarted
  let release
  const graceStarted = new Promise((resolve) => { markStarted = resolve })
  const f = await fixture({ failureGraceMs: 900, sleep: (ms) => {
    assert.equal(ms, 900)
    return new Promise((resolve) => { release = resolve; markStarted() })
  } })
  const n = f.notifier
  const original = failed(10)
  n.observe(start(1))
  f.settled(10, { outcome: "failed" })
  f.history.set(sid, [idleMessage(original, "failed")])
  n.observe(original)
  try {
    assert.equal(await Promise.race([graceStarted.then(() => "settling"), n.drain().then(() => "drained")]), "settling",
      "the plugin must hold a failure before handing it to the durable sender")
    assert.deepEqual(f.packets, [])
    const emptyWake = start(11)
    const emptySuccess = done(12)
    emptyWake.created = original.created + 48
    emptySuccess.created = original.created + 158
    n.observe(emptyWake)
    f.history.set(sid, [idleMessage(original, "failed"), idleMessage(emptySuccess, "succeeded")])
    f.settled(168, { busy: 58 })
    n.observe(emptySuccess)
  } finally { release?.() }
  await n.drain()
  assert.deepEqual(f.packets, [], "a no-answer successor is neither a failure nor a completion notification")
})

test("authoritative newest idle suppresses a superseded failure even if its successor events were missed", async () => {
  const f = await fixture()
  const original = failed(10)
  const emptySuccess = done(12)
  emptySuccess.created = original.created + 191
  f.settled(201, { busy: 45 })
  f.history.set(sid, [idleMessage(original, "failed"), idleMessage(emptySuccess, "succeeded")])
  f.notifier.observe(original)
  await f.notifier.drain()
  assert.deepEqual(f.packets, [])
})

test("a failed session without the exact persisted failed idle stays quiet", async () => {
  const f = await fixture()
  const original = failed(10)
  f.settled(10, { outcome: "failed" })
  f.history.set(sid, [idleMessage(failed(9), "failed")])
  f.notifier.observe(original)
  await f.notifier.drain()
  assert.deepEqual(f.packets, [])
})

test("unnamed and timestamp-only titles use OpenCode's compact session label without leaking question content", async () => {
  for (const title of [null, "New session - 2026-12-17T17:03:40.123Z", "Titolo è 漢"]) {
    const f = await fixture({ failureGraceMs: 900, sleep: () => { throw new Error("questions must not wait for failure grace") } })
    const form = realForm()
    f.settled(4, { title })
    f.forms.set(`${sid}/${form.id}`, form)
    f.notifier.observe(created(form))
    await f.notifier.drain()
    assert.deepEqual(f.packets, [{ kind: "question", session_id: sid, event_id: form.id,
      title: title === "Titolo è 漢" ? title : "New session", cwd, preview: "" }])
    assert.doesNotMatch(JSON.stringify(f.packets), /never send these private questions/)
  }
})

test("fresh context can bind exact persisted idle sentinel; never use older or newer text", async () => {
  const f = await fixture()
  const n = f.notifier
  const ev = done(20)
  f.settled(20, { busy: 10 })
  const body = message("assistant", last, { finish: "stop", time: { created: TIME + 12, completed: TIME + 19 },
    content: [{ type: "reasoning", text: "PRIVATE REASONING" }, { type: "text", text: "Exact final" }] })
  f.history.set(sid, [message("user", user, { text: "PRIVATE USER", time: { created: TIME + 11 } }), body,
    message("idle", "msg_earlier", { outcome: "succeeded" })])
  n.observe(ev)
  await n.drain()
  assert.deepEqual(f.packets, [])
  const actual = done(21)
  f.settled(21, { busy: 10 })
  f.history.set(sid, [message("user", user, { text: "PRIVATE USER", time: { created: TIME + 11 } }), body,
    message("idle", actual.id.replace(/^evt_/, "msg_"), { outcome: "succeeded" })])
  n.observe(actual)
  await n.drain()
  assert.equal(f.packets.length, 1)
  assert.equal(f.packets[0].preview, "Exact final")
})

test("ordinary forms, global forms, subagents, answered forms and delivery races do not notify", async () => {
  const f = await fixture()
  const n = f.notifier
  f.settled(4)
  f.settled(4, { sessionID: child, parent: sid })
  const accepted = realForm()
  const unrelated = realForm({ id: "frm_unrelated", metadata: {}, sessionID: sid })
  const global = realForm({ id: "frm_global", sessionID: "global" })
  const stale = realForm({ id: "frm_stale", state: { status: "answered", answer: { secret: true } } })
  const nonRoot = realForm({ id: "frm_child", sessionID: child })
  const race = realForm({ id: "frm_race" })
  for (const form of [accepted, unrelated, global, stale, nonRoot, race]) {
    f.forms.set(`${form.sessionID}/${form.id}`, form)
    n.observe(created(form))
  }
  n.observe({ type: "form.replied", data: { id: race.id, sessionID: sid, answer: { private: 1 } } })
  n.observe(created(accepted))
  await n.drain()
  assert.deepEqual(f.packets, [{ kind: "question", session_id: sid, event_id: accepted.id, title: "Titolo corrente", cwd, preview: "" }])
})

test("terminal candidate is rejected when a new busy period arrives or background work remains", async () => {
  const f = await fixture()
  const n = f.notifier
  let release
  f.context.session.get = () => new Promise((resolve) => { release = resolve })
  f.settled(6)
  for (const event of [start(1), step(2, last), text(3, last, "A"), ended(4, last), done(6)]) n.observe(event)
  for (let i = 0; i < 10 && !release; i++) await Promise.resolve()
  assert.equal(typeof release, "function")
  n.observe(start(7))
  release(f.state.get(sid))
  await n.drain()
  assert.deepEqual(f.packets, [])
  for (const event of [step(8, last), text(9, last, "B"), ended(10, last)]) n.observe(event)
  n.recordIdle({ sessionID: sid, background: [{ kind: "shell", sessionID: sid }] })
  n.observe(done(11))
  await n.drain()
  assert.deepEqual(f.packets, [])
})
