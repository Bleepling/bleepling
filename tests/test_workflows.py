import math
import shutil
import sys
import tempfile
import unittest
import wave
from array import array
from pathlib import Path
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bleepling.services.cut_service import CutService, RenderCancelledError
from bleepling.services.project_service import ProjectService
from bleepling.services.render_service import build_bleep_audio_filter, run_render_command
from bleepling.utils.file_io import staged_output


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_project_copy_uses_selected_directory(self):
        service = ProjectService()
        project = service.create_project(self.root, "Original")
        copy = self.root / "Kopie"
        shutil.copytree(project.root, copy)
        opened = service.load_project(copy)
        opened.write_settings({"render_quality": 19})
        self.assertEqual(service.load_project(copy).read_settings()["render_quality"], 19)
        self.assertEqual(project.read_settings()["render_quality"], 29)
        self.assertTrue(service.validate_project(self.root / "kein_projekt"))
        self.assertFalse((self.root / "kein_projekt").exists())

    def test_review_exports_only_for_evaluated_candidate_file(self):
        from unittest.mock import patch
        from bleepling.gui.main_window import BleeplingApp

        project = ProjectService().create_project(self.root, "Fortbildung")
        raw = project.candidates_raw_dir
        first, second = raw / "Tag1.txt", raw / "Tag2.txt"
        content = "00:00:03.000 | Muster | Frau Muster spricht."
        for path in (first, second):
            path.write_text(content, encoding="utf-8")
        with patch.object(BleeplingApp, "_state_file", return_value=self.root / "ui.json"):
            app = BleeplingApp()
            try:
                app.withdraw()
                app.set_project(project)
                tab = app.combined_review_tab
                tab.candidate_var.set(first.name)
                tab.block_text.insert("1.0", "Muster")
                tab.evaluate_into_review()
                tab.save_reviewed_and_times()
                original_times = (project.times_dir / "Tag1.times.txt").read_bytes()
                self.assertTrue(original_times)
                tab.candidate_var.set(second.name)
                app.bleeping_tab.candidate_var.set(second.name)
                protect = [
                    project.times_dir / "Tag2.times.txt",
                    project.candidates_reviewed_dir / "Tag2.reviewed.txt",
                    project.candidates_reviewed_dir / "Tag2.merged_preview.reviewed.txt",
                ]
                for target in protect:
                    target.write_bytes(b"existing")
                tab.save_reviewed_and_times()
                tab.write_times_only()
                tab._write_preview_review_file()
                app.bleeping_tab.create_times_from_preview()
                self.assertTrue(all(target.read_bytes() == b"existing" for target in protect))
                tab.candidate_var.set(first.name)
                first.write_text(content.replace("03.000", "08.000"), encoding="utf-8")
                self.assertFalse(tab._review_matches_selection())
                tab.evaluate_into_review()
                self.assertTrue(tab._review_matches_selection())
                tab.write_times_only()
                self.assertNotEqual((project.times_dir / "Tag1.times.txt").read_bytes(), original_times)
            finally:
                app.destroy()

    def test_atomic_output_preserves_previous_version_on_failure(self):
        target = self.root / "export.mp4"
        target.write_bytes(b"first")
        with self.assertRaises(RuntimeError):
            with staged_output(target) as pending:
                pending.write_bytes(b"incomplete")
                raise RuntimeError("aborted")
        self.assertEqual(target.read_bytes(), b"first")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_chapter_pair_keeps_both_old_files_if_video_is_locked(self):
        video = self.root / "kapitel.mp4"
        transcript = video.with_suffix(".txt")
        video.write_bytes(b"vorher")
        transcript.write_text("vorher", encoding="utf8")
        replace = Path.replace

        def publish(path, target):
            if target == video:
                raise PermissionError("Datei ist geöffnet")
            return replace(path, target)

        with patch.object(Path, "replace", publish), self.assertRaises(PermissionError):
            with staged_output(video, text_sidecar=True) as pending:
                pending.write_bytes(b"neu")
                pending.with_suffix(".txt").write_text("neu", encoding="utf8")
        self.assertEqual(video.read_bytes(), b"vorher")
        self.assertEqual(transcript.read_text(encoding="utf8"), "vorher")

    def test_working_video_requires_matching_sources_and_output(self):
        project = ProjectService().create_project(self.root, "Test")
        service = CutService()
        sources = [project.input_video_dir / name for name in ("Tag1.mp4", "Tag2.mp4")]
        for path in sources:
            path.write_bytes(b"video")
        out = service.working_video_dir(project) / "Tag1_arbeitsvideo.mp4"
        out.write_bytes(b"output")
        service.write_working_manifest(out, sources)
        self.assertEqual(service.find_matching_working_video(project, sources), out)
        self.assertIsNone(service.find_matching_working_video(project, list(reversed(sources))))
        self.assertIsNone(service.find_matching_working_video(project, sources[:1]))
        sources[0].write_bytes(b"changed")
        self.assertIsNone(service.find_matching_working_video(project, sources))
        service.write_working_manifest(out, sources)
        out.write_bytes(b"incomplete")
        self.assertIsNone(service.find_matching_working_video(project, sources))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg erforderlich")
    def test_cancel_running_cut_preserves_output(self):
        target = self.root / "clip.mp4"
        target.write_bytes(b"previous clip")
        cancel = Event()

        def cancel_process(proc):
            if proc:
                cancel.set()

        with self.assertRaises(RenderCancelledError):
            CutService()._run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=duration=30",
                               str(target)], "Schnitt", cancel_process, cancel, output_path=target)
        self.assertEqual(target.read_bytes(), b"previous clip")

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg erforderlich")
    def test_many_intervals_replace_samples_and_preserve_stereo(self):
        rate = 48000
        source = self.root / "stereo.wav"
        frames = array("h", [8192, -4096]) * rate
        with wave.open(str(source), "wb") as wav:
            wav.setparams((2, 2, rate, 0, "NONE", ""))
            wav.writeframes(frames.tobytes())

        intervals = [(0.101, 0.170, 0.069), (0.15, 0.2, 0.05)]
        intervals.extend((t, t + 0.1, 0.1) for t in range(2, 1502))
        graph = build_bleep_audio_filter(intervals, 1000, 0.7)
        self.assertGreater(len(graph), 32767)
        output = self.root / "ergebnis.wav"
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-filter_complex", graph,
               "-map", "[aout]", "-c:a", "pcm_s16le", str(output)]
        run_render_command(cmd, self.root, 1.0, lambda _: None, Event(), lambda _: None)
        with wave.open(str(output), "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getnframes()), (2, rate, rate))
            result = array("h", wav.readframes(rate))
        for frame in range(rate):
            if 0.101 <= frame / rate <= 0.2:
                expected = 32768 * 0.125 * 0.7 * math.sin(2 * math.pi * 1000 * frame / rate)
                for channel in (0, 1):
                    self.assertAlmostEqual(result[2 * frame + channel], expected, delta=1)
            else:
                self.assertEqual(result[2 * frame:2 * frame + 2], frames[2 * frame:2 * frame + 2])


if __name__ == "__main__":
    unittest.main()
