"""Read and correct time-aligned transcript words in step three."""
import re
import sqlite3
import tkinter as tk
from bisect import bisect_right
from collections import defaultdict
from tkinter import ttk

from bleepling.services.reading_text import paragraphs
from bleepling.services.spelling import remembered, with_target_spellings
from bleepling.services.spellcheck import recognized, suggestions
from bleepling.services.time_service import format_time_point
from bleepling.utils.background import run_background

TOKEN = re.compile(r"\b(?:Dr|Prof)\.(?!\w)|[^\W\d_]+(?:[-’'][^\W\d_]+)*", re.UNICODE)
LANGUAGES = ("Deutsch", "Englisch")


SCOPES = ("Nur diese Stelle", "Dieses Projekt", "Alle Projekte auf diesem PC")


class TranscriptProofreader(tk.Text):
    def __init__(self, parent, app, store):
        super().__init__(parent, wrap="word", font=app.sound_font, padx=14, pady=10, spacing1=4,
                         relief="flat", borderwidth=0, background=app.style.lookup("Treeview", "fieldbackground"),
                         foreground=app.fg)
        self.store = store
        self.language = tk.StringVar(self, store.cat.pref("rechtschreibsprache", LANGUAGES[0]))
        self.generation = 0
        self.selection = None
        self.checked = False
        self.issues = []
        self.wide_chars = self.tk.call("string", "length", "😀") == 2
        self.status = tk.StringVar(self)
        tools = ttk.Frame(parent)
        tools.pack(fill="x", pady=(0, 5))
        ttk.Label(tools, text="Rechtschreibung").pack(side="left", padx=(0, 6))
        language = ttk.Combobox(tools, values=LANGUAGES, textvariable=self.language, state="readonly", width=10)
        language.pack(side="left")
        language.bind("<<ComboboxSelected>>", self.change_language)
        ttk.Button(tools, text="Prüfen", command=self.check).pack(side="left", padx=5)
        self.next_button = ttk.Button(tools, text="Nächste Fundstelle", command=self.next_issue)
        self.next_button.pack(side="left")
        ttk.Label(tools, textvariable=self.status).pack(side="left", padx=8)
        self.editor = ttk.Frame(parent)
        self.editor.pack(fill="x", pady=(0, 6))
        self.hint = ttk.Label(self.editor, text="Wort anklicken und direkt schreiben · Rechtsklick für Vorschläge")
        self.hint.pack(side="left")
        self.value = tk.StringVar(self)
        self.entry = ttk.Combobox(self.editor, textvariable=self.value, width=24)
        self.entry.bind("<Return>", lambda _: self.save())
        self.inline = ttk.Entry(self, textvariable=self.value, font=app.sound_font)
        self.inline.bind("<Return>", lambda _: self.save())
        self.inline.bind("<Escape>", self.cancel_edit)
        self.inline.bind("<Button-3>", self.inline_menu)
        self.menu = tk.Menu(self, tearoff=False)
        self.menu_request = None
        self.scope = tk.StringVar(self, SCOPES[2])
        self.controls = (self.entry, ttk.Label(self.editor, text="Gilt für"),
                         ttk.Combobox(self.editor, values=SCOPES, state="readonly", textvariable=self.scope, width=26),
                         ttk.Button(self.editor, text="Speichern", command=self.save))
        passage_hint = ttk.Label(
            parent, font=app.sound_font, justify="left",
            text="Hier korrigierst Du einzelne Wörter. Ganze Passagen bearbeitest Du später unter "
                 "„Schneiden“ → „Transkript & Marken“ → „Text bearbeiten“ → „Lesefassung bearbeiten …“.",
        )
        passage_hint.pack(fill="x", pady=(0, 6))
        passage_hint.bind("<Configure>", lambda event: passage_hint.configure(wraplength=max(1, event.width)))
        scroll = ttk.Scrollbar(parent, command=self.yview)
        def scrolled(first, last):
            scroll.set(first, last)
            self.position_editor()
        self.configure(yscrollcommand=scrolled)
        self.bind("<Configure>", lambda _: self.position_editor())
        self.bind("<Button-3>", self.context_menu)
        scroll.pack(side="right", fill="y")
        self.pack(fill="both", expand=True)
        self.tag_configure("unknown", underline=True, underlinefg="#c95142")
        self.tag_configure("editing", background="#cbe5fa", foreground="#123858")
        self.bind("<ButtonRelease-1>", self.pick)
        self.bind("<Return>", lambda _: self.select_index(self.index("insert")))
        self.load()

    def width_in_text(self, value):
        return len(value.encode("utf-16-le")) // 2 if self.wide_chars else len(value)

    def load(self):
        self.generation += 1
        self.selection = None
        self.menu_request = None
        self.inline.place_forget()
        self.issues = []
        self.next_button.state(["disabled"])
        self.hint.configure(text="Wort anklicken und direkt schreiben · Rechtsklick für Vorschläge")
        for widget in self.controls:
            widget.pack_forget()
        words = self.store.words()
        starts = {p.start for p in paragraphs(self.store, words=words)}
        self.tokens = {}
        self.locations = defaultdict(list)
        self.line_tokens = defaultdict(list)
        position = self.yview()[0]
        lines = []
        for word in words:
            if not lines or word["start"] in starts:
                lines.append(format_time_point(word["start"]) + "   ")
                column = self.width_in_text(lines[-1])
            value = word["text"].strip()
            line = len(lines) * 2 - 1
            if value != "[Bleep]":
                for match in TOKEN.finditer(value):
                    start = column + 1 + self.width_in_text(value[:match.start()])
                    end = start + self.width_in_text(match[0])
                    key = (line, start)
                    self.tokens[key] = (word, match, end)
                    self.line_tokens[line].append(start)
                    self.locations[match[0]].append((f"{line}.{start}", f"{line}.{end}"))
            lines[-1] += " " + value
            column += 1 + self.width_in_text(value)
        self.configure(state="normal")
        self.delete("1.0", "end")
        self.insert("1.0", "\n\n".join(lines) or "In dieser Aufnahme wurden keine Wörter erkannt.")
        self.configure(state="disabled")
        self.yview_moveto(position)
        self.rules = {row["source"]: row["target"] for row in self.store.cat.rows(
            "SELECT source,target FROM project_spelling WHERE language=?", (self.language.get(),))}
        try:
            self.personal_rules = with_target_spellings(remembered())
        except (OSError, sqlite3.Error) as exc:
            self.personal_rules = {}
            self.status.set(f"Persönliches Wörterbuch konnte nicht gelesen werden: {exc}")
        if self.checked:
            self.check()

    def change_language(self, _event):
        self.store.cat.remember("rechtschreibsprache", self.language.get())
        self.checked = True
        self.load()

    def background(self, work, done):
        generation = self.generation

        def finished(future):
            if self.winfo_exists() and self.generation == generation:
                try:
                    done(future.result())
                except Exception as exc:
                    self.status.set(str(exc))
        run_background(self.winfo_toplevel(), work, finished)

    def check(self):
        self.generation += 1
        self.checked = True
        lang = self.language.get()
        terms = tuple(self.locations)
        rules = dict(self.rules)
        personal = self.personal_rules
        accepted = set(rules.values()) | set(personal.values())
        self.status.set("Wörter werden lokal geprüft …")
        self.next_button.state(["disabled"])

        def unknown():
            flagged = []
            for term in terms:
                target = rules.get(term, personal.get(term.casefold()))
                if (target is not None and target != term) or (target is None and term not in accepted and not recognized(lang, term)):
                    flagged.append(term)
            return flagged

        def display(terms):
            self.tag_remove("unknown", "1.0", "end")
            indices = []
            for term in terms:
                for a, b in self.locations[term]:
                    indices.extend((a, b))
            for i in range(0, len(indices), 1000):
                self.tag_add("unknown", *indices[i:i+1000])
            self.issues = sorted(tuple(map(int, i.split("."))) for i in indices[::2])
            self.next_button.state(["!disabled"] if self.issues else ["disabled"])
            self.status.set(f"{len(self.issues)} markierte Stellen")
        self.background(unknown, display)

    def pick(self, event):
        if not self.tag_ranges("sel"):
            self.select_index(self.index(f"@{event.x},{event.y}"))

    def context_menu(self, event):
        key = self.key_at(self.index(f"@{event.x},{event.y}"))
        if key is None:
            return None
        self.select_word(key, popup=(event.x_root, event.y_root))
        return "break"

    def inline_menu(self, event):
        if self.selection is not None:
            self.select_word(self.selection, popup=(event.x_root, event.y_root), keep_input=True)
        return "break"

    def cancel_edit(self, _event=None):
        self.selection = self.menu_request = None
        self.inline.place_forget()
        self.tag_remove("editing", "1.0", "end")
        for widget in self.controls:
            widget.pack_forget()
        self.hint.configure(text="Wort anklicken und direkt schreiben · Rechtsklick für Vorschläge")
        self.focus_set()
        return "break"

    def position_editor(self):
        if self.selection is None:
            return
        line, start = self.selection
        box = self.bbox(f"{line}.{start}")
        if not box:
            self.inline.place_forget()
            return
        x, y, _, height = box
        end = self.bbox(f"{line}.{self.tokens[self.selection][2] - 1}")
        width = max(100, end[0] + end[2] - x + 20) if end and end[1] == y else 150
        width = min(width, self.winfo_width())
        self.inline.place(x=min(x, self.winfo_width()-width), y=y, width=width, height=height+3)

    def select_index(self, index):
        key = self.key_at(index)
        if key is not None:
            self.select_word(key)

    def key_at(self, index):
        line, col = map(int, index.split("."))
        starts = self.line_tokens.get(line, ())
        i = bisect_right(starts, col) - 1
        if i >= 0:
            key = (line, starts[i])
            if col < self.tokens[key][2]:
                return key
        return None

    def next_issue(self):
        if self.issues:
            i = bisect_right(self.issues, self.selection or (0, 0))
            self.select_word(self.issues[i % len(self.issues)])

    def select_word(self, key, popup=None, keep_input=False):
        self.selection = key
        word, match, end = self.tokens[key]
        line, start = key
        self.tag_remove("editing", "1.0", "end")
        self.tag_add("editing", f"{line}.{start}", f"{line}.{end}")
        self.see(f"{line}.{start}")
        old = match[0]
        lang = self.language.get()
        self.hint.configure(text=f"„{old}“")
        for widget in self.controls:
            widget.pack(side="left", padx=4)
        target = self.rules.get(old, self.personal_rules.get(old.casefold(), old))
        self.entry.configure(values=(target,))
        if not keep_input:
            self.value.set(old if popup else target)
            self.scope.set(SCOPES[2])
        self.position_editor()
        self.inline.focus_set()
        self.inline.selection_range(0, "end")
        request = self.menu_request = object() if popup else None
        original_input = self.value.get()

        def show(items):
            if self.selection != key:
                return
            options = tuple(dict.fromkeys(([target] if target != old else []) + list(items)))
            self.entry.configure(values=options)
            if popup and self.menu_request is request and self.value.get() == original_input and self.winfo_viewable() and self.focus_get() is self.inline:
                self.menu.delete(0, "end")
                for option in options:
                    self.menu.add_command(label=option, command=lambda value=option: self.apply_suggestion(value))
                if options:
                    self.menu.add_separator()
                self.menu.add_command(label="Selbst schreiben …", command=self.inline.focus_set)
                try:
                    self.menu.tk_popup(*popup)
                finally:
                    self.menu.grab_release()
        self.background(lambda: suggestions(lang, old), show)

    def apply_suggestion(self, value):
        self.value.set(value)
        self.save()

    def save(self):
        if self.selection is None:
            return
        word, match, _ = self.tokens[self.selection]
        new = self.value.get().strip()
        if not new or "[bleep]" in new.casefold() or "\n" in new:
            self.status.set("Bitte eine Schreibweise ohne Bleep-Platzhalter eingeben.")
            return
        value = word["text"].strip()
        corrected = value[:match.start()] + new + value[match.end():]
        rule = (self.language.get(), match[0], new)
        scope = self.scope.get()
        try:
            self.store.correct_words([word], corrected, project_spelling=rule if scope == SCOPES[1] else None,
                                     personal_spelling=rule if scope == SCOPES[2] else None)
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.status.set(str(exc))
            return
        self.status.set("Im Projekt gespeichert.")
        self.load()
