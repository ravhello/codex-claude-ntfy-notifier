# Codex ntfy Notifier

[![CI](https://github.com/ravhello/codex-ntfy-notifier/actions/workflows/ci.yml/badge.svg)](https://github.com/ravhello/codex-ntfy-notifier/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/ravhello/codex-ntfy-notifier?display_name=tag&sort=semver)](https://github.com/ravhello/codex-ntfy-notifier/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Get a phone notification when your local coding task actually finishes.
Codex ntfy Notifier checks that the root task is idle, queues the alert on
disk and retries delivery to ntfy when the connection recovers.

**[Play the browser demo](https://ravhello.github.io/codex-ntfy-notifier/demo/)** · [Quick start](#quick-start) · [Latest release](https://github.com/ravhello/codex-ntfy-notifier/releases/latest) · [Italiano](README.it.md)

![A simulated Codex task finishes, an ntfy request fails, and the queued alert reaches a demo phone after a retry](docs/assets/codex-ntfy-notifier-demo.gif)

The demo replays synthetic events through the notifier's idle check and delivery
worker. Watch it ignore an intermediate completion, recover from a temporary
failure and suppress a repeated completion after one accepted notification.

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

Use the [ntfy phone app](https://docs.ntfy.sh/subscribe/phone/) to subscribe to a
private or [access-controlled topic](https://docs.ntfy.sh/config/#access-control).
Install on the host that runs the coding agent. Python 3.10+ is required on
native Linux.

**Windows PowerShell 5.1**

```powershell
git clone https://github.com/ravhello/codex-ntfy-notifier.git
cd codex-ntfy-notifier
.\install.ps1 -NoWsl
```

For WSL, use `-WslDistro Ubuntu` in place of `-NoWsl`, with your distribution name.
Add `-EnableClaudeCode` for opt-in Claude Code support on Windows.

**Native Linux**

```sh
git clone https://github.com/ravhello/codex-ntfy-notifier.git
cd codex-ntfy-notifier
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
| Codex app, VS Code or CLI on Windows | Windows Task Scheduler with `install.ps1` |
| Codex on WSL2 | Windows worker with a native Python fallback using `install.ps1 -WslDistro` |
| Codex on native Linux | systemd user service or on-demand worker using `install-linux.sh` |
| Codex on a Windows or Linux SSH host | Host-local worker using the corresponding remote installer |
| Claude Code on Windows | Opt-in lifecycle and question hooks using `install.ps1 -EnableClaudeCode` |

The worker needs access to lifecycle evidence on the host where the agent
runs. Native macOS support is tracked in [issue #9](https://github.com/ravhello/codex-ntfy-notifier/issues/9).
See the [installation and configuration reference](docs/reference.md) for SSH
setup, advanced options and known limits.

## Delivery and privacy

After idle confirmation, the delivery model is durable **at least once**.
Local receipts deduplicate repeat signals. A retry after an ambiguous response
can resend the request using the same ntfy sequence ID. HTTP success confirms
acceptance by ntfy. Device presentation depends on the client and OS.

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
```

[MIT](LICENSE) © 2026 Riccardo Ravello and contributors.
