from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from bleepling.utils.file_io import atomic_write_text, staged_output

from bleepling.services.time_service import format_time_point, parse_time_point


class RenderCancelledError(RuntimeError):
    pass


class CutService:
    def _ffmpeg(self) -> str | None:
        return shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")

    def _ffprobe(self) -> str | None:
        return shutil.which("ffprobe") or shutil.which("ffprobe.exe")

    def working_video_dir(self, project) -> Path:
        path = project.root_path / "03_processing" / "04_cutting" / "working_video"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def clips_output_dir(self, project) -> Path:
        path = project.input_video_dir
        path.mkdir(parents=True, exist_ok=True)
        return path

    def sanitize_filename(self, text: str, default: str = "clip") -> str:
        text = (text or "").strip()
        if not text:
            text = default
        text = re.sub(r"[\\/:*?\"<>|]+", "_", text)
        text = re.sub(r"\s+", " ", text).strip().replace(" ", "_")
        text = re.sub(r"_+", "_", text)
        return text[:150] or default

    def seconds_to_ts(self, seconds: float) -> str:
        return format_time_point(seconds, clamp_zero=True)

    def ts_to_seconds(self, value: str) -> float:
        point = parse_time_point(value)
        if point is None:
            raise ValueError("Zeitformat muss HH:MM:SS.mmm sein.")
        return point.seconds

    def probe_duration(self, media_path: Path) -> float | None:
        ffprobe = self._ffprobe()
        if not ffprobe or not media_path.exists():
            return None
        try:
            cmd = [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(media_path),
            ]
            result = subprocess.run(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, text=True, check=True)
            return float((result.stdout or "").strip())
        except Exception:
            return None

    def derive_working_video_stem(self, source_files: list[Path]) -> str:
        if not source_files:
            return "arbeitsvideo"
        first = self.sanitize_filename(source_files[0].stem, "video")
        if len(source_files) == 1:
            return f"{first}_arbeitsvideo"
        return f"{first}_plus_{len(source_files)-1}_weitere_arbeitsvideo"

    def working_manifest_path(self, working_video_path: Path) -> Path:
        return working_video_path.with_suffix(".json")

    @staticmethod
    def _file_signature(path: Path) -> dict:
        stat = path.stat()
        return {"name": path.name, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}

    def write_working_manifest(self, working_video_path: Path, source_files: list[Path]) -> None:
        payload = {
            "sources": [p.name for p in source_files],
            "source_files": [self._file_signature(p) for p in source_files],
            "output": self._file_signature(working_video_path),
        }
        atomic_write_text(self.working_manifest_path(working_video_path), json.dumps(payload, ensure_ascii=False, indent=2))

    def list_working_videos(self, project) -> list[Path]:
        directory = self.working_video_dir(project)
        return sorted([p for p in directory.iterdir() if p.is_file() and p.suffix.lower() == ".mp4"], key=lambda p: p.name.lower())

    def find_matching_working_video(self, project, source_files: list[Path]) -> Path | None:
        if not source_files:
            return None
        if not all(path.is_file() for path in source_files):
            return None
        wanted = [self._file_signature(p) for p in source_files]
        for path in self.list_working_videos(project):
            try:
                manifest = json.loads(self.working_manifest_path(path).read_text(encoding="utf-8"))
                if manifest.get("source_files") == wanted and manifest.get("output") == self._file_signature(path):
                    return path
            except (OSError, ValueError, AttributeError):
                continue
        return None

    def build_working_video(
        self,
        project,
        source_files: list[Path],
        output_stem: str | None = None,
        proc_callback=None,
        cancel_event=None,
    ) -> Path:
        ffmpeg = self._ffmpeg()
        if not ffmpeg:
            raise RuntimeError("FFmpeg wurde nicht gefunden.")
        if not source_files:
            raise ValueError("Es wurden keine Quellvideos ausgewählt.")
        stem = output_stem or self.derive_working_video_stem(source_files)
        target = self.working_video_dir(project) / f"{self.sanitize_filename(stem, 'arbeitsvideo')}.mp4"
        if target.exists():
            matching = self.find_matching_working_video(project, source_files)
            if matching and not output_stem:
                target = matching
            elif matching != target:
                base = target
                index = 2
                while target.exists():
                    target = base.with_stem(f"{base.stem}_{index}")
                    index += 1
        if len(source_files) == 1:
            cmd = [
                ffmpeg, "-y",
                "-i", str(source_files[0]),
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "18",
                "-c:a", "aac",
                "-movflags", "+faststart",
                str(target),
            ]
        else:
            inputs: list[str] = []
            parts: list[str] = []
            for idx, path in enumerate(source_files):
                inputs.extend(["-i", str(path)])
                parts.append(f"[{idx}:v:0][{idx}:a:0]")
            filter_complex = "".join(parts) + f"concat=n={len(source_files)}:v=1:a=1[v][a]"
            cmd = [
                ffmpeg, "-y", *inputs,
                "-filter_complex", filter_complex,
                "-map", "[v]",
                "-map", "[a]",
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "18",
                "-c:a", "aac",
                "-movflags", "+faststart",
                str(target),
            ]
        self._run(cmd, "Arbeitsvideo konnte nicht erzeugt werden.", proc_callback=proc_callback, cancel_event=cancel_event, output_path=target)
        self.write_working_manifest(target, source_files)
        return target

    def create_clip(
        self,
        project,
        working_video: Path,
        start_s: float,
        end_s: float,
        title: str,
        proc_callback=None,
        cancel_event=None,
    ) -> Path:
        ffmpeg = self._ffmpeg()
        if not ffmpeg:
            raise RuntimeError("FFmpeg wurde nicht gefunden.")
        if not working_video.exists():
            raise FileNotFoundError("Arbeitsvideo wurde nicht gefunden.")
        if end_s <= start_s:
            raise ValueError("Ende muss hinter Beginn liegen.")
        name = self.sanitize_filename(title, "clip")
        target = self.clips_output_dir(project) / f"{name}.mp4"
        index = 2
        while target.exists():
            target = self.clips_output_dir(project) / f"{name}_{index}.mp4"
            index += 1
        cmd = [
            ffmpeg, "-y",
            "-ss", self.seconds_to_ts(start_s),
            "-to", self.seconds_to_ts(end_s),
            "-i", str(working_video),
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "18",
            "-c:a", "aac",
            "-movflags", "+faststart",
            str(target),
        ]
        self._run(cmd, f"Clip '{name}' konnte nicht erzeugt werden.", proc_callback=proc_callback, cancel_event=cancel_event, output_path=target)
        return target

    def open_in_system(self, path: Path) -> None:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", str(path)])
        elif shutil.which("open"):
            subprocess.Popen(["open", str(path)])
        else:
            raise RuntimeError("Der Zielpfad kann auf diesem System nicht automatisch geöffnet werden.")

    def _run(self, cmd: list[str], error_prefix: str, proc_callback=None, cancel_event=None, *, output_path: Path) -> None:
        with staged_output(output_path) as pending:
            cmd = [cmd[0], "-nostdin", "-loglevel", "error", *cmd[1:-1], str(pending)]
            try:
                with subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                      text=True, encoding="utf-8", errors="replace") as proc:
                    if callable(proc_callback):
                        proc_callback(proc)
                    if cancel_event is not None and cancel_event.is_set():
                        proc.terminate()
                    _, stderr = proc.communicate()
                    if cancel_event is not None and cancel_event.is_set():
                        raise RenderCancelledError("Renderprozess wurde abgebrochen.")
                    if proc.returncode:
                        raise RuntimeError(f"{error_prefix} {stderr[-5000:]}".strip())
            finally:
                if callable(proc_callback):
                    proc_callback(None)
