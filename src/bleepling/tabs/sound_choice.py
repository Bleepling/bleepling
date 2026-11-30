"""One sound choice for ordinary recordings, explicit routing for separate microphones."""

import math
import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox

from bleepling.tabs.cut_preview import CutPreview
from bleepling.services.time_service import format_time_point as clock


class SoundTimeline(CutPreview):
    """Audition the current routing on the recording's timeline, including its offset."""

    def __init__(self, owner):
        self.owner = owner
        super().__init__(owner.details, None, None, 0, 0, owner.rec["duration"], False,
                         0, None, tuple, source_preview=True)
        self.screen.pack_forget()
        self.time_label.configure(style="Sound.TLabel")
        self.message_label.configure(style="Sound.TLabel", wraplength=920)
        self.slider.configure(height=22)
        self.playback_note = "Zum Springen in die Zeitleiste klicken oder die Zeitmarke ziehen."
        self.message.set(self.playback_note)

    def draw_cursor(self):
        self.slider.delete("elapsed")
        self.slider.create_rectangle(0, 0, self.marker_x(self.position), self.slider.winfo_height(),
                                     fill="#427BA8", outline="", tags="elapsed")
        super().draw_cursor()

    def play(self, start, end, *, spans=None):
        self.stop()
        try:
            asset, self.offset = self.owner.source(self.owner.listen_track.get())
            self.audio = self.owner.cat.path(asset or self.owner.rec["id"])
            if not self.audio.is_file():
                raise ValueError("Die gewählte Tonquelle fehlt.")
            source = self.owner.assets[asset] if asset else self.owner.rec
            self.audio_duration = source["duration"]
        except (ValueError, OSError) as exc:
            self.message.set(str(exc))
            return
        super().play(start, end, spans=spans)


class SoundChoice(ttk.Frame):
    def __init__(self, parent, cat, rec):
        super().__init__(parent)
        self.cat, self.rec = cat, rec
        self.listen_track = tk.IntVar(self, value=0)
        key = rec["id"]
        self.original = "Ton aus dem Video" if rec["width"] else "Ton der Aufnahme"
        self.assets = {a["id"]: a for a in cat.audio() if a["id"] != key}
        self.choices = {
            f"{Path(a['path']).name} · {clock(a['duration'])} (#{i})": i for i, a in self.assets.items()
        }
        names = {v: k for k, v in self.choices.items()}
        self.all_choices = dict(self.choices)
        if rec["sound"]:
            self.all_choices[self.original] = None
        both_original = rec["speech"] is None and rec["output"] is None
        same = rec["speech"] == rec["output"] and rec["speech_offset"] == rec["output_offset"]
        mode = "original" if both_original and rec["sound"] else "external" if same else "separate"
        suggested = cat.suggestion(rec)
        self.mode = tk.StringVar(self, value=mode)
        self.shared = tk.StringVar(
            self, value=names.get(rec["speech"]) or names.get(suggested["id"] if suggested else None, "")
        )
        self.shift = tk.StringVar(self, value=str(rec["speech_offset"]))
        self.tracks = [
            tk.StringVar(self, value=names.get(rec[f], self.original if rec["sound"] else ""))
            for f in ("speech", "output")
        ]
        self.shifts = [tk.StringVar(self, value=str(rec[f + "_offset"])) for f in ("speech", "output")]
        for value, label in (
            ("original", self.original + " verwenden"),
            ("external", "Eine separate Tondatei für Erkennung und Ausgabe verwenden"),
            ("separate", "Unterschiedliche Tonquellen für Erkennung und Ausgabe wählen"),
        ):
            button = ttk.Radiobutton(self, text=label, variable=self.mode, value=value, command=self.draw, style="Sound.TRadiobutton")
            button.pack(anchor="w", pady=2)
            if value == "original" and not rec["sound"]:
                button.state(["disabled"])
        self.details = ttk.Frame(self, padding=(18, 6))
        self.details.pack(anchor="w", fill="x")
        self.draw()

    def draft_fields(self):
        return [self.mode, self.shared, self.shift, *self.tracks, *self.shifts]

    def draw(self):
        for child in self.details.winfo_children():
            child.destroy()
        mode = self.mode.get()

        def note(text):
            ttk.Label(self.details, text=text, style="Sound.TLabel", wraplength=940, justify="left").pack(anchor="w", pady=(2, 6))

        if mode == "original":
            note(
                "Bleepling sucht Namen im vorhandenen Ton und ersetzt sie später in genau diesem Ton. Du kannst direkt eine Hörprobe abspielen."
            )
        else:
            if not self.choices:
                note(
                    "Füge die separate Tondatei über die Projektübersicht hinzu. Öffne anschließend die Tonwahl erneut."
                )
            fields = (
                [("Tondatei", self.shared, self.choices)]
                if mode == "external"
                else [
                    (
                        "Hier soll Bleepling nach Namen hören",
                        self.tracks[0],
                        self.all_choices,
                    ),
                    ("Diesen Ton soll das Publikum hören", self.tracks[1], self.all_choices),
                ]
            )
            for label, var, choices in fields:
                row = ttk.Frame(self.details)
                row.pack(anchor="w", pady=3)
                ttk.Label(row, text=label, style="Sound.TLabel").pack(side="left", padx=(0, 8))
                box = ttk.Combobox(row, textvariable=var, values=list(choices), state="readonly", width=38, style="Sound.TCombobox", font=self._root().sound_font)
                box.pack(side="left")
                box.bind("<<ComboboxSelected>>", lambda _: self.timeline.pause())
        row = ttk.Frame(self.details)
        row.pack(anchor="w", pady=(12, 5))
        ttk.Label(row, text="Ton anhören", style="SoundTitle.TLabel").pack(side="left", padx=(0, 12))
        self.listen_track.set(0)
        if mode == "separate":
            for index, label in enumerate(("Erkennungston", "Ausgabeton")):
                ttk.Radiobutton(row, text=label, variable=self.listen_track, value=index,
                                style="Sound.TRadiobutton", command=lambda: self.timeline.pause()).pack(side="left")
        for caption, fraction in (("Anfang", 0), ("Mitte", 0.5), ("Ende", 1)):
            ttk.Button(row, text=caption, command=lambda f=fraction: self.sample(f)).pack(side="left", padx=2)
        self.timeline = SoundTimeline(self)
        self.timeline.pack(fill="x", pady=(3, 0))

    def source(self, index):
        mode = self.mode.get()
        if mode == "original":
            if not self.rec["sound"]:
                raise ValueError("Die Aufnahme enthält keine Tonspur. Bitte eine separate Tondatei wählen.")
            return None, 0.0
        choices = self.choices if mode == "external" else self.all_choices
        name = (self.shared if mode == "external" else self.tracks[index]).get()
        if name not in choices:
            raise ValueError("Bitte die gewünschte Tondatei auswählen.")
        asset = choices[name]
        if asset is None:
            return None, 0.0
        value = (self.shift if mode == "external" else self.shifts[index]).get()
        try:
            offset = float(value.replace(",", "."))
            if not math.isfinite(offset):
                raise ValueError
        except ValueError:
            raise ValueError("Gib den Versatz als Sekunden an, zum Beispiel 0 oder 0,5.") from None
        return asset, offset

    def sample(self, fraction):
        duration = self.rec["duration"]
        length = min(5, duration)
        start = (duration - length) * fraction
        self.timeline.play(start, start + length)

    def save(self, day):
        speech, output = self.source(0), self.source(1)
        for asset, offset in dict.fromkeys((speech, output)):
            if not self.cat.path(asset or self.rec["id"]).is_file():
                raise ValueError("Tonquelle fehlt. Verbinde die Datei in der Projektübersicht erneut.")
            if asset is None:
                continue
            duration = self.rec["duration"]
            coverage = max(0, min(duration, self.assets[asset]["duration"] - offset) - max(0, -offset))
            if not coverage:
                raise ValueError("Bei diesem Versatz überlappen sich Aufnahme und Tondatei nicht.")
            if coverage < duration - 1 and not messagebox.askokcancel(
                "Tonabdeckung prüfen",
                f"Die Tondatei deckt {clock(coverage)} von {clock(duration)} ab. Diese Zuordnung speichern?",
                parent=self,
            ):
                return False
        self.cat.configure(self.rec["id"], day, speech[0], output[0], speech[1], output[1])
        return True
