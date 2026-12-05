---
layout: default
title: Codex ntfy Notifier
description: Durable phone alerts for local Codex tasks and opt-in Claude Code on Windows.
---

# Get a phone alert when your coding task finishes

Codex ntfy Notifier checks that a local root task is idle, queues its alert on
disk and retries temporary delivery failures.

**[Play the browser demo](demo/)** ·
[Quick start](https://github.com/ravhello/codex-ntfy-notifier#quick-start) ·
[GitHub repository](https://github.com/ravhello/codex-ntfy-notifier)

![A simulated Codex completion is held in the outbox and reaches a demo phone after a retry](assets/codex-ntfy-notifier-demo.gif)

The demo uses synthetic task events and a simulated ntfy server. Watch an
intermediate completion get skipped, then follow the final alert through a
temporary failure and retry.

## How it works

The notifier waits for local lifecycle evidence, including the matching turn,
any newer work, active goals and subagents. Confirmed completions enter a
persistent outbox. Stable keys and local receipts deduplicate repeat signals
while a worker retries temporary failures. The transport is at least once
after idle confirmation.

Unanswered root questions can generate a separate **Reply needed** alert.
The worker checks that the question still needs an answer at each attempt.
The default completion payload uses the project name, origin and a short
thread identifier. Optional task content and paths require opt-in.

## Install on your coding host

Use the Codex app, VS Code or CLI on Windows, WSL2, native Linux or a supported
Remote SSH host. Enable Claude Code separately on Windows. The worker needs
access to the coding agent's local lifecycle evidence.

[Installation and configuration](reference.html) ·
[Latest release](https://github.com/ravhello/codex-ntfy-notifier/releases/latest) ·
[Architecture](architecture.html) · [Privacy and security](security-and-privacy.html) ·
[Troubleshooting](troubleshooting.html)

Codex ntfy Notifier is an unofficial community project, independent of OpenAI,
Anthropic and ntfy.
