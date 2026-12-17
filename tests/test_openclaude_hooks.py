"""Native OpenClaude hook shapes against Windows PowerShell and loopback ntfy."""

from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess
import unittest
import uuid

import test_notifiers as contracts
from notifier_test_io import read_text_shared_delete


ROOT = Path(__file__).resolve().parents[1]
PS = contracts.WINDOWS_POWERSHELL
HAS_PS = os.name == "nt" and PS.exists()
PRIVATE_PROMPT = "PRIVATE_SYNTHETIC_PROMPT never include this in a notification"
PRIVATE_PROVIDER_ERROR = "PRIVATE_SYNTHETIC_PROVIDER_ERROR token=example"
PRIVATE_QUESTION = "PRIVATE_SYNTHETIC_QUESTION never forward question contents"
FINAL = "Risposta finale verificata, con caratteri accenti \u00e8 e Unicode \u6c49\u5b57."
TITLE = "Titolo corrente della chat"


def ident() -> str:
    return str(uuid.uuid4())


def short_windows_path(path: Path) -> Path:
    """Return a real existing 8.3 spelling when enabled on this NTFS volume."""
    get_short = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
    get_short.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong)
    get_short.restype = ctypes.c_ulong
    value = str(path)
    required = get_short(value, None, 0)
    if not required:
        return path
    result = ctypes.create_unicode_buffer(required)
    length = get_short(value, result, required)
    return Path(result.value) if 0 < length < required else path


def append(path: Path, *records: dict) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def row(session, key, parent, kind, **properties):
    return {"type": kind, "sessionId": session, "uuid": key, "parentUuid": parent,
            "isSidechain": False, "timestamp": datetime.now(timezone.utc).isoformat(), **properties}


def text(value):
    return {"type": "text", "text": value}


def user(session, key, parent, prompt, value):
    return row(session, key, parent, "user", promptId=prompt,
               message={"role": "user", "content": value})


def assistant(session, key, parent, content, *, stop_reason="end_turn", **properties):
    return row(session, key, parent, "assistant",
               message={"role": "assistant", "content": content, "stop_reason": stop_reason}, **properties)


@unittest.skipUnless(HAS_PS, "OpenClaude hook integration requires Windows PowerShell 5.1")
class OpenClaudeHookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        contracts.NotifierContractTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        contracts.NotifierContractTests.tearDownClass()

    def setUp(self):
        self.fixture = contracts.NotifierContractTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.fixture.configure(idle_detection_mode="strict", idle_grace_seconds=0,
                               watch_rollouts=False, include_message=True,
                               include_thread_title=True, goal_poll_seconds=0.1,
                               attention_notifications=True, attention_priority=4)
        self.profile = self.fixture.temp / "OpenClaude isolated profile"
        for key in tuple(self.fixture.env):
            if key.upper().startswith(("CODEX_NTFY_", "NTFY_")) or key.upper() in {
                "CODEX_SQLITE_HOME", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                "CLAUDE_CONFIG_DIR", "OPENCLAUDE_HOME", "BASH_ENV", "ENV",
            }:
                self.fixture.env.pop(key)
        self.fixture.env.update(CODEX_NTFY_CONFIG=str(self.fixture.config),
                                CODEX_NTFY_STATE_DIR=str(self.fixture.state),
                                CODEX_NTFY_SERVER=f"http://127.0.0.1:{self.fixture.server.server_port}",
                                CODEX_NTFY_TOPIC="test-topic", CODEX_NTFY_NO_SPAWN="1",
                                NO_PROXY="127.0.0.1,localhost,::1",
                                CLAUDE_CONFIG_DIR=str(self.profile))

    def session(self, *, session=None):
        session = session or ident()
        path = self.profile / "projects" / "isolated-project" / f"{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        return {"session_id": session, "transcript_path": str(path), "cwd": str(self.fixture.temp)}, path

    def hook(self, common, event, *, keep_pipe_open=False, extra_env=None, **fields):
        path = ROOT / "src" / "notify-ntfy.ps1"
        command = [str(PS), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                   str(path), "-OpenClaudeHook", "-OpenClaudeHome", str(self.profile), "-ReadStdin"]
        data = (json.dumps({**common, "hook_event_name": event, **fields}, ensure_ascii=False) + "\n").encode()
        env = {**self.fixture.env, **(extra_env or {})}
        if keep_pipe_open:
            with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as process:
                try:
                    process.stdin.write(data)
                    process.stdin.flush()
                    # The native interactive hook leaves this OS pipe open.
                    # Waiting for the process before EOF catches any ReadToEnd().
                    process.wait(timeout=45)
                    stdout, stderr = process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate(timeout=10)
                    self.fail("OpenClaude did not ACK its JSON line before EOF")
                rc = process.returncode
        else:
            result = subprocess.run(command, env=env, input=data, capture_output=True, timeout=60)
            rc, stdout, stderr = result.returncode, result.stdout, result.stderr
        self.assertEqual(rc, 0, f"{event}: stdout={stdout!r}; stderr={stderr!r}\n{self.fixture.state_debug() if rc else ''}")
        self.assertEqual(stdout.strip(), b"{}", (event, stdout, stderr))
        for marker in (PRIVATE_PROMPT, PRIVATE_PROVIDER_ERROR, PRIVATE_QUESTION):
            self.assertNotIn(marker.encode(), stdout + stderr)

    def drain(self):
        result = subprocess.run(self.fixture.worker_command("powershell"), env=self.fixture.env,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(result.returncode, 0,
                         f"{result.stdout}\n{result.stderr}\n{self.fixture.state_debug() if result.returncode else ''}")
        return self.payloads()

    def payloads(self):
        with self.fixture.server.lock:
            return list(self.fixture.server.payloads)

    def debug(self):
        state = []
        for path in (self.fixture.state / "claude-sessions").glob("*.json"):
            data = json.loads(read_text_shared_delete(path, errors="replace"))
            state.append({
                key: (bool(data.get(key)) if key.endswith(("_id", "_witness")) or key in {"arm", "stop_cursor"}
                      else data.get(key))
                for key in ("kind", "arm", "armed_at", "managed_skip", "previous_foreground", "prompt_witness",
                            "stop_kind", "stop_id", "stop_at", "stop_witness", "stop_cursor")
            })
        return f"{self.fixture.state_debug()}\nOpenClaude state: {state}"

    def submit(self, common, path, *, prompt=PRIVATE_PROMPT, parent=None, extra_env=None, keep_pipe_open=False):
        self.hook(common, "UserPromptSubmit", prompt=prompt, extra_env=extra_env, keep_pipe_open=keep_pipe_open)
        foreground, prompt_id = ident(), ident()
        append(path, user(common["session_id"], foreground, parent, prompt_id, prompt))
        return foreground, prompt_id

    def stop(self, common, body, *, active=False, **fields):
        self.hook(common, "Stop", stop_hook_active=active, last_assistant_message=body, **fields)

    def idle(self, common, **fields):
        self.hook(common, "Notification", notification_type="idle_prompt",
                  message="Claude is waiting for your input", **fields)

    def assert_private_markers_absent(self):
        for marker in (PRIVATE_PROMPT, PRIVATE_PROVIDER_ERROR, PRIVATE_QUESTION):
            self.assertNotIn(marker, json.dumps(self.payloads(), ensure_ascii=False))
            for path in self.fixture.state.rglob("*"):
                if path.is_file() and path.suffix in {".json", ".log"}:
                    self.assertNotIn(marker, read_text_shared_delete(path, errors="replace"), path.name)

    def test_native_line_without_eof_stop_and_idle_deduplicate_the_exact_final(self):
        common, path = self.session()
        session = common["session_id"]
        foreground, _prompt = self.submit(common, path, keep_pipe_open=True)
        result = ident()
        append(path, assistant(session, result, foreground, [text(FINAL)]),
               {"type": "custom-title", "sessionId": session, "customTitle": TITLE})
        self.stop(common, FINAL, active=True, keep_pipe_open=True)
        self.assertEqual(self.drain(), [], "Stop is not an authoritative end of the OpenClaude query")
        summary = ident()
        append(path, row(session, summary, result, "system", subtype="stop_hook_summary",
                         preventedContinuation=False, hookErrors=[]),
               row(session, ident(), summary, "system", subtype="turn_duration", durationMs=31000))
        self.idle(common)
        self.idle(common)
        payloads = self.drain()
        self.assertEqual(len(payloads), 1, self.debug() if len(payloads) != 1 else "")
        self.assertEqual(payloads[0]["tags"], ["white_check_mark"])
        self.assertEqual(payloads[0]["title"], TITLE)
        self.assertTrue(payloads[0]["message"].startswith(FINAL), payloads[0]["message"])
        self.assertFalse(payloads[0].get("click"), "an OpenClaude session is not a Codex task link")
        self.stop(common, FINAL)
        self.idle(common)
        self.assertEqual(self.drain(), payloads)
        self.assert_private_markers_absent()

    def test_stop_candidate_cannot_survive_new_foreground_or_forge_terminal_evidence(self):
        common, path = self.session()
        session = common["session_id"]
        foreground, _prompt = self.submit(common, path)
        obsolete = ident()
        append(path, assistant(session, obsolete, foreground, [text("Intermediate answer")]))
        self.stop(common, "Intermediate answer")
        second, _prompt = self.submit(common, path, parent=obsolete, prompt="Real follow-up")
        self.idle(common)
        current = ident()
        append(path, assistant(session, current, second, [text(FINAL)]))
        self.stop(common, "Wrong old answer", agent_id=ident())
        self.stop({**common, "session_id": ident()}, FINAL)
        self.idle(common)
        self.assertEqual(self.drain(), [])
        self.stop(common, FINAL)
        self.idle(common)
        payloads = self.drain()
        self.assertEqual(len(payloads), 1, self.fixture.state_debug() if len(payloads) != 1 else "")
        self.assertTrue(payloads[0]["message"].startswith(FINAL))
        self.assertNotIn("Intermediate answer", payloads[0]["message"])

    def test_delivery_rechecks_transcript_and_drops_an_already_queued_stale_turn(self):
        common, path = self.session()
        session = common["session_id"]
        before, _prompt = self.submit(common, path)
        old = ident()
        append(path, assistant(session, old, before, [text("Stale queued response")]))
        self.stop(common, "Stale queued response")
        self.idle(common)
        self.assertEqual(len(list((self.fixture.state / "outbox").glob("*.json"))), 1)
        self.assertEqual(self.payloads(), [])
        current, _prompt = self.submit(common, path, parent=old, prompt="Real new turn")
        self.assertEqual(self.drain(), [], "new prompt starts before HTTP; old ready notification must not escape")
        append(path, assistant(session, ident(), current, [text(FINAL)]))
        self.stop(common, FINAL)
        self.idle(common)
        payloads = self.drain()
        self.assertEqual(len(payloads), 1, self.fixture.state_debug() if len(payloads) != 1 else "")
        self.assertTrue(payloads[0]["message"].startswith(FINAL))

    def test_idle_cannot_reuse_a_native_stop_before_the_stop_hook_continuation(self):
        common, path = self.session()
        session = common["session_id"]
        foreground, prompt_id = self.submit(common, path)
        intermediate, injected = ident(), ident()
        append(path, assistant(session, intermediate, foreground, [text("Intermediate answer")]))
        self.stop(common, "Intermediate answer")
        append(path, {**user(session, injected, intermediate, prompt_id, "Continue the task"), "isMeta": True},
               assistant(session, ident(), injected, [text(FINAL)]))
        self.idle(common)
        self.assertEqual(self.drain(), [], "idle alone must not match an earlier candidate's assistant UUID")
        self.stop(common, FINAL, active=True)
        self.idle(common)
        payloads = self.drain()
        self.assertEqual(len(payloads), 1, self.fixture.state_debug() if len(payloads) != 1 else "")
        self.assertTrue(payloads[0]["message"].startswith(FINAL))

    def test_explicit_background_work_never_proves_completion_on_idle_hint(self):
        common, path = self.session()
        session = common["session_id"]
        foreground, prompt_id = self.submit(common, path)
        tool, result = ident(), ident()
        call_id = "toolu_test_" + uuid.uuid4().hex
        append(path, assistant(session, tool, foreground, [{
            "type": "tool_use", "name": "Agent", "id": call_id, "input": {"run_in_background": True},
        }], stop_reason="tool_use"), user(session, result, tool, prompt_id, [{
            "type": "tool_result", "tool_use_id": call_id, "content": "Synthetic background launch ACK",
        }]), assistant(session, ident(), result, [text(FINAL)]))
        self.stop(common, FINAL)
        self.idle(common)
        self.assertEqual(self.drain(), [], "UI idle does not prove the background work is complete")

    def test_native_blocking_stop_summary_keeps_intermediate_completion_silent(self):
        common, path = self.session()
        session = common["session_id"]
        foreground, _prompt = self.submit(common, path)
        result = ident()
        append(path, assistant(session, result, foreground, [text(FINAL)]))
        self.stop(common, FINAL)
        append(path, row(session, ident(), result, "system", subtype="stop_hook_summary",
                         preventedContinuation=True, hookErrors=[]))
        self.idle(common)
        self.assertEqual(self.drain(), [], "a blocking native Stop verdict is not a completion")

    def test_permission_requires_real_unanswered_question_and_the_turn_can_still_finish(self):
        common, path = self.session()
        session = common["session_id"]
        foreground, prompt_id = self.submit(common, path)
        self.hook(common, "Notification", notification_type="permission_prompt", message="Generic Bash permission")
        self.assertEqual(self.drain(), [])
        ask_id, call_id = ident(), "toolu_test_" + uuid.uuid4().hex
        ask = {"type": "tool_use", "name": "AskUserQuestion", "id": call_id, "input": {"questions": [{
            "question": PRIVATE_QUESTION, "header": "Choice", "multiSelect": False,
            "options": [{"label": "A", "description": "First"}, {"label": "B", "description": "Second"}],
        }]}}
        append(path, assistant(session, ask_id, foreground, [ask], stop_reason="tool_use"))
        self.hook(common, "Notification", notification_type="permission_prompt", message=PRIVATE_QUESTION)
        self.hook(common, "Notification", notification_type="permission_prompt", message=PRIVATE_QUESTION)
        payloads = self.drain()
        self.assertEqual(len(payloads), 1, self.fixture.state_debug() if len(payloads) != 1 else "")
        self.assertEqual(payloads[0]["tags"], ["question"])
        self.assertEqual(payloads[0]["priority"], 4)
        self.assertEqual(payloads[0]["message"], "Reply needed")
        # A new hook process can see the same unresolved tool after a resume;
        # replay the event after the durable attention receipt exists.
        self.hook(common, "Notification", notification_type="permission_prompt", message=PRIVATE_QUESTION)
        self.assertEqual(self.drain(), payloads)
        answer = ident()
        append(path, user(session, answer, ask_id, prompt_id, [
            {"type": "tool_result", "tool_use_id": call_id, "content": "A"},
        ]), assistant(session, ident(), answer, [text(FINAL)]))
        self.stop(common, FINAL, active=True)
        self.idle(common)
        payloads = self.drain()
        self.assertEqual([msg["tags"] for msg in payloads], [["question"], ["white_check_mark"]], self.fixture.state_debug())
        self.assertTrue(payloads[1]["message"].startswith(FINAL))
        self.assert_private_markers_absent()

    def test_verified_stock_error_is_generic_while_managed_recovery_and_seed_stay_silent(self):
        managed = {"CODEX_NTFY_AUDNCODE_RECOVERY_MARKER": str(self.fixture.temp / "absent-managed-marker.json")}
        for managed_env in (managed, {}):
            with self.subTest(managed=bool(managed_env)):
                common, path = self.session()
                session = common["session_id"]
                foreground, _prompt = self.submit(common, path, extra_env=managed_env)
                error = ident()
                append(path, assistant(session, error, foreground, [text(PRIVATE_PROVIDER_ERROR)],
                                       stop_reason="stop_sequence", isApiErrorMessage=True, error="rate_limit"))
                self.hook(common, "StopFailure", error="rate_limit", error_details=PRIVATE_PROVIDER_ERROR,
                          last_assistant_message=PRIVATE_PROVIDER_ERROR, extra_env=managed_env)
                self.assertEqual(self.drain(), [], "failure callback alone is not terminal for the user")
                self.idle(common, extra_env=managed_env)
                payloads = self.drain()
                self.assertEqual(len(payloads), 0 if managed_env else 1, self.fixture.state_debug())
                if not managed_env:
                    self.assertEqual(payloads[0]["tags"], ["warning"])
                    self.assertEqual(payloads[0]["message"], "OpenClaude stopped with an error.")
        common, path = self.session()
        foreground, _prompt = self.submit(common, path, prompt="Bootstrap synthetic context", extra_env=managed)
        append(path, assistant(common["session_id"], ident(), foreground, [text("CONTEXT READY")]))
        self.stop(common, "CONTEXT READY", extra_env=managed)
        self.idle(common, extra_env=managed)
        self.assertEqual(len(self.drain()), 1, "bootstrap is not a completion")
        self.assert_private_markers_absent()

    def test_installer_is_opt_in_idempotent_and_preserves_a_foreign_stop_guard(self):
        # This is an isolated profile, not the user's OpenClaude configuration.
        self.profile.mkdir(parents=True, exist_ok=True)
        settings = self.profile / "settings.json"
        foreign = {"type": "command", "command": "echo other-stop-guard", "shell": "bash"}
        original = {"additional_fixture_setting": {"enabled": True}, "hooks": {"Stop": [
            {"hooks": [foreign]},
        ]}}
        settings.write_text(json.dumps(original), encoding="utf-8")
        install = [str(PS), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                   str(ROOT / "install-openclaude.ps1"), "-OpenClaudeHome", str(self.profile),
                   "-NotifierPath", str(ROOT / "src" / "notify-ntfy.ps1")]

        def installer(*args, expected=0):
            result = subprocess.run([*install, *args], env=self.fixture.env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            if expected == 0:
                self.assertEqual(result.returncode, 0, f"{result.stdout}\n{result.stderr}")
            else:
                self.assertNotEqual(result.returncode, 0, f"{result.stdout}\n{result.stderr}")
            return json.loads(settings.read_text(encoding="utf-8-sig"))

        first = installer()
        self.assertEqual(first["additional_fixture_setting"], original["additional_fixture_setting"])
        self.assertIn(foreign, [hook for group in first["hooks"]["Stop"] for hook in group["hooks"]])
        for event in ("UserPromptSubmit", "Stop", "StopFailure", "Notification"):
            owned = [handler for group in first["hooks"][event] for handler in group["hooks"]
                     if "-OpenClaudeHook" in handler["command"]]
            self.assertEqual(len(owned), 1, event)
            command = shlex.split(owned[0]["command"])
            registered_profile = Path(command[command.index("-OpenClaudeHome") + 1])
            registered_runtime = Path(command[command.index("-File") + 1])
            # Hosted Windows often gives tempfile RUNNER~1 while the
            # installer expands the same directory to its long NTFS name.
            self.assertTrue(registered_profile.samefile(self.profile), event)
            self.assertTrue(registered_runtime.samefile(ROOT / "src" / "notify-ntfy.ps1"), event)
            self.assertIn("-ReadStdin", owned[0]["command"], event)
        self.assertTrue(any(group.get("matcher") == "idle_prompt|permission_prompt"
                            for group in first["hooks"]["Notification"]))
        # OpenClaude executes this string with Git Bash on Windows. Do not
        # confuse the WSL bash.exe launcher with Git Bash. If Git Bash is
        # present, prove the exact stored command forwards stdin, not just
        # that the quoted JSON looks right.
        git_bash = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
        if git_bash.is_file():
            native = next(handler for group in first["hooks"]["UserPromptSubmit"] for handler in group["hooks"]
                          if "-OpenClaudeHook" in handler["command"])
            self.assertEqual(native["shell"], "bash")
            common, path = self.session()
            alias_profile = short_windows_path(self.profile)
            self.assertTrue(alias_profile.samefile(self.profile))
            # Exercise the native profile environment AND transcript path
            # with a real alternate spelling when Windows assigns one.
            relative = path.relative_to(self.profile)
            native_env = {**self.fixture.env, "CLAUDE_CONFIG_DIR": str(alias_profile)}
            common["transcript_path"] = str(alias_profile / relative)
            document = {**common, "hook_event_name": "UserPromptSubmit", "prompt": PRIVATE_PROMPT}
            result = subprocess.run([str(git_bash), "-c", native["command"]], env=native_env,
                                    capture_output=True, input=(json.dumps(document) + "\n").encode(), timeout=60)
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            self.assertEqual(result.stdout.strip(), b"{}", result.stderr)
            self.assertTrue(list((self.fixture.state / "claude-sessions").glob("*.json")),
                            "the native registered command did not arm a turn")
        self.assertEqual(installer(), first)
        self.assertEqual(installer("-Uninstall"), original)
        disabled = {**original, "disableAllHooks": True}
        settings.write_text(json.dumps(disabled), encoding="utf-8")
        original_bytes = settings.read_bytes()
        self.assertEqual(installer(expected=1), disabled)
        self.assertEqual(settings.read_bytes(), original_bytes)


if __name__ == "__main__":
    unittest.main()
