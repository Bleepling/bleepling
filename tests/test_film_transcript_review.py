import json
from pathlib import Path
import tempfile
import unittest
import wave

from bleepling.services.chapter_markers import CutMarkers
from bleepling.services.omissions import add_omission
from bleepling.services.project_service import ProjectService
from bleepling.services.reading_text import film_review_snapshot, save_film_review
from bleepling.services.recording_workflow import Workflow
from bleepling.services.recordings import Catalogue


class FilmReviewTests(unittest.TestCase):
    def test_review_reaches_normal_export(self):
        with tempfile.TemporaryDirectory() as folder:
            project = ProjectService().create_project(Path(folder), "Testfilm")
            cat = Catalogue(project)
            path = project.input_audio_dir / "Test.wav"
            with wave.open(str(path), "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", ""))
                out.writeframes(bytes(16000 * 2 * 8))
            key = cat.add(path)
            cat.change("INSERT INTO recording(id) VALUES(?)", (key,))
            rev = cat.revision(cat.recording(key))
            cat.change("UPDATE recording SET transcript=? WHERE id=?", (rev, key))
            with cat.connection() as db:
                for t, word in [(0,"Start"), (1,"Testname"), (3,"Pause"), (6,"Ende")]:
                    db.execute("INSERT INTO word VALUES(?,?,?,?,?,?)", (key,rev,t,t+.5,word,word.lower()))
            cid = cat.add_chapter(key, "Film", 0, 8)
            add_omission(cat, key, 2, 5)
            store = CutMarkers(cat,key,rev)
            before = film_review_snapshot(store,cid)
            self.assertEqual([p.body for p in before[1]], ["Start Testname","Ende"])
            save_film_review(store, cid, before, ["Überarbeiteter Anfang [Bleep]", "Neuer Schluss"], (1,1.5))
            with self.assertRaises(ValueError):
                save_film_review(store, cid, before, ["Alt", "Alt"])
            self.assertEqual([(m["start"],m["end"]) for m in cat.marks(key,rev) if m["status"]=="Bleep"], [(1,1.5)])
            flow = Workflow(cat)
            target = project.output_audio_dir / "Film.m4a"
            jid = flow.enqueue(key, "Ausgabe", dict(video=False, start=0,end=8,target=cat.stored_path(target),
                               state=flow.export_state(key), chapter_id=cid, chapter_transcript=True))
            flow.export(key,json.loads(cat.rows("SELECT spec FROM job WHERE id=?",(jid,))[0]["spec"]),lambda _:None)
            self.assertEqual(target.with_suffix(".txt").read_text("utf8"),
                             "[00:00:00.000] Überarbeiteter Anfang [Bleep]\n[00:00:03.000] Neuer Schluss\n")
            self.assertTrue(target.stat().st_size)
            store.confirm_bleep(6,6.5)
            with self.assertRaisesRegex(ValueError,"erneut prüfen"):
                flow.film_transcript(key,rev,before[0],cat.marks(key,rev))

    def test_reading_layout_undo_context_bleep_and_word(self):
        import tkinter as tk
        from tkinter import font, ttk
        from threading import Event
        from unittest.mock import patch
        from docx import Document
        from bleepling.tabs.film_transcript_review import FilmTranscriptReview

        with tempfile.TemporaryDirectory() as folder:
            project = ProjectService().create_project(Path(folder), "Lesetest")
            cat = Catalogue(project)
            path = project.input_audio_dir / "Probe.wav"
            with wave.open(str(path), "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", ""))
                out.writeframes(bytes(8 * 32000))
            key = cat.add(path)
            cat.change("INSERT INTO recording(id) VALUES(?)", (key,))
            rev = cat.revision(cat.recording(key))
            cat.change("UPDATE recording SET transcript=? WHERE id=?", (rev, key))
            for t, word in [(0,"Anfang"),(.7,"Testname"),(4,"Schluss")]:
                cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)", (key,rev,t,t+.45,word,word.lower()))
            cat.add_chapter(key,"Beispiel",0,8)
            root = tk.Tk()
            self.addCleanup(root.destroy)
            root.attributes("-alpha",0)
            root.cat, root.playback_cancel = cat, Event()
            root.sound_font = font.Font(root, size=13)

            def editor():
                e = FilmTranscriptReview(root,cat.recording(key),cat.chapters(key)[0])
                e.attributes("-alpha",0)
                root.update()
                return e

            e = editor()
            original = e.chunks()
            self.assertEqual("".join(original),"Anfang Testname Schluss")
            e.field.delete("1.3","end-1c")
            e.field.insert("end-1c","ang")
            e.travel(-1)
            self.assertEqual(e.chunks(), original)
            e.travel(1)
            self.assertEqual("".join(e.chunks()), "Anfang")
            e.travel(-1)
            e.field.insert(e.field.search("Schluss","1.0"),"\n")
            e.field.mark_set("insert","1.2")
            self.assertTrue(e.save())
            self.assertEqual(e.field.index("insert"), "1.2")
            e.travel(-1)
            self.assertEqual(e.chunks(),original)
            e.travel(1)
            e.close()
            e = editor()
            self.assertIn("\n","".join(e.chunks()))
            e.field.tag_add("sel","1.7","1.11")
            x,y,_,_ = e.field.bbox("1.8")
            with patch.object(tk.Menu,"tk_popup"):
                e.field.event_generate("<Button-3>",x=x+1,y=y+1)
            self.assertEqual(e.field.get("sel.first","sel.last"),"Test")
            e.edit_menu.invoke(0)
            dlg = next(w for w in e.winfo_children() if isinstance(w,tk.Toplevel))
            def descendants(w):
                for child in w.winfo_children():
                    yield child
                    yield from descendants(child)
            box = next(w for w in descendants(dlg) if isinstance(w,tk.Listbox))
            self.assertEqual(box.curselection(),(1,))
            next(w for w in descendants(dlg) if isinstance(w,ttk.Button)
                 and w.cget("text")=="Bleep und Text speichern").invoke()
            e.travel(-1)
            self.assertNotIn("Testname","".join(e.chunks()))
            output = Path(folder)/"Film.docx"
            with patch("tkinter.filedialog.asksaveasfilename",return_value=str(output)):
                e.word()
            self.assertEqual([p.text for p in Document(output).paragraphs],["Beispiel","Anfang [Bleep]","Schluss"])
