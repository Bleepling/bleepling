from __future__ import annotations

from collections import deque
from pathlib import Path
import shutil
import subprocess


NVENC_PRESET_MAP = {
    "ultrafast": "p1",
    "superfast": "p2",
    "veryfast": "p3",
    "fast": "p4",
    "medium": "p5",
    "slow": "p6",
    "veryslow": "p7",
}


def find_ffmpeg() -> str | None:
    return shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")


def find_ffprobe() -> str | None:
    return shutil.which("ffprobe") or shutil.which("ffprobe.exe")


def run_simple_command(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, text=True, encoding="utf-8", errors="replace")


def parse_progress_line(line: str) -> tuple[str, object] | None:
    text = (line or "").strip()
    if not text:
        return None
    if text.startswith("frame="):
        try:
            return ("frame", int(text.split("=", 1)[1]))
        except ValueError:
            return None
    if text.startswith("out_time_ms="):
        try:
            return ("out_time_seconds", float(text.split("=", 1)[1]) / 1_000_000.0)
        except Exception:
            return None
    if text.startswith("out_time_us="):
        try:
            return ("out_time_seconds", float(text.split("=", 1)[1]) / 1_000_000.0)
        except Exception:
            return None
    if text.startswith("total_size="):
        try:
            return ("total_size", int(text.split("=", 1)[1]))
        except Exception:
            return ("total_size", 0)
    if text.startswith("speed="):
        return ("speed", text.split("=", 1)[1].strip() or "-")
    if text.startswith("progress="):
        return ("progress", text.split("=", 1)[1].strip() or "")
    return None


def build_bleep_audio_filter(
    intervals: list[tuple[float, float, float]],
    freq: int,
    gain: float,
    sample_rate: int = 48000,
    *,
    smooth_edges: bool = False,
) -> str:
    # Ein Ausdruck ersetzt die Originalsamples in jedem Kanal. Die Suche in einem ausgeglichenen Baum
    # vermeidet bei mehrstündigen Aufnahmen eine Kette verzögerter Audiopuffer.
    merged: list[tuple[float, float]] = []
    for start, end, duration in sorted(intervals):
        end = end if end > start else start + duration
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    def active(lo: int, hi: int) -> str:
        if hi - lo == 1:
            start, end = merged[lo]
            if smooth_edges:
                # Abstand zur nächsten Grenze. Innerhalb des geschützten Intervalls ist er positiv.
                return f"min(t-{start:.9f},{end:.9f}-t)"
            # Rundungsfehler der Gleitkommarechnung genau an einer Samplegrenze berücksichtigen.
            return f"between(t,{start - 1e-9:.9f},{end + 1e-9:.9f})"
        mid = (lo + hi) // 2
        boundary = (merged[mid - 1][1] + merged[mid][0]) / 2 if smooth_edges else merged[mid][0] - 1e-9
        return f"if(lt(t,{boundary:.9f}),{active(lo, mid)},{active(mid, hi)})"

    if not merged:
        return "[0:a:0]anull[aout]"
    tone = f"{0.125 * gain:.8f}*sin(2*PI*{freq}*t)"
    if smooth_edges:
        # Den Originalton nur außerhalb der Markierung ein- und ausblenden. Innerhalb der Markierung,
        # einschließlich der ersten und letzten 4 ms, wird der Ersatzton ohne Originalsamples berechnet.
        distance = active(0, len(merged))
        return (
            f"[0:a:0]aeval='st(0,{distance});if(gte(ld(0),-1e-9),"
            f"({tone})*clip(250*ld(0),0,1),val(ch)*clip(-250*ld(0),0,1))':c=same[aout]"
        )
    return f"[0:a:0]aeval='if({active(0, len(merged))},{tone},val(ch))':c=same[aout]"


def aligned_bleep_filter(audio_index, audio_pos, start, end, marks, *, stereo_preview=False):
    """Render all confirmed intervals on the video timeline, including external-track delay."""
    intervals = [
        (max(0, m["start"] - start), min(end, m["end"]) - start, 0)
        for m in marks
        if m["status"] == "Bleep" and m["start"] < end and m["end"] > start
    ]
    prep = f"[{audio_index}:a:0]"
    if stereo_preview:
        prep += "aformat=sample_rates=48000:channel_layouts=stereo,"
    prep += "asetpts=PTS-STARTPTS"
    if audio_pos < 0:
        prep += f",adelay={round(-audio_pos * 1000)}:all=1"
    silent = [(max(0, m["start"] - start), min(end, m["end"]) - start, 0)
              for m in marks if m["status"] == "Stumm" and m["start"] < end and m["end"] > start]
    graph = prep + ",apad[aligned];"
    input_label = "[aligned]"
    if silent:
        mute = build_bleep_audio_filter(silent, 0, 0, smooth_edges=True)
        graph += mute.replace("[0:a:0]", input_label).replace("[aout]", "[muted];")
        input_label = "[muted]"
    # Namen zuletzt überpiepen, damit der Piepton auch bei einem überlappenden stummgeschalteten Fülllaut hörbar bleibt.
    return graph + build_bleep_audio_filter(intervals, 1000, 1, smooth_edges=True).replace("[0:a:0]", input_label)



def prepare_filter_command(cmd, work_dir):
    cmd = list(cmd)
    if "-filter_complex" in cmd and len(subprocess.list2cmdline(cmd)) > 12000:
        index = cmd.index("-filter_complex")
        graph_path = work_dir / "filter.txt"
        graph_path.write_text(cmd[index + 1], encoding="utf-8")
        version = subprocess.run(
            [cmd[0], "-version"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=True,
        ).stdout.split()
        major = version[2].lstrip("n").split(".")[0] if len(version) > 2 else ""
        option = "-filter_complex_script" if major.isdigit() and int(major) < 7 else "-/filter_complex"
        cmd[index : index + 2] = [option, str(graph_path)]
    return cmd


def run_render_command(cmd, work_dir: Path, duration, progress, cancel, set_proc, *, frame_rate=None):
    """Stream progress and diagnostics from one pipe and keep only recent errors."""
    cmd = prepare_filter_command(cmd,work_dir)
    errors = deque(maxlen=24)
    if cancel.is_set():
        raise InterruptedError("Rendern wurde abgebrochen.")
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)) as proc:
        set_proc(proc)
        try:
            if cancel.is_set():
                proc.terminate()
            speed = "-"
            for line in proc.stdout:
                event = parse_progress_line(line)
                if event is None:
                    errors.append(line.strip()[:500])
                elif event[0] == "speed":
                    speed = event[1]
                elif event[0] == ("frame" if frame_rate else "out_time_seconds"):
                    # With a constant video rate the encoded frames track the picture even if audio runs ahead.
                    seconds = float(event[1]) / frame_rate if frame_rate else float(event[1])
                    pct = min(99.9 if frame_rate else 100.0, max(0.0, seconds / duration * 100)) if duration else 0.0
                    progress({"kind": "progress", "percent": pct,
                              "label": f"{pct:.1f} % | Medienzeit {seconds:.1f} s | Tempo {speed}"})
            rc = proc.wait()
        finally:
            set_proc(None)
    if cancel.is_set():
        raise InterruptedError("Rendern wurde abgebrochen.")
    if rc:
        raise RuntimeError("\n".join(errors) or f"FFmpeg-Fehler {rc}")
