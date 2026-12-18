"""Command-line interface for cutcheck.

Exit codes: 0 = success / all assertions pass, 1 = an assertion failed,
2 = usage or file error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import (
    PRESETS,
    VIDEO_EXTENSIONS,
    CutcheckError,
    assertion_detail,
    black_segments,
    check_assertions,
    check_speech,
    contact_sheet,
    extract_frames,
    find_videos,
    freeze_segments,
    get_preset,
    load_config,
    measure_loudness,
    parse_size,
    parse_timestamps,
    probe_file,
    run_check,
    scene_cuts,
    trim_video,
)


def _fmt_duration(value: float | None) -> str:
    return "unknown" if value is None else f"{value:.3f}s"


def _fmt_fps(value: float | None) -> str:
    if value is None:
        return "unknown"
    return f"{value:g}" if abs(value - round(value)) < 0.001 else f"{value:.3f}"


def _resolve_specs(
    args: argparse.Namespace, config: dict | None = None
) -> dict:
    """Merge preset/config defaults with explicit flags (flags win).

    Precedence, highest first: CLI flag, cutcheck.toml, --preset.
    An exact expected duration replaces a preset's max-duration cap: if
    you said the clip must be 8s, also checking "at most 60s" adds
    nothing.
    """
    config = config or {}
    preset_name = getattr(args, "preset", None) or config.get("preset")
    preset = get_preset(preset_name) if preset_name else {}
    duration = args.expect_duration
    if duration is None:
        duration = config.get("duration")
    size = args.expect_size or config.get("size") or preset.get("size")
    fps = args.expect_fps if args.expect_fps is not None else config.get("fps")
    max_duration = args.max_duration
    if max_duration is None and duration is None:
        max_duration = preset.get("max_duration")
    return {
        "expect_duration": duration,
        "expect_size": parse_size(size) if size else None,
        "expect_fps": fps,
        "max_duration": max_duration,
    }


def _print_assertions(assertions, tolerance: float) -> None:
    for a in assertions:
        mark = "PASS" if a.passed else "FAIL"
        print(f"[{mark}] {a.name}: {assertion_detail(a, tolerance)}")


def cmd_probe(args: argparse.Namespace) -> int:
    probe = probe_file(args.file)
    assertions = check_assertions(
        probe, tolerance=args.tolerance, **_resolve_specs(args)
    )
    ok = all(a.passed for a in assertions)

    if args.json:
        payload = probe.to_dict()
        payload["assertions"] = [a.to_dict() for a in assertions]
        payload["ok"] = ok
        print(json.dumps(payload, indent=2))
    else:
        print(f"file:     {probe.file}")
        print(f"duration: {_fmt_duration(probe.duration)}")
        print(f"size:     {probe.size or 'unknown'}")
        print(f"fps:      {_fmt_fps(probe.fps)}")
        print(f"video:    {probe.video_codec or 'unknown'}")
        print(f"audio:    {probe.audio_codec or 'none'}")
        _print_assertions(assertions, args.tolerance)
    return 0 if ok else 1


def _check_kwargs(args: argparse.Namespace, config: dict) -> dict:
    allow_black = args.allow_black
    if allow_black is None:
        allow_black = config.get("allow_black", False)
    expect_lufs = args.expect_lufs
    if expect_lufs is None:
        expect_lufs = config.get("expect_lufs")
    return {
        **_resolve_specs(args, config),
        "tolerance": args.tolerance,
        "allow_black": allow_black,
        "black_min_duration": args.black_min_duration,
        "black_threshold": args.black_threshold,
        "speech": args.speech,
        "model": args.model,
        "expect_lufs": expect_lufs,
        "lufs_tolerance": args.lufs_tolerance,
        "first_frame_ref": args.first_frame,
        "first_frame_min_ssim": args.first_frame_min_ssim,
        "max_cuts": args.max_cuts,
        "cut_threshold": args.cut_threshold,
        "freeze": args.freeze,
        "freeze_min_duration": args.freeze_min_duration,
    }


def _print_check_result(result, args: argparse.Namespace) -> None:
    probe = result.probe
    print(f"file:     {probe.file}")
    print(f"duration: {_fmt_duration(probe.duration)}")
    print(f"size:     {probe.size or 'unknown'}")
    print(f"fps:      {_fmt_fps(probe.fps)}")
    _print_assertions(result.assertions, args.tolerance)
    if not result.black_checked:
        print("[SKIP] black: not checked")
    elif result.black_segments:
        spans = ", ".join(
            f"{seg.start:.3f}s-{seg.end:.3f}s" for seg in result.black_segments
        )
        print(
            f"[FAIL] black: {len(result.black_segments)} "
            f"black segment(s): {spans}"
        )
    else:
        print("[PASS] black: no black segments")
    if result.loudness is not None:
        mark = "PASS" if result.loudness["pass"] else "FAIL"
        print(f"[{mark}] loudness: {result.loudness['detail']}")
    if result.first_frame is not None:
        mark = "PASS" if result.first_frame["pass"] else "FAIL"
        print(f"[{mark}] first frame: {result.first_frame['detail']}")
    if result.cuts is not None:
        mark = "PASS" if result.cuts["pass"] else "FAIL"
        print(f"[{mark}] cuts: {result.cuts['detail']}")
    if result.freeze is not None:
        mark = "PASS" if result.freeze["pass"] else "FAIL"
        print(f"[{mark}] freeze: {result.freeze['detail']}")
    if result.speech is not None:
        mark = "PASS" if result.speech["pass"] else "FAIL"
        print(f"[{mark}] speech: {result.speech['detail']}")
        for seg in result.speech["segments"]:
            print(f"  [{seg['start']:.2f}s - {seg['end']:.2f}s] {seg['text']}")
    print(f"verdict: {'PASS' if result.ok else 'FAIL'}")


def cmd_check(args: argparse.Namespace) -> int:
    """One-shot delivery gate for a file, or every video in a directory."""
    config = load_config()
    target = Path(args.file)
    if target.is_dir() and args.first_frame:
        raise CutcheckError(
            "--first-frame compares one clip with one reference image; "
            "it does not apply to a directory"
        )
    if target.is_dir():
        return _cmd_check_batch(args, target, config)
    if args.recursive:
        raise CutcheckError(
            "--recursive only applies when checking a directory"
        )
    result = run_check(args.file, **_check_kwargs(args, config))
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        _print_check_result(result, args)
    return 0 if result.ok else 1


def _cmd_check_batch(
    args: argparse.Namespace, directory: Path, config: dict
) -> int:
    files = find_videos(directory, recursive=args.recursive)
    if not files:
        raise CutcheckError(
            f"no video files ({', '.join(sorted(VIDEO_EXTENSIONS))}) "
            f"found in {directory}"
            + ("" if args.recursive else " (try --recursive for subfolders)")
        )
    entries: list[dict] = []
    passed = 0
    for path in files:
        label = str(path.relative_to(directory))
        try:
            result = run_check(path, **_check_kwargs(args, config))
        except CutcheckError as exc:
            # One unreadable file shouldn't sink the whole batch.
            entries.append({
                "file": str(path), "ok": False, "verdict": "FAIL",
                "reasons": [str(exc)], "error": str(exc),
            })
            if not args.json:
                print(f"FAIL  {label} — {exc}")
            continue
        entries.append(result.to_dict())
        if result.ok:
            passed += 1
            if not args.json:
                print(f"PASS  {label}")
        elif not args.json:
            print(f"FAIL  {label} — {'; '.join(result.reasons)}")
    failed = len(files) - passed
    if args.json:
        print(json.dumps(entries, indent=2))
    else:
        print(f"summary: {passed} passed, {failed} failed ({len(files)} files)")
    return 0 if failed == 0 else 1


def cmd_loudness(args: argparse.Namespace) -> int:
    result = measure_loudness(args.file)
    if not result.has_audio:
        if args.json:
            print(json.dumps({"file": args.file, **result.to_dict()},
                             indent=2))
        else:
            print(f"no audio stream in {args.file}; nothing to measure")
        return 1
    if args.json:
        print(json.dumps({"file": args.file, **result.to_dict()}, indent=2))
    else:
        print(f"file:       {args.file}")
        print(f"integrated: {result.integrated_lufs:.1f} LUFS")
        print(f"true peak:  {result.true_peak_dbtp:.1f} dBTP")
        print(f"range:      {result.loudness_range_lu:.1f} LU")
    return 0


def cmd_frames(args: argparse.Namespace) -> int:
    timestamps = parse_timestamps(args.at)
    frames = extract_frames(args.file, timestamps, args.out)
    for frame in frames:
        print(frame)
    if args.sheet:
        sheet = contact_sheet(frames, Path(args.out) / "contact_sheet.jpg")
        print(sheet)
    return 0


def cmd_black(args: argparse.Namespace) -> int:
    segments = black_segments(
        args.file,
        min_duration=args.min_duration,
        pixel_threshold=args.threshold,
    )
    if args.json:
        print(
            json.dumps(
                {
                    "file": args.file,
                    "black_segments": [s.to_dict() for s in segments],
                },
                indent=2,
            )
        )
    elif not segments:
        print(f"no black segments found in {args.file}")
    else:
        print(f"{len(segments)} black segment(s) in {args.file}:")
        for seg in segments:
            print(
                f"  {seg.start:.3f}s - {seg.end:.3f}s "
                f"(duration {seg.duration:.3f}s)"
            )
    return 0


def cmd_cuts(args: argparse.Namespace) -> int:
    cuts = scene_cuts(args.file, threshold=args.threshold)
    if args.json:
        print(
            json.dumps(
                {
                    "file": args.file,
                    "threshold": args.threshold,
                    "cuts": [cut.to_dict() for cut in cuts],
                },
                indent=2,
            )
        )
    elif not cuts:
        print(f"no hard cuts found in {args.file}")
    else:
        print(f"{len(cuts)} hard cut(s) in {args.file}:")
        for cut in cuts:
            print(f"  {cut.time:.3f}s (scene score {cut.score:.3f})")
    return 0


def cmd_freeze(args: argparse.Namespace) -> int:
    segments = freeze_segments(args.file, min_duration=args.min_duration)
    if args.json:
        print(
            json.dumps(
                {
                    "file": args.file,
                    "freeze_segments": [s.to_dict() for s in segments],
                },
                indent=2,
            )
        )
    elif not segments:
        print(f"no frozen segments found in {args.file}")
    else:
        print(f"{len(segments)} frozen segment(s) in {args.file}:")
        for seg in segments:
            print(
                f"  {seg.start:.3f}s - {seg.end:.3f}s "
                f"(duration {seg.duration:.3f}s)"
            )
    return 0


def cmd_trim(args: argparse.Namespace) -> int:
    source = probe_file(args.file)
    if source.duration is not None and source.duration < args.duration:
        print(
            f"warning: source is only {_fmt_duration(source.duration)}, "
            f"shorter than the requested {args.duration:g}s",
            file=sys.stderr,
        )
    result = trim_video(args.file, args.duration, args.out)
    print(f"wrote {args.out}")
    print(f"duration: {_fmt_duration(result.duration)}")
    return 0


def cmd_speech(args: argparse.Namespace) -> int:
    result = check_speech(args.file, model=args.model)
    if not result.available:
        print(
            "speech check is not enabled: faster-whisper is not installed.\n"
            "Enable it with:  pip install 'cutcheck[speech]'"
        )
        return 0
    if not result.has_audio:
        print(f"no audio stream in {args.file}; nothing to transcribe")
        return 0
    if result.speech_detected:
        print(f"speech detected in {args.file}:")
        for seg in result.segments:
            if seg.text:
                print(f"  [{seg.start:.2f}s - {seg.end:.2f}s] {seg.text}")
    else:
        print(f"no speech detected in {args.file}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cutcheck",
        description="Verify AI-generated (or any) videos before delivery.",
    )
    parser.add_argument(
        "--version", action="version", version=f"cutcheck {__version__}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("probe", help="show specs and check them against expectations")
    p.add_argument("file")
    p.add_argument("--expect-duration", type=float, metavar="SECONDS")
    p.add_argument("--expect-size", metavar="WIDTHxHEIGHT", help="e.g. 1280x720")
    p.add_argument("--expect-fps", type=float, metavar="FPS")
    p.add_argument(
        "--preset",
        choices=sorted(PRESETS),
        metavar="NAME",
        help="platform spec bundle (see README); explicit flags override it",
    )
    p.add_argument(
        "--max-duration", type=float, metavar="SECONDS",
        help="fail if the clip is longer than this",
    )
    p.add_argument(
        "--tolerance",
        type=float,
        default=0.05,
        metavar="SECONDS",
        help="allowed duration deviation (default: 0.05)",
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser(
        "check",
        help="one-shot delivery gate: specs + black frames (+ speech), "
        "single PASS/FAIL verdict",
    )
    p.add_argument("file", help="video file, or a directory to check in batch")
    p.add_argument(
        "--recursive",
        action="store_true",
        help="with a directory, also check videos in subfolders",
    )
    p.add_argument("--expect-duration", type=float, metavar="SECONDS")
    p.add_argument("--expect-size", metavar="WIDTHxHEIGHT", help="e.g. 1280x720")
    p.add_argument("--expect-fps", type=float, metavar="FPS")
    p.add_argument(
        "--preset",
        choices=sorted(PRESETS),
        metavar="NAME",
        help="platform spec bundle (see README); explicit flags override it",
    )
    p.add_argument(
        "--max-duration", type=float, metavar="SECONDS",
        help="fail if the clip is longer than this",
    )
    p.add_argument(
        "--tolerance",
        type=float,
        default=0.05,
        metavar="SECONDS",
        help="allowed duration deviation (default: 0.05)",
    )
    p.add_argument(
        "--allow-black",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="skip the black-frame check (e.g. intentional fade to black); "
        "--no-allow-black forces the check back on",
    )
    p.add_argument(
        "--black-min-duration",
        type=float,
        default=0.1,
        metavar="SECONDS",
        help="minimum black segment length to fail on (default: 0.1)",
    )
    p.add_argument(
        "--black-threshold",
        type=float,
        default=0.10,
        metavar="0..1",
        help="pixel blackness threshold (default: 0.10)",
    )
    p.add_argument(
        "--speech",
        action="store_true",
        help="also fail if speech is detected (needs cutcheck[speech])",
    )
    p.add_argument(
        "--model",
        default="small",
        help="faster-whisper model name for --speech (default: small)",
    )
    p.add_argument(
        "--expect-lufs", type=float, metavar="LUFS",
        help="also fail unless integrated loudness is near this "
        "(e.g. -14 for most platforms)",
    )
    p.add_argument(
        "--lufs-tolerance", type=float, default=1.0, metavar="LU",
        help="allowed loudness deviation (default: 1.0)",
    )
    p.add_argument(
        "--first-frame", metavar="IMAGE",
        help="also fail unless the first frame matches this reference "
        "image (SSIM, for image-to-video deliveries)",
    )
    p.add_argument(
        "--first-frame-min-ssim", type=float, default=0.90, metavar="0..1",
        help="minimum first-frame SSIM to pass (default: 0.90)",
    )
    p.add_argument(
        "--max-cuts", type=int, metavar="N",
        help="also fail if the clip has more than N hard scene cuts "
        "(0 for a clip that should be one continuous take)",
    )
    p.add_argument(
        "--cut-threshold", type=float, default=0.4, metavar="0..1",
        help="scene-change score that counts as a cut (default: 0.4)",
    )
    p.add_argument(
        "--freeze",
        action="store_true",
        help="also fail if the picture freezes (stops moving) for "
        "--freeze-min-duration or longer",
    )
    p.add_argument(
        "--freeze-min-duration", type=float, default=1.0, metavar="SECONDS",
        help="minimum frozen segment length to fail on (default: 1.0)",
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser(
        "loudness", help="measure integrated loudness (LUFS) and true peak"
    )
    p.add_argument("file")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_loudness)

    p = sub.add_parser("frames", help="extract still frames at given timestamps")
    p.add_argument("file")
    p.add_argument(
        "--at",
        required=True,
        metavar="T1,T2,...",
        help="comma-separated timestamps in seconds, e.g. 1,3,5,7",
    )
    p.add_argument("--out", required=True, metavar="DIR", help="output directory")
    p.add_argument(
        "--sheet",
        action="store_true",
        help="also build a contact_sheet.jpg from the frames",
    )
    p.set_defaults(func=cmd_frames)

    p = sub.add_parser("black", help="list black segments (ffmpeg blackdetect)")
    p.add_argument("file")
    p.add_argument(
        "--min-duration",
        type=float,
        default=0.1,
        metavar="SECONDS",
        help="minimum black segment length to report (default: 0.1)",
    )
    p.add_argument(
        "--threshold",
        type=float,
        default=0.10,
        metavar="0..1",
        help="pixel blackness threshold (default: 0.10)",
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_black)

    p = sub.add_parser(
        "cuts", help="list hard scene cuts with timestamps"
    )
    p.add_argument("file")
    p.add_argument(
        "--threshold",
        type=float,
        default=0.4,
        metavar="0..1",
        help="scene-change score that counts as a cut (default: 0.4)",
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_cuts)

    p = sub.add_parser(
        "freeze", help="list frozen (motionless) segments "
        "(ffmpeg freezedetect)"
    )
    p.add_argument("file")
    p.add_argument(
        "--min-duration",
        type=float,
        default=1.0,
        metavar="SECONDS",
        help="minimum frozen segment length to report (default: 1.0)",
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_freeze)

    p = sub.add_parser("trim", help="trim to an exact duration (re-encoded)")
    p.add_argument("file")
    p.add_argument("--duration", type=float, required=True, metavar="SECONDS")
    p.add_argument("--out", required=True, metavar="OUT.mp4")
    p.set_defaults(func=cmd_trim)

    p = sub.add_parser(
        "speech", help="check for speech in the audio (needs cutcheck[speech])"
    )
    p.add_argument("file")
    p.add_argument(
        "--model",
        default="small",
        help="faster-whisper model name (default: small)",
    )
    p.set_defaults(func=cmd_speech)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except CutcheckError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
