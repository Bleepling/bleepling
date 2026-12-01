"""A recording stays on one timeline throughout the six project steps."""

import json
import os
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from bleepling.services.chapter_markers import CutMarkers
from bleepling.services.reading_text import export_readings
from bleepling.services.recording_overview import completed_films, recording_order, recording_overview
from bleepling.services.omissions import omissions
from bleepling.tabs.omission_tab import OmissionTab
from bleepling.tabs.filler_review import FillerReview
from bleepling.services.fillers import approved_fillers
from bleepling.tabs.cut_preview import CutPreview
from bleepling.tabs.film_preview import FilmPreview
from bleepling.tabs.export_progress import ExportProgress, TranscriptionProgress
from bleepling.tabs.film_cards import assignment, edit_film_card
from bleepling.tabs.recording_tabs import Review, Workspace, bar, clock, seconds
from bleepling.tabs.sound_choice import SoundChoice
from bleepling.tabs.transcript_proofreader import TranscriptProofreader
from bleepling.tabs.transcript_cut import TranscriptCut

STEPS = ("Aufnahme wählen", "Ton wählen", "Transkribieren", "Namen prüfen", "Schneiden", "Ausgeben")


class ChapterEndDialog(simpledialog.Dialog):
    def __init__(self, parent, point, choices, default):
        self.point, self.choices, self.default = point, choices, default
        super().__init__(parent, "Kapitelende bestätigen")

    def body(self, master):
        ttk.Label(master, text=f"Welches Kapitel endet bei {clock(self.point)}?").pack(anchor="w")
        self.pick = ttk.Combobox(master, width=48, state="readonly", values=[
            f"{c['title']} · Beginn {clock(c['start'])}" for c in self.choices
        ])
        self.pick.pack(fill="x", pady=(4, 12))
        self.pick.current(self.default)
        self.name = tk.StringVar(self, self.choices[self.default]["title"])
        self.pick.bind("<<ComboboxSelected>>", lambda _: self.name.set(self.choices[self.pick.current()]["title"]))
        ttk.Label(master, text="Kapiteltitel").pack(anchor="w")
        ttk.Entry(master, textvariable=self.name, width=48).pack(fill="x")
        return self.pick

    def buttonbox(self):
        buttons = ttk.Frame(self)
        buttons.pack(pady=8)
        ttk.Button(buttons, text="Kapitelende speichern", command=self.ok).pack(side="left", padx=4)
        ttk.Button(buttons, text="Abbrechen", command=self.cancel).pack(side="left", padx=4)
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def validate(self):
        if self.name.get().strip():
            return True
        messagebox.showinfo("Kapiteltitel", "Bitte gib einen Kapiteltitel ein.", parent=self)
        return False

    def apply(self):
        self.result = self.choices[self.pick.current()], self.name.get().strip()


class ProjectGuide(Workspace):
    def __init__(self, master, app):
        super().__init__(master, app)
        self.step = 0
        self.context = None
        self.timer = None
        self.revision = ""
        self.heading = ttk.Label(self, font=("Segoe UI", 16, "bold"))
        self.heading.pack(anchor="w", pady=(12, 2))
        self.location = ttk.Label(self, style="Sound.TLabel")
        self.location.pack(anchor="w", pady=(0, 8))
        self.footer = ttk.Frame(self)
        self.footer.pack(side="bottom", fill="x", pady=4)
        self.content = ttk.Frame(self)
        self.content.pack(fill="both", expand=True)
        self.body = self.content
        self.export_progress = None
        self.last_view = None

    def note(self, text):
        ttk.Label(self.body, text=text, wraplength=930, justify="left").pack(anchor="w", pady=(2, 8))

    def field(self, label, value, width=18):
        row = bar(self.body)
        ttk.Label(row, text=label, width=24, style="Sound.TLabel").pack(side="left")
        var = tk.StringVar(self, value=value)
        ttk.Entry(row, textvariable=var, width=width, style="Sound.TEntry", font=self.winfo_toplevel().sound_font).pack(side="left")
        return var

    def primary(self, label, command):
        button = self.button(self.footer, label, command)
        button.configure(style="GuidePrimary.TButton")
        return button

    def refresh(self):
        cat = self.cat
        active = cat.pref("active") if cat else ""
        context = (cat, int(active) if active else None)
        if self.context != context:
            self.context = context
            self.step = int(cat.pref(f"ablauf:{active}", 0)) if active and cat else 0
            self.step = self.step if self.step in range(len(STEPS)) else 0
            self.last_view = None
        if self.last_view != self.step or self.step == 0:
            self.draw()
        elif self.step in (2, 5):
            self.poll()

    def go(self, step):
        if step and (not self.context or not self.context[1]):
            return
        if self.step == 1 and step > 1 and not self.sound.save(self.day.get()):
            return
        self.save_draft()
        if self.context and self.context[1]:
            key = self.context[1]
            self.cat.remember(f"ablauf:{key}", step)
        self.step = step
        self.app.display_step()
        self.draw()

    def select_record(self, key):
        self.cat.remember("active", key)
        self.context = (self.cat, key)
        self.step = 0
        self.draw()

    def save_draft(self):
        if not self.context or self.context[0] is not self.cat or self.last_view != self.step:
            return
        cat, key = self.context
        if not key:
            return
        cat.remember(f"ablauf:{key}", self.step)
        if self.step == 1:
            variables = [self.day, *self.sound.draft_fields()]
            cat.remember(f"tonentwurf:{key}", json.dumps([v.get() for v in variables]))
        elif self.step == 3 and hasattr(self, "review_page") and self.review_page.winfo_exists():
            try:
                position = seconds(self.review_page.start.get())
                if 0 <= position < cat.recording(key)["duration"]:
                    cat.position(key, position)
            except ValueError:
                pass
            selected = self.review_page.selected_ids()
            mark_id = self.review_page.items[selected[0]][2]["id"] if selected else None
            cat.remember(f"prueffundstelle:{key}:{self.revision}", json.dumps(mark_id))
            cat.remember(
                f"pruefentwurf:{key}:{self.revision}", json.dumps([v.get() for v in self.review_vars()])
            )
        elif self.step == 4 and hasattr(self, "cut_vars") and self.ready_page:
            cat.remember(
                f"schnittentwurf:{key}", json.dumps([v.get() for v in self.cut_vars] + [self.editing_chapter])
            )
        elif self.step == 5 and self.ready_page:
            cat.remember(f"ausgabeart:{key}", self.medium.get())
            if self.chapter_picker is not None:
                cat.remember(f"ausgabekapitel:{key}", json.dumps(self.selected_chapters()))

    def review_vars(self):
        page = self.review_page
        return [page.start, page.end, page.label, page.query]

    def restore_fields(self, pref, variables):
        data = self.cat.pref(pref)
        if data:
            for var, value in zip(variables, json.loads(data)):
                var.set(value)

    def draft_values(self):
        if self.step == 1 and self.last_view == 1 and hasattr(self, "sound") and self.sound.winfo_exists():
            return tuple(v.get() for v in (self.day, *self.sound.draft_fields()))
        if not self.ready_page:
            return ()
        if self.step == 3:
            return tuple(v.get() for v in self.review_vars())
        if self.step == 4:
            return (*(v.get() for v in self.cut_vars), self.editing_chapter)
        if self.step == 5:
            return (self.medium.get(), *self.selected_chapters())
        return ()

    def draw(self):
        self._draw()
        self.saved_values = self.draft_values()

    def scrollable_body(self):
        viewport = tk.Canvas(self.content, highlightthickness=0, borderwidth=0,
                             background=self.app.style.lookup("TFrame", "background"))
        scrollbar = ttk.Scrollbar(self.content, command=viewport.yview)
        viewport.configure(yscrollcommand=scrollbar.set)
        viewport.pack(side="left", fill="both", expand=True)
        container = ttk.Frame(viewport)
        container.columnconfigure(0, weight=1)
        body = ttk.Frame(container)
        body.grid(sticky="nsew")
        window = viewport.create_window(0, 0, anchor="nw", window=container)

        def fit(_event):
            available = viewport.winfo_height()
            needed = body.winfo_reqheight()
            if needed > available and not scrollbar.winfo_manager():
                scrollbar.pack(side="right", fill="y")
            elif needed <= available and scrollbar.winfo_manager():
                scrollbar.pack_forget()
            width = viewport.winfo_width()
            height = max(needed, available)
            container.rowconfigure(0, minsize=available)
            viewport.itemconfigure(window, width=width)
            viewport.configure(scrollregion=(0, 0, width, height))

        viewport.bind("<Configure>", fit)
        container.bind("<Configure>", fit)
        return body

    def _draw(self):
        if self.export_progress:
            self.export_progress.pack_forget()
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        for frame in (self.content, self.footer):
            for w in frame.winfo_children():
                w.destroy()
        self.body = self.scrollable_body() if self.step in (3, 4, 5) else self.content
        cat, key = self.context or (None, None)
        rec = cat.recording(key) if key else None
        self.last_view = self.step
        self.ready_page = False
        self.heading.configure(text=f"Schritt {self.step + 1} von 6 · {STEPS[self.step]}")
        self.location.configure(
            text="  ·  ".join(
                filter(
                    None,
                    (
                        cat.project.name if cat else "",
                        rec["day"] if rec else "",
                        Path(rec["path"]).name if rec else "",
                    ),
                )
            )
        )
        for page in self.app.step_tabs[1:]:
            self.app.notebook.tab(page, state="normal" if key else "disabled")
        if self.step:
            self.button(self.footer, "Zurück", lambda: self.go(self.step - 1))
        if self.step == 0:
            self.choose_record(cat, key)
            return
        if not rec:
            self.step = 0
            self.draw()
            return
        if self.step == 1:
            self.day = self.field("Veranstaltungstag (optional)", rec["day"])
            self.sound = SoundChoice(self.body, cat, rec)
            self.sound.pack(anchor="w", fill="x", pady=5)
            variables = [self.day, *self.sound.draft_fields()]
            self.restore_fields(f"tonentwurf:{key}", variables)
            self.sound.draw()
            self.primary("Ton übernehmen und weiter", lambda: self.go(2))
            return
        try:
            self.revision = cat.revision(rec)
            if not cat.path(rec["output"] or key).exists():
                raise FileNotFoundError
        except OSError:
            self.note(
                "Eine Quelldatei fehlt. Verbinde sie in der Projektübersicht erneut oder wähle eine verfügbare Tonspur."
            )
            self.primary("Zur Projektübersicht", lambda: self.app.notebook.select(self.app.overview))
            return
        if self.step in (3, 5) and rec["transcript"] != self.revision:
            self.note(
                "Für diese Tonwahl fehlt ein fertiges Transkript. In Schritt 3 kannst Du die Erkennung starten oder fortsetzen."
            )
            self.primary("Zur Transkription", lambda: self.go(2))
            return
        self.ready_page = True
        if self.step == 2:
            source = Path(cat.path(rec["speech"])).name if rec["speech"] else "Originalton der Aufnahme"
            ttk.Label(self.body, text=f"Tonquelle für die Erkennung · {source}",
                      style="Sound.TLabel").pack(anchor="w", pady=(2, 6))
            self.speech_status = ttk.Frame(self.body)
            self.speech_status.pack(fill="x")
            self.speech_progress = None
            self.job_label = ttk.Label(self.speech_status, wraplength=960, style="SoundTitle.TLabel")
            self.job_label.pack(anchor="w", pady=(2, 6))
            self.project_exclusions(self.body)
            self.speech_content = ttk.Frame(self.body)
            self.speech_content.pack(fill="both", expand=True)
            self.transcript_visible = None
            self.work_button = self.primary("Transkription starten", self.speech_action)
            self.poll()
        elif self.step == 3:
            self.note(
                "Doppelklick oder Leertaste spielt den gespeicherten Stand. Umschalt+Leertaste übertönt zusätzlich die gewählte Stelle zur Probe. In beiden Hörproben bleiben bestätigte Bleeps im Umfeld hörbar. ↑ und ↓ wechseln die Stelle. B übertönt, E lässt sie hörbar. Bei einer Gruppenzeile hörst Du das erste Vorkommen und entscheidest für die Gruppe."
            )
            self.review_page = Review(self.body, self.app, guided=True)
            self.review_page.pack(fill="both", expand=True)
            self.button(self.footer, "Projektweit prüfen", lambda: self.app.show_tool("Projektweite Namensprüfung", self.app.review))
            page = self.review_page
            draft = f"pruefentwurf:{key}:{self.revision}"
            page.refresh(select_initial=not self.cat.pref(draft))
            if self.cat.pref(draft):
                self.restore_fields(draft, self.review_vars())
                if page.query.get().strip():
                    page.search()
                saved_id = json.loads(self.cat.pref(f"prueffundstelle:{key}:{self.revision}", "null"))
                start, end, label = page.start.get(), page.end.get(), page.label.get()
                for row, (_, _, mark) in page.items.items():
                    same_position = clock(mark["start"]) == start and mark["label"] == label
                    if (mark["id"] == saved_id if saved_id is not None else same_position):
                        page.focus_row(row)
                        page.start.set(start)
                        if end != clock(mark["end"]) or saved_id is not None:
                            page.end.set(end)
                        page.label.set(label)
                        break
            self.primary("Weiter zum Schnitt", lambda: self.go(4))
        elif self.step == 4:
            self.cut(rec)
        elif self.step == 5:
            self.output(rec)

    def choose_record(self, cat, key):
        if not cat:
            self.note("Öffne Dein Fortbildungsprojekt oder lege ein neues Projekt für Deine Aufnahmen an.")
            self.primary("Projekt öffnen", self.app.project_tab.open_project)
            self.button(self.footer, "Neues Projekt", self.app.project_tab.create_project)
            return
        records = sorted(cat.recordings(), key=recording_order)
        if not records:
            self.note(
                "Wähle die Videoaufnahmen für dieses Projekt. Bereits im Projektordner liegende Aufnahmen erscheinen nach dem Einlesen."
            )
            self.primary("Dateien hinzufügen", lambda: self.app.overview.import_media(False))
            self.button(
                self.footer, "Projektübersicht öffnen", lambda: self.app.notebook.select(self.app.overview)
            )
            return
        records_by_id = {rec["id"]: rec for rec in records}
        if key not in records_by_id:
            key = records[0]["id"]
            self.cat.remember("active", key)
            self.context = (cat, key)
            self.draw()
            return

        panel = ttk.Frame(self.body, padding=18, style="Recording.TFrame")
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1, uniform="record")
        panel.columnconfigure(1, weight=1, uniform="record")
        ttk.Label(panel, text="Projektaufnahmen", style="RecordingTitle.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 8))
        ttk.Label(panel, text="Vorschau", style="RecordingTitle.TLabel").grid(
            row=0, column=1, sticky="w", padx=(16, 0), pady=(0, 8))
        listing = ttk.Frame(panel, style="Recording.TFrame")
        listing.grid(row=1, column=0, sticky="new")
        overview = {r["id"]: recording_overview(cat, r) for r in records}
        tree = ttk.Treeview(listing, columns=("day", "name", "status", "films", "cards", "done"), show="headings",
                            height=min(7, len(records)), selectmode="browse", style="Recording.Treeview")
        for column, label, width in (("day","Tag",55), ("name", "Aufnahme", 145), ("status", "Stand", 92), ("films", "Filme", 63),
                                     ("cards", "Karten", 74), ("done", "Ausgaben", 100)):
            tree.heading(column, text=label, anchor="w")
            tree.column(column, width=width, minwidth=45, stretch=column == "name")
        for rec in records:
            _, details, status = overview[rec["id"]]
            tree.insert("", "end", iid=str(rec["id"]), values=(
                rec["day"] or "–", Path(rec["path"]).name, status, len(details), sum(card for _, card, _ in details),
                f"{sum(s == 'Ausgegeben' for _, _, s in details)}/{len(details)}" if details else "–"))
        scroll = ttk.Scrollbar(listing, command=tree.yview)
        if len(records) > 7:
            scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(fill="x", expand=True)
        tree.selection_set(str(key))
        tree.focus(str(key))
        tree.see(str(key))
        def select(event):
            selected = tree.selection()
            if selected and int(selected[0]) != key:
                self.select_record(int(selected[0]))
                self.record_list.focus_set()
        tree.bind("<<TreeviewSelect>>", select)
        self.record_list = tree
        rec = records_by_id[key]
        path = cat.path(key)
        actions = ttk.Frame(listing, style="Recording.TFrame")
        actions.pack(fill="x", pady=10)
        self.button(actions, "Aufnahmeordner öffnen", lambda: os.startfile(path.parent))
        chapters, details, current_status = overview[key]
        ttk.Label(listing, text=f"Dauer: {clock(rec['duration']).split('.')[0]}",
                  style="Recording.TLabel").pack(anchor="w")
        if details:
            film_box = ttk.Frame(listing)
            film_box.pack(fill="x", pady=4)
            film_table = ttk.Treeview(film_box, columns=("title","card","state"), show="headings",
                                      height=min(4,len(details)), style="Recording.Treeview")
            for col, label, width in (("title","Film",235),("card","Titelkarte",99),("state","Ausgabe",130)):
                film_table.heading(col,text=label,anchor="w")
                film_table.column(col,width=width,minwidth=40,stretch=col=="title")
            for title, card, state in details:
                film_table.insert("","end",values=(title,"Zugeordnet" if card else "–",state))
            if len(details)>4:
                scroll = ttk.Scrollbar(film_box, command=film_table.yview)
                scroll.pack(side="right",fill="y")
                film_table.configure(yscrollcommand=scroll.set)
            film_table.pack(fill="x")
        if chapters or rec["transcript"]:
            status = []
            if rec["transcript"]:
                status.append("Transkript gespeichert")
            if chapters:
                status.append(f"{len(chapters)} Kapitel")
            ttk.Label(listing, text="  ·  ".join(status), style="RecordingTitle.TLabel").pack(
                anchor="w", pady=(12, 2))
            resume = ttk.Frame(listing, style="Recording.TFrame")
            resume.pack(fill="x", pady=4)
            if chapters:
                self.button(resume, "Kapitel bearbeiten", lambda: self.go(4))
                self.button(resume, "Zur Ausgabe", lambda: self.go(5))
            elif rec["transcript"]:
                self.button(resume, "Namen prüfen", lambda: self.go(3))
        preview = ttk.Frame(panel, style="Recording.TFrame")
        preview.grid(row=1, column=1, sticky="new", padx=(16, 0))
        if path.is_file():
            player = CutPreview(preview, path, path, 0, rec["duration"] if rec["sound"] else 0,
                                rec["duration"], bool(rec["width"]), 0, None, tuple, source_preview=True)
            player.screen.configure(height=player.embedded_screen_height, width=320)
            player.pack(fill="x")
        else:
            ttk.Label(preview, text="Quelldatei fehlt. Du kannst sie in der Projektübersicht erneut verbinden.",
                      wraplength=290, style="Recording.TLabel").pack(anchor="w")
        next_actions = ttk.Frame(listing, style="Recording.TFrame")
        next_actions.pack(fill="x", pady=(8, 0))
        upcoming = next((r for r in records if overview[r["id"]][2] in ("Offen","In Arbeit")), None)
        if current_status == "Fertig" and upcoming:
            self.button(self.footer, f"Weiter mit {Path(upcoming['path']).stem}",
                        lambda: self.select_record(upcoming["id"])).configure(style="GuidePrimary.TButton")
        self.button(next_actions, "Weiter zur Tonwahl", lambda: self.go(1)).configure(style="GuidePrimary.TButton")

    def project_exclusions(self, parent):
        section = ttk.Frame(parent)
        section.pack(fill="x", pady=(0, 6))
        heading = bar(section)
        label = ttk.Label(heading, style="SoundTitle.TLabel")
        label.pack(side="left", padx=(0, 12))
        listing = ttk.Frame(section)
        listing.pack(fill="x")
        names = tk.Listbox(listing, height=3, exportselection=False)
        scroll = ttk.Scrollbar(listing, command=names.yview)
        names.configure(yscrollcommand=scroll.set)

        def refresh():
            saved = self.cat.excluded_names()
            label.configure(text=f"Ausgeschlossene Namen im Projekt ({len(saved)})")
            names.delete(0, "end")
            names.insert("end", *(saved or ["Keine Namen ausgeschlossen."]))
            names.configure(height=max(1, min(len(saved), 3)))
            if len(saved) > 3:
                scroll.pack(side="right", fill="y", before=names)
            else:
                scroll.pack_forget()

        names.pack(side="left", fill="x", expand=True)
        self.button(heading, "Ausschlussliste bearbeiten …", lambda: self.manage_exclusions(refresh))
        refresh()

    def show_speech_content(self, ready):
        if ready == self.transcript_visible:
            return
        for child in self.speech_content.winfo_children():
            child.destroy()
        if ready:
            cat, key = self.context
            TranscriptProofreader(self.speech_content, self.app, CutMarkers(cat, key, self.revision))
        else:
            self.queue_tools(self.speech_content)
        self.transcript_visible = ready

    def queue_tools(self, parent=None):
        row = bar(parent if parent is not None else self.body)
        self.button(row, "Aufträge ansehen", lambda: self.app.notebook.select(self.app.delivery))
        if self.step == 5:
            self.button(row, "Warteschlange fortsetzen", self.app.delivery.run)
        self.button(row, "Warteschlange pausieren", self.app.workflow.pause)

    def poll(self):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if not self.app.showing_step() or not self.ready_page or self.step not in (2, 5):
            return
        cat, key = self.context
        rec = cat.recording(key)
        kind = "Transkription" if self.step == 2 else "Ausgabe"
        jobs = cat.rows("SELECT * FROM job WHERE rec=? AND kind=? ORDER BY id DESC", (key, kind))
        if self.step == 2:
            job = next((j for j in jobs if json.loads(j["spec"])["revision"] == self.revision), None)
            ready = rec["transcript"] == self.revision
            self.show_speech_content(ready)
            waiting = job and job["state"] in ("Läuft", "Wartet", "Pausiert")
            busy = bool(waiting and self.app.queue_running)
            running = busy and job["state"] == "Läuft" and not ready
            if running:
                if self.speech_progress is None:
                    self.speech_progress = TranscriptionProgress(self.speech_status, self.app)
                    self.speech_progress.status.configure(style="TranscriptionRunning.TLabel")
                self.job_label.pack_forget()
                self.speech_progress.pack(fill="x")
                self.speech_progress.refresh(job)
            elif self.speech_progress is not None:
                self.speech_progress.destroy()
                self.speech_progress = None
                self.job_label.pack(anchor="w", pady=(2, 6))
            text = (
                "Transkript fertig"
                if ready
                else self.job_text(job)
            )
            label = (
                "Weiter zur Namensprüfung"
                if ready
                else "Transkription läuft"
                if running
                else "Transkription wartet"
                if busy
                else "Warteschlange fortsetzen"
                if waiting
                else "Transkription starten"
            )
            self.work_button.configure(text=label, style="TranscriptionRunning.TButton" if running else "GuidePrimary.TButton")
            self.work_button.state(["disabled"] if busy and not ready else ["!disabled"])
        else:
            watched = json.loads(cat.pref(f"geplante-ausgabe:{key}", "[]"))
            current = cat.rows("SELECT * FROM job WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id DESC",
                               (json.dumps(watched),))
            # Laufende Arbeit und Fehler bleiben auch bei langen Warteschlangen sichtbar.
            priority = {"Läuft": 0, "Fehler": 1, "Pausiert": 2, "Wartet": 3}
            visible = sorted(current, key=lambda j: (priority.get(j["state"], 4),
                                                     -j["id"] if j["state"] == "Fertig" else j["id"]))
            if current:
                if self.export_progress is None:
                    self.export_progress = ExportProgress(self, self.app)
                self.export_progress.refresh(current, self.app.queue_running)
                if not self.export_progress.winfo_manager():
                    self.export_progress.pack(before=self.content, fill="x")
            elif self.export_progress:
                self.export_progress.pack_forget()
            lines = []
            for job in visible[:6]:
                name = Path(json.loads(job["spec"])["target"]).name
                lines.append(f"{name} · {self.job_text(job)}")
            text = "\n".join(lines)
            finished = next(
                (
                    j
                    for j in current
                    if j["state"] == "Fertig"
                    and (cat.project.root / json.loads(j["spec"])["target"]).is_file()
                ),
                None,
            )
            finished_ids = tuple(j["id"] for j in jobs if j["state"] == "Fertig")
            if self.update_edit_button and finished_ids != self.edit_finished_ids:
                self.edit_finished_ids = finished_ids
                self.update_edit_button()
            self.finished_job = finished["id"] if finished else None
            self.open_button.state(["!disabled"] if finished else ["disabled"])
        self.job_label.configure(text=text)
        self.timer = self.after(1000, self.poll)

    def job_text(self, job):
        if not job:
            return "Bereit zum Start. Weitere wartende Projektaufträge werden der Reihe nach mitverarbeitet."
        state = job["state"]
        if state == "Fehler":
            return "Fehler · " + job["detail"]
        if state == "Läuft" and not self.app.queue_running:
            return "Unterbrochen oder in einer anderen Instanz aktiv. Zum Wiederaufnehmen die Warteschlange fortsetzen."
        return f"{state} · {job['progress']:.0f} %"

    def speech_action(self):
        rec = self.active()
        rev = self.cat.revision(rec)
        if rec["transcript"] == rev:
            self.go(3)
            return
        if not (rec["sound"] or rec["speech"]):
            raise ValueError("Wähle in Schritt 2 eine Tondatei.")
        self.revision = rev
        self.app.workflow.enqueue(rec["id"], "Transkription", dict(revision=rev))
        self.app.delivery.run()
        self.poll()

    def cut(self, rec):
        self.note(
            "Halte am gewünschten Bild an und klicke auf „Schnittmarke setzen“. "
            "Benenne das Kapitel an der Anfangsmarke. "
            "Bestätige an der Endmarke den vorgeschlagenen Titel. Der fertige Abschnitt erscheint auf der Zeitachse."
        )
        key = rec["id"]
        draft = json.loads(self.cat.pref(f"schnittentwurf:{key}", "[]"))
        values = [clock(rec["position"]), clock(rec["duration"]), ""]
        values[: min(3, len(draft))] = draft[:3]
        self.cut_vars = tuple(tk.StringVar(self, value=v) for v in values)
        a, b, title = self.cut_vars
        chapters = self.cat.chapters(key)
        self.editing_chapter = next(
            (c["id"] for c in chapters if len(draft) > 3 and c["id"] == draft[3]), None
        )
        # Ältere Versionen legten selbst am Aufnahmeende noch einen leeren Folgeentwurf an.
        finish = clock(rec["duration"])
        if draft == [finish, finish, "", None]:
            candidates = [c for c in chapters if clock(c["end"]) == finish]
            if len(candidates) == 1:
                chapter = candidates[0]
                self.editing_chapter = chapter["id"]
                a.set(clock(chapter["start"]))
                title.set(chapter["title"])
        panel = ttk.Frame(self.body)
        panel.pack(fill="both", expand=True)
        audio_key = rec["output"] or key
        source = self.cat.path(key)
        audio = self.cat.path(audio_key)
        audio_duration = self.cat.rows(
            "SELECT CASE WHEN sound THEN duration ELSE 0 END AS duration FROM asset WHERE id=?", (audio_key,)
        )[0]["duration"]
        try:
            cursor = seconds(a.get())
        except ValueError:
            cursor = rec["position"]
        revision = self.cat.revision(rec)

        def confirmed_marks():
            current = self.cat.recording(key)
            if self.cat.revision(current) != revision or (current["output"], current["output_offset"]) != (
                rec["output"],
                rec["output_offset"],
            ):
                raise ValueError(
                    "Die Tonzuordnung hat sich geändert. Bitte den Schnittschritt erneut öffnen."
                )
            return self.cat.rows(
                "SELECT id,start,end,status FROM review_mark WHERE rec=? AND revision=? AND status='Bleep' ORDER BY start",
                (key, revision),
            ) + approved_fillers(self.cat, current)

        player = self.cut_player = CutPreview(
            panel,
            source,
            audio,
            rec["output_offset"],
            audio_duration,
            rec["duration"],
            bool(rec["width"]),
            cursor,
            lambda n, v: transcript.mark_position(min(seconds(v), rec["duration"])) if n == 2 else self.cut_vars[n].set(v),
            confirmed_marks,
        )
        player.pack(side="left", fill="both", expand=True, padx=(0, 12))
        player.highlighted_chapter = self.editing_chapter
        player.timeline_chapters = chapters
        player.draw_chapters()
        tabs = ttk.Notebook(panel)
        tabs.pack(side="right", fill="y")
        side = ttk.Frame(tabs, padding=5)
        tabs.add(side, text="Kapitel")
        for index, (caption, var) in enumerate((("Beginn", a), ("Ende", b))):
            row = bar(side)
            ttk.Label(row, text=caption, width=6).pack(side="left")
            ttk.Entry(row, textvariable=var, width=15).pack(side="left")
            self.button(row, caption + " hier setzen", lambda n=index: player.mark(n))
            self.button(row, "Ansehen", lambda v=var: player.seek(seconds(v.get())))

        def play_range():
            start, end = seconds(a.get()), seconds(b.get())
            self.cat.validate_range(key, start, end)
            player.play(start, end)

        self.button(bar(side), "Ausschnitt abspielen", play_range)
        ttk.Label(side, text="Kapiteltitel").pack(anchor="w")
        title_entry = ttk.Entry(side, textvariable=title, width=36)
        title_entry.pack(fill="x")
        buttons = bar(side)

        def save():
            start, end = seconds(a.get()), seconds(b.get())
            self.editing_chapter = self.cat.add_chapter(key, title.get(), start, end, self.editing_chapter, is_film=False)
            self.save_draft()
            self.draw()
            self.cut_transcript.master.select(0)

        save_button = self.button(
            buttons, "Neues Kapitel speichern" if self.editing_chapter is None else "Änderung speichern", save
        )

        def new():
            nonlocal explicit_boundary
            explicit_boundary = False
            self.editing_chapter = None
            a.set(clock(player.current()))
            b.set(clock(rec["duration"]))
            title.set("")
            save_button.configure(text="Neues Kapitel speichern")
            box.selection_clear(0, "end")
            role_button.state(["disabled"])

        self.button(buttons, "Neuer Ausschnitt", new)
        ttk.Label(side, text="Gespeicherte Kapitel · Doppelklick zum Bearbeiten").pack(
            anchor="w", pady=(8, 0)
        )
        def role_label():
            selected = box.curselection()
            role_button.configure(state="normal" if selected else "disabled",
                                  text="Zurück zu Kapitel" if selected and chapters[selected[0]]["is_film"]
                                  else "Als Film kennzeichnen")

        def change_role():
            i = box.curselection()[0]
            chapter = chapters[i]
            enabled = not chapter["is_film"]
            self.cat.set_chapter_film(key, chapter["id"], enabled)
            chapter["is_film"] = enabled
            box.delete(i)
            box.insert(i, chapter_line(chapter))
            box.selection_set(i)
            role_label()

        def chapter_line(c):
            kind = "Film" if c["is_film"] else "Kapitel"
            return f"{kind} · {clock(c['start'])} – {clock(c['end'])}   {c['title']}"

        role_button = self.film_role_button = self.button(bar(side), "Als Film kennzeichnen", change_role)
        box = self.cut_chapter_list = tk.Listbox(side, height=6, width=42, exportselection=False)
        box.pack(fill="both", expand=True)
        for c in chapters:
            box.insert("end", chapter_line(c))
            if c["id"] == self.editing_chapter:
                box.selection_set("end")
                box.see("end")

        def edit(_):
            if box.curselection():
                c = chapters[box.curselection()[0]]
                self.editing_chapter = c["id"]
                a.set(clock(c["start"]))
                b.set(clock(c["end"]))
                title.set(c["title"])
                player.seek(c["start"])
                save_button.configure(text="Änderung speichern")

        box.bind("<Double-1>", edit)
        box.bind("<<ListboxSelect>>", lambda _: role_label())
        role_label()
        box.bind("<Return>", edit)
        self.cut_save_button = save_button

        def open_mark(marker, next_mark):
            start = marker["start"]
            match = next((c for c in chapters if abs(c["start"] - start) < 0.001), None)
            if match:
                box.selection_clear(0, "end")
                box.selection_set(chapters.index(match))
                edit(None)
            else:
                new()
                a.set(clock(start))
                ends = [c["start"] for c in chapters if c["start"] > start]
                b.set(clock(min([next_mark, *ends])))
                title.set(marker["title"])
                player.seek(start)
            tabs.select(side)

        def marker_moved(previous, point):
            refreshed = self.cat.chapters(key)
            current = next((c for c in refreshed if c["id"] == self.editing_chapter), None)
            for var, edge in ((a, "start"), (b, "end")):
                try:
                    matches = abs(seconds(var.get()) - previous) <= 0.000500001
                except ValueError:
                    matches = False
                if matches and (current is None or current[edge] == point):
                    var.set(clock(point))
            refresh_chapter_list(refreshed)

        def refresh_chapter_list(refreshed):
            chapters[:] = refreshed
            player.draw_chapters()
            box.delete(0, "end")
            for i, c in enumerate(chapters):
                box.insert("end", chapter_line(c))
                if c["id"] == self.editing_chapter:
                    box.selection_set(i)
            role_label()

        explicit_boundary = False

        def chapter_draft():
            if self.editing_chapter is None and not (title.get().strip() or explicit_boundary):
                return None
            bounds = []
            for edge, var in (("start", a), ("end", b)):
                try:
                    bounds.append((edge, seconds(var.get())))
                except ValueError:
                    pass
            return self.editing_chapter, title.get().strip() or "Neues Kapitel", bounds

        transcript = self.cut_transcript = TranscriptCut(
            tabs, CutMarkers(self.cat, key, revision), player, cursor, open_mark, self.button, marker_moved, chapter_draft, self.action
        )
        tabs.add(transcript, text="Transkript & Marken")
        omission_page = OmissionTab(tabs,self.cat,rec,player,self.button,seconds)
        tabs.add(omission_page,text="Passage auslassen")

        tabs.bind("<<NotebookTabChanged>>", lambda _: transcript.refresh_labels()
                  if tabs.select() == str(transcript) else None, add="+")
        self.button(player.transport, "Schnittmarke setzen", lambda: player.mark(2))
        def omit_at_cursor():
            if omission_page.suggest_between(transcript.markers):
                tabs.select(omission_page)
                self.app.set_status("Passage ausgelassen. Mit „Übergang prüfen“ kannst Du den Schnitt anhören.")

        self.button(player.transport, "Passage auslassen …", omit_at_cursor)
        if player.has_video:
            from bleepling.tabs.image_mask_controls import MaskControls
            controls = MaskControls(player, self.cat, rec["id"])
            controls.pack(before=player.message_label, fill="x", pady=2)
        mark_tools = ttk.Notebook(player)
        mark_tools.pack(fill="x", pady=(5, 2))
        overview = ttk.Frame(mark_tools, padding=(4, 2))
        details = ttk.Frame(mark_tools, padding=(4, 2))
        mark_tools.add(overview, text="Marken und Kapitel")
        mark_tools.add(details, text="Abhören und Feinabgleich")
        nav = bar(overview)
        ttk.Label(nav, text="Schnittmarken").pack(side="left", padx=(0, 6))
        transcript.navigation = [
            self.button(nav, "Zur ersten", lambda: transcript.jump_marker(-1, outermost=True)),
            self.button(nav, "Zur vorherigen", lambda: transcript.jump_marker(-1)),
            self.button(nav, "Zur nächsten", lambda: transcript.jump_marker(1)),
            self.button(nav, "Zur letzten", lambda: transcript.jump_marker(1, outermost=True)),
        ]
        def review_fillers():
            if not audio_duration:
                raise ValueError("Bitte zuerst einen Ausgabeton zuordnen.")
            player.pause()
            FillerReview(self, self.cat, rec, revision)

        actions = bar(overview)

        def boundary(index, replace_start=False):
            nonlocal explicit_boundary
            marker = transcript.selected()
            point = marker["start"]
            selected = box.curselection()
            if replace_start and not selected:
                raise ValueError("Wähle zuerst rechts unter „Kapitel“ das gespeicherte Kapitel aus.")
            if index:
                pending = self.editing_chapter is None and bool(title.get().strip() or explicit_boundary)
                choices = [c for c in chapters if c["start"] < point]
                if pending and seconds(a.get()) < point:
                    choices.insert(0, dict(id=None, title=title.get().strip() or "Neues Kapitel", start=seconds(a.get())))
                if not choices:
                    raise ValueError("Wähle zuerst eine frühere Marke als Kapitelanfang.")
                preferred = None if pending else chapters[selected[0]]["id"] if selected else self.editing_chapter
                default = next((i for i,c in enumerate(choices) if c["id"] == preferred), len(choices)-1)
                player.seek(point)
                answer = ChapterEndDialog(tabs, point, choices, default).result
                if not answer:
                    return
                target, name = answer
                cid = target["id"]
                if cid is None:
                    cid = self.cat.add_chapter(key, name, target["start"], point, is_film=False)
                else:
                    self.cat.set_chapter_boundary(key, cid, marker["id"], revision, "end", title=name)
                if target["id"] is None or not pending:
                    explicit_boundary = False
                    self.editing_chapter = cid
                    a.set(clock(target["start"]))
                    b.set(clock(point))
                    title.set(name)
                    save_button.configure(text="Änderung speichern")
                transcript.end_preview_marker = marker["id"]
                player.highlighted_chapter = cid
                refresh_chapter_list(self.cat.chapters(key))
                self.save_draft()
                transcript.refresh_labels()
                transcript.status.set(f"Kapitel „{name}“ gespeichert · {clock(target['start'])} – {clock(point)}")
                self.app.set_status(transcript.status.get())
                return
            if replace_start:
                target = chapters[selected[0]]
                if point >= target["end"]:
                    raise ValueError(f"Die Anfangsmarke muss vor dem Ende von „{target['title']}“ liegen.")
                if abs(point - target["start"]) < 0.0005:
                    self.app.set_status("Diese Marke ist bereits der Kapitelanfang.")
                    return
                if not messagebox.askokcancel(
                    "Kapitelanfang verschieben",
                    f"Kapitel „{target['title']}“\n\nBisheriger Anfang: {clock(target['start'])}"
                    f"\nNeuer Anfang: {clock(point)}\nKapitelende: {clock(target['end'])}"
                    "\n\nDen bisherigen Anfang dieses Kapitels durch die gewählte Marke ersetzen?",
                    parent=self, default="cancel",
                ):
                    return
                point = self.cat.set_chapter_boundary(key, target["id"], marker["id"], revision, "start")
                if self.editing_chapter != target["id"]:
                    self.editing_chapter = target["id"]
                    b.set(clock(target["end"]))
                    title.set(target["title"])
                    save_button.configure(text="Änderung speichern")
                a.set(clock(point))
                transcript.end_preview_marker = None
                refresh_chapter_list(self.cat.chapters(key))
                self.save_draft()
                transcript.refresh_labels()
                transcript.status.set(f"Kapitelanfang für „{target['title']}“ gespeichert · {clock(point)}")
                return
            if point >= rec["duration"]:
                raise ValueError("Der Kapitelanfang muss vor dem Aufnahmeende liegen.")
            player.seek(point)
            suggested = marker["title"] if marker["title"] not in ("Kapitelbeginn", "Schnittmarke") else ""
            pending = self.editing_chapter is None and title.get().strip()
            if pending and abs(seconds(a.get()) - point) > 0.0005 and not messagebox.askokcancel(
                "Neues Kapitel beginnen", f"Den offenen Entwurf „{title.get()}“ durch ein neues Kapitel ersetzen?", parent=self
            ):
                return
            name = simpledialog.askstring("Neues Kapitel beginnen", f"Wie heißt das Kapitel ab {clock(point)}?",
                                          initialvalue=title.get() if pending and seconds(a.get()) == point else suggested,
                                          parent=tabs)
            if name is None:
                return
            if not name.strip():
                raise ValueError("Bitte gib einen Kapiteltitel ein.")
            if self.editing_chapter is not None:
                previous = next(c for c in chapters if c["id"] == self.editing_chapter)
                if (abs(seconds(a.get()) - previous["start"]) > 0.0005
                        or abs(seconds(b.get()) - previous["end"]) > 0.0005
                        or title.get().strip() != previous["title"]):
                    if not messagebox.askokcancel(
                        "Neues Kapitel beginnen",
                        f"Die offenen Änderungen an „{previous['title']}“ speichern und ein neues Kapitel beginnen?",
                        parent=self,
                    ):
                        return
                    self.cat.add_chapter(key, title.get(), seconds(a.get()), seconds(b.get()), previous["id"])
                    refresh_chapter_list(self.cat.chapters(key))
                new()
            b.set(clock(rec["duration"]))
            a.set(clock(point))
            title.set(name.strip())
            explicit_boundary = True
            transcript.end_preview_marker = None
            self.save_draft()
            transcript.refresh_labels()
            self.app.set_status(f"Kapitel „{title.get()}“ begonnen · Wähle als Nächstes die Endmarke.")

        transcript.selection_actions = [
            self.button(actions, "Benennen", transcript.rename),
            self.button(actions, "Neues Kapitel hier beginnen", lambda: boundary(0)),
            self.button(actions, "Als Kapitelende setzen", lambda: boundary(1)),
            self.button(actions, "Löschen", transcript.discard),
        ]
        transcript.replace_start = self.button(bar(side), "Anfang des gewählten Kapitels hierher verlegen",
                                               lambda: boundary(0, replace_start=True))
        transcript.replace_start.master.pack_configure(before=box)
        transcript.selection_actions.append(transcript.replace_start)
        listen = bar(details)
        fine = bar(details)
        transcript.selection_actions.extend((
            self.button(listen, "Ab Marke hören", transcript.hear_start),
            self.button(listen, "Bis Marke hören", transcript.hear_end),
            self.button(fine, "100 ms früher", lambda: transcript.nudge(-0.1)),
            self.button(fine, "50 ms früher", lambda: transcript.nudge(-0.05)),
            self.button(fine, "50 ms später", lambda: transcript.nudge(0.05)),
            self.button(fine, "100 ms später", lambda: transcript.nudge(0.1)),
        ))
        self.button(listen, "Fülllaute prüfen", review_fillers)
        transcript.controls()
        ttk.Label(player, textvariable=transcript.status, wraplength=650).pack(anchor="w")
        if transcript.markers:
            tabs.select(transcript)
        self.primary("Weiter zur Ausgabe", lambda: self.go(5))

    def output(self, rec):
        self.note(
            "Prüfe zuerst eine kurze Stelle aus der gespeicherten Position. Höre den übertönten Namen und achte im Bild auf sichtbare Namen. Danach kannst Du die Aufnahme oder ihre Kapitel ausgeben."
        )
        self.medium = tk.StringVar(
            self, value=self.cat.pref(f"ausgabeart:{rec['id']}", "Video" if rec["width"] else "Audio")
        )
        row = bar(self.body)
        ttk.Label(row, text="Datei erstellen als").pack(side="left", padx=(0, 8))
        ttk.Combobox(
            row,
            state="readonly",
            textvariable=self.medium,
            values=("Video", "Audio") if rec["width"] else ("Audio",),
            width=12,
        ).pack(side="left")
        self.output_controls(row)
        removed = omissions(self.cat,rec["id"])
        if removed:
            seconds_removed = sum(r["end"]-r["start"] for r in removed)
            self.note(f"Auslassungen in dieser Aufnahme: {len(removed)} · {clock(seconds_removed)}. "
                      "Jeder Film überspringt die darin liegenden Passagen.")
        if approved_fillers(self.cat, rec):
            self.note("Du erhältst zwei Dateien je Ausgabe: mit Fülllauten und mit den bestätigten Stellen stummgeschaltet. Beide enthalten die bestätigten Namens-Bleeps.")
        self.job_label = ttk.Label(self.body, wraplength=900)
        self.job_label.pack(anchor="w", pady=4)
        self.queue_tools()
        self.open_button = self.button(bar(self.body), "Fertige Ausgabe abspielen", self.open_finished)
        self.primary("Prüfmuster erstellen (bis 1 Minute)", lambda: self.export("Prüfmuster (1 Minute)", choose_files=True))
        self.button(self.footer, "Ganze Aufnahme ausgeben", lambda: self.export("Aufnahme", choose_files=True))
        self.edit_finished_ids = ()
        self.update_edit_button = None
        self.chapter_picker = None
        sections = self.cat.chapters(rec["id"])
        chapters = [c for c in sections if c["is_film"]]
        if sections and not chapters:
            self.note("„Ganze Aufnahme ausgeben“ erstellt einen Film mit den gespeicherten Kapiteln. Für einzelne Filme wähle in Schritt 5 „Als Film kennzeichnen“.")
        if chapters:
            ttk.Label(
                self.body,
                text="Je Film eine Datei · Strg+Klick für mehrere Filme · Doppelklick zum Umbenennen",
            ).pack(anchor="w")
            panel = bar(self.body)
            panel.columnconfigure(0, weight=1, uniform="films")
            panel.columnconfigure(1, weight=1, uniform="films")
            row = ttk.Frame(panel)
            row.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
            preview = FilmPreview(panel, self, rec, removed)
            preview.grid(row=0, column=1, sticky="nw")
            self.chapter_picker = tk.Listbox(
                row, selectmode="extended", exportselection=False, height=min(6, len(chapters)), width=38
            )
            scroll = ttk.Scrollbar(row, command=self.chapter_picker.yview)
            self.chapter_picker.configure(yscrollcommand=scroll.set)
            row.columnconfigure(0, weight=1)
            self.chapter_picker.grid(row=0, column=0, sticky="new")
            scroll.grid(row=0, column=1, sticky="ns")
            self.chapter_ids = [c["id"] for c in chapters]
            def film_line(chapter):
                card = assignment(self.cat, rec["id"], chapter["id"])
                suffix = f"   · Karte je {card['seconds']:g} s" if card else ""
                return f"{clock(chapter['start'])} – {clock(chapter['end'])}   {chapter['title']}{suffix}"

            film_rows = tk.StringVar(self, value=[film_line(c) for c in chapters])
            self.chapter_picker.configure(listvariable=film_rows)
            selection = self.cat.pref(f"ausgabekapitel:{rec['id']}")
            selected = set(json.loads(selection)) if selection else set(self.chapter_ids)
            for i, chapter in enumerate(self.chapter_ids):
                if chapter in selected:
                    self.chapter_picker.selection_set(i)

            card_status = tk.StringVar(row)
            def selected_output():
                indices = self.chapter_picker.curselection()
                if len(indices) != 1 or not rec["width"]:
                    return None
                spec = completed_films(self.cat, rec, chapters).get(chapters[indices[0]]["id"])
                if spec:
                    return self.cat.project.root / spec["target"]

            def edit_output():
                path = selected_output()
                if path:
                    tab = self.app.targeted_edit_tab
                    tab.select_export(path)
                    self.app.show_tool("Fertigen Film nachbearbeiten", tab)

            edit_button = ttk.Button(panel, text="Fertigen Film nachbearbeiten …", command=edit_output)
            def update_edit_button():
                if selected_output():
                    edit_button.grid(row=1, column=1, sticky="nw", pady=3)
                else:
                    edit_button.grid_remove()
            self.update_edit_button = update_edit_button
            def preview_selection(_event=None):
                indices = self.chapter_picker.curselection()
                anchor = self.chapter_picker.index("anchor")
                index = anchor if anchor in indices else next(iter(indices), None)
                preview.select(chapters[index] if index is not None else None)
                update_edit_button()
                if len(indices) == 1:
                    card = assignment(self.cat, rec["id"], chapters[index]["id"])
                    card_status.set(f"Eigene Titelkarte · Anfang und Ende je {card['seconds']:g} Sekunden"
                                    if card else "Titelkarte offen · Projektvorlage als Vorschlag")
                else:
                    card_status.set("Für die Titelkarte einen einzelnen Film auswählen.")

            self.chapter_picker.bind("<<ListboxSelect>>", preview_selection)
            preview_selection()

            def rename(index):
                chapter = chapters[index]
                title = simpledialog.askstring("Film umbenennen", "Titel für Film und Abschnitt",
                                               initialvalue=chapter["title"], parent=self)
                if title is None:
                    return
                self.cat.rename_chapter(rec["id"], chapter["id"], title)
                chapter["title"] = title.strip()
                lines = list(self.chapter_picker.get(0, "end"))
                lines[index] = film_line(chapter)
                film_rows.set(lines)
                if preview.chapter_id == chapter["id"]:
                    preview.select(chapter)
                self.app.set_status(f"Filmtitel gespeichert: {chapter['title']}")

            def rename_selected():
                selected = self.chapter_picker.curselection()
                if len(selected) != 1:
                    raise ValueError("Bitte einen einzelnen Film zum Umbenennen auswählen.")
                rename(selected[0])

            def double_click(event):
                index = self.chapter_picker.nearest(event.y)
                bounds = self.chapter_picker.bbox(index)
                if bounds and bounds[1] <= event.y < bounds[1] + bounds[3]:
                    self.action(lambda: rename(index))
                return "break"

            self.chapter_picker.bind("<Double-Button-1>", double_click)
            ttk.Button(row, text="Film umbenennen …", command=lambda: self.action(rename_selected)).grid(
                row=1, column=0, sticky="nw", pady=4)
            def edit_card():
                selected = self.chapter_picker.curselection()
                if len(selected) != 1:
                    raise ValueError("Bitte einen einzelnen Film für die Titelkarte auswählen.")
                edit_film_card(self, rec, chapters[selected[0]])
                film_rows.set([film_line(c) for c in chapters])
                preview_selection()
            if rec["width"]:
                ttk.Button(row, text="Titelkarte für diesen Film …", command=lambda: self.action(edit_card)).grid(
                    row=2, column=0, sticky="nw")
                ttk.Label(row, textvariable=card_status, wraplength=390).grid(row=3,column=0,sticky="nw",pady=4)
            def review_text():
                from bleepling.tabs.film_transcript_review import FilmTranscriptReview
                indices = self.chapter_picker.curselection()
                if len(indices) != 1:
                    raise ValueError("Bitte einen einzelnen Film für die Textprüfung auswählen.")
                FilmTranscriptReview(self, rec, chapters[indices[0]])
            ttk.Button(row, text="Fertiges Transkript prüfen …", command=lambda: self.action(review_text)).grid(
                row=4, column=0, sticky="nw", pady=4)
            actions = bar(self.body)
            self.button(actions, "Markierte Filme ausgeben", lambda: self.export("Kapitel", choose_files=True)).configure(
                style="FilmExport.TButton")
            self.button(actions, "Text exportieren …", self.export_learning)
            self.button(
                actions,
                "Ausgabeordner öffnen",
                lambda: os.startfile(self.cat.export_folder(rec, self.medium.get())),
            )
        self.button(self.footer, "Andere Aufnahme wählen", lambda: self.go(0))
        self.poll()

    def export_learning(self):
        rec = self.active()
        ids = set(self.selected_chapters())
        films = [c for c in self.cat.chapters(rec["id"]) if c["is_film"] and c["id"] in ids]
        if not films:
            raise ValueError("Wähle mindestens einen Film aus.")
        folder = filedialog.askdirectory(parent=self, title="Zielordner für die HTML-Texte wählen")
        if folder:
            store = CutMarkers(self.cat, rec["id"], self.cat.revision(rec))
            target = export_readings(store, films, folder)
            messagebox.showinfo("Text exportieren", f"{len(films)} HTML-Datei(en) gespeichert in\n{target}",
                                parent=self)

    def selected_chapters(self):
        return (
            [self.chapter_ids[i] for i in self.chapter_picker.curselection()]
            if self.chapter_picker is not None
            else []
        )

    def export(self, scope, *, choose_files=False):
        delivery = self.app.delivery
        delivery.scope.set(scope)
        delivery.mode.set(self.medium.get())
        chapter_ids = None
        if scope == "Kapitel":
            chapter_ids = set(self.selected_chapters())
            if not chapter_ids and not choose_files:
                raise ValueError("Bitte mindestens ein Kapitel zur Ausgabe auswählen.")
        jobs = delivery.plan(chapter_ids, choose_files=choose_files)
        if jobs:
            self.cat.remember(f"geplante-ausgabe:{self.active()['id']}", json.dumps(jobs))
            delivery.run()
            self.poll()

    def open_finished(self):
        delivery = self.app.delivery
        delivery.refresh()
        delivery.tree.selection_set(str(self.finished_job))
        delivery.open_output(preview=True)
