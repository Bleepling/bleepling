"""Embedded source preview and frame selection on the original recording timeline."""

import ctypes
from collections import deque
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from tkinter import ttk

import av
from PIL import Image, ImageOps, ImageTk

from bleepling.services.cut_stream import CutStream

from bleepling.services.time_service import format_time_point as clock


def read_frame(path, point, direction=0, size=(1280, 720)):
    """Return the displayed frame, or its neighbour, using presentation timestamps."""
    with av.open(str(path), timeout=5) as media:
        stream = media.streams.video[0]
        origin = stream.start_time or 0
        unit = float(stream.time_base)
        # Knapp vor die Cursorposition springen, damit auch an Schlüsselbildern das vorherige Bild gefunden wird.
        target = max(0.0, point - (0.5 if direction < 0 else 0))
        media.seek(origin + int(target / unit), stream=stream)
        chosen = None
        for frame in media.decode(stream):
            if frame.pts is None:
                continue
            when = (frame.pts - origin) * unit
            if direction > 0 and when > point + 0.0001:
                chosen = (when, frame)
                break
            if direction <= 0 and (when >= point - 0.0001 if direction < 0 else when > point + 0.0001):
                if chosen is None:
                    chosen = (when, frame)
                break
            chosen = (when, frame)
        if chosen is None:
            # Manche Demuxer springen bei einer Suche am Dateiende bereits hinter das letzte Paket.
            if point > 0 and direction >= 0:
                return read_frame(path, point, -1, size)
            raise ValueError("An dieser Position konnte kein Videobild gelesen werden.")
        when, frame = chosen
        sar = stream.sample_aspect_ratio
        ratio = frame.width * (float(sar) if sar else 1.0) / frame.height
        w = max(1, min(size[0], round(size[1] * ratio)))
        image = frame.reformat(width=w, height=max(1, round(w / ratio)), format="rgb24").to_image()
        rotation = getattr(frame, "rotation", 0)
        if rotation:
            image = image.rotate(rotation, expand=True)
        return max(0, when), image


class VideoSurface:
    """VLC presents frames on its playback clock. Only Tk's thread touches the canvas."""

    def __init__(self, vlc, player, size):
        self.size = size
        width, height = size
        stride = (width * 4 + 31) // 32 * 32
        self.stride = stride
        length = stride * height
        # VLC nutzt für die Ausgabe im gepackten Pixelformat einen einzelnen, ausgerichteten Bildpuffer.
        # Bis zur Anzeige nur eine begrenzte Anzahl fertig dekodierter Bilder vorhalten.
        self.buffer = ctypes.create_string_buffer(length + 31)
        address = (ctypes.addressof(self.buffer) + 31) & ~31
        frames = {}
        self.latest = deque(maxlen=1)
        self.sequence = 0

        @vlc.CallbackDecorators.VideoLockCb
        def lock(_, planes):
            self.sequence += 1
            planes[0] = address
            return self.sequence

        @vlc.CallbackDecorators.VideoUnlockCb
        def unlock(_, picture, planes):
            frames[picture] = ctypes.string_at(address, length)
            if len(frames) > 12:
                frames.pop(next(iter(frames)))

        @vlc.CallbackDecorators.VideoDisplayCb
        def display(_, picture):
            pixels = frames.pop(picture, None)
            if pixels is not None:
                self.latest.append(pixels)

        self.callbacks = (lock, unlock, display)
        player.video_set_callbacks(lock, unlock, display, None)
        player.video_set_format("RV32", width, height, stride)

    def take_image(self):
        if self.latest:
            return Image.frombytes("RGB", self.size, self.latest.pop(), "raw", "BGRX", self.stride)


class CutPreview(ttk.Frame):
    embedded_screen_height = 440

    def __init__(
        self, master, source, audio, offset, audio_duration, duration, has_video, cursor, set_mark, load_marks,
        *, source_preview=False, output_size=None
    ):
        super().__init__(master)
        self.source, self.audio = source, audio
        self.offset, self.audio_duration = offset, audio_duration
        self.duration, self.has_video = duration, has_video
        self.preview_spans = None
        self.position = min(duration, max(0, cursor))
        self.set_mark = set_mark
        self.instance = self.player = self.stream = None
        self.load_marks = load_marks
        self.image_masks = []
        self.picture_time = None
        self.draft_rect = None
        self.picture = None
        self.fill = tk.BooleanVar(self, value=False) if source_preview and output_size is None else None
        self.playback_note = "Originalaufnahme" if source_preview else "Schnittvorschau mit bestätigten Bleeps."
        self.playing = False
        self.resume_after_scrub = False
        self.limit = duration
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Schnittbild")
        self.future = self.timer = None
        self.pending_frame = None
        self.pending_marks = set()
        self.generation = 0
        self.disposed = False
        self.photo = None
        self.surface = None
        self.output_ratio = output_size[0] / output_size[1] if output_size else None
        self.video_ratio = self.output_ratio or 16 / 9

        self.picture_area = self
        if self.output_ratio:
            self.picture_area = tk.Frame(self, width=320, height=max(1, round(320/self.output_ratio)),
                                         bg="#101419", borderwidth=0)
            self.picture_area.pack(fill="both", expand=True)
        self.screen = tk.Canvas(
            self.picture_area, height=246, width=480, bg="#101419", highlightthickness=0, takefocus=True
        )
        if self.output_ratio:
            self.screen.place(relx=0.5, rely=0.5, anchor="center")
            self.picture_area.bind("<Configure>", self.fit_output_screen)
        else:
            self.screen.pack(fill="both", expand=True)
        self.screen.bind("<Configure>", lambda _: self.paint())
        self.screen.bind("<Button-1>", lambda _: self.screen.focus_set())
        self.timeline_omissions = []
        self.timeline_chapters = []
        self.highlighted_chapter = None
        self.timeline_markers = []
        self.active_marker = None
        self.marker_strip = tk.Canvas(self, height=12, width=1, highlightthickness=0,
                                      background="#e9eef2")
        if not source_preview:
            self.marker_strip.pack(fill="x")
        self.marker_menu = tk.Menu(self, tearoff=False)
        self.marker_hint = ttk.Label(self, padding=5, relief="solid", justify="left")
        self.marker_strip.bind("<Motion>", self.hover_marker)
        self.marker_strip.bind("<Leave>", lambda _: self.marker_hint.place_forget())
        self.marker_strip.bind("<Button-1>", self.pick_marker)
        self.slider = tk.Canvas(self, height=15, width=1, takefocus=True, highlightthickness=1,
                                highlightbackground="#c4c9cd", highlightcolor="#176381", background="#d6dadd")
        self.slider.pack(fill="x")
        self.marker_layout_job = None
        self.slider.bind("<Configure>", self.schedule_marker_layout)
        self.slider.bind("<Expose>", self.schedule_marker_layout)
        self.marker_strip.bind("<Configure>", self.schedule_marker_layout)
        self.marker_strip.bind("<Map>", self.schedule_marker_layout)
        self.slider.bind("<ButtonPress-1>", self.slider_down)
        self.slider.bind("<B1-Motion>", self.slider_drag)
        self.slider.bind("<ButtonRelease-1>", self.slider_up)
        row = self.transport = ttk.Frame(self)
        row.pack(fill="x", pady=3)
        self.play_button = ttk.Button(row, text="Abspielen", command=self.play_from_cursor)
        self.play_button.pack(side="left")
        self.pause_button = ttk.Button(row, text="Anhalten", command=self.pause, state="disabled")
        self.pause_button.pack(side="left", padx=2)
        self.time_text = tk.StringVar(self)
        self.time_label = ttk.Label(row, textvariable=self.time_text)
        self.time_label.pack(side="right")
        jumps = ttk.Frame(self)
        if not source_preview:
            jumps.pack(fill="x")
        for delta in (-10, -5, 5, 10):
            ttk.Button(jumps, text=f"{delta:+d} s", width=5, command=lambda n=delta: self.jump(n)).pack(
                side="left", padx=2
            )
        if has_video and not source_preview:
            for delta, label in ((-1, "−1 Bild"), (1, "+1 Bild")):
                ttk.Button(jumps, text=label, command=lambda d=delta: self.step_frame(d)).pack(
                    side="left", padx=2
                )
        if has_video and self.fill is not None:
            ttk.Checkbutton(jumps, text="Bildfläche füllen", variable=self.fill, command=self.paint).pack(
                side="right"
            )
        self.message = tk.StringVar(self, value=self.playback_note)
        self.message_label = ttk.Label(self, textvariable=self.message, wraplength=750)
        self.message_label.pack(anchor="w")
        for widget in (self.screen, self.slider, self.play_button, self.pause_button):
            for seq, fn in (
                ("<space>", self.toggle),
                ("<Left>", lambda: self.step_frame(-1)),
                ("<Right>", lambda: self.step_frame(1)),
                ("<Shift-Left>", lambda: self.jump(-5)),
                ("<Shift-Right>", lambda: self.jump(5)),
                ("<Control-Left>", lambda: self.jump(-10)),
                ("<Control-Right>", lambda: self.jump(10)),
                ("i", lambda: self.mark(0)),
                ("o", lambda: self.mark(1)),
            ):
                if not source_preview or seq not in ("i", "o"):
                    widget.bind(seq, lambda _, action=fn: self.key(action))
        self.bind("<Unmap>", self.unmap)
        self.bind("<Destroy>", self.dispose)
        self.display_position(self.position)
        self.request_frame()
        self.timer = self.after(35, self.tick)

    def key(self, fn):
        fn()
        return "break"

    def mark(self, index):
        if self.has_video and not self.playing and (self.pending_frame or self.future):
            self.pending_marks.add(index)
        else:
            self.set_mark(index, clock(self.current()))

    def current(self):
        if self.playing and self.player:
            ms = self.player.get_time()
            if ms >= 0:
                now = monotonic()
                if ms != self.sample_time:
                    self.sample_time, self.sample_tick = ms, now
                elapsed = (
                    min(0.25, now - self.sample_tick)
                    if ms > 0 and self.player.get_state() == self.vlc.State.Playing
                    else 0
                )
                played = ms / 1000 + elapsed
                if self.preview_spans:
                    for left,right in self.preview_spans:
                        if played < right-left:
                            return left+played
                        played -= right-left
                    return self.limit
                return min(self.limit, self.start + played)
        return self.position

    def display_position(self, point):
        self.position = min(self.duration, max(0, point))
        self.draw_cursor()
        self.time_text.set(f"{clock(self.position)} / {clock(self.duration)}")

    def request_frame(self, direction=0):
        self.generation += 1
        self.pending_marks.clear()
        if self.has_video:
            self.pending_frame = (self.generation, self.position, direction)

    def fit_output_screen(self, event):
        width = max(1, min(event.width, round(event.height * self.output_ratio)))
        height = max(1, min(event.height, round(width / self.output_ratio)))
        self.screen.place_configure(width=width, height=height)

    def paint(self):
        self.screen.delete("all")
        w, h = self.screen.winfo_width(), self.screen.winfo_height()
        if self.has_video and self.picture is not None:
            size = (max(1, w), max(1, h))
            scale = Image.Resampling.BILINEAR
            if self.fill is not None and self.fill.get():
                image = ImageOps.fit(self.picture, size, method=scale)
            else:
                factor = min(size[0] / self.picture.width, size[1] / self.picture.height)
                fitted = (max(1, round(self.picture.width * factor)), max(1, round(self.picture.height * factor)))
                image = self.picture.resize(fitted, resample=scale)
            self.photo = ImageTk.PhotoImage(image, master=self)
            self.screen.create_image(w // 2, h // 2, image=self.photo)
            self.image_bounds = (w // 2 - image.width // 2, h // 2 - image.height // 2, image.width, image.height)
            if getattr(self, "image_masks", None) or getattr(self, "draft_rect", None):
                from bleepling.tabs.image_mask_controls import paint_masks
                paint_masks(self)
        else:
            self.screen.create_text(
                w // 2,
                h // 2,
                fill="white",
                text="Videobild wird geladen …" if self.has_video else "Audioaufnahme",
            )

    def tick(self):
        self.timer = None
        if self.future and self.future.done():
            generation, direction, future = self.frame_job
            self.future = None
            # Nach einem weiteren Sprung kann der Decoder noch ein Bild für die vorige Position liefern.
            if generation == self.generation and not self.playing:
                try:
                    when, image = future.result()
                    self.video_ratio = self.output_ratio or image.width / image.height
                    self.picture_time = when
                    self.picture = image
                    if generation != getattr(self, "exact_generation", None) and (direction or self.position < self.duration):
                        self.display_position(when)
                    for index in tuple(self.pending_marks):
                        self.set_mark(index, clock(self.position))
                    self.pending_marks.clear()
                    self.paint()
                except Exception as exc:
                    self.message.set(f"Videobild konnte nicht angezeigt werden. {exc}")
        if self.pending_frame and self.future is None and not self.playing:
            gen, point, direction = self.pending_frame
            self.pending_frame = None
            self.future = self.executor.submit(
                read_frame,
                self.source,
                point,
                direction,
                (max(1280, self.screen.winfo_width()), max(720, self.screen.winfo_height())),
            )
            self.frame_job = (gen, direction, self.future)
        if self.playing:
            if self.surface:
                image = self.surface.take_image()
                if image is not None:
                    self.picture_time = None  # Playback frames already include the encoded masks.
                    self.picture = image
                    self.paint()
            state = self.player.get_state()
            failed = self.stream.proc.poll() not in (0, None) or state == self.vlc.State.Error
            if state == self.vlc.State.Ended or failed:
                self.stop()
                if failed:
                    self.message.set(
                        "Die Vorschau mit Bleeps konnte nicht abgespielt werden. Bitte die Bild- und Tonquelle prüfen."
                    )
                else:
                    self.seek(self.limit)
            else:
                point = self.current()
                if point >= self.limit:
                    self.seek(self.limit)
                else:
                    self.display_position(point)
        self.timer = self.after(40, self.tick)

    def seek(self, point, exact=False):
        self.stop()
        self.display_position(point)
        self.request_frame()
        if exact:
            self.exact_generation = self.generation

    def step_frame(self, direction):
        self.stop()
        if self.has_video:
            self.request_frame(direction)
        else:
            self.seek(self.position + direction * 0.1)

    def pointer_time(self, event):
        lo = self.marker_x(0)
        hi = self.marker_x(self.duration)
        return self.duration * max(0, min(1, (event.x - lo) / max(1, hi - lo)))

    def schedule_marker_layout(self, _event):
        if self.marker_layout_job is None:
            self.marker_layout_job = self.after_idle(self.finish_marker_layout)

    def finish_marker_layout(self):
        self.marker_layout_job = None
        self.draw_markers()
        self.draw_chapters()

    def draw_chapters(self):
        self.slider.delete("chapter")
        palette = ("#60ad83", "#67a6d6", "#e7c665", "#b895cf", "#e89c75")
        lanes = []
        placements = []
        for chapter in self.timeline_chapters:
            lane = next((i for i, end in enumerate(lanes) if end <= chapter["start"]), len(lanes))
            if lane == len(lanes):
                lanes.append(chapter["end"])
            else:
                lanes[lane] = chapter["end"]
            placements.append((chapter, lane))
        for i, (chapter, lane) in enumerate(placements):
            h = max(1, self.slider.winfo_height()-2)
            x = self.marker_x(chapter["start"])
            if self.highlighted_chapter is None:
                color = palette[i % len(palette)]
            elif chapter["id"] == self.highlighted_chapter:
                color = palette[0]
            else:
                color = palette[1 + i % (len(palette) - 1)]
            self.slider.create_rectangle(x, 1 + h*lane/len(lanes),
                                         max(x+1, self.marker_x(chapter["end"])), 1 + h*(lane+1)/len(lanes),
                                         fill=color, outline="", tags="chapter")
        self.slider.delete("omission")
        for row in self.timeline_omissions:
            left = self.marker_x(row["start"])
            right = max(left+1, self.marker_x(row["end"]))
            top, bottom = 1, max(2, self.slider.winfo_height()-1)
            self.slider.create_rectangle(left, top, right, bottom, fill="#dae2e6", outline="", tags="omission")
            height = bottom - top
            for x in range(left-height, right, 5):
                x1, x2 = max(left, x), min(right, x+height)
                if x1 < x2:
                    self.slider.create_line(x1, bottom-(x1-x), x2, bottom-(x2-x),
                                            fill="#334953", tags=("omission", "hatch"))
        self.draw_cursor()

    def draw_cursor(self):
        x = self.marker_x(self.position)
        coords = (x-3, 1, x+3, max(2, self.slider.winfo_height()-2))
        if self.slider.find_withtag("cursor"):
            self.slider.coords("cursor", *coords)
            self.slider.tag_raise("cursor")
        else:
            self.slider.create_rectangle(*coords, fill="#293743", outline="white", tags="cursor")

    def draw_markers(self):
        self.marker_hint.place_forget()
        self.marker_strip.delete("all")
        for marker in self.timeline_markers:
            x = self.marker_x(marker["start"])
            chosen = marker["id"] == self.active_marker
            self.marker_strip.create_polygon(x-5, 1, x+5, 1, x, 12,
                                             fill="#bd5000" if chosen else "#176381",
                                             outline="#303840", tags=("cut",))

    def marker_x(self, point):
        width = self.slider.winfo_width()
        margin = min(5, width // 2)
        return round(margin + max(0, width-2*margin-1) * point / self.duration)

    def markers_at(self, x):
        return [m for m in self.timeline_markers if abs(self.marker_x(m["start"]) - x) <= 6]

    def hover_marker(self, event):
        hits = self.markers_at(event.x)
        if not hits:
            self.marker_hint.place_forget()
            return
        lines = [f"{clock(m['start'])}   {m.get('label', m['title'])}" for m in hits[:5]]
        if len(hits) > 5:
            lines.append(f"Weitere {len(hits)-5} Marken · Klick zur Auswahl")
        width = self.marker_strip.winfo_width()
        self.marker_hint.configure(text="\n".join(lines), wraplength=max(80, width-24))
        x = max(0, min(event.x, width-self.marker_hint.winfo_reqwidth()))
        self.marker_hint.place(x=x, y=self.marker_strip.winfo_y(), anchor="sw")
        self.marker_hint.lift()

    def pick_marker(self, event, resume=False):
        self.marker_hint.place_forget()
        hits = self.markers_at(event.x)
        if not hits:
            return False
        playing = resume or self.playing
        limit = self.limit

        def choose(marker):
            self.on_marker(marker["id"])
            if playing and marker["start"] < self.duration:
                self.play(marker["start"], limit if marker["start"] < limit else self.duration)

        if len(hits) == 1:
            choose(hits[0])
        else:
            self.marker_menu.delete(0, "end")
            for marker in hits:
                self.marker_menu.add_command(label=f"{clock(marker['start'])}   {marker.get('label', marker['title'])}",
                                             command=lambda m=marker: choose(m))
            self.marker_menu.tk_popup(event.x_root, event.y_root)
        return True

    def slider_down(self, event):
        self.press_x = event.x
        self.dragged = False
        self.slider.focus_set()
        resume = self.playing
        self.stop()
        self.resume_after_scrub = resume
        return self.slider_drag(event)

    def slider_drag(self, event):
        self.dragged |= abs(event.x - self.press_x) > 3
        self.display_position(self.pointer_time(event))
        self.request_frame()
        return "break"

    def slider_up(self, event):
        point = self.pointer_time(event)
        if not self.dragged and abs(event.x - self.press_x) <= 3 and self.pick_marker(event, self.resume_after_scrub):
            return "break"
        if self.resume_after_scrub and point < self.limit:
            self.play(point, self.limit)
        else:
            self.seek(point)
        return "break"

    def jump(self, seconds):
        point = max(0, min(self.duration, self.current() + seconds))
        if self.playing and point < self.limit:
            self.play(point, self.limit)
        else:
            self.seek(point)

    def toggle(self):
        if self.playing:
            self.pause()
        else:
            self.play_from_cursor()

    def play_from_cursor(self):
        self.play(0 if self.position >= self.duration else self.position, self.duration)

    def pause(self):
        self.stop()
        self.request_frame()

    def play(self, start, end, *, spans=None, preview_marks=None):
        self.stop()
        self.preview_spans = spans
        self.display_position(start)
        self.start, self.limit = start, end
        self.sample_time, self.sample_tick = None, monotonic()
        try:
            if self.instance is None:
                import vlc

                self.vlc = vlc
                self.instance = vlc.Instance("--no-video-title-show", "--no-osd", "--no-spu", "--quiet")
            self.screen.update_idletasks()
            size = None
            if self.has_video:
                height = min(1080, self.screen.winfo_height(), self.screen.winfo_width() / self.video_ratio)
                size = (max(2, 2 * round(height * self.video_ratio / 2)), max(2, 2 * round(height / 2)))
            self.stream = self.create_stream(start, end, size, spans, preview_marks)
            self.player = self.instance.media_player_new()
            media = self.stream.media(self.instance, self.vlc)
            try:
                self.player.set_media(media)
            finally:
                media.release()
            if size:
                self.surface = VideoSurface(self.vlc, self.player, size)
            if self.player.play() == -1:
                raise ValueError("Der Vorschaustrom konnte nicht geöffnet werden.")
            self.message.set(self.playback_note)
            self.playing = True
            self.generation += 1
            self.pending_frame = None
            self.play_button.state(["disabled"])
            self.pause_button.state(["!disabled"])
        except Exception as exc:
            self.stop()
            self.message.set(
                f"Wiedergabe konnte nicht starten. Bitte VLC in Einstellungen / Logs prüfen. {exc}"
            )

    def create_stream(self, start, end, size, spans, preview_marks=None):
        return CutStream(self.source, self.audio, self.offset, self.audio_duration, start, end,
                         size, self.load_marks() if preview_marks is None else preview_marks, spans=spans, masks=self.image_masks)

    def release_player(self):
        if self.stream:
            self.stream.interrupt()
        if self.player:
            self.player.stop()
            self.player.release()
            self.player = None
        if self.stream:
            self.stream.close()
            self.stream = None
        self.surface = None

    def stop(self):
        point = self.current()
        self.resume_after_scrub = False
        self.playing = False
        self.release_player()
        self.display_position(point)
        self.play_button.state(["!disabled"])
        self.pause_button.state(["disabled"])

    def unmap(self, event):
        if event.widget is self and not self.disposed:
            self.resume_after_scrub = False
            if self.playing:
                self.pause()

    def dispose(self, event):
        if event.widget is self and not self.disposed:
            self.disposed = True
            if self.marker_layout_job is not None:
                self.after_cancel(self.marker_layout_job)
            if self.timer:
                self.after_cancel(self.timer)
            self.release_player()
            if self.instance:
                self.instance.release()
            self.executor.shutdown(wait=False, cancel_futures=True)
