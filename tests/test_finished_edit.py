"""Exercise the published file, copied picture track, cards and corrected chapter text."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from bleepling.services.finished_edit import finish_copy
from bleepling.services.project_service import ProjectService
from bleepling.services.recordings import Catalogue,probe
from bleepling.services.recording_workflow import Workflow


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg erforderlich")
class FinishedEditTests(unittest.TestCase):
    def test_exact_cut_and_card_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            project=ProjectService().create_project(Path(tmp),"Kurs")
            source=project.input_video_dir/"Film.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=black:s=160x90:d=4:r=25,drawbox=color=white:t=fill:enable='between(t,2,2.2)'",
                "-f","lavfi","-i","sine=duration=4,volume='between(t,2,2.2)':eval=frame","-c:v","libx264","-g","25","-keyint_min","25","-sc_threshold","0",
                "-c:a","aac",str(source)],check=True)
            cat=Catalogue(project)
            key=cat.add(source)
            rev=cat.revision(cat.recording(key))
            cat.change("UPDATE recording SET transcript=? WHERE id=?",(rev,key))
            for point,word in ((.5,"Vorlauf"),(1.5,"Beispiel")):
                cat.change("INSERT INTO word VALUES(?,?,?,?,?,?)",(key,rev,point,point+.1,word,word.lower()))
            flow=Workflow(cat)
            settings={k:v for k,v in project.read_settings().items() if k.startswith("render_")}
            spec=dict(start=0,end=4,video=True,state=flow.export_state(key,settings),render_settings=settings)
            job=dict(spec=json.dumps(spec),rec=key)
            copy=project.output_video_dir/"Kurz.mp4"
            finish_copy(flow,job,source,copy,.8,4,{},True,lambda _:None)
            self.assertAlmostEqual(probe(copy)[0],3.2,delta=.04)
            text=copy.with_suffix(".txt").read_text(encoding="utf8")
            self.assertNotIn("Vorlauf",text)
            self.assertIn("[00:00:00.700] Beispiel",text)
            job=cat.rows("SELECT spec,rec FROM job ORDER BY id DESC LIMIT 1")[0]
            card=project.titlecards_output_dir/"Start.png"
            Image.new("RGB",(160,90),"red").save(card)
            target=project.output_video_dir/"MitKarten.mp4"
            finish_copy(flow,job,copy,target,.2,2.8,{"intro":dict(path=card,seconds=.4),"outro":dict(path=card,seconds=.6)},True,lambda _:None)
            self.assertAlmostEqual(probe(target)[0],3.6,delta=.08)
            self.assertIn("[00:00:00.900] Beispiel",target.with_suffix(".txt").read_text(encoding="utf8"))
            channels=subprocess.check_output(["ffprobe","-v","error","-select_streams","a:0","-show_entries","stream=channels",
                                               "-of","csv=p=0",str(target)])
            self.assertEqual(int(channels),1)

            # Bei 25 Bildern pro Sekunde müssen der ursprüngliche Lichtblitz und der Piepton bei Sekunde 2 auch
            # nach beiden Schnitten (0,8 + 0,2 s) und der Vorspannkarte (0,4 s) gleichzeitig beginnen.
            import numpy as np
            def decode(options):
                return subprocess.check_output(["ffmpeg","-v","error","-i",str(target),*options,"pipe:1"])
            frames=np.frombuffer(decode(["-an","-vf","scale=1:1","-pix_fmt","gray","-f","rawvideo"]),dtype="u1")
            pcm=np.frombuffer(decode(["-vn","-ar","16000","-ac","1","-f","s16le"]),dtype="<i2")
            flash=np.flatnonzero(frames>210)[0]/25
            tone=np.flatnonzero(abs(pcm)>500)[0]/16000
            self.assertAlmostEqual(flash,1.4,delta=.041)
            self.assertAlmostEqual(tone,flash,delta=.041)
            self.assertLess(abs(pcm[:6000]).max(),10)
            self.assertLess(abs(pcm[-8000:]).max(),10)
