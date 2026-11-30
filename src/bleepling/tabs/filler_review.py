"""Review filler candidates without changing the recording timeline."""
import tkinter as tk
from collections import deque
from threading import Event
from time import monotonic
from tkinter import ttk, messagebox

from bleepling.services.audio_excerpt import excerpt, listen
from bleepling.services.fillers import scan, scan_position, source_key
from bleepling.services.recording_workflow import Workflow
from bleepling.services.time_service import format_time_point as clock
from bleepling.utils.background import run_background
from bleepling.utils.window_placement import AnchoredDialog


def remaining_time(samples, duration):
    if len(samples) < 2:
        return "Restzeit wird ermittelt …"
    first, last = samples[0], samples[-1]
    elapsed = last[0] - first[0]
    advanced = last[1] - first[1]
    if advanced <= 0 or elapsed <= 0:
        return "Restzeit wird ermittelt …"
    seconds = max(1, round((duration - last[1]) * elapsed / advanced))
    if seconds < 60:
        return f"Noch ca. {seconds} Sek."
    return f"Noch ca. {max(1, round(seconds / 60))} Min."


class FillerReview(AnchoredDialog):
    def __init__(self, owner, cat, rec, revision):
        super().__init__(owner, kind="filler_review")
        self.title("Fülllaute prüfen")
        self.cat, self.rec, self.revision = cat, rec, revision
        self.key = rec["id"]
        self.source = source_key(cat, rec)
        self.identity = (self.key, self.source)
        self.duration = rec["duration"]
        self.position = scan_position(cat, *self.identity)
        self.worker = None
        self.play_cancel = Event()
        self.muted = False
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Destroy>", self.cleanup, add="+")
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Prüfe den Ausgabeton der gesamten Aufnahme auf „äh“ und „ähm“.").pack(anchor="w")
        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=5)
        self.start = ttk.Button(controls, text="Gesamte Aufnahme prüfen", command=self.begin)
        self.start.pack(side="left")
        self.pause = ttk.Button(controls, text="Suche pausieren", command=lambda: self.worker and self.worker.pause())
        self.pause.pack(side="left", padx=5)
        self.progress = tk.StringVar()
        ttk.Label(frame, textvariable=self.progress).pack(anchor="w", pady=(0, 5))
        area = ttk.Frame(frame)
        area.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(area, columns=("time","label","state"), show="headings", height=13, selectmode="browse")
        for col, title in zip(self.tree["columns"], ("Zeit in der Aufnahme","Fülllaut","Entscheidung")):
            self.tree.heading(col, text=title)
        scroll = ttk.Scrollbar(area, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.reset_audio())
        self.tree.bind("<Double-1>", lambda _: self.play(False))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=6)
        for title, action in (("Original hören", lambda: self.play(False)), ("Mit Stille hören", lambda: self.play(True)),
                              ("Stummschalten", lambda: self.decide("Stumm")), ("Überspringen", lambda: self.decide("Übersprungen"))):
            ttk.Button(buttons,text=title,command=action).pack(side="left",padx=2)
        self.mode = tk.StringVar()
        ttk.Label(frame,textvariable=self.mode).pack(anchor="w")
        bulk = ttk.Frame(frame)
        bulk.pack(fill="x", pady=5)
        self.accept = ttk.Button(bulk,text="Alle offenen Treffer stummschalten",command=lambda: self.bulk(True))
        self.accept.pack(side="left")
        ttk.Button(bulk,text="Alle Stummschaltungen zurücknehmen",command=lambda: self.bulk(False)).pack(side="left",padx=5)
        ttk.Button(bulk,text="Schließen",command=self.destroy).pack(side="right")
        # Die Leertaste abfangen, bevor die Standardbehandlung der Schaltflächen oder der Baumansicht das Ereignis verbraucht.
        def bind_space(widget):
            widget.bind("<space>", self.toggle)
            for child in widget.winfo_children():
                bind_space(child)
        bind_space(self)
        self.load()
        self.tree.focus_set()

    def cleanup(self, event):
        if event.widget is self:
            self.play_cancel.set()
            if self.worker:
                self.worker.pause()

    def load(self):
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        rows = self.cat.rows("SELECT rowid AS id,* FROM filler_hit WHERE rec=? AND source=? ORDER BY start", self.identity)
        self.hits = {str(h["id"]): h for h in rows}
        for item,h in self.hits.items():
            self.tree.insert("", "end", iid=item, values=(clock(h["start"]),h["label"],h["status"]))
        item = next((i for i in selected if i in self.hits), next(iter(self.hits),None))
        if item:
            self.tree.selection_set(item)
            self.tree.focus(item)
            self.tree.see(item)
        self.reset_audio()
        self.hit_count = len(rows)
        self.update_progress()
        self.start.configure(state="disabled" if self.worker or self.position >= self.duration else "normal",
                             text="Suche fortsetzen" if 0 < self.position < self.duration else "Gesamte Aufnahme prüfen")
        self.pause.configure(state="normal" if self.worker else "disabled")
        self.accept.configure(state="normal" if self.position >= self.duration and any(h["status"]=="Offen" for h in rows) else "disabled")

    def update_progress(self):
        status = f"{clock(self.position)} von {clock(self.duration)} geprüft · {self.hit_count} Treffer"
        if self.worker and self.position < self.duration:
            status += " · " + remaining_time(self.samples, self.duration)
        self.progress.set(status)

    def begin(self):
        if self.worker:
            return
        self.worker = worker = Workflow(self.cat)
        self.samples = deque(maxlen=16)
        self.load()
        latest = None
        def report(seconds, count):
            nonlocal latest
            latest = (monotonic(), seconds, count)
        def poll():
            if self.worker is worker:
                observation = latest
                if observation and observation[1] > self.position:
                    instant, self.position, self.hit_count = observation
                    self.samples.append((instant, self.position))
                self.update_progress()
                self.after(500,poll)
        def done(result):
            self.worker = None
            self.position = scan_position(self.cat, *self.identity)
            self.load()
            try:
                result.result()
            except InterruptedError:
                pass
            except Exception as exc:
                messagebox.showerror("Fülllautprüfung", str(exc), parent=self)
        run_background(self, lambda: scan(worker, self.rec, self.source, report), done)
        poll()

    def reset_audio(self):
        self.play_cancel.set()
        self.muted = False
        self.mode.set("Doppelklick spielt das Original. Leertaste wechselt zwischen Original und Stille.")

    def toggle(self, _):
        self.play(not self.muted)
        return "break"

    def play(self, muted):
        items = self.tree.selection()
        if not items:
            return
        hit = self.hits[items[0]]
        self.play_cancel.set()
        cancel = self.play_cancel = Event()
        self.muted = muted
        self.mode.set(("Mit Stille" if muted else "Original") + " · Leertaste spielt die andere Fassung.")
        start = max(0, hit["start"]-3.5)
        length = min(self.duration, hit["end"]+3.5)-start
        path = self.cat.path(self.rec["output"] or self.key)
        marks = self.cat.rows("SELECT start,end,status FROM review_mark WHERE rec=? AND revision=? AND status='Bleep' AND start<? AND end>?",
                              (self.key,self.revision,start+length,start))
        if muted:
            marks.append(dict(hit, status="Stumm"))
        def ready(future):
            if not cancel.is_set():
                try:
                    future.result()
                except Exception as exc:
                    messagebox.showerror("Hörprobe", str(exc), parent=self)
        run_background(self, lambda: listen(excerpt(path,self.rec["output_offset"],start,length,marks),cancel=cancel), ready)

    def decide(self, state):
        selection = self.tree.selection()
        if selection:
            item = selection[0]
            self.cat.change("UPDATE filler_hit SET status=? WHERE rec=? AND source=? AND rowid=?", (state,*self.identity,item))
            self.hits[item]["status"] = state
            self.tree.set(item,"state",state)
            self.reset_audio()
            following = self.tree.next(item)
            if following:
                self.tree.selection_set(following)
                self.tree.focus(following)
                self.tree.see(following)
            self.tree.focus_set()

    def bulk(self, approve):
        before, after = ("Offen","Stumm") if approve else ("Stumm","Offen")
        count = sum(h["status"]==before for h in self.hits.values())
        if count and messagebox.askyesno("Fülllaute prüfen", f"{count} Stellen auf „{after}“ setzen?", parent=self):
            self.cat.change("UPDATE filler_hit SET status=? WHERE rec=? AND source=? AND status=?",
                            (after,*self.identity,before))
            self.load()
