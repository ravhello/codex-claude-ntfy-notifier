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
function start(seq, session = sid) { return native("session.execution.started", seq, session) }
function done(seq, session = sid) { return native("session.execution.succeeded", seq, session) }
function step(seq, id, session = sid) { return native("session.step.started", seq, session, { assistantMessageID: id }) }
function ended(seq, id, finish = "stop", session = sid) { return native("session.step.ended", seq, session, { assistantMessageID: id, finish }) }
function text(seq, id, value, ordinal = 0, session = sid) { return native("session.text.ended", seq, session, { assistantMessageID: id, ordinal, text: value }) }
function realForm(fields = {}) {
  return { id: questionID, sessionID: sid, title: "never send these private questions",
    metadata: { kind: "question", tool: { messageID: "msg_question_1", id: "call_actual" } },
    state: { status: "pending" }, ...fields }
}
function created(form) { return { type: "form.created", data: { form } } }

async function fixture() {
  const { createOpenCodeNotifier } = await modulePromise
  const state = new Map()
  const history = new Map()
  const forms = new Map()
  const packets = []
  const context = { session: {
    get: async ({ sessionID }) => state.get(sessionID),
    context: async ({ sessionID }) => history.get(sessionID),
    form: { get: async ({ sessionID, formID }) => forms.get(`${sessionID}/${formID}`) },
  } }
  function settled(seq, { sessionID = sid, outcome = "succeeded", title = "Titolo corrente", busy = 1, parent } = {}) {
    state.set(sessionID, { id: sessionID, ...(parent ? { parentID: parent } : {}), title,
      outcome, location: { directory: cwd }, time: { busy: TIME + busy, idle: TIME + seq } })
  }
  const notifier = createOpenCodeNotifier(context, async (notice) => { packets.push(notice); return true })
  return { state, history, forms, packets, context, notifier, settled }
}

test("only execution success delivers the stopped model step opening once with current title", async () => {
  const f = await fixture()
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
  const event = native("session.execution.failed", 10, sid, { error: { text: "never send raw provider error" } })
  n.observe({ ...event, durable: { ...event.durable, aggregateID: child } })
  n.observe({ ...event, id: "not_a_valid_id" })
  n.observe(event)
  await n.drain()
  assert.deepEqual(f.packets, [{ kind: "failure", session_id: sid, event_id: event.id, title: "Titolo corrente", cwd, preview: "" }])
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
