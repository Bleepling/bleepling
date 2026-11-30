"""Job progress with a rotating Bleepling bird and a short status message."""
from pathlib import Path
from time import monotonic
import json
from tkinter import ttk

from PIL import Image, ImageTk


class JobProgress(ttk.Frame):
    messages = (
        "Ich halte die Stellung. Du darfst schon mal die Flügel strecken.",
        "Zeit für einen Schluck Kaffee. Ich passe auf die Pixel auf.",
        "Piep! Heute übe ich mich in Geduld. Mein linker Fuß wippt schon.",
        "Kurze Sitzprobe auf dem Fortschrittsbalken. Der Ast trägt!",
        "Ich hab einen Ohrwurm. Zum Glück landet mein Gesang nur hier.",
        "Mein Tipp für die Wartezeit: einmal recken, einmal strecken. Geht auch ohne Federn.",
    )

    def __init__(self, parent, app):
        super().__init__(parent, padding=(8, 4))
        self.pictures = []
        for name in ("vogel1_light_512.png", "vogel2_light_512_fixed.png", "vogel3_light_512.png"):
            path = app._asset(name)
            if path.is_file():
                with Image.open(path) as image:
                    self.pictures.append(ImageTk.PhotoImage(image.convert("RGBA").resize(
                        (72, 72), Image.Resampling.LANCZOS), master=self))
        self.bird = ttk.Label(self)
        self.bird.grid(row=0, column=0, rowspan=3, padx=(0, 10))
        self.columnconfigure(1, weight=1)
        self.status = ttk.Label(self, style="SoundTitle.TLabel", wraplength=950)
        self.status.grid(row=0, column=1, sticky="w")
        self.bar = ttk.Progressbar(self, maximum=100)
        self.bar.grid(row=1, column=1, sticky="ew", pady=3)
        self.caption = ttk.Label(self, wraplength=950)
        self.caption.grid(row=2, column=1, sticky="w")
        self.started = None

    def rotation(self):
        now = monotonic()
        if self.started is None:
            self.started = now
        return int((now - self.started) // 20)

    def show_progress(self, percent, status, caption, index):
        self.bar.configure(value=percent)
        self.status.configure(text=status)
        self.caption.configure(text=caption)
        if self.pictures:
            self.bird.configure(image=self.pictures[index % len(self.pictures)])


class TranscriptionProgress(JobProgress):
    messages = (
        "Ich spitze die Ohren. Das geht sogar unter Federn.",
        "Zeit für einen Schluck Kaffee. Ich halte hier die Stellung.",
        "So viele Wörter! Zum Glück muss ich sie nicht alle nachpfeifen.",
        "Du kannst kurz die Flügel strecken. Ich höre weiter zu.",
        "Mein Lieblingssatz bisher? Der mit der kleinen Atempause.",
        "Heute bin ich ganz Ohr. Morgen wieder ganz Vogel.",
    )

    def refresh(self, job):
        index = self.rotation()
        percent = min(100, max(0, job["progress"]))
        self.show_progress(percent, f"Transkription läuft · {percent:g} %",
                           self.messages[index % len(self.messages)], index)


class ExportProgress(JobProgress):
    def refresh(self, jobs, worker_running):
        total = len(jobs)
        done = sum(j["state"] == "Fertig" for j in jobs)
        active = next((j for j in jobs if j["state"] == "Läuft"), None)
        index = 0
        if active and worker_running:
            index = self.rotation()
            percent = min(100, max(0, active["progress"]))
            name = Path(json.loads(active["spec"])["target"]).name
            status = f"{name} · {percent:g} %"
            caption = self.messages[index % len(self.messages)]
        else:
            self.started = None
            percent = 0
            if active:
                status, caption = "Auftrag als laufend gemeldet", "Möglicherweise arbeitet eine andere Bleepling-Instanz."
            elif total and done == total:
                percent = 100
                status, caption = "Ausgabe abgeschlossen", "Landung geglückt! Deine Dateien sind bereit."
            elif any(j["state"] == "Fehler" for j in jobs):
                status, caption = "Fehler bei der Ausgabe", "Die betroffenen Dateien und die Fehlermeldung stehen in der Liste."
            elif any(j["state"] == "Pausiert" for j in jobs):
                status, caption = "Ausgabe pausiert", "Mit „Warteschlange fortsetzen“ geht es weiter."
            else:
                status = "Ausgabe wartet"
                caption = "Die Aufträge werden der Reihe nach bearbeitet." if worker_running else "Die Warteschlange ist bereit zum Fortsetzen."
        self.show_progress(percent, f"{done} von {total} fertig   ·   {status}", caption, index)
