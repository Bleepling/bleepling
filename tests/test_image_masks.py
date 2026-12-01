import shutil
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from bleepling.services.cut_stream import CutStream
from bleepling.services.image_masks import masks, save_mask
from bleepling.services.image_masks import DEFAULT_STYLE, validate_style
from bleepling.services.omissions import add_omission
from bleepling.services.project_service import ProjectService
from bleepling.services.recording_workflow import Workflow
from bleepling.services.recordings import Catalogue, stamp


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg erforderlich")
class ImageMaskTests(unittest.TestCase):
    def test_drag_on_fitted_picture_and_finish_at_cursor(self):
        import tkinter as tk
        from time import monotonic, sleep
        from bleepling.tabs.cut_preview import CutPreview
        from bleepling.tabs.image_mask_controls import MaskControls

        with tempfile.TemporaryDirectory() as tmp:
            project = ProjectService().create_project(Path(tmp), "Vorschau")
            cat = Catalogue(project)
            source = project.input_video_dir / "Quelle.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=320x180:d=3",
                            "-c:v", "libx264", str(source)], check=True)
            key = cat.add(source)
            root = tk.Tk()
            try:
                root.geometry("600x650")
                p = CutPreview(root, source, source, 0, 0, 3, True, .4, None, tuple)
                p.pack(fill="both", expand=True)
                controls = MaskControls(p, cat, key)
                controls.pack()
                def wait_frame():
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        root.update()
                        if p.picture_time is not None and not p.future and not p.pending_frame:
                            return
                        sleep(.02)
                    self.fail("Vorschaubild fehlt")
                wait_frame()
                controls.action.invoke()
                x, y, width, height = p.image_bounds
                for event, fraction in [("<ButtonPress-1>", .25), ("<B1-Motion>", .7), ("<ButtonRelease-1>", .75)]:
                    p.screen.event_generate(event, x=round(x+width*fraction), y=round(y+height*fraction))
                self.assertEqual(controls.action.cget("text"), "Schwärzung hier beenden")
                self.assertEqual(controls.lead.get(), "0,5 s")
                self.assertEqual(controls.start, 0)
                for label, expected_start in [("0 s", .4), ("1 s", 0)]:
                    controls.lead.set(label)
                    controls.lead.event_generate("<<ComboboxSelected>>")
                    self.assertAlmostEqual(controls.start, expected_start)
                    self.assertEqual(cat.pref("image_mask_lead"), label)
                p.seek(1.6)
                wait_frame()
                controls.action.invoke()
                saved, = masks(cat, key)
                for k, expected in dict(x0=.25, y0=.25, x1=.75, y1=.75, start=0, end=1.6).items():
                    self.assertAlmostEqual(saved[k], expected, delta=.01)
                self.assertTrue(any(p.screen.type(i) == "rectangle" for i in p.screen.find_all()))
                controls.design()
                dialog = next(w for w in controls.winfo_children() if isinstance(w, tk.Toplevel))
                pane, = dialog.winfo_children()
                widgets = pane.winfo_children()
                entry = next(w for w in widgets if w.winfo_class() == "TEntry")
                entry.delete(0, "end")
                entry.insert(0, "Privat")
                buttons = widgets[-1].winfo_children()
                next(w for w in buttons if w.cget("text") == "Für Projekt übernehmen").invoke()
                self.assertEqual(masks(Catalogue(project), key)[0]["style"]["label"], "Privat")
            finally:
                root.destroy()

    def frames(self, path):
        raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-an",
                                      "-fps_mode", "passthrough", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"])
        return np.frombuffer(raw, dtype="u1").reshape(-1, 180, 320)

    def test_overlapping_masks_in_preview_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = ProjectService().create_project(Path(tmp), "Bildtest")
            project.write_settings({"render_scale": "Originalgröße beibehalten",
                                    "render_backend": "cpu", "render_preset": "ultrafast"})
            cat = Catalogue(project)
            source = project.input_video_dir / "Quelle.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=320x180:r=25:d=4",
                            "-f", "lavfi", "-i", "sine=d=4", "-c:v", "libx264", "-c:a", "pcm_s16le", str(source)], check=True)
            key = cat.add(source)
            cat.change("UPDATE recording SET transcript=? WHERE id=?", (cat.revision(cat.recording(key)), key))
            flow = Workflow(cat)
            initial = flow.export_state(key)
            save_mask(cat, key, 1, 2, (.1, .1, .6, .6))
            save_mask(cat, key, 1.6, 2.8, (.45, .45, .9, .9))
            rectangles = masks(Catalogue(project), key)
            self.assertEqual(len(rectangles), 2)
            self.assertNotEqual(initial, flow.export_state(key))
            target = project.output_video_dir / "Test.mkv"
            spec = dict(start=0, end=4, video=True, state=flow.export_state(key),
                        target=cat.stored_path(target), card_stamps={}, topics=[], chapter_transcript=False)
            flow.export(key, spec, lambda _: None)
            def check(frames, offset=0):
                for frame, first, second in [(24, False, False), (25, True, False), (40, True, True),
                                             (50, True, True), (51, False, True), (71, False, False)]:
                    pic = frames[frame + offset]
                    self.assertEqual(pic[26, 40] < 12, first, (frame, "links"))
                    self.assertEqual(pic[150, 265] < 12, second, (frame, "rechts"))
                    self.assertGreater(pic[8, 8], 235)
                self.assertGreater(frames[32+offset, 50:76, 65:163].max(), 150)  # heller Stempel
            check(self.frames(target))
            stream = CutStream(source, source, 0, 4, .4, 3.2, (320, 180), [], masks=rectangles)
            try:
                preview = Path(tmp) / "Vorschau.nut"
                preview.write_bytes(stream.proc.stdout.read())
                self.assertEqual(stream.proc.wait(timeout=10), 0)
                check(self.frames(preview), -10)
            finally:
                stream.close()
            add_omission(cat, key, .4, .8)
            card = project.titlecards_output_dir / "Test.png"
            Image.new("RGB", (320, 180), "red").save(card)
            project.write_settings(dict(render_cards={"intro": dict(path=cat.stored_path(card), seconds=.2)}))
            target = project.output_video_dir / "Film.mp4"
            spec.update(state=flow.export_state(key), target=cat.stored_path(target), card_stamps={"intro": stamp(card)})
            flow.export(key, spec, lambda _: None)
            check(self.frames(target), -5)
            old_state = flow.export_state(key)
            style = dict(DEFAULT_STYLE, fill="#ff0000", ink="#000000", label="PRIVAT", size="Groß")
            cat.remember("image_mask_style", json.dumps(style))
            self.assertEqual(masks(Catalogue(project), key)[0]["style"], style)
            self.assertNotEqual(flow.export_state(key), old_state)
            target = project.output_video_dir / "Stempel.mp4"
            spec.update(state=flow.export_state(key), target=cat.stored_path(target))
            flow.export(key, spec, lambda _: None)
            frame = self.frames(target)[32-5]
            self.assertTrue(55 < frame[26,40] < 95)  # Rot in der Graustufendekodierung
            self.assertLess(frame[38:90,55:170].min(), 15)  # schwarze Schrift
            with self.assertRaises(ValueError):
                validate_style(dict(style, fill="#ff000080"))
