"""Exercise filler review and paired delivery using a one-second local recording."""
import json
import shutil
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bleepling.services.audio_excerpt import excerpt
from bleepling.services.fillers import scan, scan_position, source_key
from bleepling.services.project_service import ProjectService
from bleepling.services.recording_workflow import Workflow
from bleepling.services.recordings import Catalogue
from bleepling.tabs.filler_review import FillerReview, remaining_time
from bleepling.tabs.recording_tabs import Delivery


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg erforderlich")
class ReviewTests(unittest.TestCase):
    def test_bulk_decisions_pair_and_bleep_priority(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as folder:
            project = ProjectService().create_project(Path(folder), "Probe")
            cat = Catalogue(project)
            path = project.input_audio_dir / "Ton.wav"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                            "sine=frequency=330:duration=1", str(path)], check=True)
            key = cat.add(path)
            cat.change("INSERT OR IGNORE INTO recording(id) VALUES(?)", (key,))
            rec = cat.recording(key)
            revision = cat.revision(rec)
            cat.change("UPDATE recording SET transcript=? WHERE id=?", (revision, key))
            cat.remember("active", key)
            source = source_key(cat, rec)
            for start,end in ((.1,.2),(.4,.7),(.8,.9)):
                cat.change("INSERT INTO filler_hit VALUES(?,?,?,?,?,?)",(key,source,start,end,"äh","Offen"))
            cat.change("INSERT INTO filler_progress VALUES(?,?,?)",(key,source,rec["duration"]))
            cat.change("INSERT INTO mark(rec,revision,start,end,label,status) VALUES(?,?,?,?,?,?)",
                       (key,revision,.5,.6,"Name","Bleep"))
            root = tk.Tk()
            root.withdraw()
            try:
                flow = Workflow(cat)
                dialog = FillerReview(root,cat,rec,revision)
                self.assertEqual(str(dialog.accept["state"]), "normal")
                dialog.decide("Übersprungen")
                with patch("tkinter.messagebox.askyesno", return_value=True):
                    dialog.bulk(True)
                states = [r["status"] for r in cat.rows("SELECT status FROM filler_hit ORDER BY start")]
                self.assertEqual(states, ["Übersprungen","Stumm","Stumm"])
                with patch.object(dialog,"play") as play:
                    dialog.muted = False
                    self.assertEqual(dialog.toggle(None),"break")
                    play.assert_called_once_with(True)
                delivery = Delivery(root,SimpleNamespace(catalogue=cat,workflow=flow,notebook=SimpleNamespace(select=lambda:"")))
                delivery.mode.set("Audio")
                self.assertEqual(len(delivery.plan()),2)
                exports = [json.loads(row["spec"]) for row in cat.rows("SELECT spec FROM job ORDER BY id")]
                for spec in exports:
                    flow.export(key,spec,lambda _:None)
                samples = [np.frombuffer(excerpt(project.root/s["target"],0,0,1),"<i2") for s in exports]
                original, muted = samples
                self.assertEqual(len(original),len(muted))
                self.assertGreater(np.abs(original[6800:7400]).mean(),200)
                self.assertLess(np.abs(muted[6800:7400]).mean(),5)
                for signal in samples:
                    self.assertGreater(np.abs(signal[8400:9150]).mean(),200)
                    self.assertGreater(np.abs(signal[2100:2600]).mean(),200)
                with patch("tkinter.messagebox.askyesno",return_value=True):
                    dialog.bulk(False)
                self.assertEqual([r["status"] for r in cat.rows("SELECT status FROM filler_hit ORDER BY start")],
                                 ["Übersprungen","Offen","Offen"])
            finally:
                root.destroy()

    def test_search_resumes_at_committed_chunk(self):
        with tempfile.TemporaryDirectory() as folder:
            project = ProjectService().create_project(Path(folder), "Fortsetzen")
            cat = Catalogue(project)
            path = project.input_audio_dir / "Test.wav"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                            "sine=frequency=300:duration=27", str(path)], check=True)
            key = cat.add(path)
            cat.change("INSERT OR IGNORE INTO recording(id) VALUES(?)", (key,))
            rec = cat.recording(key)
            source = source_key(cat, rec)
            worker = Workflow(cat)

            def recognize(_wav, target, _settings, *, fillers):
                self.assertTrue(fillers)
                words = [{"word":"ähm", "start":2.5,"end":2.8}, {"word":"ähnlich","start":3.0,"end":3.4}]
                target.write_text(json.dumps({"segments":[{"words":words}]}),encoding="utf8")

            with patch.object(worker, "recognize", side_effect=recognize) as speech:
                with self.assertRaises(InterruptedError):
                    scan(worker,rec,source,lambda *_:worker.pause())
                self.assertEqual(scan_position(cat,key,source),24)
                cat.change("UPDATE filler_hit SET status='Übersprungen'")
                reports = []
                worker.cancel.clear()
                scan(worker,rec,source,lambda pos, count: reports.append((pos,count)))
                scan(worker,rec,source,lambda pos, count: reports.append((pos,count)))
                self.assertEqual(speech.call_count,2)
                self.assertEqual(reports, [(rec["duration"], 2)])
            self.assertEqual(scan_position(cat,key,source),rec["duration"])
            self.assertEqual([r["status"] for r in cat.rows("SELECT status FROM filler_hit ORDER BY start")],
                             ["Übersprungen","Offen"])


class TimeEstimateTests(unittest.TestCase):
    def test_resume_uses_only_new_progress(self):
        self.assertIn("ermittelt", remaining_time([(12, 2400)], 3120))
        self.assertEqual(remaining_time([(12, 2400), (24, 2424)], 3120), "Noch ca. 6 Min.")
        self.assertEqual(remaining_time([(12, 2400), (24, 2424)], 2440), "Noch ca. 8 Sek.")
