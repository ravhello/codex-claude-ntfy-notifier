"""Delivery priority contracts against the real worker and a loopback ntfy receiver."""

from __future__ import annotations

from contextlib import suppress
import json
import os
import subprocess
import threading
import time
import unittest

import test_attention_notifications as attention
import test_codex_notification_reliability as reliability
import test_notifiers as contracts
from notifier_test_io import read_text_shared_delete


@unittest.skipUnless(os.name == "nt" and contracts.WINDOWS_POWERSHELL.exists(),
                     "Windows PowerShell delivery scheduler integration")
class DeliverySchedulerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        contracts.NotifierContractTests.setUpClass()

    @classmethod
    def tearDownClass(cls) -> None:
        contracts.NotifierContractTests.tearDownClass()

    def fixture(self):
        fixture = contracts.NotifierContractTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.configure(idle_detection_mode="strict", idle_grace_seconds=0,
                          idle_probe_grace_seconds=30, goal_poll_seconds=0.05,
                          watch_rollouts=False, attention_notifications=True,
                          include_message=True, timeout_seconds=120)
        for key in tuple(fixture.env):
            if key.upper().startswith(("CODEX_NTFY_", "NTFY_")) or key.upper() in {
                "CODEX_SQLITE_HOME", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
            }:
                fixture.env.pop(key)
        fixture.env.update(CODEX_NTFY_CONFIG=str(fixture.config), CODEX_NTFY_STATE_DIR=str(fixture.state),
                           CODEX_NTFY_SERVER=f"http://127.0.0.1:{fixture.server.server_port}",
                           CODEX_NTFY_TOPIC="test-topic", CODEX_NTFY_NO_SPAWN="1",
                           NO_PROXY="127.0.0.1,localhost,::1")
        return fixture

    def run_ok(self, fixture, command, *, timeout=60):
        return reliability.CodexNotificationReliabilityTests.run_ok(self, fixture, command, timeout=timeout)

    def seed_questions(self, fixture, count: int) -> None:
        for _ in range(count):
            attention.AttentionDeliveryTests.create_question(self, fixture)
        reliability.CodexNotificationReliabilityTests.scan(self, fixture, "powershell")
        self.assertEqual(len(list((fixture.state / "attention-pending").glob("*.json"))), count)

    def make_completion(self, fixture):
        helper = reliability.CodexNotificationReliabilityTests
        thread, turn, path, start = helper.create_turn(self, fixture)
        message = "Verified final delivery scheduler result"
        helper.finish(self, path, turn, start, message=message)
        canonical = fixture.event(thread_id=thread, turn_id=turn)
        canonical["last-assistant-message"] = message
        return canonical

    def promote_completions(self, fixture, *canonicals) -> None:
        for canonical in canonicals:
            self.run_ok(fixture, fixture.hook_command("powershell", canonical))
        reliability.CodexNotificationReliabilityTests.promote_without_delivery(self, fixture, "powershell")
        outbox = list((fixture.state / "outbox").glob("*.json"))
        self.assertEqual(len(outbox), len(canonicals),
                         fixture.state_debug() if len(outbox) != len(canonicals) else "")
        records = [json.loads(read_text_shared_delete(path)) for path in outbox]
        self.assertEqual({(record["thread_id"], record["turn_id"]) for record in records},
                         {(canonical["thread-id"], canonical["turn-id"]) for canonical in canonicals})

    @staticmethod
    def payloads(fixture):
        with fixture.server.lock:
            return list(fixture.server.payloads)

    def assert_delivery(self, fixture, *canonicals, order):
        payloads = self.payloads(fixture)
        self.assertEqual([payload["tags"] for payload in payloads], order)
        completions = [payload for payload in payloads if payload["tags"] == ["white_check_mark"]]
        self.assertEqual(len(completions), len(canonicals))
        for payload in completions:
            self.assertIn(canonicals[0]["last-assistant-message"], payload["message"])
        receipts = [json.loads(read_text_shared_delete(path))
                    for path in (fixture.state / "sent").glob("*.json")]
        self.assertEqual(len(receipts), len(canonicals))
        self.assertEqual({(record["thread_id"], record["turn_id"]) for record in receipts},
                         {(canonical["thread-id"], canonical["turn-id"]) for canonical in canonicals})
        self.assertEqual(len(list((fixture.state / "attention-sent").glob("*.json"))),
                         len(order) - len(canonicals))
        self.assertEqual(list((fixture.state / "outbox").glob("*.json")), [])
        self.assertEqual(list((fixture.state / "dead").glob("*.json")), [])

    def test_due_completions_take_first_slot_and_interleave_with_waiting_questions(self) -> None:
        fixture = self.fixture()
        self.seed_questions(fixture, 2)
        canonicals = (self.make_completion(fixture), self.make_completion(fixture))
        self.promote_completions(fixture, *canonicals)
        self.assertEqual(self.payloads(fixture), [])

        self.run_ok(fixture, fixture.worker_command("powershell"))

        self.assert_delivery(fixture, *canonicals,
                             order=[["white_check_mark"], ["question"], ["white_check_mark"], ["question"]])

    @staticmethod
    def set_due_in_fixture(path, due) -> None:
        record = json.loads(read_text_shared_delete(path))
        record["next_attempt_unix_ms"] = due
        staging = path.with_suffix(".fixture-tmp")
        staging.write_text(json.dumps(record), encoding="utf-8")
        staging.replace(path)

    def run_midflight_completion_case(self, *, deferred) -> None:
        fixture = self.fixture()
        self.seed_questions(fixture, 2)
        canonical = self.make_completion(fixture)
        self.assertEqual(list((fixture.state / "outbox").glob("*.json")), [])
        if deferred:
            self.promote_completions(fixture, canonical)
            outbox, = (fixture.state / "outbox").glob("*.json")
            self.set_due_in_fixture(outbox, time.time_ns() // 1_000_000 + 86_400_000)
        else:
            outbox = None
        first_request = threading.Event()
        release_response = threading.Event()
        receiver_timed_out = threading.Event()
        guard = threading.Lock()

        def block_first_response(payload, _status):
            with guard:
                if first_request.is_set() or payload.get("tags") != ["question"]:
                    return
                first_request.set()
            if not release_response.wait(90):
                receiver_timed_out.set()

        with fixture.server.lock:
            fixture.server.before_response = block_first_response
        process = None
        try:
            process = fixture.start_worker("powershell")
            self.assertTrue(first_request.wait(45), "worker did not issue the first question request")
            self.assertIsNone(process.poll(), "the worker must be inside the first request")
            self.assertEqual([payload["tags"] for payload in self.payloads(fixture)], [["question"]])
            if outbox is None:
                # The worker is blocked on the loopback response, so this occurs
                # after its initial empty outbox scan and before the next question.
                self.promote_completions(fixture, canonical)
            else:
                # The exact fixture leaf was reviewed and deferred before Q1.
                # Change its deadline while the only delivery worker is blocked
                # in HTTP (no readers/writers on this leaf), then release Q1.
                # This forces the deadline transition without sleeping or making
                # assumptions about process startup/runner clock granularity.
                self.assertGreater(json.loads(read_text_shared_delete(outbox))["next_attempt_unix_ms"],
                                   time.time_ns() // 1_000_000)
                self.set_due_in_fixture(outbox, 0)
            self.assertEqual([payload["tags"] for payload in self.payloads(fixture)], [["question"]])
            release_response.set()
            fixture.assert_worker_ok(process, timeout=60)
        finally:
            release_response.set()
            with fixture.server.lock:
                fixture.server.before_response = None
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError):
                        process.kill()
                    process.communicate(timeout=10)

        self.assertFalse(receiver_timed_out.is_set())
        self.assert_delivery(fixture, canonical, order=[["question"], ["white_check_mark"], ["question"]])

    def test_completion_promoted_during_first_question_is_sent_before_second(self) -> None:
        self.run_midflight_completion_case(deferred=False)

    def test_completion_becoming_due_during_first_question_is_sent_before_second(self) -> None:
        self.run_midflight_completion_case(deferred=True)
