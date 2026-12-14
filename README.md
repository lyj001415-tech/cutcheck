# clipverdict

Verify AI-generated (or any) videos **before delivery**: exact duration,
resolution, frame rate, black frames, contact sheets, and an optional
speech check — from the command line, with pass/fail exit codes you can
wire into scripts and CI.

## Why

If you generate video with AI tools, you know the drill: you asked for
8.0 seconds at 1280×720, the model handed back 10 seconds; the first
second is black; a voice you never asked for is mumbling over the
soundtrack. Checking every clip by eye in a player is slow and easy to
get wrong.

`clipverdict` distills a real video-production QA workflow into six
small commands. The core is Python standard library only — all media
work is delegated to `ffmpeg`/`ffprobe`, which you almost certainly
already have.

## Install

Requires Python 3.10+ and `ffmpeg`/`ffprobe` on your `PATH`.

```sh
pip install clipverdict
```

Optional speech detection (pulls in
[faster-whisper](https://github.com/SYSTRAN/faster-whisper)):

```sh
pip install 'clipverdict[speech]'
```

## Usage

### `check` — the one-shot delivery gate

Spec assertions, black-frame scan, and (optionally) the speech check in a
single command, ending in one verdict:

```sh
clipverdict check clip.mp4 --expect-duration 8.0 --expect-size 1280x720 --expect-fps 24
```

```
file:     clip.mp4
duration: 8.000s
size:     1280x720
fps:      24
[PASS] duration: expected 8.000s (±0.05s), got 8.000s
[PASS] size: expected 1280x720, got 1280x720
[PASS] fps: expected 24, got 24
[PASS] black: no black segments
verdict: PASS
```

Any failure flips the verdict to `FAIL` and the exit code to `1`.
`--allow-black` skips the black-frame scan (intentional fades),
`--speech` adds the unintended-voice check (needs the `speech` extra;
if you ask for it without the extra installed, the gate fails rather
than silently passing), and `--json` gives machine-readable output
including `"verdict"`.

### `probe` — specs + assertions

```sh
clipverdict probe clip.mp4 --expect-duration 8.0 --expect-size 1280x720 --expect-fps 24
```

```
file:     clip.mp4
duration: 8.000s
size:     1280x720
fps:      24
video:    h264
audio:    aac
[PASS] duration: expected 8.000s (±0.05s), got 8.000s
[PASS] size: expected 1280x720, got 1280x720
[PASS] fps: expected 24, got 24
```

Exit code is `0` when every assertion passes, `1` when one fails, and
`2` for usage/file errors — so it drops straight into shell scripts:

```sh
clipverdict probe clip.mp4 --expect-duration 8.0 || echo "spec mismatch!"
```

`--tolerance` sets the allowed duration deviation in seconds
(default `0.05`). Add `--json` for machine-readable output.

### `frames` — stills and a contact sheet

```sh
clipverdict frames clip.mp4 --at 1,3,5,7 --out frames/ --sheet
```

```
frames/frame_1s.jpg
frames/frame_3s.jpg
frames/frame_5s.jpg
frames/frame_7s.jpg
frames/contact_sheet.jpg
```

Eyeball the start, middle, and end of a clip without opening a player —
catch black intros, frozen frames, and subjects walking out of shot.

### `black` — find black segments

```sh
clipverdict black clip.mp4
```

```
1 black segment(s) in clip.mp4:
  2.000s - 3.000s (duration 1.000s)
```

Uses ffmpeg's `blackdetect`. Tune with `--min-duration` (seconds) and
`--threshold` (pixel blackness, 0..1). `--json` is supported.

### `trim` — cut to an exact duration

Generators love returning 10s when you asked for 8s. Trim with a
re-encode (frame-accurate, audio kept) and verify the result:

```sh
clipverdict trim clip.mp4 --duration 8.0 --out clip_8s.mp4
```

```
wrote clip_8s.mp4
duration: 8.000s
```

### `speech` — is anyone talking in this?

AI clips sometimes grow unintended voices. With the `speech` extra
installed, transcribe the audio track and see:

```sh
clipverdict speech clip.mp4
```

```
no speech detected in clip.mp4
```

or, when there is:

```
speech detected in clip.mp4:
  [0.42s - 2.10s] some words the model made up
```

Without the extra, the command prints how to enable it and exits `0` —
it never crashes on the missing optional dependency. `--model` picks
the faster-whisper model (default `small`).

## Roadmap

- Batch mode: check a whole directory against one spec, summary table
- Loudness check (integrated LUFS / true peak) via ffmpeg `loudnorm`
- Scene-cut list with timestamps
- A GitHub Action wrapper for CI spec gates

## Contributing

Issues and pull requests are welcome. To hack on clipverdict:

```sh
git clone https://github.com/lyj001415-tech/clipverdict
cd clipverdict
python -m venv .venv && source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -v
```

The test suite generates its own sample video with ffmpeg's lavfi
sources, so no fixture files are needed. Please keep the core
standard-library-only; new checks that need third-party packages belong
behind optional extras like `speech`.

## 中文简介

`clipverdict` 是一个命令行工具，用来在交付前检查 AI 生成（或任何）视频
是否符合规格：时长是否精确、分辨率和帧率对不对、有没有黑帧、能不能
一键抽帧拼成联系表、音频里有没有不该有的人声。核心只用 Python
标准库，媒体处理交给 ffmpeg/ffprobe；断言通过/失败用退出码表示，
方便接进脚本和 CI。用法见上方英文示例，`clipverdict <子命令> --help`
可查看每个命令的参数。

## License

MIT — see [LICENSE](LICENSE).
