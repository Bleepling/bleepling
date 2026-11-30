"""The primary project, review and delivery workspaces."""

import json
import os
import re
from bleepling.utils.window_placement import AnchoredDialog
import tkinter as tk
from collections import defaultdict
from pathlib import Path
from threading import Event
from tkinter import filedialog, messagebox, simpledialog, ttk

from bleepling.services.fillers import approved_fillers
from bleepling.services.audio_excerpt import excerpt, listen, peaks
from bleepling.services.name_recheck import discover, local_models, save_new, timed_words
from bleepling.services.person_names import (
    MODEL_VERSION,
    apply_plan,
    proposals,
    update_plan,
)
from bleepling.services.recordings import pc_exclusions, review_name, stamp
from bleepling.services.time_service import format_time_point as clock
from bleepling.services.time_service import parse_time_point
from bleepling.services.omissions import omissions, kept_ranges
from bleepling.tabs.export_files import pick_outputs
from bleepling.tabs.exclusion_suggestions import ExclusionSuggestions
from bleepling.tabs.film_cards import assignment, card_path
from bleepling.tabs.output_settings import output_settings
from bleepling.tabs.sound_choice import SoundChoice
from bleepling.utils.background import run_background


def seconds(value):
    point = parse_time_point(value)
    return point.seconds if point else float(value.replace(",", "."))


def bar(parent):
    frame = ttk.Frame(parent)
    frame.pack(fill="x", pady=4)
    return frame


def table(parent, columns, height=10):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True)
    names = [c[0] for c in columns]
    tree = ttk.Treeview(frame, columns=names, show="headings", height=height)
    for name, width in columns:
        tree.heading(name, text=name)
        tree.column(name, width=width, minwidth=45)
    scroll = ttk.Scrollbar(frame, command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)
    return tree


class Workspace(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app = app
        self.playback_cancel = Event()
        self.bind("<Unmap>", lambda e: self.playback_cancel.set() if e.widget is self else None, add="+")

    @property
    def cat(self):
        return self.app.catalogue

    def action(self, function):
        try:
            return function()
        except Exception as exc:
            self.app.set_status(str(exc))
            messagebox.showerror("Bleepling", str(exc), parent=self)

    def button(self, parent, label, function):
        button = ttk.Button(parent, text=label, command=lambda: self.action(function))
        button.pack(side="left", padx=(0, 6))
        return button

    def work(self, function, done):
        cat = self.cat

        def ready(future):
            if cat is self.cat:
                self.action(lambda: done(future.result()))

        run_background(self, function, ready)

    def manage_exclusions(self, done=None):
        if not self.cat:
            raise ValueError("Bitte zuerst ein Projekt öffnen.")
        cat = self.cat
        previous = cat.project_exclusions()
        pc_previous = pc_exclusions()
        dialog = AnchoredDialog(self, kind="recording_tabs.manage_exclusions")
        dialog.title("Namensausschlüsse bearbeiten")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            wraplength=470,
            text="Wähle, wo die angehakten Vorschläge gelten sollen. Bereits gespeicherte Namen "
                 "kannst Du im jeweiligen Reiter bearbeiten. Ein Name pro Zeile.",
        ).pack(anchor="w", pady=(0, 8))
        scopes = ttk.Notebook(frame)
        scopes.pack(fill="x")
        def name_editor(scope, labels):
            field = tk.Text(scopes, width=55, height=4, wrap="none")
            scopes.add(field,text=scope)
            field.insert("1.0","\n".join(labels))
            return field
        editor = name_editor("Dieses Projekt", previous)
        pc_editor = name_editor("Alle Projekte auf diesem PC", pc_previous)
        scopes.select(editor)
        suggestions = ExclusionSuggestions(frame, cat)
        suggestions.pack(fill="both", expand=True, pady=6)
        buttons = bar(frame)

        def save():
            names = editor.get("1.0", "end-1c").splitlines()
            pc_names = pc_editor.get("1.0", "end-1c").splitlines()
            target = pc_names if scopes.select() == str(pc_editor) else names
            target.extend(suggestions.selected.values())
            cat.save_exclusions(previous, names, pc_changes=(pc_previous, pc_names) if pc_names != pc_previous else None)
            dialog.destroy()
            if done:
                done()
            self.app.set_status("Namensausschlüsse gespeichert.")

        self.button(buttons, "Speichern", save)
        self.button(buttons, "Abbrechen", dialog.destroy)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        return dialog

    def output_controls(self, row):
        self.button(row, "Ausgabeeinstellungen …", lambda: output_settings(self))
        self.button(row, "Gemeinsame Vorlage gestalten …", lambda: self.app.show_tool("Titelkarten gestalten", self.app.titlecards_tab))

    def active(self):
        if not self.cat:
            raise ValueError("Bitte zuerst ein Projekt öffnen.")
        key = self.cat.pref("active")
        if not key:
            raise ValueError("Bitte eine Aufnahme in der Projektübersicht auswählen.")
        return self.cat.recording(int(key))

    def queue_speech(self, keys):
        for key in keys:
            rec = self.cat.recording(key)
            if not (rec["speech"] or rec["sound"]):
                raise ValueError("Bitte zuerst eine Sprachspur zuordnen.")
            self.app.workflow.enqueue(key, "Transkription", dict(revision=self.cat.revision(rec)))
        self.app.notebook.select(self.app.delivery)

    def preview(self, path, offset, start, duration, marks=(), speed=1, repeat=False):
        self.playback_cancel.set()
        cancel = self.playback_cancel = Event()
        self.app.set_status("Hörprobe mit Bleep …" if marks else "Originalton wird abgespielt …")
        self.work(
            lambda: listen(excerpt(path, offset, start, duration, marks), speed, repeat, cancel),
            lambda _: None if cancel.is_set() else self.app.set_status("Hörprobe beendet."),
        )


class Overview(Workspace):
    def __init__(self, master, app):
        super().__init__(master, app)
        row = bar(self)
        self.button(row, "Projekt öffnen", app.project_tab.open_project)
        self.button(row, "Neues Projekt", app.project_tab.create_project)
        self.button(row, "Dateien hinzufügen", lambda: self.import_media(False))
        self.button(row, "Ordner hinzufügen", lambda: self.import_media(True))
        self.copy = tk.BooleanVar()
        ttk.Checkbutton(row, text="Ins Projekt kopieren", variable=self.copy).pack(side="left")
        self.button(row, "Fehlende Dateien verbinden", self.relink)
        self.summary = ttk.Label(self, text="Öffne ein Projekt oder lege eines an.")
        self.summary.pack(anchor="w", pady=8)
        self.tree = table(
            self,
            [
                ("Tag", 88),
                ("Aufnahme", 190),
                ("Dauer", 95),
                ("Format", 120),
                ("Sprachspur", 150),
                ("Ausgabeton", 150),
                ("Stand", 130),
                ("Position", 94),
            ],
        )
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        self.tree.bind("<Double-1>", lambda _: app.show_tool("Projektweite Namensprüfung", app.review))
        row = bar(self)
        self.button(row, "Tag und Ton zuordnen", self.configure_record)
        self.button(row, "Tag für Auswahl", self.set_day)
        self.button(row, "Auswahl transkribieren", lambda: self.queue_speech(self.keys()))
        self.button(row, "Bearbeitung fortsetzen", lambda: app.show_tool("Projektweite Namensprüfung", app.review))
        self.button(row, "Projektordner einlesen", self.discover)
        self.button(row, "Audiodatei als Aufnahme", self.audio_record)

    def keys(self):
        ids = list(map(int, self.tree.selection()))
        if not ids:
            raise ValueError("Bitte mindestens eine Aufnahme auswählen.")
        return ids

    def set_day(self):
        keys = self.keys()
        day = simpledialog.askstring(
            "Tag für Auswahl", f"Veranstaltungstag für {len(keys)} Aufnahme(n)", parent=self
        )
        if day is not None:
            with self.cat.connection() as db:
                db.executemany("UPDATE recording SET day=? WHERE id=?", ((day.strip(), key) for key in keys))
            self.refresh()

    def selected(self, event=None):
        keys = self.tree.selection()
        if self.cat and keys and self.app.notebook.select() == str(self):
            self.cat.remember("active", self.tree.focus() if self.tree.focus() in keys else keys[0])

    def discover(self):
        if self.cat:
            cat = self.cat
            self.work(cat.discover, self.imported)

    def imported(self, errors):
        self.refresh()
        if self.app.showing_step() and self.app.guide.step == 0:
            self.app.guide.refresh()
        self.app.set_status(
            "Projektmedien eingelesen." if not errors else "Einlesen: " + " · ".join(errors[:3])
        )

    def import_media(self, folder):
        if not self.cat:
            raise ValueError("Bitte zuerst ein Projekt öffnen.")
        cat, copy = self.cat, self.copy.get()
        selected = (
            filedialog.askdirectory(parent=self) if folder else filedialog.askopenfilenames(parent=self)
        )
        if not selected:
            return

        def collect():
            errors = []
            paths = list(Path(selected).rglob("*")) if folder else map(Path, selected)
            for path in paths:
                if path.is_file():
                    try:
                        cat.add(path, copy)
                    except Exception as exc:
                        errors.append(f"{path.name} · {exc}")
            return errors

        self.work(collect, self.imported)

    def relink(self):
        cat = self.cat
        if cat:
            directory = filedialog.askdirectory(parent=self)
            if directory:
                self.work(
                    lambda: cat.relink(directory),
                    lambda n: (self.refresh(), self.app.set_status(f"{n} Dateien verbunden.")),
                )

    def refresh(self):
        previous = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        if not self.cat:
            self.summary.configure(text="Öffne ein Projekt oder lege eines an.")
            return
        rows = self.cat.recordings()
        audio = {a["id"]: Path(a["path"]).name for a in self.cat.audio()}
        key = self.cat.pref("active")
        for r in rows:
            try:
                rev = self.cat.revision(r)
                state = (
                    "Bereit zur Prüfung"
                    if r["transcript"] == rev
                    else "Neu transkribieren"
                    if r["transcript"]
                    else "Eingelesen"
                )
                if r["transcript"] == rev:
                    count = self.cat.rows(
                        "SELECT count(*) AS n FROM review_mark WHERE rec=? AND revision=? AND status='Offen'",
                        (r["id"], rev),
                    )[0]["n"]
                    state = f"{count} offen" if count else "Prüfung möglich"
                    if (
                        r["last_output"]
                        and (self.cat.project.root / r["last_output"]).is_file()
                        and self.cat.path(r["output"] or r["id"]).is_file()
                    ):
                        state = (
                            "Ausgabe vorhanden"
                            if self.app.workflow.export_state(r["id"]) == r["rendered"]
                            else "Ausgabe veraltet"
                        )
                if not self.cat.path(r["output"] or r["id"]).exists():
                    state = "Ausgabeton fehlt"
            except OSError:
                state = "Quelle fehlt"
            orig = "Originalton" if r["sound"] else "Kein Ton"
            self.tree.insert(
                "",
                "end",
                iid=str(r["id"]),
                values=(
                    r["day"] or "Ohne Tag",
                    Path(r["path"]).name,
                    clock(r["duration"]),
                    f"{r['width']}×{r['height']} {r['codec']}" if r["width"] else "Audio",
                    audio.get(r["speech"], orig),
                    audio.get(r["output"], orig),
                    state,
                    clock(r["position"]),
                ),
            )
        self.summary.configure(
            text=f"{self.cat.project.name}   ·   {len(rows)} Aufnahmen   ·   {clock(sum(r['duration'] for r in rows))} Gesamtzeit"
        )
        if rows:
            key = key if key and self.tree.exists(key) else str(rows[0]["id"])
            self.tree.selection_set(
                [k for k in previous if self.tree.exists(k)] if key in previous else [key]
            )
            self.tree.focus(key)
            self.cat.remember("active", key)

    def audio_record(self):
        if not self.cat:
            return
        paths = filedialog.askopenfilenames(
            parent=self, filetypes=[("Audio", "*.wav *.m4a *.mp3 *.aac *.flac *.ogg")]
        )
        cat, copy = self.cat, self.copy.get()

        def collect():
            for path in paths:
                key = cat.add(path, copy)
                cat.change("INSERT OR IGNORE INTO recording(id) VALUES(?)", (key,))
            return []

        if paths:
            self.work(collect, self.imported)

    def configure_record(self):
        rec = self.active()
        cat, key = self.cat, rec["id"]
        win = AnchoredDialog(self, kind="recording_tabs.configure_record")
        win.title("Tag und Ton zuordnen")
        win.transient(self.winfo_toplevel())
        win.grab_set()
        frame = ttk.Frame(win, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=Path(rec["path"]).name, font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, columnspan=4, sticky="w"
        )
        day = tk.StringVar(win, value=rec["day"])
        ttk.Label(frame, text="Veranstaltungstag (freiwillig)").grid(row=1, column=0, sticky="w", pady=8)
        ttk.Entry(frame, textvariable=day).grid(row=1, column=1, sticky="w")
        choice = SoundChoice(frame, cat, rec)
        choice.grid(row=2, column=0, columnspan=4, sticky="ew")

        def save():
            if choice.save(day.get()):
                cat.remember(f"tonentwurf:{key}", "")
                self.refresh()
                win.destroy()

        row = ttk.Frame(frame)
        row.grid(row=3, column=0, columnspan=4, sticky="e", pady=8)
        fields = [day, *choice.draft_fields()]
        initial = [var.get() for var in fields]

        def close():
            if [var.get() for var in fields] != initial:
                answer = messagebox.askyesnocancel(
                    "Tonwahl schließen", "Änderungen an Tag und Ton speichern?", parent=win, default="yes"
                )
                if answer is None:
                    return
                if answer:
                    self.action(save)
                    return
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", close)
        self.button(row, "Speichern", save)
        self.button(row, "Abbrechen", win.destroy)


class Review(Workspace):
    def __init__(self, master, app, guided=False):
        super().__init__(master, app)
        self.guided = guided
        self.position_record = None
        self.title = ttk.Label(
            self, text="Aufnahme in der Projektübersicht wählen.", font=("Segoe UI", 13, "bold")
        )
        self.title.pack(anchor="w")
        row = bar(self)
        self.query = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.query, width=30)
        entry.pack(side="left")
        entry.bind("<Return>", lambda _: self.action(self.search))
        self.button(row, "In Aufnahme suchen" if guided else "Projektweit suchen", self.search)
        self.button(row, "Treffer dieser Aufnahme", self.show_marks)
        self.searching = False
        self.groups = {}
        self.open_only = tk.BooleanVar(self, value=guided)
        self.grouped = tk.BooleanVar(self, value=guided)
        self.reanalyse_button = self.button(row, "Namensvorschläge aktualisieren", self.reanalyse)
        self.button(row, "Ausschlussliste …", lambda: self.manage_exclusions(self.show_marks))
        options = bar(self)
        ttk.Checkbutton(
            options, text="Nur offene Vorschläge", variable=self.open_only, command=self.reload
        ).pack(side="left")
        ttk.Checkbutton(
            options, text="Gleiche Schreibweisen bündeln", variable=self.grouped, command=self.reload
        ).pack(side="left", padx=8)
        self.button(options, "Vorherige Stelle", lambda: self.move(-1))
        self.button(options, "Nächste Stelle", lambda: self.move(1))
        self.button(options, "Name im Projekt ausschließen", self.exclude_selected)
        checks = bar(self)
        self.button(checks, "Übersehene Namen suchen …", self.additional_review)
        self.batch_only = tk.BooleanVar(self)
        ttk.Checkbutton(checks, text="Nur letzte Nachprüfung", variable=self.batch_only,
                        command=self.show_batch).pack(side="left")
        self.tree = table(
            self,
            [("Aufnahme", 170), ("Von", 95), ("Bis", 95), ("Wort / Treffer", 200), ("Entscheidung", 100)],
            4 if guided else 8,
        )
        self.tree.column("#0", width=105, minwidth=55, stretch=False)
        self.tree.heading("#0", text="Vorkommen")
        self.context_text = tk.StringVar(self)
        ttk.Label(self, textvariable=self.context_text, wraplength=1000, justify="left").pack(
            anchor="w", pady=3
        )
        self.items = {}
        self.last_selection = None
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.action(self.select))
        self.tree.bind("<Double-1>", self.double_click)
        for sequence, command in (
            ("<space>", lambda: self.hear_selected(False)),
            ("<Shift-space>", lambda: self.hear_selected(True)),
            ("<Escape>", self.playback_stop),
            ("<Down>", lambda: self.move(1)),
            ("<Up>", lambda: self.move(-1)),
            ("<Key-b>", lambda: self.decide("Bleep")),
            ("<Key-e>", lambda: self.decide("Erlaubt")),
            ("<Control-z>", self.undo),
        ):
            self.tree.bind(sequence, lambda _, fn=command: self.key_action(fn))
        row = bar(self)
        labels = {"Bleep": "Namen übertönen", "Erlaubt": "Hörbar lassen", "Offen": "Erneut prüfen"}
        for status in labels:
            self.button(
                row, labels[status] if guided else "Auswahl " + status, lambda s=status: self.decide(s)
            )
        self.button(row, "Rückgängig", self.undo)
        controls = self
        if guided:
            self.button(row, "Gespeicherten Stand hören", lambda: self.play(False))
            self.button(row, "Bleep für diese Stelle anhören", lambda: self.play(True))
            controls = ttk.Frame(self)

            def toggle():
                if controls.winfo_manager():
                    controls.pack_forget()
                    more.configure(text="Wortgrenzen und Hörtempo anzeigen")
                else:
                    controls.pack(fill="x")
                    more.configure(text="Wortgrenzen und Hörtempo ausblenden")

            options = bar(self)
            self.button(options, "Kontext hören (je 10 s davor und danach)", self.play_context)
            more = self.button(options, "Wortgrenzen und Hörtempo anzeigen", toggle)
        self.start, self.end = tk.StringVar(value="0"), tk.StringVar(value="1")
        self.label = tk.StringVar(value="Manuelle Markierung")
        row = bar(controls)
        for caption, var, w in (
            ("Von", self.start, 13),
            ("Bis", self.end, 13),
            ("Bezeichnung", self.label, 24),
        ):
            ttk.Label(row, text=caption).pack(side="left")
            ttk.Entry(row, textvariable=var, width=w).pack(side="left", padx=4)
        self.button(row, "Bereich bleepen", self.manual)
        if not guided:
            self.button(row, "Kapitel anlegen", self.chapter)
        self.button(row, "Position speichern", self.save_position)
        self.canvas = tk.Canvas(controls, height=75, highlightthickness=1)
        self.canvas.pack(fill="x", pady=4)
        self.window = None
        self.canvas.bind("<Button-1>", lambda e: self.drag(e, True))
        self.canvas.bind("<ButtonRelease-1>", lambda e: self.drag(e, False))
        row = bar(controls)
        self.button(row, "Wellenform ab Von", self.wave)
        if not guided:
            self.button(row, "Gespeicherten Stand hören", lambda: self.play(False))
            self.button(row, "Bleep für diese Stelle anhören", lambda: self.play(True))
        self.button(row, "Unbearbeiteten Originalton hören", lambda: self.play(False, original=True))
        self.speed = tk.StringVar(value="1")
        ttk.Label(row, text="Tempo").pack(side="left")
        ttk.Combobox(
            row, textvariable=self.speed, values=["0.75", "1", "1.25", "1.5"], width=5, state="readonly"
        ).pack(side="left")
        self.repeat = tk.BooleanVar()
        ttk.Checkbutton(row, text="Zweimal hören", variable=self.repeat).pack(side="left")

    def key_action(self, command):
        self.action(command)
        return "break"

    def playback_stop(self):
        self.playback_cancel.set()
        self.app.set_status("Hörprobe gestoppt.")

    def hear_selected(self, bleep):
        selected = self.selected_ids()
        if selected:
            self.select()
            self.play(bleep)

    def double_click(self, event):
        row = self.tree.identify_row(event.y)
        region = self.tree.identify_region(event.x, event.y)
        if row and region in ("tree", "cell"):
            self.focus_row(row)
            if row in self.groups:
                self.tree.item(row, open=True)
            self.action(lambda: self.hear_selected(False))
            return "break"

    def exclude_selected(self):
        names = {self.items[i][2]["label"] for i in self.selected_ids()}
        if not names:
            raise ValueError("Bitte zuerst den auszuschließenden Namen auswählen.")
        self.cat.add_exclusions(names)
        self.show_marks()
        self.tree.focus_set()
        self.app.set_status(
            "Schreibweise im Projekt ausgeschlossen. Unter „Ausschlussliste“ kannst Du sie wieder zulassen."
        )

    def clear(self):
        self.items.clear()
        self.last_selection = None
        self.groups.clear()
        self.context_text.set("")
        self.tree.configure(show="tree headings" if self.grouped.get() else "headings")
        self.tree.delete(*self.tree.get_children())
        self.canvas.delete("all")
        self.window = None

    def insert(self, rec, rev, mark, parent=""):
        id_ = self.tree.insert(
            parent,
            "end",
            values=(
                Path(rec["path"]).name,
                clock(mark["start"]),
                clock(mark["end"]),
                mark["label"],
                mark["status"],
            ),
        )
        self.items[id_] = (rec["id"], rev, mark)

    def display(self, rows):
        if not self.grouped.get():
            for rec, rev, m in rows:
                self.insert(rec, rev, m)
            return
        groups = defaultdict(list)
        for rec, rev, m in rows:
            groups[(rec["id"], m["label"].casefold())].append((rec, rev, m))
        for group in sorted(groups.values(), key=lambda g: (-len(g), g[0][2]["label"].casefold())):
            rec, _, first = group[0]
            if len(group) == 1:
                self.insert(*group[0])
                continue
            parent = self.tree.insert(
                "",
                "end",
                text=f"{len(group)} Stellen",
                values=(Path(rec["path"]).name, "", "", first["label"], "Gruppe"),
            )
            for row in group:
                self.insert(*row, parent=parent)
            self.groups[parent] = self.tree.get_children(parent)

    def selected_ids(self):
        ids = {}
        for i in self.tree.selection():
            for child in self.groups.get(i, (i,)):
                if child in self.items:
                    ids[child] = None
        return list(ids)

    def focus_row(self, i):
        if i:
            self.tree.selection_set(i)
            self.tree.focus(i)
            self.tree.see(i)
            self.select()

    def move(self, direction):
        rows = list(self.items)
        selection = self.selected_ids()
        if rows:
            index = rows.index(selection[0]) if selection else (-1 if direction > 0 else len(rows))
            self.focus_row(rows[max(0, min(len(rows) - 1, index + direction))])

    def show_batch(self):
        self.query.set("")
        self.refresh()

    def show_marks(self):
        self.batch_only.set(False)
        self.query.set("")
        self.refresh()

    def reload(self):
        if self.searching:
            self.search()
        else:
            self.refresh()

    def additional_review(self):
        rec = self.active()
        cat, key = self.cat, rec["id"]
        rev = cat.revision(rec)
        if rev != rec["transcript"]:
            raise ValueError("Zuerst das aktuelle Transkript fertigstellen.")
        markers = cat.rows("SELECT start,title FROM cut_marker WHERE rec=? AND revision=? AND dismissed=0 "
                           "ORDER BY start,id", (key, rev))
        dialog = AnchoredDialog(self, kind="recording_tabs.additional_review")
        dialog.title("Übersehene Namen suchen")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Welchen Teil der Aufnahme möchtest Du prüfen?").pack(anchor="w")
        choices = ["1 Minute um die aktuelle Abspielposition"] + [
            f"{clock(m['start'])}  ·  {m['title']}" for m in markers] + ["Gesamte Aufnahme"]
        area = ttk.Combobox(frame, state="readonly", values=choices, width=62)
        area.pack(fill="x", pady=4)
        area.current(0)
        ttk.Label(frame, text="Bei einer Schnittmarke prüft Bleepling je 30 Sekunden davor und danach.").pack(anchor="w")
        ttk.Label(frame, text="Zusätzliche Kontextprüfung mit lokalem Ollama").pack(anchor="w", pady=(12,0))
        off = "Ohne Sprachmodell"
        engine = ttk.Combobox(frame, state="readonly", values=[off])
        engine.pack(fill="x")
        engine.current(0)
        engine.state(["disabled"])
        status = tk.StringVar(dialog, "Die Standardprüfung läuft ohne Ollama.")
        ttk.Label(frame, textvariable=status, wraplength=475).pack(anchor="w", pady=6)
        buttons = bar(frame)
        cancel = Event()

        def close():
            cancel.set()
            dialog.destroy()

        dialog.protocol("WM_DELETE_WINDOW", close)

        def check():
            if cancel.is_set():
                raise ValueError("Nachprüfung abgebrochen.")

        def start():
            index = area.current()
            bounds = None
            if index != len(choices)-1:
                point = rec["position"] if index == 0 else markers[index-1]["start"]
                bounds = (max(0, point-30), point+30)
            model = engine.get() if engine.current() > 0 else None
            for widget in (area, engine, activate, go):
                widget.state(["disabled"])
            status.set("Prüfung läuft. Neue Vorschläge erscheinen anschließend als offene Fundstellen.")

            def ready(future):
                if cancel.is_set() or not dialog.winfo_exists():
                    return
                if self.cat is not cat or str(key) != cat.pref("active"):
                    close()
                    return
                try:
                    ids = save_new(cat, key, rev, bounds, future.result())
                except Exception as exc:
                    status.set(str(exc))
                    for widget in (area, activate, go):
                        widget.state(["!disabled"])
                    if model:
                        engine.state(["!disabled"])
                    return
                close()
                if ids:
                    self.open_only.set(True)
                    self.batch_only.set(True)
                    self.show_batch()
                message = (f"{len(ids)} neue offene Fundstellen." if ids else
                           "Keine zusätzlichen Fundstellen in diesem Bereich.")
                self.app.set_status(message)
                messagebox.showinfo("Nachprüfung abgeschlossen", message, parent=self)

            run_background(self.winfo_toplevel(), lambda: discover(cat,key,rev,bounds,model,check), ready)

        go = self.button(buttons, "Prüfung starten", start)
        def load_models():
            activate.state(["disabled"])
            go.state(["disabled"])
            status.set("Verfügbare lokale Ollama-Modelle werden abgefragt …")
            run_background(self.winfo_toplevel(), local_models, models_ready)

        activate = self.button(buttons, "Ollama-Modelle anzeigen …", load_models)
        self.button(buttons, "Schließen / abbrechen", close)

        def models_ready(future):
            if cancel.is_set() or not dialog.winfo_exists():
                return
            go.state(["!disabled"])
            try:
                models = future.result()
            except Exception:
                models = []
            activate.state(["!disabled"])
            engine.configure(values=[off, *models])
            engine.current(0)
            if models:
                engine.state(["!disabled"])
                status.set("Optional: Wähle für diesen Durchlauf ein Modell. Die Voreinstellung ist ohne Ollama.")
            else:
                engine.state(["disabled"])
                status.set("Kein lokales Modell verfügbar. Du kannst die Standardprüfung starten.")

    def reanalyse(self):
        rec = self.active()
        cat = self.cat
        key = rec["id"]
        rev = cat.revision(rec)
        if rev != rec["transcript"]:
            raise ValueError("Zuerst das aktuelle Transkript fertigstellen.")
        self.reanalyse_button.state(["disabled"])
        self.app.set_status("Gespeichertes Transkript wird lokal auf Personennamen geprüft …")

        def work():
            words = timed_words(cat, key, rev)
            return update_plan(cat, key, rev, proposals(words, cat.project))

        def ready(future):
            if not self.winfo_exists():
                return
            self.reanalyse_button.state(["!disabled"])
            if self.cat is not cat or self.active()["id"] != key:
                return

            def confirm():
                plan = future.result()
                _, _, removed, changed, added = plan
                visible = {m["id"] for m in cat.marks(key, rev)}
                excluded = {review_name(name) for name in cat.excluded_names()}
                drop = len(visible.intersection(removed))
                gain = sum(review_name(label) not in excluded for _, _, label, _ in added)
                total = len(visible) - drop + gain
                if not messagebox.askokcancel(
                    "Namensvorschläge aktualisieren",
                    f"Bisher {len(visible)} Fundstellen, nach der Aktualisierung {total}.\n\n"
                    f"{drop} unberührte offene Vorschläge entfallen, {gain} kommen hinzu. "
                    f"{sum(mid in visible for _, mid in changed)} erhalten eine Entscheidung aus Deinen Listen. "
                    "Deine bereits bearbeiteten Stellen bleiben erhalten. Neue Liste übernehmen?",
                    parent=self,
                ):
                    self.app.set_status("Bisherige Vorschläge beibehalten.")
                    return
                apply_plan(cat, key, rev, plan)
                self.refresh()
                self.app.set_status("Namensvorschläge aktualisiert.")

            self.action(confirm)

        run_background(self.winfo_toplevel(), work, ready)

    def refresh(self, select_initial=True):
        self.playback_cancel.set()
        self.searching = False
        self.position_record = None
        self.clear()
        if not self.cat or not self.cat.pref("active"):
            self.title.configure(text="Aufnahme in der Projektübersicht wählen.")
            return
        rec = self.active()
        self.title.configure(text=f"{rec['day']}   {Path(rec['path']).name}")
        self.start.set(clock(rec["position"]))
        self.end.set(clock(min(rec["duration"], rec["position"] + 2)))
        rev = self.cat.revision(rec)
        self.position_record = (rec["id"], rev)
        self.label.set("Manuelle Markierung")
        saved = self.cat.pref(f"auswahl:{rec['id']}:{rev}")
        if saved:
            a, b, label = json.loads(saved)
            if abs(a - rec["position"]) < 0.001:
                self.end.set(clock(b))
                self.label.set(label)
        marks = self.cat.marks(rec["id"], rev)
        remaining = sum(m["status"] == "Offen" for m in marks)
        shown = [m for m in marks if m["status"] == "Offen" or not self.open_only.get()]
        message = f"{remaining} offen · {len(marks)} Fundstellen insgesamt"
        if self.batch_only.get():
            ids = set(json.loads(self.cat.pref(f"nachpruefung:{rec['id']}:{rev}", "[]")))
            current = {r["mark_id"] for r in self.cat.rows(
                "SELECT mark_id FROM recheck_mark JOIN mark ON mark.id=mark_id WHERE rec=? AND revision=?",
                (rec["id"], rev))}
            shown = [m for m in shown if m["id"] in ids and m["id"] in current]
            message = f"Letzte Nachprüfung · {len(shown)} angezeigte Fundstellen"
        if self.grouped.get():
            message += f" · Angezeigte Schreibweisen: {len({m['label'].casefold() for m in shown})}"
        if marks and self.cat.pref(f"namensuche:{rec['id']}:{rev}") != MODEL_VERSION:
            message += (
                " · Alte Vorschläge: „Namensvorschläge aktualisieren“ verwendet das vorhandene Transkript."
            )
        self.title.configure(
            text=message
            if marks
            else "Keine Namensvorschläge. Suche nach bekannten Namen und prüfe die Aufnahme."
        )
        self.display([(rec, rev, m) for m in shown])
        if select_initial and self.guided and self.items:
            self.focus_row(min(self.items, key=lambda i: abs(self.items[i][2]["start"] - rec["position"])))

    def search(self):
        if not self.cat:
            raise ValueError("Bitte zuerst ein Projekt öffnen.")
        query = " ".join(
            filter(
                None, (self.app.workflow.service.normalize_name(word) for word in self.query.get().split())
            )
        )
        if not query:
            return self.refresh()
        self.clear()
        self.searching = True
        rows = []
        for rec in [self.active()] if self.guided else self.cat.recordings():
            try:
                rev = self.cat.revision(rec)
            except OSError:
                continue
            words = query.split()
            for w in self.cat.search_words(rec["id"], rev, words, 2000 - len(rows), self.open_only.get()):
                if w["id"] is None:
                    w.update(label=self.query.get().strip(), status="Wort")
                rows.append((rec, rev, w))
                if len(rows) >= 2000:
                    self.display(rows)
                    self.title.configure(text="Erste 2.000 Fundstellen · Suche bitte eingrenzen")
                    return
        self.display(rows)
        self.title.configure(
            text=f"{len(self.items)} Fundstellen" + (" in dieser Aufnahme" if self.guided else " im Projekt")
        )

    def suggested_end(self, mark, duration):
        if mark["status"] in ("Offen", "Wort") and mark.get("source_end") is None:
            return min(duration, mark["end"] + 0.100)
        return mark["end"]

    def select(self):
        selected = self.selected_ids()
        if selected:
            current = (selected[0], len(selected))
            if self.last_selection == current:
                return
            self.last_selection = current
            self.playback_cancel.set()
            key, rev, m = self.items[selected[0]]
            self.position_record = (key, rev)
            with self.cat.connection() as db:
                args = (key, rev)
                left = [
                    r[0]
                    for r in db.execute(
                        "SELECT text FROM word WHERE rec=? AND revision=? AND start<? ORDER BY start DESC LIMIT 6",
                        (*args, m["start"]),
                    )
                ]
                right = [
                    r[0]
                    for r in db.execute(
                        "SELECT text FROM word WHERE rec=? AND revision=? AND start>=? ORDER BY start LIMIT 6",
                        (*args, m["end"]),
                    )
                ]
            self.context_text.set(
                ("Erste ausgewählte Stelle · " if len(selected) > 1 else "")
                + " ".join([*reversed(left), "[" + m["label"] + "]", *right])
            )
            self.cat.position(key, m["start"])
            self.start.set(clock(m["start"]))
            self.end.set(clock(self.suggested_end(m, self.cat.recording(key)["duration"])))
            self.label.set(m["label"])
            self.canvas.delete("all")
            self.window = None

    def decide(self, status, *, region=False):
        ids = self.selected_ids()
        if region:
            ids = ids[:1]
        selected = [self.items[k] for k in ids]
        if not selected:
            return
        grouped = defaultdict(list)
        durations = {}
        for key, rev, m in selected:
            start, end, label = m["start"], m["end"], m["label"]
            if region:
                start, end, label = seconds(self.start.get()), seconds(self.end.get()), self.label.get()
            elif status == "Bleep":
                if key not in durations:
                    durations[key] = self.cat.recording(key)["duration"]
                end = self.suggested_end(m, durations[key])
                if len(selected) == 1 and self.last_selection == (ids[0], 1):
                    start, end = seconds(self.start.get()), seconds(self.end.get())
            grouped[key, rev].append((m["id"], start, end, label, status, m["start"], m["end"]))
        if len(selected) > 1 and not messagebox.askokcancel(
            "Auswahl prüfen",
            f"{len(selected)} Fundstellen in {len(grouped)} Aufnahme(n) auf {status} setzen?",
            parent=self,
        ):
            return
        skip = set(ids)
        ordered = list(self.items)
        at = ordered.index(ids[0])
        next_mark = next(
            (
                (k, m["start"], m["end"], m["label"])
                for i in ordered[at + 1 :] + ordered[: at + 1]
                if i not in skip
                for k, _, m in [self.items[i]]
                if m["status"] in ("Offen", "Wort")
            ),
            None,
        )
        self.cat.edit_many(grouped)
        self.reload()
        if next_mark and self.guided:
            self.focus_row(
                next(
                    (
                        i
                        for i, (k, _, m) in self.items.items()
                        if (k, m["start"], m["end"], m["label"]) == next_mark
                    ),
                    None,
                )
            )

    def save_position(self):
        r = self.cat.recording(self.position_record[0]) if self.position_record else self.active()
        if self.position_record and self.cat.revision(r) != self.position_record[1]:
            raise ValueError("Die Aufnahme wurde neu zugeordnet. Bitte die Prüfposition erneut wählen.")
        t = seconds(self.start.get())
        if not 0 <= t < r["duration"]:
            raise ValueError("Position liegt außerhalb der Aufnahme.")
        self.cat.change("UPDATE recording SET position=? WHERE id=?", (t, r["id"]))
        try:
            end = seconds(self.end.get())
        except ValueError:
            end = t
        if t < end <= r["duration"] + 0.001:
            rev = self.cat.revision(r)
            self.cat.remember(f"auswahl:{r['id']}:{rev}", json.dumps([t, end, self.label.get()]))
        if self in getattr(self.app, "saved_editors", {}):
            self.app.remember_editor(self)
        self.app.set_status("Position gespeichert.")

    def manual(self):
        ids = self.selected_ids()
        if ids:
            mark = self.items[ids[0]][2]
            if (self.label.get() == mark["label"] and seconds(self.start.get()) < mark["end"]
                    and seconds(self.end.get()) > mark["start"]):
                self.decide("Bleep", region=True)
                self.app.set_status("Fundstelle mit den gewählten Grenzen gebleept.")
                return
        r = self.active()
        self.cat.edit(
            r["id"],
            self.cat.revision(r),
            [(None, seconds(self.start.get()), seconds(self.end.get()), self.label.get(), "Bleep")],
        )
        self.save_position()
        self.refresh()

    def chapter(self):
        r = self.active()
        title = simpledialog.askstring("Kapitel anlegen", "Kapitelname", parent=self)
        if title:
            self.cat.add_chapter(r["id"], title, seconds(self.start.get()), seconds(self.end.get()))
            self.app.set_status("Kapitel gespeichert.")

    def undo(self):
        r = self.active()
        self.cat.undo(r["id"], self.cat.revision(r))
        self.reload()

    def wave(self):
        r = self.active()
        a = max(0, seconds(self.start.get()))
        length = min(12, r["duration"] - a)
        if length <= 0:
            raise ValueError("Position liegt außerhalb der Aufnahme.")
        key = r["id"]
        path = self.cat.path(r["output"] or key)

        def draw(values):
            if self.active()["id"] != key:
                return
            self.window = (a, length, key)
            self.canvas.delete("all")
            width = self.canvas.winfo_width()
            for i, v in enumerate(values):
                x = i * width / len(values)
                self.canvas.create_line(x, 37 - v * 35, x, 38 + v * 35, fill="#167694")

        self.work(lambda: peaks(excerpt(path, r["output_offset"], a, length)), draw)

    def drag(self, event, begin):
        if self.window and self.active()["id"] == self.window[2]:
            a, length, _ = self.window
            t = a + length * min(1, max(0, event.x / max(1, self.canvas.winfo_width())))
            if begin:
                self.start.set(clock(t))
            else:
                first = seconds(self.start.get())
                self.start.set(clock(min(first, t)))
                self.end.set(clock(max(first, t)))

    def play_context(self):
        if not self.selected_ids():
            raise ValueError("Bitte zuerst eine Fundstelle auswählen.")
        self.tree.focus_set()  # Escape stops the excerpt, including after a mouse click.
        self.play(False, context_seconds=10)

    def play(self, bleep, *, original=False, context_seconds=1):
        r = self.active()
        start = max(0, seconds(self.start.get()) - context_seconds)
        length = min(13 + 2 * context_seconds, r["duration"] - start,
                     seconds(self.end.get()) - start + context_seconds)
        if length <= 0:
            raise ValueError("Ungültige Hörposition.")
        marks = [] if original else self.cat.rows(
            "SELECT start,end,status FROM review_mark WHERE rec=? AND revision=? AND status='Bleep' AND start<? AND end>?",
            (r["id"], self.cat.revision(r), start + length, start),
        )
        if bleep:
            a, b = seconds(self.start.get()), seconds(self.end.get())
            self.cat.validate_range(r["id"], a, b)
            marks.append({"start": a, "end": b, "status": "Bleep"})
        self.preview(
            self.cat.path(r["output"] or r["id"]),
            r["output_offset"],
            start,
            length,
            marks,
            float(self.speed.get()),
            self.repeat.get(),
        )


class Delivery(Workspace):
    def __init__(self, master, app):
        super().__init__(master, app)
        row = bar(self)
        self.output_controls(row)
        row = bar(self)
        self.scope = tk.StringVar(value="Aufnahme")
        self.mode = tk.StringVar(value="Video")
        for var, values in (
            (self.scope, ["Aufnahme", "Kapitel", "Alle Aufnahmen", "Tag", "Prüfmuster (1 Minute)"]),
            (self.mode, ["Video", "Audio"]),
        ):
            ttk.Combobox(row, textvariable=var, values=values, state="readonly", width=23).pack(
                side="left", padx=(0, 6)
            )
        self.button(row, "Ausgabe einreihen …", lambda: self.plan(choose_files=True))
        self.button(row, "Warteschlange starten / fortsetzen", self.run)
        self.button(row, "Pausieren", lambda: self.app.workflow and self.app.workflow.pause())
        self.button(row, "Auftrag entfernen", self.remove)
        self.info = ttk.Label(self, text="")
        self.info.pack(anchor="w", pady=6)
        self.tree = table(
            self,
            [
                ("Auftrag", 105),
                ("Aufnahme", 180),
                ("Ziel", 230),
                ("Status", 85),
                ("Fortschritt", 85),
                ("Hinweis", 260),
            ],
        )
        self.tree.bind("<Double-1>", lambda _: self.action(self.open_output))
        row = bar(self)
        self.button(row, "Im Player ansehen", lambda:self.open_output(preview=True))
        self.button(row, "Ausgabe öffnen", self.open_output)
        self.button(row, "Zielordner öffnen", lambda: self.open_output(folder=True))
        self._after = None

    def open_output(self, folder=False, *, preview=False):
        selected = self.tree.selection()
        if not selected:
            return
        job = self.cat.rows("SELECT kind,spec,state,rec FROM job WHERE id=?", (selected[0],))[0]
        if job["kind"] != "Ausgabe" or (not folder and job["state"] != "Fertig"):
            raise ValueError(
                "Bitte einen Ausgabeauftrag auswählen. Abspielen ist nach Fertigstellung möglich."
            )
        target = (self.cat.project.root / json.loads(job["spec"])["target"]).resolve()
        directories = (
            self.cat.project.output_audio_dir.resolve(),
            self.cat.project.output_video_dir.resolve(),
        )
        spec = json.loads(job["spec"])
        if spec.get("export_dir"):
            directories += ((self.cat.project.root / spec["export_dir"]).resolve(),)
        if target.parent not in directories or target.suffix.lower() not in (".mkv", ".mp4", ".m4a"):
            raise ValueError("Ungültiges Ausgabeziel.")
        if preview:
            from bleepling.tabs.output_player import OutputPlayer
            OutputPlayer(self,target,job)
        else:
            os.startfile(target.parent if folder else target)

    def refresh(self):
        if self._after:
            self.after_cancel(self._after)
            self._after = None
        if self.cat:
            selected = self.tree.selection()
            self.tree.delete(*self.tree.get_children())
            for j in self.cat.rows(
                "SELECT job.*,asset.path FROM job JOIN asset ON rec=asset.id ORDER BY job.id"
            ):
                target = json.loads(j["spec"]).get("target", "")
                self.tree.insert(
                    "",
                    "end",
                    iid=str(j["id"]),
                    values=(
                        j["kind"],
                        Path(j["path"]).name,
                        Path(target).name,
                        j["state"],
                        f"{j['progress']:.0f} %",
                        j["detail"],
                    ),
                )
            self.tree.selection_set([k for k in selected if self.tree.exists(k)])
            self.info.configure(text="Wähle einen Auftrag und klicke auf „Zielordner öffnen“, um seine Dateien zu sehen.")
            if str(self) == self.app.notebook.select():
                self._after = self.after(1000, self.refresh)

    def plan(self, chapter_ids=None, *, choose_files=False):
        rec = self.active()
        scope = self.scope.get()
        video = self.mode.get() == "Video"
        if scope == "Tag" and not rec["day"]:
            raise ValueError("Bitte zuerst einen Veranstaltungstag zuordnen.")
        chosen = None
        card_titles = {}
        template_sides = ("intro",)
        with_text = scope == "Kapitel"
        directory = self.cat.project.output_video_dir if video else self.cat.project.output_audio_dir
        if choose_files:
            selection = pick_outputs(self, scope, self.mode.get(), chapter_ids)
            if selection is None:
                return
            directory, chosen, with_text, card_titles, card_duration, end_card = selection
            if end_card:
                template_sides = ("intro", "outro")
            if card_titles and not self.app.titlecards_tab.load_state():
                raise ValueError("Bitte zuerst unter „Titelkarte gestalten …“ die gemeinsame Vorlage speichern.")
        if chosen is not None:
            selected_keys = {key for key, _ in chosen}
            rows = [r for r in self.cat.recordings() if r["id"] in selected_keys]
        elif scope == "Alle Aufnahmen":
            rows = self.cat.recordings()
        else:
            rows = [r for r in self.cat.recordings() if r["day"] == rec["day"]] if scope == "Tag" else [rec]
        plans = []
        for r in rows:
            key = r["id"]
            rev = self.cat.revision(r)
            if r["transcript"] != rev:
                raise ValueError(f"{Path(r['path']).name} benötigt ein aktuelles Transkript.")
            if video and not r["width"]:
                raise ValueError("Für reine Tonaufnahmen bitte Audio wählen.")
            pieces = [(0, r["duration"], "gesamt")]
            if scope == "Kapitel":
                pieces = [
                    (c["start"], c["end"], f"{c['id']}-{c['title']}")
                    for c in self.cat.chapters(key)
                    if c["is_film"] and ((key,c["id"]) in chosen if chosen is not None
                                         else chapter_ids is None or c["id"] in chapter_ids)
                ]
                if not pieces:
                    raise ValueError("Bitte in Schritt 5 ein Kapitel als eigenen Film kennzeichnen.")
            if scope.startswith("Prüfmuster"):
                a = max(0, min(r["position"] - 5, r["duration"] - 60))
                pieces = [(a, min(a + 60, r["duration"]), "probe")]
            marks = self.cat.marks(key, rev)
            dual = bool(approved_fillers(self.cat, r))
            settings = {k:v for k,v in self.cat.project.read_settings().items() if k.startswith("render_")}
            state = self.app.workflow.export_state(key, settings)
            removed = omissions(self.cat,key)
            for a, b, label in pieces:
                spans = kept_ranges(a,b,removed)
                if not spans:
                    raise ValueError(f"„{label}“ wird vollständig ausgelassen.")
                if any(m["status"]=="Offen" and any(m["end"]>left and m["start"]<right for left,right in spans) for m in marks):
                    raise ValueError(f"{Path(r['path']).name} enthält offene Treffer.")
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", f"{key}-{Path(r['path']).stem}-{label}")[
                    :120
                ].rstrip(" .")
                if scope == "Kapitel":
                    # Die Kapitel-ID soll auch bei ungewöhnlich langem Dateinamen der Aufnahme erhalten bleiben.
                    chapter_num, title = label.split("-", 1)
                    prefix = f"{key}-{Path(r['path']).stem[:78]}-{chapter_num}-"
                    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (prefix + title)[:120]).rstrip(" .")
                file_key = (key,int(chapter_num) if scope=="Kapitel" else 0)
                if chosen is not None:
                    name = chosen[file_key]
                card_override = {}
                attached = assignment(self.cat, *file_key) if video and scope == "Kapitel" else None
                if attached:
                    image = card_path(self, attached, title)
                    card_override = {side: dict(path=self.cat.stored_path(image), seconds=attached["seconds"])
                                     for side in ("intro", "outro")}
                elif file_key in card_titles:
                    image = self.app.titlecards_tab.film_card(card_titles[file_key])
                    card_override = {side: dict(path=self.cat.stored_path(image), seconds=card_duration)
                                     for side in template_sides}
                cards = {**settings.get("render_cards", {}), **card_override}
                stamps = {side: stamp(self.cat.project.root / card["path"]) for side, card in cards.items()} if video else {}
                extension = ".mkv" if settings.get("render_format")=="MKV" else ".mp4"
                if not video:
                    extension = ".m4a"
                target = directory / (name + extension)
                plans.append(
                    (
                        key,
                        dict(
                            spans=spans, start=a,
                            chapter_id=file_key[1],
                            end=b,
                            video=video,
                            target=self.cat.stored_path(target),
                            state=state, render_settings=settings, card_stamps=stamps, card_override=card_override,
                            export_dir=self.cat.stored_path(directory),
                            topics=[(c["start"]-a,c["end"]-a,c["title"]) for c in self.cat.chapters(key)
                                    if not c["is_film"] and a <= c["start"] < c["end"] <= b] if video else [],
                            chapter_transcript=with_text,
                        ),
                    )
                )
                if dual:
                    _, spec = plans.pop()
                    for mute, suffix in ((False, "-mit-Fuelllauten"), (True, "-ohne-bestaetigte-Fuelllaute")):
                        variant = target.with_name(target.stem + suffix + target.suffix)
                        plans.append((key, dict(spec, target=self.cat.stored_path(variant), mute_fillers=mute)))
        outputs = [self.cat.project.root / s["target"] for _, s in plans]
        outputs.extend((self.cat.project.root / spec["target"]).with_suffix(".txt")
                       for _, spec in plans if spec["chapter_transcript"])
        resolved = [path.resolve() for path in outputs]
        if len(set(resolved)) != len(resolved):
            raise ValueError("Dateinamen überschneiden sich. Bitte unterschiedliche Namen wählen.")
        sources = {(self.cat.project.root / row["path"]).resolve() for row in self.cat.rows("SELECT path FROM asset")}
        if sources.intersection(resolved):
            raise ValueError("Eine Ausgabedatei würde eine Quelldatei ersetzen. Bitte den Namen oder Zielordner ändern.")
        if any(path.exists() for path in outputs) and not messagebox.askyesno(
            "Ausgabe ersetzen",
            "Vorhandene gleichnamige Ausgaben nach erfolgreicher Prüfung ersetzen?",
            parent=self,
        ):
            return
        jobs = [self.app.workflow.enqueue(key, "Ausgabe", spec) for key, spec in plans]
        if chosen is not None:
            if video and scope == "Kapitel":
                if any(not assignment(self.cat, *file_key) for file_key in chosen):
                    self.cat.remember("film-titelvorlage", int(bool(card_titles)))
                if card_titles:
                    self.cat.remember("film-titelvorlage-sekunden", card_duration)
                    self.cat.remember("film-titelvorlage-am-ende", int(end_card))
            for recording_id in {key for key, _ in chosen}:
                self.cat.remember(f"exportordner:{self.mode.get()}:{recording_id}",self.cat.stored_path(directory))
        self.refresh()
        return jobs

    def remove(self):
        for key in self.tree.selection():
            self.cat.change("DELETE FROM job WHERE id=? AND state!='Läuft'", (key,))
        self.refresh()

    def run(self):
        worker = self.app.workflow
        if not worker or self.app.queue_running:
            return
        worker.cancel.clear()
        self.app.queue_running = True

        def finished(future):
            self.app.queue_running = False
            self.action(future.result)
            self.refresh()

        run_background(self, worker.run, finished)
