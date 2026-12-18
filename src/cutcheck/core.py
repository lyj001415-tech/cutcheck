"""Core probing/checking logic for cutcheck.

Everything here is standard-library only; media inspection and processing
are delegated to the ``ffprobe``/``ffmpeg`` command-line tools, which must
be on ``PATH``.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class CutcheckError(Exception):
    """A user-facing error (missing file, bad media, missing ffmpeg...).

    The CLI turns these into exit code 2.
    """


def _require_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise CutcheckError(
            f"{name} not found on PATH. cutcheck needs ffmpeg/ffprobe installed "
            "(https://ffmpeg.org/download.html)."
        )
    return path


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def _check_input_file(path: str | Path) -> Path:
    p = Path(path)
    if not p.exists():
        raise CutcheckError(f"file not found: {p}")
    if not p.is_file():
        raise CutcheckError(f"not a file: {p}")
    return p


def _parse_rate(rate: str | None) -> float | None:
    """Parse an ffprobe frame-rate string like ``30000/1001`` into a float."""
    if not rate:
        return None
    try:
        num, _, den = rate.partition("/")
        num_f = float(num)
        den_f = float(den) if den else 1.0
    except ValueError:
        return None
    if den_f == 0:
        return None
    return num_f / den_f


@dataclass
class ProbeResult:
    file: str
    duration: float | None
    width: int | None
    height: int | None
    fps: float | None
    video_codec: str | None
    audio_codec: str | None

    @property
    def has_audio(self) -> bool:
        return self.audio_codec is not None

    @property
    def size(self) -> str | None:
        if self.width is None or self.height is None:
            return None
        return f"{self.width}x{self.height}"

    def to_dict(self) -> dict:
        return {
            "file": self.file,
            "duration": None if self.duration is None else round(self.duration, 3),
            "width": self.width,
            "height": self.height,
            "size": self.size,
            "fps": None if self.fps is None else round(self.fps, 3),
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "has_audio": self.has_audio,
        }


def probe_file(path: str | Path) -> ProbeResult:
    """Probe a media file with ffprobe and return the key delivery specs."""
    p = _check_input_file(path)
    ffprobe = _require_tool("ffprobe")
    proc = _run(
        [
            ffprobe,
            "-v", "error",
            "-show_format",
            "-show_streams",
            "-of", "json",
            str(p),
        ]
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()
        raise CutcheckError(
            f"ffprobe could not read {p}" + (f": {detail[-1]}" if detail else "")
        )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - ffprobe is reliable
        raise CutcheckError(f"could not parse ffprobe output for {p}: {exc}") from exc

    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise CutcheckError(f"no video stream found in {p}")

    duration = None
    fmt_duration = data.get("format", {}).get("duration")
    if fmt_duration is not None:
        duration = float(fmt_duration)
    elif video.get("duration") is not None:
        duration = float(video["duration"])

    fps = _parse_rate(video.get("avg_frame_rate")) or _parse_rate(
        video.get("r_frame_rate")
    )

    return ProbeResult(
        file=str(p),
        duration=duration,
        width=video.get("width"),
        height=video.get("height"),
        fps=fps,
        video_codec=video.get("codec_name"),
        audio_codec=audio.get("codec_name") if audio else None,
    )


# Delivery specs for the places I actually post to. ``size`` is an exact
# resolution expectation; ``max_duration`` (seconds) is only set where the
# platform itself caps clip length. Edit freely -- this is the whole table.
PRESETS: dict[str, dict] = {
    "douyin": {"size": "1080x1920"},
    "shorts": {"size": "1080x1920", "max_duration": 60},
    "reels": {"size": "1080x1920", "max_duration": 90},
    "bilibili": {"size": "1920x1080"},
    "landscape-720": {"size": "1280x720"},
    "landscape-1080": {"size": "1920x1080"},
}


def get_preset(name: str) -> dict:
    try:
        return PRESETS[name]
    except KeyError:
        known = ", ".join(sorted(PRESETS))
        raise CutcheckError(
            f"unknown preset {name!r}; available presets: {known}"
        ) from None


@dataclass
class Assertion:
    name: str
    expected: object
    actual: object
    passed: bool

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "expected": self.expected,
            "actual": self.actual,
            "pass": self.passed,
        }


def check_assertions(
    probe: ProbeResult,
    expect_duration: float | None = None,
    expect_size: str | None = None,
    expect_fps: float | None = None,
    tolerance: float = 0.05,
    max_duration: float | None = None,
) -> list[Assertion]:
    """Evaluate spec assertions against a probe result."""
    assertions: list[Assertion] = []
    if expect_duration is not None:
        actual = None if probe.duration is None else round(probe.duration, 3)
        passed = (
            probe.duration is not None
            and abs(probe.duration - expect_duration) <= tolerance
        )
        assertions.append(Assertion("duration", expect_duration, actual, passed))
    if max_duration is not None:
        actual = None if probe.duration is None else round(probe.duration, 3)
        passed = probe.duration is not None and probe.duration <= max_duration
        assertions.append(Assertion("max_duration", max_duration, actual, passed))
    if expect_size is not None:
        assertions.append(
            Assertion("size", expect_size, probe.size, probe.size == expect_size)
        )
    if expect_fps is not None:
        actual = None if probe.fps is None else round(probe.fps, 3)
        passed = probe.fps is not None and abs(probe.fps - expect_fps) <= 0.01
        assertions.append(Assertion("fps", expect_fps, actual, passed))
    return assertions


def assertion_detail(assertion: Assertion, tolerance: float = 0.05) -> str:
    """One-line human explanation, e.g. for FAIL reasons in batch output."""
    a = assertion
    if a.name == "duration":
        got = "unknown" if a.actual is None else f"{a.actual:.3f}s"
        return f"expected {a.expected:.3f}s (±{tolerance:g}s), got {got}"
    if a.name == "max_duration":
        got = "unknown" if a.actual is None else f"{a.actual:.3f}s"
        return f"expected at most {a.expected:g}s, got {got}"
    if a.name == "fps":
        return f"expected {a.expected:g}, got {a.actual}"
    return f"expected {a.expected}, got {a.actual}"


def parse_size(text: str) -> str:
    """Validate/normalize a ``WIDTHxHEIGHT`` string, e.g. ``1280x720``."""
    m = re.fullmatch(r"(\d+)[xX](\d+)", text.strip())
    if not m:
        raise CutcheckError(f"invalid size {text!r}; expected e.g. 1280x720")
    return f"{int(m.group(1))}x{int(m.group(2))}"


def parse_timestamps(text: str) -> list[float]:
    """Parse a comma-separated list of timestamps in seconds."""
    values: list[float] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            value = float(part)
        except ValueError:
            raise CutcheckError(f"invalid timestamp: {part!r}") from None
        if value < 0:
            raise CutcheckError(f"timestamp must be >= 0: {part!r}")
        values.append(value)
    if not values:
        raise CutcheckError("no timestamps given")
    return values


def extract_frames(
    path: str | Path, timestamps: list[float], out_dir: str | Path
) -> list[Path]:
    """Extract one JPEG per timestamp into ``out_dir``; return the paths."""
    p = _check_input_file(path)
    ffmpeg = _require_tool("ffmpeg")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []
    for ts in timestamps:
        dest = out / f"frame_{ts:g}s.jpg"
        proc = _run(
            [
                ffmpeg, "-v", "error", "-y",
                "-ss", f"{ts:.3f}",
                "-i", str(p),
                "-frames:v", "1",
                "-q:v", "3",
                str(dest),
            ]
        )
        if proc.returncode != 0 or not dest.exists() or dest.stat().st_size == 0:
            raise CutcheckError(
                f"could not extract frame at {ts:g}s from {p} "
                "(is the timestamp past the end of the video?)"
            )
        written.append(dest)
    return written


def contact_sheet(frames: list[Path], dest: str | Path) -> Path:
    """Tile extracted frames into a single contact-sheet JPEG."""
    if not frames:
        raise CutcheckError("no frames to build a contact sheet from")
    ffmpeg = _require_tool("ffmpeg")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    cols = math.ceil(math.sqrt(len(frames)))
    rows = math.ceil(len(frames) / cols)

    # Feed the stills through the concat demuxer, then tile them.
    list_path = dest.with_suffix(".concat.txt")
    lines: list[str] = []
    for frame in frames:
        lines.append(f"file '{frame.resolve()}'")
        lines.append("duration 1")
    lines.append(f"file '{frames[-1].resolve()}'")  # concat demuxer quirk
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        proc = _run(
            [
                ffmpeg, "-v", "error", "-y",
                "-f", "concat", "-safe", "0",
                "-i", str(list_path),
                "-vf", f"tile={cols}x{rows}:padding=4:margin=4",
                "-frames:v", "1",
                "-q:v", "3",
                str(dest),
            ]
        )
    finally:
        list_path.unlink(missing_ok=True)
    if proc.returncode != 0 or not dest.exists() or dest.stat().st_size == 0:
        detail = proc.stderr.strip().splitlines()
        raise CutcheckError(
            "could not build contact sheet"
            + (f": {detail[-1]}" if detail else "")
        )
    return dest


@dataclass
class BlackSegment:
    start: float
    end: float
    duration: float

    def to_dict(self) -> dict:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": round(self.duration, 3),
        }


_BLACK_RE = re.compile(
    r"black_start:(?P<start>[\d.]+)\s+black_end:(?P<end>[\d.]+)\s+"
    r"black_duration:(?P<duration>[\d.]+)"
)


def black_segments(
    path: str | Path, min_duration: float = 0.1, pixel_threshold: float = 0.10
) -> list[BlackSegment]:
    """List black segments using ffmpeg's blackdetect filter."""
    p = _check_input_file(path)
    ffmpeg = _require_tool("ffmpeg")
    proc = _run(
        [
            ffmpeg, "-v", "info",
            "-i", str(p),
            "-vf", f"blackdetect=d={min_duration}:pix_th={pixel_threshold}",
            "-an",
            "-f", "null", "-",
        ]
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()
        raise CutcheckError(
            f"ffmpeg could not scan {p}" + (f": {detail[-1]}" if detail else "")
        )
    segments = [
        BlackSegment(float(m["start"]), float(m["end"]), float(m["duration"]))
        for m in _BLACK_RE.finditer(proc.stderr)
    ]
    return segments


def trim_video(path: str | Path, duration: float, out_path: str | Path) -> ProbeResult:
    """Trim to an exact duration (re-encoded for frame accuracy).

    Returns the probe result of the output file so callers can verify the
    resulting duration. Audio is kept when present.
    """
    p = _check_input_file(path)
    out = Path(out_path)
    if out.resolve() == p.resolve():
        raise CutcheckError("output path must differ from the input file")
    if duration <= 0:
        raise CutcheckError("duration must be > 0")
    ffmpeg = _require_tool("ffmpeg")

    source = probe_file(p)
    cmd = [
        ffmpeg, "-v", "error", "-y",
        "-i", str(p),
        "-t", f"{duration:.3f}",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
    ]
    if source.has_audio:
        cmd += ["-c:a", "aac"]
    else:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", str(out)]

    proc = _run(cmd)
    if proc.returncode != 0 or not out.exists():
        detail = proc.stderr.strip().splitlines()
        raise CutcheckError(
            f"ffmpeg could not trim {p}" + (f": {detail[-1]}" if detail else "")
        )
    return probe_file(out)


@dataclass
class SpeechSegment:
    start: float
    end: float
    text: str

    def to_dict(self) -> dict:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
        }


@dataclass
class SpeechResult:
    available: bool
    has_audio: bool = True
    segments: list[SpeechSegment] = field(default_factory=list)

    @property
    def speech_detected(self) -> bool:
        return any(seg.text.strip() for seg in self.segments)


def check_speech(path: str | Path, model: str = "small") -> SpeechResult:
    """Transcribe the audio track if faster-whisper is installed.

    Never raises for a missing optional dependency: the result simply has
    ``available=False`` and the CLI explains how to enable the check.
    """
    p = _check_input_file(path)
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return SpeechResult(available=False)

    probe = probe_file(p)
    if not probe.has_audio:
        return SpeechResult(available=True, has_audio=False)

    whisper = WhisperModel(model, device="cpu", compute_type="int8")
    segments, _info = whisper.transcribe(str(p))
    return SpeechResult(
        available=True,
        has_audio=True,
        segments=[
            SpeechSegment(seg.start, seg.end, seg.text.strip()) for seg in segments
        ],
    )


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}


def find_videos(directory: str | Path, recursive: bool = False) -> list[Path]:
    """Video files in a directory, sorted by path. Non-recursive by default."""
    root = Path(directory)
    if not root.is_dir():
        raise CutcheckError(f"not a directory: {root}")
    candidates = root.rglob("*") if recursive else root.iterdir()
    return sorted(
        p for p in candidates
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    )



_SSIM_RE = re.compile(r"SSIM .*?All:(?P<all>[\d.]+)")


def first_frame_ssim(path: str | Path, reference: str | Path) -> float:
    """SSIM (0..1) between the clip's first frame and a reference image.

    For image-to-video work the first frame is supposed to *be* the
    reference; generators sometimes redraw it. The reference is scaled
    to the clip's size first, so a higher-resolution still is fine.
    1.0 is identical; a redrawn frame usually lands well under 0.9.
    """
    clip = _check_input_file(path)
    ref = _check_input_file(reference)
    ffmpeg = _require_tool("ffmpeg")
    probe = probe_file(clip)
    if probe.width is None or probe.height is None:
        raise CutcheckError(f"could not read frame size of {clip}")
    proc = _run(
        [
            ffmpeg, "-v", "info",
            "-i", str(clip),
            "-i", str(ref),
            "-filter_complex",
            "[0:v]trim=end_frame=1,setpts=PTS-STARTPTS,settb=AVTB[a];"
            f"[1:v]scale={probe.width}:{probe.height},settb=AVTB[b];"
            "[a][b]ssim",
            "-frames:v", "1",
            "-f", "null", "-",
        ]
    )
    match = _SSIM_RE.search(proc.stderr)
    if proc.returncode != 0 or match is None:
        detail = proc.stderr.strip().splitlines()
        raise CutcheckError(
            f"ffmpeg could not compare first frame of {clip} "
            f"with {ref}" + (f": {detail[-1]}" if detail else "")
        )
    return float(match["all"])


@dataclass
class SceneCut:
    time: float
    score: float

    def to_dict(self) -> dict:
        return {"time": round(self.time, 3), "score": round(self.score, 3)}


_CUT_TIME_RE = re.compile(r"pts_time:(?P<time>[\d.]+)")
_CUT_SCORE_RE = re.compile(r"lavfi\.scene_score=(?P<score>[\d.]+)")


def scene_cuts(path: str | Path, threshold: float = 0.4) -> list[SceneCut]:
    """Hard scene cuts in a clip, via ffmpeg's scene-change score.

    A clip that is supposed to be one continuous take should have none;
    generators sometimes splice a jump into the middle. ``threshold``
    is ffmpeg's scene score (0..1): a real cut scores near 1, ordinary
    camera motion stays well under 0.4. A cross-dissolve spreads the
    change over many frames and usually stays under the bar too, so
    this lists hard cuts, not transitions.
    """
    p = _check_input_file(path)
    if not 0 < threshold < 1:
        raise CutcheckError(
            f"scene threshold must be between 0 and 1, got {threshold:g}"
        )
    ffmpeg = _require_tool("ffmpeg")
    proc = _run(
        [
            ffmpeg, "-v", "info",
            "-i", str(p),
            "-vf", f"select='gt(scene,{threshold:g})',metadata=print",
            "-an",
            "-f", "null", "-",
        ]
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()
        raise CutcheckError(
            f"ffmpeg could not scan {p} for cuts"
            + (f": {detail[-1]}" if detail else "")
        )
    cuts: list[SceneCut] = []
    pending_time: float | None = None
    for line in proc.stderr.splitlines():
        time_match = _CUT_TIME_RE.search(line)
        if time_match:
            pending_time = float(time_match["time"])
            continue
        score_match = _CUT_SCORE_RE.search(line)
        if score_match and pending_time is not None:
            cuts.append(SceneCut(pending_time, float(score_match["score"])))
            pending_time = None
    return cuts


@dataclass
class FreezeSegment:
    start: float
    end: float
    duration: float

    def to_dict(self) -> dict:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": round(self.duration, 3),
        }


_FREEZE_RE = re.compile(
    r"freeze_(?P<kind>start|duration|end):\s*(?P<value>[\d.]+)"
)


def freeze_segments(
    path: str | Path, min_duration: float = 1.0, noise_db: float = -60.0
) -> list[FreezeSegment]:
    """Frozen (motionless) segments, via ffmpeg's freezedetect.

    Generators sometimes stall: the picture stops moving for a second
    or more while the clip keeps playing. Slow camera moves still
    change every frame, so they stay clear of the default noise floor
    (-60 dB); a held still or a stalled tail does not. A freeze that
    runs to the end of the file has no end timestamp in ffmpeg's log,
    so the clip duration closes it.
    """
    p = _check_input_file(path)
    if min_duration <= 0:
        raise CutcheckError(
            f"freeze min duration must be > 0, got {min_duration:g}"
        )
    ffmpeg = _require_tool("ffmpeg")
    proc = _run(
        [
            ffmpeg, "-v", "info",
            "-i", str(p),
            "-vf", f"freezedetect=n={noise_db:g}dB:d={min_duration:g}",
            "-an",
            "-f", "null", "-",
        ]
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip().splitlines()
        raise CutcheckError(
            f"ffmpeg could not scan {p} for freezes"
            + (f": {detail[-1]}" if detail else "")
        )
    segments: list[FreezeSegment] = []
    start: float | None = None
    duration: float | None = None
    for line in proc.stderr.splitlines():
        m = _FREEZE_RE.search(line)
        if not m:
            continue
        value = float(m["value"])
        if m["kind"] == "start":
            start, duration = value, None
        elif m["kind"] == "duration" and start is not None:
            duration = value
        elif m["kind"] == "end" and start is not None:
            segments.append(FreezeSegment(
                start, value,
                duration if duration is not None else value - start,
            ))
            start = duration = None
    if start is not None:
        end = probe_file(p).duration or start
        segments.append(FreezeSegment(start, end, end - start))
    return segments


@dataclass
class CheckResult:
    """Outcome of the one-shot delivery gate for a single file."""

    probe: ProbeResult
    assertions: list[Assertion]
    black_segments: list[BlackSegment]
    black_checked: bool
    speech: dict | None  # {"pass", "detail", "segments"} or None if not asked
    loudness: dict | None = None  # {"pass", "detail", ...} or None if not asked
    first_frame: dict | None = None  # {"pass", "detail", "ssim"} or None
    cuts: dict | None = None  # {"pass", "detail", "cuts"} or None
    freeze: dict | None = None  # {"pass", "detail", "segments"} or None
    tolerance: float = 0.05

    @property
    def ok(self) -> bool:
        return (
            all(a.passed for a in self.assertions)
            and (not self.black_checked or not self.black_segments)
            and (self.speech is None or self.speech["pass"])
            and (self.loudness is None or self.loudness["pass"])
            and (self.first_frame is None or self.first_frame["pass"])
            and (self.cuts is None or self.cuts["pass"])
            and (self.freeze is None or self.freeze["pass"])
        )

    @property
    def reasons(self) -> list[str]:
        """Why the gate failed, one short string per problem."""
        out = [
            f"{a.name}: {assertion_detail(a, self.tolerance)}"
            for a in self.assertions
            if not a.passed
        ]
        if self.black_checked and self.black_segments:
            spans = ", ".join(
                f"{s.start:.3f}s-{s.end:.3f}s" for s in self.black_segments
            )
            out.append(
                f"black: {len(self.black_segments)} segment(s) ({spans})"
            )
        if self.loudness is not None and not self.loudness["pass"]:
            out.append(f"loudness: {self.loudness['detail']}")
        if self.speech is not None and not self.speech["pass"]:
            out.append(f"speech: {self.speech['detail']}")
        if self.first_frame is not None and not self.first_frame["pass"]:
            out.append(f"first frame: {self.first_frame['detail']}")
        if self.cuts is not None and not self.cuts["pass"]:
            out.append(f"cuts: {self.cuts['detail']}")
        if self.freeze is not None and not self.freeze["pass"]:
            out.append(f"freeze: {self.freeze['detail']}")
        return out

    def to_dict(self) -> dict:
        payload = self.probe.to_dict()
        payload["assertions"] = [a.to_dict() for a in self.assertions]
        payload["black_segments"] = [s.to_dict() for s in self.black_segments]
        payload["black_checked"] = self.black_checked
        if self.loudness is not None:
            payload["loudness"] = self.loudness
        if self.speech is not None:
            payload["speech"] = self.speech
        if self.first_frame is not None:
            payload["first_frame"] = self.first_frame
        if self.cuts is not None:
            payload["cuts"] = self.cuts
        if self.freeze is not None:
            payload["freeze"] = self.freeze
        payload["ok"] = self.ok
        payload["verdict"] = "PASS" if self.ok else "FAIL"
        payload["reasons"] = self.reasons
        return payload


def run_check(
    path: str | Path,
    *,
    expect_duration: float | None = None,
    expect_size: str | None = None,
    expect_fps: float | None = None,
    max_duration: float | None = None,
    tolerance: float = 0.05,
    allow_black: bool = False,
    black_min_duration: float = 0.1,
    black_threshold: float = 0.10,
    speech: bool = False,
    model: str = "small",
    expect_lufs: float | None = None,
    lufs_tolerance: float = 1.0,
    first_frame_ref: str | Path | None = None,
    first_frame_min_ssim: float = 0.90,
    max_cuts: int | None = None,
    cut_threshold: float = 0.4,
    freeze: bool = False,
    freeze_min_duration: float = 1.0,
) -> CheckResult:
    """The delivery gate: spec assertions + black frames (+ speech)."""
    probe = probe_file(path)
    assertions = check_assertions(
        probe,
        expect_duration=expect_duration,
        expect_size=expect_size,
        expect_fps=expect_fps,
        tolerance=tolerance,
        max_duration=max_duration,
    )
    segments = [] if allow_black else black_segments(
        path, min_duration=black_min_duration, pixel_threshold=black_threshold
    )

    speech_info: dict | None = None
    if speech:
        result = check_speech(path, model=model)
        if not result.available:
            # The user explicitly asked for this gate; passing silently
            # because the extra is missing would be a false verdict.
            speech_info = {
                "pass": False,
                "detail": (
                    "speech check requested but faster-whisper is not "
                    "installed; enable it with: "
                    "pip install 'cutcheck[speech]'"
                ),
                "segments": [],
            }
        elif not result.has_audio:
            speech_info = {"pass": True, "detail": "no audio stream",
                           "segments": []}
        else:
            found = [s.to_dict() for s in result.segments if s.text]
            speech_info = {
                "pass": not result.speech_detected,
                "detail": (
                    f"{len(found)} speech segment(s) found"
                    if result.speech_detected
                    else "no speech detected"
                ),
                "segments": found,
            }

    loudness_info: dict | None = None
    if expect_lufs is not None:
        measured = measure_loudness(path)
        if not measured.has_audio:
            loudness_info = {
                "pass": False,
                "detail": "no audio stream to measure",
                "expected_lufs": expect_lufs,
                "tolerance": lufs_tolerance,
                **measured.to_dict(),
            }
        else:
            got = measured.integrated_lufs
            loudness_info = {
                "pass": abs(got - expect_lufs) <= lufs_tolerance,
                "detail": (
                    f"expected {expect_lufs:.1f} LUFS "
                    f"(±{lufs_tolerance:g}), got {got:.1f} LUFS"
                ),
                "expected_lufs": expect_lufs,
                "tolerance": lufs_tolerance,
                **measured.to_dict(),
            }

    first_frame_info: dict | None = None
    if first_frame_ref is not None:
        ssim = first_frame_ssim(path, first_frame_ref)
        first_frame_info = {
            "pass": ssim >= first_frame_min_ssim,
            "detail": (
                f"SSIM {ssim:.3f} vs {first_frame_ref} "
                f"(need >= {first_frame_min_ssim:g})"
            ),
            "ssim": round(ssim, 4),
            "min_ssim": first_frame_min_ssim,
            "reference": str(first_frame_ref),
        }

    cuts_info: dict | None = None
    if max_cuts is not None:
        if max_cuts < 0:
            raise CutcheckError(f"max cuts must be >= 0, got {max_cuts}")
        found_cuts = scene_cuts(path, threshold=cut_threshold)
        stamps = ", ".join(f"{cut.time:.3f}s" for cut in found_cuts)
        cuts_info = {
            "pass": len(found_cuts) <= max_cuts,
            "detail": (
                f"{len(found_cuts)} hard cut(s)"
                + (f" at {stamps}" if stamps else "")
                + f" (allowed at most {max_cuts})"
            ),
            "max_cuts": max_cuts,
            "threshold": cut_threshold,
            "cuts": [cut.to_dict() for cut in found_cuts],
        }

    freeze_info: dict | None = None
    if freeze:
        found_freezes = freeze_segments(
            path, min_duration=freeze_min_duration
        )
        spans = ", ".join(
            f"{s.start:.3f}s-{s.end:.3f}s" for s in found_freezes
        )
        freeze_info = {
            "pass": not found_freezes,
            "detail": (
                f"{len(found_freezes)} frozen segment(s) ({spans})"
                if found_freezes
                else f"no frozen segments >= {freeze_min_duration:g}s"
            ),
            "min_duration": freeze_min_duration,
            "segments": [s.to_dict() for s in found_freezes],
        }

    return CheckResult(
        probe=probe,
        assertions=assertions,
        black_segments=segments,
        black_checked=not allow_black,
        speech=speech_info,
        loudness=loudness_info,
        first_frame=first_frame_info,
        cuts=cuts_info,
        freeze=freeze_info,
        tolerance=tolerance,
    )


@dataclass
class LoudnessResult:
    has_audio: bool
    integrated_lufs: float | None = None
    true_peak_dbtp: float | None = None
    loudness_range_lu: float | None = None

    def to_dict(self) -> dict:
        def num(value: float | None) -> float | None:
            # Silence measures as -inf, which JSON can't represent.
            if value is None or not math.isfinite(value):
                return None
            return round(value, 2)

        return {
            "has_audio": self.has_audio,
            "integrated_lufs": num(self.integrated_lufs),
            "true_peak_dbtp": num(self.true_peak_dbtp),
            "loudness_range_lu": num(self.loudness_range_lu),
        }


def _has_audio_stream(path: Path) -> bool:
    ffprobe = _require_tool("ffprobe")
    proc = _run(
        [
            ffprobe, "-v", "error",
            "-select_streams", "a",
            "-show_entries", "stream=codec_type",
            "-of", "csv=p=0",
            str(path),
        ]
    )
    return proc.returncode == 0 and "audio" in proc.stdout


def measure_loudness(path: str | Path) -> LoudnessResult:
    """Integrated loudness (LUFS) and true peak via ffmpeg's loudnorm.

    Runs loudnorm in analysis mode and parses the JSON it prints. Works on
    audio-only files too. A file with no audio stream returns
    ``has_audio=False`` rather than raising.
    """
    p = _check_input_file(path)
    if not _has_audio_stream(p):
        return LoudnessResult(has_audio=False)
    ffmpeg = _require_tool("ffmpeg")
    proc = _run(
        [
            ffmpeg, "-v", "info",
            "-i", str(p),
            "-vn",
            "-af", "loudnorm=print_format=json",
            "-f", "null", "-",
        ]
    )
    # loudnorm prints a JSON block at the end of stderr.
    start = proc.stderr.rfind("{")
    end = proc.stderr.rfind("}")
    if proc.returncode != 0 or start == -1 or end < start:
        detail = proc.stderr.strip().splitlines()
        raise CutcheckError(
            f"ffmpeg could not measure loudness of {p}"
            + (f": {detail[-1]}" if detail else "")
        )
    try:
        stats = json.loads(proc.stderr[start:end + 1])
        return LoudnessResult(
            has_audio=True,
            integrated_lufs=float(stats["input_i"]),
            true_peak_dbtp=float(stats["input_tp"]),
            loudness_range_lu=float(stats["input_lra"]),
        )
    except (json.JSONDecodeError, KeyError, ValueError) as exc:
        raise CutcheckError(
            f"could not parse loudnorm output for {p}: {exc}"
        ) from exc


CONFIG_FILENAME = "cutcheck.toml"

# Keys check will read from cutcheck.toml, with the type each must have.
_CONFIG_KEYS = {
    "duration": "a number of seconds",
    "size": 'a string like "1280x720"',
    "fps": "a number",
    "preset": "a preset name",
    "expect_lufs": "a number",
    "allow_black": "true or false",
}


def load_config(directory: str | Path | None = None) -> dict:
    """Defaults for ``check`` from ``cutcheck.toml`` in ``directory``.

    The current directory is used when ``directory`` is None. A missing
    file is fine (returns {}); a malformed one, an unknown key, or a
    wrong-typed value is an error, because silently ignoring a typo'd
    key would make the gate check the wrong thing.
    """
    path = Path(directory or Path.cwd()) / CONFIG_FILENAME
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise CutcheckError(f"could not parse {path}: {exc}") from exc

    unknown = sorted(set(raw) - set(_CONFIG_KEYS))
    if unknown:
        known = ", ".join(sorted(_CONFIG_KEYS))
        raise CutcheckError(
            f"{path}: unknown key(s) {', '.join(unknown)}; known keys: {known}"
        )

    config: dict = {}
    for key, value in raw.items():
        if key in ("duration", "fps", "expect_lufs"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise CutcheckError(
                    f"{path}: {key} must be {_CONFIG_KEYS[key]}, got {value!r}"
                )
            config[key] = float(value)
        elif key == "size":
            if not isinstance(value, str):
                raise CutcheckError(
                    f"{path}: size must be {_CONFIG_KEYS[key]}, got {value!r}"
                )
            config[key] = parse_size(value)
        elif key == "preset":
            if not isinstance(value, str):
                raise CutcheckError(
                    f"{path}: preset must be {_CONFIG_KEYS[key]}, got {value!r}"
                )
            get_preset(value)  # raises with the list of known presets
            config[key] = value
        elif key == "allow_black":
            if not isinstance(value, bool):
                raise CutcheckError(
                    f"{path}: allow_black must be true or false, got {value!r}"
                )
            config[key] = value
    return config
