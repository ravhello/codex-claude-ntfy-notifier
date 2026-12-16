"""Final, same-turn Codex previews; isolated state and loopback HTTP only."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import unittest
import uuid

import test_notifiers as contracts
from notifier_test_io import read_text_shared_delete


ROOT = Path(__file__).resolve().parents[1]
PS = contracts.WINDOWS_POWERSHELL
HAS_PS = os.name == "nt" and PS.exists()
FINAL = "Finale verificato \u2014 gi\u00e0 pronto \u6c49\u5b57 \u2705"
PRIVATE_ADJACENT = "PRIVATE_ADJACENT_TURN_DO_NOT_LEAK"
PRIVATE_INTERMEDIATE = "PRIVATE_INTERMEDIATE_DO_NOT_NOTIFY"
PRIVATE_WRONG_THREAD = "PRIVATE_WRONG_THREAD_PREVIEW_DO_NOT_LEAK"


def append(path: Path, records: list[dict]) -> None:
    with path.open("ab") as stream:
        stream.write(("\n".join(json.dumps(value, ensure_ascii=False) for value in records) + "\n").encode("utf-8"))


def event(kind: str, turn: str, timestamp_ms: int, **values) -> dict:
    return {"type": "event_msg", "timestamp": datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat(),
            "payload": {"type": kind, "turn_id": turn, "root_turn_id": turn, **values}}


class CompletionPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        contracts.NotifierContractTests.setUpClass()

    @classmethod
    def tearDownClass(cls) -> None:
        contracts.NotifierContractTests.tearDownClass()

    @staticmethod
    def implementations():
        return ["python"] + (["powershell"] if HAS_PS else [])

    def fixture(self):
        fixture = contracts.NotifierContractTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.configure(idle_detection_mode="strict", idle_grace_seconds=0, idle_probe_grace_seconds=30,
                          goal_poll_seconds=0.05, watch_rollouts=False, watch_initial_replay_seconds=60,
                          suppress_technical_turns=True, include_message=True, max_message_chars=180)
        # A caller's private environment cannot override the local recording
        # endpoint or inject credentials into this test's HTTP requests.
        fixture.env.update(CODEX_NTFY_SERVER=f"http://127.0.0.1:{fixture.server.server_port}",
                           CODEX_NTFY_TOPIC="test-topic", CODEX_NTFY_TOKEN="", CODEX_NTFY_USER="",
                           CODEX_NTFY_PASSWORD="", CODEX_NTFY_NO_SPAWN="1")
        return fixture

    def run_ok(self, fixture, command, *, input_text=None, timeout=60):
        try:
            result = subprocess.run(command, env=fixture.env, input=input_text, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            # subprocess.run has killed and reaped before diagnostics open files.
            print(fixture.state_debug(), file=sys.stderr, flush=True)
            raise
        if result.returncode:
            self.fail(f"rc={result.returncode}\nstdout={result.stdout}\nstderr={result.stderr}\n{fixture.state_debug()}")
        return result

    def ingest(self, fixture, implementation, thread, turn, *, source="stop", message=""):
        if source == "stop":
            payload = {"hook_event_name": "Stop", "session_id": thread, "turn_id": turn,
                       "cwd": str(fixture.temp / "project"), "last_assistant_message": message,
                       "stop_hook_active": False}
            result = self.run_ok(fixture, fixture.modern_hook_command(implementation),
                                 input_text=json.dumps(payload, ensure_ascii=False))
            self.assertEqual(result.stdout.strip(), "{}")
        else:
            payload = fixture.event(thread_id=thread, turn_id=turn)
            payload["last-assistant-message"] = message
            self.run_ok(fixture, fixture.hook_command(implementation, payload))

    def scan(self, fixture, implementation):
        command = ([str(PS), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "src/notify-ntfy.ps1"), "-ScanRollouts", "-ScanScope", "Local"]
                   if implementation == "powershell" else
                   [sys.executable, str(ROOT / "src/notify-ntfy.py"), "--scan-rollouts"])
        self.run_ok(fixture, command)

    def worker(self, fixture, implementation):
        self.run_ok(fixture, fixture.worker_command(implementation))

    def payloads(self, fixture):
        with fixture.server.lock:
            return list(fixture.server.payloads)

    def create_turn(self, fixture, *, header_id=None):
        thread, turn = str(uuid.uuid4()), str(uuid.uuid4())
        path = fixture.write_session_meta(thread, subagent=False)
        if header_id is not None:
            path.write_text(json.dumps({"type": "session_meta", "payload": {"id": header_id, "source": "vscode"}}) + "\n",
                            encoding="utf-8")
        with closing(sqlite3.connect(fixture.state_database)) as database:
            database.execute("INSERT INTO threads(id,rollout_path,source,thread_source) VALUES (?,?,?,?)",
                             (thread, str(path), "vscode", "user"))
            database.commit()
        started = time.time_ns() // 1_000_000 - 10_000
        append(path, [event("task_started", turn, started, started_at=started),
                      event("user_message", turn, started + 1, message="Genuine user task")])
        return thread, turn, path, started

    def complete(self, path, turn, started, message=FINAL, *, omit_message=False):
        values = {"started_at": started, "completed_at": started + 1000}
        if not omit_message:
            values["last_agent_message"] = message
        append(path, [event("task_complete", turn, started + 1000, **values)])

    def assert_not_stored(self, fixture, text):
        # Called only after owned hook/scanner/worker processes have exited.
        for path in fixture.state.rglob("*.json"):
            self.assertNotIn(text, read_text_shared_delete(path), path.name)

    def test_empty_modern_stop_and_legacy_payload_receive_same_turn_final_preview(self):
        for implementation in self.implementations():
            for source in ("stop", "legacy"):
                with self.subTest(implementation=implementation, source=source):
                    fixture = self.fixture()
                    thread, turn, path, started = self.create_turn(fixture)
                    self.complete(path, turn, started)
                    self.ingest(fixture, implementation, thread, turn, source=source)
                    self.worker(fixture, implementation)
                    payloads = self.payloads(fixture)
                    self.assertEqual(len(payloads), 1)
                    self.assertIn(FINAL, payloads[0]["message"])
                    self.assertEqual(payloads[0]["tags"], ["white_check_mark"])

    def test_nonempty_hook_preview_is_preserved_when_rollout_final_preview_is_absent(self):
        for implementation in self.implementations():
            for missing in ("omitted", "null", "empty"):
                with self.subTest(implementation=implementation, missing=missing):
                    fixture = self.fixture()
                    thread, turn, path, started = self.create_turn(fixture)
                    self.complete(path, turn, started, None if missing == "null" else "", omit_message=missing == "omitted")
                    fallback = "Existing authoritative hook preview"
                    self.ingest(fixture, implementation, thread, turn, message=fallback)
                    self.worker(fixture, implementation)
                    payloads = self.payloads(fixture)
                    self.assertEqual(len(payloads), 1)
                    self.assertIn(fallback, payloads[0]["message"])
                    self.assertNotIn("None", payloads[0]["message"])

    def test_watcher_and_empty_stop_both_orderings_repair_preview_without_duplicate_notification(self):
        for implementation in self.implementations():
            for watcher_first in (True, False):
                with self.subTest(implementation=implementation, watcher_first=watcher_first):
                    fixture = self.fixture()
                    thread, turn, path, started = self.create_turn(fixture)
                    self.complete(path, turn, started)
                    if watcher_first:
                        self.scan(fixture, implementation)
                        self.ingest(fixture, implementation, thread, turn)
                    else:
                        self.ingest(fixture, implementation, thread, turn)
                        self.scan(fixture, implementation)
                    pending = [json.loads(read_text_shared_delete(p)) for p in (fixture.state / "pending").glob("*.json")]
                    self.assertEqual(len(pending), 1)
                    self.assertEqual((pending[0]["thread_id"], pending[0]["turn_id"]), (thread, turn))
                    if watcher_first:
                        self.assertEqual(pending[0]["event"]["last-assistant-message"], "",
                                         "exercise the empty-Stop overwrite before final-gate repair")
                    self.worker(fixture, implementation)
                    self.assertEqual(len(self.payloads(fixture)), 1)
                    self.assertIn(FINAL, self.payloads(fixture)[0]["message"])
                    self.ingest(fixture, implementation, thread, turn)
                    self.worker(fixture, implementation)
                    self.assertEqual(len(self.payloads(fixture)), 1)

    @unittest.skipUnless(HAS_PS, "Windows short-path identity regression")
    def test_watcher_first_short_alias_index_preserves_preview_after_empty_stop(self):
        import ctypes
        from ctypes import wintypes

        fixture = self.fixture()
        canonical = fixture.temp.resolve(strict=True)
        get_short_path = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
        get_short_path.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        get_short_path.restype = wintypes.DWORD
        capacity = get_short_path(str(canonical), None, 0)
        if capacity <= 0:
            self.skipTest(f"GetShortPathNameW cannot provide an owned fixture alias: {ctypes.get_last_error()}")
        buffer = ctypes.create_unicode_buffer(capacity)
        length = get_short_path(str(canonical), buffer, capacity)
        if not 0 < length < capacity:
            self.skipTest(f"GetShortPathNameW cannot read the owned fixture alias: {ctypes.get_last_error()}")
        alias = Path(buffer.value)
        if str(alias).casefold() == str(canonical).casefold():
            self.skipTest("The fixture volume does not expose a distinct 8.3 alias")
        self.assertEqual(alias.resolve(strict=True), canonical)
        # Reproduce hosted Windows TEMP=...\RUNNER~1 rather than inventing a
        # path string. The index/Stop retain the alias, while Get-Item expands
        # the watcher candidate to FileInfo.FullName for the very same file.
        fixture.temp = alias
        fixture.codex_home = alias / "codex-home"
        fixture.state = alias / "state"
        fixture.config = alias / "ntfy-config.json"
        fixture.state_database = fixture.codex_home / "state_5.sqlite"
        fixture.env.update(CODEX_HOME=str(fixture.codex_home), CODEX_NTFY_CONFIG=str(fixture.config),
                           CODEX_NTFY_STATE_DIR=str(fixture.state))
        thread, turn, path, started = self.create_turn(fixture)
        self.complete(path, turn, started)
        self.scan(fixture, "powershell")
        pending_paths = list((fixture.state / "pending").glob("*.json"))
        self.assertEqual(len(pending_paths), 1)
        watcher = json.loads(read_text_shared_delete(pending_paths[0]))
        watcher_path = Path(watcher["candidate_rollout_path"])
        self.assertEqual(watcher_path.resolve(strict=True), path.resolve(strict=True))
        self.assertNotEqual(str(watcher_path).casefold(), str(path).casefold(),
                            "the regression must exercise distinct spellings of the same real file")
        self.ingest(fixture, "powershell", thread, turn)
        overwritten = json.loads(read_text_shared_delete(pending_paths[0]))
        self.assertEqual(overwritten["event"]["last-assistant-message"], "")
        self.assertEqual(overwritten["candidate_rollout_path"], watcher["candidate_rollout_path"])
        self.worker(fixture, "powershell")
        payloads = self.payloads(fixture)
        self.assertEqual(len(payloads), 1)
        self.assertIn(FINAL, payloads[0]["message"])
        self.assertEqual(payloads[0]["tags"], ["white_check_mark"])

    def test_adjacent_distinct_turn_preview_never_leaks_into_current_turn(self):
        for implementation in self.implementations():
            with self.subTest(implementation=implementation):
                fixture = self.fixture()
                thread, previous, path, started = self.create_turn(fixture)
                self.complete(path, previous, started, PRIVATE_ADJACENT)
                current = str(uuid.uuid4())
                append(path, [event("task_started", current, started + 2000, started_at=started + 2000),
                              event("user_message", current, started + 2001, message="Separate user request")])
                self.complete(path, current, started + 2000)
                self.ingest(fixture, implementation, thread, current)
                self.worker(fixture, implementation)
                payloads = self.payloads(fixture)
                self.assertEqual(len(payloads), 1)
                self.assertIn(FINAL, payloads[0]["message"])
                self.assertNotIn(PRIVATE_ADJACENT, json.dumps(payloads))

    def test_preview_opt_out_keeps_final_text_out_of_state_and_notification(self):
        for implementation in self.implementations():
            for disable_at_admission in (True, False):
                with self.subTest(implementation=implementation, disable_at_admission=disable_at_admission):
                    fixture = self.fixture()
                    if disable_at_admission:
                        fixture.configure(include_message=False)
                    thread, turn, path, started = self.create_turn(fixture)
                    private_final = "PRIVATE_FINAL_PREVIEW_OPT_OUT"
                    self.complete(path, turn, started, private_final)
                    self.ingest(fixture, implementation, thread, turn)
                    fixture.configure(include_message=False)
                    self.worker(fixture, implementation)
                    self.assertEqual(len(self.payloads(fixture)), 1)
                    self.assertNotIn(private_final, json.dumps(self.payloads(fixture)))
                    self.assert_not_stored(fixture, private_final)

    def test_unicode_long_final_preview_uses_normal_prefix_truncation(self):
        for implementation in self.implementations():
            with self.subTest(implementation=implementation):
                fixture = self.fixture()
                fixture.configure(max_message_chars=72)
                thread, turn, path, started = self.create_turn(fixture)
                long_final = "Finale \u2014 gi\u00e0 pronto \u6c49\u5b57 \U0001f469\U0001f3fd\u200d\U0001f4bb " + "parola " * 1000
                self.complete(path, turn, started, long_final)
                self.ingest(fixture, implementation, thread, turn)
                self.worker(fixture, implementation)
                payloads = self.payloads(fixture)
                self.assertEqual(len(payloads), 1)
                body = payloads[0]["message"]
                self.assertTrue(body.startswith("Finale \u2014 gi\u00e0 pronto \u6c49\u5b57 \U0001f469\U0001f3fd\u200d\U0001f4bb "), body)
                summary = body.split(" \u00b7 ", 1)[0]
                self.assertLessEqual(len(summary), 72)
                self.assertTrue(summary.endswith("\u2026"), summary)
                self.assertNotIn("\ufffd", body)
                self.assertLessEqual(len(body.encode("utf-8")), 3500)

    def test_no_intermediate_preview_or_publish_before_same_turn_terminal(self):
        for implementation in self.implementations():
            with self.subTest(implementation=implementation):
                fixture = self.fixture()
                thread, turn, path, started = self.create_turn(fixture)
                append(path, [{"type": "response_item", "payload": {"type": "message", "role": "assistant",
                    "content": [{"type": "output_text", "text": PRIVATE_INTERMEDIATE}]}}])
                self.ingest(fixture, implementation, thread, turn)
                process = fixture.start_worker(implementation)
                observed = ""
                output = None
                try:
                    deadline = time.monotonic() + 60
                    while time.monotonic() < deadline:
                        for pending in (fixture.state / "pending").glob("*.json"):
                            try:
                                record = fixture.read_live_pending_record(pending, implementation)
                            except (OSError, UnicodeError, json.JSONDecodeError):
                                continue
                            observed = record.get("gate_reason") or record.get("idle_reason") or ""
                        if observed in {"turn-active", "candidate-task-complete-not-observed"} or process.poll() is not None:
                            break
                        time.sleep(0.05)
                    self.assertIn(observed, {"turn-active", "candidate-task-complete-not-observed"})
                    self.assertIsNone(process.poll())
                    self.assertEqual(self.payloads(fixture), [])
                    self.complete(path, turn, started)
                    output = process.communicate(timeout=60)
                finally:
                    if process.poll() is None:
                        process.terminate()
                    if output is None:
                        try:
                            output = process.communicate(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            output = process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0, f"stdout/stderr={output}\n{fixture.state_debug()}")
                payloads = self.payloads(fixture)
                self.assertEqual(len(payloads), 1)
                self.assertIn(FINAL, payloads[0]["message"])
                self.assertNotIn(PRIVATE_INTERMEDIATE, json.dumps(payloads))

    def test_wrong_thread_header_cannot_supply_a_preview_even_with_same_turn_id(self):
        for implementation in self.implementations():
            with self.subTest(implementation=implementation):
                fixture = self.fixture()
                thread, turn, path, started = self.create_turn(fixture, header_id=str(uuid.uuid4()))
                self.complete(path, turn, started, PRIVATE_WRONG_THREAD)
                self.ingest(fixture, implementation, thread, turn)
                self.worker(fixture, implementation)
                self.assertNotIn(PRIVATE_WRONG_THREAD, json.dumps(self.payloads(fixture)))
                self.assert_not_stored(fixture, PRIVATE_WRONG_THREAD)


if __name__ == "__main__":
    unittest.main()
