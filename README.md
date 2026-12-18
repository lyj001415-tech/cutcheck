# cutcheck

I deliver short AI-generated clips, and for a long time I verified every
one by hand before sending it out: is it really 8.0 seconds, is it really
1280x720, did the generator sneak in a black first second or a voice I
never asked for. Opening each clip in a player and squinting at it got
old, so I wrote this. It checks a clip — or a whole folder of clips —
against the spec I promised, and gives one PASS/FAIL verdict per file.

It's a small Python CLI. The core is standard library only; all the media
work is done by `ffmpeg`/`ffprobe`, which you probably already have.

## Install

Needs Python 3.11+ and `ffmpeg`/`ffprobe` on your `PATH`. It's not on
PyPI yet, so install from a clone:

```sh
git clone https://github.com/lyj001415-tech/cutcheck
cd cutcheck
pip install .
```

There's one optional extra, for the speech check:

```sh
pip install '.[speech]'
```

## Checking a clip before delivery

`check` is the command I actually use day to day. It verifies the specs
you give it, scans for black segments, and ends in a single verdict:

```sh
cutcheck check deliver/clip_a.mp4 --expect-duration 8 --expect-size 1280x720 --expect-fps 24 --expect-lufs -14
```

```
file:     deliver/clip_a.mp4
duration: 8.000s
size:     1280x720
fps:      24
[PASS] duration: expected 8.000s (±0.05s), got 8.000s
[PASS] size: expected 1280x720, got 1280x720
[PASS] fps: expected 24, got 24.0
[PASS] black: no black segments
[PASS] loudness: expected -14.0 LUFS (±1), got -14.0 LUFS
verdict: PASS
```

Exit code is 0 on PASS and 1 on FAIL (2 means you gave it a bad path or
bad flags), so it drops into a shell script or CI step as-is. A few
options worth knowing:

- `--tolerance` — how far the duration may drift, in seconds (default 0.05)
- `--allow-black` — skip the black scan, for clips with an intentional
  fade to black
- `--speech` — also fail if anyone is talking in the audio (needs the
  `speech` extra; if you ask for it without the extra installed, the
  check fails rather than quietly passing)
- `--expect-lufs` / `--lufs-tolerance` — integrated loudness gate,
  `-14` is what most platforms normalize to
- `--first-frame IMAGE` — for image-to-video work: fail unless the
  clip's first frame still matches the reference image you fed the
  generator (SSIM, `--first-frame-min-ssim` sets the bar, default
  0.90). Generators like to quietly redraw the first frame; this
  catches that. The reference is scaled to the clip, so a
  higher-resolution still is fine.
- `--max-cuts N` — fail if the clip has more than N hard scene cuts.
  `0` is the one I use for a clip that should be a single continuous
  take; generators sometimes splice a jump into the middle.
  `--cut-threshold` sets the scene-change score that counts as a cut
  (default 0.4)
- `--freeze` — fail if the picture stops moving for
  `--freeze-min-duration` seconds or longer (default 1.0). Generators
  sometimes stall mid-clip or hold a still tail; slow camera moves
  still change every frame and pass
- `--json` — machine-readable output, including `"verdict"` and the list
  of failure `"reasons"`

### A whole folder at once

Point `check` at a directory and it runs the same gate on every video in
it (`.mp4`, `.mov`, `.mkv`, `.webm`), one line per file:

```sh
cutcheck check deliver/ --expect-duration 8 --preset landscape-720
```

```
PASS  clip_a.mp4
FAIL  clip_b.mp4 — duration: expected 8.000s (±0.05s), got 10.000s
FAIL  clip_c.mp4 — black: 1 segment(s) (0.000s-1.000s)
summary: 1 passed, 2 failed (3 files)
```

That's the usual delivery-day picture: one clip came back 10 seconds
instead of 8, another starts black. `--recursive` includes subfolders,
`--json` gives a list of per-file results, and a file ffmpeg can't read
fails its own line instead of aborting the batch. Exit code is 1 if
anything failed.

### Presets

I got tired of typing resolutions, so the specs for the places I post to
are built in. `--preset` works on both `check` and `probe`; any explicit
flag overrides the preset value.

| preset          | size      | max duration |
| --------------- | --------- | ------------ |
| `douyin`        | 1080x1920 | —            |
| `shorts`        | 1080x1920 | 60s          |
| `reels`         | 1080x1920 | 90s          |
| `bilibili`      | 1920x1080 | —            |
| `landscape-720` | 1280x720  | —            |
| `landscape-1080`| 1920x1080 | —            |

The table lives in one dict (`PRESETS` in `src/cutcheck/core.py`) if
you want to change it. There's also a plain `--max-duration SECONDS`
flag if you just want the length cap.

### A config file per project

If there's a `cutcheck.toml` in the current directory, `check` reads
its defaults from there. I keep one in each project folder:

```toml
# cutcheck.toml
duration = 8.0
preset = "landscape-720"
expect_lufs = -14.0
```

Then `cutcheck check deliver/` just works. Recognized keys are
`duration`, `size`, `fps`, `preset`, `expect_lufs`, and `allow_black`.
Command-line flags override the file, and the file overrides the preset.
A typo'd key is an error, not silently ignored — checking against the
wrong spec without noticing is exactly what this tool exists to prevent.
(`--no-allow-black` turns the black scan back on if the file turned it
off.)

## The other commands

### probe

Just the specs, plus the same assertions if you pass them:

```sh
cutcheck probe clip.mp4 --expect-duration 8 --preset landscape-720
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
```

### loudness

Integrated loudness and true peak, measured with ffmpeg's `loudnorm`
filter in analysis mode:

```sh
cutcheck loudness deliver/clip_a.mp4
```

```
file:       deliver/clip_a.mp4
integrated: -14.0 LUFS
true peak:  -4.8 dBTP
range:      0.1 LU
```

Works on audio-only files too. If there's no audio track it says so and
exits 1. `--json` is supported.

### frames

Stills at the timestamps you care about, optionally tiled into one
contact sheet. This is how I eyeball the start, middle, and end of a
clip without opening a player:

```sh
cutcheck frames clip.mp4 --at 1,3,5,7 --out frames/ --sheet
```

```
frames/frame_1s.jpg
frames/frame_3s.jpg
frames/frame_5s.jpg
frames/frame_7s.jpg
frames/contact_sheet.jpg
```

### black

List the black segments, using ffmpeg's `blackdetect`:

```sh
cutcheck black deliver/clip_c.mp4
```

```
1 black segment(s) in deliver/clip_c.mp4:
  0.000s - 1.000s (duration 1.000s)
```

`--min-duration` and `--threshold` tune what counts as black;
`--json` is supported.

### cuts

Hard scene cuts with timestamps, from ffmpeg's scene-change score. A
cross-dissolve spreads the change over many frames and stays under the
default threshold, so this lists splices, not transitions:

```sh
cutcheck cuts deliver/clip_a.mp4
```

```
1 hard cut(s) in deliver/clip_a.mp4:
  4.000s (scene score 0.912)
```

`--threshold` tunes what counts (default 0.4); `--json` is supported.

### freeze

Frozen (motionless) segments, from ffmpeg's `freezedetect`. A stalled
generator tail or a held still shows up here; ordinary slow motion
does not:

```sh
cutcheck freeze deliver/clip_a.mp4
```

```
1 frozen segment(s) in deliver/clip_a.mp4:
  6.000s - 8.000s (duration 2.000s)
```

`--min-duration` tunes how long a freeze must last to report
(default 1.0s); `--json` is supported.

### trim

Generators love returning 10s when you asked for 8s. This trims to an
exact duration with a re-encode (frame-accurate, audio kept) and prints
the verified result:

```sh
cutcheck trim clip.mp4 --duration 8 --out clip_8s.mp4
```

```
wrote clip_8s.mp4
duration: 8.000s
```

### speech

AI clips sometimes grow unintended voices. With the `speech` extra
installed, this transcribes the audio track with faster-whisper and
reports what it heard:

```sh
cutcheck speech clip.mp4
```

```
no speech detected in clip.mp4
```

Without the extra it prints how to enable it and exits 0. `--model`
picks the whisper model (default `small`).

## Things I might add

- A GitHub Action wrapper, if anyone ends up wanting this in CI

No promises on timing; I add things when my own workflow needs them.

## Contributing

Issues and pull requests are welcome, especially reports from people
delivering to platforms I don't use. To hack on it:

```sh
git clone https://github.com/lyj001415-tech/cutcheck
cd cutcheck
python -m venv .venv && source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -v
```

The tests generate their own sample videos with ffmpeg's lavfi sources,
so there are no fixture files to download. Please keep the core
standard-library-only; anything needing a third-party package goes
behind an optional extra like `speech`.

## 中文简介

我平时交付 AI 生成的短视频，交付前总要逐条核对：时长是不是精确的
8 秒、分辨率对不对、有没有黑帧、响度合不合平台要求、音频里有没有
不该有的人声。cutcheck 就是把这套检查做成了命令行工具：
`check` 一条命令给单个文件或整个文件夹一个 PASS/FAIL 判定，
带抖音/Shorts/Reels/B站等平台预设，也能读项目目录里的
`cutcheck.toml` 作为默认规格；另外还有 `probe`（看规格）、
`loudness`（测 LUFS 响度）、`frames`（抽帧拼联系表）、
`black`（找黑帧段）、`trim`（精确裁剪）、`speech`（查人声）。
核心只用 Python 标准库，媒体处理交给 ffmpeg/ffprobe，
退出码 0/1/2 方便接进脚本。每个子命令的 `--help` 有完整参数说明。

## License

MIT — see [LICENSE](LICENSE).
