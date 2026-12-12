"""Join downloaded episodes into one MP4 with FFmpeg.

Episodes that share one format are joined without re-encoding (fast, no quality
loss). Mixed formats are first converted one by one to the most common size. The
episode files are only read, and the result appears only once it is complete.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass

from app.core.jobs import StopRequested, check_stop
from app.core.runtime import resolve_ffmpeg
from app.core.web_media import video_file_is_whole

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_COPY_VIDEO = {"h264", "hevc", "av1", "vp9"}
_COPY_AUDIO = {"", "aac", "mp3", "ac3", "eac3", "opus"}
_DURATION_RE = re.compile(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)")
_STREAM_RE = re.compile(r"^\s*Stream #0:(\d+)\S*: (Video|Audio): (\w+)(.*)$", re.M)
_SIZE_RE = re.compile(r", (\w+)(?:\([^)]*\))?, (\d{2,5})x(\d{2,5})")
_NUMBER_RES = (
    re.compile(r"(?:^|[\s_\-:])(?:episode|ep|e|#)\s*(\d{1,4})(?=$|[\s_\-:.\[])", re.I),
    re.compile(r"第\s*(\d{1,4})\s*集"),
)


class MergeError(Exception):
    """The episodes could not be joined; the message is fit to show the user."""


@dataclass(frozen=True)
class Clip:
    path: str
    duration: float
    width: int
    height: int
    fps: str
    has_audio: bool
    copyable: bool
    layout: tuple  # Everything that must match for a join without re-encoding.


def episode_number(*names):
    """Episode number from the first name that has one ("Demo E7", "EP07_ Demo"), else 0."""
    for name in names:
        for pattern in _NUMBER_RES:
            found = pattern.findall(str(name or ""))
            if found:
                return int(found[-1])
    return 0


def in_episode_order(items):
    """Sort ``(number, path)`` pairs, or keep the given order if numbers are missing or repeat."""
    items = list(items)
    numbers = [number for number, _path in items]
    if all(numbers) and len(set(numbers)) == len(numbers):
        return sorted(items, key=lambda item: item[0])
    return items


def missing_numbers(numbers):
    """Episode numbers absent between 1 and the highest one."""
    known = {number for number in numbers if number}
    return [n for n in range(1, max(known, default=0)) if n not in known]


def number_ranges(numbers):
    """``[1, 2, 3, 8]`` -> ``"1-3, 8"``."""
    spans = []
    for number in sorted(set(numbers)):
        if spans and number == spans[-1][1] + 1:
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def output_path(folder, name, numbers):
    """A free ``Name E1-E10.mp4`` path, so nothing is ever overwritten."""
    if numbers and all(numbers):
        name = f"{name} E{min(numbers)}-E{max(numbers)}"
    else:
        name = f"{name} merged"
    path, copy = os.path.join(folder, f"{name}.mp4"), 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{name} ({copy}).mp4")
        copy += 1
    return path


def find_ffmpeg(configured=""):
    ffmpeg = resolve_ffmpeg(configured)
    if ffmpeg and os.path.isdir(ffmpeg):
        ffmpeg = os.path.join(ffmpeg, "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    if not ffmpeg or not (os.path.isfile(ffmpeg) or shutil.which(ffmpeg)):
        raise MergeError("FFmpeg was not found. Set it in Settings → Tools.")
    return ffmpeg


def probe(path, ffmpeg):
    """Read one episode's format. FFprobe is not bundled, so ask FFmpeg itself."""
    name = os.path.basename(path)
    if not os.path.isfile(path) or not video_file_is_whole(path):
        raise MergeError(f"This episode is missing or incomplete: {name}")
    try:
        text = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostdin", "-i", path],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=60, creationflags=_NO_WINDOW,
        ).stderr.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MergeError(f"FFmpeg could not read {name}.") from exc
    length = _DURATION_RE.search(text)
    video = audio = None
    for index, kind, codec, rest in _STREAM_RE.findall(text):
        if kind == "Video" and not video and "attached pic" not in rest:
            video = (index, codec, rest)
        elif kind == "Audio" and not audio:
            audio = (index, codec, rest)
    size = _SIZE_RE.search(video[2]) if video else None
    if not length or not size:
        raise MergeError(f"This file is not a video FFmpeg can read: {name}")

    def field(stream, pattern):
        match = re.search(pattern, stream[2]) if stream else None
        return match.group(1) if match else ""

    hours, minutes, seconds = length.groups()
    return Clip(
        path=path,
        duration=int(hours) * 3600 + int(minutes) * 60 + float(seconds),
        width=int(size.group(2)),
        height=int(size.group(3)),
        fps=field(video, r"([\d.]+) fps"),
        has_audio=bool(audio),
        copyable=video[1] in _COPY_VIDEO and (audio[1] if audio else "") in _COPY_AUDIO,
        layout=(
            video[0], video[1], field(video, r"^ \(([^)/]+)\)"), size.groups(),
            field(video, r"SAR (\d+:\d+)"), field(video, r"(\S+) tbn"),
            audio and (audio[0], audio[1], field(audio, r"^ \(([^)/]+)\)"),
                       field(audio, r"(\d+) Hz"), field(audio, r"Hz, ([^,]+)")),
        ),
    )


def can_copy(clips):
    return all(clip.copyable for clip in clips) and len({clip.layout for clip in clips}) == 1


def _run(args, *, report, should_stop):
    """Run FFmpeg, reporting seconds written; raises on failure or Cancel."""
    with tempfile.TemporaryFile() as errors:
        try:
            proc = subprocess.Popen(
                [args[0], "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
                 "-nostats", "-progress", "pipe:1", *args[1:]],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            raise MergeError(f"FFmpeg could not start: {exc}") from exc

        def read():
            for line in proc.stdout:
                key, _, value = line.decode("ascii", "ignore").strip().partition("=")
                if key == "out_time_us" and value.isdigit():
                    report(int(value) / 1_000_000)

        # Read on the side: waiting for a line here would delay Cancel.
        reader = threading.Thread(target=read, daemon=True, name="merge-progress")
        reader.start()
        try:
            while proc.poll() is None:
                check_stop(should_stop)
                time.sleep(0.1)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            reader.join(timeout=2)
            proc.stdout.close()
        if proc.returncode:
            errors.seek(0)
            lines = errors.read().decode("utf-8", "replace").strip().splitlines()
            raise MergeError("FFmpeg failed: " + (lines[-1][:300] if lines else "unknown error"))


def _convert_args(ffmpeg, clip, target, dest):
    width, height, fps = target
    silence = [] if clip.has_audio else [
        "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    return [
        ffmpeg, "-i", clip.path, *silence,
        "-map", "0:V:0", "-map", "0:a:0" if clip.has_audio else "1:a:0",
        "-vf", (
            f"scale=iw*sar:ih,scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p"),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-video_track_timescale", "90000",
        "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2",
        "-t", f"{clip.duration:.3f}", "-f", "mp4", dest,
    ]


def _join_args(ffmpeg, paths, list_path, dest):
    with open(list_path, "w", encoding="utf-8", newline="\n") as handle:
        for path in paths:
            safe = os.path.abspath(path).replace("\\", "/").replace("'", "'\\''")
            handle.write(f"file '{safe}'\n")
    return [
        ffmpeg, "-f", "concat", "-safe", "0", "-i", list_path,
        "-map", "0:V:0", "-map", "0:a:0?", "-c", "copy", "-f", "mp4", dest,
    ]


def merge_videos(paths, dest, *, ffmpeg_location="", should_stop=None, progress=None, log=None):
    """Join ``paths`` in order into ``dest`` (a path that must not exist yet)."""
    paths = list(paths)
    log = log or (lambda *_: None)
    progress = progress or (lambda *_: None)
    if len(paths) < 2:
        raise MergeError("Merging needs at least two downloaded episodes.")
    ffmpeg = find_ffmpeg(ffmpeg_location)
    clips = []
    for path in paths:
        check_stop(should_stop)
        clips.append(probe(path, ffmpeg))
    total = sum(clip.duration for clip in clips)
    copy = can_copy(clips)

    folder = os.path.dirname(os.path.abspath(dest))
    # Converting keeps temporary copies next to the result until the join is done.
    needed = sum(os.path.getsize(path) for path in paths) * (1 if copy else 2)
    try:
        if shutil.disk_usage(folder).free < needed * 1.05:
            raise MergeError(
                f"Not enough free disk space. Merging needs about {needed / 1e9:.1f} GB.")
        work = tempfile.mkdtemp(prefix=".merge-", dir=folder)
    except OSError as exc:
        raise MergeError(f"Cannot write to {folder}: {exc}") from exc
    try:
        if not copy:
            (width, height), _ = Counter((c.width, c.height) for c in clips).most_common(1)[0]
            fps = Counter(c.fps for c in clips if c.fps).most_common(1)
            rate = min(60.0, float(fps[0][0])) if fps else 30.0
            target = (width // 2 * 2, height // 2 * 2, f"{rate or 30.0:g}")
            log(f"The episodes use different formats, so converting them to {width}×{height} first.")
            done = 0.0
            converted = []
            for number, clip in enumerate(clips, start=1):
                part = os.path.join(work, f"{number}.mp4")
                _run(
                    _convert_args(ffmpeg, clip, target, part), should_stop=should_stop,
                    report=lambda at, base=done: progress(min(0.95, (base + at) / total * 0.95)),
                )
                converted.append(part)
                done += clip.duration
            paths = converted
        start = 0.0 if copy else 0.95
        part = os.path.join(work, "merged.mp4")
        _run(
            _join_args(ffmpeg, paths, os.path.join(work, "list.txt"), part),
            should_stop=should_stop,
            report=lambda at: progress(min(0.99, start + at / total * (1 - start))),
        )
        merged = probe(part, ffmpeg).duration
        if abs(merged - total) > max(2.0, total * 0.02):
            raise MergeError(
                f"The merged video is {merged:.0f}s long but should be {total:.0f}s, "
                "so it was not kept.")
        check_stop(should_stop)
        if os.path.exists(dest):
            raise MergeError(f"This file already exists: {os.path.basename(dest)}")
        os.rename(part, dest)
    except OSError as exc:
        raise MergeError(f"Could not save the merged video: {exc}") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
    progress(1.0)
    return dest


__all__ = [
    "MergeError", "StopRequested", "episode_number", "in_episode_order", "merge_videos",
    "missing_numbers", "number_ranges", "output_path",
]
