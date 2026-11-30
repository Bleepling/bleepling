"""Word-timed transcript and provisional starts beside the cut preview."""

from bleepling.utils.window_placement import AnchoredDialog
import tkinter as tk
from bisect import bisect_left, bisect_right
from collections import defaultdict
from tkinter import simpledialog, ttk

from bleepling.services.chapter_markers import suggested_starts
from bleepling.services.time_service import format_time_point as clock
from bleepling.tabs.recording_tabs import seconds


class TranscriptCut(ttk.Frame):
    page_size = 100

    def __init__(self, parent, markers, player, cursor, open_chapter, button, marker_moved, chapter_draft, action):
        super().__init__(parent, padding=5)
        self.store, self.player, self.open_chapter = markers, player, open_chapter
        self.marker_moved = marker_moved
        self.chapter_draft = chapter_draft
        self.end_preview_marker = None
        self.player.on_marker = self.choose_marker
        self.words = markers.words()
        self.starts = [word["start"] for word in self.words]
        self.word = self.page = 0
        self.selection_anchor = None
        self.status = tk.StringVar(self)
        if not self.words:
            ttk.Label(self, text="Erstelle in Schritt 3 ein Transkript für diese Tonzuordnung.",
                      wraplength=330).pack(anchor="w")

        def row():
            frame = ttk.Frame(self)
            frame.pack(fill="x", pady=2)
            return frame

        if self.words:
            ttk.Label(self, wraplength=460, text="Wort anklicken · Umschalt+Klick bis zum letzten Wort für eine Wortfolge.").pack(anchor="w")
        nav = row()
        self.prev = button(nav, "‹ Zurück", lambda: self.show(self.page - self.page_size))
        self.next = button(nav, "Weiter ›", lambda: self.show(self.page + self.page_size))
        button(nav, "Text zur Abspielposition", lambda: self.locate(player.current()))
        tools = row()
        area = row()
        self.text = tk.Text(area, height=5, width=40, wrap="word", cursor="hand2", exportselection=False)
        scroll = ttk.Scrollbar(area, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("current", background="#225885", foreground="white")
        self.text.tag_configure("boundary", underline=True)
        self.text.tag_configure("marker_name", foreground="#164362", background="#dcecf6",
                                font=player.winfo_toplevel().sound_font)
        self.text.bind("<Button-1>", self.click_word)
        self.text.bind("<Shift-Button-1>", lambda e: self.click_word(e, extend=True))
        self.text.bind("<Shift-Right>", lambda _: self.extend_selection(1))
        self.text.bind("<Shift-Left>", lambda _: self.extend_selection(-1))
        actions = row()
        button(actions, "Marke am Wort setzen", self.mark_word)
        button(actions, "Themenwechsel suchen", self.suggest)
        edits = ttk.Menubutton(tools, text="Text bearbeiten")
        menu = tk.Menu(edits, tearoff=False)
        edits.configure(menu=menu)
        edits.pack(side="left", padx=(0, 6))
        for label, command in (
            ("Auswahl korrigieren", self.correct_word),
            ("Auswahl überall korrigieren …", self.replace_selected),
            ("Originalwortlaut wiederherstellen", lambda: self.edit_selection(None)),
            ("Lesefassung bearbeiten …", self.reading_editor),
        ):
            menu.add_command(label=label, command=lambda fn=command: action(fn))
        self.enlarged = False

        def resize(expand):
            self.enlarged = expand
            if expand:
                player.pack_forget()
            else:
                player.pack(side="left", fill="both", expand=True, padx=(0, 12), before=parent)
            parent.pack_configure(fill="both" if expand else "y", expand=expand)
            area.pack_configure(fill="both" if expand else "x", expand=expand)
            self.text.configure(height=18 if expand else 5)
            zoom.configure(text="Zur Videoansicht" if expand else "Transkript vergrößern")
            self.text.see(self.text.tag_ranges(f"w{self.word-self.page}")[0])

        zoom = self.zoom_button = button(tools, "Transkript vergrößern", lambda: resize(not self.enlarged))
        parent.bind("<<NotebookTabChanged>>", lambda _: resize(False)
                    if self.enlarged and parent.select() != str(self) else None, add="+")
        if not self.words:
            for section in (nav, area, actions, tools):
                section.pack_forget()
        self.bleep_button = button(actions if self.words else row(), "Bleep setzen …", self.bleep_dialog)
        if self.words:
            name_tools = row()
            button(name_tools, "Nächstes Wort einbeziehen", lambda: self.extend_selection(1))
            button(name_tools, "Weitere Treffer suchen …", self.find_more)
        self.bookmark_key = f"bleep-pruefposition:{markers.key}:{markers.revision}"
        self.bookmark_button = button(row(), "Zur gemerkten Bleep-Stelle", self.open_bleep_bookmark)
        if not markers.cat.pref(self.bookmark_key):
            self.bookmark_button.master.pack_forget()
        ttk.Label(self, text="Schnittmarken · Doppelklick zum Anhören").pack(anchor="w", pady=(5, 0))
        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True)
        self.list = tk.Listbox(frame, width=42, height=4, exportselection=False, activestyle="dotbox")
        scroll = ttk.Scrollbar(frame, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.list.pack(fill="both", expand=True)
        self.list.bind("<<ListboxSelect>>", self.select)
        self.list.bind("<Double-1>", self.listen)
        self.list.bind("<space>", self.listen)
        self.list.bind("<Return>", self.listen)
        names = row()
        ttk.Label(names, text="Markenname").pack(side="left")
        self.name = tk.StringVar(self)
        self.name_entry = ttk.Entry(names, textvariable=self.name, width=16)
        self.name_entry.pack(side="left", fill="x", expand=True, padx=3)
        self.name_save = button(names, "Namen speichern", self.save_name)
        self.name_entry.bind("<Return>", lambda _: self.name_save.invoke())
        controls = row()
        self.listen_button = button(controls, "Übergang hören", self.listen)
        self.chapter_button = button(controls, "Als Kapitel öffnen", self.chapter)
        controls = row()
        self.move_button = button(controls, "An Abspielposition verschieben", self.move)
        self.discard_button = button(controls, "Verwerfen", self.discard)
        ttk.Label(self, textvariable=self.status, wraplength=345, justify="left").pack(anchor="w")
        self.reload()
        match = next((m for m in self.markers if abs(m["start"] - cursor) <= 0.0005), None)
        if match:
            self.choose_marker(match["id"])
        else:
            self.locate(cursor)

    def locate(self, point):
        self.show(max(0, bisect_right(self.starts, point) - 1))

    def show(self, index):
        if not self.words:
            return
        self.word = min(len(self.words) - 1, max(0, index))
        self.selection_anchor = None
        self.page = self.word // self.page_size * self.page_size
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for i in range(self.page, min(self.page + self.page_size, len(self.words))):
            for marker in self.marked_words.get(i, ()):
                if self.text.compare("end-1c", ">", "1.0"):
                    self.text.insert("end", "\n")
                self.text.insert("end", f"◆ {clock(marker['start'])}  {marker['label']}",
                                 ("marker_name", f"marker{marker['id']}"))
                self.text.insert("end", "\n")
            tags = (f"w{i - self.page}", "boundary") if i in self.marked_words else (f"w{i - self.page}",)
            self.text.insert("end", self.words[i]["text"] + " ", tags)
        self.highlight()
        self.text.configure(state="disabled")
        self.prev.configure(state="normal" if self.page else "disabled")
        self.next.configure(state="normal" if self.page + self.page_size < len(self.words) else "disabled")

    def extend_selection(self, direction):
        if self.words:
            anchor = self.word if self.selection_anchor is None else self.selection_anchor
            self.show(self.word + direction)
            self.selection_anchor = anchor
            self.highlight()
        return "break"

    def highlight(self):
        self.text.tag_remove("current", "1.0", "end")
        anchor = self.word if self.selection_anchor is None else self.selection_anchor
        for i in range(max(self.page,min(anchor,self.word)), min(self.page+self.page_size,max(anchor,self.word)+1)):
            self.text.tag_add("current", *self.text.tag_ranges(f"w{i-self.page}"))
        first = self.text.tag_ranges(f"w{self.word - self.page}")[0]
        self.text.see(first)
        self.bleep_button.configure(text="Bleep bearbeiten …" if any(w["text"] == "[Bleep]" for w in self.chosen_words())
                                    else "Bleep setzen …")

    def click_word(self, event, extend=False):
        self.text.focus_set()
        for tag in self.text.tag_names(f"@{event.x},{event.y}"):
            if tag.startswith("marker") and tag[6:].isdigit():
                marker = next(m for m in self.markers if m["id"] == int(tag[6:]))
                self.reload(marker["start"])
                break
            if tag.startswith("w") and tag[1:].isdigit():
                if extend and self.selection_anchor is None:
                    self.selection_anchor = self.word
                if not extend:
                    self.selection_anchor = None
                self.word = self.page + int(tag[1:])
                self.highlight()
                self.player.seek(self.starts[self.word], exact=True)
                break
        return "break"

    def find_more(self):
        chosen = self.chosen_words()
        default = "" if any(w["text"] == "[Bleep]" for w in chosen) else " ".join(w["text"] for w in chosen)
        phrase = simpledialog.askstring("Weitere Treffer suchen", "Welche Schreibweise soll ab hier gesucht werden?",
                                        initialvalue=default, parent=self)
        if not phrase:
            return
        hits = self.store.find_phrase(phrase, chosen[0]["start"])
        if not hits:
            self.status.set("Keine weiteren Treffer für diese Schreibweise. Versuche den Nachnamen allein.")
            return
        dialog = AnchoredDialog(self, kind="transcript_cut.find_more")
        dialog.title("Treffer ab dieser Stelle")
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"{len(hits)} Treffer · Wähle eine Stelle zum Prüfen.").pack(anchor="w")
        box = tk.Listbox(frame, height=min(12,len(hits)), exportselection=False)
        scroll = ttk.Scrollbar(frame, command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        box.pack(fill="both", expand=True)
        for start, end in hits:
            box.insert("end", f"{clock(start)} – {clock(end)}")
        box.selection_set(0)
        def choose(*_):
            if not box.curselection():
                return
            start, end = hits[box.curselection()[0]]
            dialog.destroy()
            self.locate(start)
            anchor = self.word
            self.show(max(anchor, bisect_left(self.starts,end)-1))
            self.selection_anchor = anchor
            self.highlight()
            self.player.seek(start)
            self.bleep_dialog()
        ttk.Button(frame, text="Stelle prüfen …", command=choose).pack(anchor="w", pady=4)
        box.bind("<Double-1>", choose)
        dialog.bind("<Return>", choose)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()

    def open_bleep_bookmark(self):
        point = float(self.store.cat.pref(self.bookmark_key))
        self.player.seek(point)
        self.locate(point)
        self.bleep_dialog(bookmark=point)

    def bleep_dialog(self, *, bookmark=None):
        cursor = self.player.current()
        if self.player.playing:
            self.player.pause()
        start, end = cursor, min(cursor + 0.5, self.player.duration)
        chosen = self.chosen_words() if self.words else []
        if self.words:
            anchor = self.word if self.selection_anchor is None else self.selection_anchor
            chosen = self.words[min(anchor,self.word):max(anchor,self.word)+1]
            if any(w["text"] == "[Bleep]" for w in chosen) or self.selection_anchor is not None or chosen[0]["start"]-0.05 <= cursor <= chosen[-1]["end"]+0.05:
                start, end = chosen[0]["start"], max(w["end"] for w in chosen)
        if bookmark is not None:
            start, end = bookmark, min(self.player.duration, bookmark + 0.001)
        previous = self.store.manual_bleeps(start, end)
        if previous:
            start = min(m["start"] for m in previous)
            end = max(m["end"] for m in previous)
            if self.selection_anchor is not None and chosen:
                start, end = min(start, chosen[0]["start"]), max(end, chosen[-1]["end"])
        dialog = AnchoredDialog(self, kind="transcript_cut.bleep_dialog")
        dialog.title("Gespeicherten Bleep bearbeiten" if previous else "Diese Stelle übertönen")
        dialog.transient(self.winfo_toplevel())
        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Prüfe Beginn und Ende des Namens. Nur dieser Zeitraum wird übertönt.").pack()
        if previous:
            ttk.Label(body, text=f"{len(previous)} manuelle Bleep-Bereiche werden durch diese Grenzen ersetzt.").pack(anchor="w")
        fields = []
        for label, point in (("Beginn",start), ("Ende",end)):
            line = ttk.Frame(body)
            line.pack(fill="x", pady=3)
            ttk.Label(line, text=label, width=8).pack(side="left")
            var = tk.StringVar(dialog, value=clock(point))
            ttk.Entry(line, textvariable=var).pack(side="left")
            fields.append(var)
            def adjust(delta, field=var):
                try:
                    value = min(self.player.duration, max(0, seconds(field.get()) + delta))
                    field.set(clock(value))
                    error.configure(text="")
                except ValueError as exc:
                    error.configure(text=str(exc))
            for delta, caption in ((-0.1, "−100 ms"), (0.1, "+100 ms")):
                ttk.Button(line, text=caption, command=lambda d=delta, fn=adjust: fn(d)).pack(side="left")
        error = ttk.Label(body)
        error.pack(anchor="w")

        def bounds():
            a,b = (point if var.get() == clock(point) else seconds(var.get())
                   for var, point in zip(fields, (start, end)))
            self.store.cat.validate_range(self.store.key, a, b)
            return a,b

        def preview():
            try:
                a,b = bounds()
                removed = {m["id"] for m in previous}
                marks = [m for m in self.player.load_marks() if m.get("id") not in removed]
                marks.append(dict(start=a,end=b,status="Bleep"))
                self.player.play(max(0,a-1), min(self.player.duration,b+1), preview_marks=marks)
            except (ValueError, OSError) as exc:
                error.configure(text=str(exc))

        def cancel():
            dialog.destroy()
            self.player.seek(cursor)

        def refresh(point):
            self.words = self.store.words()
            self.starts = [w["start"] for w in self.words]
            self.reload()
            self.locate(point)

        def undo():
            try:
                self.store.cat.undo(*self.store.scope, expected_action=action)
            except ValueError as exc:
                error.configure(text=str(exc))
                return
            dialog.destroy()
            self.player.seek(start)
            refresh(start)
            self.status.set("Letzte Bleep-Änderung an dieser Stelle zurückgenommen.")

        action = self.store.last_manual_action(previous)
        if chosen and previous and start < chosen[0]["start"] <= end:
            ttk.Button(body, text="Ende vor das ausgewählte Wort setzen",
                       command=lambda: fields[1].set(clock(chosen[0]["start"]))).pack(anchor="w")
        ttk.Button(body, text="Änderung probehören", command=preview).pack(anchor="w")
        if action:
            ttk.Button(body, text="Letzte Bleep-Änderung hier rückgängig", command=undo).pack(anchor="w")

        def confirm():
            try:
                a,b = bounds()
                self.store.confirm_bleep(a,b,previous)
            except (ValueError, OSError) as exc:
                error.configure(text=str(exc))
                return
            dialog.destroy()
            self.store.cat.remember(self.bookmark_key, str(a))
            refresh(a)
            self.bookmark_button.master.pack(before=self.list.master, fill="x")
            self.status.set(f"Bleep gespeichert · {clock(a)} bis {clock(b)}")
            self.player.play(max(0,a-1), min(self.player.duration,b+1))

        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Bereich ersetzen und hören" if previous else "Bleep speichern und hören", command=confirm).pack(side="left")
        ttk.Button(buttons, text="Abbrechen", command=cancel).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.bind("<Escape>", lambda _: cancel())
        dialog.bind("<Return>", lambda _: confirm())
        dialog.grab_set()
        dialog.focus_set()

    def mark_word(self):
        self.mark_position(self.starts[self.word], "Kapitelbeginn")

    def chosen_words(self):
        anchor = self.word if self.selection_anchor is None else self.selection_anchor
        return self.words[min(anchor,self.word):max(anchor,self.word)+1]

    def correct_word(self):
        words = self.chosen_words()
        if any(w["text"] == "[Bleep]" for w in words):
            raise ValueError("Die Auswahl enthält eine übertönte Stelle.")
        replacement = simpledialog.askstring(
            "Auswahl korrigieren", f"Wortlaut von {clock(words[0]['start'])} bis {clock(words[-1]['end'])}",
            initialvalue=" ".join(w["text"] for w in words), parent=self.winfo_toplevel())
        if replacement is not None:
            self.edit_selection(replacement)

    def edit_selection(self, replacement):
        words = self.chosen_words()
        self.store.correct_words(words, replacement)
        self.words = self.store.words()
        self.starts = [w["start"] for w in self.words]
        self.word = min(self.word, len(self.words)-1)
        self.reload()
        self.locate(words[0]["start"])

    def replace_selected(self):
        selection = self.chosen_words()
        if any(w["text"] == "[Bleep]" for w in selection):
            raise ValueError("Die Auswahl enthält eine übertönte Stelle.")
        source = " ".join(w["text"].strip() for w in selection)
        target = ""
        if len(selection) == 1 and len(selection[0]["original"].split()) > 1:
            source, target = selection[0]["original"], source
        punctuation = " .,;:!?()[]«»„“”"
        self.reading_editor((source.strip(punctuation), target.strip(punctuation)))

    def reading_editor(self, preset=None):
        from bleepling.tabs.reading_editor import ReadingEditor
        self.player.pause()
        editor = ReadingEditor(self, self.store, self.player.current())
        if preset is not None:
            editor.after_idle(lambda: editor.replace_dialog(preset))
        self.wait_window(editor)
        if self.winfo_exists():
            self.words = self.store.words()
            self.starts = [w["start"] for w in self.words]
            self.reload()

    def suggest(self):
        count = self.store.add(suggested_starts(self.words), "Automatisch")
        self.reload()
        self.status.set(f"{count} neue Vorschläge aus angekündigten Themenwechseln.")

    def reload(self, point=None):
        self.markers = self.store.pending()
        self.player.timeline_markers = self.markers
        self.player.active_marker = None
        self.player.draw_markers()
        self.marked_words = defaultdict(list)
        for marker in self.markers:
            i = max(0, bisect_right(self.starts, marker["start"]) - 1)
            if i + 1 < len(self.words) and marker["start"] >= self.words[i]["end"]:
                i += 1
            self.marked_words[i].append(marker)
            marker["word_index"] = i
        self.list.delete(0, "end")
        self.refresh_labels()
        self.status.set(f"{len(self.markers)} Marken. Wähle eine zum Prüfen." if self.markers
                        else "Setze die erste Schnittmarke an der gewünschten Abspielposition.")
        if point is not None and self.markers:
            i = min(range(len(self.markers)), key=lambda j: abs(self.markers[j]["start"] - point))
            self.list.selection_set(i)
            self.list.activate(i)
            self.list.see(i)
            self.select()
        self.controls()

    def refresh_labels(self):
        selected = self.list.curselection()
        draft = self.chapter_draft()
        edges = defaultdict(list)
        for row in self.store.chapter_edges():
            if draft and draft[0] == row["chapter"]:
                continue
            edges[row["marker"]].append((row["edge"], row["title"]))
        if draft:
            _, title, bounds = draft
            for edge, point in bounds:
                matches = [m for m in self.markers if point is not None and abs(m["start"]-point) <= 0.000500001]
                if len(matches) == 1:
                    edges[matches[0]["id"]].append((edge, title))
        self.list.delete(0, "end")
        for marker in self.markers:
            roles = edges[marker["id"]]
            parts = [f"{'Anfang' if edge == 'start' else 'Ende'} – {title}" for edge, title in roles]
            name = marker["title"]
            if not parts or (name not in ("Schnittmarke", "Kapitelbeginn") and all(t != name for _, t in roles)):
                parts.append(name)
            marker["label"] = " · ".join(parts)
            self.list.insert("end", f"{clock(marker['start'])}   {marker['label']}")
        self.show(self.word)
        if selected:
            i = selected[0]
            self.list.selection_set(i)
            self.list.activate(i)
            self.list.see(i)
            self.selection_status()

    def selection_status(self):
        marker = self.selected()
        self.status.set(f"Marke {self.list.curselection()[0]+1} von {len(self.markers)} · "
                        f"{clock(marker['start'])} · {marker['label']}")

    def controls(self):
        state = "normal" if self.list.curselection() else "disabled"
        if state == "disabled":
            self.name.set("")
        for widget in (self.listen_button, self.chapter_button, self.move_button, self.discard_button,
                       self.name_entry, self.name_save):
            widget.configure(state=state)
        for widget in getattr(self, "selection_actions", ()):
            widget.configure(state=state)
        for widget in getattr(self, "navigation", ()):
            widget.configure(state="normal" if self.markers else "disabled")

    def selected(self):
        return self.markers[self.list.curselection()[0]]

    def choose_marker(self, marker_id):
        for i, marker in enumerate(self.markers):
            if marker["id"] == marker_id:
                self.list.selection_clear(0, "end")
                self.list.selection_set(i)
                self.list.activate(i)
                self.list.see(i)
                self.select()
                break

    def select(self, _event=None):
        self.controls()
        if self.list.curselection():
            marker = self.selected()
            self.name.set(marker["title"])
            self.player.active_marker = marker["id"]
            self.player.draw_markers()
            self.show(marker["word_index"])
            label = self.text.tag_ranges(f"marker{marker['id']}")
            if label:
                self.text.see(label[0])
            self.player.seek(marker["start"], exact=True)
            self.selected_generation = self.player.generation
            self.selection_status()

    def mark_position(self, point, title="Schnittmarke"):
        added = self.store.add([(point, title)], "Manuell", manual_distance=0.100000001)
        self.reload(point)
        if not added and self.list.curselection():
            marker = self.selected()
            self.status.set(f"Vorhandene Marke gewählt · {clock(marker['start'])} · {marker['label']}")

    def jump_marker(self, direction, outermost=False):
        if not self.markers:
            return
        self.master.select(self)
        if outermost:
            self.choose_marker(self.markers[0 if direction < 0 else -1]["id"])
            return
        point = self.player.current()
        if (self.list.curselection() and not self.player.playing
                and self.selected_generation == self.player.generation):
            point = self.selected()["start"]
        ordered = self.markers if direction > 0 else reversed(self.markers)
        for marker in ordered:
            if (marker["start"] - point) * direction > 0.000001:
                self.choose_marker(marker["id"])
                return
        self.status.set("Vor dieser Position liegt keine Schnittmarke." if direction < 0
                        else "Nach dieser Position liegt keine Schnittmarke.")

    def rename(self):
        self.master.select(self)
        self.name_entry.focus_set()
        self.name_entry.selection_range(0, "end")

    def save_name(self):
        marker = self.selected()
        title = self.name.get()
        if not title.strip():
            raise ValueError("Bitte einen Namen eingeben.")
        self.store.cat.change("UPDATE cut_marker SET title=? WHERE rec=? AND revision=? AND id=?",
                              (title.strip(), *self.store.scope, marker["id"]))
        marker["title"] = title.strip()
        self.name.set(marker["title"])
        self.refresh_labels()

    def listen(self, _event=None):
        if self.list.curselection():
            point = self.selected()["start"]
            self.player.play(max(0, point - 4), min(self.player.duration, point + 6))
        return "break"

    def move(self):
        point = self.player.current()
        self.move_to(point)

    def move_to(self, point):
        marker = self.selected()
        self.store.move(marker["id"], point)
        self.marker_moved(marker["start"], point)
        self.reload(point)

    def hear_start(self):
        point = self.selected()["start"]
        if point >= self.player.duration:
            raise ValueError("Die Marke liegt am Aufnahmeende.")
        self.end_preview_marker = None
        self.player.play(point, min(self.player.duration, point + 4))

    def hear_end(self):
        marker = self.selected()
        point = marker["start"]
        if point <= 0:
            raise ValueError("Die Marke liegt am Aufnahmebeginn. Davor gibt es keinen Ton.")
        self.end_preview_marker = marker["id"]
        self.player.play(max(0, point - 4), point)

    def nudge(self, delta):
        marker = self.selected()
        point = min(self.player.duration, max(0, round(marker["start"] + delta, 3)))
        self.move_to(point)
        if self.end_preview_marker == marker["id"]:
            if point > 0:
                self.hear_end()
        elif point < self.player.duration:
            self.hear_start()

    def discard(self):
        self.store.discard(self.selected()["id"])
        self.end_preview_marker = None
        self.reload()

    def chapter(self):
        marker = self.selected()
        later = [m["start"] for m in self.markers if m["start"] > marker["start"]]
        self.open_chapter(marker, min(later, default=self.player.duration))
