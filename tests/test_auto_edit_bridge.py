import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from subtitler.auto_edit import bridge, canonical_stages, review_media
from subtitler.auto_edit.verify_review import verify
from subtitler.editorial_native_transition import add_scene_change
from subtitler.editorial_project_cli import main
from subtitler.editorial_test_pipeline import STAGES
from subtitler.errors import SubtitlerError
from subtitler.exo import write_exo


class AutoEditBridgeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.game = self.root / "game.mkv"
        self.facecam = self.root / "camera.mkv"
        self.game.write_bytes(b"game footage")
        self.facecam.write_bytes(b"facecam footage")
        self.workspace = self.root / "workspace"
        self.checkpoint = self.root / "game-editorial.json"
        self.output = self.root / "final.exo"
        self.spec = {"mode": "paired", "visualPath": str(self.game), "audioPath": str(self.facecam)}
        self.options = {
            "checkpoint": str(self.checkpoint),
            "workspace": str(self.workspace),
            "source": self.spec,
            "title": "Game title",
            "output": str(self.output),
            "env_file": None,
        }
        self.enterContext(
            patch.dict(
                os.environ,
                {"CODEX_SUBUTL_HOME": str(self.root / "inference"), "FFMPEG_PATH": str(self.root / "ffmpeg.exe")},
            )
        )
        self.enterContext(patch("subtitler.auto_edit.bridge._probe", side_effect=self.fake_probe))

    def fake_probe(self, path):
        return {"duration_ms": 3000 if path == self.game else 2700, "width": 1280, "height": 720}

    def call_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(list(args))
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def test_start_passes_sanitized_environment_to_a_fresh_worker(self):
        results = {"ready": True, "providers": {}, "codex_home": str(self.root / "new-home")}
        ffmpeg, ffprobe = self.root / "ffmpeg.exe", self.root / "ffprobe.exe"
        with (
            patch.object(bridge, "preflight_auto_edit", return_value=results),
            patch.object(bridge, "resolve_media_tools", return_value=(ffmpeg, ffprobe)),
            patch.object(bridge, "resolve_codex_cli", return_value=self.root / "codex.exe"),
            patch.dict(os.environ, {"OPENAI_API_KEY": "ignored"}),
            patch(
                "subtitler.auto_edit.bridge.subprocess.run", return_value=subprocess.CompletedProcess([], 0)
            ) as worker,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            result = main(
                [
                    "start",
                    "--checkpoint",
                    str(self.checkpoint),
                    "--source-spec",
                    json.dumps(self.spec),
                    "--workspace",
                    str(self.workspace),
                    "--title",
                    "Game title",
                    "--output",
                    str(self.output),
                    "--layout",
                    "standard",
                ]
            )
        self.assertEqual(result, 0)
        command = worker.call_args.args[0]
        self.assertIn("subtitler.auto_edit.bridge", command)
        binding = json.loads(command[-1])
        self.assertEqual(binding["source"], self.spec)
        self.assertEqual(binding["layout"], "standard")
        self.assertEqual(Path(binding["workspace"]), self.workspace)
        self.assertNotIn("OPENAI_API_KEY", worker.call_args.kwargs["env"])
        self.assertEqual(worker.call_args.kwargs["env"]["CODEX_SUBUTL_HOME"], results["codex_home"])

    def run_worker(self, options=None):
        with contextlib.redirect_stdout(io.StringIO()):
            bridge._worker(self.options if options is None else options)

    def test_checkpoint_inspection_status_and_workspace_binding_after_interrupt(self):
        with patch.object(canonical_stages, "source_evidence", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_worker()
        raw = json.loads(self.checkpoint.read_text(encoding="utf8"))
        self.assertEqual(Path(raw["auto_edit"]["workspace"]), self.workspace)
        status = self.call_cli("status", "--checkpoint", str(self.checkpoint))
        self.assertEqual(status["status"], "interrupted")
        self.assertEqual(status["sources"][0]["media_mode"], "paired")
        result = self.call_cli("inspect", "--checkpoint", str(self.checkpoint), "--source-spec", json.dumps(self.spec))
        self.assertEqual(result["match_kind"], "full")
        self.assertEqual(result["project_id"], raw["project_id"])
        self.assertEqual(result["recommended_restart_from"], "compatible")
        self.assertEqual(result["next_incomplete"]["stage"], "transcription")
        self.assertEqual(result["project_request"]["sources"][0]["audioDurationSeconds"], 2.7)
        with self.assertRaisesRegex(SubtitlerError, "bound to workspace"):
            self.run_worker(dict(self.options, workspace=str(self.root / "other")))
        with self.assertRaisesRegex(SubtitlerError, "belongs to another"):
            self.run_worker(dict(self.options, checkpoint=str(self.root / "another.json")))
        self.game.write_bytes(b"different source")
        with self.assertRaisesRegex(SubtitlerError, "does not match"):
            self.run_worker()
        result = self.call_cli("inspect", "--checkpoint", str(self.checkpoint), "--source-spec", json.dumps(self.spec))
        self.assertFalse(result["matches_sources"])

    def test_verified_output_and_narration_handoff_are_published_and_reused(self):
        calls = []
        self.enterContext(patch("subtitler.editorial_workspace.capture", return_value={"fake": "receipt"}))
        self.enterContext(patch("subtitler.editorial_workspace.validate"))
        for stage in STAGES[:-1]:
            self.enterContext(patch.object(canonical_stages, stage, side_effect=lambda name=stage: calls.append(name)))

        def export():
            calls.append("export")
            source = json.loads((self.workspace / "source.json").read_text(encoding="utf8"))
            rows = []
            for name in ("canonical-full", "canonical-narration-and-meaning-handoffs", "canonical-mistake-reaction"):
                path = review_media.review(self.workspace, source, name, [(0, 1000, "")], show_labels=False)
                rows.append(dict(artifact=str(path), integrity=verify(path)))
            return dict(whole=rows[0], focused=rows[1:])

        self.enterContext(patch.object(canonical_stages, "export", side_effect=export))
        self.run_worker()
        self.assertEqual(calls, list(STAGES))
        handoff = self.output.with_name("final-narration-and-meaning-handoffs.exo")
        self.assertEqual(verify(self.output)["paired_segments"], 1)
        self.assertTrue(handoff.is_file())
        self.assertFalse(self.output.with_name("final-mistake-reaction.exo").exists())
        ktm = self.output.with_suffix(".ktm")
        module = tomllib.loads(ktm.read_text(encoding="utf-8"))
        self.assertEqual(module["format"], "ktm/1")
        self.assertEqual(len(module["video"]), 2)
        self.assertEqual(len(module["audio"]), 2)
        kup = self.output.with_suffix(".kup")
        project = tomllib.loads(kup.read_text(encoding="utf-8"))
        self.assertEqual(project["format"], "kup/1")
        self.assertEqual(project["project"], {"size": [1280, 720], "fps": [60, 1], "audio_rate": 48000})
        self.assertEqual(len(project["video"]), 2)
        self.assertEqual(len(project["audio"]), 2)
        for obj in [*project["video"].values(), *project["audio"].values()]:
            self.assertEqual((obj["start"], obj["duration"]), (0, 60))
        self.assertFalse(handoff.with_suffix(".kup").exists())
        assembled = self.output.read_bytes()
        assembled_ktm = ktm.read_bytes()
        assembled_kup = kup.read_bytes()
        self.output.unlink()
        ktm.unlink()
        kup.unlink()
        self.run_worker(dict(self.options, source=None, title=None))
        self.assertEqual(calls, list(STAGES))
        self.assertEqual(self.output.read_bytes(), assembled)
        self.assertEqual(ktm.read_bytes(), assembled_ktm)
        self.assertEqual(kup.read_bytes(), assembled_kup)
        status = self.call_cli("status", "--checkpoint", str(self.checkpoint))
        self.assertEqual(status["status"], "complete")
        self.assertEqual(status["auto_edit"]["outputs"]["ktm_path"], str(ktm))
        self.assertEqual(status["auto_edit"]["outputs"]["kup_path"], str(kup))
        self.assertEqual(status["auto_edit"]["outputs"]["narration_exo_paths"], [str(handoff)])

    def test_single_file_export_preserves_two_media_layers_and_native_transition(self):
        source = bridge._new_project(dict(self.spec, mode="single", audioPath=str(self.game)), "Game")["sources"][0]
        path = review_media.review(
            self.workspace, source, "single", [(0, 500, ""), (1000, 1500, "")], show_labels=False
        )
        text = add_scene_change(
            path.read_text(encoding="cp932"),
            review_media.CROSSFADE.read_text(encoding="cp932"),
            incoming_frame=31,
            duration_frames=4,
            media_layers=2,
        )
        write_exo(path, text)
        integrity = verify(path, paired=False)
        self.assertEqual(integrity["media_segments"], 2)
        self.assertEqual(integrity["media_references"], 1)
        self.assertIn("layer=3", text)


if __name__ == "__main__":
    unittest.main()
