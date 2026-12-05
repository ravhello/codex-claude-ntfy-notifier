"""Generate an offline completion-queue replay using the Python notifier."""

import argparse
import datetime as dt
import importlib.util
import json
import os
import socket
import sqlite3
from contextlib import closing, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "docs" / "assets" / "showcase-replay.json"
START = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
SERVER = "https://showcase.invalid"
RECEIPT_ID = "fictional-receipt"
EVENT = {
    "type": "agent-turn-complete",
    "thread-id": "00000000-0000-4000-8000-000000000209",
    "turn-id": "00000000-0000-7000-8000-000000000212",
    "cwd": "/synthetic/workspace",
    "completion-event-type": "task_complete",
}


class RetryScheduled(Exception):
    """Stop a worker after persisting its retry, without actually sleeping."""


class FakeTransport:
    def __init__(self):
        self.statuses = []
        self.sequence_ids = []

    def open(self, request, *, timeout):
        if request.full_url != SERVER or request.get_method() != "POST":
            raise AssertionError("Unexpected destination or method in the offline replay")
        if request.has_header("Authorization") or timeout <= 0:
            raise AssertionError("Unexpected authentication or timeout in the offline replay")

        body = json.loads(request.data)
        self.sequence_ids.append(body["sequence_id"])
        if not self.statuses:
            self.statuses.append(503)
            with HTTPError(SERVER, 503, "Simulated service interruption", {"Retry-After": "3"}, None) as failure:
                raise failure
        if self.statuses == [503]:
            self.statuses.append(200)
            response = SimpleNamespace(
                status=200,
                read=lambda: json.dumps({"id": RECEIPT_ID}).encode("utf-8"),
            )
            return nullcontext(response)
        raise AssertionError("A local duplicate attempted a third transport request")


def _load_notifier():
    spec = importlib.util.spec_from_file_location(
        "notifier_showcase_source", ROOT / "src" / "notify-ntfy.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("The notifier source file is missing")
    notifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(notifier)
    return notifier


def _new_runtime(notifier, root):
    runtime = notifier.Runtime()
    runtime.codex_home = root / "synthetic-codex"
    runtime.sqlite_home = runtime.codex_home
    runtime.ensure()
    return runtime


def _new_completion(notifier, runtime, turn_id=EVENT["turn-id"]):
    return notifier.new_record(
        {**EVENT, "turn-id": turn_id}, "Offline replay", str(runtime.codex_home), str(runtime.sqlite_home),
        "root", False,
    )


def _rollout(path, time, event_type, turn_id, **fields):
    entry = {
        "timestamp": time.isoformat(),
        "type": "event_msg",
        "payload": {"type": event_type, "turn_id": turn_id, **fields},
    }
    with path.open("a", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(entry) + "\n")
    os.utime(path, (time.timestamp(), time.timestamp()))


def _start_fictional_rollout(runtime):
    directory = runtime.codex_home / "sessions" / "2026" / "01" / "01"
    directory.mkdir(parents=True, exist_ok=True)
    thread = EVENT["thread-id"]
    path = directory / f"rollout-{thread}.jsonl"
    meta = {"type": "session_meta", "payload": {"id": thread, "source": "vscode"}}
    path.write_text(json.dumps(meta) + "\n", encoding="utf-8", newline="\n")
    with closing(sqlite3.connect(runtime.sqlite_home / "state_5.sqlite")) as db:
        db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, source TEXT, thread_source TEXT)")
        db.execute("CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT PRIMARY KEY, status TEXT)")
        db.execute("INSERT INTO threads VALUES (?, ?, 'vscode', 'user')", (thread, str(path)))
        db.commit()
    intermediate = "00000000-0000-7000-8000-000000000211"
    earlier = START - dt.timedelta(seconds=3)
    _rollout(path, earlier, "task_started", intermediate)
    _rollout(path, earlier, "user_message", intermediate, message="Start.")
    _rollout(path, earlier, "task_complete", intermediate, last_agent_message="Intermediate result.")
    _rollout(path, START, "task_started", EVENT["turn-id"])
    return path, intermediate


def _run_worker(notifier, runtime, *, waiting=False):
    try:
        result = notifier.worker(
            runtime, continuous=False, delivery_only=False, poll_seconds=0.1,
            retry_base_seconds=1,
        )
    except RetryScheduled:
        if not waiting:
            raise AssertionError("The offline worker had an unexpected pending retry") from None
    else:
        if waiting or result != 0:
            raise AssertionError("Unexpected completion state in the offline worker")


def _step(runtime, transport, elapsed, step_id, title, message):
    return {
        "id": step_id,
        "title": title,
        "message": message,
        "elapsed_s": elapsed,
        "queue_count": sum(1 for _ in runtime.outbox.glob("*.json")),
        "send_attempts": len(transport.statuses),
        "accepted_count": sum(200 <= status < 300 for status in transport.statuses),
        "last_http_status": transport.statuses[-1] if transport.statuses else None,
    }


def build_replay():
    """Recover a fictional completion from disk through the real delivery worker."""
    notifier = _load_notifier()
    transport = FakeTransport()
    elapsed = 0

    def current_time():
        return START + dt.timedelta(seconds=elapsed)

    def advance_guard(_seconds):
        raise RetryScheduled

    with TemporaryDirectory(prefix="notifier-showcase-") as directory:
        root = Path(directory)
        config = root / "synthetic-config.json"
        config.write_text(json.dumps({
            "server": SERVER,
            "topic": "fictional-demo-topic",
            "watch_rollouts": False,
            "attention_notifications": False,
        }), encoding="utf-8")
        env = {
            "CODEX_NTFY_CONFIG": str(config),
            "CODEX_NTFY_STATE_DIR": str(root / "state"),
        }

        # The real worker uses only this disposable state. Replace its clock and
        # transport, and fail closed on unexpected networking or child processes.
        with (
            patch.object(notifier.os, "environ", env),
            patch.object(notifier, "utc_now", side_effect=current_time),
            patch.object(notifier, "unix_ms", side_effect=lambda: int(current_time().timestamp() * 1000)),
            patch.object(notifier.time, "sleep", side_effect=advance_guard),
            patch.object(notifier.urllib.request, "build_opener", return_value=transport),
            patch.object(notifier.subprocess, "Popen", side_effect=AssertionError("Unexpected child process")),
            patch.object(socket, "socket", side_effect=AssertionError("Unexpected network access")),
        ):
            runtime = _new_runtime(notifier, root)
            rollout, intermediate = _start_fictional_rollout(runtime)
            settings = notifier.load_config(runtime)
            early = _new_completion(notifier, runtime, intermediate)
            if notifier.enqueue_pending(runtime, early) != "pending":
                raise AssertionError("The fictional intermediate event was not pending")
            notifier.process_pending(runtime, settings, notifier.unix_ms())
            suppressed = runtime.suppressed / (early["key"] + ".json")
            if notifier.read_json(suppressed)["reason"] != "superseded":
                raise AssertionError("The newer running turn did not suppress the intermediate event")
            _run_worker(notifier, runtime)
            steps = [_step(
                runtime, transport, elapsed, "working", "Task is working",
                "A newer turn is still running. The idle gate suppresses the intermediate completion.",
            )]

            elapsed = 5
            terminal = START + dt.timedelta(seconds=3)
            _rollout(rollout, terminal, "user_message", EVENT["turn-id"], message="Continue.")
            _rollout(rollout, terminal, "task_complete", EVENT["turn-id"], last_agent_message="Final result.")
            completion = _new_completion(notifier, runtime)
            if notifier.enqueue_pending(runtime, completion) != "pending":
                raise AssertionError("The fictional final completion was not pending")
            notifier.process_pending(runtime, settings, notifier.unix_ms())
            queued = runtime.outbox / (completion["key"] + ".json")
            if notifier.read_json(queued)["idle_reason"] != "idle":
                raise AssertionError("The confirmed idle completion was not promoted to the outbox")
            steps.append(_step(
                runtime, transport, elapsed, "queued", "Completion queued",
                "The final turn finishes and passes the idle check. The notifier saves it to the local outbox.",
            ))

            elapsed = 6
            _run_worker(notifier, runtime, waiting=True)
            failed = notifier.read_json(queued)
            expected_due = notifier.unix_ms() + 3000
            if (transport.statuses != [503] or failed["attempts"] != 1
                    or failed["last_error"] != "HTTP 503"
                    or failed["next_attempt_unix_ms"] != expected_due):
                raise AssertionError("The failed completion did not retain its scheduled retry")
            steps.append(_step(
                runtime, transport, elapsed, "retry", "Retry scheduled",
                "The simulated transport returns HTTP 503. The completion remains in the outbox.",
            ))

            elapsed = 8
            runtime = _new_runtime(notifier, root)
            _run_worker(notifier, runtime, waiting=True)
            if transport.statuses != [503] or notifier.read_json(queued) != failed:
                raise AssertionError("The reopened worker did not respect the persisted retry time")

            elapsed = 9
            _run_worker(notifier, runtime)
            receipt = notifier.read_json(runtime.sent / queued.name)
            if (transport.statuses != [503, 200] or queued.exists()
                    or receipt["ntfy_id"] != RECEIPT_ID
                    or transport.sequence_ids != [completion["sequence_id"]] * 2):
                raise AssertionError("The retry did not record exactly one accepted completion")
            steps.append(_step(
                runtime, transport, elapsed, "delivered", "One completion accepted",
                "After reopening the outbox, the worker retries and the simulated transport accepts the completion.",
            ))

            elapsed = 10
            runtime = _new_runtime(notifier, root)
            duplicate = _new_completion(notifier, runtime)
            if notifier.enqueue(runtime, duplicate) != "sent":
                raise AssertionError("The persisted receipt did not suppress the duplicate")
            _run_worker(notifier, runtime)
            if transport.statuses != [503, 200] or len(list(runtime.sent.glob("*.json"))) != 1:
                raise AssertionError("The repeated event created another delivery attempt")
            steps.append(_step(
                runtime, transport, elapsed, "deduplicated", "Duplicate suppressed",
                "The same completion appears again. Its local sent receipt prevents another send attempt.",
            ))

    return {"schema_version": 1, "simulation": True, "steps": steps}


def render_replay():
    return json.dumps(build_replay(), indent=2) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check the published replay")
    args = parser.parse_args()
    rendered = render_replay()
    if args.check:
        if not ASSET.exists() or ASSET.read_text(encoding="utf-8") != rendered:
            parser.exit(1, "The public notification replay is out of sync. Regenerate it first.\n")
        print("The public notification replay matches the offline worker.")
    else:
        ASSET.write_text(rendered, encoding="utf-8", newline="\n")
        print("Generated docs/assets/showcase-replay.json")


if __name__ == "__main__":
    main()
