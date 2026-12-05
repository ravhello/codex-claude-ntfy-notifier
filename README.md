# Codex & Claude Code ntfy Notifier

[![CI](https://github.com/ravhello/codex-claude-ntfy-notifier/actions/workflows/ci.yml/badge.svg)](https://github.com/ravhello/codex-claude-ntfy-notifier/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/ravhello/codex-claude-ntfy-notifier?display_name=tag&sort=semver)](https://github.com/ravhello/codex-claude-ntfy-notifier/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Finish a task in **ChatGPT Codex** or **Claude Code** and get an alert on
every phone, tablet or computer subscribed to your ntfy topic. The notifier
uses local evidence to confirm the task is idle, then publishes through a
persistent queue. Claude Code support is opt-in on Windows.

**[Watch the HD demo](https://ravhello.github.io/codex-claude-ntfy-notifier/demo/#walkthrough)** · [Interactive replay](https://ravhello.github.io/codex-claude-ntfy-notifier/demo/#interactive) · [Quick start](#quick-start) · [Latest release](https://github.com/ravhello/codex-claude-ntfy-notifier/releases/latest) · [Italiano](README.it.md)

![A coding task finishes in ChatGPT Codex or Claude Code. The same ntfy completion alert appears on Android, iPad and Windows](docs/assets/codex-ntfy-notifier-demo.gif)

The video illustrates how one completion alert reaches Android and iPhone or
iPad through the ntfy app, and Windows through the ntfy web app. Each device
subscribes to the same topic. The interactive replay includes a synthetic trace
from the notifier's idle check and delivery worker with a retry and a suppressed
duplicate.

## What it does

- **Checks for actual idle.** Completion signals become candidates. The notifier
  checks the matching turn, newer work, active goals and subagents, then waits for
  a quiet window before promoting a completion.
- **Keeps delivery on disk.** The outbox survives interruptions. A worker retries
  transient failures with backoff and uses stable keys to deduplicate repeat signals.
- **Flags questions separately.** A verified unanswered root question can send a
  **Reply needed** alert. Before each attempt the worker checks whether the
  answer is still needed.

This is an unofficial community project, independent of OpenAI, Anthropic and ntfy.

## Quick start

Choose a private or [access-controlled ntfy topic](https://docs.ntfy.sh/config/#access-control).
Subscribe to that same topic on each device where you want alerts. Use the
[ntfy app on Android, iPhone or iPad](https://docs.ntfy.sh/subscribe/phone/) or a
[supported desktop browser on Windows or another computer](https://docs.ntfy.sh/subscribe/web/).
Install the notifier on the host that runs the coding agent. Python 3.10+ is
required on native Linux.

**Windows PowerShell 5.1**

```powershell
git clone https://github.com/ravhello/codex-claude-ntfy-notifier.git
cd codex-claude-ntfy-notifier
.\install.ps1 -NoWsl
```

For WSL, use `-WslDistro Ubuntu` in place of `-NoWsl`, with your distribution name.
Add `-EnableClaudeCode` to watch Claude Code on the same Windows host.
For example, use `.\install.ps1 -NoWsl -EnableClaudeCode` for both agents
on Windows.

**Native Linux**

```sh
git clone https://github.com/ravhello/codex-claude-ntfy-notifier.git
cd codex-claude-ntfy-notifier
CODEX_NTFY_TOPIC=$(python3 -c 'import getpass; print(getpass.getpass("Private ntfy topic: "))')
export CODEX_NTFY_TOPIC
./install-linux.sh
unset CODEX_NTFY_TOPIC
```

1. In each installed Codex environment, use `/hooks` to inspect and approve the
   managed `Stop` hook. On Windows, reload Codex and any open VS Code windows
   after installation.
2. Run the local doctor to check setup. Use
   `& "$HOME\.codex\notify-ntfy.ps1" -Doctor` on Windows or
   `python3 ~/.codex/notify-ntfy.py --doctor` on Linux or WSL.
3. When you want to check delivery, replace `-Doctor` with `-Test` or
   `--doctor` with `--test`. This sends a real test notification to your
   configured topic.

## Supported environments

| Setup | Worker and installation |
| --- | --- |
| ChatGPT Codex app, VS Code or CLI on Windows | Windows Task Scheduler with `install.ps1` |
| Codex on WSL2 | Windows worker with a native Python fallback using `install.ps1 -WslDistro` |
| Codex on native Linux | systemd user service or on-demand worker using `install-linux.sh` |
| Codex on a Windows or Linux SSH host | Host-local worker using the corresponding remote installer |
| Claude Code on Windows, including the Code tab in Claude Desktop | Opt-in lifecycle and question hooks using `install.ps1 -EnableClaudeCode` |

The worker needs access to lifecycle evidence on the host where the agent
runs. Native macOS support is tracked in [issue #9](https://github.com/ravhello/codex-claude-ntfy-notifier/issues/9).
See the [installation and configuration reference](docs/reference.md) for SSH
setup, advanced options and known limits.

## Delivery and privacy

After idle confirmation, the delivery model is durable **at least once**.
Local receipts deduplicate repeat signals. A retry after an ambiguous response
can resend the request using the same ntfy sequence ID. HTTP success confirms
acceptance on the shared topic. Each subscribed ntfy client controls how its
device presents the alert.

The default completion payload contains the project name, origin and a short
thread identifier. Sharing task titles, final messages, full paths and task
links requires opt-in. Reply-needed alerts use fixed text and carry no question
or answer contents. Review [privacy and security](docs/security-and-privacy.md)
before changing those settings.

## Project documentation

- [Architecture and delivery model](docs/architecture.md)
- [Installation and configuration reference](docs/reference.md)
- [Troubleshooting](docs/troubleshooting.md) and [uninstall](docs/uninstall.md)
- [Contributing](CONTRIBUTING.md) and [security reporting](SECURITY.md)

## Development

The runtime has no third-party package dependencies. The local test suite uses
a fake HTTP server. CI covers Linux, Windows and Windows PowerShell 5.1.

```sh
python3 -m unittest discover -s tests -v
python3 tools/build_notifier_showcase.py --check
python3 tools/check_docs_links.py
```

[MIT](LICENSE) © 2026 Riccardo Ravello and contributors.
