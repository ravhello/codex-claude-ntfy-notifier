"""OpenCode native event ingress uses the normal Windows durable sender."""
import json
import os
import subprocess
import unittest

import test_notifiers as contracts


@unittest.skipUnless(os.name == "nt" and contracts.WINDOWS_POWERSHELL.exists(), "Windows PowerShell required")
class OpenCodeDeliveryTests(unittest.TestCase):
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
        self.fixture.configure(watch_rollouts=False, include_thread_title=True, attention_notifications=True,
                               include_message=True, attention_priority=4, tags=["white_check_mark"])
        self.fixture.env.update(CODEX_NTFY_SERVER=f"http://127.0.0.1:{self.fixture.server.server_port}",
                                CODEX_NTFY_TOPIC="test-topic", CODEX_NTFY_TOKEN="", CODEX_NTFY_USER="",
                                CODEX_NTFY_PASSWORD="", CODEX_NTFY_NO_SPAWN="1")

    def hook(self, kind, event_id, *, preview=None, success=True, title="Chat OpenCode è 漢"):
        data = {"kind": kind, "session_id": "ses_fixture", "event_id": event_id, "title": title, "cwd": r"C:\work\xyz"}
        if preview is not None:
            data["preview"] = preview
        command = [str(contracts.WINDOWS_POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                   "-File", str(contracts.POWERSHELL_NOTIFIER), "-OpenCodeHook", "-ReadStdin"]
        process = subprocess.run(command, env=self.fixture.env,
                                 input=(json.dumps(data, ensure_ascii=False) + "\n").encode(),
                                 capture_output=True, timeout=60)
        if success:
            self.assertEqual(process.returncode, 0, (process.stdout, process.stderr))
            self.assertEqual(process.stdout.strip(), b"{}")
        else:
            self.assertNotEqual(process.returncode, 0)

    def drain(self):
        self.fixture.run_ok(self.fixture.worker_command("powershell"), timeout=60)
        with self.fixture.server.lock:
            return list(self.fixture.server.payloads)

    def test_exact_delivery_and_compact_distinct_tags(self):
        self.hook("complete", "evt_final", preview="Risposta finale è 漢")
        self.hook("complete", "evt_final", preview="Duplicate must not overwrite")
        self.hook("failure", "evt_failure", preview="PRIVATE_PROVIDER_ERROR")
        self.hook("question", "frm_question", preview="PRIVATE_QUESTION_TEXT")
        self.hook("retry", "evt_retry", success=False)
        payloads = self.drain()
        self.assertEqual(len(payloads), 3, self.fixture.state_debug())
        by_tag = {p["tags"][0]: p for p in payloads}
        self.assertTrue(by_tag["white_check_mark"]["message"].startswith("Risposta finale è 漢"))
        self.assertEqual(by_tag["warning"]["message"], "OpenCode stopped with an error.")
        self.assertEqual(by_tag["question"]["message"], "Reply needed")
        self.assertEqual(by_tag["question"]["priority"], 4)
        for p in payloads:
            self.assertEqual(p["title"], "Chat OpenCode è 漢")
            self.assertEqual(len(p["tags"]), 1)
            self.assertNotIn("click", p)
        for path in self.fixture.state.rglob("*.json"):
            self.assertNotIn("PRIVATE_", path.read_text(encoding="utf-8-sig"))

    def test_opt_out_and_disabled_attention_are_honored(self):
        self.fixture.configure(include_message=False, attention_notifications=False)
        self.hook("complete", "evt_final", preview="PRIVATE_PREVIEW")
        self.hook("question", "frm_disabled")
        payloads = self.drain()
        self.assertEqual(len(payloads), 1, self.fixture.state_debug())
        self.assertNotIn("PRIVATE_PREVIEW", json.dumps(payloads))
        for path in self.fixture.state.rglob("*.json"):
            self.assertNotIn("PRIVATE_PREVIEW", path.read_text(encoding="utf-8-sig"))

    def test_existing_outbox_with_empty_or_historical_title_uses_compact_open_code_label(self):
        self.hook("complete", "evt_untitled", title="", preview="Exact final opening")
        self.hook("question", "frm_historical", title="New session - 2026-12-17T23:31:32.000Z")
        payloads = self.drain()
        self.assertEqual(len(payloads), 2)
        self.assertEqual({p["title"] for p in payloads}, {"New session"})
        self.assertTrue(any(p["message"].startswith("Exact final opening") for p in payloads))


if __name__ == "__main__":
    unittest.main()
