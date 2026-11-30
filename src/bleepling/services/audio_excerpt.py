"""Short, aligned PCM excerpts for waveform inspection and local listening."""

import subprocess
from array import array
from threading import Thread
from time import monotonic

from bleepling.services.render_service import aligned_bleep_filter


def excerpt(path, offset, start, duration, marks=()):
    rate = 16000
    pos = start + offset
    graph = aligned_bleep_filter(0, pos if pos + duration > 0 else 0, start, start + duration, marks)
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        *(
            ["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono"]
            if pos + duration <= 0
            else ["-ss", str(max(0, pos)), "-i", str(path)]
        ),
        "-filter_complex",
        graph,
        "-map",
        "[aout]",
        "-t",
        str(duration),
        "-ar",
        str(rate),
        "-ac",
        "1",
        "-f",
        "s16le",
        "pipe:1",
    ]
    proc = subprocess.run(
        cmd,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        capture_output=True,
        timeout=20,
        check=False,
    )
    if proc.returncode:
        raise ValueError("Hörprobe konnte nicht aus der Tonspur gelesen werden.")
    return proc.stdout


def peaks(pcm, columns=650):
    samples = array("h")
    samples.frombytes(pcm)
    width = max(1, len(samples) // columns)
    return [
        max((abs(v) for v in samples[i : i + width]), default=0) / 32768
        for i in range(0, len(samples), width)
    ]


def listen(pcm, speed=1, repeat=False, cancel=None):
    command = [
        "ffplay",
        "-loglevel",
        "error",
        "-nodisp",
        "-autoexit",
        "-f",
        "s16le",
        "-ar",
        "16000",
        "-ch_layout",
        "mono",
        "-af",
        f"atempo={speed}",
        "-i",
        "pipe:0",
    ]

    if cancel is not None and cancel.is_set():
        return
    with subprocess.Popen(
        command,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    ) as proc:
        audio = pcm * (2 if repeat else 1)
        # Unter Windows kann das Schreiben in die Pipe von FFplay blockieren. Dieser Thread überwacht den Prozess,
        # damit die Escape-Taste oder die nächste Vorschau auch einen langen Ausschnitt unterbrechen kann.
        feeder = Thread(target=proc.communicate, args=(audio,), daemon=True)
        feeder.start()
        deadline = monotonic() + max(65, len(audio) / (16000 * 2 * speed) + 10)
        try:
            while proc.poll() is None:
                if cancel is not None and cancel.is_set():
                    return
                if monotonic() >= deadline:
                    raise ValueError("Zeitlimit bei der Wiedergabe erreicht.")
                try:
                    proc.wait(timeout=0.08)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                proc.kill()
            feeder.join()
        if proc.returncode:
            raise ValueError(
                "Hörprobe konnte nicht abgespielt werden. Bitte FFplay und das Audiogerät prüfen."
            )
