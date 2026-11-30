import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import numpy as np
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from benchmark_fixture import speech_sample
from bleepling.services.omissions import add_omission, omissions
from bleepling.services.cut_stream import CutStream
from bleepling.services.recordings import Catalogue, stamp, probe
from bleepling.services.recording_workflow import Workflow
from bleepling.services.project_service import ProjectService


@unittest.skipUnless(shutil.which("ffmpeg"),"FFmpeg erforderlich")
class OmissionTests(unittest.TestCase):
    def test_two_joins_redacted_and_timed(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = ProjectService().create_project(Path(tmp),"Schnitt")
            project.write_settings({"render_scale":"Originalgröße beibehalten","render_preset":"ultrafast"})
            cat = Catalogue(project)
            path = project.input_video_dir/"Vortrag.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",
                "color=black:s=160x90:d=8:r=25,drawbox=color=white:t=fill:enable='between(t,6,6.4)'",
                "-f","lavfi","-i","sine=f=310:d=8","-c:v","libx264","-c:a","aac",str(path)],check=True)
            key=cat.add(path)
            rev=cat.revision(cat.recording(key))
            cat.change("UPDATE recording SET transcript=? WHERE id=?",(rev,key))
            for t,word in ((.4,"Vorher"),(1.5,"Störung"),(2.5,"Mitte"),(4,"Unterbrechung"),(6,"Name")):
                cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",(key,rev,t,t+.2,word,word.lower()))
            cat.change("INSERT INTO mark(rec,revision,start,end,label,status) VALUES(?,?,?,?,?,?)",(key,rev,6,6.4,"Name","Bleep"))
            add_omission(cat,key,1,2)
            add_omission(cat,key,3.5,5)
            with self.assertRaises(ValueError):
                add_omission(cat,key,4,6)
            self.assertEqual(len(omissions(Catalogue(project),key)),2)
            card=project.titlecards_output_dir/"Karte.png"
            Image.new("RGB",(160,90),"red").save(card)
            project.write_settings(dict(render_cards={"intro":dict(path=cat.stored_path(card),seconds=.4)}))
            flow=Workflow(cat)
            target=project.output_video_dir/"Film.mp4"
            spec=dict(start=0,end=8,video=True,state=flow.export_state(key),target=cat.stored_path(target),
                      card_stamps=dict(intro=stamp(card)),topics=[(1,2,"Ausgelassen"),(5.5,7,"Thema")],chapter_transcript=True)
            flow.export(key,spec,lambda _:None)
            self.assertAlmostEqual(probe(target)[0],5.9,delta=.05)
            text=target.with_suffix(".txt").read_text(encoding="utf8")
            self.assertIn("[00:00:01.900] Mitte",text)
            self.assertIn("[00:00:03.900] [Bleep]",text)
            self.assertNotIn("Unterbrechung",text)
            self.assertNotIn("Störung",text)
            chapters=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_chapters","-of","json",str(target)]))["chapters"]
            by_name={ch["tags"]["title"]:float(ch["start_time"]) for ch in chapters}
            self.assertNotIn("Ausgelassen",by_name)
            self.assertAlmostEqual(by_name["Thema"],3.4,places=2)
            frames=np.frombuffer(subprocess.check_output(["ffmpeg","-v","error","-i",str(target),"-an","-vf","scale=1:1",
                "-pix_fmt","gray","-f","rawvideo","pipe:1"]),dtype="u1")
            self.assertAlmostEqual(np.flatnonzero(frames>210)[0]/25,3.9,delta=.041)
            def tone(file,point):
                raw=subprocess.check_output(["ffmpeg","-v","error","-ss",str(point),"-i",str(file),"-vn","-t","0.15","-ac","1","-ar","16000","-f","s16le","pipe:1"])
                signal=np.frombuffer(raw,"<i2")
                return np.count_nonzero((signal[1:]>=0)&(signal[:-1]<0))*16000/len(signal)
            self.assertAlmostEqual(tone(target,4),1000,delta=15)
            self.assertAlmostEqual(tone(target,3.6),310,delta=15)
            spans=[(3,3.5),(5,6.4)]
            stream=CutStream(path,path,0,8,3,6.4,(160,90),cat.marks(key,rev),spans)
            try:
                temp=Path(tmp)/"Test.nut"
                temp.write_bytes(stream.proc.stdout.read())
                self.assertEqual(stream.proc.wait(timeout=10),0)
                self.assertAlmostEqual(tone(temp,1.6),1000,delta=20)
            finally:
                stream.close()

            audio=project.output_audio_dir/"Ausschnitt.m4a"
            audio_spec=dict(spec,start=1.7,end=6.6,target=cat.stored_path(audio),video=False,topics=[])
            flow.export(key,audio_spec,lambda _:None)
            self.assertAlmostEqual(probe(audio)[0],3.1,delta=.05)
            self.assertAlmostEqual(tone(audio,2.6),1000,delta=15)
            self.assertIn("[00:00:02.500] [Bleep]",audio.with_suffix(".txt").read_text(encoding="utf8"))

    def test_step_five_controls(self):
        import tkinter as tk
        from tkinter import ttk
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from bleepling.tabs.omission_tab import OmissionTab
        from bleepling.tabs.recording_tabs import seconds
        from bleepling.services.time_service import format_time_point

        with tempfile.TemporaryDirectory() as tmp:
            cat = Catalogue(ProjectService().create_project(Path(tmp),"Vorschau"))
            source = cat.project.input_audio_dir/"Probe.wav"
            shutil.copyfile(speech_sample(),source)
            key=cat.add(source)
            cat.change("INSERT OR IGNORE INTO recording(id) VALUES(?)",(key,))
            root=tk.Tk()
            root.withdraw()
            try:
                controls={}
                def button(parent,label,cmd):
                    widget=ttk.Button(parent,text=label,command=cmd)
                    controls[label]=widget
                    widget.pack(side="left")
                    return widget
                player=SimpleNamespace(draw_chapters=Mock(),current=Mock(side_effect=[1,2]),pause=Mock(),play=Mock())
                rec=cat.recording(key)
                panel=OmissionTab(root,cat,rec,player,button,seconds)
                controls["Auslassen ab hier"].invoke()
                controls["Weiter ab hier"].invoke()
                self.assertEqual(panel.start.get(),format_time_point(1))
                controls["Passage speichern"].invoke()
                controls["Übergang prüfen"].invoke()
                end=min(rec["duration"],5)
                player.play.assert_called_once_with(0,end,spans=[(0,1),(2,end)])
                fine = next(w for w in panel.winfo_children() if isinstance(w,ttk.LabelFrame))
                for line,edge in zip(fine.winfo_children(),("start","end")):
                    for delta in (-100,-50,50,100):
                        before = omissions(cat,key)[0]
                        next(w for w in line.winfo_children() if w.cget("text")==f"{delta:+d}").invoke()
                        updated = omissions(cat,key)[0]
                        self.assertAlmostEqual(updated[edge],before[edge]+delta/1000)
                        self.assertEqual(player.timeline_omissions,[updated])
                        self.assertEqual(player.play.call_args.kwargs["spans"][0][1],updated["start"])
                        self.assertEqual(player.play.call_args.kwargs["spans"][1][0],updated["end"])
                # Auch nach Neuzeichnen oder Größenänderung liegt die schwarze Überlagerung über den Kapiteln und unter dem Cursor.
                from bleepling.tabs.cut_preview import CutPreview
                canvas=tk.Canvas(root,width=240,height=15)
                track=SimpleNamespace(slider=canvas,position=0,highlighted_chapter=None,timeline_chapters=[dict(start=0,end=3)],
                                      timeline_omissions=player.timeline_omissions,marker_x=lambda t:round(t*50))
                track.draw_cursor=lambda:CutPreview.draw_cursor(track)
                canvas.pack()
                canvas.update_idletasks()
                for _ in range(2):
                    CutPreview.draw_chapters(track)
                    rect, *stripes = canvas.find_withtag("omission")
                    self.assertTrue(stripes)
                    self.assertEqual(tuple(stripes),canvas.find_withtag("hatch"))
                    self.assertEqual(canvas.coords(rect)[::2],[50,100])
                    self.assertEqual(canvas.find_all(),canvas.find_withtag("chapter")+tuple([rect,*stripes])+canvas.find_withtag("cursor"))
                controls["Wieder einschließen"].invoke()
                self.assertFalse(omissions(cat,key))
                self.assertFalse(player.timeline_omissions)
                player.current.side_effect = None
                player.current.return_value = 1.5
                markers = [dict(start=t) for t in (0,1,2,3)]
                with patch("tkinter.messagebox.askokcancel", return_value=False):
                    self.assertFalse(panel.suggest_between(markers))
                self.assertFalse(omissions(cat,key))
                with patch("tkinter.messagebox.askokcancel", return_value=True):
                    self.assertTrue(panel.suggest_between(markers))
                    self.assertEqual([(r["start"],r["end"]) for r in omissions(cat,key)],[(1,2)])
                    player.current.return_value = 3
                    self.assertTrue(panel.suggest_between(markers))
                    self.assertEqual(omissions(cat,key)[1]["end"],3)
                    player.current.return_value = 4
                    with self.assertRaises(ValueError):
                        panel.suggest_between(markers)
            finally:
                root.destroy()
