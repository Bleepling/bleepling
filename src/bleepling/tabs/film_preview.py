"""Preview one export chapter on its trimmed playback timeline."""

import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageOps

from bleepling.services.image_masks import masks
from bleepling.services.cut_stream import CutStream
from bleepling.services.export_cards import card_size
from bleepling.services.omissions import duration, film_time, kept_ranges, slice_ranges
from bleepling.services.time_service import format_time_point as clock
from bleepling.tabs.cut_preview import CutPreview
from bleepling.tabs.film_cards import assignment, card_path
from bleepling.utils.window_placement import remember_window


class FilmPlayer(CutPreview):
    def __init__(self, parent, sources, spans, cursor, video_size=None):
        self.spans = spans
        self.length = duration(spans)
        source, audio, offset, audio_duration, has_video, marks = sources
        super().__init__(parent, source, audio, offset, audio_duration, spans[-1][1],
                         has_video, cursor, None, marks, source_preview=True, output_size=video_size)
        self.playback_note = "Schnittvorschau mit bestätigten Namens-Bleeps"
        self.message.set(self.playback_note)
        self.screen.configure(width=320, height=180)
        self.message_label.configure(wraplength=320)

    def elapsed(self, point):
        return film_time(point, self.spans)

    def source_time(self, elapsed):
        for left, right in self.spans:
            if elapsed < right - left:
                return left + max(0, elapsed)
            elapsed -= right - left
        return self.duration

    def marker_x(self, point):
        return super().marker_x(self.duration * self.elapsed(point) / self.length)

    def pointer_time(self, event):
        fraction = super().pointer_time(event) / self.duration
        return self.source_time(fraction * self.length)

    def display_position(self, point):
        super().display_position(self.source_time(self.elapsed(point)))
        self.time_text.set(f"{clock(self.elapsed(self.position))} / {clock(self.length)}")

    def request_frame(self, direction=0):
        super().request_frame()
        if self.pending_frame:
            point = self.position
            if point >= self.duration:
                point = max(self.spans[-1][0], self.duration - 0.001)
            self.pending_frame = (self.generation, point, 0)
            self.exact_generation = self.generation

    def step_frame(self, direction):
        self.jump(direction)

    def jump(self, seconds):
        point = self.source_time(self.elapsed(self.current()) + seconds)
        if self.playing and point < self.duration:
            self.play(point, self.duration)
        else:
            self.seek(point)

    def play(self, start, end, *, spans=None, preview_marks=None):
        remaining = [(max(start, left), right) for left, right in self.spans if right > start]
        if remaining:
            super().play(remaining[0][0], remaining[-1][1],
                         spans=remaining if len(remaining) > 1 else None, preview_marks=preview_marks)


class CardFilmPlayer(CutPreview):
    """Play, pause and seek in the finished film's time, including both silent cards."""

    def __init__(self, parent, sources, spans, cursor, path, seconds, video_size):
        self.spans, self.path, self.seconds = spans, path, seconds
        self.body_end = seconds + duration(spans)
        with Image.open(path) as image:
            self.card_image = image.convert("RGB")
        w, h = video_size
        ratio = w / h
        if abs(self.card_image.width / self.card_image.height - ratio) > 0.001:
            scale = min(1, 1920 / w, 1080 / h)
            self.card_image = ImageOps.pad(self.card_image, (max(1, round(w*scale)), max(1, round(h*scale))))
        source, audio, offset, audio_duration, has_video, marks = sources
        super().__init__(parent, source, audio, offset, audio_duration, self.body_end + seconds,
                         has_video, cursor, None, marks, source_preview=True, output_size=video_size)
        self.video_ratio = ratio
        self.playback_note = f"Titelkarte am Anfang und Ende · je {seconds:g} Sekunden"
        self.message.set(self.playback_note)
        self.screen.configure(width=320, height=180)
        ttk.Button(self, text="Übergang zum Abspann abspielen",
                   command=self.play_ending).pack(anchor="w", pady=2)

    def play_ending(self):
        self.play(max(self.seconds, self.body_end - 3), self.duration)

    def request_frame(self, direction=0):
        super().request_frame()
        self.exact_generation = self.generation
        if self.position < self.seconds or self.position >= self.body_end:
            self.pending_frame = None
            self.picture_time = None
            self.picture = self.card_image
            self.paint()
        else:
            offset = self.position - self.seconds
            for left, right in self.spans:
                if offset < right - left:
                    self.pending_frame = (self.generation, left + offset, 0)
                    break
                offset -= right - left

    def step_frame(self, direction):
        self.jump(direction)

    def create_stream(self, start, end, size, spans, preview_marks=None):
        body = slice_ranges(self.spans, start - self.seconds, end - self.seconds)
        lead = max(0, min(end, self.seconds) - start)
        tail = max(0, end - max(self.body_end, start))
        return CutStream(self.source, self.audio, self.offset, self.audio_duration, start, end, size,
                         self.load_marks() if preview_marks is None else preview_marks, spans=body, cards=(self.path, lead, tail), masks=self.image_masks)


class FilmPreview(ttk.Frame):
    def __init__(self, parent, owner, rec, removed):
        super().__init__(parent)
        self.owner = owner
        cat = owner.cat
        key = rec["id"]
        self.recording_id = key
        scale = cat.project.read_settings().get("render_scale", "")
        width = int(scale.split()[0]) if scale.startswith(("1280 ", "1920 ")) else None
        self.video_size = card_size(rec, width) if rec["width"] and rec["height"] else None
        audio = rec["output"] or key
        duration = cat.rows("SELECT CASE WHEN sound THEN duration ELSE 0 END AS n FROM asset WHERE id=?",
                            (audio,))[0]["n"]
        revision = cat.revision(rec)
        self.sources = (cat.path(key), cat.path(audio), rec["output_offset"], duration, bool(rec["width"]),
                        lambda: cat.rows("SELECT start,end,status FROM review_mark "
                                         "WHERE rec=? AND revision=? AND status='Bleep'", (key, revision)))
        self.removed = removed
        self.chapter_id = self.player = None
        self.card = None
        self.title = ttk.Label(self, text="Film für die Vorschau auswählen", wraplength=340)
        self.title.pack(anchor="w")
        self.open_button = ttk.Button(self, text="Größer ansehen …", command=self.enlarge)
        self.open_button.pack(side="bottom", anchor="w")
        self.open_button.state(["disabled"])
        parent.bind("<Configure>", self.fit_inline, add="+")

    def fit_inline(self, _event=None):
        if self.player:
            width = min(640, max(320, self.master.winfo_width() // 2))
            if self.video_size:
                ratio = self.video_size[0] / self.video_size[1]
                width = min(width, max(1, round(CutPreview.embedded_screen_height * ratio)))
                self.player.picture_area.configure(width=width, height=max(1, round(width / ratio)))
            else:
                self.player.screen.configure(width=width, height=180)

    def select(self, chapter):
        self.title.configure(text=chapter["title"] if chapter else "Film für die Vorschau auswählen")
        key = chapter["id"] if chapter else None
        card = assignment(self.owner.cat, self.recording_id, key) if key and self.sources[4] else None
        identity = (key, chapter["title"] if card else None, card)
        if identity == getattr(self, "selection", None):
            return
        self.selection = identity
        self.chapter_id = key
        if self.player:
            self.player.destroy()
            self.player = None
        self.open_button.state(["disabled"])
        if chapter:
            spans = kept_ranges(chapter["start"], chapter["end"], self.removed)
            if not spans:
                self.title.configure(text=f"{chapter['title']} · vollständig ausgelassen")
                return
            self.card = (card_path(self.owner, card, chapter["title"]), card["seconds"]) if card else None
            self.player = self.make_player(self, spans, 0 if card else spans[0][0])
            self.fit_inline()
            self.player.pack(fill="both", expand=True)
            self.open_button.state(["!disabled"])

    def make_player(self, parent, spans, cursor):
        if self.card:
            player = CardFilmPlayer(parent, self.sources, spans, cursor, *self.card, self.video_size)
        else:
            player = FilmPlayer(parent, self.sources, spans, cursor, self.video_size)
        player.image_masks = masks(self.owner.cat, self.recording_id)
        return player

    def enlarge(self):
        inline = self.player
        existing = getattr(inline, "preview_window", None)
        if existing and existing.winfo_exists():
            existing.deiconify()
            existing.lift()
            existing.focus_set()
            return
        resume = inline.playing
        inline.pause()
        initial_position = inline.position
        owner = self.winfo_toplevel()
        window = inline.preview_window = tk.Toplevel(owner)
        remember_window(window, owner, "film_preview")
        window.title(self.title.cget("text"))
        window.geometry("900x600")
        large = self.make_player(window, inline.spans, inline.position)
        large.pack(fill="both", expand=True)

        def close():
            point = large.current()
            window.destroy()
            if inline.winfo_exists() and not inline.playing and inline.position == initial_position:
                inline.seek(point)

        window.protocol("WM_DELETE_WINDOW", close)
        window.bind("<Escape>", lambda _: close())
        ttk.Button(window, text="Zurück zur Filmliste", command=close).pack(anchor="e", padx=6, pady=4)
        if resume:
            window.after_idle(large.play_from_cursor)
