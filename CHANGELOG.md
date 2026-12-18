# Changelog

All notable changes to cutcheck are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- Python floor is 3.11, not 3.10: the config loader uses `tomllib`
  from the standard library, which only exists from 3.11. The first
  CI run caught this — 3.10 failed at import. `requires-python`,
  the README, and the CI matrix now all say 3.11+.

### Added

- `cutcheck freeze` — list frozen (motionless) segments with
  timestamps (ffmpeg `freezedetect`, `--min-duration`, default 1.0s),
  and `check --freeze` to fail the gate on them. Slow camera moves
  pass; a stalled tail does not.
- `cutcheck cuts` — list hard scene cuts with timestamps (ffmpeg
  scene-change score, `--threshold`, default 0.4), and
  `check --max-cuts N` to gate on them (`0` for a clip that should be
  one continuous take). Cross-dissolves stay under the bar.

- `check --first-frame IMAGE` — fail unless the clip's first frame
  matches the reference image (ffmpeg SSIM, `--first-frame-min-ssim`,
  default 0.90), for image-to-video deliveries where the generator
  redraws frame one. Single file only, not batch mode.

- `cutcheck check` — one-shot delivery gate combining the spec
  assertions, black-frame scan, and optional `--speech` check into a
  single PASS/FAIL verdict (exit 0/1), with `--allow-black` and
  `--json` support. Requesting `--speech` without the extra installed
  fails the gate instead of silently passing.
- Batch mode: point `check` at a directory to gate every video in it
  (`.mp4`/`.mov`/`.mkv`/`.webm`), one PASS/FAIL line per file with
  reasons, then a summary. `--recursive` for subfolders, `--json` for
  a list of per-file results.
- `--preset` for `check` and `probe`: `douyin`, `shorts`, `reels`,
  `bilibili`, `landscape-720`, `landscape-1080`. Explicit flags
  override preset values; `--max-duration` is available on its own.
- `cutcheck loudness` — integrated loudness (LUFS), true peak, and
  loudness range via ffmpeg's `loudnorm` analysis, with `--json`.
  `check --expect-lufs -14` (plus `--lufs-tolerance`) makes loudness
  part of the delivery gate.
- `cutcheck.toml` in the current directory supplies `check`
  defaults (`duration`, `size`, `fps`, `preset`, `expect_lufs`,
  `allow_black`); flags override the file, the file overrides the
  preset. `--no-allow-black` re-enables the black scan.

## [0.1.0] - 2026-12-14

### Added

- `cutcheck probe` — duration, resolution, fps, and codecs via ffprobe,
  with `--expect-duration` / `--expect-size` / `--expect-fps` assertions,
  `--tolerance`, `--json`, and 0/1/2 exit codes.
- `cutcheck frames` — extract JPEG stills at given timestamps, with an
  optional `--sheet` contact sheet.
- `cutcheck black` — list black segments via ffmpeg `blackdetect`,
  with `--min-duration`, `--threshold`, and `--json`.
- `cutcheck trim` — re-encode trim to an exact duration, audio kept,
  result verified and printed.
- `cutcheck speech` — optional faster-whisper transcription check
  (`pip install 'cutcheck[speech]'`); degrades gracefully without it.
- Test suite (stdlib `unittest`) that generates its own sample video
  with ffmpeg lavfi sources.
