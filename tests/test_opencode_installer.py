"""The Windows OpenCode plugin installer touches only its exact global plugin."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PS = Path(os.environ.get("WINDIR", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


@unittest.skipUnless(os.name == "nt" and PS.is_file(), "Windows PowerShell 5.1")
class OpenCodeInstallerTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="opencode-ntfy-install-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root / "isolated user"
        self.config = self.home / ".config" / "opencode"
        self.config.mkdir(parents=True)
        self.config_file = self.config / "opencode.jsonc"
        self.config_before = b'{\n  // unrelated settings\n  "plugins": ["an-unrelated-plugin"],\n}\n'
        self.config_file.write_bytes(self.config_before)
        self.plugin = self.config / "plugins" / "codex-ntfy-notifier.js"
        self.foreign = self.plugin.parent / "foreign.js"
        self.foreign.parent.mkdir()
        self.foreign.write_bytes(b'export default { id: "foreign", setup() {} }\n')
        self.fixture_repo = self.root / "source checkout"
        self.fixture_source = self.fixture_repo / "src" / "opencode-ntfy.js"
        self.fixture_source.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / "install-opencode.ps1", self.fixture_repo / "install-opencode.ps1")
        self.source_bytes = b'export default { id: "codex-ntfy-notifier", setup() {} }\n'
        self.fixture_source.write_bytes(self.source_bytes)
        self.runtime = self.home / ".codex" / "notify-ntfy.ps1"
        self.runtime.parent.mkdir()
        self.runtime.write_text("param([switch]$OpenCodeHook, [switch]$ReadStdin)\n", encoding="utf-8")
        self.env = {**os.environ, "USERPROFILE": str(self.home)}
        for key in ("XDG_CONFIG_HOME", "OPENCODE_CONFIG_DIR"):
            self.env.pop(key, None)

    def run_installer(self, *args, expected=0, env=None):
        result = subprocess.run(
            [str(PS), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
             str(self.fixture_repo / "install-opencode.ps1"), *args],
            env=self.env if env is None else env, text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertEqual(self.config_file.read_bytes(), self.config_before)
        self.assertEqual(self.foreign.read_bytes(), b'export default { id: "foreign", setup() {} }\n')
        return result

    def test_exact_plugin_install_idempotence_uninstall_and_foreign_collision(self):
        self.run_installer("-WhatIf")
        self.assertFalse(self.plugin.exists())
        self.run_installer()
        self.assertEqual(self.plugin.read_bytes(), self.source_bytes)
        version = self.plugin.stat().st_mtime_ns
        self.run_installer()
        self.assertEqual(self.plugin.stat().st_mtime_ns, version)
        self.run_installer("-Uninstall")
        self.assertFalse(self.plugin.exists())
        self.run_installer("-Uninstall")
        self.plugin.write_bytes(b"not managed\n")
        self.run_installer(expected=1)
        self.run_installer("-Uninstall", expected=1)
        self.assertEqual(self.plugin.read_bytes(), b"not managed\n")
        self.assertEqual(sorted(p.name for p in self.plugin.parent.iterdir()), [self.plugin.name, self.foreign.name])

    def test_respects_config_override_and_refuses_unsupported_runtime(self):
        override = self.root / "another config"
        environment = {**self.env, "OPENCODE_CONFIG_DIR": str(override)}
        self.runtime.write_text("param([switch]$ReadStdin)\n", encoding="utf-8")
        self.run_installer(expected=1, env=environment)
        self.assertFalse(override.exists())
        self.runtime.write_text("param([switch]$OpenCodeHook, [switch]$ReadStdin)\n", encoding="utf-8")
        self.run_installer(env=environment)
        target = override / "plugins" / self.plugin.name
        self.assertEqual(target.read_bytes(), self.source_bytes)
        self.assertFalse(self.plugin.exists())
        self.run_installer("-Uninstall", env=environment)
        self.assertFalse(target.exists())

    def test_explicit_previous_digest_upgrades_once_and_preserves_exact_acl(self):
        previous = b'export default { id: "codex-ntfy-notifier", setup() { /* prior release fixture */ } }\n'
        self.plugin.write_bytes(previous)
        authorized = hashlib.sha256(previous).hexdigest().upper()
        digest_arg = ("-ExpectedPreviousPluginSha256", authorized)

        def native_acl(command):
            result = subprocess.run(
                [str(PS), "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference='Stop';" + command],
                env={**self.env, "FIXTURE_PLUGIN": str(self.plugin)}, text=True, capture_output=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout.strip()

        read_acl = (
            "$sections=[Security.AccessControl.AccessControlSections]::Access -bor "
            "[Security.AccessControl.AccessControlSections]::Owner -bor [Security.AccessControl.AccessControlSections]::Group;"
            "$acl=[IO.File]::GetAccessControl($env:FIXTURE_PLUGIN,$sections);"
        )
        dump_acl = "[Convert]::ToBase64String($acl.GetSecurityDescriptorBinaryForm());"
        before_acl = native_acl(read_acl + dump_acl)
        self.run_installer("-WhatIf", *digest_arg)
        self.run_installer("-ExpectedPreviousPluginSha256", "0" * 64, expected=1)
        self.run_installer("-Uninstall", *digest_arg, expected=1)
        self.assertEqual(self.plugin.read_bytes(), previous)
        self.assertEqual(native_acl(read_acl + dump_acl), before_acl)

        # Match the ordinary deployed case where the plugin inherits the
        # profile directory's ACL, then exercise the protected case below.
        self.run_installer(*digest_arg)
        self.assertEqual(self.plugin.read_bytes(), self.source_bytes)
        self.assertEqual(native_acl(read_acl + dump_acl), before_acl)
        self.plugin.write_bytes(previous)

        # A non-default protected descriptor must survive exactly, rather
        # than inheriting the directory's default ACL on the new file.
        protected_acl = native_acl(
            read_acl + "$acl.SetAccessRuleProtection($true,$true);[IO.File]::SetAccessControl($env:FIXTURE_PLUGIN,$acl);"
            + read_acl + "if(-not $acl.AreAccessRulesProtected){throw 'fixture ACL did not become protected'};" + dump_acl
        )
        self.run_installer(*digest_arg)
        self.assertEqual(self.plugin.read_bytes(), self.source_bytes)
        self.assertEqual(native_acl(read_acl + dump_acl), protected_acl)
        installed_time = self.plugin.stat().st_mtime_ns
        self.run_installer(*digest_arg)
        self.assertEqual(self.plugin.stat().st_mtime_ns, installed_time)
        self.assertEqual(sorted(p.name for p in self.plugin.parent.iterdir()), [self.plugin.name, self.foreign.name])

    def test_refuses_linked_plugin_container_without_touching_target(self):
        elsewhere = self.root / "external directory"
        elsewhere.mkdir()
        override = self.root / "linked config"
        override.mkdir()
        target = override / "plugins"
        link = subprocess.run(
            [str(PS), "-NoProfile", "-NonInteractive", "-Command",
             "$ErrorActionPreference='Stop'; New-Item -ItemType Junction -Path $env:FIXTURE_LINK -Target $env:FIXTURE_TARGET | Out-Null"],
            env={**self.env, "FIXTURE_LINK": str(target), "FIXTURE_TARGET": str(elsewhere)},
            text=True, capture_output=True, timeout=60,
        )
        if link.returncode:
            self.skipTest("Could not create an NTFS junction in the disposable test root")
        outside = elsewhere / self.plugin.name
        outside.write_bytes(self.source_bytes)
        self.run_installer("-OpenCodeConfigDir", str(override), expected=1)
        self.run_installer("-OpenCodeConfigDir", str(override), "-Uninstall", expected=1)
        self.assertEqual(outside.read_bytes(), self.source_bytes)


if __name__ == "__main__":
    unittest.main()
