import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from benchmark_fixture import speech_sample
from bleepling.services.project_service import ProjectService
from bleepling.services.recordings import Catalogue, probe
from bleepling.services.recording_workflow import Workflow
from bleepling.utils.handbook_dialog import handbook_path, render_markdown_html
from bleepling.utils.handbook_navigation import contents, ranked_sections


def ff(*args):
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)],
        capture_output=True,
        timeout=15,
        check=True,
    ).stdout


def screenshot(app, tab, name, legend):
    if not os.environ.get("BLEEPLING_TEST_IMAGES"):
        return
    from PIL import Image, ImageGrab, ImageDraw, ImageFont, ImageStat

    app.notebook.select(tab)
    app.update()
    shot = ImageGrab.grab(window=tab.winfo_id()).convert("RGB")
    if max(ImageStat.Stat(shot).stddev) < 3:
        raise ValueError("Leere Fensteraufnahme")
    # Die in der Bildunterschrift beschriebene Aktion hervorheben und anschließend leere Tabellenzeilen auslassen.
    label = {
        "projektuebersicht": "Tag und Ton zuordnen",
        "bearbeiten": "Bleep für diese Stelle anhören",
        "ausgabe": "Ausgabe öffnen",
    }[name]
    for row in tab.winfo_children():
        for widget in row.winfo_children():
            if widget.winfo_class() == "TButton" and widget.cget("text") == label:
                x, y = widget.winfo_rootx() - tab.winfo_rootx(), widget.winfo_rooty() - tab.winfo_rooty()
                ImageDraw.Draw(shot).rectangle(
                    (x - 2, y - 2, x + widget.winfo_width() + 1, y + widget.winfo_height() + 1),
                    outline="#a64210",
                    width=3,
                )
    tree_y = tab.tree.winfo_rooty() - tab.winfo_rooty()
    boxes = [tab.tree.bbox(i) for i in tab.tree.get_children()]
    empty_from = tree_y + max((box[1] + box[3] for box in boxes if box), default=30) + 9
    empty_to = tree_y + tab.tree.winfo_height() - 9
    if empty_to > empty_from + 20:
        top = shot.crop((0, 0, shot.width, empty_from))
        bottom = shot.crop((0, empty_to, shot.width, shot.height))
        shot = Image.new("RGB", (shot.width, top.height + bottom.height), "white")
        shot.paste(top, (0, 0))
        shot.paste(bottom, (0, top.height))
    page = Image.new("RGB", (shot.width, shot.height + 42), "white")
    page.paste(shot, (0, 0))
    draw = ImageDraw.Draw(page)
    draw.rectangle((0, shot.height, page.width, page.height), fill="#16465a")
    font = ImageFont.truetype("segoeui.ttf", 18)
    draw.text((12, shot.height + 8), legend, font=font, fill="white")
    target = ROOT / "docs" / "bilder" / (name + ".png")
    target.parent.mkdir(exist_ok=True)
    page.save(target, optimize=True)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg und FFprobe erforderlich")
class TwoDays(unittest.TestCase):
    def test_project_to_corrected_outputs(self):
        from bleepling.gui.main_window import BleeplingApp

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = ProjectService().create_project(root, "Beispiel-Fortbildung")
            project.write_settings(
                {"whisper_model": "tiny", "transcription_mode": "cpu", "render_preset": "ultrafast", "render_scale": "Originalgröße beibehalten", "render_format": "MKV"}
            )
            cat = Catalogue(project)
            keys = []
            for i, length in enumerate((4, 8, 12, 16)):
                video = project.input_video_dir / f"Beitrag-{i + 1}.mp4"
                audio = project.input_audio_dir / (
                    (video.stem if i % 2 == 0 else f"Mikrofon-{i + 1}") + ".m4a"
                )
                offset = 0.5 if i == 3 else 0
                ff(
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c=blue:s=160x90:r=12:d={length}",
                    "-f",
                    "lavfi",
                    "-i",
                    f"sine=frequency=220:duration={length}",
                    "-threads",
                    "1",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    video,
                )
                external = f"sine=frequency={400 + i * 40}:duration={length}"
                if offset:
                    external += f",adelay={int(offset * 1000)}:all=1"
                ff("-f", "lavfi", "-i", external, "-c:a", "aac", audio)
                key = cat.add(video)
                aid = cat.add(audio)
                keys.append(key)
                self.assertEqual(cat.suggestion(cat.recording(key))["id"], aid)
                cat.configure(key, f"Tag {i // 2 + 1}", aid, aid, offset, offset)
            key = keys[0]

            def fake(wav, out, _cfg):
                out.write_text(
                    json.dumps({"segments": [{"words": [dict(start=0.75, end=1.2, word="Beispielwort")]}]}),
                    encoding="utf8",
                )

            flow = Workflow(cat)
            # Nach einem gespeicherten Zwischenstand unterbrechen und das Projekt erneut öffnen.
            other = keys[-1]
            rev = cat.revision(cat.recording(other))
            flow.chunk_seconds = 5
            flow.enqueue(other, "Transkription", dict(revision=rev))
            change = cat.change

            def pause_after_checkpoint(sql, args=()):
                result = change(sql, args)
                if sql.startswith("UPDATE job SET progress="):
                    flow.pause()
                return result

            with (
                patch.object(flow, "recognize", side_effect=fake),
                patch.object(cat, "change", side_effect=pause_after_checkpoint),
            ):
                flow.run()
            self.assertEqual(cat.rows("SELECT state FROM job")[0]["state"], "Pausiert")
            checkpoint = next(project.transcription_json_dir.rglob("0.json"))
            version = checkpoint.stat().st_mtime_ns
            # Ein unabhängiger Interpreter muss den pausierten Auftrag mit demselben gespeicherten Zwischenstand vorfinden.
            code = (
                "import sys;from pathlib import Path;from bleepling.services.project_service import ProjectService;"
                "from bleepling.services.recordings import Catalogue;"
                "c=Catalogue(ProjectService().load_project(Path(sys.argv[1])));"
                "assert c.rows('SELECT state FROM job')[0]['state']=='Pausiert';"
                "assert len(list(c.project.transcription_json_dir.rglob('0.json')))==1"
            )
            subprocess.run(
                [sys.executable, "-c", code, str(project.root)],
                env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
                check=True,
                timeout=8,
            )
            cat = Catalogue(ProjectService().load_project(project.root))
            flow = Workflow(cat)
            flow.chunk_seconds = 5
            with patch.object(flow, "recognize", side_effect=fake):
                for k in keys[:-1]:
                    flow.enqueue(k, "Transkription", dict(revision=cat.revision(cat.recording(k))))
                flow.run()
            self.assertEqual(checkpoint.stat().st_mtime_ns, version)
            self.assertEqual(
                cat.rows("SELECT min(start) AS start FROM word WHERE rec=?", (other,))[0]["start"], 0.25
            )
            self.assertTrue(all(r["transcript"] == cat.revision(r) for r in cat.recordings()))
            cat.add_chapter(key, "Übung", 0.5, 2.5)
            cat.position(key, 1)
            for r in cat.recordings():
                edits = [
                    (m["id"], m["start"], m["end"], m["label"], "Erlaubt")
                    for m in cat.marks(r["id"], r["transcript"])
                ]
                if edits:
                    cat.edit(r["id"], r["transcript"], edits)
            with patch.object(BleeplingApp, "_state_file", return_value=root / "ui.json"):
                app = BleeplingApp()
                try:
                    app.geometry("1280x860+0+0")
                    app.set_project(project)
                    app.update()
                    cat = app.catalogue
                    self.assertEqual(len(app.overview.tree.get_children()), 4)
                    self.assertEqual(app.overview.keys(), [key])
                    screenshot(
                        app,
                        app.overview,
                        "projektuebersicht",
                        "Sprachspur und Ausgabeton lassen sich für jede Aufnahme getrennt zuordnen.",
                    )
                    app.notebook.select(app.review)
                    app.update()
                    self.assertEqual(app.review.start.get(), "00:00:01.000")
                    review = app.review
                    review.query.set("Beispielwort")
                    review.search()
                    self.assertGreaterEqual(len(review.items), 4)
                    iid = next(i for i, (k, _, _) in review.items.items() if k == key)
                    group = [i for i, (k, _, _) in review.items.items() if k in (key, other)]
                    review.tree.selection_set(group)
                    with patch("tkinter.messagebox.askokcancel", return_value=True):
                        review.decide("Bleep")
                    self.assertTrue(
                        all(
                            any(m["status"] == "Bleep" for m in cat.marks(k, cat.revision(cat.recording(k))))
                            for k in (key, other)
                        )
                    )
                    cat.undo(key, cat.revision(cat.recording(key)))
                    self.assertTrue(
                        all(
                            all(m["status"] != "Bleep" for m in cat.marks(k, cat.revision(cat.recording(k))))
                            for k in (key, other)
                        )
                    )
                    review.search()
                    iid = next(i for i, (k, _, _) in review.items.items() if k == key)
                    review.tree.selection_set(iid)
                    review.select()
                    review.decide("Bleep")
                    self.assertTrue(
                        any(m["status"] == "Bleep" for m in cat.marks(key, cat.revision(cat.recording(key))))
                    )
                    review.undo()
                    self.assertFalse(
                        any(m["status"] == "Bleep" for m in cat.marks(key, cat.revision(cat.recording(key))))
                    )
                    review.tree.selection_set(next(i for i, (k, _, _) in review.items.items() if k == key))
                    review.select()
                    review.decide("Bleep")
                    review.wave()
                    until = time.monotonic() + 3
                    while not review.window and time.monotonic() < until:
                        app.update()
                        time.sleep(0.02)
                    self.assertIsNotNone(review.window)
                    screenshot(
                        app,
                        review,
                        "bearbeiten",
                        "Fundstelle auswählen, Wortgrenzen in der Wellenform prüfen und die Entscheidung speichern.",
                    )
                    app.notebook.select(app.delivery)
                    app.update()
                    deliver = app.delivery
                    for scope, mode in (
                        ("Tag", "Video"),
                        ("Kapitel", "Video"),
                        ("Aufnahme", "Audio"),
                        ("Prüfmuster (1 Minute)", "Audio"),
                    ):
                        deliver.scope.set(scope)
                        deliver.mode.set(mode)
                        deliver.plan()
                    cat.remember("active", other)
                    deliver.scope.set("Tag")
                    deliver.mode.set("Audio")
                    deliver.plan()
                    cat.remember("active", key)
                    app.workflow.run()
                    jobs = cat.rows("SELECT * FROM job WHERE kind='Ausgabe'")
                    self.assertEqual(len(jobs), 7)
                    self.assertTrue(
                        all(j["state"] == "Fertig" for j in jobs), [(j["state"], j["detail"]) for j in jobs]
                    )
                    for j in jobs:
                        spec = json.loads(j["spec"])
                        target = project.root / spec["target"]
                        duration, width, _, sound, _ = probe(target)
                        self.assertAlmostEqual(duration, spec["end"] - spec["start"], delta=0.18)
                        self.assertEqual(bool(width), spec["video"])
                        self.assertTrue(sound)

                    def packets(path):
                        return ff("-i", path, "-map", "0:v:0", "-c", "copy", "-f", "hash", "-")

                    full = project.root / json.loads(jobs[0]["spec"])["target"]
                    self.assertEqual(packets(cat.path(key)), packets(full))

                    def tone(path, start):
                        from array import array

                        raw = ff(
                            "-ss",
                            start,
                            "-i",
                            path,
                            "-map",
                            "0:a:0",
                            "-t",
                            "0.2",
                            "-ac",
                            "1",
                            "-ar",
                            "16000",
                            "-f",
                            "s16le",
                            "-",
                        )
                        samples = array("h", raw)
                        return sum(x < 0 <= y for x, y in zip(samples, samples[1:])) * 16000 / len(samples)

                    offset_file = project.root / json.loads(jobs[-1]["spec"])["target"]
                    self.assertAlmostEqual(tone(offset_file, "0.05"), 520, delta=15)
                    self.assertAlmostEqual(tone(full, "0.4"), 400, delta=15)
                    self.assertAlmostEqual(tone(full, "0.85"), 1000, delta=15)
                    old = hashlib.sha256(full.read_bytes()).digest()
                    oldspec = json.loads(jobs[0]["spec"])
                    cat.edit(key, cat.revision(cat.recording(key)), [(None, 2, 2.3, "Korrektur", "Bleep")])
                    with self.assertRaisesRegex(ValueError, "geändert"):
                        app.workflow.export(key, oldspec, lambda _: None)
                    self.assertEqual(hashlib.sha256(full.read_bytes()).digest(), old)
                    deliver.scope.set("Aufnahme")
                    deliver.mode.set("Video")
                    with patch("tkinter.messagebox.askyesno", return_value=True):
                        deliver.plan()
                    app.workflow.run()
                    self.assertAlmostEqual(tone(full, "2.04"), 1000, delta=15)
                    deliver.refresh()
                    screenshot(
                        app,
                        deliver,
                        "ausgabe",
                        "Dauer und Spuren werden vor dem Ersetzen der Ausgabe geprüft. Die Warteschlange zeigt den Stand.",
                    )
                    manual = app.open_handbook("korrektur")
                    self.assertTrue(manual.jump_to_anchor("korrektur"))
                    manual.search_var.set("Versatz Ton")
                    manual.find_next()
                    self.assertTrue(manual.results.get_children())
                    manual.destroy()
                    app.update()
                finally:
                    app.destroy()

    def test_relinked_project_keeps_its_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = ProjectService().create_project(root, "Umzug")
            original = root / "aufnahme.wav"
            shutil.copy2(speech_sample(), original)
            cat = Catalogue(project)
            key = cat.add(original)
            cat.change("INSERT INTO recording(id) VALUES(?)", (key,))
            rev = cat.revision(cat.recording(key))
            cat.edit(key, rev, [(None, 1, 2, "Beispiel", "Bleep")])
            moved = root / "neu"
            moved.mkdir()
            target = original.rename(moved / original.name)
            self.assertEqual(cat.relink(moved), 1)
            self.assertEqual(cat.revision(cat.recording(key)), rev)
            self.assertEqual(cat.marks(key, rev)[0]["status"], "Bleep")
            st = target.stat()
            os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))
            new_rev = cat.revision(cat.recording(key))
            self.assertNotEqual(new_rev, rev)
            self.assertFalse(cat.marks(key, new_rev))

    def test_local_whisper_words(self):
        from huggingface_hub import snapshot_download

        try:
            snapshot = snapshot_download("Systran/faster-whisper-tiny", local_files_only=True)
        except OSError:
            self.skipTest("Lokales tiny-Modell fehlt. Kein Download im Kurztest.")
        with tempfile.TemporaryDirectory() as tmp:
            project = ProjectService().create_project(Path(tmp), "Sprachprobe")
            project.write_settings({"whisper_model": snapshot, "transcription_mode": "cpu"})
            cat = Catalogue(project)
            key = cat.add(speech_sample())
            cat.change("INSERT INTO recording(id) VALUES(?)", (key,))
            flow = Workflow(cat)
            rev = cat.revision(cat.recording(key))
            flow.transcribe(key, rev, lambda _: None, chunk=5)
            words = cat.rows("SELECT start,end,text FROM word WHERE rec=? AND revision=?", (key, rev))
            self.assertGreaterEqual(sum(w["end"] > w["start"] for w in words), 3)

    def test_handbook_sections(self):
        path = handbook_path()
        source = path.read_text(encoding="utf8")
        self.assertEqual(contents(source, keep_markers=True), source)
        html = render_markdown_html(source, path)
        for anchor in ("erste-aufnahme", "korrektur", "zwei-tage"):
            self.assertIn(f'id="{anchor}"', html)
            self.assertIn(f'href="#{anchor}"', html)
        self.assertTrue(ranked_sections(source, '"konstanter Versatz"'))
