# Changelog

All notable changes to clipverdict are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `clipverdict check` — one-shot delivery gate combining the spec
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
- `clipverdict loudness` — integrated loudness (LUFS), true peak, and
  loudness range via ffmpeg's `loudnorm` analysis, with `--json`.
  `check --expect-lufs -14` (plus `--lufs-tolerance`) makes loudness
  part of the delivery gate.
- `clipverdict.toml` in the current directory supplies `check`
  defaults (`duration`, `size`, `fps`, `preset`, `expect_lufs`,
  `allow_black`); flags override the file, the file overrides the
  preset. `--no-allow-black` re-enables the black scan.

## [0.1.0] - 2026-12-14

### Added

- `clipverdict probe` — duration, resolution, fps, and codecs via ffprobe,
  with `--expect-duration` / `--expect-size` / `--expect-fps` assertions,
  `--tolerance`, `--json`, and 0/1/2 exit codes.
- `clipverdict frames` — extract JPEG stills at given timestamps, with an
  optional `--sheet` contact sheet.
- `clipverdict black` — list black segments via ffmpeg `blackdetect`,
  with `--min-duration`, `--threshold`, and `--json`.
- `clipverdict trim` — re-encode trim to an exact duration, audio kept,
  result verified and printed.
- `clipverdict speech` — optional faster-whisper transcription check
  (`pip install 'clipverdict[speech]'`); degrades gracefully without it.
- Test suite (stdlib `unittest`) that generates its own sample video
  with ffmpeg lavfi sources.
