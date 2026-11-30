import io
import math
import time
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
import wave
from array import array
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from bleepling.services.audio_excerpt import excerpt
from bleepling.services.cut_stream import CutStream
from bleepling.services.person_names import apply_plan, proposals, update_plan
from bleepling.services.project_service import ProjectService
from bleepling.services.recording_workflow import Workflow
from bleepling.services.recordings import Catalogue
from bleepling.tabs.recording_tabs import Review


class PersonReview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = ProjectService().create_project(Path(folder.name), "Prüfung")
        self.cat = Catalogue(self.project)
        self.path = self.project.input_audio_dir / "synthetisch.wav"
        with wave.open(str(self.path), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(
                array(
                    "h", (int(3000 * math.sin(2 * math.pi * 300 * i / 16000)) for i in range(48000))
                ).tobytes()
            )
        self.key = self.cat.add(self.path)
        self.cat.change("INSERT INTO recording(id) VALUES(?)", (self.key,))
        self.rev = self.cat.revision(self.cat.recording(self.key))
        self.cat.change("UPDATE recording SET transcript=? WHERE id=?", (self.rev, self.key))
        self.cat.position(self.key, 0)

    def seed(self):
        for a, b, label, status in (
            (0.50, 0.75, "Tisch", "Offen"),
            (1.0, 1.25, "Tisch", "Offen"),
            (1.5, 1.75, "Stuhl", "Offen"),
            (2, 2.25, "Name", "Offen"),
        ):
            self.cat.change(
                "INSERT INTO mark(rec,revision,start,end,label,status) VALUES(?,?,?,?,?,?)",
                (self.key, self.rev, a, b, label, status),
            )

    def test_additive_review_uses_corrections_and_keeps_decisions(self):
        from bleepling.services.name_recheck import discover, save_new, timed_words

        for i, token in enumerate(["Linde", "Frau", "Blum", "spricht", "weiter"]):
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key, self.rev, i/2, (i+1)/2, token, token.lower()))
        self.cat.change("INSERT INTO word_correction VALUES(?,?,?,?,?,?)",
                        (self.key, self.rev, 1, 1.5, "Blum", "Linde"))
        self.cat.change("INSERT INTO mark(rec,revision,start,end,label,status) VALUES(?,?,?,?,?,?)",
                        (self.key, self.rev, 0, .5, "Linde", "Bleep"))
        self.cat.add_exclusions(["spricht"])
        args = (self.cat, self.key, self.rev, None)
        with patch("bleepling.services.name_recheck.proposals", return_value=[]):
            words, hits = discover(*args, None, lambda: None)
        self.assertIn((1, 1.5, "Linde"), hits)
        hits.extend([(.2,.6,"Linde"), (1.5,2,"spricht")])
        ids = save_new(*args, (words, hits))
        self.assertEqual(len(ids), 1)
        self.assertEqual(save_new(*args, (words, hits)), [])
        apply_plan(self.cat, self.key, self.rev, update_plan(self.cat, self.key, self.rev, []))
        marks = self.cat.marks(self.key, self.rev)
        self.assertEqual([(m["start"],m["status"]) for m in marks], [(0,"Bleep"), (1,"Offen")])
        self.assertEqual(len(timed_words(self.cat,self.key,self.rev,(1,1.5))), 1)
        self.cat.change("DELETE FROM word_correction")
        with self.assertRaises(ValueError):
            save_new(*args, (words, hits))

    def test_model_review_accepts_only_grounded_local_spans(self):
        from bleepling.services.name_recheck import model_spans

        word = [{"start": 0, "end": 1, "word": "Linde"}]
        hits = '{"namen":[{"von":0,"bis":0,"text":"Linde"},{"von":0,"bis":0,"text":"Lind"}]}'
        local = {"details":{"format":"gguf"},"capabilities":["completion"]}
        with patch("bleepling.services.name_recheck.ollama", side_effect=[
                local, {"done":True, "message":{"content":hits}}]):
            self.assertEqual(model_spans(word,"test",lambda: None), [(0,1,"Linde")])
        with patch("bleepling.services.name_recheck.ollama", return_value=dict(local, remote_host="remote")) as api:
            with self.assertRaises(ValueError):
                model_spans(word,"test",lambda: None)
            self.assertEqual(api.call_count, 1)

    def test_ollama_requires_explicit_lookup_and_model_selection(self):
        from concurrent.futures import Future
        from tkinter import ttk
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        page = Review(root, SimpleNamespace(catalogue=self.cat, workflow=Workflow(self.cat),
                                            set_status=lambda _: None), guided=True)
        def run(_owner, work, done):
            future = Future()
            future.set_result(work())
            done(future)
        def controls(widget):
            for child in widget.winfo_children():
                yield child
                yield from controls(child)
        module = "bleepling.tabs.recording_tabs."
        with patch(module+"run_background",side_effect=run), patch(module+"local_models",return_value=["demo"]) as models, \
                patch(module+"discover",return_value=([],[])) as discover, patch(module+"messagebox.showinfo"):
            for lookup in (False,True):
                page.additional_review()
                widgets = list(controls(page.grab_current()))
                buttons = {w.cget("text"):w for w in widgets if isinstance(w,ttk.Button)}
                if lookup:
                    buttons["Ollama-Modelle anzeigen …"].invoke()
                else:
                    models.assert_not_called()
                buttons["Prüfung starten"].invoke()
                self.assertIsNone(discover.call_args.args[4])
            models.assert_called_once()

    def test_global_spelling_preserves_redactions_and_reading_edits(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.reading_text import paragraphs, save_paragraph
        from bleepling.services.spelling import apply_replacement, replacement_plan, remembered, learned_words, forget
        store = CutMarkers(self.cat,self.key,self.rev)
        for i,text in enumerate(["Wortt,", "Wortt", "Vorwortt", "Wortt"]):
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",(self.key,self.rev,i/2,i/2+.4,text,text.lower()))
        store.confirm_bleep(1.5,1.9)
        row, = paragraphs(store)
        save_paragraph(store,row,"Redaktion: Wortt [Bleep]")
        with patch("bleepling.services.spelling.dictionary_path",return_value=self.project.root/"rules.db"):
            plan = replacement_plan(store,"Wortt","Wort")
            self.assertEqual(len(plan[0]),2)
            apply_replacement(store,"Wortt","Wort",plan,True)
            updated, = paragraphs(store)
            self.assertFalse(updated.review)
            self.assertEqual(updated.body,"Redaktion: Wort [Bleep]")
            self.assertEqual(updated.source,"Wort, Wort Vorwortt [Bleep]")
            words = [dict(start=0,end=1,word="WORTT!")]
            corrected, edits = learned_words(words,remembered())
            self.assertEqual(corrected[0]["word"],"Wort!")
            self.assertEqual(edits,[(0,0,1,"WORTT!","Wort!")])
            forget("Wortt")
            self.assertEqual(learned_words(words,remembered()),(words,[]))
            self.assertEqual(paragraphs(store)[0].body,updated.body)

    def test_remember_split_word_for_another_recording(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.spelling import apply_replacement, replacement_plan, remembered, learned_words, save_learned_edits
        from bleepling.services.reading_text import paragraphs, save_paragraph
        words = [dict(start=i*.3,end=i*.3+.25,word=t) for i,t in enumerate(
            ["„Daten","schutz","recht,“","Daten","schutz","recht"])]
        def populate(key):
            with self.cat.connection() as db:
                db.executemany("INSERT INTO word VALUES(?,?,?,?,?,?)", (
                    (key,self.rev,w["start"],w["end"],w["word"],w["word"].lower()) for w in words))
        populate(self.key)
        store = CutMarkers(self.cat,self.key,self.rev)
        store.confirm_bleep(1.2,1.45)
        para, = paragraphs(store)
        save_paragraph(store,para,"Zum Thema Daten schutz recht.")
        with patch("bleepling.services.spelling.dictionary_path",return_value=self.project.root/"rules.db"):
            old, new = "Daten schutz recht","Datenschutzrecht"
            plan = replacement_plan(store,old,new)
            self.assertEqual(len(plan[0]),1)
            apply_replacement(store,old,new,plan,True)
            self.assertEqual(store.words()[0]["text"],"„Datenschutzrecht,“")
            self.assertEqual(paragraphs(store)[0].body,"Zum Thema Datenschutzrecht.")
            self.assertEqual(store.words()[2]["text"],"[Bleep]")
            rules = dict(remembered(), Daten="Angaben")
            corrected, edits = learned_words(words,rules)
            self.assertEqual([w["word"] for w in corrected],["„Datenschutzrecht,“","Datenschutzrecht"])
            other = self.key+1
            populate(other)
            with self.cat.connection() as db:
                save_learned_edits(db,(other,self.rev),edits)
            rows = CutMarkers(self.cat,other,self.rev).words()
            self.assertEqual([(r["start"],r["end"],r["text"]) for r in rows],
                             [(w["start"],w["end"],w["word"]) for w in corrected])
            interrupted = [words[0],dict(words[1],word="schutz."),words[2]]
            self.assertEqual(learned_words(interrupted,remembered())[1],[])
            paused = [words[0],words[1],dict(words[2],start=6,end=7)]
            self.assertEqual(learned_words(paused,remembered())[1],[])

    def test_all_rules_preview_is_grounded_and_applied_together(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.spelling import apply_rules, batch_plan
        from bleepling.services.reading_text import paragraphs, save_paragraph
        store = CutMarkers(self.cat,self.key,self.rev)
        for i,token in enumerate(["Daten","schutz","A","Tipp"]):
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key,self.rev,i*.5,i*.5+.4,token,token.lower()))
        store.confirm_bleep(1.5,1.9)
        para, = paragraphs(store)
        save_paragraph(store,para,"Hier: Daten schutz, A und [Bleep].")
        rules = {"A":"B", "B":"C", "Daten":"Angaben", "Daten schutz":"Datenschutz","Bleep":"Ton"}
        original = store.words()
        plan = batch_plan(store,rules)
        self.assertEqual(store.words(), original)
        self.assertEqual([(r[-1],r[-2]) for r in plan[0]],[("Daten schutz","Datenschutz"),("A","B")])
        self.assertEqual(plan[1][0][4],"Hier: Datenschutz, B und [Bleep].")
        apply_rules(store,rules,plan)
        self.assertEqual([w["text"] for w in store.words()],["Datenschutz","B","[Bleep]"])
        self.assertEqual(paragraphs(store)[0].body,plan[1][0][4])
        with self.assertRaises(ValueError):
            apply_rules(store,rules,plan)

    def test_deselect_one_repeated_occurrence_in_both_versions(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.spelling import apply_rules, batch_plan
        from bleepling.services.reading_text import paragraphs, save_paragraph
        store = CutMarkers(self.cat,self.key,self.rev)
        for i,token in enumerate(["Die","Form","oder","die","Form"]):
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key,self.rev,i*.4,i*.4+.3,token,token.lower()))
        para, = paragraphs(store)
        save_paragraph(store,para,"Die Form oder die Form. Zusatz im Lerntext.")
        rules = {"Form":"Norm","Zusatz":"Hinweis"}
        entries, hits = {}, {}
        plan = batch_plan(store,rules,entries=entries,draft_hits=hits)
        self.assertEqual(len(entries),3)
        self.assertEqual(len(next(iter(hits.values()))),3)
        selected = {k for k,v in entries.items() if v[0] != .4 and k[0] == "word"}
        apply_rules(store,rules,plan,selected=selected)
        para, = paragraphs(store)
        self.assertFalse(para.review)
        self.assertEqual(para.source,"Die Form oder die Norm")
        self.assertEqual(para.body,"Die Form oder die Norm. Zusatz im Lerntext.")

    def test_acronym_case_in_preview_current_text_and_new_transcriptions(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.spelling import apply_rules, batch_plan, remembered, learned_words
        store = CutMarkers(self.cat,self.key,self.rev)
        for i,token in enumerate(["Eip","eIP,","EIP","andere"]):
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key,self.rev,i*.5,i*.5+.4,token,token.lower()))
        with patch("bleepling.services.spelling.dictionary_path", return_value=self.project.root/"rules.db"):
            rules = {"andere":"EIP","EIP":"EIP"}
            plan = batch_plan(store,rules)
            self.assertEqual(len(plan[0]),3)
            self.assertEqual(remembered(),{})
            apply_rules(store,rules,plan,remember=True)
            self.assertEqual([w["text"] for w in store.words()],["EIP","EIP,","EIP","EIP"])
            self.assertEqual(remembered(),rules)
            words = [{"start":0,"end":1,"word":"eIP."}]
            self.assertEqual(learned_words(words,remembered())[0][0]["word"],"EIP.")
            self.assertEqual(batch_plan(store,rules)[0],[])

    def test_existing_rule_normalizes_whole_targets_in_transcript_and_reading(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.spelling import apply_rules, batch_plan, learned_words
        from bleepling.services.reading_text import paragraphs, save_paragraph
        store = CutMarkers(self.cat,self.key,self.rev)
        tokens = ["Leipzig", "eip,", "ANDERE", "EIPtest", "NEIP", "Eip."]
        words = [dict(start=i*.4,end=i*.4+.3,word=t) for i,t in enumerate(tokens)]
        rules = {"andere":"EIP"}
        for w in words:
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key,self.rev,w["start"],w["end"],w["word"],w["word"].lower()))
        para, = paragraphs(store)
        save_paragraph(store,para,"Text: "+para.source)
        expected = ["Leipzig","EIP,","EIP","EIPtest","NEIP","EIP."]
        self.assertEqual([w["word"] for w in learned_words(words,rules)[0]],expected)
        apply_rules(store,rules,batch_plan(store,rules))
        self.assertEqual([w["text"] for w in store.words()],expected)
        self.assertEqual(paragraphs(store)[0].body,"Text: "+" ".join(expected))

    def test_dotted_product_name_is_a_whole_word(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.reading_text import paragraphs, save_paragraph
        from bleepling.services.spelling import apply_rules, batch_plan, learned_words, remembered
        store = CutMarkers(self.cat,self.key,self.rev)
        tokens = ["Webster.", "WEB.STA,", "x.web.sta", "web.sta.test", "Websters"]
        words = [dict(start=i*.4,end=i*.4+.3,word=t) for i,t in enumerate(tokens)]
        for w in words:
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key,self.rev,w["start"],w["end"],w["word"],w["word"].lower()))
        para, = paragraphs(store)
        save_paragraph(store,para,"Text: "+para.source)
        rules = {"Webster":"web.sta"}
        with patch("bleepling.services.spelling.dictionary_path",return_value=self.project.root/"rules.db"):
            plan = batch_plan(store,rules)
            self.assertEqual(len(plan[0]),2)
            apply_rules(store,rules,plan,remember=True)
            expected = ["web.sta.", "web.sta,", *tokens[2:]]
            self.assertEqual([w["text"] for w in store.words()],expected)
            self.assertEqual(paragraphs(store)[0].body,"Text: "+" ".join(expected))
            self.assertEqual([w["word"] for w in learned_words(words,remembered())[0]],expected)

    def test_split_hyphenated_spelling_across_review_and_recognition(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.reading_text import paragraphs, save_paragraph
        from bleepling.services.spelling import apply_rules, batch_plan, learned_words, remembered
        store = CutMarkers(self.cat,self.key,self.rev)
        rules = {"E -Justice -Blog":"eJustice-Blog"}
        tokens = ["E","-Justice","-Blog,", "E‐Justice‑Blog", "E-Justice-Blogger"]
        words = [dict(start=i*.4,end=i*.4+.3,word=t) for i,t in enumerate(tokens)]
        for w in words:
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key,self.rev,w["start"],w["end"],w["word"],w["word"].lower()))
        para, = paragraphs(store)
        save_paragraph(store,para,"Zum E -Justice -Blog, auch E‐Justice‑Blog.")
        with patch("bleepling.services.spelling.dictionary_path",return_value=self.project.root/"rules.db"):
            plan = batch_plan(store,rules)
            self.assertEqual(len(plan[0]),2)
            apply_rules(store,rules,plan,remember=True)
            self.assertEqual(paragraphs(store)[0].body,"Zum eJustice-Blog, auch eJustice-Blog.")
            expected = ["eJustice-Blog,", "eJustice-Blog", "E-Justice-Blogger"]
            self.assertEqual([w["text"] for w in store.words()],expected)
            corrected,_ = learned_words(words,remembered())
            self.assertEqual([w["word"] for w in corrected],expected)
            self.assertEqual((corrected[0]["start"],corrected[0]["end"]),(0,words[2]["end"]))
            for pieces in (["E","-","Justice","-","Blog"],["E-","Justice-","Blog"]):
                group = [dict(start=i*.3,end=i*.3+.2,word=t) for i,t in enumerate(pieces)]
                self.assertEqual([w["word"] for w in learned_words(group,rules)[0]],["eJustice-Blog"])

    def test_selected_phrase_prefills_source_from_either_reading_column(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.tabs.reading_editor import ReadingEditor

        self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                        (self.key, self.rev, 0, 1, "KI -Modell gilt", "ki -modell gilt"))
        root = tk.Tk()
        root.withdraw()
        try:
            editor = ReadingEditor(root, CutMarkers(self.cat, self.key, self.rev), 0)
            button = next(w for frame in editor.winfo_children() for w in frame.winfo_children()
                          if w.winfo_class() == "TButton" and w.cget("text") == "Schreibweise überall korrigieren …")
            for field in editor.fields:
                field.tag_add("sel", "1.0", "1.10")
                with patch("bleepling.tabs.reading_editor.remembered", return_value={}):
                    button.invoke()
                dialog = editor.grab_current()
                source = next(w for frame in dialog.winfo_children() for w in frame.winfo_children()
                              if w.winfo_class() == "TCombobox")
                self.assertEqual(source.get(), "KI -Modell")
                dialog.destroy()
                field.tag_remove("sel","1.0","end")
        finally:
            root.destroy()

    def test_reading_editor_reopens_at_saved_position_and_jumps_to_paragraph(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.tabs.reading_editor import ReadingEditor
        from bleepling.utils.view_settings import ViewSettings
        from bleepling.utils.window_placement import current_rect

        store = CutMarkers(self.cat, self.key, self.rev)
        settings = self.project.root / "view-test.json"
        with self.cat.connection() as db:
            db.executemany("INSERT INTO word VALUES(?,?,?,?,?,?)",
                           ((self.key, self.rev, i*3, i*3+1, "Text", "text") for i in range(391)))
        for launch in range(2):
            root = tk.Tk()
            try:
                root.attributes("-alpha", 0)
                root.geometry("500x320+50+50")
                root.view_settings = ViewSettings(settings)
                root.update()
                editor = ReadingEditor(root, store, 990)
                editor.attributes("-alpha", 0)
                root.update()
                if launch == 0:
                    editor.geometry("710x410+84+96")
                    root.update()
                    expected = current_rect(editor)
                    self.assertEqual(editor.paragraph_number.get(), "331")
                    editor.fields[1].insert("end", " korrigiert")
                    editor.paragraph_number.set("167")
                    editor.jump_button.invoke()
                    self.assertEqual(editor.index, 166)
                    editor.paragraph_number.set("392")
                    editor.jump_button.invoke()
                    self.assertEqual(editor.index, 166)
                else:
                    self.assertEqual(current_rect(editor), expected)
                    self.assertEqual(editor.paragraph_number.get(), "167")
                    editor.paragraph_number.set("331")
                    editor.jump_button.invoke()
                    self.assertEqual(editor.fields[1].get("1.0", "end-1c"), "Text korrigiert")
                editor.close()
            finally:
                root.destroy()

    def test_remember_split_target_and_preserve_plural(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.reading_text import paragraphs, save_paragraph
        from bleepling.services.spelling import apply_rules, batch_plan, learned_words, remembered

        store = CutMarkers(self.cat,self.key,self.rev)
        rules = {"Multiplechoicefrage": "Multiple Choice Frage"}
        tokens = ["Multiplechoicefrage,", "Multiplechoicefragen.", "Multiplechoicefragenkatalog"]
        words = [dict(start=i*.5,end=i*.5+.4,word=t) for i,t in enumerate(tokens)]
        for w in words:
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key,self.rev,w["start"],w["end"],w["word"],w["word"].lower()))
        paragraph, = paragraphs(store)
        save_paragraph(store,paragraph,"Lerntext: "+paragraph.source)
        expected = ["Multiple Choice Frage,", "Multiple Choice Fragen.", tokens[-1]]
        with patch("bleepling.services.spelling.dictionary_path",return_value=self.project.root/"rules.db"):
            plan = batch_plan(store,rules)
            self.assertEqual(len(plan[0]),2)
            apply_rules(store,rules,plan,remember=True)
            self.assertEqual([w["text"] for w in store.words()],expected)
            self.assertEqual(paragraphs(store)[0].body,"Lerntext: "+" ".join(expected))
            self.assertEqual(remembered(),rules)
            corrected,_ = learned_words(words,remembered())
            self.assertEqual(corrected,[dict(w,word=t) for w,t in zip(words,expected)])
            self.assertEqual(batch_plan(store,rules)[0],[])
        separate = [dict(start=i*.5,end=i*.5+.4,word=t) for i,t in enumerate(["multiple","choice","Fragen"])]
        merged,_ = learned_words(separate,{"multiple choice Frage":"Multiple-Choice-Frage"})
        self.assertEqual(merged,[dict(start=0,end=1.4,word="Multiple-Choice-Fragen")])
        explicit,_ = learned_words(words,dict(rules, Multiplechoicefragen="MC-Fragen"))
        self.assertEqual(explicit[1]["word"],"MC-Fragen.")

    def test_word_merge_and_learning_text_survive_film_split(self):
        from bleepling.services.chapter_markers import CutMarkers
        from bleepling.services.reading_text import paragraphs, save_paragraph, export_readings
        store = CutMarkers(self.cat,self.key,self.rev)
        for i,token in enumerate(["Daten","schutz","recht","gilt","heute"]):
            self.cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",
                            (self.key,self.rev,i*.5,(i+1)*.5,token,token.lower()))
        store.correct_words(store.words()[:3],"Datenschutzrecht")
        merged = store.words()[0]
        self.assertEqual((merged["text"],merged["start"],merged["end"]),("Datenschutzrecht",0,1.5))
        self.assertEqual(len(self.cat.search_words(self.key,self.rev,["datenschutzrecht"],10)),1)
        full, = paragraphs(store)
        save_paragraph(store,full,"Freier Gesamttext.")
        film = dict(id=5,title="Film <1>",start=1.5,end=2.5)
        with self.assertRaisesRegex(ValueError,"prüfen"):
            export_readings(store,[film],self.project.root)
        part, = paragraphs(store,(1.5,2.5))
        self.assertTrue(part.review)
        self.assertEqual(part.source,"gilt heute")
        save_paragraph(store,part,"Heute & morgen.")
        folder = export_readings(store,[film],self.project.root)
        html = next(folder.glob("*.html")).read_text(encoding="utf8")
        self.assertIn("Heute &amp; morgen.",html)
        self.assertNotIn("Gesamttext",html)
        store.confirm_bleep(2,2.5)
        with self.assertRaisesRegex(ValueError,"prüfen"):
            export_readings(store,[film],self.project.root)
        part, = paragraphs(store,(1.5,2.5))
        self.assertIn("[Bleep]",part.source)
        store.correct_words([merged],None)
        self.assertEqual([w["text"] for w in store.words()[:3]], ["Daten","schutz","recht"])

    def test_cut_stream_plays_aligned_confirmed_bleeps(self):
        marks = [
            {"start": 1.3, "end": 1.65, "status": "Bleep"},
            {"start": 1.72, "end": 2, "status": "Erlaubt"},
        ]
        stream = CutStream(self.path, self.path, -1.25, 3, 1, 2.3, None, marks)
        try:
            encoded, _ = stream.proc.communicate(timeout=8)
            self.assertEqual(stream.proc.returncode, 0)
        finally:
            stream.close()
        raw = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                "pipe:0",
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "pipe:1",
            ],
            input=encoded,
            capture_output=True,
            check=True,
            timeout=8,
        ).stdout
        samples = array("h", raw)
        self.assertLess(max(abs(v) for v in samples[800:2500]), 20)
        for start, hz in ((0.43, 1000), (0.82, 300)):
            section = samples[round(start * 16000) : round((start + 0.12) * 16000)]
            pitch = sum(x < 0 <= y for x, y in pairwise(section)) * 16000 / len(section)
            self.assertAlmostEqual(pitch, hz, delta=12)

    def test_cut_preview_clock_and_picture_after_seek(self):
        import av
        import vlc
        from bleepling.tabs.cut_preview import VideoSurface

        video = self.path.with_suffix(".mp4")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=black:s=160x90:r=25:d=3",
                "-i",
                str(self.path),
                "-vf",
                "drawbox=color=white:t=fill:enable='between(t,0.95,1.35)'",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-c:a",
                "aac",
                str(video),
            ],
            check=True,
            timeout=8,
        )
        start, end = 0.48, 2.48
        marks = [dict(start=0.96, end=1.36, status="Bleep")]

        def stream():
            return CutStream(video, self.path, 0, 3, start, end, (160, 90), marks)

        encoded = stream()
        try:
            data, _ = encoded.proc.communicate(timeout=8)
            self.assertEqual(encoded.proc.returncode, 0)
        finally:
            encoded.close()
        with av.open(io.BytesIO(data)) as media:
            flash = next(f.time for f in media.decode(video=0) if f.to_ndarray(format="gray").mean() > 200)
        with av.open(io.BytesIO(data)) as media:
            sound = media.streams.audio[0]
            self.assertEqual(sound.codec_context.name, "pcm_s16le")
            frames = list(media.decode(sound))
            self.assertAlmostEqual(frames[0].time, 0, places=5)
            samples = array("h", b"".join(f.to_ndarray().tobytes() for f in frames))[::2]
        self.assertAlmostEqual(flash, 0.96 - start, places=3)
        # Jedes Sample im geschützten Wort muss zum Ersatzton gehören, auch in beiden Übergangsrampen.
        rate = 48000
        for n in range(round((0.96 - start) * rate), round((1.36 - start) * rate)):
            t = n / rate
            ramp = min(1, 250 * (t - (0.96 - start)), 250 * ((1.36 - start) - t))
            expected = 4096 * ramp * math.sin(2 * math.pi * 1000 * t)
            self.assertAlmostEqual(samples[n], expected, delta=2)
        self.assertLess(max(abs(b - a) for a, b in pairwise(samples[1000:-1000])), 550)

        # Die Zeitstempel an der Audioausgabe von VLC prüfen. An Datei- oder Paketzeitstempeln allein
        # lässt sich eine erneute Synchronisierung kurz vor der Wiedergabe der Samples nicht erkennen.
        live = stream()
        inst = vlc.Instance("--quiet", "--aout=dummy", "--avcodec-hw=none")
        player = inst.media_player_new()
        blocks = []

        @vlc.CallbackDecorators.AudioPlayCb
        def collect(_, buffer, count, pts):
            blocks.append((pts, count))

        try:
            media = live.media(inst, vlc)
            player.set_media(media)
            media.release()
            surface = VideoSurface(vlc, player, (160, 90))
            player.audio_set_callbacks(collect, None, None, None, None, None)
            player.audio_set_format("S16N", rate, 2)
            self.assertEqual(player.play(), 0)
            deadline = time.monotonic() + 7
            while (
                player.get_state() not in (vlc.State.Ended, vlc.State.Error) and time.monotonic() < deadline
            ):
                time.sleep(0.02)
            self.assertEqual(player.get_state(), vlc.State.Ended)
            self.assertGreater(surface.sequence, 15)
            self.assertEqual(sum(n for _, n in blocks), round((end - start) * rate))
            for (pts, count), (next_pts, _) in pairwise(blocks):
                self.assertAlmostEqual(next_pts - pts, count * 1_000_000 / rate, delta=1000)
        finally:
            live.interrupt()
            player.stop()
            player.release()
            live.close()
            inst.release()

    def test_person_context_lists_and_word_times(self):
        self.project.blocklist_file.write_text("Beispielwort", encoding="utf8")
        self.project.allowlist_file.write_text("Anna Weber", encoding="utf8")
        tokens = (
            "Die Kosten steigen. Die Kosten sinken. Die Grundlagen zum Datenschutz gelten auch für die digitale Verwaltung. "
            "Heute erklärt Frau Anna Weber das Verfahren. Herr Müller antwortet. beispielwort."
        ).split()
        words = [{"word": t, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, t in enumerate(tokens)]
        result = proposals(words, self.project)

        def expected(first, count, label, status):
            i = tokens.index(first)
            return (words[i]["start"], words[i + count - 1]["end"], label, status)

        self.assertEqual(
            set(result),
            {
                expected("Anna", 2, "Anna Weber", "Erlaubt"),
                expected("Müller", 1, "Müller", "Offen"),
                expected("beispielwort.", 1, "beispielwort", "Bleep"),
            },
        )

    def test_reanalysis_protects_decisions_and_rejects_stale_plan(self):
        self.seed()
        initial = self.cat.marks(self.key, self.rev)
        self.cat.edit(
            self.key,
            self.rev,
            [
                (initial[0]["id"], 0.5, 0.75, "Tisch", "Erlaubt"),
                (initial[1]["id"], 1, 1.25, "Tisch", "Offen"),
            ],
        )
        names = [
            (2, 2.25, "Name", "Offen"),
            (0.1, 0.3, "Neu", "Offen"),
            (0.5, 0.75, "Andere Schreibung", "Bleep"),
        ]
        before = self.cat.marks(self.key, self.rev)
        plan = update_plan(self.cat, self.key, self.rev, names)
        self.assertEqual(self.cat.marks(self.key, self.rev), before)
        self.cat.edit(self.key, self.rev, [(None, 0.3, 0.4, "Manuell", "Bleep")])
        with self.assertRaisesRegex(ValueError, "Prüfstand"):
            apply_plan(self.cat, self.key, self.rev, plan)
        apply_plan(self.cat, self.key, self.rev, update_plan(self.cat, self.key, self.rev, names))
        rows = self.cat.marks(self.key, self.rev)
        self.assertEqual(
            [(m["label"], m["status"]) for m in rows],
            [
                ("Neu", "Offen"),
                ("Manuell", "Bleep"),
                ("Tisch", "Erlaubt"),
                ("Tisch", "Offen"),
                ("Name", "Offen"),
            ],
        )
        self.cat.undo(self.key, self.rev)
        self.assertFalse(any(m["label"] == "Manuell" for m in self.cat.marks(self.key, self.rev)))

    def test_exclusions_before_and_after_recognition(self):
        self.cat.add_exclusions(["tISch"])
        self.seed()
        self.assertEqual(len(self.cat.marks(self.key, self.rev)), 2)
        self.cat.change(
            "INSERT INTO word VALUES(?,?,?,?,?,?)", (self.key, self.rev, 0.5, 0.75, "Tisch", "tisch")
        )
        found = self.cat.search_words(self.key, self.rev, ["tisch"], 20, True)
        self.assertIsNone(found[0]["id"])
        self.cat.edit(self.key, self.rev, [(None, 0.5, 0.75, "Tisch", "Bleep")])
        self.assertEqual(
            [m["status"] for m in self.cat.marks(self.key, self.rev)], ["Bleep", "Offen", "Offen"]
        )
        self.cat.undo(self.key, self.rev)
        self.assertEqual(len(self.cat.marks(self.key, self.rev)), 2)
        self.cat.add_exclusions(["Stuhl"])
        self.cat.save_exclusions(["tISch"], [])
        self.assertEqual(Catalogue(self.project).excluded_names(), ["Stuhl"])
        self.assertEqual([m["label"] for m in self.cat.marks(self.key, self.rev)], ["Tisch", "Tisch", "Name"])

    def test_keyboard_double_click_and_quick_exclusion(self):
        self.seed()
        root = tk.Tk()
        self.addCleanup(root.destroy)
        page = Review(
            root,
            SimpleNamespace(catalogue=self.cat, workflow=Workflow(self.cat), set_status=lambda _: None),
            guided=True,
        )
        page.pack(fill="both", expand=True)
        page.refresh()
        root.update()
        page.tree.focus_force()
        root.update()
        with patch.object(page, "preview") as preview:
            page.tree.event_generate("<KeyPress-space>")
            root.update()
            self.assertEqual(preview.call_args.args[4], [])
            page.tree.event_generate("<KeyPress-space>", state=1)
            root.update()
            self.assertEqual(preview.call_args.args[4][-1]["status"], "Bleep")
            page.tree.event_generate("<KeyPress-Down>")
            root.update()
            self.assertEqual(page.start.get(), "00:00:01.000")
            section = next(i for i, (_, _, m) in page.items.items() if m["label"] == "Stuhl")
            page.tree.see(section)
            root.update()
            x, y, w, h = page.tree.bbox(section, "#1")
            preview.reset_mock()
            for when in (1000, 1100):
                page.tree.event_generate("<ButtonPress-1>", x=x + 4, y=y + h // 2, time=when)
                page.tree.event_generate("<ButtonRelease-1>", x=x + 4, y=y + h // 2, time=when + 5)
                root.update()
            self.assertEqual(preview.call_count, 1)
            self.assertEqual(preview.call_args.args[2], 0.5)
            self.assertEqual(page.label.get(), "Stuhl")
        page.exclude_selected()
        self.assertEqual(self.cat.excluded_names(), ["Stuhl"])
        self.assertEqual(len(page.items), 3)

    def test_edit_touching_bleeps_from_last_word(self):
        from bleepling.services.chapter_markers import CutMarkers
        store = CutMarkers(self.cat, self.key, self.rev)
        for a,b in ((0.1,0.5),(0.5,0.7),(0.5,0.95),(0.7,1.3),(1.2,1.201),(2,2.1)):
            store.confirm_bleep(a,b)
        old = store.manual_bleeps(1.2,1.201)
        self.assertEqual(len(old), 5)
        self.assertIsNone(store.last_manual_action(old))
        store.confirm_bleep(0.1,0.78,old)
        self.assertEqual([(m["start"],m["end"]) for m in self.cat.marks(self.key,self.rev)],
                         [(0.1,0.78),(2,2.1)])
        action = store.last_manual_action(store.manual_bleeps(0.1,0.2))
        self.assertIsNotNone(action)
        self.cat.undo(*store.scope, expected_action=action)
        self.assertEqual(store.manual_bleeps(1.2,1.201),old)
        with self.assertRaises(ValueError):
            self.cat.undo(*store.scope, expected_action=action)

    def test_replace_two_manual_bleeps_and_find_next_masked_phrase(self):
        from bleepling.services.chapter_markers import CutMarkers
        store = CutMarkers(self.cat, self.key, self.rev)
        for i, word in enumerate(("Vorname", "Nachname,", "VORNAME", "Nachname")):
            self.cat.change("INSERT INTO word(rec,revision,start,end,text,norm) VALUES(?,?,?,?,?,?)",
                            (self.key, self.rev, i*0.5, i*0.5+0.4, word, word.lower()))
        store.confirm_bleep(0, 0.4)
        store.confirm_bleep(0.5, 0.9)
        old = store.manual_bleeps(0, 0.9)
        self.assertEqual(len(old), 2)
        store.confirm_bleep(0.05, 1, old)
        marks = self.cat.marks(self.key, self.rev)
        self.assertEqual([(m["start"], m["end"]) for m in marks], [(0.05, 1)])
        self.assertEqual(store.words()[0]["text"], "[Bleep]")
        self.assertEqual(store.find_phrase("vorname nachname", 0), [(0, 0.9), (1, 1.9)])
        self.assertEqual(store.find_phrase("Nachname", 1), [(1.5, 1.9)])
        self.cat.undo(self.key,self.rev)
        self.assertEqual(store.manual_bleeps(0, 0.9), old)

    def test_adjusted_bleep_resolves_selected_hit_once(self):
        self.seed()
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        page = Review(root, SimpleNamespace(catalogue=self.cat, workflow=Workflow(self.cat),
                                             set_status=lambda _: None), guided=True)
        page.refresh()
        first = next(i for i, (_, _, mark) in page.items.items() if mark["start"] == 0.5)
        page.focus_row(first)
        self.assertEqual(page.end.get(), "00:00:00.850")
        page.end.set("00:00:00.870")
        with patch.object(page, "preview") as preview:
            page.hear_selected(True)
            self.assertAlmostEqual(preview.call_args.args[4][-1]["end"], 0.87)
        page.manual()
        self.assertEqual(len(page.items), 3)
        marks = self.cat.marks(self.key, self.rev)
        self.assertEqual(len(marks), 4)
        self.assertEqual((marks[0]["status"], marks[0]["end"]), ("Bleep", 0.87))
        page.undo()
        restored = self.cat.marks(self.key, self.rev)[0]
        self.assertEqual((restored["status"], restored["end"]), ("Offen", 0.75))
        page.focus_row(next(i for i, (_, _, mark) in page.items.items() if mark["start"] == 0.5))
        page.decide("Bleep")
        self.assertAlmostEqual(self.cat.marks(self.key, self.rev)[0]["end"], 0.85)

    def test_neighbour_stays_bleeped_in_both_review_previews(self):
        self.seed()
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        page = Review(root, SimpleNamespace(catalogue=self.cat, workflow=Workflow(self.cat),
                                             set_status=lambda _: None), guided=True)
        page.refresh()
        first = next(i for i, (_, _, mark) in page.items.items() if mark["start"] == 0.5)
        page.focus_row(first)
        page.manual()
        second = next(i for i, (_, _, mark) in page.items.items() if mark["start"] == 1.0)
        page.focus_row(second)
        for tentative, original, expected in ((False, False, (1000, 300)), (True, False, (1000, 1000)),
                                               (False, True, (300, 300))):
            with self.subTest(tentative=tentative, original=original), patch.object(page, "preview") as preview:
                page.play(tentative, original=original)
                path, offset, start, length, marks, _, _ = preview.call_args.args
                samples = array("h", excerpt(path, offset, start, length, marks))
                for t, hz in zip((0.55, 1.05), expected):
                    segment = samples[round((t-start)*16000):round((t-start+0.1)*16000)]
                    self.assertAlmostEqual(sum(a < 0 <= b for a, b in pairwise(segment))*10, hz, delta=12)

    def test_open_group_preview_pitches_and_next_decision(self):
        self.seed()
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = SimpleNamespace(catalogue=self.cat, workflow=Workflow(self.cat), set_status=lambda _: None)
        page = Review(root, app, guided=True)
        page.pack()
        page.refresh()
        group = next(iter(page.groups))
        page.tree.selection_set(group)
        page.select()
        before = self.cat.marks(self.key, self.rev)

        def pitch(with_bleep):
            with patch.object(page, "preview") as play:
                page.play(with_bleep)
                path, offset, a, duration, marks, _, _ = play.call_args.args
            samples = array("h", excerpt(path, offset, a, duration, marks))
            segment = samples[round((0.53 - a) * 16000) : round((0.70 - a) * 16000)]
            return sum(x < 0 <= y for x, y in pairwise(segment)) * 16000 / len(segment)

        self.assertAlmostEqual(pitch(False), 300, delta=8)
        self.assertAlmostEqual(pitch(True), 1000, delta=8)
        self.assertEqual(self.cat.marks(self.key, self.rev), before)
        with patch("tkinter.messagebox.askokcancel", return_value=False):
            page.decide("Erlaubt")
        self.assertEqual(self.cat.marks(self.key, self.rev), before)
        with patch("tkinter.messagebox.askokcancel", return_value=True):
            page.decide("Erlaubt")
        self.assertEqual(len(page.items), 2)
        self.assertEqual(len(page.selected_ids()), 1)
        self.assertIn(page.label.get(), ("Stuhl", "Name"))
        page.undo()
        self.assertEqual(len(page.items), 4)
