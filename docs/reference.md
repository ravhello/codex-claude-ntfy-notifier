---
layout: default
title: Installation and configuration reference
description: Host setup, notifier settings, payload policy and diagnostics for Codex & Claude Code ntfy Notifier.
---

# Installation and configuration reference

Start with the [repository quick start](https://github.com/ravhello/codex-claude-ntfy-notifier#quick-start).
This page covers Windows, WSL, Linux and SSH installation details, then
configuration, notification content and diagnostics.

## Windows and WSL installation details

The [Windows/WSL quick start](https://github.com/ravhello/codex-claude-ntfy-notifier#quick-start) prompts for the topic with hidden input on a fresh installation. The installer then:

1. creates `~/.codex/ntfy-config.json` with private ACLs;
2. makes a timestamped rollback backup in `~/.codex/ntfy-backups`;
3. removes only local records explicitly created by the notifier's synthetic test command;
4. installs the durable Windows worker as `CodexNtfyWatcher`; Task Scheduler launches its hidden VBS supervisor directly, avoiding two cold PowerShell launcher starts before the notifier can become ready;
5. preserves or installs the root-level legacy `notify` command;
6. registers the managed modern `hooks.Stop` command without replacing unrelated hook handlers;
7. with `-EnableClaudeCode`, merges synchronous `Stop`, `StopFailure` and `UserPromptSubmit` handlers plus asynchronous `PreToolUse` and `Notification` handlers into the user's Claude settings, and includes the settings file in rollback;
8. installs the WSL classifier, bridge, and native fallback, then registers that distribution's Codex/SQLite roots with the Windows recovery watcher.

For Windows without WSL:

```powershell
.\install.ps1 -NoWsl
```

For unattended setup, provide the topic through the process environment and remove it afterwards:

```powershell
$env:CODEX_NTFY_TOPIC = '<private-topic>'
try { .\install.ps1 -WslDistro Ubuntu } finally { Remove-Item Env:CODEX_NTFY_TOPIC }
```

### Review the modern hook once

Codex requires newly installed hooks to be reviewed before execution. In every installed Codex environment, use `/hooks` and approve the managed `Stop` hook after inspecting its command. The installer deliberately does **not** modify the Codex trust store.

Until the modern hook is trusted, the legacy notification and continuous rollout watcher remain available as fallbacks. Hook review is still recommended because it provides the earliest explicit stop candidate; the notifier independently classifies its session as root or descendant.

## Native Linux installation details

Set `CODEX_NTFY_SKIP_SYSTEMD=1` to use only the on-demand worker. A continuous worker is recommended because rollout watching is the recovery path for a hook signal that never arrives.

## Remote SSH hosts

Run remote installers from a machine where the notifier is already configured. A fresh remote installation copies the private ntfy configuration and protects it with host-native permissions. Source-machine `watch_roots` are cleared from copied configuration; register topology on the destination itself.

Windows upgrades preserve an existing remote configuration, credentials, and local watch roots by default. Use `-ReplaceRemoteConfig` only when you intentionally want to replace that configuration with the source machine's. Windows installers also preserve an existing `--previous-notify` forwarding chain for other integrations.

Windows remote host, from PowerShell:

```powershell
.\install-remote-windows.ps1 -HostName my-windows-host
```

Linux remote host, from Linux or WSL:

```sh
./install-remote-linux.sh my-linux-host "$HOME/.codex/ntfy-config.json"
```

Each real host owns its own pending area, rollout cursor, outbox, and worker. Use a separate publish-only ntfy token per host when your ntfy server supports access control. Review the modern hook with `/hooks` on the remote Codex environment too.

## Configuration

The private configuration lives at `~/.codex/ntfy-config.json`. Start from [ntfy-config.example.json](https://github.com/ravhello/codex-claude-ntfy-notifier/blob/main/ntfy-config.example.json) when configuring it manually.

### Questions needing your attention

Version 2.6 adds a distinct question alert for Codex on all supported platforms and Claude Code on Windows. Its title follows the same current-name/privacy policy, with exactly one `question` tag and a short `Reply needed` body. The new path never stores or forwards question or answer text. Generic permission prompts, tool output and subagent questions are not question alerts.

| Setting | Default | Meaning |
| --- | ---: | --- |
| `attention_notifications` | `true` | Notify while a proven current root question needs an answer. |
| `attention_priority` | `4` | Separate ntfy priority for question alerts; ordinary completion/error priority is unchanged. |

The same logical question remains deduplicated across resume and retries; a new genuine question can alert again. Answered or superseded questions are rechecked before each send. A question pause is not a completion: a later answered turn can still produce its normal final notification. Attention receipts are separate from ordinary completion retention. Transport remains durable at-least-once, not exactly-once phone delivery.

On Android, priorities use notification-channel settings; a custom sound must be chosen in the phone's ntfy/OS settings. Priority and icon cannot guarantee a particular sound or bypass phone restrictions. See [ntfy message priority](https://docs.ntfy.sh/subscribe/phone/#message-priority).

### Idle detection

| Setting | Default | Meaning |
| --- | ---: | --- |
| `idle_detection_mode` | `"strict"` | `strict` never turns missing evidence into a notification; `balanced` may fall back after the probe grace period; `off` restores immediate per-turn queueing. |
| `idle_grace_seconds` | `1.5` | Required quiet time after the matching completion before the task is considered idle. |
| `idle_probe_grace_seconds` | `30` | Evidence-probe window. At expiry, `balanced` may accept unknown or unavailable evidence; malformed UTF-8/lifecycle data and a partial trailing JSONL record always remain fail-closed. `strict` suppresses an unverifiable candidate locally and never sends it. |
| `unknown_retry_max_seconds` | `60` | Maximum interval between exponential retries while root or rollout evidence remains unknown. |
| `goal_aware` | `true` | Hold a candidate while the root task goal status is `active`. |
| `goal_poll_seconds` | `1` | Poll cadence while goal, turn, or descendant state can still change. |
| `subagent_orphan_seconds` | `1800` | Stop treating a stale child as active after this interval. A missing rollout uses the exact child's latest valid database activity, so historical missing children do not restart the wait for each parent turn. Without reliable activity, the conservative first-observed grace remains. Zero disables expiry. |
| `suppress_technical_turns` | `true` | Suppress legacy/watcher completions that do not look like a user-facing root turn. Modern `Stop` candidates classified as root are retained. |
| `watch_rollouts` | `true` | Let a continuous worker discover locally persisted completions missed by hooks. |
| `watch_scan_seconds` | `2` | Fast cadence for hot, recently modified rollout files. |
| `watch_discovery_seconds` | `60` | Cadence for refreshing historical cursors and bounded old-date/archive discovery. Unchanged cursor files are not rewritten. |
| `watch_cursor_batch_size` | `64` | Windows-only number of historical rollout files probed per cold cycle; cursor metadata still prevents old-history replay. |
| `watch_remote_timeout_seconds` | `90` | Windows-only limit for one isolated UNC/WSL fallback scan; remote stalls never block local recovery or delivery. |
| `watch_initial_replay_seconds` | `15` | On first sight, replay only a very recent rollout tail instead of old history. |
| `watch_roots` | `[]` | Additional Codex roots watched by the Windows worker. `install.ps1` manages entries for selected WSL distributions, including their SQLite root and source label. |
| `worker_sqlite_path` | installer-managed | Host-local SQLite root used by the Windows scheduled watcher when it differs from `CODEX_HOME`; remote installers reset it for the destination. |

Leave `strict` enabled when “no intermediate notifications” is more important than receiving a notification despite missing local evidence. It retries unknown evidence with bounded exponential intervals, then records `unverifiable` locally after the probe window; it never promotes that uncertainty to ntfy. `balanced` is an explicit availability/noise tradeoff. `off` is primarily a compatibility and diagnostic mode.

### Delivery and privacy

| Setting | Default | Meaning |
| --- | ---: | --- |
| `include_message` | `false` | Do not persist or send the final assistant message unless explicitly enabled. |
| `max_message_chars` | `180` | Maximum character count for the optional final-message excerpt; the complete body also has a 3,500-byte UTF-8 hard cap. |
| `include_thread_title` | `false` | Use only the project directory in the notification title unless explicitly enabled. |
| `include_task_link` | `false` | Add an HTTPS `click` target for the exact task. This sends the full thread ID to ntfy. |
| `include_task_link_action` | `false` | Also show one **Open task** `view` action. It has no effect unless `include_task_link` is enabled. |
| `include_full_path` | `false` | Do not add the sanitized full working-directory path to the body. |
| `tags` | `["white_check_mark"]` | Use one default ntfy tag instead of duplicating an emoji in text. |
| `priority` | `3` | Use ntfy's default priority; the field is omitted from outgoing JSON when it is 3. |
| `markdown` | `false` | Send the compact body as plain text. |
| `suppress_subagents` | `true` | Never send a descendant/subagent completion as its own notification. |
| `subagent_classification_grace_seconds` | `8` | Classification retry window used outside strict root evidence. |
| `max_attempts` | `0` | Retry transient delivery failures indefinitely. |
| `sent_retention_days` | `14` | Retain deduplication receipts. |
| `dead_retention_days` | `30` | Retain sanitized dead-letter records. |
| `allow_insecure_auth` | `false` | Refuse credentials over non-HTTPS non-loopback servers. |

Environment variables override server and authentication values:

- `CODEX_NTFY_SERVER`
- `CODEX_NTFY_TOPIC`
- `CODEX_NTFY_TOKEN`
- `CODEX_NTFY_USER`
- `CODEX_NTFY_PASSWORD`

The notifier refuses HTTP redirects, preventing credentials from being forwarded to a different endpoint.

## Diagnostics

Windows:

```powershell
& "$HOME\.codex\notify-ntfy.ps1" -Doctor
Get-ScheduledTask CodexNtfyWatcher | Select-Object TaskName, State
& "$HOME\.codex\notify-ntfy.ps1" -Test
```

Linux or WSL:

```sh
python3 ~/.codex/notify-ntfy.py --doctor
systemctl --user status codex-ntfy.service
python3 ~/.codex/notify-ntfy.py --test
```

`pending_idle` is the count still waiting for logical-idle evidence; `queued` is the network-ready outbox count; `watched_rollouts` confirms that the recovery watcher has cursor state.

Runtime state:

```text
~/.codex/ntfy-state/
  pending/      root completion candidates awaiting the idle gate
  outbox/       idle-confirmed events awaiting ntfy delivery
  watch/        incremental rollout cursors for missed-hook recovery
  sent/         delivery receipts used for deduplication
  suppressed/   subagent, technical, and superseded receipts
  dead/         invalid or permanently failed records
  notify.log    bounded operational log
```

Do not delete `pending/` or `outbox/` during an outage. Diagnose why a record is waiting, fix the worker, connectivity, or credentials, and let processing resume. See [Troubleshooting](troubleshooting.md).

## Privacy summary

By default, the ntfy title contains only the project name; the single configured tag renders one completion emoji. The one-line body contains the source host/origin plus a short thread identifier. Thread titles are excluded because they may summarize prompt context. Setting `include_thread_title: true` replaces the project title with that local task title; setting `include_message: true` also stores and sends a redacted/truncated final assistant message. `include_full_path: true` is a separate opt-in that can expose the sanitized working-directory path. `include_task_link: true` sends the full thread ID inside a ChatGPT HTTPS URL; it does not bypass ChatGPT authentication. The notifier uses the HTTPS mobile/web fallback instead of the [`codex://` desktop compatibility scheme](https://learn.chatgpt.com/docs/reference/commands#deep-links).

`include_message` is checked again when an outbox record is sent. Turning it off prevents final-message content in already queued records from leaving the host, but it does not erase the local record, backups, dead letters, a request already in flight, or a notification already accepted by ntfy.

For a successful Codex completion, if the completion signal has no text and the idle check can verify the final response of that same turn, the notifier can recover its opening excerpt. It never uses progress messages or a different turn for this fallback.

Claude Code's `StopFailure` signal means the turn ended with an API error. Its message is the provider's error text, not a final answer. The Windows notifier sends one generic warning instead, independent of the preview setting. If the hook has no prompt ID, the notifier briefly waits for the current transcript to confirm that the error belongs to the active prompt. It does not turn intermediate API retry records or partial assistant messages into notifications.

### OpenCode V2 (Windows, opt-in)

Install the notifier normally, then run `./install-opencode.ps1`. This adds the notifier plugin to OpenCode's per-user plugin directory; it does not change `opencode.json(c)` or OpenCode's credentials. The plugin needs to load in the OpenCode server (including the server used by Desktop). Use the existing OpenCode reload or a normal restart when no work is in flight if the running server has not loaded it.

The plugin uses native terminal execution events rather than message streaming or V1 `session.idle`. It ignores child sessions, intermediate steps, recovered errors, and interrupted executions. If a failure is immediately superseded by a successor run, the current terminal state is checked before queuing the warning. The notifier's title, preview, and attention settings still apply; unnamed root chats use OpenCode's `New session` label. Task links are Codex-only. Provider error details and question text are not included.

Use only one OpenCode plugin that sends to the same ntfy topic. The notifier deduplicates its own receipts; it cannot deduplicate a second independent publisher. In case of two alerts from different plugins, disable the older notification plugin without removing unrelated configuration. Updating the notifier does not replay old alerts.

Idle detection reads local Codex lifecycle metadata and read-only SQLite status fields. It queries goal **status**, not the goal objective. The rollout watcher persists path, offset, timestamps, and thread identity—not user prompt bodies. The notifier still needs local read access to Codex rollout files to identify lifecycle markers. With Claude enabled, a memory-bounded reverse scan finds only the newest relevant `goal_status` lifecycle attachment and stores its state plus opaque marker; it does not extract, store, log, or send the goal condition/reason.

Read [Security and privacy](security-and-privacy.md) before enabling message content or copying credentials to remote hosts. Never attach raw config, rollout, database, state, backup, or log files to a public issue.

## Known limitations

- Supported providers are OpenAI Codex and Claude Code, not third-party forks or ordinary browser chat tabs. Native macOS installation is being developed separately in [issue #9](https://github.com/ravhello/codex-claude-ntfy-notifier/issues/9).
- Modern hooks require explicit user review through `/hooks`. The installer never edits the trust store.
- Claude support currently targets local Claude Code on Windows. The ordinary Claude Chat tab does not expose Claude Code hooks, user interrupts do not emit `Stop`, and hosted work without a local hook is outside the observation boundary.
- Claude `/goal` finality relies on a memory-bounded reverse scan of Claude's local transcript `attachment.goal_status` records without loading the full transcript. That is an upstream local format and may require an adapter update if Claude changes it; missing or malformed active-goal evidence fails closed instead of sending an intermediate alert.
- `strict` mode suppresses a candidate locally as `unverifiable` when matching rollout, root classification, or completion evidence is still missing after `idle_probe_grace_seconds`. This avoids a false final notification but can withhold a true one after an upstream format or storage change.
- `balanced` can notify after `idle_probe_grace_seconds` when otherwise valid evidence stays unknown or unavailable, so it has a higher false-positive risk. It never promotes malformed UTF-8/lifecycle data or a partial trailing JSONL record.
- Rollout and local Codex database schemas are upstream implementation details and may require adapter updates.
- A stale child is ignored after `subagent_orphan_seconds` so an abandoned rollout cannot block forever.
- Pure cloud tasks are not guaranteed unless their lifecycle state is mirrored into the local environment being watched.
- Autonomous rollout recovery requires a continuous worker. The Windows installer registers only the WSL distributions passed through `-WslDistro`; other distributions are not crawled implicitly.
- Extremely large legacy notify payloads may fail before the notifier process starts; the rollout watcher can recover only if the local rollout contains the completion.
- Delivery is at-least-once after idle confirmation, not exactly-once.

## Minimal notification title

Since version 2.4.2, the 2.4 idle-only delivery rule uses a title without redundant prefixes:

```text
Visible title: ✅ <conversation-or-project>
Body:  [final message ·] [project ·] origin · #thread8
```

The visible title is exactly one completion/status emoji supplied by ntfy plus the local conversation title, or the project directory when title sharing is disabled or unavailable. The JSON `title` contains only that text value. Codex uses the current chat name from `threads.name` in its read-only state database, then the latest valid saved name in the local session index. Modern `threads.title` is not a fallback because it may contain the first prompt. Older schemas may use their legacy title only after the saved name, excluding a title known to equal the first user message. Names are re-read before each delivery attempt, so renaming a queued task updates its next notification; already delivered pushes retain their original title. Claude titles come from bounded `ai-title`/`custom-title` transcript metadata. The single default `white_check_mark` tag supplies the emoji; failures use the single `warning` tag. The notifier does not add `Codex`, `Claude`, `done`, a model name, a status label, or another decorative emoji.

With the default `markdown: false`, the body is one line and its context has no labels such as `Project:`, `Source:`, or `Thread:`. With the privacy default `include_message: false`, it contains only the necessary project (when not already in the title), origin, and `#` plus the first eight thread-ID characters. With `include_message: true`, a redacted final-message excerpt is prepended; presentational Markdown is reduced to compact plain text while link labels and table-cell text remain, and `max_message_chars` defaults to 180. The complete ntfy `message` is hard-capped at 3,500 UTF-8 bytes regardless of that character setting. An explicit `markdown: true` opt-in preserves Markdown and message lines in the optional excerpt.

Notification taps do nothing extra by default. For Codex only, setting `include_task_link: true` adds the authenticated HTTPS task URL `https://chatgpt.com/codex/tasks/<thread-id>` as [ntfy's `click` target](https://docs.ntfy.sh/publish/#click-action). Claude notifications deliberately omit that ChatGPT URL; Claude does not document a deep link for reopening an existing local Code session.

Fresh installs use one ntfy tag, `white_check_mark`. Apart from the emoji rendered from that tag, the templates add no decorative emoji to title or body. Markdown is off, and default priority 3 is represented by omitting `priority` from the outgoing JSON. Custom non-default priorities are still sent explicitly.
