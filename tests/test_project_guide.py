from types import SimpleNamespace
import json
import gc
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
from bleepling.gui.main_window import BleeplingApp
from bleepling.services.chapter_markers import suggested_starts
from bleepling.tabs.recording_tabs import seconds
from bleepling.services.project_service import ProjectService
from bleepling.services.recordings import Catalogue


def pump(app, condition):
    deadline = time.monotonic() + 12
    while not condition() and time.monotonic() < deadline:
        app.update()
        time.sleep(0.02)
    assert condition(), "GUI-Schritt wurde nicht innerhalb des Zeitlimits abgeschlossen"
    app.update()


def capture(page, name):
    images = os.environ.get("BLEEPLING_TEST_IMAGES", "")
    if images == "1" or name in images.split(","):
        from PIL import ImageGrab, ImageStat

        page.update()
        image = ImageGrab.grab(window=page.winfo_id()).convert("RGB")
        assert max(ImageStat.Stat(image).stddev) > 4
        # Den leeren Bereich zwischen Bedienelementen und Navigation ausblenden.
        top = (
            max(
                (
                    child.winfo_rooty() + child.winfo_height()
                    for child in page.body.winfo_children()
                    if child.winfo_ismapped()
                ),
                default=page.body.winfo_rooty(),
            )
            - page.winfo_rooty()
            + 10
        )
        bottom = page.footer.winfo_rooty() - page.winfo_rooty() - 8
        if 0 < top < bottom < image.height:
            from PIL import Image

            cropped = Image.new("RGB", (image.width, image.height - bottom + top))
            cropped.paste(image.crop((0, 0, image.width, top)), (0, 0))
            cropped.paste(image.crop((0, bottom, image.width, image.height)), (0, top))
            image = cropped
        image.save(ROOT / "docs" / "bilder" / (name + ".png"), optimize=True)


class GuideTests(unittest.TestCase):
    def test_cut_preview_keeps_all_four_corners_after_resize(self):
        from PIL import Image
        from unittest.mock import Mock
        from bleepling.tabs.cut_preview import CutPreview
        colors = ("red", "green", "blue", "yellow")
        for source_size in ((160, 90), (90, 160)):
            picture = Image.new("RGB", source_size)
            w, h = source_size
            for color, box in zip(colors, ((0,0,w//2,h//2),(w//2,0,w,h//2),
                                           (0,h//2,w//2,h),(w//2,h//2,w,h))):
                picture.paste(color,box)
            screen = Mock()
            preview = SimpleNamespace(has_video=True, picture=picture, screen=screen, fill=None)
            with patch("bleepling.tabs.cut_preview.ImageTk.PhotoImage", side_effect=lambda im,master:im):
                for width,height in ((960,270),(320,480),(640,360)):
                    screen.winfo_width.return_value = width
                    screen.winfo_height.return_value = height
                    CutPreview.paint(preview)
                    rendered = preview.photo
                    factor = min(width/w,height/h)
                    self.assertEqual(rendered.size,(round(w*factor),round(h*factor)))
                    for x,y in ((0,0),(1,0),(0,1),(1,1)):
                        self.assertEqual(rendered.getpixel((x*(rendered.width-1),y*(rendered.height-1))),
                                         picture.getpixel((x*(w-1),y*(h-1))))
                    screen.create_image.assert_called_with(width//2,height//2,image=rendered)

    def test_shared_chapter_marker_survives_restart_and_detaches_on_delete(self):
        from bleepling.services.chapter_markers import CutMarkers
        with tempfile.TemporaryDirectory() as folder:
            project = ProjectService().create_project(Path(folder), "Kapitel")
            cat = Catalogue(project)
            source = project.input_audio_dir / "Test.wav"
            shutil.copyfile(speech_sample(), source)
            key = cat.add(source)
            cat.change("INSERT OR IGNORE INTO recording(id) VALUES(?)", (key,))
            rec = cat.recording(key)
            rev = cat.revision(rec)
            store = CutMarkers(cat, key, rev)
            store.add([(1, "Übergang")], "Manuell")
            marker = store.pending()[0]["id"]
            cat.add_chapter(key, "Erstes Kapitel", 0, 1)
            cat.add_chapter(key, "Zweites Kapitel", 1, 2)
            # Das zweite Kapitel stammt aus der Zeit vor dem Speichern der Verknüpfungen.
            with cat.connection() as db:
                db.execute("DELETE FROM chapter_marker WHERE edge='start'")
                db.execute("DELETE FROM preference WHERE key='kapitelmarken-version'")
            store = CutMarkers(Catalogue(project), key, rev)
            store.move(marker, 1.1)
            with self.assertRaises(ValueError):
                store.move(marker, 2)
            self.assertEqual(store.pending()[0]["start"], 1.1)
            self.assertEqual([(c["start"], c["end"]) for c in cat.chapters(key)], [(0, 1.1), (1.1, 2)])
            store.discard(marker)
            store.add([(1.1, "Neue Marke")], "Manuell")
            store.move(store.pending()[0]["id"], 1.2)
            self.assertEqual([(c["start"], c["end"]) for c in cat.chapters(key)], [(0, 1.1), (1.1, 2)])

    def test_suggest_only_announced_transitions(self):
        words = []
        for start, sentence in [(5, "Kurze Begrüßung."), (70, "Es geht weiter wie bisher."),
                                (95, "Kommen wir nun zum nächsten Thema."),
                                (100, "Beginnen wir mit einem Beispiel."),
                                (300, "Ein weiterer Gedanke dazu."),
                                (360, "Weiter geht es mit den Anwendungen.")]:
            for offset, token in enumerate(sentence.split()):
                point = start + offset / 3
                words.append({"start": point, "end": point + 0.2, "text": token})
        self.assertEqual([p for p, _ in suggested_starts(words)], [95, 360])

    @unittest.skipUnless(
        os.name == "nt" and (ROOT / ".venv/Scripts/pythonw.exe").is_file(),
        "Windows-Fensterstarter erforderlich",
    )
    def test_windows_launcher_restores_project_without_console(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = ProjectService().create_project(root, "Startprobe")
            config = root / ".bleepling"
            config.mkdir()
            (config / "app_state.json").write_text(
                json.dumps({"last_project": str(project.root)}), encoding="utf8"
            )
            report = root / "report.json"
            # Die Beobachtungsfunktion über den temporären PYTHONPATH ausschließlich im Kindprozess einbinden.
            hook = """import os, sys
try:
    from run_short_project import private_desktop
    private_desktop()
    import json, ctypes, tkinter
    from pathlib import Path
    original = tkinter.Misc.mainloop
    def observe(self,*args):
        def done():
            Path(os.environ["BLEEPLING_TEST_REPORT"]).write_text(json.dumps([self.project.name if self.project else None,bool(ctypes.windll.kernel32.GetConsoleWindow()),self.notebook.select()==str(self.step_tabs[self.guide.step])]))
            self.destroy()
        self.after(300,done)
        return original(self,*args)
    tkinter.Misc.mainloop=observe
except BaseException:
    os._exit(2)
"""
            (root / "sitecustomize.py").write_text(hook, encoding="utf8")
            env = dict(
                os.environ,
                USERPROFILE=str(root),
                PYTHONPATH=os.pathsep.join((str(root), str(ROOT / "tests"))),
                BLEEPLING_TEST_REPORT=str(report),
            )
            subprocess.run(
                ["wscript.exe", "//B", "//Nologo", str(ROOT / "start_bleepling.vbs")],
                env=env,
                timeout=8,
                check=True,
            )
            deadline = time.monotonic() + 10
            while not report.is_file() and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertTrue(report.is_file(), "Kein Startsignal von pythonw.")
            self.assertEqual(json.loads(report.read_text()), ["Startprobe", False, True])

    def test_save_resume_and_follow_six_steps(self):
        # Widgets früherer GUI-Tests in dem Tk-Thread freigeben, dem sie gehören.
        gc.collect()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = ProjectService().create_project(root, "Beispielprojekt")
            cat = Catalogue(project)
            video = project.input_video_dir / "Tag 1 Nachmittag.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=320x180:duration=3",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=duration=3",
                    "-threads",
                    "1",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(video),
                ],
                check=True,
                timeout=10,
            )
            key = cat.add(video)
            external = project.input_audio_dir / "Mikrofon.wav"
            shutil.copyfile(speech_sample(), external)
            mic = cat.add(external)
            state = root / "ui.json"
            state.write_text(json.dumps(dict(last_project=str(project.root))), encoding="utf8")
            from bleepling.tabs.cut_preview import CutPreview
            from bleepling.tabs.film_preview import FilmPlayer, FilmPreview
            previews = []

            def preview(*args, **kwargs):
                widget = CutPreview(*args, **kwargs)
                previews.append(widget)
                return widget

            def film_player(*args, **kwargs):
                widget = FilmPlayer(*args, **kwargs)
                previews.append(widget)
                return widget

            with patch.object(BleeplingApp, "_state_file", return_value=state), patch(
                "bleepling.tabs.project_guide.CutPreview", side_effect=preview
            ), patch("bleepling.tabs.film_preview.FilmPlayer", side_effect=film_player), patch(
                "bleepling.tabs.project_guide.ChapterEndDialog",
                side_effect=lambda parent, point, choices, default: SimpleNamespace(result=(choices[default], choices[default]["title"])),
            ):
                app = BleeplingApp()
                try:
                    pump(app, lambda: app.project is not None)
                    g = app.guide
                    self.assertEqual(app.notebook.select(), str(app.step_tabs[0]))
                    self.assertEqual(g.step, 0)
                    for width, height in ((1440, 960), (1600, 900)):
                        app.geometry(f"{width}x{height}")
                        app.update()
                        screen = previews[-1].screen
                        self.assertTrue(screen.winfo_ismapped())
                        self.assertGreaterEqual(screen.winfo_height(), 440)
                        self.assertLessEqual(screen.winfo_rooty() + screen.winfo_height() + 75,
                                             g.winfo_rooty() + g.winfo_height())
                    frame = app.workspace
                    for widget in (frame, g.location):
                        for sequence, delta in (("<MouseWheel>", -120), ("<MouseWheel>", 120),
                                                ("<Shift-MouseWheel>", -120)):
                            origin = (frame.canvasx(0), frame.canvasy(0))
                            widget.event_generate(sequence, delta=delta)
                            app.update()
                            self.assertEqual((frame.canvasx(0), frame.canvasy(0)), origin)
                    self.assertIs(app._find_scroll_target(g.record_list), g.record_list)
                    capture(g, "ablauf-start")
                    app.notebook.select(app.step_tabs[4])
                    pump(app, lambda: g.step == 4)
                    app.notebook.select(app.overview)
                    pump(app, lambda: app.previous_tab is app.overview)
                    app.notebook.select(app.step_tabs[1])
                    pump(app, lambda: g.step == 1)
                    self.assertEqual(g.sound.mode.get(), "original")
                    g.sound.mode.set("separate")
                    g.sound.tracks[0].set(next(name for name, i in g.sound.choices.items() if i == mic))
                    g.sound.shifts[0].set("0,25")
                    import vlc
                    timeline = g.sound.timeline
                    timeline.vlc = vlc
                    timeline.instance = vlc.Instance("--aout=dummy", "--quiet")
                    timeline.play_button.invoke()
                    pump(app, lambda: timeline.playing and timeline.current() > 0.12)
                    self.assertEqual(timeline.audio, cat.path(mic))
                    self.assertEqual(timeline.offset, 0.25)
                    x = timeline.marker_x(1.5)
                    timeline.slider.event_generate("<ButtonPress-1>", x=x, y=5)
                    timeline.slider.event_generate("<ButtonRelease-1>", x=x, y=5)
                    pump(app, lambda: timeline.playing and timeline.current() > 1.6)
                    timeline.pause_button.invoke()
                    self.assertFalse(timeline.playing)
                    self.assertTrue(app.save_project())
                    self.assertEqual(cat.recording(key)["speech"], mic)
                    self.assertEqual(cat.recording(key)["speech_offset"], 0.25)
                    self.assertIsNone(cat.recording(key)["output"])
                    g.sound.mode.set("original")
                    g.sound.draw()
                    g.day.set("Tag 1")
                    self.assertTrue(app.save_project())
                    capture(g, "ablauf-ton")
                    self.assertFalse(app.pending_editors())
                    g.day.set("Tag 1 Entwurf")
                    with patch("tkinter.messagebox.askyesnocancel", return_value=None):
                        app.close_workspace()
                        self.assertTrue(app.winfo_exists())
                    g.day.set("Tag 1 · Nachmittag")
                    with patch("tkinter.messagebox.askyesnocancel", return_value=True):
                        app.close_workspace()
                    app = None
                    app = BleeplingApp()
                    pump(app, lambda: app.project is not None)
                    g = app.guide
                    self.assertEqual(g.step, 1)
                    self.assertEqual(g.day.get(), "Tag 1 · Nachmittag")
                    g.go(2)
                    self.assertEqual(cat.recording(key)["day"], "Tag 1 · Nachmittag")

                    def recognize(_wav, target, _settings):
                        target.write_text(
                            json.dumps(
                                {
                                    "segments": [
                                        {
                                            "words": [
                                                {"start": 0.05, "end": 0.28, "word": "Frau"},
                                                {"start": 0.29, "end": 0.49, "word": "Weber"},
                                                {"start": 0.5, "end": 1, "word": "Beispiel"},
                                                {"start": 1.1, "end": 1.45, "word": "danke."},
                                                {"start": 1.5, "end": 1.7, "word": "Frau"},
                                                {"start": 1.71, "end": 2.1, "word": "Weber"},
                                                {"start": 2.11, "end": 2.7, "word": "antwortet."},
                                            ]
                                        }
                                    ]
                                }
                            ),
                            encoding="utf8",
                        )

                    with patch.object(app.workflow, "recognize", side_effect=recognize):
                        g.speech_action()
                        pump(app, lambda: not app.queue_running)
                    g.poll()
                    viewer = next(w for w in g.speech_content.winfo_children() if w.winfo_class() == "Text")
                    self.assertIn("antwortet.", viewer.get("1.0", "end"))
                    self.assertEqual(str(viewer.cget("state")), "disabled")
                    g.speech_action()
                    self.assertEqual(g.step, 3)
                    page = g.review_page
                    if page.groups:
                        page.focus_row(next(iter(page.groups.values()))[0])
                    if os.environ.get("BLEEPLING_TEST_IMAGES"):
                        app.state("normal")
                        app.geometry("1050x680")
                        capture(g, "ablauf-namen")
                    page.query.set("Beispiel")
                    page.search()
                    page.tree.selection_set(page.tree.get_children()[0])
                    page.select()
                    page.decide("Bleep")
                    page.show_marks()
                    if page.items:
                        page.tree.selection_set(page.tree.get_children())
                        with patch("tkinter.messagebox.askokcancel", return_value=True):
                            page.decide("Erlaubt")
                    self.assertFalse(page.items)
                    g.go(4)
                    a, b, title = g.cut_vars
                    player = g.cut_player
                    pump(app, lambda: player.photo is not None)
                    pane = g.cut_transcript
                    player.seek(0.25)
                    next(w for w in player.transport.winfo_children()
                         if w.cget("text") == "Schnittmarke setzen").invoke()
                    pump(app, lambda: bool(pane.list.curselection()))
                    self.assertAlmostEqual(pane.selected()["start"], 0.24, places=3)
                    pane.discard()
                    pane.master.select(pane)
                    app.update()
                    self.assertIn("[Bleep]", [w["text"] for w in pane.words])
                    word_box = pane.text.bbox(pane.text.tag_ranges("w1")[0])
                    first_word = pane.text.bbox(pane.text.tag_ranges("w0")[0])
                    pane.text.event_generate("<Button-1>", x=first_word[0]+1, y=first_word[1]+1)
                    pane.text.event_generate("<Shift-Button-1>", x=word_box[0]+1, y=word_box[1]+1)
                    self.assertEqual(pane.selection_anchor, 0)
                    with patch.object(player, "play") as heard:
                        pane.bleep_button.invoke()
                        app.update()
                        dialog = pane.grab_current()
                        dialog.focus_force()
                        dialog.event_generate("<Return>")
                        app.update()
                        heard.assert_called_once_with(0, pane.words[1]["end"]+1)
                    self.assertEqual([w["text"] for w in pane.words[:2]], ["[Bleep]", "[Bleep]"])
                    word_box = pane.text.bbox(pane.text.tag_ranges("w1")[0])
                    pane.text.event_generate("<Button-1>", x=word_box[0]+1, y=word_box[1]+1)
                    self.assertEqual(pane.word, 1)
                    self.assertAlmostEqual(player.current(), pane.starts[1])
                    pane.mark_word()
                    original = pane.selected()
                    pane.mark_position(pane.starts[1] + 0.020)
                    pane.mark_word()
                    self.assertEqual(len(pane.markers), 1)
                    self.assertEqual((pane.selected()["id"], pane.selected()["start"]),
                                     (original["id"], original["start"]))
                    pane.show(3)
                    pane.zoom_button.invoke()
                    app.update()
                    self.assertFalse(player.winfo_ismapped())
                    with patch("tkinter.simpledialog.askstring", return_value="Danke!"):
                        pane.correct_word()
                    self.assertEqual(pane.words[3]["text"], "Danke!")
                    pane.zoom_button.invoke()
                    app.update()
                    self.assertTrue(player.winfo_ismapped())
                    pane.mark_word()
                    self.assertEqual(len(player.marker_strip.find_withtag("cut")), 2)
                    x = player.marker_x(pane.starts[1])
                    player.marker_strip.event_generate("<Motion>", x=x, y=5)
                    app.update_idletasks()
                    self.assertTrue(player.marker_hint.winfo_ismapped())
                    self.assertIn(pane.markers[0]["title"], player.marker_hint.cget("text"))
                    player.marker_strip.event_generate("<Button-1>", x=x, y=5)
                    self.assertEqual(pane.selected()["start"], pane.starts[1])
                    self.assertAlmostEqual(player.current(), pane.starts[1])
                    with patch.object(player, "play") as sample:
                        pane.nudge(0.05)
                        shifted = round(pane.starts[1] + 0.05, 3)
                        sample.assert_called_with(shifted, player.duration)
                        pump(app, lambda: player.future is None and player.pending_frame is None)
                        self.assertAlmostEqual(player.current(), shifted)
                        pane.nudge(-0.05)
                    x, y = player.marker_x(pane.starts[3]), 6
                    player.slider.event_generate("<ButtonPress-1>", x=x, y=y)
                    player.slider.event_generate("<ButtonRelease-1>", x=x, y=y)
                    self.assertEqual(pane.selected()["start"], pane.starts[3])
                    pane.jump_marker(-1)
                    self.assertEqual(pane.selected()["start"], pane.starts[1])
                    pane.selection_actions[0].invoke()
                    pane.name.set("Einstieg")
                    pane.name_save.invoke()
                    self.assertEqual(pane.selected()["title"], "Einstieg")
                    self.assertIn("Einstieg", pane.text.get("1.0", "end"))
                    with patch("tkinter.simpledialog.askstring", return_value="Einstieg"):
                        pane.selection_actions[1].invoke()
                    self.assertFalse(cat.chapters(key))
                    pane.jump_marker(1)
                    pane.selection_actions[2].invoke()
                    self.assertIn("Anfang – Einstieg", pane.list.get(0))
                    self.assertIn("Ende – Einstieg", pane.list.get(1))
                    self.assertEqual((seconds(a.get()), seconds(b.get()), title.get()),
                                     (pane.starts[1], pane.starts[3], "Einstieg"))
                    with patch.object(player, "play") as sample:
                        next(w for w in pane.selection_actions if w.cget("text") == "Bis Marke hören").invoke()
                        sample.assert_called_with(0, pane.starts[3])
                        for delta in (0.05, 0.1, -0.1, -0.05):
                            pane.nudge(delta)
                            point = pane.selected()["start"]
                            sample.assert_called_with(max(0, point - 4), point)
                            self.assertAlmostEqual(seconds(b.get()), point)
                    pane.master.select(pane)
                    pane.list.selection_clear(0, "end")
                    pane.list.selection_set(0)
                    pane.select()
                    with patch.object(player, "play") as play:
                        pane.listen()
                        play.assert_called_once_with(0, player.duration)
                    pane.chapter()
                    self.assertAlmostEqual(seconds(a.get()), pane.starts[1])
                    self.assertAlmostEqual(seconds(b.get()), pane.starts[3])
                    self.assertEqual(cat.chapters(key)[0]["title"], "Einstieg")
                    self.assertEqual(len(player.slider.find_withtag("chapter")), 1)
                    pane.master.select(pane)
                    player.seek(0.12)
                    pane.move()
                    self.assertEqual(pane.store.pending()[0]["start"], 0.12)
                    pane.discard()
                    self.assertEqual(len(pane.store.pending()), 1)
                    pane.reload(pane.starts[3])
                    capture(g, "ablauf-transkriptmarken")
                    pane.discard()
                    verified = [(pane.starts[1], "Testvorschlag")]
                    self.assertEqual(pane.store.add(verified, "Automatisch"), 1)
                    self.assertEqual(pane.store.add(verified, "Automatisch"), 0)
                    pane.reload(pane.starts[1])
                    pane.discard()
                    self.assertEqual(pane.store.add(verified, "Automatisch"), 0)
                    pane.master.select(g.cut_save_button.master.master)
                    import vlc

                    player.vlc = vlc
                    player.instance = vlc.Instance("--aout=dummy", "--no-osd", "--quiet", "--avcodec-hw=none")
                    player.play(0.2, 1.65)
                    pump(
                        app,
                        lambda: player.playing and player.current() > 0.35 and player.surface.sequence > 2,
                    )
                    pump(app, lambda: not player.playing)
                    self.assertAlmostEqual(player.position, 1.65, places=2)
                    player.audio, player.offset = external, -0.15
                    player.play(0, 1.8)
                    pump(
                        app,
                        lambda: player.playing and player.current() > 0.22 and player.surface.sequence > 2,
                    )
                    def slider_event(sequence, second):
                        x, y = player.marker_x(second), 6
                        player.slider.event_generate(sequence, x=x, y=y)

                    slider_event("<ButtonPress-1>", 0.4)
                    slider_event("<B1-Motion>", 0.8)
                    self.assertIsNone(player.stream)
                    slider_event("<ButtonRelease-1>", 0.9)
                    self.assertTrue(player.playing)
                    self.assertAlmostEqual(player.start, 0.9, delta=0.02)
                    self.assertEqual(player.limit, 1.8)
                    pump(app, lambda: player.playing and player.current() > 1.02)
                    player.pause_button.invoke()
                    self.assertFalse(player.playing)
                    self.assertIsNone(player.stream)
                    slider_event("<ButtonPress-1>", 0.5)
                    slider_event("<ButtonRelease-1>", 0.5)
                    self.assertFalse(player.playing)
                    self.assertAlmostEqual(player.position, 0.5, delta=0.02)
                    player.play_button.invoke()
                    self.assertTrue(player.playing)
                    slider_event("<ButtonPress-1>", 1.0)
                    slider_event("<ButtonRelease-1>", player.duration)
                    self.assertFalse(player.playing)
                    self.assertEqual(player.position, player.duration)
                    player.audio, player.offset = video, 0
                    player.jump(10)
                    self.assertEqual(player.position, player.duration)
                    player.jump(-5)
                    self.assertEqual(player.position, 0)
                    player.paint()
                    w, h = player.screen.winfo_width(), player.screen.winfo_height()
                    scale = min(w / player.picture.width, h / player.picture.height)
                    self.assertEqual((player.photo.width(), player.photo.height()),
                                     (round(player.picture.width * scale), round(player.picture.height * scale)))
                    player.seek(0.25)
                    player.mark(0)
                    pump(app, lambda: a.get() == "00:00:00.240")
                    player.step_frame(1)
                    pump(app, lambda: player.position > 0.25)
                    player.mark(1)
                    self.assertGreater(seconds(b.get()), 0.25)
                    a.set("0.25")
                    b.set("2")
                    title.set("Übung")
                    self.assertTrue(app.pending_editors())
                    player.seek(0.25)
                    pump(app, lambda: player.position == 0.24)
                    capture(g, "ablauf-schnitt")
                    self.assertTrue(app.save_project())
                    title.set("Geändert")
                    self.assertTrue(app.pending_editors())
                    title.set("Übung")
                    self.assertFalse(app.pending_editors())
                    pane = g.cut_transcript
                    pane.store.add([(0.23, "Vorherige Marke"), (0.25, "Kapitelbeginn"), (2, "Kapitelende")], "Manuell")
                    with patch("tkinter.messagebox.askyesnocancel") as question:
                        app.close_workspace()
                        question.assert_not_called()
                    app = None
                    app = BleeplingApp()
                    pump(app, lambda: app.project is not None)
                    g = app.guide
                    self.assertEqual(g.step, 4)
                    self.assertEqual([v.get() for v in g.cut_vars], ["0.25", "2", "Übung"])
                    pane = g.cut_transcript
                    self.assertEqual(pane.master.select(), str(pane))
                    self.assertEqual(pane.selected()["start"], 0.25)
                    pump(app, lambda: g.cut_player.marker_strip.winfo_ismapped())
                    items = g.cut_player.marker_strip.find_withtag("cut")
                    self.assertEqual(len(items), 3)
                    self.assertGreater(g.cut_player.marker_strip.coords(items[-1])[0],
                                       g.cut_player.marker_strip.coords(items[0])[0])
                    for button, point in ((1, 0.23), (3, 2), (0, 0.23), (2, 0.25)):
                        pane.navigation[button].invoke()
                        self.assertEqual(pane.selected()["start"], point)
                        self.assertEqual(g.cut_player.current(), point)
                    g.cut_save_button.invoke()
                    self.assertEqual(len(cat.chapters(key)), 1)
                    chapter_id = cat.chapters(key)[0]["id"]
                    self.assertEqual(g.editing_chapter, chapter_id)
                    cat.add_chapter(key, "Übung", 0.25, 3, chapter_id)
                    cat.remember(f"schnittentwurf:{key}", json.dumps(["00:00:03.000"] * 2 + ["", None]))
                    g.draw()
                    self.assertEqual(g.editing_chapter, chapter_id)
                    self.assertEqual(seconds(g.cut_vars[0].get()), 0.25)
                    g.cut_transcript.mark_position(2)
                    g.cut_transcript.selection_actions[2].invoke()
                    g.cut_save_button.invoke()
                    self.assertEqual([(c["id"], c["end"]) for c in cat.chapters(key)], [(chapter_id, 2)])
                    chapter_list = g.cut_chapter_list
                    chapter_list.selection_set(0)
                    chapter_list.focus_force()
                    app.update()
                    chapter_list.event_generate("<Return>")
                    app.update()
                    self.assertEqual(g.editing_chapter, chapter_id)
                    g.cut_vars[0].set("0.32")
                    g.cut_save_button.invoke()
                    self.assertEqual([(c["id"], c["start"]) for c in cat.chapters(key)], [(chapter_id, 0.32)])
                    self.assertFalse(cat.chapters(key)[0]["is_film"])
                    for enabled in (True, False, True):
                        g.film_role_button.invoke()
                        self.assertEqual(cat.chapters(key)[0]["is_film"], enabled)
                    previous = cat.chapters(key)[0]
                    pane = g.cut_transcript
                    pane.store.add([(2.1, "Schnittmarke")], "Manuell")
                    pane.reload(2.1)
                    with patch("tkinter.simpledialog.askstring", return_value="Antwort"):
                        pane.selection_actions[1].invoke()
                    self.assertIsNone(g.editing_chapter)
                    self.assertEqual(g.cut_save_button.cget("text"), "Neues Kapitel speichern")
                    self.assertEqual(g.cut_vars[2].get(), "Antwort")
                    pane.mark_position(2.9)
                    pane.selection_actions[2].invoke()
                    self.assertEqual(cat.chapters(key)[0], previous)
                    self.assertEqual(len(cat.chapters(key)), 2)
                    pane = g.cut_transcript
                    chapter_list = g.cut_chapter_list
                    chapter_list.selection_clear(0, "end")
                    chapter_list.selection_set(0)
                    chapter_list.focus_force()
                    app.update()
                    chapter_list.event_generate("<Return>")
                    self.assertEqual(g.editing_chapter, chapter_id)
                    chapter_list.selection_clear(0, "end")
                    chapter_list.selection_set(1)
                    pane.store.add([(2.98, "Späterer Schluss")], "Manuell")
                    pane.reload(2.98)
                    pane.selection_actions[2].invoke()
                    first, second = cat.chapters(key)
                    self.assertEqual(first, previous)
                    self.assertEqual(second["end"], 2.98)
                    self.assertEqual(g.editing_chapter, second["id"])
                    self.assertEqual(g.cut_player.slider.coords(g.cut_player.slider.find_withtag("chapter")[1])[2],
                                     g.cut_player.marker_x(2.98))
                    labels = {m["start"]: m["label"] for m in pane.markers}
                    self.assertNotIn("Ende – Antwort", labels[2.9])
                    self.assertIn("Ende – Antwort", labels[2.98])
                    pane.mark_position(2.45)
                    with patch("tkinter.messagebox.askokcancel", return_value=True):
                        pane.replace_start.invoke()
                    first, second = cat.chapters(key)
                    self.assertEqual(first, previous)
                    self.assertEqual((second["start"], second["end"]), (2.45, 2.98))
                    labels = {m["start"]: m["label"] for m in pane.markers}
                    self.assertNotIn("Anfang – Antwort", labels[2.1])
                    self.assertIn("Anfang – Antwort", labels[2.45])
                    pane.reload(2.1)
                    with patch("tkinter.messagebox.askokcancel", return_value=True):
                        pane.replace_start.invoke()
                    pane.reload(2.45)
                    pane.name.set("Zwischenthema")
                    pane.name_save.invoke()
                    self.assertEqual(pane.selected()["label"], "Zwischenthema")
                    self.assertIn("Zwischenthema", pane.text.get("1.0", "end"))
                    pane.reload(2.9)
                    pane.selection_actions[2].invoke()
                    cat.set_chapter_film(key, g.editing_chapter, True)
                    cat.add_chapter(key, "Reserve", 2.9, 3)
                    cat.add_chapter(key, "Unterthema", 0.5, 1, is_film=False)
                    g.draw()
                    app.update()
                    track = g.cut_player.slider
                    pieces = track.find_withtag("chapter")
                    self.assertEqual(len(pieces), 4)
                    self.assertNotEqual(track.itemcget(pieces[0], "fill"), track.itemcget(pieces[1], "fill"))
                    self.assertGreater(track.coords(pieces[1])[1], track.coords(pieces[0])[1])
                    self.assertEqual(track.coords(pieces[0])[0], g.cut_player.marker_x(0.32))
                    capture(g, "ablauf-kapitelzeitachse")
                    g.go(5)
                    app.update()
                    x, y, _, height = g.chapter_picker.bbox(1)
                    for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                        g.chapter_picker.event_generate(event, x=x+1, y=y+height//2)
                    app.update()
                    preview = next(w for w in g.chapter_picker.master.master.winfo_children()
                                   if isinstance(w, FilmPreview))
                    self.assertEqual(preview.chapter_id, second["id"])
                    inline = preview.player
                    selected_chapter = next(c for c in cat.chapters(key) if c["id"] == preview.chapter_id)
                    self.assertAlmostEqual(inline.position, selected_chapter["start"])
                    inline.seek(2.6)
                    preview.open_button.invoke()
                    app.update()
                    self.assertIsNone(app.grab_current())
                    window = inline.preview_window
                    self.assertFalse(window.transient())
                    large = next(w for w in window.winfo_children() if isinstance(w, FilmPlayer))
                    self.assertAlmostEqual(large.position, 2.6)
                    large.vlc = vlc
                    large.instance = vlc.Instance("--aout=dummy", "--quiet", "--avcodec-hw=none")
                    large.play_from_cursor()
                    self.assertTrue(large.playing)
                    pump(app, lambda: not large.playing)
                    self.assertAlmostEqual(large.position, large.spans[-1][1])
                    large.seek(2.7)
                    next(w for w in window.winfo_children() if w.winfo_class() == "TButton").invoke()
                    self.assertAlmostEqual(inline.position, 2.7)
                    preview.open_button.invoke()
                    window = inline.preview_window
                    for index in (0, 1):
                        x, y, _, height = g.chapter_picker.bbox(index)
                        for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                            g.chapter_picker.event_generate(event, x=x+1, y=y+height//2, time=10000+index*1000)
                        app.update()
                        self.assertEqual(preview.chapter_id, g.chapter_ids[index])
                        self.assertTrue(window.winfo_exists())
                    window.tk.call(window.protocol("WM_DELETE_WINDOW"))
                    self.assertAlmostEqual(preview.player.position, selected_chapter["start"])
                    rename = next(w for w in g.chapter_picker.master.winfo_children()
                                  if w.winfo_class() == "TButton" and w.cget("text") == "Film umbenennen …")
                    with patch("tkinter.simpledialog.askstring", return_value="Nachfragen"):
                        rename.invoke()
                    self.assertIn("Nachfragen", g.chapter_picker.get(1))
                    self.assertEqual(g.chapter_picker.curselection(), (1,))
                    renamed = [edge for edge in pane.store.chapter_edges() if edge["chapter"] == second["id"]]
                    self.assertEqual({(edge["edge"], edge["title"]) for edge in renamed},
                                     {("start", "Nachfragen"), ("end", "Nachfragen")})
                    self.assertEqual(json.loads(cat.pref(f"schnittentwurf:{key}"))[2], "Nachfragen")
                    g.chapter_picker.selection_set(0)
                    g.chapter_picker.selection_clear(2, 2)
                    capture(g, "ablauf-kapitelausgabe")
                    g.export("Kapitel")
                    pump(app, lambda: not app.queue_running)
                    g.poll()
                    self.assertIsNotNone(g.finished_job)
                    self.assertTrue((project.output_video_dir / "1-Tag 1 Nachmittag-1-Übung.mp4").exists())
                    texts = sorted(project.output_video_dir.glob("*.txt"))
                    self.assertEqual(len(texts), 2)
                    first, second = (f.read_text(encoding="utf8") for f in texts)
                    self.assertIn("[Bleep]", first)
                    self.assertIn("Danke!", first)
                    self.assertNotIn("Beispiel", first)
                    self.assertNotIn("antwortet", first)
                    self.assertIn("antwortet", second)
                    self.assertIn("[00:00:00.010]", second)
                    self.assertTrue(all(f.with_suffix(".mp4").is_file() for f in texts))
                    g.medium.set("Audio")
                    with (
                        patch("tkinter.messagebox.askyesnocancel", return_value=True),
                        patch.object(app, "save_project", return_value=False),
                    ):
                        app.close_workspace()
                        self.assertTrue(app.winfo_exists())
                    with (
                        patch("tkinter.messagebox.askyesnocancel", return_value=False),
                        patch.object(app, "save_project") as saving,
                    ):
                        app.close_workspace()
                        saving.assert_not_called()
                    app = None
                finally:
                    if app is not None:
                        app.destroy()
                    for widget in previews:
                        widget.executor.shutdown(wait=True, cancel_futures=True)
                    gc.collect()
