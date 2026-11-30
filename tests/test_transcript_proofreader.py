import shutil
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from benchmark_fixture import speech_sample
from bleepling.services.chapter_markers import CutMarkers
from bleepling.services.project_service import ProjectService
from bleepling.services.recordings import Catalogue
from bleepling.services.spellcheck import dictionary
from bleepling.tabs.transcript_proofreader import TranscriptProofreader


class ProofreadingTests(unittest.TestCase):
    def test_project_correction_and_local_check(self):
        with tempfile.TemporaryDirectory() as tmp, patch("bleepling.services.spelling.dictionary_path",
                                                        return_value=Path(tmp) / "woerterbuch.db"):
            project = ProjectService().create_project(Path(tmp), "Probe")
            cat = Catalogue(project)
            path = project.input_audio_dir / "Probe.wav"
            shutil.copyfile(speech_sample(), path)
            key = cat.add(path)
            cat.change("INSERT OR IGNORE INTO recording(id) VALUES(?)", (key,))
            rev = cat.revision(cat.recording(key))
            with cat.connection() as db:
                db.execute("UPDATE recording SET transcript=? WHERE id=?", (rev, key))
                for i, word in enumerate(("Rechtschreibng,", "Rechtschreibng", "Anonym", "Dr.", "Prof.", "Doktor", "Professor")):
                    db.execute("INSERT INTO word VALUES(?,?,?,?,?,?)", (key, rev, i, i+0.4, word, word.lower()))
                db.execute("INSERT INTO mark(rec,revision,start,end,label,status) VALUES(?,?,2,2.4,'Test','Bleep')", (key,rev))
            root = tk.Tk()
            root.withdraw()
            store = CutMarkers(cat, key, rev)
            try:
                app = SimpleNamespace(sound_font="TkDefaultFont", style=ttk.Style(root), fg="black")
                app.style.configure("Treeview", fieldbackground="white")
                panel = ttk.Frame(root)
                view = TranscriptProofreader(panel, app, store)
                view.check()
                until = time.monotonic() + 30
                while not view.issues and time.monotonic() < until:
                    root.update()
                    time.sleep(0.02)
                self.assertEqual(len(view.issues), 2, view.status.get())
                panel.pack(fill="both", expand=True)
                root.geometry("900x400")
                root.deiconify()
                root.update()
                view.focus_force()
                index = view.locations["Rechtschreibng"][0][0]
                x, y, width, height = view.bbox(index)
                with patch.object(view.menu, "tk_popup") as popup, patch(
                        "bleepling.tabs.transcript_proofreader.suggestions", return_value=("Rechtschreibung",)):
                    view.event_generate("<Button-3>", x=x + width//2, y=y + height//2)
                    deadline = time.monotonic() + 4
                    while not popup.called and time.monotonic() < deadline:
                        root.update()
                        time.sleep(0.01)
                    self.assertTrue(popup.called)
                    self.assertEqual(view.menu.entrycget(0, "label"), "Rechtschreibung")
                    self.assertTrue(view.inline.winfo_ismapped())
                view.cancel_edit()
                view.next_issue()
                self.assertIn("Dr.", view.locations)
                self.assertIn("Prof.", view.locations)
                view.inline.delete(0, "end")
                view.inline.insert(0, "Rechtschreibung")
                view.scope.set("Dieses Projekt")
                view.save()
                panel.destroy()
                other = TranscriptProofreader(ttk.Frame(root), app, CutMarkers(Catalogue(project), key, rev))
                self.assertEqual(other.rules, {"Rechtschreibng": "Rechtschreibung"})
                self.assertEqual([w["text"] for w in store.words()], ["Rechtschreibung,", "Rechtschreibng", "[Bleep]", "Dr.", "Prof.", "Doktor", "Professor"])
                self.assertNotIn("Bleep", other.locations)
                other.select_index(other.locations["Rechtschreibng"][0][0])
                self.assertEqual(other.scope.get(), "Alle Projekte auf diesem PC")
                other.save()
                from bleepling.services.spelling import remembered, learned_words, forget
                self.assertEqual(remembered(), {"Rechtschreibng": "Rechtschreibung"})
                corrected, _ = learned_words([dict(word="Rechtschreibng", start=0, end=1)], remembered())
                self.assertEqual(corrected[0]["word"], "Rechtschreibung")
                second_project = ProjectService().create_project(Path(tmp), "Anderes Projekt")
                second = TranscriptProofreader(ttk.Frame(root), app, CutMarkers(Catalogue(second_project), key, rev))
                self.assertEqual(second.rules, {})
                self.assertEqual(second.personal_rules["rechtschreibng"], "Rechtschreibung")
                forget("Rechtschreibng")
                second.load()
                self.assertFalse(second.personal_rules)
                self.assertTrue(dictionary("Englisch").lookup("spelling"))
            finally:
                root.destroy()
