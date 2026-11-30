"""Local, resumable filler review on the selected output soundtrack."""
import hashlib
import json
from pathlib import Path
import re
import tempfile
import wave

from bleepling.services.recordings import probe, stamp


def source_key(cat, rec):
    key = rec["output"] or rec["id"]
    identity = [key, stamp(cat.path(key)), rec["output_offset"], rec["duration"], stamp(cat.path(rec["id"]))]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]


def approved_fillers(cat, rec):
    return cat.rows("SELECT start,end,status FROM filler_hit WHERE rec=? AND source=? AND status='Stumm' ORDER BY start",
                    (rec["id"], source_key(cat, rec)))


def scan_position(cat, key, source):
    rows = cat.rows("SELECT position FROM filler_progress WHERE rec=? AND source=?", (key, source))
    return rows[0]["position"] if rows else 0


def candidates(wav, raw, origin, left, right):
    import numpy as np

    with wave.open(str(wav)) as handle:
        rate = handle.getframerate()
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").astype(float)
    for segment in json.loads(raw.read_text(encoding="utf8"))["segments"]:
        for word in segment["words"]:
            label = word["word"].strip(" .,;:!?…–-").casefold()
            if not re.fullmatch(r"(?:ä+h*m*|äh+m+|ö+h+m*)", label):
                continue
            a, b = word["start"], word["end"]
            if a is None or b is None or not 0.08 <= b-a <= 1.5:
                continue
            # Leise Ränder innerhalb der geschätzten Wortgrenzen in Schritten von 10 ms abschneiden.
            first = max(0, round(a * rate))
            data = samples[first:round(b * rate)]
            hop = rate // 100
            frames = len(data) // hop
            if not frames:
                continue
            rms = np.sqrt(np.mean(data[:frames*hop].reshape(frames, hop)**2, axis=1))
            voiced = np.flatnonzero(rms >= max(55, rms.max() * .09))
            if len(voiced) < 7:
                continue
            # Whisper erfasst über eine Sprechpause hinweg manchmal noch das Ende des vorigen Wortes.
            # Nur den dominierenden zusammenhängenden Laut zum Stummschalten auswählen.
            islands = np.split(voiced, np.flatnonzero(np.diff(voiced) > 5) + 1)
            voiced = max(islands, key=lambda island: np.sum(rms[island]**2))
            if len(voiced) < 7:
                continue
            start = max(0, origin + a + .01 * voiced[0] - .005)
            end = min(origin + b, origin + a + .01 * (voiced[-1]+1) + .005)
            if left <= (start + end)/2 < right:
                yield round(start, 3), round(end, 3), label


def scan(workflow, rec, source, report):
    cat = workflow.cat
    key = rec["id"]
    audio = cat.path(rec["output"] or key)
    duration, offset = rec["duration"], rec["output_offset"]
    media_end = probe(audio)[0]
    settings = cat.project.read_settings()
    left = scan_position(cat, key, source)
    count = cat.rows("SELECT COUNT(*) AS n FROM filler_hit WHERE rec=? AND source=?", (key, source))[0]["n"]
    try:
        with tempfile.TemporaryDirectory(prefix="bleepling-fuelllaute-") as folder:
            wav, raw = Path(folder)/"ton.wav", Path(folder)/"worte.json"
            while left < duration:
                workflow.check()
                right = min(duration, left + 24)
                start, end = max(0, left + offset - 2), min(media_end, right + offset + 2)
                hits = []
                if end > start:
                    workflow.command(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-i", str(audio),
                                      "-map", "0:a:0", "-t", str(end-start), "-ar", "16000", "-ac", "1", str(wav)])
                    workflow.recognize(wav, raw, settings, fillers=True)
                    hits = list(candidates(wav, raw, start-offset, left, right))
                workflow.check()
                if source_key(cat, cat.recording(key)) != source:
                    raise ValueError("Tonquelle geändert. Bitte die Fülllautprüfung erneut öffnen.")
                with cat.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    # Erst unter der Schreibsperre prüfen, ob ein anderer Suchlauf diesen Block inzwischen abgeschlossen hat.
                    if scan_position(cat, key, source) != left:
                        raise ValueError("Eine weitere Prüfung dieser Aufnahme läuft.")
                    for a,b,label in hits:
                        # Bei überlappenden Erkennungsfenstern kann dieselbe Silbe auf beiden Seiten der Blockgrenze erkannt werden.
                        if not db.execute("SELECT 1 FROM filler_hit WHERE rec=? AND source=? AND start<? AND end>?",
                                          (key, source, b, a)).fetchone():
                            db.execute("INSERT INTO filler_hit(rec,source,start,end,label) VALUES(?,?,?,?,?)",
                                       (key, source, a, min(duration,b), label))
                            count += 1
                    db.execute("INSERT OR REPLACE INTO filler_progress VALUES(?,?,?)", (key, source, right))
                left = right
                report(right, count)
    finally:
        workflow.close_engine()
