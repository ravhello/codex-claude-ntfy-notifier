---
layout: default
title: "Codex & Claude Code ntfy Notifier"
description: Completion and reply-needed alerts from ChatGPT Codex and Claude Code to subscribed ntfy devices.
image: /assets/social-preview.png
portfolio_home: true
---

<section class="project-hero" aria-labelledby="follow-chatgpt-codex-and-claude-code-from-any-subscribed-device">
  <div class="project-wrap project-hero-grid">
    <div>
      <h1 id="follow-chatgpt-codex-and-claude-code-from-any-subscribed-device">Codex &amp; Claude Code ntfy Notifier</h1>
      <p class="project-lead">Get an alert when your local coding task finishes or needs a reply. One ntfy topic delivers it to your subscribed phone, tablet and desktop.</p>
      <div class="project-actions">
        <a class="project-button" href="demo/#interactive">Try the interactive replay</a>
        <a class="project-button project-button-secondary" href="https://github.com/ravhello/codex-claude-ntfy-notifier#quick-start">Quick start <span aria-hidden="true">↗</span></a>
      </div>
    </div>
    <figure class="project-media">
      <video width="1280" height="720" controls muted playsinline preload="none" poster="assets/codex-ntfy-notifier-demo-poster.webp" aria-label="Silent video walkthrough" aria-describedby="notifier-preview-caption">
        <source src="assets/codex-ntfy-notifier-demo.mp4" type="video/mp4">
        Your browser does not support embedded video.
      </video>
      <figcaption id="notifier-preview-caption">The same completion alert appears on Android, iPad and Windows in this illustrated walkthrough. <a href="assets/codex-ntfy-notifier-demo.mp4">Open the MP4</a></figcaption>
    </figure>
  </div>
</section>

<section class="project-wrap project-section" aria-labelledby="how-it-works">
  <h2 id="how-it-works">How it works</h2>
  <div class="notifier-proof">
    <figure class="notifier-diagram">
      <a href="assets/hero.svg"><img src="assets/hero.svg" width="1280" height="640" loading="lazy" decoding="async" alt="ChatGPT Codex and Claude Code send events through one shared ntfy topic to a phone, tablet and desktop"></a>
      <figcaption>One topic delivers a task alert to all subscribed devices. <a href="demo/#interactive">Replay a retry and duplicate event</a></figcaption>
    </figure>
    <div class="project-facts">
      <article><h3>Confirm completion</h3><p>The worker waits for the matching turn, newer work, active goals and subagents before queuing a completion alert.</p></article>
      <article><h3>Retry from the outbox</h3><p>Persistent delivery retries temporary failures. Stable keys and local receipts deduplicate repeat signals. Transport is at least once after idle confirmation.</p></article>
      <article><h3>Ask for a reply</h3><p>An unanswered root question can send a separate alert. The worker checks that it still needs a reply before each attempt.</p></article>
    </div>
  </div>
  <p class="project-detail"><a href="demo/#walkthrough">Watch the HD walkthrough</a></p>
</section>

<section class="project-wrap project-section" aria-labelledby="install-on-your-coding-host">
  <h2 id="install-on-your-coding-host">Install on your coding host</h2>
  <p>Use ChatGPT Codex on Windows, WSL2, native Linux or a supported Remote SSH host, or Claude Code on Windows, including the Code tab in Claude Desktop. The worker reads lifecycle evidence where the agent runs.</p>
  <p>The default alert includes the project name, origin and a short thread identifier. Task content and paths require opt-in.</p>
  <nav class="project-links" aria-label="Notifier guides">
    <a href="reference.html">Installation and configuration</a>
    <a href="https://github.com/ravhello/codex-claude-ntfy-notifier/releases/latest">Latest release</a>
    <a href="architecture.html">Architecture</a>
    <a href="security-and-privacy.html">Privacy and security</a>
    <a href="troubleshooting.html">Troubleshooting</a>
  </nav>
</section>
