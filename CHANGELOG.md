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
