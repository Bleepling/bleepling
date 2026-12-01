"""Resumable local transcription and verified exports on the recording timeline."""

import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from bleepling.services.image_masks import masks, video_filters, video_origin
from bleepling.services.omissions import omissions, kept_ranges, film_time, duration, filter_cuts
from bleepling.services.fillers import approved_fillers
from bleepling.services.spelling import learned_words, remembered, save_learned_edits
from bleepling.services.bleeping_service import BleepingService
from bleepling.services.person_names import MODEL_VERSION, proposals
from bleepling.services.subtitle_credits import clean_credit_words, credit_ranges
from bleepling.services.recordings import probe, stamp
from bleepling.services.render_service import (
    NVENC_PRESET_MAP,
    aligned_bleep_filter,
    run_render_command,
)
from bleepling.services.time_service import format_time_point
from bleepling.utils.file_io import atomic_write_text, staged_output


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:24]


def map_topics(cmd, folder, topics, intro_seconds):
    if topics:
        metadata = folder / "kapitel.ffmeta"
        lines = [";FFMETADATA1"]
        if topics[0][0] + intro_seconds >= .001:
            first = round((topics[0][0] + intro_seconds)*1000)
            lines.extend(["[CHAPTER]", "TIMEBASE=1/1000", "START=0", f"END={first}", "title=Filmstart"])
        for begin, finish, title in topics:
            escaped = "".join("\\" + ch if ch in "\\=;#\n" else ch for ch in title.replace("\r", ""))
            lines.extend(["[CHAPTER]", "TIMEBASE=1/1000", f"START={round((intro_seconds+begin)*1000)}",
                          f"END={round((intro_seconds+finish)*1000)}", f"title={escaped}"])
        metadata.write_text("\n".join(lines)+"\n", encoding="utf8")
        index = cmd.count("-i")
        cmd[cmd.index("-filter_complex"):cmd.index("-filter_complex")] = ["-f","ffmetadata","-i",str(metadata)]
        cmd[cmd.index("-map_chapters")+1] = str(index)
        cmd[cmd.index("-map_metadata")+1] = str(index)


class Workflow:
    chunk_seconds = 300

    def __init__(self, catalogue):
        self.cat = catalogue
        self.cancel = threading.Event()
        self.proc = None
        self.engine = None
        self.engine_device = None
        self.engine_errors = None
        self.guard = threading.Lock()
        self.service = BleepingService()

    def set_proc(self, proc):
        with self.guard:
            self.proc = proc
            if proc and self.cancel.is_set() and proc.poll() is None:
                proc.terminate()

    def pause(self):
        self.cancel.set()
        with self.guard:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError("Pausiert")

    def command(self, command, env=None):
        self.check()
        with subprocess.Popen(
            command,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        ) as proc:
            self.set_proc(proc)
            try:
                _, errors = proc.communicate()
            finally:
                self.set_proc(None)
        self.check()
        if proc.returncode:
            raise RuntimeError(errors.decode("utf-8", "replace")[-1000:] or f"Prozesscode {proc.returncode}")

    def recognize(self, wav, target, cfg, *, fillers=False):
        mode = cfg["transcription_mode"]
        devices = ["cpu"] if mode == "cpu" else ["cuda"] if mode == "gpu" else ["cuda", "cpu"]
        paths = [p for p in str(cfg["extra_cuda_paths"]).split(";") if p.strip()]
        env = self.service.environment_service.build_runtime_env(paths)
        if self.engine is not None:
            devices = devices[devices.index(self.engine_device) :]
        for device in devices:
            self.check()
            try:
                if self.engine is None:
                    self.engine_errors = tempfile.TemporaryFile()
                    self.engine = subprocess.Popen(
                        [
                            sys.executable,
                            str(Path(__file__).with_name("speech_worker.py")),
                            "--session",
                            cfg["whisper_model"],
                            device,
                            "int8" if device == "cpu" else cfg["compute_type"],
                            self.cat.project.language,
                        ],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=self.engine_errors,
                        env=env,
                        creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
                        | getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        text=True,
                        encoding="utf-8",
                    )
                    self.engine_device = device
                self.set_proc(self.engine)
                self.engine.stdin.write(json.dumps([str(wav), str(target), fillers]) + "\n")
                self.engine.stdin.flush()
                reply = self.engine.stdout.readline().strip()
                self.check()
                if reply != "fertig":
                    self.engine_errors.seek(0)
                    raise RuntimeError(
                        self.engine_errors.read()[-1200:].decode("utf-8", "replace")
                        or "Spracherkennung beendet."
                    )
                return
            except (OSError, RuntimeError):
                self.check()
                self.close_engine()
                if device == devices[-1]:
                    raise
            finally:
                self.set_proc(None)

    def close_engine(self):
        if self.engine is not None:
            try:
                self.engine.stdin.close()
            except OSError:
                pass
            try:
                self.engine.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.engine.kill()
                self.engine.wait()
            self.engine.stdout.close()
            self.engine = None
        if self.engine_errors is not None:
            self.engine_errors.close()
            self.engine_errors = None

    def transcribe(self, key, rev, progress, chunk=300):
        try:
            self._transcribe(key, rev, progress, chunk)
        finally:
            self.close_engine()

    def _transcribe(self, key, rev, progress, chunk):
        cat = self.cat
        rec = cat.recording(key)
        if rev != cat.revision(rec):
            raise ValueError("Die Tonzuordnung oder Quelle wurde geändert. Auftrag neu anlegen.")
        source = cat.path(rec["speech"] or key)
        source_duration = probe(source)[0]
        cfg = cat.project.read_settings()
        duration, offset = rec["duration"], rec["speech_offset"]
        cache = cat.project.transcription_json_dir / f"aufnahme-{key}" / f"{rev}-{chunk}"
        cache.mkdir(parents=True, exist_ok=True)
        words = []
        with tempfile.TemporaryDirectory(dir=cache) as workspace:
            wav = Path(workspace) / "abschnitt.wav"
            raw = Path(workspace) / "woerter.json"
            for index in range(math.ceil(duration / chunk)):
                self.check()
                left, right = index * chunk, min((index + 1) * chunk, duration)
                saved = cache / f"{index}.json"
                part = json.loads(saved.read_text(encoding="utf-8")) if saved.exists() else None
                # An older block containing repeated credits can also be missing real speech.
                if part is None or credit_ranges(part, whole_segment=True):
                    start, end = max(0, left + offset - 2), min(source_duration, right + offset + 2)
                    part = []
                    if end > start:
                        self.command(
                            [
                                "ffmpeg",
                                "-v",
                                "error",
                                "-y",
                                "-ss",
                                str(start),
                                "-i",
                                str(source),
                                "-map",
                                "0:a:0",
                                "-t",
                                str(end - start),
                                "-ac",
                                "1",
                                "-ar",
                                "16000",
                                str(wav),
                            ]
                        )
                        self.recognize(wav, raw, cfg)
                        for segment in json.loads(raw.read_text(encoding="utf-8"))["segments"]:
                            for w in segment["words"]:
                                # Die Erkennung zählt ab Ausschnittbeginn. Erst auf Aufnahmezeit umrechnen, dann das Wort über seine Mitte einem Block zuordnen.
                                a, b = (float(w[t]) + start - offset for t in ("start", "end"))
                                if left <= (a + b) / 2 < right and min(duration, b) > max(0, a):
                                    part.append(
                                        dict(word=w["word"].strip(), start=max(0, a), end=min(duration, b))
                                    )
                    atomic_write_text(saved, json.dumps(part, ensure_ascii=False), encoding="utf-8")
                # Durch die Überlappung kann die Wortmitte bei erneuter Erkennung auf die andere Seite der Blockgrenze rutschen.
                if (
                    words
                    and part
                    and words[-1]["word"].casefold() == part[0]["word"].casefold()
                    and words[-1]["end"] > part[0]["start"]
                ):
                    words[-1]["end"] = max(words[-1]["end"], part.pop(0)["end"])
                words.extend(part)
                progress(95 * right / duration)
            self.check()
            words = clean_credit_words(words)  # Include resumed blocks from older versions.
            corrected, spelling_edits = learned_words(words, remembered())
            marks = [(key, rev, *m) for m in proposals(corrected, cat.project, self.check)]
            self.check()
            with cat.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                if rev != cat.revision(cat.recording(key)):
                    raise ValueError("Quelle während der Transkription geändert.")
                db.execute("DELETE FROM word WHERE rec=? AND revision=?", (key, rev))
                db.executemany(
                    "INSERT INTO word VALUES(?,?,?,?,?,?)",
                    (
                        (key, rev, w["start"], w["end"], w["word"], self.service.normalize_name(w["word"]))
                        for w in words
                    ),
                )
                save_learned_edits(db,(key,rev),spelling_edits)
                if not db.execute(
                    "SELECT 1 FROM mark WHERE rec=? AND revision=? LIMIT 1", (key, rev)
                ).fetchone():
                    db.execute(
                        "INSERT OR REPLACE INTO preference VALUES(?,?)",
                        (f"namensuche:{key}:{rev}", MODEL_VERSION),
                    )
                db.executemany(
                    "INSERT OR IGNORE INTO mark(rec,revision,start,end,label,status) VALUES(?,?,?,?,?,?)",
                    marks,
                )
                db.execute("UPDATE recording SET transcript=? WHERE id=?", (rev, key))

    def export_state(self, key, settings=None):
        cat = self.cat
        rec = cat.recording(key)
        rev = cat.revision(rec)
        corrections = cat.rows("SELECT start,end,original,replacement FROM word_correction "
                               "WHERE rec=? AND revision=? ORDER BY start,end,original", (key, rev))
        return digest(
            [
                rev,
                rec["output"],
                rec["output_offset"],
                stamp(cat.path(rec["output"] or key)),
                [(m["start"], m["end"], m["status"]) for m in cat.marks(key, rev)],
                settings if settings is not None else {k: v for k, v in cat.project.read_settings().items() if k.startswith("render_")},
                *[(m["start"],m["end"],"Auslassen") for m in omissions(cat,key)],
                *[("Bildschwärzung", m) for m in masks(cat,key)],
                *approved_fillers(cat, rec),
                *([corrections] if corrections else []),
                *cat.rows("SELECT start,end,text FROM phrase_edit WHERE rec=? AND revision=? ORDER BY start",
                          (key, rev)),
                *cat.rows("SELECT start,end,source_hash,body FROM reading_edit WHERE rec=? AND revision=? "
                          "ORDER BY start,end", (key, rev)),
            ]
        )

    def chapter_transcript(self, key, rev, start, end, marks, intro_seconds=0):
        words = self.cat.rows(
            "SELECT start,end,text FROM edited_word WHERE rec=? AND revision=? AND start<? AND end>? ORDER BY start,sequence",
            (key, rev, end, start),
        )
        bleeps = sorted((m["start"], m["end"]) for m in marks if m["status"] == "Bleep")
        index = 0
        previous_index = None
        lines = []
        line_start = None
        previous_end = start
        for word in words:
            if not start <= (word["start"] + word["end"]) / 2 < end:
                continue
            while index < len(bleeps) and bleeps[index][1] <= word["start"]:
                index += 1
            hidden = index < len(bleeps) and bleeps[index][0] < word["end"]
            if hidden and previous_index == index:
                previous_end = word["end"]
                continue
            previous_index = index if hidden else None
            token = "[Bleep]" if hidden else word["text"].strip()
            if not token:
                continue
            point = max(start, word["start"])
            if line_start is None or point - line_start >= 15 or point - previous_end > 1.5:
                lines.append([f"[{format_time_point(point - start + intro_seconds)}]"])
                line_start = point
            lines[-1].append(token)
            previous_end = word["end"]
        return (
            "\n".join(" ".join(line) for line in lines) + "\n"
            if lines
            else "Keine erkannten Wörter in diesem Kapitel.\n"
        )

    def film_transcript(self,key,rev,spans,marks,offset=0):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.reading_text import paragraphs
        parts = []
        empty = "Keine erkannten Wörter in diesem Kapitel.\n"
        for start,end in spans:
            edits = self.cat.rows("SELECT 1 FROM reading_edit WHERE rec=? AND revision=? AND start<? AND end>? LIMIT 1",
                                  (key, rev, end, start))
            if edits:
                lines = []
                for row in paragraphs(CutMarkers(self.cat, key, rev), (start, end)):
                    if row.review:
                        raise ValueError("Die Textgrundlage hat sich geändert. Bitte in Schritt 6 "
                                         "das fertige Transkript erneut prüfen und speichern.")
                    if row.body:
                        time = format_time_point(max(0, row.start-start) + offset)
                        lines.append(f"[{time}] {row.body}\n")
                part = "".join(lines)
            else:
                part = self.chapter_transcript(key,rev,start,end,marks,offset)
            if part != empty:
                parts.append(part)
            offset += end-start
        return "".join(parts) or empty

    def export(self, key, spec, progress):
        cat = self.cat
        rec = cat.recording(key)
        rev = cat.revision(rec)
        if rev != rec["transcript"] or self.export_state(key, spec.get("render_settings")) != spec["state"]:
            raise ValueError("Transkript, Zuordnung oder Entscheidungen geändert. Ausgabe neu einreihen.")
        marks = cat.marks(key, rev)
        a, b = spec["start"], spec["end"]
        cat.validate_range(key, a, b)
        spans = kept_ranges(a,b,omissions(cat,key))
        cut = spans != [(a,b)]
        if not spans:
            raise ValueError("Der gesamte Ausgabebereich ist zum Auslassen markiert.")
        # Offene Treffer sperren den Export nur dort, wo der Abschnitt nach dem Schnitt noch enthalten ist.
        if any(m["status"]=="Offen" and any(m["end"]>left and m["start"]<right for left,right in spans) for m in marks):
            raise ValueError("Im Ausgabebereich sind noch Treffer offen.")
        folder = cat.project.output_video_dir if spec["video"] else cat.project.output_audio_dir
        target = (cat.project.root / spec["target"]).resolve()
        if spec.get("export_dir"):
            folder = cat.project.root / spec["export_dir"]
        if target.parent != folder.resolve() or target.suffix.lower() not in ((".mp4",".mkv") if spec["video"] else (".m4a",)):
            raise ValueError("Ausgabeziel passt nicht zu diesem Projekt. Bitte Auftrag neu anlegen.")

        with_text = bool(spec.get("chapter_transcript"))
        outputs = [(target, spec.get("target_stamp"))]
        if with_text:
            outputs.append((target.with_suffix(".txt"), spec.get("text_stamp")))

        def check_target():
            if any((stamp(path) if path.exists() else None) != expected for path, expected in outputs):
                raise ValueError(
                    "Die Zieldatei wurde seit der Planung geändert. Bitte die Ausgabe erneut einreihen."
                )

        check_target()
        src = cat.path(key)
        audio = cat.path(rec["output"] or key)
        audio_pos = a + rec["output_offset"]
        length = b - a
        settings = spec.get("render_settings") or cat.project.read_settings()
        cards = {**settings.get("render_cards", {}), **spec.get("card_override", {})} if spec["video"] else {}
        scale = settings.get("render_scale", "")
        width = int(scale.split()[0]) if scale.startswith(("1280 ", "1920 ")) else None
        partial = a != 0 or b != rec["duration"] or width is not None
        if audio_pos >= probe(audio)[0] or audio_pos + length <= 0:
            raise ValueError("Die Tonspur deckt diesen Bereich nicht ab.")
        free = shutil.disk_usage(target.parent).free
        estimate = (src.stat().st_size / rec["duration"] if spec["video"] else 24000) * length
        if free < estimate * 1.1 + 1024 * 1024:
            raise ValueError("Zu wenig freier Speicher für die geschätzte Ausgabe.")
        video = spec["video"]
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-progress", "pipe:1"]
        if video:
            cmd += ["-ss", str(a), "-i", str(src)]
        cmd += ["-ss", str(max(0, audio_pos)), "-i", str(audio)]
        if spec.get("mute_fillers"):
            marks = marks + approved_fillers(cat, rec)
        graph = aligned_bleep_filter(int(video), audio_pos, a, b, marks)
        video_input = "[0:V:0]"
        rectangles = masks(cat, key) if video else []
        masking = video_filters(rectangles, a, b, video_origin(src)) if rectangles else ""
        if masking:
            graph = f"[0:V:0]{masking}[masked];" + graph
            video_input = "[masked]"
            partial = True
        if cut:
            graph = filter_cuts(graph,a,b,spans,video,video_input) + ";[cut_audio]anull[aout]"
            video_input = "[cut_video]"
            length = duration(spans)
            partial = True
        intro_seconds = 0
        frame_rate = None
        if cards:
            from bleepling.services.export_cards import add_cards
            graph, intro_seconds, length, frame_rate = add_cards(cmd, graph, cat.project.root, cards, spec["card_stamps"],
                                                      src, rec, width, length, video_input=video_input)
            partial = True
        if settings.get("render_channels") == "Mono":
            graph += ";[aout]aresample=ochl=mono[mono]"
        cmd += ["-filter_complex", graph]
        if video:
            if target.suffix.lower()==".mp4":
                partial = True
                cmd += ["-pix_fmt","yuv420p","-movflags","+faststart"]
            if (cut or masking) and not cards:
                resize = f"scale={width}:-2" if width and width != rec["width"] else "null"
                cmd[cmd.index("-filter_complex")+1] += f";{video_input}{resize}[vout]"
            cmd += ["-map", "[vout]" if cards or cut or masking else "0:V:0"]
            if not cut and not cards and not masking and width and width != rec["width"]:
                cmd += ["-vf", f"scale={width}:-2"]
            if not partial:
                cmd += ["-c:v", "copy"]
            elif settings["render_backend"] == "gpu":
                cmd += [
                    "-c:v",
                    "h264_nvenc",
                    "-preset",
                    NVENC_PRESET_MAP.get(settings["render_preset"], "p5"),
                    "-cq",
                    str(settings["render_quality"]),
                ]
            else:
                cmd += [
                    "-c:v",
                    "libx264",
                    "-threads",
                    "3",
                    "-preset",
                    settings["render_preset"],
                    "-crf",
                    str(settings["render_quality"]),
                ]
        cmd += [
            "-map",
            "[mono]" if settings.get("render_channels") == "Mono" else "[aout]",
            "-c:a",
            "aac",
            "-b:a",
            settings["render_audio_bitrate"],
            "-t",
            str(length),
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
        ]
        with staged_output(target, text_sidecar=with_text) as pending:
            topics = spec.get("topics", [])
            if cut:
                topics = [(film_time(a+left,spans),film_time(a+right,spans),title)
                          for left,right,title in topics if film_time(a+right,spans)>film_time(a+left,spans)]
            map_topics(cmd,pending.parent,topics,intro_seconds)
            run_render_command(
                cmd + [str(pending)],
                pending.parent,
                length,
                lambda msg: progress(msg["percent"]),
                self.cancel,
                self.set_proc, frame_rate=frame_rate,
            )
            info = probe(pending)
            if (
                abs(info[0] - length) > max(0.18, min(0.5, length * 0.01))
                or bool(info[1]) != video
                or not info[3]
            ):
                raise ValueError("Ausgabeprüfung fehlgeschlagen (Dauer oder Spuren).")
            self.check()
            if with_text:
                pending.with_suffix(".txt").write_text(
                    self.film_transcript(key, rev, spans, marks, intro_seconds), encoding="utf8"
                )
            check_target()
            if self.export_state(key, spec.get("render_settings")) != spec["state"]:
                raise ValueError("Prüfstand während der Ausgabe geändert. Bitte erneut ausgeben.")
        cat.change(
            "UPDATE recording SET last_output=?,rendered=? WHERE id=?",
            (cat.stored_path(target), spec["state"], key),
        )

    def enqueue(self, key, kind, spec):
        if kind == "Ausgabe":
            target = self.cat.project.root / spec["target"]
            spec = dict(spec, target_stamp=stamp(target) if target.exists() else None)
            if spec.get("chapter_transcript"):
                text_file = target.with_suffix(".txt")
                spec["text_stamp"] = stamp(text_file) if text_file.exists() else None
        payload = json.dumps(spec, sort_keys=True)
        with self.cat.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute(
                "SELECT id FROM job WHERE rec=? AND kind=? AND spec=? AND state IN ('Wartet','Läuft','Pausiert')",
                (key, kind, payload),
            ).fetchone()
            if not active:
                return db.execute(
                    "INSERT INTO job(rec,kind,spec) VALUES(?,?,?)", (key, kind, payload)
                ).lastrowid
            return active[0]

    def run(self):
        # Das Betriebssystem hält die Sperre bis zum Prozessende und gibt sie auch bei einem Absturz frei.
        import os

        with (self.cat.project.config_dir / "warteschlange.lock").open("a+b") as lock:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise ValueError("Diese Warteschlange läuft bereits.") from exc
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.cat.change("UPDATE job SET state='Wartet' WHERE state IN ('Läuft','Pausiert')")
            while not self.cancel.is_set():
                jobs = self.cat.rows("SELECT * FROM job WHERE state='Wartet' ORDER BY id LIMIT 1")
                if not jobs:
                    return
                job = jobs[0]
                jid = job["id"]
                claimed = self.cat.rows(
                    "UPDATE job SET state='Läuft',detail='' WHERE id=? AND state='Wartet' RETURNING id",
                    (jid,),
                )
                if not claimed:
                    continue

                def progress(n):
                    self.cat.change("UPDATE job SET progress=? WHERE id=?", (round(n, 1), jid))

                try:
                    spec = json.loads(job["spec"])
                    if job["kind"] == "Transkription":
                        self.transcribe(job["rec"], spec["revision"], progress, self.chunk_seconds)
                    else:
                        self.export(job["rec"], spec, progress)
                except InterruptedError:
                    self.cat.change("UPDATE job SET state='Pausiert' WHERE id=?", (jid,))
                    return
                except Exception as exc:
                    self.cat.change("UPDATE job SET state='Fehler',detail=? WHERE id=?", (str(exc), jid))
                else:
                    self.cat.change("UPDATE job SET state='Fertig',progress=100 WHERE id=?", (jid,))
