from __future__ import annotations

import base64
import os
import subprocess
import wave
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

from bleepling.services.environment_service import EnvironmentService
from bleepling.services.render_service import NVENC_PRESET_MAP


def performance_sample(cache_dir=None):
    """Create the German speech benchmark on this PC and reuse the finished WAV."""
    directory = Path(cache_dir) if cache_dir is not None else Path.home() / ".bleepling" / "cache"
    directory.mkdir(parents=True, exist_ok=True)
    sample = directory / "leistungsprobe-v1.wav"

    def valid(path):
        try:
            with wave.open(str(path), "rb") as audio:
                frames = audio.getnframes()
                return (audio.getnchannels() == 1 and audio.getsampwidth() == 2
                        and 2 <= frames / audio.getframerate() <= 30
                        and len(audio.readframes(frames)) == frames * 2)
        except (OSError, EOFError, wave.Error, ZeroDivisionError):
            return False

    if valid(sample):
        return sample
    script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voice = $synth.GetInstalledVoices() | Where-Object {
        $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq 'de'
    } | Select-Object -First 1
    if (-not $voice) { exit 2 }
    $synth.SelectVoice($voice.VoiceInfo.Name)
    $synth.SetOutputToWaveFile($env:BLEEPLING_SAMPLE_TARGET)
    $synth.Speak('Die Fortbildung beginnt heute um neun Uhr. Bitte öffnen Sie das Fenster und lesen Sie den ersten Abschnitt.')
} finally { $synth.Dispose() }
"""
    command = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    with TemporaryDirectory(dir=directory) as temporary:
        target = Path(temporary) / "probe.wav"
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
            env=dict(os.environ, BLEEPLING_SAMPLE_TARGET=str(target)),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 2:
            raise RuntimeError("Für den Sprachtest fehlt eine deutsche Windows-Sprachausgabestimme.")
        if result.returncode or not valid(target):
            raise RuntimeError("Windows konnte die Sprachprobe für den Leistungstest nicht erzeugen.")
        os.replace(target, sample)
    return sample


def run_performance_test(model, extra_paths="", preset="medium", quality=30, notify=lambda message: None, cancel=None):
    env = EnvironmentService().build_runtime_env([p.strip() for p in extra_paths.split(";") if p.strip()])
    cancel = cancel if cancel is not None else Event()
    worker = Path(__file__).with_name("speech_worker.py")
    settings = {}
    results = []

    def run(cmd, timeout):
        if cancel.is_set():
            raise InterruptedError("Leistungs-Selbsttest abgebrochen.")
        deadline = perf_counter() + timeout
        with subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                              text=True, encoding="utf-8", errors="replace") as proc:
            while True:
                try:
                    stdout, stderr = proc.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    if cancel.is_set() or perf_counter() >= deadline:
                        proc.kill()
                        proc.communicate()
                        if cancel.is_set():
                            raise InterruptedError("Leistungs-Selbsttest abgebrochen.")
                        raise subprocess.TimeoutExpired(cmd, timeout)
            if proc.returncode:
                lines = stderr.strip().splitlines()
                raise RuntimeError(lines[-1][:300] if lines else f"Prozesscode {proc.returncode}")
            return stdout

    def measure(label, candidates, probe):
        times = {}
        for backend, parameter in candidates:
            name = f"{label} · {backend.upper()} · {parameter}"
            notify(name)
            try:
                seconds = probe(backend, parameter)
                times[backend] = seconds
                results.append(f"{name}: {seconds:.2f} s")
            except InterruptedError:
                raise
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                reason = "Zeitlimit erreicht" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
                results.append(f"{name}: übersprungen ({reason})")
        return min(times, key=times.get) if times else None

    def speech(backend, compute):
        device = "cuda" if backend == "gpu" else "cpu"
        return float(run([sys.executable, str(worker), model, device, compute, str(sample), "de", "--benchmark"], 360))

    notify("Lokale Sprachprobe vorbereiten")
    try:
        sample = performance_sample()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        results.append(f"Sprachtest übersprungen: {exc}")
        device = None
    else:
        device = measure(f"Whisper {model}", [("gpu", "float16"), ("cpu", "int8")], speech)
    if device:
        settings.update(transcription_mode=device, compute_type="float16" if device == "gpu" else "int8")

    with TemporaryDirectory(prefix="bleepling-benchmark-") as directory:
        target = Path(directory) / "probe.mp4"

        def encode(backend, codec):
            args = (["-preset", NVENC_PRESET_MAP.get(preset, "p5"), "-cq", str(quality)]
                    if backend == "gpu" else ["-preset", preset, "-crf", str(quality)])
            timings = []
            for _ in range(3):
                start = perf_counter()
                run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "lavfi",
                     "-i", "testsrc2=size=1920x1080:rate=25:duration=20", "-c:v", codec, *args, str(target)], 90)
                timings.append(perf_counter() - start)
            frames = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames",
                          "-of", "default=nw=1:nk=1", str(target)], 10)
            if frames.strip() != "500":
                raise ValueError("Unvollständiges Testvideo.")
            return median(timings)

        backend = measure("H.264", [("gpu", "h264_nvenc"), ("cpu", "libx264")], encode)
        if backend:
            settings["render_backend"] = backend

    return settings, results
