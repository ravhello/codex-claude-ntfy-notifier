"""Claude terminal API errors: PS5 lifecycle hooks and loopback HTTP only."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
import uuid

import test_notifiers as contracts
from notifier_test_io import read_text_shared_delete


PS = contracts.WINDOWS_POWERSHELL
HAS_PS = os.name == "nt" and PS.exists()
ERROR_BODY = "Claude stopped with an error."
PRIVATE_RAW = "PRIVATE_PROVIDER_API_ERROR customer@example.invalid token=synthetic-secret \u6c49\u5b57"
PRIVATE_MARKER = "PRIVATE_PROVIDER_API_ERROR"
PRIVATE_KIND = "untrusted_provider_private_error_kind"


def timestamp(offset=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat()


def append(path, records):
    with path.open("a", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def node(session, identity, parent, role, content, **fields):
    message = {"role": role, "content": content}
    if role == "assistant" and fields.get("isApiErrorMessage") is True:
        message["stop_reason"] = "stop_sequence"
    return {"type": role, "sessionId": session, "uuid": identity, "parentUuid": parent,
            "isSidechain": False, "timestamp": timestamp(), "message": message, **fields}


@unittest.skipUnless(HAS_PS, "Claude lifecycle integration requires Windows PowerShell 5.1")
class ClaudeTerminalErrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        contracts.NotifierContractTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        contracts.NotifierContractTests.tearDownClass()

    def fixture(self, *, include_message=True):
        fixture = contracts.NotifierContractTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.configure(idle_detection_mode="strict", idle_grace_seconds=0, watch_rollouts=False,
                          include_message=include_message, goal_poll_seconds=0.05)
        fixture.env.update(CODEX_NTFY_SERVER=f"http://127.0.0.1:{fixture.server.server_port}",
                           CODEX_NTFY_TOPIC="test-topic", CODEX_NTFY_TOKEN="", CODEX_NTFY_USER="",
                           CODEX_NTFY_PASSWORD="", CODEX_NTFY_NO_SPAWN="1")
        return fixture

    def hook(self, fixture, payload):
        result = subprocess.run(fixture.claude_hook_command(), input=json.dumps(payload, ensure_ascii=False).encode(),
                                env=fixture.env, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0,
                         f"stdout={result.stdout!r}\nstderr={result.stderr!r}\n{fixture.state_debug() if result.returncode else ''}")
        self.assertEqual(result.stdout.strip(), b"{}")
        self.assertNotIn(PRIVATE_MARKER.encode(), result.stdout + result.stderr)
        return result

    def worker(self, fixture):
        try:
            result = subprocess.run(fixture.worker_command("powershell"), env=fixture.env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        except subprocess.TimeoutExpired:
            print(fixture.state_debug(), file=sys.stderr, flush=True)
            raise
        if result.returncode:
            self.fail(f"stdout={result.stdout}\nstderr={result.stderr}\n{fixture.state_debug()}")
        return result

    def payloads(self, fixture):
        with fixture.server.lock:
            return list(fixture.server.payloads)

    def create_session(self, fixture, *, metadata_before_image_user=False):
        session, prompt, foreground = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        transcript = fixture.temp / f"{session}.jsonl"
        parent = None
        content = [{"type": "text", "text": "Synthetic foreground request"}]
        if metadata_before_image_user:
            parent = str(uuid.uuid4())
            append(transcript, [node(session, parent, None, "user",
                [{"type": "text", "text": "Injected metadata is not a user request"}], isMeta=True, promptId=prompt)])
            content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AA=="}})
        append(transcript, [node(session, foreground, parent, "user", content, promptId=prompt)])
        event = fixture.claude_event(session_id=session, prompt_id=prompt, transcript_path=transcript)
        self.hook(fixture, fixture.claude_prompt_event(event))
        return session, foreground, transcript, event

    def failure(self, ordinary, *, error="rate_limit", include_raw=True):
        value = {key: ordinary[key] for key in ("session_id", "prompt_id", "transcript_path", "cwd")}
        value.update(hook_event_name="StopFailure", error=error, error_details=PRIVATE_RAW)
        if include_raw:
            value["last_assistant_message"] = PRIVATE_RAW
        return value

    def assert_private_data_absent(self, fixture):
        # Inspect only after hook/worker exit; do not contend with replacement.
        for path in fixture.state.rglob("*"):
            if path.is_file() and path.suffix in {".json", ".log"}:
                text = read_text_shared_delete(path, errors="replace")
                self.assertNotIn(PRIVATE_MARKER, text, path.name)
                self.assertNotIn("customer@example.invalid", text, path.name)
                self.assertNotIn(PRIVATE_KIND, text, path.name)

    def assert_generic_warning(self, fixture, *, count=1):
        payloads = self.payloads(fixture)
        self.assertEqual(len(payloads), count, fixture.state_debug() if len(payloads) != count else "")
        self.assertEqual(payloads[-1]["message"], ERROR_BODY)
        self.assertEqual(payloads[-1]["tags"], ["warning"])
        self.assertNotIn(PRIVATE_MARKER, json.dumps(payloads, ensure_ascii=False))
        self.assertNotIn(PRIVATE_KIND, json.dumps(payloads, ensure_ascii=False))

    def test_terminal_failure_with_or_without_rendered_error_is_generic_even_with_preview_opt_out(self):
        for include_message in (True, False):
            for include_raw in (True, False):
                with self.subTest(include_message=include_message, include_raw=include_raw):
                    fixture = self.fixture(include_message=include_message)
                    _session, _foreground, _path, ordinary = self.create_session(fixture)
                    failure = self.failure(ordinary, include_raw=include_raw)
                    self.hook(fixture, failure)
                    self.assert_private_data_absent(fixture)
                    self.worker(fixture)
                    self.assert_generic_warning(fixture)
                    self.hook(fixture, failure)
                    self.worker(fixture)
                    self.assert_generic_warning(fixture)
                    self.assert_private_data_absent(fixture)
        with self.subTest(case="pre-upgrade-pending-raw-message"):
            fixture = self.fixture()
            _session, _foreground, _path, ordinary = self.create_session(fixture)
            self.hook(fixture, self.failure(ordinary))
            pending = list((fixture.state / "pending").glob("*.json"))
            self.assertEqual(len(pending), 1)
            old_record = json.loads(read_text_shared_delete(pending[0]))
            old_record["event"]["last-assistant-message"] = PRIVATE_RAW
            # No worker exists while reconstructing the exact old storage
            # shape. Keep identity/revision/epoch and all lifecycle proof.
            pending[0].write_text(json.dumps(old_record, ensure_ascii=False), encoding="utf-8")
            self.worker(fixture)
            self.assert_generic_warning(fixture)
            self.assert_private_data_absent(fixture)

    def test_failure_error_types_are_allowlisted_without_persisting_arbitrary_error_names(self):
        for error in ("authentication_failed", "server_error", "unknown", PRIVATE_KIND):
            with self.subTest(error=error if error != PRIVATE_KIND else "untrusted"):
                fixture = self.fixture()
                _session, _foreground, _path, ordinary = self.create_session(fixture)
                self.hook(fixture, self.failure(ordinary, error=error))
                self.worker(fixture)
                self.assert_generic_warning(fixture)
                self.assert_private_data_absent(fixture)

    def test_recovered_api_error_in_transcript_is_not_terminal_failure_without_stopfailure_hook(self):
        fixture = self.fixture()
        session, foreground, transcript, ordinary = self.create_session(fixture)
        error_id, final_id = str(uuid.uuid4()), str(uuid.uuid4())
        append(transcript, [node(session, error_id, foreground, "assistant",
            [{"type": "text", "text": PRIVATE_RAW}], isApiErrorMessage=True, error="rate_limit")])
        self.worker(fixture)
        self.assertEqual(self.payloads(fixture), [])
        append(transcript, [node(session, final_id, error_id, "assistant",
            [{"type": "text", "text": "Recovered normal final"}])])
        ordinary["last_assistant_message"] = "Recovered normal final"
        self.hook(fixture, ordinary)
        self.worker(fixture)
        payloads = self.payloads(fixture)
        self.assertEqual(len(payloads), 1)
        self.assertEqual(payloads[0]["tags"], ["white_check_mark"])
        self.assertIn("Recovered normal final", payloads[0]["message"])
        self.assert_private_data_absent(fixture)

    def test_missing_prompt_id_uses_current_root_terminal_proof_and_deduplicates_with_explicit_prompt(self):
        fixture = self.fixture()
        session, foreground, transcript, ordinary = self.create_session(fixture, metadata_before_image_user=True)
        error_id = str(uuid.uuid4())
        append(transcript, [node(session, error_id, foreground, "assistant",
            [{"type": "text", "text": PRIVATE_RAW}], isApiErrorMessage=True, error="rate_limit"),
            {"type": "last-prompt", "sessionId": session, "leafUuid": error_id}])
        failure = self.failure(ordinary)
        failure.pop("prompt_id")
        self.hook(fixture, failure)
        pending = list((fixture.state / "pending").glob("*.json"))
        self.assertEqual(len(pending), 1)
        record = json.loads(read_text_shared_delete(pending[0]))
        self.assertEqual((record["thread_id"], record["turn_id"]), (session, ordinary["prompt_id"]))
        self.assertGreater(record["claude_session_epoch"], 0)
        self.assert_private_data_absent(fixture)
        self.worker(fixture)
        self.assert_generic_warning(fixture)
        self.hook(fixture, failure)
        self.hook(fixture, self.failure(ordinary))
        self.worker(fixture)
        self.assert_generic_warning(fixture)
        self.assertEqual(len(list((fixture.state / "sent").glob("*.json"))), 1)
        # A later genuine prompt is a new identity, not a forever-suppressed
        # session. Old raw provider text never participates in that identity.
        next_prompt, next_user = str(uuid.uuid4()), str(uuid.uuid4())
        append(transcript, [node(session, next_user, error_id, "user",
            [{"type": "text", "text": "New foreground request"}], promptId=next_prompt)])
        later = {**ordinary, "prompt_id": next_prompt}
        self.hook(fixture, fixture.claude_prompt_event(later))
        next_error = str(uuid.uuid4())
        append(transcript, [node(session, next_error, next_user, "assistant",
            [{"type": "text", "text": PRIVATE_RAW}], isApiErrorMessage=True, error="rate_limit"),
            {"type": "last-prompt", "sessionId": session, "leafUuid": next_error}])
        later_failure = self.failure(later)
        later_failure.pop("prompt_id")
        self.hook(fixture, later_failure)
        self.worker(fixture)
        self.assert_generic_warning(fixture, count=2)
        self.assertEqual(len(list((fixture.state / "sent").glob("*.json"))), 2)
        self.assert_private_data_absent(fixture)

    def test_missing_prompt_id_waits_for_delayed_terminal_transcript_flush(self):
        fixture = self.fixture()
        session, foreground, transcript, ordinary = self.create_session(fixture)
        failure = self.failure(ordinary)
        failure.pop("prompt_id")
        process = subprocess.Popen(fixture.claude_hook_command(), env=fixture.env,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        observed_retry = False
        output = None
        try:
            assert process.stdin is not None
            process.stdin.write(json.dumps(failure, ensure_ascii=False).encode("utf-8"))
            process.stdin.close()
            process.stdin = None
            # This is the normal sanitized retry diagnostic, not a sleep-based
            # assumption about process startup or a production test barrier.
            expected = "Claude StopFailure waiting for current terminal transcript proof"
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                try:
                    log = read_text_shared_delete(fixture.state / "notify.log", errors="replace")
                except OSError:
                    log = ""
                if expected in log:
                    observed_retry = True
                    break
                if process.poll() is not None:
                    break
                time.sleep(0.01)
            if observed_retry:
                self.assertIsNone(process.poll(), "the hook must still await durable terminal proof")
                self.assertEqual(self.payloads(fixture), [])
                self.assertEqual(list((fixture.state / "pending").glob("*.json")), [])
                self.assertEqual(list((fixture.state / "outbox").glob("*.json")), [])
                error_id = str(uuid.uuid4())
                append(transcript, [node(session, error_id, foreground, "assistant",
                    [{"type": "text", "text": PRIVATE_RAW}], isApiErrorMessage=True, error="rate_limit"),
                    {"type": "last-prompt", "sessionId": session, "leafUuid": error_id}])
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
        self.assertTrue(observed_retry, f"hook never awaited missing proof: rc={process.returncode}, output={output!r}\n{fixture.state_debug()}")
        self.assertEqual(process.returncode, 0, f"output={output!r}\n{fixture.state_debug()}")
        self.assertEqual(output[0].strip(), b"{}")
        self.assertNotIn(PRIVATE_MARKER.encode(), output[0] + output[1])
        self.assert_private_data_absent(fixture)
        self.worker(fixture)
        self.assert_generic_warning(fixture)
        self.hook(fixture, failure)
        self.worker(fixture)
        self.assert_generic_warning(fixture)
        self.assert_private_data_absent(fixture)

    def test_missing_prompt_id_rejects_unproven_or_stale_terminal_identity(self):
        cases = ("missing-state", "missing-file", "malformed-tail", "wrong-session", "wrong-path",
                 "missing-parent", "wrong-prompt", "old-error", "future-error", "sidechain",
                 "typed-sidechain", "system-retry-tail", "mismatched-error", "successful-tail",
                 "generic-system-api-error", "newer-user", "subagent-hook", "malformed-explicit", "unknown-leaf",
                 "missing-stop-reason", "metadata-only-user", "explicit-rewind-to-old-error")
        for case in cases:
            with self.subTest(case=case):
                fixture = self.fixture()
                session, foreground, transcript, ordinary = self.create_session(fixture)
                terminal = node(session, str(uuid.uuid4()), foreground, "assistant",
                    [{"type": "text", "text": PRIVATE_RAW}], isApiErrorMessage=True, error="rate_limit")
                failure = self.failure(ordinary)
                failure.pop("prompt_id")
                if case == "wrong-session":
                    terminal["sessionId"] = str(uuid.uuid4())
                elif case == "missing-parent":
                    terminal["parentUuid"] = str(uuid.uuid4())
                elif case == "wrong-prompt":
                    records = [node(session, foreground, None, "user",
                        [{"type": "text", "text": "Mismatching foreground"}], promptId=str(uuid.uuid4()))]
                    transcript.write_text("\n".join(json.dumps(value) for value in records) + "\n", encoding="utf-8")
                elif case == "metadata-only-user":
                    records = [node(session, foreground, None, "user",
                        [{"type": "text", "text": "Metadata is not real foreground input"}],
                        promptId=ordinary["prompt_id"], isMeta=True)]
                    transcript.write_text("\n".join(json.dumps(value) for value in records) + "\n", encoding="utf-8")
                elif case == "old-error":
                    terminal["timestamp"] = timestamp(-3600)
                elif case == "future-error":
                    terminal["timestamp"] = timestamp(3600)
                elif case == "sidechain":
                    terminal["isSidechain"] = True
                elif case == "typed-sidechain":
                    terminal["isSidechain"] = "false"
                elif case == "missing-stop-reason":
                    terminal["message"].pop("stop_reason")
                elif case == "mismatched-error":
                    terminal["error"] = "authentication_failed"
                elif case == "generic-system-api-error":
                    terminal = {**terminal, "type": "system", "subtype": "api_error"}
                    terminal.pop("isApiErrorMessage")
                elif case == "subagent-hook":
                    failure["agent_id"] = "nested-test-agent"
                append(transcript, [terminal])
                if case == "malformed-explicit":
                    append(transcript, [{"type": "last-prompt", "sessionId": session,
                        "leafUuid": terminal["uuid"], "explicit": "true"}])
                elif case == "unknown-leaf":
                    append(transcript, [{"type": "last-prompt", "sessionId": session,
                        "leafUuid": str(uuid.uuid4()), "explicit": True}])
                if case in ("successful-tail", "explicit-rewind-to-old-error"):
                    recovered = node(session, str(uuid.uuid4()), terminal["uuid"], "assistant",
                                     [{"type": "text", "text": "Successfully recovered"}])
                    recovered["message"]["stop_reason"] = "end_turn"
                    append(transcript, [recovered])
                    if case == "explicit-rewind-to-old-error":
                        append(transcript, [{"type": "last-prompt", "sessionId": session,
                            "leafUuid": terminal["uuid"], "explicit": True}])
                elif case == "system-retry-tail":
                    append(transcript, [{"type": "system", "subtype": "api_error", "sessionId": session,
                        "uuid": str(uuid.uuid4()), "parentUuid": terminal["uuid"], "isSidechain": False,
                        "timestamp": timestamp(), "retryInMs": 1000, "retryAttempt": 1, "maxRetries": 10,
                        "error": {"type": "rate_limit"}}])
                elif case == "newer-user":
                    append(transcript, [node(session, str(uuid.uuid4()), terminal["uuid"], "user",
                        [{"type": "text", "text": "Newer foreground prompt"}], promptId=str(uuid.uuid4()))])
                elif case == "missing-state":
                    for path in (fixture.state / "claude-sessions").glob("*.json"):
                        path.unlink()
                elif case == "missing-file":
                    transcript.unlink()
                elif case == "malformed-tail":
                    with transcript.open("ab") as stream:
                        stream.write(b'{"type":"assistant","message":')
                elif case == "wrong-path":
                    other = fixture.temp / "different-transcript.jsonl"
                    other.write_bytes(transcript.read_bytes())
                    failure["transcript_path"] = str(other)
                self.hook(fixture, failure)
                self.worker(fixture)
                self.assertEqual(self.payloads(fixture), [])
                for directory in ("pending", "outbox", "sent"):
                    self.assertEqual(list((fixture.state / directory).glob("*.json")), [])
                self.assert_private_data_absent(fixture)

    def test_terminal_failure_is_not_held_by_a_previously_sent_question_tracker(self):
        fixture = self.fixture()
        session, foreground, transcript, ordinary = self.create_session(fixture)
        ask_id, call_id = str(uuid.uuid4()), "toolu_test_waiting_question"
        ask = node(session, ask_id, foreground, "assistant", [{"type": "tool_use", "name": "AskUserQuestion",
            "id": call_id, "caller": {"type": "direct"}, "input": {"questions": [{"question": "Synthetic choice?",
            "header": "Choice", "options": [{"label": "A", "description": "First"},
            {"label": "B", "description": "Second"}], "multiSelect": False}]}}])
        append(transcript, [ask])
        notice = {"hook_event_name": "Notification", "notification_type": "permission_prompt",
                  "session_id": session, "transcript_path": str(transcript), "cwd": ordinary["cwd"]}
        self.hook(fixture, notice)
        self.worker(fixture)
        self.assertEqual(len(self.payloads(fixture)), 1)
        self.assertEqual(self.payloads(fixture)[0]["tags"], ["question"])
        self.assertEqual(len(list((fixture.state / "attention-sent").glob("*.json"))), 1)
        self.assertEqual(len(list((fixture.state / "attention-pending").glob("*.json"))), 1)
        error_id = str(uuid.uuid4())
        append(transcript, [node(session, error_id, ask_id, "assistant",
            [{"type": "text", "text": PRIVATE_RAW}], isApiErrorMessage=True, error="rate_limit"),
            {"type": "last-prompt", "sessionId": session, "leafUuid": error_id}])
        failure = self.failure(ordinary)
        failure.pop("prompt_id")
        self.hook(fixture, failure)
        self.worker(fixture)
        self.assert_generic_warning(fixture, count=2)
        self.assertEqual(len(list((fixture.state / "sent").glob("*.json"))), 1)
        self.assert_private_data_absent(fixture)


if __name__ == "__main__":
    unittest.main()
