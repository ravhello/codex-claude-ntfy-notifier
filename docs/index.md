---
layout: default
title: "Codex & Claude Code ntfy Notifier"
description: Completion and reply-needed alerts from ChatGPT Codex and Claude Code to subscribed ntfy devices.
image: /assets/social-preview.png
---

# Follow ChatGPT Codex and Claude Code from any subscribed device

When your local coding task finishes, the notifier publishes an alert to one
ntfy topic. Subscribe to that topic on your phone, tablet or computer to see
the alert wherever you need it.

**[Watch the HD demo](demo/#walkthrough)** · [Interactive replay](demo/#interactive) ·
[Quick start](https://github.com/ravhello/codex-claude-ntfy-notifier#quick-start) ·
[GitHub repository](https://github.com/ravhello/codex-claude-ntfy-notifier)

<figure style="margin: 1.5rem 0;">
  <video width="1280" height="720" style="display: block; max-width: 100%; height: auto;" controls muted playsinline preload="none" poster="assets/codex-ntfy-notifier-demo-poster.webp" aria-label="Silent video walkthrough" aria-describedby="notifier-preview-caption">
    <source src="assets/codex-ntfy-notifier-demo.mp4" type="video/mp4">
    Your browser does not support embedded video.
  </video>
  <figcaption id="notifier-preview-caption">
    In this illustrated walkthrough, a task finishes in ChatGPT Codex or Claude Code. The same completion alert appears on Android, iPad and Windows.
    <a href="assets/codex-ntfy-notifier-demo.mp4">Open the MP4</a>
  </figcaption>
</figure>

The interactive replay shows how the worker handles a temporary failure and a repeated event.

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

Use ChatGPT Codex with the app, VS Code or CLI on Windows, WSL2, native Linux
or a supported Remote SSH host. Enable Claude Code on Windows, including the
Code tab in Claude Desktop. The worker reads lifecycle evidence on the host
where the agent runs.

[Installation and configuration](reference.html) ·
[Latest release](https://github.com/ravhello/codex-claude-ntfy-notifier/releases/latest) ·
[Architecture](architecture.html) · [Privacy and security](security-and-privacy.html) ·
[Troubleshooting](troubleshooting.html)

Codex & Claude Code ntfy Notifier is an unofficial community project, independent of OpenAI,
Anthropic and ntfy.
