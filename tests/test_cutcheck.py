"""End-to-end tests for cutcheck.

A synthetic sample video is generated once with ffmpeg's lavfi sources:
2s of testsrc2, 1s of pure black, 2s of testsrc2 (1280x720 @ 24fps),
plus a 440 Hz sine tone as audio. Total duration: 5.0s, with a black
segment from 2.0s to 3.0s.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC_DIR))

from cutcheck.core import (  # noqa: E402
    black_segments,
    first_frame_ssim,
    freeze_segments,
    measure_loudness,
    probe_file,
    scene_cuts,
)


def run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "cutcheck", *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
    )


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "ffmpeg/ffprobe required")
class CutcheckTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.sample = cls.dir / "sample.mp4"
        proc = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=2",
                "-f", "lavfi", "-i", "color=black:size=1280x720:rate=24:duration=1",
                "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=2",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
                "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
                "-map", "[v]", "-map", "3:a",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                str(cls.sample),
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"sample generation failed: {proc.stderr}")

        # A clean 5s clip with no black segment, for batch tests.
        cls.good = cls.dir / "good.mp4"
        proc = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=5",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest",
                str(cls.good),
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"good sample failed: {proc.stderr}")

        # Same picture, no audio track at all.
        cls.noaudio = cls.dir / "noaudio.mp4"
        proc = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=5",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an",
                str(cls.noaudio),
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"noaudio sample failed: {proc.stderr}")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # -- probe ----------------------------------------------------------

    def test_probe_values(self):
        probe = probe_file(self.sample)
        self.assertAlmostEqual(probe.duration, 5.0, delta=0.1)
        self.assertEqual(probe.size, "1280x720")
        self.assertAlmostEqual(probe.fps, 24.0, delta=0.01)
        self.assertEqual(probe.video_codec, "h264")
        self.assertTrue(probe.has_audio)
        self.assertEqual(probe.audio_codec, "aac")

    def test_probe_assertions_pass_exit_0(self):
        proc = run_cli(
            "probe", str(self.sample),
            "--expect-duration", "5.0",
            "--expect-size", "1280x720",
            "--expect-fps", "24",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] duration", proc.stdout)
        self.assertIn("[PASS] size", proc.stdout)
        self.assertIn("[PASS] fps", proc.stdout)

    def test_probe_assertions_fail_exit_1(self):
        proc = run_cli(
            "probe", str(self.sample), "--expect-duration", "8.0"
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[FAIL] duration", proc.stdout)

    def test_probe_missing_file_exit_2(self):
        proc = run_cli("probe", str(self.dir / "does-not-exist.mp4"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error:", proc.stderr)

    def test_probe_json(self):
        proc = run_cli(
            "probe", str(self.sample),
            "--expect-duration", "5.0", "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["size"], "1280x720")
        self.assertTrue(payload["has_audio"])
        self.assertEqual(len(payload["assertions"]), 1)
        self.assertTrue(payload["assertions"][0]["pass"])

    # -- check (one-shot gate) ------------------------------------------

    def test_check_fails_on_black_segment(self):
        # Specs are right, but the sample has a 1s black segment.
        proc = run_cli(
            "check", str(self.sample),
            "--expect-duration", "5.0",
            "--expect-size", "1280x720",
            "--expect-fps", "24",
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[PASS] duration", proc.stdout)
        self.assertIn("[FAIL] black", proc.stdout)
        self.assertIn("verdict: FAIL", proc.stdout)

    def test_check_passes_with_allow_black(self):
        proc = run_cli(
            "check", str(self.sample),
            "--expect-duration", "5.0",
            "--expect-size", "1280x720",
            "--expect-fps", "24",
            "--allow-black",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[SKIP] black", proc.stdout)
        self.assertIn("verdict: PASS", proc.stdout)

    def test_check_fails_on_wrong_duration(self):
        proc = run_cli(
            "check", str(self.sample),
            "--expect-duration", "8.0", "--allow-black",
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[FAIL] duration", proc.stdout)
        self.assertIn("verdict: FAIL", proc.stdout)

    def test_check_json_verdict(self):
        proc = run_cli(
            "check", str(self.sample),
            "--expect-duration", "5.0", "--json",
        )
        self.assertEqual(proc.returncode, 1)  # black segment fails the gate
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["verdict"], "FAIL")
        self.assertTrue(payload["black_checked"])
        self.assertEqual(len(payload["black_segments"]), 1)

    # -- batch check ------------------------------------------------------

    def _batch_dir(self, name: str) -> Path:
        d = self.dir / name
        d.mkdir(exist_ok=True)
        return d

    def test_batch_mixed_pass_fail(self):
        d = self._batch_dir("batch-mixed")
        shutil.copy(self.good, d / "good.mp4")
        shutil.copy(self.sample, d / "bad.mp4")  # has the black segment
        (d / "notes.txt").write_text("not a video, must be ignored")
        proc = run_cli(
            "check", str(d),
            "--expect-duration", "5.0", "--expect-size", "1280x720",
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("PASS  good.mp4", proc.stdout)
        self.assertIn("FAIL  bad.mp4", proc.stdout)
        self.assertIn("black:", proc.stdout)
        self.assertIn("summary: 1 passed, 1 failed (2 files)", proc.stdout)

    def test_batch_all_pass_exit_0(self):
        d = self._batch_dir("batch-good")
        shutil.copy(self.good, d / "a.mp4")
        shutil.copy(self.good, d / "b.mp4")
        proc = run_cli(
            "check", str(d),
            "--expect-duration", "5.0", "--preset", "landscape-720",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("summary: 2 passed, 0 failed (2 files)", proc.stdout)

    def test_batch_json(self):
        d = self._batch_dir("batch-json")
        shutil.copy(self.good, d / "good.mp4")
        shutil.copy(self.sample, d / "bad.mp4")
        proc = run_cli(
            "check", str(d), "--expect-duration", "5.0", "--json"
        )
        self.assertEqual(proc.returncode, 1)
        entries = json.loads(proc.stdout)
        self.assertEqual(len(entries), 2)
        verdicts = {Path(e["file"]).name: e["verdict"] for e in entries}
        self.assertEqual(verdicts, {"bad.mp4": "FAIL", "good.mp4": "PASS"})
        bad = next(e for e in entries if e["file"].endswith("bad.mp4"))
        self.assertTrue(any(r.startswith("black:") for r in bad["reasons"]))

    def test_batch_recursive(self):
        d = self._batch_dir("batch-recursive")
        sub = d / "sub"
        sub.mkdir(exist_ok=True)
        shutil.copy(self.good, sub / "nested.mp4")
        proc = run_cli("check", str(d), "--expect-duration", "5.0")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no video files", proc.stderr)
        proc = run_cli(
            "check", str(d), "--expect-duration", "5.0", "--recursive"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PASS  sub/nested.mp4", proc.stdout)

    def test_batch_unreadable_file_fails_but_continues(self):
        d = self._batch_dir("batch-broken")
        shutil.copy(self.good, d / "good.mp4")
        (d / "broken.mp4").write_text("this is not really an mp4")
        proc = run_cli("check", str(d), "--expect-duration", "5.0")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("PASS  good.mp4", proc.stdout)
        self.assertIn("FAIL  broken.mp4", proc.stdout)
        self.assertIn("summary: 1 passed, 1 failed (2 files)", proc.stdout)

    # -- presets ----------------------------------------------------------

    def test_preset_landscape_720_matches_sample(self):
        proc = run_cli(
            "probe", str(self.sample), "--preset", "landscape-720"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] size: expected 1280x720", proc.stdout)

    def test_preset_douyin_fails_on_landscape_sample(self):
        proc = run_cli("probe", str(self.sample), "--preset", "douyin")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[FAIL] size: expected 1080x1920, got 1280x720",
                      proc.stdout)

    def test_explicit_size_overrides_preset(self):
        proc = run_cli(
            "probe", str(self.sample),
            "--preset", "douyin", "--expect-size", "1280x720",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] size", proc.stdout)

    def test_preset_max_duration(self):
        # shorts caps at 60s; the 5s sample is fine once size is overridden.
        proc = run_cli(
            "probe", str(self.sample),
            "--preset", "shorts", "--expect-size", "1280x720",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] max_duration: expected at most 60s",
                      proc.stdout)
        # An explicit tighter cap fails.
        proc = run_cli(
            "probe", str(self.sample), "--max-duration", "4"
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[FAIL] max_duration", proc.stdout)

    # -- loudness ---------------------------------------------------------

    def test_loudness_sine_tone(self):
        # The sample's audio is a full-scale-ish 440 Hz sine; loudnorm
        # puts it around -22 LUFS. Assert a plausible range, not an
        # exact figure, so ffmpeg version differences don't flake this.
        result = measure_loudness(self.sample)
        self.assertTrue(result.has_audio)
        self.assertGreater(result.integrated_lufs, -30.0)
        self.assertLess(result.integrated_lufs, -10.0)
        self.assertLessEqual(result.true_peak_dbtp, 0.5)

    def test_loudness_cli_and_json(self):
        proc = run_cli("loudness", str(self.sample))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("LUFS", proc.stdout)
        self.assertIn("dBTP", proc.stdout)
        proc = run_cli("loudness", str(self.sample), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["has_audio"])
        self.assertIsInstance(payload["integrated_lufs"], float)

    def test_loudness_no_audio_stream(self):
        result = measure_loudness(self.noaudio)
        self.assertFalse(result.has_audio)
        proc = run_cli("loudness", str(self.noaudio))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no audio stream", proc.stdout)

    def test_check_expect_lufs(self):
        measured = measure_loudness(self.sample).integrated_lufs
        proc = run_cli(
            "check", str(self.sample), "--allow-black",
            "--expect-lufs", f"{measured:.1f}",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] loudness", proc.stdout)
        proc = run_cli(
            "check", str(self.sample), "--allow-black",
            "--expect-lufs", "-14",
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[FAIL] loudness: expected -14.0 LUFS", proc.stdout)
        self.assertIn("verdict: FAIL", proc.stdout)

    def test_check_expect_lufs_no_audio_fails(self):
        proc = run_cli(
            "check", str(self.noaudio), "--expect-lufs", "-14"
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("loudness: no audio stream", proc.stdout)

    # -- config file ------------------------------------------------------

    def _config_dir(self, name: str, toml: str) -> Path:
        d = self.dir / name
        d.mkdir(exist_ok=True)
        (d / "cutcheck.toml").write_text(toml)
        return d

    def test_config_provides_defaults(self):
        # No flags at all: duration/size/allow_black come from the file.
        # (The sample would fail on its black segment without allow_black.)
        d = self._config_dir(
            "cfg-defaults",
            'duration = 5.0\nsize = "1280x720"\nallow_black = true\n',
        )
        proc = run_cli("check", str(self.sample), cwd=d)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] duration", proc.stdout)
        self.assertIn("[SKIP] black", proc.stdout)
        self.assertIn("verdict: PASS", proc.stdout)

    def test_cli_flag_overrides_config(self):
        d = self._config_dir(
            "cfg-override", "duration = 5.0\nallow_black = true\n"
        )
        proc = run_cli(
            "check", str(self.sample),
            "--expect-duration", "8.0", cwd=d,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[FAIL] duration: expected 8.000s", proc.stdout)
        # And --no-allow-black turns the black check back on.
        proc = run_cli("check", str(self.sample), "--no-allow-black", cwd=d)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("[FAIL] black", proc.stdout)

    def test_config_preset_and_lufs(self):
        d = self._config_dir(
            "cfg-preset",
            'preset = "landscape-720"\n'
            "allow_black = true\n"
            "expect_lufs = -22.0\n",
        )
        proc = run_cli("check", str(self.sample), cwd=d)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] size", proc.stdout)
        self.assertIn("[PASS] loudness", proc.stdout)

    def test_config_unknown_key_is_an_error(self):
        d = self._config_dir("cfg-typo", "duraton = 5.0\n")
        proc = run_cli("check", str(self.sample), cwd=d)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown key", proc.stderr)

    # -- black ----------------------------------------------------------

    def test_black_finds_segment(self):
        segments = black_segments(self.sample)
        self.assertEqual(len(segments), 1)
        self.assertAlmostEqual(segments[0].start, 2.0, delta=0.15)
        self.assertAlmostEqual(segments[0].end, 3.0, delta=0.15)
        self.assertAlmostEqual(segments[0].duration, 1.0, delta=0.15)

    def test_black_cli_json(self):
        proc = run_cli("black", str(self.sample), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(len(payload["black_segments"]), 1)

    # -- trim -----------------------------------------------------------

    def test_trim_exact_duration(self):
        out = self.dir / "trimmed.mp4"
        proc = run_cli(
            "trim", str(self.sample),
            "--duration", "3.0", "--out", str(out),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("duration: 3.000s", proc.stdout)
        probe = probe_file(out)
        self.assertAlmostEqual(probe.duration, 3.0, delta=0.05)
        self.assertTrue(probe.has_audio)

    # -- frames ---------------------------------------------------------

    def test_frames_extraction_and_sheet(self):
        out_dir = self.dir / "frames"
        proc = run_cli(
            "frames", str(self.sample),
            "--at", "0.5,2.5,4.5",
            "--out", str(out_dir),
            "--sheet",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for name in ("frame_0.5s.jpg", "frame_2.5s.jpg", "frame_4.5s.jpg",
                     "contact_sheet.jpg"):
            path = out_dir / name
            self.assertTrue(path.exists(), f"missing {name}")
            self.assertGreater(path.stat().st_size, 0)

    # -- speech ---------------------------------------------------------

    @unittest.skipIf(
        importlib.util.find_spec("faster_whisper") is not None,
        "faster-whisper installed; missing-dependency path not applicable",
    )
    def test_speech_without_optional_dep(self):
        proc = run_cli("speech", str(self.sample))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("cutcheck[speech]", proc.stdout)

    # -- first frame ----------------------------------------------------

    def _still(self, name: str, source: str) -> Path:
        out = self.dir / name
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", source,
             "-frames:v", "1", str(out)],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out

    def test_first_frame_matches_itself(self):
        ref = self._still("ref.png", str(self.good))
        self.assertGreater(first_frame_ssim(self.good, ref), 0.99)
        proc = run_cli(
            "check", str(self.good), "--first-frame", str(ref), "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["first_frame"]["pass"])
        self.assertEqual(payload["verdict"], "PASS")

    def test_first_frame_redrawn_fails(self):
        black = self.dir / "black.png"
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
             "-i", "color=black:size=1280x720", "-frames:v", "1", str(black)],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertLess(first_frame_ssim(self.good, black), 0.9)
        proc = run_cli("check", str(self.good), "--first-frame", str(black))
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("[FAIL] first frame", proc.stdout)
        self.assertIn("verdict: FAIL", proc.stdout)

    # -- cuts -----------------------------------------------------------
    # The sample is testsrc2 / black / testsrc2, so it has hard cuts at
    # 2s and 3s; the clean clip is one continuous take.

    def test_cuts_finds_sample_cuts(self):
        cuts = scene_cuts(self.sample)
        self.assertEqual(len(cuts), 2)
        self.assertAlmostEqual(cuts[0].time, 2.0, delta=0.1)
        self.assertAlmostEqual(cuts[1].time, 3.0, delta=0.1)

    def test_cuts_clean_clip_has_none(self):
        self.assertEqual(scene_cuts(self.good), [])
        proc = run_cli("cuts", str(self.good), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["cuts"], [])

    def test_check_max_cuts_gate(self):
        proc = run_cli(
            "check", str(self.sample), "--allow-black",
            "--max-cuts", "0", "--json",
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["cuts"]["pass"])
        self.assertEqual(len(payload["cuts"]["cuts"]), 2)
        proc = run_cli(
            "check", str(self.good), "--max-cuts", "0",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] cuts", proc.stdout)

    # -- freeze ---------------------------------------------------------
    # The sample's black second (2s-3s) is a still picture, so it is
    # also a frozen segment; the clean clip never stops moving.

    def test_freeze_finds_sample_freeze(self):
        segments = freeze_segments(self.sample, min_duration=0.5)
        self.assertEqual(len(segments), 1)
        self.assertAlmostEqual(segments[0].start, 2.0, delta=0.1)
        self.assertAlmostEqual(segments[0].end, 3.0, delta=0.1)

    def test_freeze_clean_clip_has_none(self):
        self.assertEqual(freeze_segments(self.good), [])
        proc = run_cli("freeze", str(self.good), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["freeze_segments"], [])

    def test_check_freeze_gate(self):
        proc = run_cli(
            "check", str(self.sample), "--allow-black",
            "--freeze", "--freeze-min-duration", "0.5", "--json",
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["freeze"]["pass"])
        self.assertEqual(len(payload["freeze"]["segments"]), 1)
        proc = run_cli("check", str(self.good), "--freeze")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("[PASS] freeze", proc.stdout)

    def test_first_frame_rejects_directory(self):
        ref = self._still("ref2.png", str(self.good))
        proc = run_cli("check", str(self.dir), "--first-frame", str(ref))
        self.assertEqual(proc.returncode, 2, proc.stderr)


if __name__ == "__main__":
    unittest.main()
