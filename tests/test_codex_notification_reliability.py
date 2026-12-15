"""December Codex contracts, using isolated histories and loopback HTTP only."""
from __future__ import annotations

import base64
from contextlib import closing
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
import uuid
from unittest import mock

import test_notifiers as contracts
from test_attention_notifications import codex_call, codex_output
from notifier_test_io import read_text_shared_delete


ROOT = Path(__file__).resolve().parents[1]
PS = contracts.WINDOWS_POWERSHELL
HAS_PS = os.name == "nt" and PS.exists()
PRIVATE_ERROR = "PRIVATE_PROVIDER_ERROR token=secret /private/path \u00e9 \u6c49\u5b57"
PRIVATE_UNKNOWN_CODE = "unknown_provider_private_identifier"
ERROR_BODY = "Codex stopped with an error."
CHAT_NAME = "Current chat \u2014 \u6c49\u5b57"


def load_notifier():
    spec = importlib.util.spec_from_file_location("december_reliability_notifier", ROOT / "src/notify-ntfy.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row(kind: str, turn: str, at_ms: int, **payload) -> dict:
    return {"type": "event_msg", "timestamp": datetime.fromtimestamp(at_ms / 1000, timezone.utc).isoformat(),
            "payload": {"type": kind, "turn_id": turn, "root_turn_id": turn, **payload}}


def append(path: Path, records: list[dict]) -> None:
    with path.open("ab") as stream:
        stream.write(("\n".join(json.dumps(value, ensure_ascii=False) for value in records) + "\n").encode("utf-8"))


PS_PROBES = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RELIABILITY_SOURCE,[ref]$null,[ref]$null)
foreach($statement in $ast.EndBlock.Statements){
  if($statement -is [Management.Automation.Language.FunctionDefinitionAst]){
    . ([scriptblock]::Create($statement.Extent.Text))
  }
}
$Utf8NoBom=[Text.UTF8Encoding]::new($false)
$Utf8StrictNoBom=[Text.UTF8Encoding]::new($false,$true)
$MaxFallbackRolloutLineBytes=8*1024*1024
$script:RolloutProbeCache=@{}
function Write-JsonAtomic{throw 'state writes prohibited in parser test'}
function Write-RuntimeLog{throw 'log writes prohibited in parser test'}
function Send-NtfyEvent{throw 'HTTP prohibited in parser test'}
function Invoke-WebRequest{throw 'HTTP prohibited in parser test'}
function Invoke-RestMethod{throw 'HTTP prohibited in parser test'}
$request=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:RELIABILITY_REQUEST))|ConvertFrom-Json
$native=Get-FastRolloutProbe -Path $request.path -CandidateTurnId $request.turn -IncludeMessage $false
$script:RolloutProbeCache.Clear()
$fallback=Update-RolloutProbe -Path $request.path -IncludeMessage $false
$results=@()
foreach($probe in @($native,$fallback)){
  if(-not $probe.ok){throw ('parser failed: '+$probe.error)}
  $s=$probe.state
  $results += [pscustomobject]@{
    completed=$s.completedTurns.ContainsKey($request.turn)
    user=$s.userMessageTurns.ContainsKey($request.turn)
    final=$s.finalMessageTurns.ContainsKey($request.turn)
    error_kind=$(if($s.terminalErrorKinds.ContainsKey($request.turn)){$s.terminalErrorKinds[$request.turn]}else{''})
    started_ms=$(if($s.turnStartedUnixMs.ContainsKey($request.turn)){$s.turnStartedUnixMs[$request.turn]}else{0})
    terminal_ms=$(if($s.terminalUnixMs.ContainsKey($request.turn)){$s.terminalUnixMs[$request.turn]}else{0})
  }
}
ConvertTo-Json -InputObject $results -Depth 6 -Compress
"""

PS_TRACKER_BACKOFF = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$ProgressPreference='SilentlyContinue'
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RELIABILITY_SOURCE,[ref]$null,[ref]$null)
foreach($statement in $ast.EndBlock.Statements){
  if($statement -is [Management.Automation.Language.FunctionDefinitionAst]){. ([scriptblock]::Create($statement.Extent.Text))}
}
$Utf8NoBom=[Text.UTF8Encoding]::new($false)
$script:SentAttentionProbeBackoff=@{};$script:ProbeCount=0
function Get-AttentionRecordProbe{param($Record) $script:ProbeCount++;return New-AttentionProbeResult -ThreadId $Record.thread_id}
function Send-NtfyEvent{throw 'HTTP prohibited'}
function Write-JsonAtomic{throw 'state writes prohibited'}
$record=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:RELIABILITY_REQUEST))|ConvertFrom-Json
[void](Get-SentAttentionRecordProbe -Record $record)
[void](Get-SentAttentionRecordProbe -Record $record)
$afterRepeat=$script:ProbeCount
$record.transcript_path += '.new-binding'
[void](Get-SentAttentionRecordProbe -Record $record)
[pscustomobject]@{repeated=$afterRepeat;changed_binding=$script:ProbeCount;cache_count=$script:SentAttentionProbeBackoff.Count}|ConvertTo-Json -Compress
"""

PS_PROMOTE_PENDING = r"""
$ErrorActionPreference='Stop';$ProgressPreference='SilentlyContinue'
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RELIABILITY_SOURCE,[ref]$null,[ref]$null)
$seenFunction=$false
foreach($statement in $ast.EndBlock.Statements){
  if($statement -is [Management.Automation.Language.FunctionDefinitionAst]){
    $seenFunction=$true;. ([scriptblock]::Create($statement.Extent.Text))
  }elseif(-not $seenFunction){. ([scriptblock]::Create($statement.Extent.Text))}
}
function Send-NtfyEvent{throw 'promotion must not publish'}
function Start-DetachedWorker{throw 'promotion must not spawn'}
function Invoke-WebRequest{throw 'promotion must not publish'}
function Invoke-RestMethod{throw 'promotion must not publish'}
$script:StateDatabasePathCache=@{}
$script:ThreadDatabaseCache=@{}
$script:RolloutProbeCache=@{}
$config=Get-Config
Ensure-RuntimeDirectories
[void](Process-PendingCandidates -Config $config)
"""


class CodexNotificationReliabilityTests(unittest.TestCase):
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
        fixture.configure(idle_detection_mode="strict", idle_grace_seconds=0, idle_probe_grace_seconds=30,
                          goal_poll_seconds=0.05, watch_rollouts=False, watch_initial_replay_seconds=60,
                          suppress_technical_turns=True, include_message=True, include_thread_title=True)
        return fixture

    @staticmethod
    def implementations():
        return ["python"] + (["powershell"] if HAS_PS else [])

    def run_ok(self, fixture, command, *, timeout=60):
        try:
            result = subprocess.run(command, env=fixture.env, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            # subprocess.run has killed and reaped its owned process already.
            print(fixture.state_debug(), file=sys.stderr, flush=True)
            raise
        if result.returncode:
            self.fail(f"rc={result.returncode}\nstdout={result.stdout}\nstderr={result.stderr}\n{fixture.state_debug()}")
        return result

    def scan(self, fixture, implementation):
        command = ([str(PS), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "src/notify-ntfy.ps1"), "-ScanRollouts", "-ScanScope", "Local"]
                   if implementation == "powershell" else
                   [sys.executable, str(ROOT / "src/notify-ntfy.py"), "--scan-rollouts"])
        return self.run_ok(fixture, command)

    def worker(self, fixture, implementation):
        return self.run_ok(fixture, fixture.worker_command(implementation))

    def promote_without_delivery(self, fixture, implementation):
        if implementation == "python":
            notifier = load_notifier()
            with mock.patch.dict(os.environ, fixture.env):
                runtime = notifier.Runtime()
                config = notifier.load_config(runtime)
            with mock.patch.object(notifier.urllib.request, "urlopen", side_effect=AssertionError("promotion used HTTP")):
                notifier.process_pending(runtime, config, notifier.unix_ms())
        else:
            fixture.env["RELIABILITY_SOURCE"] = str(ROOT / "src/notify-ntfy.ps1")
            self.run_ok(fixture, [str(PS), "-NoProfile", "-NonInteractive", "-EncodedCommand",
                base64.b64encode(PS_PROMOTE_PENDING.encode("utf-16-le")).decode()])

    def payloads(self, fixture):
        with fixture.server.lock:
            return list(fixture.server.payloads)

    def create_turn(self, fixture, *, user=True):
        thread, turn = str(uuid.uuid4()), str(uuid.uuid4())
        path = fixture.write_session_meta(thread, subagent=False)
        with closing(sqlite3.connect(fixture.state_database)) as database:
            if "name" not in {value[1] for value in database.execute("PRAGMA table_info(threads)")}:
                database.execute("ALTER TABLE threads ADD COLUMN name TEXT")
            database.execute("INSERT INTO threads(id,rollout_path,source,thread_source,title,name) VALUES (?,?,?,?,?,?)",
                             (thread, str(path), "vscode", "user", "First prompt must not be used", CHAT_NAME))
            database.commit()
        started = time.time_ns() // 1_000_000 - 10_000
        records = [row("task_started", turn, started, started_at=started)]
        if user:
            records += [row("user_message", turn, started + 1, message="Genuine foreground request")]
        append(path, records)
        return thread, turn, path, started

    def finish(self, path, turn, started, *, message="Final result", error=None):
        payload = {"started_at": started, "completed_at": started + 1000,
                   "last_agent_message": message}
        if error is not None:
            payload["error"] = error
        append(path, [row("task_complete", turn, started + 1000, **payload)])

    def assert_private_error_absent(self, fixture):
        # All workers are exited before inspecting durable state.
        for path in fixture.state.rglob("*"):
            if path.is_file() and path.suffix in {".json", ".log"}:
                self.assertNotIn(PRIVATE_ERROR, read_text_shared_delete(path, errors="replace"), str(path))

    def set_goal(self, fixture, thread, status, updated):
        database_path = fixture.codex_home / "goals_1.sqlite"
        with closing(sqlite3.connect(database_path)) as database:
            database.execute("CREATE TABLE IF NOT EXISTS thread_goals (thread_id TEXT PRIMARY KEY, status TEXT, updated_at_ms INTEGER)")
            database.execute("INSERT OR REPLACE INTO thread_goals VALUES (?,?,?)", (thread, status, updated))
            database.commit()

    def test_terminal_structured_errors_are_generic_warning_once(self):
        for implementation in self.implementations():
            for kind in ("usage_limit_exceeded", "server_overloaded", PRIVATE_UNKNOWN_CODE):
                with self.subTest(implementation=implementation, kind=kind):
                    fixture = self.fixture()
                    thread, turn, path, started = self.create_turn(fixture)
                    self.finish(path, turn, started, message=None,
                                error={"message": PRIVATE_ERROR, "codex_error_info": kind})
                    self.scan(fixture, implementation)
                    self.worker(fixture, implementation)
                    payloads = self.payloads(fixture)
                    self.assertEqual(len(payloads), 1, fixture.state_debug() if len(payloads) != 1 else "")
                    self.assertEqual(payloads[0]["tags"], ["warning"])
                    self.assertEqual(payloads[0]["title"], CHAT_NAME)
                    self.assertEqual(payloads[0]["message"], ERROR_BODY)
                    self.assertNotIn(PRIVATE_ERROR, json.dumps(payloads, ensure_ascii=False))
                    self.assertNotIn(PRIVATE_UNKNOWN_CODE, json.dumps(payloads, ensure_ascii=False))
                    self.scan(fixture, implementation)
                    self.worker(fixture, implementation)
                    self.assertEqual(len(self.payloads(fixture)), 1)
                    self.assertEqual(len(list((fixture.state / "sent").glob("*.json"))), 1)
                    self.assert_private_error_absent(fixture)
                    for stored in fixture.state.rglob("*.json"):
                        self.assertNotIn(PRIVATE_UNKNOWN_CODE, read_text_shared_delete(stored))

    def test_empty_technical_completion_and_recovered_nonterminal_error_stay_quiet(self):
        for implementation in self.implementations():
            with self.subTest(implementation=implementation, case="empty-technical"):
                fixture = self.fixture()
                _thread, turn, path, started = self.create_turn(fixture, user=False)
                self.finish(path, turn, started, message=None)
                self.scan(fixture, implementation)
                self.worker(fixture, implementation)
                self.assertEqual(self.payloads(fixture), [])
            with self.subTest(implementation=implementation, case="recovered-intermediate"):
                fixture = self.fixture()
                _thread, turn, path, started = self.create_turn(fixture)
                append(path, [row("error", turn, started + 100, message=PRIVATE_ERROR,
                                  codex_error_info="server_overloaded")])
                self.scan(fixture, implementation)
                self.worker(fixture, implementation)
                self.assertEqual(self.payloads(fixture), [])
                self.finish(path, turn, started, message="Recovered final result")
                self.scan(fixture, implementation)
                self.worker(fixture, implementation)
                payloads = self.payloads(fixture)
                self.assertEqual(len(payloads), 1)
                self.assertEqual(payloads[0]["tags"], ["white_check_mark"])
                self.assertIn("Recovered final result", payloads[0]["message"])
                self.assert_private_error_absent(fixture)

    def test_stale_blocked_goal_cannot_relabel_current_success_but_current_blocked_goal_can(self):
        for implementation in self.implementations():
            for stale in (True, False):
                with self.subTest(implementation=implementation, stale=stale):
                    fixture = self.fixture()
                    thread, turn, path, started = self.create_turn(fixture)
                    self.set_goal(fixture, thread, "blocked", started - 1000 if stale else started + 500)
                    self.finish(path, turn, started)
                    self.scan(fixture, implementation)
                    self.worker(fixture, implementation)
                    payloads = self.payloads(fixture)
                    self.assertEqual(len(payloads), 1, fixture.state_debug() if len(payloads) != 1 else "")
                    self.assertEqual(payloads[0]["tags"], ["white_check_mark"] if stale else ["warning"])
                    self.assertEqual(payloads[0]["title"], CHAT_NAME)

    def test_active_goal_is_preserved_until_a_terminal_goal_update(self):
        for implementation in self.implementations():
            with self.subTest(implementation=implementation):
                fixture = self.fixture()
                thread, turn, path, started = self.create_turn(fixture)
                self.set_goal(fixture, thread, "active", started - 1000)
                self.finish(path, turn, started)
                self.scan(fixture, implementation)
                process = fixture.start_worker(implementation)
                output = None
                reason = ""
                try:
                    deadline = time.monotonic() + 60
                    while time.monotonic() < deadline and reason != "goal-active":
                        for pending in (fixture.state / "pending").glob("*.json"):
                            try:
                                value = fixture.read_live_pending_record(pending, implementation)
                            except (OSError, UnicodeError, json.JSONDecodeError):
                                continue
                            reason = value.get("gate_reason") or value.get("idle_reason") or ""
                        if process.poll() is not None:
                            break
                        time.sleep(0.05)
                finally:
                    if process.poll() is None:
                        process.terminate()
                    try:
                        output = process.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        output = process.communicate(timeout=10)
                self.assertEqual(reason, "goal-active", f"rc={process.returncode} stdout/stderr={output}\n{fixture.state_debug()}")
                self.assertEqual(self.payloads(fixture), [])
                self.set_goal(fixture, thread, "complete", started + 1500)
                self.worker(fixture, implementation)
                self.assertEqual(len(self.payloads(fixture)), 1)
                self.assertEqual(self.payloads(fixture)[0]["tags"], ["white_check_mark"])

    def test_promoted_completion_is_dropped_after_new_start_without_harming_other_threads_or_later_final(self):
        for implementation in self.implementations():
            with self.subTest(implementation=implementation):
                fixture = self.fixture()
                thread, first, path, started = self.create_turn(fixture)
                other_thread, other_turn, other_path, other_started = self.create_turn(fixture)
                self.finish(path, first, started, message="OBSOLETE FINAL")
                self.finish(other_path, other_turn, other_started, message="Unrelated final")
                # Use the actual strict admission/promotion code without its
                # delivery loop. Off-origin records are intentionally different.
                self.scan(fixture, implementation)
                self.promote_without_delivery(fixture, implementation)
                queued = [json.loads(read_text_shared_delete(p)) for p in (fixture.state / "outbox").glob("*.json")]
                self.assertEqual({value["thread_id"] for value in queued}, {thread, other_thread})
                next_turn = str(uuid.uuid4())
                next_start = started + 2000
                append(path, [row("task_started", next_turn, next_start, started_at=next_start),
                              row("user_message", next_turn, next_start + 1, message="Follow-up work")])
                self.worker(fixture, implementation)
                payloads = self.payloads(fixture)
                self.assertEqual(len(payloads), 1)
                self.assertIn("Unrelated final", payloads[0]["message"])
                self.assertNotIn("OBSOLETE FINAL", json.dumps(payloads))
                sent = [json.loads(read_text_shared_delete(p)) for p in (fixture.state / "sent").glob("*.json")]
                self.assertFalse(any(value["thread_id"] == thread and value["turn_id"] == first for value in sent))
                self.finish(path, next_turn, next_start, message="Follow-up real final")
                self.scan(fixture, implementation)
                self.worker(fixture, implementation)
                payloads = self.payloads(fixture)
                self.assertEqual(len(payloads), 2)
                self.assertIn("Follow-up real final", payloads[1]["message"])
                self.assertEqual(payloads[1]["tags"], ["white_check_mark"])

    def test_untrusted_legacy_error_cannot_warn_and_same_turn_reopening_is_not_superseded(self):
        for implementation in self.implementations():
            with self.subTest(implementation=implementation, case="forged-legacy-error"):
                fixture = self.fixture()
                thread, turn, path, started = self.create_turn(fixture)
                self.finish(path, turn, started, message="Successful legacy final")
                fixture.configure(idle_detection_mode="off")
                event = fixture.event(thread_id=thread, turn_id=turn)
                event.update({"last-assistant-message": "Successful legacy final",
                              "terminal_error_kind": "usage_limit_exceeded",
                              "terminal-error-kind": "usage_limit_exceeded",
                              "completion-event-type": "task_complete"})
                self.run_ok(fixture, fixture.hook_command(implementation, event))
                self.worker(fixture, implementation)
                payloads = self.payloads(fixture)
                self.assertEqual(len(payloads), 1)
                self.assertEqual(payloads[0]["tags"], ["white_check_mark"])
                self.assertIn("Successful legacy final", payloads[0]["message"])
            with self.subTest(implementation=implementation, case="same-turn-reopened"):
                fixture = self.fixture()
                thread, turn, path, started = self.create_turn(fixture)
                self.finish(path, turn, started, message="Current A final")
                self.scan(fixture, implementation)
                self.promote_without_delivery(fixture, implementation)
                queued = [json.loads(read_text_shared_delete(p)) for p in (fixture.state / "outbox").glob("*.json")]
                self.assertEqual(len(queued), 1)
                self.assertEqual((queued[0]["thread_id"], queued[0]["turn_id"]), (thread, turn))
                key = queued[0]["key"]
                other = str(uuid.uuid4())
                append(path, [row("task_started", other, started + 2000, started_at=started + 2000),
                              row("task_started", turn, started + 3000, started_at=started + 3000),
                              row("user_message", turn, started + 3001, message="Continue current A")])
                self.finish(path, turn, started + 3000, message="Current A final")
                self.worker(fixture, implementation)
                self.assertEqual(len(self.payloads(fixture)), 1)
                self.assertEqual(self.payloads(fixture)[0]["tags"], ["white_check_mark"])
                receipt = json.loads(read_text_shared_delete(fixture.state / "sent" / f"{key}.json"))
                self.assertEqual((receipt["thread_id"], receipt["turn_id"], receipt["key"]), (thread, turn, key))

    def test_terminal_error_and_time_evidence_match_python_native_and_fallback_probes(self):
        notifier = load_notifier()
        cases = (({"message": PRIVATE_ERROR, "codex_error_info": "usage_limit_exceeded"}, "usage_limit_exceeded"),
                 ({"message": PRIVATE_ERROR, "codex_error_info": {"type": "server_overloaded"}}, "terminal_error"),
                 ({"message": PRIVATE_ERROR, "codex_error_info": None}, "terminal_error"),
                 ({"message": PRIVATE_ERROR, "codex_error_info": PRIVATE_UNKNOWN_CODE}, "terminal_error"),
                 ({"message": PRIVATE_ERROR}, ""),
                 ({"message": PRIVATE_ERROR, "codex_error_info": 42}, ""))
        for error, expected_kind in cases:
            with self.subTest(error_info_type=type(error.get("codex_error_info")).__name__, expected=expected_kind):
                fixture = self.fixture()
                thread, turn, path, started = self.create_turn(fixture)
                self.finish(path, turn, started, message=None, error=error)
                runtime = SimpleNamespace(codex_home=fixture.codex_home, sqlite_home=fixture.codex_home)
                record = {"thread_id": thread, "turn_id": turn, "session_codex_home": str(fixture.codex_home),
                          "session_sqlite_home": str(fixture.codex_home)}
                with mock.patch.object(notifier.urllib.request, "urlopen", side_effect=AssertionError("pure parser used HTTP")):
                    probe = notifier.update_idle_probe(runtime, record, False)
                self.assertTrue(probe["candidate_completed"])
                self.assertTrue(probe["candidate_user_message"])
                self.assertEqual(probe["candidate_final_message"], bool(expected_kind))
                self.assertEqual(probe["candidate_terminal_error_kind"], expected_kind)
                self.assertEqual(probe["candidate_started_unix_ms"], started)
                self.assertEqual(probe["candidate_terminal_unix_ms"], started + 1000)
                self.assertNotIn(PRIVATE_ERROR, json.dumps(probe, ensure_ascii=False))
                self.assertNotIn(PRIVATE_UNKNOWN_CODE, json.dumps(probe, ensure_ascii=False))
                if HAS_PS:
                    fixture.env.update(RELIABILITY_SOURCE=str(ROOT / "src/notify-ntfy.ps1"),
                        RELIABILITY_REQUEST=base64.b64encode(json.dumps({"path": str(path), "turn": turn}).encode()).decode())
                    result = self.run_ok(fixture, [str(PS), "-NoProfile", "-NonInteractive", "-EncodedCommand",
                        base64.b64encode(PS_PROBES.encode("utf-16-le")).decode()], timeout=60)
                    # The request is supplied as environment metadata, never a
                    # private question/error body or shell-expanded argument.
                    probes = json.loads(result.stdout)
                    self.assertEqual(len(probes), 2)
                    for value in probes:
                        self.assertTrue(value["completed"] and value["user"])
                        self.assertEqual(value["final"], bool(expected_kind))
                        self.assertEqual(value["error_kind"], expected_kind)
                        self.assertEqual(value["started_ms"], started)
                        self.assertEqual(value["terminal_ms"], started + 1000)

    def test_sent_unknown_attention_tracker_is_backed_off_without_delaying_new_questions(self):
        fixture = self.fixture()
        thread, turn, path, _started = self.create_turn(fixture)
        call = "call_tracker_" + uuid.uuid4().hex
        append(path, [codex_call(turn, call), codex_output(turn, call)])
        notifier = load_notifier()
        with mock.patch.dict(os.environ, fixture.env):
            runtime = notifier.Runtime()
            config = notifier.load_config(runtime)
        probe = notifier.codex_attention_state(path, thread)
        self.assertEqual(probe["state"], "waiting")
        notifier.enqueue_attention(runtime, probe, config)
        notifier.process_attention_pending(runtime, config, notifier.unix_ms())
        self.assertEqual(len(self.payloads(fixture)), 1)
        key = notifier.attention_key("codex", thread, turn, call)
        tracker = runtime.attention_pending / f"{key}.json"
        receipt = runtime.attention_sent / f"{key}.json"
        receipt_bytes = receipt.read_bytes()
        with path.open("ab") as stream:
            stream.write(b'{"type":"response_item","payload":')
        # A first successful send can itself warm the sent-only backoff. Move
        # the logical clock past that window, without a wall-clock sleep.
        now = notifier.unix_ms() + 30_001
        with mock.patch.object(notifier, "codex_attention_state", wraps=notifier.codex_attention_state) as read_probe:
            first_due = notifier.process_attention_pending(runtime, config, now)
            second_due = notifier.process_attention_pending(runtime, config, now + 1)
            self.assertEqual(read_probe.call_count, 1, "unchanged unknown sent tracker reparsed on a hot pass")
        self.assertIsNone(first_due)
        self.assertIsNone(second_due)
        self.assertGreaterEqual(runtime.attention_backoff[tracker.name][2], now + 30_000)
        self.assertEqual(notifier.attention_delivery_counts(runtime), {"pending": 0, "waiting": 1})
        self.assertEqual(receipt.read_bytes(), receipt_bytes)
        self.assertEqual(len(self.payloads(fixture)), 1)
        new_thread, new_turn, new_path, _ = self.create_turn(fixture)
        new_call = "call_fresh_" + uuid.uuid4().hex
        append(new_path, [codex_call(new_turn, new_call), codex_output(new_turn, new_call)])
        notifier.enqueue_attention(runtime, notifier.codex_attention_state(new_path, new_thread), config)
        notifier.process_attention_pending(runtime, config, now + 2)
        self.assertEqual(len(self.payloads(fixture)), 2, "sent-tracker backoff delayed a new unsent question")
        if HAS_PS:
            value = json.loads(read_text_shared_delete(tracker))
            fixture.env.update(RELIABILITY_SOURCE=str(ROOT / "src/notify-ntfy.ps1"),
                RELIABILITY_REQUEST=base64.b64encode(json.dumps(value).encode()).decode())
            result = self.run_ok(fixture, [str(PS), "-NoProfile", "-NonInteractive", "-EncodedCommand",
                base64.b64encode(PS_TRACKER_BACKOFF.encode("utf-16-le")).decode()])
            self.assertEqual(json.loads(result.stdout), {"repeated": 1, "changed_binding": 2, "cache_count": 2})


if __name__ == "__main__":
    unittest.main()
