"""Check the actual film and text generated with title cards and queued settings."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from benchmark_fixture import speech_sample
from bleepling.models.project import COMPACT_EXPORT_SETTINGS
from bleepling.services.recording_workflow import Workflow
from bleepling.services.recordings import Catalogue, probe, stamp
from bleepling.services.project_service import ProjectService


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg erforderlich")
class CardExport(unittest.TestCase):
    def test_play_button_starts_preview_with_assigned_card(self):
        import time
        import tkinter as tk
        import vlc
        from bleepling.tabs.film_preview import CardFilmPlayer

        with tempfile.TemporaryDirectory() as tmp:
            movie, card = Path(tmp)/"sample.mp4", Path(tmp)/"card.png"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:d=2",
                            "-f", "lavfi", "-i", "sine=duration=2", "-threads", "1", "-c:v", "libx264",
                            "-c:a", "aac", str(movie)], check=True, timeout=15)
            Image.new("RGB", (160,90), "white").save(card)
            root = tk.Tk()
            root.withdraw()
            try:
                player = CardFilmPlayer(root, (movie,movie,0,2,True,list), [(0,2)], 0, card, 0.3, (160,90))
                player.pack()
                player.vlc = vlc
                player.instance = vlc.Instance("--quiet", "--aout=dummy", "--avcodec-hw=none")
                player.play_button.invoke()
                self.assertTrue(player.playing, player.message.get())
                deadline = time.monotonic()+8
                while time.monotonic() < deadline:
                    root.update()
                    if player.current() > 0.35 and player.surface and player.surface.sequence > 1:
                        break
                    time.sleep(0.01)
                else:
                    self.fail("Keine laufenden Vorschaubilder nach der Titelkarte: " + player.message.get())
            finally:
                root.destroy()

    def test_card_order_sound_and_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = ProjectService().create_project(Path(tmp), "Probe")
            self.assertTrue(COMPACT_EXPORT_SETTINGS.items() <= project.read_settings().items())
            cat = Catalogue(project)
            movie = project.input_video_dir / "Quelle.mp4"
            def ff(*args):
                return subprocess.check_output(["ffmpeg", "-v","error", *map(str,args)],timeout=25)
            ff("-f","lavfi","-i","color=blue:s=160x90:r=25:d=3","-f","lavfi","-i",
               "sine=frequency=440:duration=3","-c:v","libx264","-c:a","aac",movie)
            key = cat.add(movie)
            rev = cat.revision(cat.recording(key))
            cat.change("UPDATE recording SET transcript=? WHERE id=?", (rev,key))
            cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",(key,rev,1.2,1.4,"Beispiel","beispiel"))
            cards, stamps = {}, {}
            for side,color,sec in (("intro","red",0.6),("outro","green",0.8)):
                image = project.titlecards_output_dir / (side+".png")
                Image.new("RGB",(100,100),color).save(image)
                cards[side] = dict(path=cat.stored_path(image),seconds=sec)
                stamps[side] = stamp(image)
            project.write_settings(dict(render_cards=cards,render_preset="ultrafast"))
            settings = {k:v for k,v in project.read_settings().items() if k.startswith("render_")}
            flow = Workflow(cat)
            destination = Path(tmp)/"Lernmaterial"
            destination.mkdir()
            target = destination / "Film.mp4"
            spec = dict(start=1,end=2,video=True,target=cat.stored_path(target),chapter_transcript=True,
                        state=flow.export_state(key,settings), render_settings=settings,card_stamps=stamps,
                        export_dir=str(destination), topics=[(.2,.7,"Thema A")])
            project.write_settings(dict(render_scale="Originalgröße beibehalten",render_cards={}))
            flow.export(key,spec,lambda _:None)
            duration,w,h,sound,_ = probe(target)
            self.assertEqual((w,h,sound),(1920,1080,1))
            self.assertAlmostEqual(duration,2.4,delta=.05)
            for t,color in ((.3,0),(1.0,2),(2.0,1)):
                rgb = ff("-ss",t,"-i",target,"-frames:v",1,"-vf","crop=2:2,scale=1:1","-f","rawvideo","-pix_fmt","rgb24","pipe:1")
                self.assertEqual(rgb.index(max(rgb)),color)
            chapters = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_chapters","-of","json",str(target)]))["chapters"]
            topic = next(ch for ch in chapters if ch["tags"]["title"]=="Thema A")
            self.assertAlmostEqual(float(topic["start_time"]),.8,delta=.001)
            import array
            for t,silent in ((.15,True),(.9,False),(2.05,True)):
                samples = array.array("h",ff("-ss",t,"-i",target,"-t","0.15","-vn","-ac","1","-f","s16le","pipe:1"))
                self.assertTrue(samples, f"Tonspur fehlt bei {t}s")
                self.assertEqual(max(map(abs,samples)) < 8,silent)
            from bleepling.services.time_service import format_time_point
            self.assertIn(format_time_point(.8),target.with_suffix(".txt").read_text(encoding="utf8"))

    def test_select_all_edit_name_and_queue_to_chosen_folder(self):
        import tkinter as tk
        from types import SimpleNamespace
        from tkinter import ttk
        from bleepling.tabs.recording_tabs import Delivery
        from bleepling.utils.window_placement import AnchoredDialog

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        with tempfile.TemporaryDirectory() as tmp:
            project = ProjectService().create_project(Path(tmp), "Auswahl")
            cat = Catalogue(project)
            source = project.input_audio_dir / "Ton.wav"
            shutil.copyfile(speech_sample(),source)
            key = cat.add(source)
            cat.change("INSERT OR IGNORE INTO recording(id) VALUES(?)",(key,))
            rev = cat.revision(cat.recording(key))
            cat.change("UPDATE recording SET transcript=? WHERE id=?",(rev,key))
            cat.remember("active",key)
            first = cat.add_chapter(key,"Erster Film",0,1)
            cat.add_chapter(key,"Zweiter Film",1,2)
            destination = Path(tmp)/"Ziel"
            destination.mkdir()
            root = tk.Tk()
            root.withdraw()
            try:
                app = SimpleNamespace(catalogue=cat, workflow=Workflow(cat), notebook=SimpleNamespace(select=lambda:""))
                tab = Delivery(root,app)
                from bleepling.tabs.output_settings import output_settings
                saved = project.read_settings()
                keys = ("render_backend","render_preset","render_quality","render_audio_bitrate","render_scale")
                app.settings_tab = SimpleNamespace(**{k: tk.StringVar(root, value=saved[k]) for k in keys})
                app.editor_changed = lambda _: False
                app.remember_editor = lambda _: None
                project.write_settings({"render_scale":"Originalgröße beibehalten","render_quality":20})
                output_settings(tab)
                dialog = next(w for w in descendants(tab) if isinstance(w,AnchoredDialog))
                controls = {str(w["text"]):w for w in descendants(dialog) if isinstance(w,ttk.Button)}
                controls["Kleinere Datei"].invoke()
                controls["Für dieses Projekt speichern"].invoke()
                self.assertTrue(COMPACT_EXPORT_SETTINGS.items() <= project.read_settings().items())
                # Beim Schließen des Fensters muss die gewählte Auflösung auch dann übernommen werden,
                # wenn die wiederhergestellte Fensterhöhe für das Formular zu klein ist.
                output_settings(tab)
                dialog = next(w for w in descendants(tab) if isinstance(w,AnchoredDialog))
                dialog.geometry("440x220")
                dialog.update_idletasks()
                button = next(w for w in descendants(dialog) if isinstance(w,ttk.Button)
                              and w["text"]=="Für dieses Projekt speichern")
                self.assertLessEqual(button.winfo_rooty()+button.winfo_height(),
                                     dialog.winfo_rooty()+dialog.winfo_height())
                scale = next(w for w in descendants(dialog) if isinstance(w,ttk.Combobox)
                             and any("1280" in v for v in w["values"]))
                scale.current(1)
                web = scale.get()
                dialog.tk.call(dialog.protocol("WM_DELETE_WINDOW"))
                output_settings(tab)
                dialog = next(w for w in descendants(tab) if isinstance(w,AnchoredDialog))
                scale = next(w for w in descendants(dialog) if isinstance(w,ttk.Combobox)
                             and web in w["values"])
                self.assertEqual(scale.get(), web)
                scale.current(0)
                next(w for w in descendants(dialog) if isinstance(w,ttk.Button) and w["text"]=="Abbrechen").invoke()
                self.assertEqual(project.read_settings()["render_scale"],web)
                tab.mode.set("Audio")
                tab.scope.set("Kapitel")
                errors = []
                def choose():
                    dialog = next(w for w in descendants(root) if isinstance(w,AnchoredDialog))
                    try:
                        widgets = list(descendants(dialog))
                        buttons = {str(w["text"]):w for w in widgets if isinstance(w,ttk.Button)}
                        tree = next(w for w in widgets if isinstance(w,ttk.Treeview))
                        self.assertEqual([tree.set(i,"use") for i in tree.get_children()],["☑","☐"])
                        buttons["Alle auswählen"].invoke()
                        folder,name = [w for w in widgets if isinstance(w,ttk.Entry)]
                        folder.delete(0,"end")
                        folder.insert(0,str(destination))
                        name.delete(0,"end")
                        name.insert(0,"Einführung")
                        buttons["Auswahl übernehmen"].invoke()
                    except Exception as exc:
                        errors.append(exc)
                        dialog.destroy()
                root.after(80,choose)
                jobs = tab.plan({first},choose_files=True)
                if errors:
                    raise errors[0]
                self.assertEqual(len(jobs),2)
                app.workflow.run()
                self.assertEqual(sorted(p.name for p in destination.iterdir()),
                                 ["Einführung.m4a","Einführung.txt","Zweiter Film.m4a","Zweiter Film.txt"])

                from bleepling.tabs.titlecards_tab import TitleCardsTab
                app.project = project
                designer = app.titlecards_tab = TitleCardsTab(root,app)
                designer.title_text.delete("1.0","end")
                designer.title_text.insert("1.0","Titel der Vorlage")
                designer.use_film_template()
                self.assertEqual(cat.pref("film-titelvorlage"),"1")
                video = project.input_video_dir / "Vortrag.mp4"
                subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=s=160x90:d=3",
                                "-f","lavfi","-i","sine=duration=3","-c:v","libx264","-c:a","aac",str(video)],check=True)
                video_key = cat.add(video)
                cat.remember("active",video_key)
                cat.change("UPDATE recording SET transcript=? WHERE id=?",(cat.revision(cat.recording(video_key)),video_key))
                one = cat.add_chapter(video_key,"Kapitel eins",0,1)
                cat.add_chapter(video_key,"Kapitel zwei",1,2)
                tab.mode.set("Video")
                def choose_one():
                    dialog = next(w for w in descendants(root) if isinstance(w,AnchoredDialog))
                    try:
                        widgets = list(descendants(dialog))
                        checks = {str(w["text"]):w for w in widgets if isinstance(w,ttk.Checkbutton)}
                        checks["Transkript als TXT mitspeichern"].invoke()
                        checks["Auch am Ende zeigen"].invoke()
                        folder,name,title = [w for w in widgets if w.winfo_class()=="TEntry"]
                        self.assertEqual(title.get(),"Kapitel eins")
                        canvas = next(w for w in widgets if isinstance(w,tk.Canvas))
                        dialog.update_idletasks()
                        import time
                        end = time.monotonic()+3
                        while not hasattr(canvas,"photo") and time.monotonic()<end:
                            dialog.update()
                            time.sleep(.02)
                        self.assertTrue(canvas.find_all())
                        self.assertTrue(hasattr(canvas,"photo"))
                        for field,value in ((folder,destination),(name,"Einzelfilm"),(title,"Individueller Titel")):
                            field.delete(0,"end")
                            field.insert(0,str(value))
                        next(w for w in widgets if isinstance(w,ttk.Button) and w["text"]=="Auswahl übernehmen").invoke()
                    except Exception as exc:
                        errors.append(exc)
                        dialog.destroy()
                root.after(80,choose_one)
                ids = tab.plan({one},choose_files=True)
                if errors:
                    raise errors[0]
                self.assertEqual(len(ids),1)
                spec = json.loads(cat.rows("SELECT spec FROM job WHERE id=?",ids)[0]["spec"])
                self.assertFalse(spec["chapter_transcript"])
                image = project.root / spec["card_override"]["intro"]["path"]
                self.assertEqual(spec["card_override"]["intro"], spec["card_override"]["outro"])
                self.assertEqual(image,designer.film_card("Individueller Titel"))
                self.assertNotEqual(image,designer.film_card("Kapitel zwei"))
                self.assertEqual(designer.title_text.get("1.0","end-1c"),"Titel der Vorlage")
                app.workflow.run()
                self.assertAlmostEqual(probe(destination/"Einzelfilm.mp4")[0],7,delta=.08)
                self.assertFalse((destination/"Einzelfilm.txt").exists())
                from bleepling.tabs.film_cards import edit_film_card, assignment
                chapter = next(c for c in cat.chapters(video_key) if c["id"] == one)
                shared = designer._state_path().read_bytes()
                def attach():
                    dialog = next(w for w in descendants(tab) if isinstance(w, AnchoredDialog))
                    editor = next(w for w in descendants(dialog) if isinstance(w, TitleCardsTab))
                    editor.box_color_var.set("Grün")
                    next(w for w in descendants(dialog) if isinstance(w, ttk.Button)
                         and w["text"]=="Diesem Film zuordnen").invoke()
                root.after(80, attach)
                edit_film_card(tab, cat.recording(video_key), chapter)
                card = assignment(cat, video_key, one)
                self.assertEqual(card["layout"]["box_color"], "Grün")
                self.assertEqual(shared, designer._state_path().read_bytes())
                ids = tab.plan({one})
                spec = json.loads(cat.rows("SELECT spec FROM job WHERE id=?", ids)[0]["spec"])
                self.assertEqual(spec["card_override"], {s: dict(path=card["path"],seconds=3)
                                                         for s in ("intro","outro")})
                cat.rename_chapter(video_key, one, "Neuer Titel")
                from bleepling.tabs.film_cards import card_path
                self.assertNotEqual(card_path(tab, card, "Neuer Titel"), project.root/card["path"])
                chapter = next(c for c in cat.chapters(video_key) if c["id"] == one)
                custom = "Erste Zeile\nZweite Zeile"
                def change_text():
                    dialog = next(w for w in descendants(tab) if isinstance(w, AnchoredDialog))
                    editor = next(w for w in descendants(dialog) if isinstance(w, TitleCardsTab))
                    editor.title_text.delete("1.0","end")
                    editor.title_text.insert("1.0",custom)
                    next(w for w in descendants(dialog) if isinstance(w, ttk.Button)
                         and w["text"]=="Diesem Film zuordnen").invoke()
                root.after(80, change_text)
                edit_film_card(tab, cat.recording(video_key), chapter)
                card = assignment(cat, video_key, one)
                self.assertEqual(card["card_text"],custom)
                self.assertEqual(next(c["title"] for c in cat.chapters(video_key) if c["id"]==one),"Neuer Titel")
                cached = project.root/card["path"]
                self.assertEqual(card_path(tab,card,"Späterer Filmname"),cached)
                cached.unlink()
                self.assertEqual(card_path(tab,card,"Späterer Filmname"),cached)
                self.assertTrue(cached.is_file())
                self.assertEqual(shared, designer._state_path().read_bytes())
                ids = tab.plan({one})
                spec = json.loads(cat.rows("SELECT spec FROM job WHERE id=?",ids)[0]["spec"])
                for side in ("intro","outro"):
                    self.assertEqual(spec["card_override"][side]["path"],card["path"])

            finally:
                root.destroy()
