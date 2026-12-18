import { homedir } from "node:os"
import { win32 } from "node:path"
import { setTimeout as delay } from "node:timers/promises"

const START = "session.execution.started"
const SUCCESS = "session.execution.succeeded"
const FAILURE = "session.execution.failed"
const INTERRUPTED = "session.execution.interrupted"
const TYPES = [START, SUCCESS, FAILURE, INTERRUPTED, "session.step.started", "session.step.ended",
  "session.step.failed", "session.text.ended", "form.created", "form.replied", "form.cancelled", "session.deleted"]
const SESSION_ID = /^ses_[A-Za-z0-9_-]{1,128}$/
const EVENT_ID = /^evt_[A-Za-z0-9_-]{1,128}$/
const MESSAGE_ID = /^msg_[A-Za-z0-9_-]{1,128}$/
const FORM_ID = /^frm_[A-Za-z0-9_-]{1,128}$/
const MAX_PREVIEW = 4000
const MAX_SESSIONS = 128
const MAX_TRACKED_IDS = 512
const MAX_PENDING = 24
const FAILURE_GRACE_MS = 900
const HISTORICAL_ROOT_TITLE = /^New session - \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/

const valid = (pattern, value) => typeof value === "string" && pattern.test(value)
const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key)
const millis = (value) => value instanceof Date ? value.valueOf() : Number.isSafeInteger(value) ? value : NaN

function limited(value, length) {
  if (typeof value !== "string" || length <= 0) return ""
  let end = Math.min(value.length, length)
  if (end < value.length && value.charCodeAt(end - 1) >= 0xd800 && value.charCodeAt(end - 1) <= 0xdbff) end--
  return value.slice(0, end).trim()
}

function retain(map, key, value, limit) {
  map.delete(key)
  map.set(key, value)
  if (map.size > limit) map.delete(map.keys().next().value)
}

function identity(event, sessionID) {
  return valid(EVENT_ID, event.id) && event.durable?.aggregateID === sessionID &&
    Number.isSafeInteger(event.durable.seq) && event.durable.seq >= 0
}

function rootSession(session, id) {
  return session?.id === id && (!own(session, "parentID") || session.parentID === undefined || session.parentID === null)
}

function describe(session) {
  // Match OpenCode's compact root label without borrowing the first prompt.
  const nativeTitle = limited(session.title, 180)
  return { title: !nativeTitle || HISTORICAL_ROOT_TITLE.test(nativeTitle) ? "New session" : nativeTitle,
    cwd: limited(session.location?.directory, 1000) }
}

function matchesTerminal(session, event, outcome) {
  const idle = millis(session.time?.idle)
  const busy = millis(session.time?.busy)
  // The projection can advance a timestamp by one to break ties. Never
  // accept a prior idle, a conflicting outcome, or a new busy period.
  return session.outcome === outcome && Number.isFinite(idle) && Number.isFinite(busy) &&
    idle >= busy && Number.isSafeInteger(event.created) && idle >= event.created && idle <= event.created + 10
}

function exactIdleIndex(messages, event, outcome) {
  const recent = Array.isArray(messages) ? messages.slice(-512) : []
  const boundary = recent.findLastIndex((message) => message?.type === "idle")
  if (boundary < 0 || recent[boundary].id !== event.id.replace(/^evt_/, "msg_") ||
      recent[boundary].outcome !== outcome ||
      recent.slice(boundary + 1).some((message) => ["user", "synthetic", "assistant", "shell"].includes(message?.type))) return undefined
  return { recent, boundary }
}

function contextFinal(messages, event, start) {
  const settled = exactIdleIndex(messages, event, "succeeded")
  if (!settled) return undefined
  const { recent, boundary } = settled
  let assistant
  let user
  for (let i = boundary - 1; i >= 0; i--) {
    const message = recent[i]
    if (message?.type === "user") { user = message; break }
    if (["idle", "synthetic", "shell", "compaction"].includes(message?.type)) break
    if (!assistant && message?.type === "assistant") assistant = message
  }
  if (!user || !assistant || !valid(MESSAGE_ID, assistant.id) || !valid(MESSAGE_ID, user.id) ||
      assistant.finish !== "stop" || assistant.error || !Array.isArray(assistant.content)) return undefined
  const created = millis(assistant.time?.created)
  const done = millis(assistant.time?.completed)
  const userAt = millis(user.time?.created)
  if (!Number.isFinite(created) || !Number.isFinite(done) || !Number.isFinite(userAt) ||
      done > event.created || created > done || userAt > created || (start && created < start.created)) return undefined
  if (assistant.content.some((part) => part?.type === "tool")) return undefined
  return textPrefix(assistant.content.filter((part) => part?.type === "text").map((part) => part.text))
}

function textPrefix(parts) {
  const lines = []
  let used = 0
  for (const raw of parts) {
    const text = limited(raw, MAX_PREVIEW - used)
    if (!text) continue
    lines.push(text)
    used += text.length + 2
    if (used >= MAX_PREVIEW) break
  }
  return limited(lines.join("\n\n"), MAX_PREVIEW)
}

function trackedFinal(run, event) {
  const step = run?.step
  if (!step || step.finish !== "stop" || step.endSeq >= event.durable.seq || step.endSeq <= run.startSeq) return undefined
  // Text is captured only when the exact assistant step finishes. Never use
  // streaming deltas, reasoning, tool contents, or a previous tool/model step.
  return textPrefix([...step.text].sort(([a], [b]) => a - b).map(([, text]) => text))
}

async function enqueueOnWindows(payload) {
  if (process.platform !== "win32" || typeof globalThis.Bun?.spawn !== "function") return false
  const system = process.env.SystemRoot || process.env.WINDIR
  if (!system || !win32.isAbsolute(system)) return false
  const root = process.env.CODEX_HOME || win32.join(homedir(), ".codex")
  if (!win32.isAbsolute(root)) return false
  const child = globalThis.Bun.spawn([win32.join(system, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
    "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", win32.join(root, "notify-ntfy.ps1"),
    "-OpenCodeHook", "-ReadStdin"], {
    cwd: root, stdin: new TextEncoder().encode(JSON.stringify(payload) + "\n"),
    stdout: "ignore", stderr: "ignore", windowsHide: true, timeout: 60000,
  })
  return await child.exited === 0
}

// Side-effect free factory; plugin setup calls it with the real notifier.
export function createOpenCodeNotifier(ctx, enqueue = enqueueOnWindows, {
  failureGraceMs = FAILURE_GRACE_MS,
  sleep = (ms, signal) => delay(ms, undefined, { signal }),
} = {}) {
  const runs = new Map()
  const latest = new Map()
  const recent = new Map()
  const pending = new Map()
  const closedForms = new Map()
  const background = new Map()
  const checkingFailures = new Map()
  const controller = new AbortController()

  function notice(key, perform) {
    if (pending.has(key) || recent.has(key) || pending.size >= MAX_PENDING || controller.signal.aborted) return
    const job = Promise.resolve().then(perform).then((ok) => {
      if (ok) retain(recent, key, true, MAX_TRACKED_IDS)
    }).catch(() => {
      // The notifier is observational. A failed read or child process must
      // not fail an OpenCode execution, disclose content, or log credentials.
    }).finally(() => pending.delete(key))
    pending.set(key, job)
  }

  async function failureIsStillFinal(event, request) {
    // OpenCode can publish failed, start a queued drain, then settle again
    // before the first warning reaches the worker. Let that transition settle
    // without delaying successful answers or genuine questions.
    if (typeof ctx.session.context !== "function") return false
    const candidate = new AbortController()
    checkingFailures.set(request.sessionID, candidate)
    const signal = AbortSignal.any([controller.signal, candidate.signal, AbortSignal.timeout(4500)])
    try {
      await Promise.all([
        sleep(failureGraceMs, signal),
        typeof ctx.session.wait === "function" ? ctx.session.wait(request, { signal }) : undefined,
      ])
      if (signal.aborted || latest.get(request.sessionID) !== event.durable.seq) return false
      const messages = await ctx.session.context(request, { signal })
      const exact = exactIdleIndex(messages, event, "failed")
      return !signal.aborted && latest.get(request.sessionID) === event.durable.seq &&
        !!exact && millis(exact.recent[exact.boundary].time?.created) === event.created
    } finally {
      if (checkingFailures.get(request.sessionID) === candidate) checkingFailures.delete(request.sessionID)
    }
  }

  async function terminal(event, run, blocked) {
    const sessionID = event.data.sessionID
    const outcome = event.type === SUCCESS ? "succeeded" : "failed"
    if (blocked || controller.signal.aborted || latest.get(sessionID) !== event.durable.seq) return false
    const request = { sessionID }
    let preview = ""
    if (outcome === "succeeded") {
      preview = trackedFinal(run, event)
      if (typeof preview !== "string" && typeof ctx.session.context === "function") {
        try {
          const messages = await ctx.session.context(request, { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(2500)]) })
          preview = contextFinal(messages, event, run)
        } catch { /* No speculative text if the exact context is unavailable. */ }
      }
      if (!preview) return false // control-only or unproved informative response
    } else if (!(await failureIsStillFinal(event, request))) return false
    const session = await ctx.session.get(request, { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(3500)]) })
    if (controller.signal.aborted || latest.get(sessionID) !== event.durable.seq || !rootSession(session, sessionID) ||
        !matchesTerminal(session, event, outcome)) return false
    return enqueue({ kind: outcome === "succeeded" ? "complete" : "failure", session_id: sessionID,
      event_id: event.id, ...describe(session), preview })
  }

  async function question(sessionID, formID) {
    if (closedForms.has(formID) || controller.signal.aborted || typeof ctx.session.form?.get !== "function") return false
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(3500)])
    const session = await ctx.session.get({ sessionID }, { signal })
    if (!rootSession(session, sessionID) || closedForms.has(formID) || signal.aborted) return false
    const form = await ctx.session.form.get({ sessionID, formID }, { signal })
    if (form?.id !== formID || form.sessionID !== sessionID || form.metadata?.kind !== "question" ||
        !valid(MESSAGE_ID, form.metadata?.tool?.messageID) || typeof form.metadata.tool.id !== "string" ||
        !form.metadata.tool.id || form.state?.status !== "pending" || closedForms.has(formID) || signal.aborted) return false
    return enqueue({ kind: "question", session_id: sessionID, event_id: formID, ...describe(session), preview: "" })
  }

  function observe(event) {
    if (!event || !event.data || controller.signal.aborted) return
    const type = event.type
    if (type === "form.created") {
      const { form } = event.data
      if (valid(FORM_ID, form?.id) && valid(SESSION_ID, form?.sessionID) && form.metadata?.kind === "question") {
        notice(form.id, () => question(form.sessionID, form.id))
      }
      return
    }
    if (type === "form.replied" || type === "form.cancelled") {
      if (valid(FORM_ID, event.data.id) && valid(SESSION_ID, event.data.sessionID)) retain(closedForms, event.data.id, true, MAX_TRACKED_IDS)
      return
    }
    const sessionID = event.data.sessionID
    if (!valid(SESSION_ID, sessionID) || !identity(event, sessionID)) return
    const seq = event.durable.seq
    if (seq <= (latest.get(sessionID) ?? -1)) return
    if (type === START) {
      checkingFailures.get(sessionID)?.abort()
      retain(latest, sessionID, seq, MAX_TRACKED_IDS)
      retain(runs, sessionID, { startSeq: seq, created: event.created, step: undefined }, MAX_SESSIONS)
      // Drop older background idle witnesses, without erasing a just-seen
      // live hook if event-stream delivery lagged that hook.
      if ((background.get(sessionID)?.at ?? 0) < event.created) background.delete(sessionID)
      return
    }
    const run = runs.get(sessionID)
    if (type === "session.deleted" || type === INTERRUPTED || type === SUCCESS || type === FAILURE) {
      checkingFailures.get(sessionID)?.abort()
      retain(latest, sessionID, seq, MAX_TRACKED_IDS)
      runs.delete(sessionID)
      const witness = background.get(sessionID)
      background.delete(sessionID)
      if (type === SUCCESS || type === FAILURE) notice(event.id, () => terminal(event, run, type === SUCCESS && witness?.blocked))
      return
    }
    if (!run || seq <= run.startSeq || !valid(MESSAGE_ID, event.data.assistantMessageID)) return
    const messageID = event.data.assistantMessageID
    if (type === "session.step.started") {
      retain(latest, sessionID, seq, MAX_TRACKED_IDS)
      run.step = { messageID, seq, text: new Map(), finish: undefined, endSeq: 0 }
    } else if (run.step?.messageID === messageID && seq > run.step.seq && seq > run.step.endSeq) {
      retain(latest, sessionID, seq, MAX_TRACKED_IDS)
      if (type === "session.text.ended" && Number.isSafeInteger(event.data.ordinal) && event.data.ordinal >= 0 && event.data.ordinal < 64) {
        run.step.text.set(event.data.ordinal, limited(event.data.text, MAX_PREVIEW))
      } else if (type === "session.step.ended" || type === "session.step.failed") {
        run.step.endSeq = seq
        run.step.finish = type === "session.step.failed" ? undefined : event.data.finish
      }
    }
  }

  return {
    observe,
    recordIdle(event) {
      if (valid(SESSION_ID, event?.sessionID) && Array.isArray(event.background)) {
        retain(background, event.sessionID, { at: Date.now(), blocked: event.background.length > 0 }, MAX_SESSIONS)
      }
    },
    async drain() { await Promise.all([...pending.values()]) },
    signal: controller.signal,
    dispose() { controller.abort(); runs.clear(); latest.clear(); recent.clear(); closedForms.clear(); background.clear() },
  }
}

// OpenCode V2's loader accepts a plain definition with `id` and `setup`. No
// npm packages, network access, new commands, or tool permissions are needed.
export default {
  id: "codex-ntfy-opencode",
  async setup(ctx) {
    if (process.platform !== "win32" || typeof ctx.event?.subscribe !== "function" || typeof ctx.session?.get !== "function") return
    const notifier = createOpenCodeNotifier(ctx)
    let registration
    try { registration = await ctx.session.hook?.("experimental.idle", (event) => notifier.recordIdle(event)) } catch { /* Version-dependent extra background evidence. */ }
    const stream = (async () => {
      try {
        for await (const event of ctx.event.subscribe({ types: TYPES, signal: notifier.signal })) notifier.observe(event)
      } catch { /* A stopped event stream must not stop OpenCode. */ }
    })()
    return async () => {
      notifier.dispose()
      await registration?.dispose?.()
      await stream
    }
  },
}
