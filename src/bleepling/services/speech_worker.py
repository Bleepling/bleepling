"""Isolated native inference for both transcription and the hardware benchmark."""

import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

if __package__:
    from .subtitle_credits import clean_credit_segments
else:  # Also launched directly in an isolated Python process.
    from subtitle_credits import clean_credit_segments


def main():
    from faster_whisper import WhisperModel

    session = sys.argv[1] == "--session"
    if session:
        model, device, compute, language = sys.argv[2:]
    else:
        model, device, compute, audio, language, output = sys.argv[1:]
    # Für den Leistungsvergleich, die Stapelverarbeitung und einzelne Dateien gilt dieselbe CPU-Begrenzung.
    options = dict(device=device, compute_type=compute, cpu_threads=4)
    try:
        engine = WhisperModel(model, local_files_only=True, **options)
    except (OSError, FileNotFoundError):
        engine = WhisperModel(model, **options)

    def transcribe(audio, fillers=False):
        options = dict(initial_prompt="Wortgetreu mit Fülllauten wie äh, ähm, hm.", condition_on_previous_text=False) if fillers else {}
        segments, info = engine.transcribe(audio, language=language, word_timestamps=True,
                                           vad_filter=not fillers, **options)
        return list(segments), info

    if not session and output == "--benchmark":
        timings = []
        for run in range(4):
            start = perf_counter()
            segments, _ = transcribe(audio)
            elapsed = perf_counter() - start
            words = {
                word.word.strip(" .,!?").casefold()
                for seg in segments
                for word in seg.words or []
                if word.start is not None and word.end is not None and word.end > word.start
            }
            if len(words.intersection({"fortbildung", "neun", "fenster", "lesen", "abschnitt", "heute"})) < 2:
                raise RuntimeError("Sprachprobe ohne verwertbare deutsche Wortzeitstempel.")
            if run:
                timings.append(elapsed)
        print(json.dumps(median(timings)))
        return

    def write_words(audio, output, fillers=False):
        segments, info = transcribe(audio, fillers)
        payload = {
            "source_file": Path(audio).name,
            "language": info.language,
            "language_probability": info.language_probability,
            "duration": info.duration,
            "model": model,
            "device": device,
            "compute_type": compute,
            "segments": [
                {
                    "id": seg.id,
                    "start": seg.start,
                    "end": seg.end,
                    "text": seg.text,
                    "words": [
                        {"word": w.word, "start": w.start, "end": w.end, "probability": w.probability}
                        for w in seg.words or []
                    ],
                }
                for seg in segments
            ],
        }
        if not fillers:
            payload["segments"] = clean_credit_segments(payload["segments"])
        with Path(output).open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)

    if session:
        for line in sys.stdin:
            write_words(*json.loads(line))
            print("fertig", flush=True)
    else:
        write_words(audio, output)


if __name__ == "__main__":
    main()
