import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import pkgutil
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from subtitler import auto_edit
from subtitler.auto_edit import preflight
from subtitler.editorial_project_cli import main
from subtitler.errors import SubtitlerError


ENDPOINT = "https://example.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1"


class AutoEditPreflightTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "inference"
        self.codex = self.root / "codex.exe"
        self.ffmpeg = self.root / "ffmpeg.exe"
        self.ffprobe = self.root / "ffprobe.exe"
        for binary in (self.codex, self.ffmpeg, self.ffprobe):
            binary.touch()
        self.env = {
            "OPENAI_API_KEY": "ignored-billing-key",
            "CODEX_API_KEY": "ignored-cli-key",
            "CODEX_ACCESS_TOKEN": "ignored-access-token",
            "DASHSCOPE_API_KEY": "example-audio-key",
            "DASHSCOPE_BASE_URL": ENDPOINT,
            "PERPLEXITY_API_KEY": "example-vocabulary-key",
            "CODEX_CLI_PATH": str(self.codex),
            "CODEX_HOME": str(self.root / "interactive"),
            "CODEX_SUBUTL_HOME": str(self.home),
        }

    def test_modules_import_without_workspace_and_contain_no_machine_paths(self):
        with patch.dict(os.environ, {}, clear=True):
            for module in pkgutil.iter_modules(auto_edit.__path__, auto_edit.__name__ + "."):
                importlib.import_module(module.name)
        package = Path(auto_edit.__file__).parent
        for path in [*package.glob("*.py"), *package.glob("assets/*")]:
            with self.subTest(path=path.name):
                data = path.read_bytes()
                pattern = rb"(?i:testing-grounds|spec_from_file_location|sys\.path)|(?<![a-zA-Z0-9_])[A-Z]:[\\/]"
                hit = re.search(pattern, data)
                self.assertIsNone(hit, f"{path.name} contains {hit.group() if hit else ''!r}")

    def test_login_checks_subscription_in_the_dedicated_home(self):
        def probe(command, *, env, **kwargs):
            for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"):
                self.assertNotIn(name, env)
            if command[1:] == ["login", "status"]:
                self.assertEqual(command[0], str(self.codex))
                self.assertEqual(env["CODEX_HOME"], str(self.home))
                return subprocess.CompletedProcess(command, 0, "", "Logged in using ChatGPT")
            return subprocess.CompletedProcess(command, 0, "", "")

        with (
            patch.dict(os.environ, self.env, clear=True),
            patch("subtitler.auto_edit.preflight.subprocess.run", side_effect=probe) as check,
        ):
            result = preflight.preflight_auto_edit(codex_home=self.home, ffmpeg=self.ffmpeg)
            self.assertEqual(os.environ["OPENAI_API_KEY"], self.env["OPENAI_API_KEY"])
        self.assertTrue(result["ready"])
        self.assertEqual(result["codex_home"], str(self.home))
        self.assertIn("Qwen ASR", result["providers"]["transcription"]["detail"])
        self.assertEqual(check.call_count, 3)
        self.assertNotIn(self.env["DASHSCOPE_API_KEY"], json.dumps(result))

    def test_missing_and_api_key_login_fail_closed_before_worker(self):
        args = [
            "start",
            "--checkpoint",
            str(self.root / "edit.json"),
            "--source",
            str(self.root / "game.mkv"),
            "--title",
            "Game",
            "--output",
            str(self.root / "edit.exo"),
            "--ffmpeg",
            str(self.ffmpeg),
        ]
        for missing in (False, True):
            with self.subTest(missing=missing):
                env = dict(self.env, CODEX_CLI_PATH=str(self.root / "missing.exe")) if missing else self.env
                output = io.StringIO()
                login_result = subprocess.CompletedProcess([], 0, "Logged in using an API key", "")
                with (
                    patch.dict(os.environ, env, clear=True),
                    patch("subtitler.auto_edit.preflight._check", return_value=login_result),
                    patch("subtitler.auto_edit.bridge.subprocess.run") as worker,
                    patch("subtitler.hosted_inspection.HostedInspectionProvider") as hosted,
                    contextlib.redirect_stderr(output),
                ):
                    self.assertEqual(main(args), 1)
                worker.assert_not_called()
                hosted.assert_not_called()
                self.assertIn("preflight failed", output.getvalue())
                self.assertIn("not found" if missing else "ChatGPT login", output.getvalue())
                self.assertFalse((self.root / "edit.json").exists())

    def test_cli_preflight_stdout_is_json_and_env_file_cannot_enable_api_billing(self):
        env_file = self.root / ".env"
        env_file.write_text("\n".join(f"{k}={v}" for k, v in self.env.items()), encoding="utf-8")
        stdout = io.StringIO()
        result = subprocess.CompletedProcess([], 0, "Logged in using ChatGPT", "")
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("subtitler.auto_edit.preflight._check", return_value=result) as check,
            contextlib.redirect_stdout(stdout),
        ):
            code = main(
                ["preflight", "--env-file", str(env_file), "--codex-home", str(self.home), "--ffmpeg", str(self.ffmpeg)]
            )
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["ready"])
        self.assertEqual(payload["codex_home"], str(self.home))
        login_env = check.call_args_list[0].args[1]
        self.assertNotIn("OPENAI_API_KEY", login_env)
        self.assertNotIn("CODEX_API_KEY", login_env)
        self.assertNotIn("CODEX_ACCESS_TOKEN", login_env)

    def test_direct_inspection_never_uses_hosted_fallback(self):
        from subtitler.auto_edit import run_full

        with (
            patch.dict(os.environ, self.env),
            patch.object(run_full, "resolve_codex_cli", side_effect=SubtitlerError("no subscription CLI")),
            patch("subtitler.hosted_inspection.HostedInspectionProvider") as hosted,
        ):
            with self.assertRaisesRegex(SubtitlerError, "no subscription CLI"):
                run_full.inspection_provider(self.root / "requests")
        hosted.assert_not_called()


if __name__ == "__main__":
    unittest.main()
