import json
import re
from bleepling.utils.window_placement import AnchoredDialog
import tkinter as tk
from difflib import SequenceMatcher
from threading import Event
from tkinter import font, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from bleepling.services.audio_excerpt import excerpt, listen
from bleepling.services.reading_text import paragraphs, save_paragraph
from bleepling.services.spelling import TOKEN, apply_rules, batch_plan, forget, remembered, regular_plural
from bleepling.services.time_service import format_time_point as clock
from bleepling.utils.background import run_background
from bleepling.utils.text_zoom import ZOOM_EVENTS, restore_zoom, zoom_event


class ReadingEditor(AnchoredDialog):
    def __init__(self, owner, store, cursor):
        super().__init__(owner)
        self.store = store
        self.title("Lesefassung bearbeiten")
        self.transient(owner.winfo_toplevel())
        self.geometry("900x490")
        self.grab_set()
        self.cancel = Event()
        self.bind("<Destroy>", lambda e: self.cancel.set() if e.widget is self else None, add="+")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.films = [c for c in store.cat.chapters(store.key) if c["is_film"]]
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Textbereich").pack(side="left")
        self.scope = ttk.Combobox(top, state="readonly", width=45, values=["Ganze Aufnahme"] + [
            f"{clock(c['start'])} · {c['title']}" for c in self.films])
        self.scope.current(0)
        self.scope.pack(side="left", padx=6)
        self.scope.bind("<<ComboboxSelected>>", self.change_scope)
        self.area = 0
        navigation = ttk.Frame(self, padding=(8, 3))
        navigation.pack(fill="x")
        ttk.Label(navigation, text="Gehe zu Absatz").pack(side="left")
        self.paragraph_number = tk.StringVar(self)
        self.paragraph_entry = ttk.Entry(navigation, width=6, textvariable=self.paragraph_number)
        self.paragraph_entry.pack(side="left", padx=4)
        self.paragraph_entry.bind("<Return>", self.jump_to_paragraph)
        self.jump_button = ttk.Button(navigation, text="Springen", command=self.jump_to_paragraph)
        self.jump_button.pack(side="left")
        self.info = ttk.Label(navigation, padding=(8, 0), wraplength=600)
        self.info.pack(side="left", fill="x", expand=True)
        columns = ttk.Frame(self, padding=8)
        columns.pack(fill="both", expand=True)
        self.fields = []
        for col, title in enumerate(("Worttranskript mit bestätigten Bleeps", "Lesefassung")):
            columns.columnconfigure(col, weight=1, uniform="text")
            ttk.Label(columns, text=title).grid(row=0, column=col, sticky="w")
            field = ScrolledText(columns, width=28, height=8, wrap="word", undo=bool(col))
            field.grid(row=1, column=col, sticky="nsew", padx=3)
            self.fields.append(field)
        self.text_font = font.Font(root=self, font=self.fields[0].cget("font"))
        self.text_font.configure(family="Segoe UI")
        for field in self.fields:
            restore_zoom(field,"font:reading",self.text_font)
            for sequence in ZOOM_EVENTS:
                field.bind(sequence, lambda event: zoom_event(event, self.text_font,"font:reading"))
        columns.rowconfigure(1, weight=1)
        tools = ttk.Frame(self, padding=6)
        tools.pack(fill="x")
        for label, command in (("‹ Absatz",lambda: self.move(-1)),("Absatz ›",lambda: self.move(1)),
                               ("Original anhören",self.hear),("Anhalten",lambda: self.cancel.set()),
                               ("Absatz speichern",lambda: self.save(True)),("Schließen",self.close)):
            ttk.Button(tools, text=label, command=command).pack(side="left", padx=2)
        ttk.Button(top, text="Schreibweise überall korrigieren …", command=self.replace_dialog).pack(side="left")
        ttk.Button(tools, text="Alle gemerkten Schreibweisen …", command=self.batch_dialog).pack(side="left", padx=2)
        self.old = ttk.Button(top, text="Bisherige Fassung ansehen", command=self.previous)
        self.bookmark_key = f"leseposition:{store.key}:{store.revision}"
        self.last_bookmark = store.cat.pref(self.bookmark_key)
        try:
            film_id, point = json.loads(self.last_bookmark)
            cursor = float(point)
            self.area = next((i for i,f in enumerate(self.films,1) if f["id"] == film_id),0)
        except (TypeError, ValueError):
            self.area = 0
        self.scope.current(self.area)
        film = self.films[self.area-1] if self.area else None
        self.rows = paragraphs(store, (film["start"],film["end"]) if film else None)
        self.index = next((i for i,p in enumerate(self.rows) if p.start == cursor),
                          next((i for i,p in enumerate(self.rows) if p.end > cursor), max(0,len(self.rows)-1)))
        self.display()

    def display(self):
        self.cancel.set()
        p = self.rows[self.index] if self.rows else None
        if p:
            film_id = self.films[self.area-1]["id"] if self.area else None
            bookmark = json.dumps([film_id, p.start])
            if bookmark != self.last_bookmark:
                self.store.cat.remember(self.bookmark_key, bookmark)
                self.last_bookmark = bookmark
        self.paragraph_number.set(str(self.index + 1) if p else "")
        for widget in (self.paragraph_entry, self.jump_button):
            widget.state(["!disabled"] if p else ["disabled"])
        self.info.configure(text=(f"Absatz {self.index+1} von {len(self.rows)} · {clock(p.start)} – {clock(p.end)}"
            + (" · Quelle oder Filmgrenze geändert. Bitte die Lesefassung prüfen und speichern." if p.review else "")
            if p else "Keine Wörter in diesem Bereich."))
        self.old.pack_forget()
        if p and p.review:
            self.old.pack(side="left")
        for i, field in enumerate(self.fields):
            field.configure(state="normal")
            field.delete("1.0", "end")
            field.insert("1.0", (p.body if i else p.source) if p else "")
            field.edit_reset()
            if not i or not p:
                field.configure(state="disabled")

    def jump_to_paragraph(self, event=None):
        try:
            number = int(self.paragraph_number.get())
        except ValueError:
            number = 0
        if not 1 <= number <= len(self.rows):
            self.info.configure(text=f"Bitte eine Absatznummer von 1 bis {len(self.rows)} eingeben.")
            self.paragraph_entry.focus_set()
            self.paragraph_entry.selection_range(0, "end")
        elif self.save():
            self.index = number - 1
            self.display()
            self.paragraph_entry.selection_range(0, "end")
        return "break"

    def previous(self):
        messagebox.showinfo("Frühere Lesefassung · vor der Änderung", self.rows[self.index].prior, parent=self)

    def save(self, explicit=False):
        if not self.rows:
            return True
        para = self.rows[self.index]
        text = self.fields[1].get("1.0", "end-1c").strip()
        if text != para.body or (explicit and para.review):
            try:
                save_paragraph(self.store, para, text)
            except Exception as exc:
                messagebox.showerror("Absatz speichern", str(exc), parent=self)
                return False
            para.body = para.prior = text
            para.review = False
        if explicit:
            self.display()
        return True

    def batch_dialog(self):
        try:
            rules = remembered()
            if not rules:
                messagebox.showinfo("Schreibweisen", "Es sind noch keine Schreibweisen gemerkt.", parent=self)
                return
            if not self.save():
                return
            entries, draft_hits = {}, {}
            plan = batch_plan(self.store, rules, entries=entries, draft_hits=draft_hits)
        except Exception as exc:
            messagebox.showerror("Schreibweisen prüfen", str(exc), parent=self)
            return
        changes, drafts = plan
        edited = [row for row in drafts if row[2] != row[4]]
        if not changes and not edited:
            messagebox.showinfo("Schreibweisen", "Keine Änderungen in dieser Aufnahme gefunden.", parent=self)
            return
        preview = AnchoredDialog(self, kind="reading_editor.batch_dialog")
        preview.title("Vorschau · Alle gemerkten Schreibweisen")
        preview.transient(self)
        preview.grab_set()
        preview.geometry("790x490")
        selected = set(entries)
        ids = list(entries)
        status = tk.StringVar(preview)
        ttk.Label(preview, padding=6, textvariable=status).pack(anchor="w")
        ttk.Label(preview, text="Zum Abwählen auf das Häkchen klicken oder die Leertaste drücken.").pack(anchor="w")
        frame = ttk.Frame(preview)
        frame.pack(fill="both",expand=True,padx=8)
        tree = ttk.Treeview(frame, columns=("use","time","field","before","after"), show="headings",
                            height=8, selectmode="browse")
        for col,title,width in (("use","Übernehmen",88),("time","Zeit",92),("field","Textbereich",165),
                                ("before","Bisher",165),("after","Neu",165)):
            tree.heading(col,text=title)
            tree.column(col,width=width,stretch=col in ("before","after"))
        scroll = ttk.Scrollbar(frame,command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        tree.pack(fill="both",expand=True)
        affected = {}
        bodies = {(a,b):old for a,b,old,_,_,_ in drafts}
        for bounds,hits in draft_hits.items():
            for key in {hit[0] for hit in hits}:
                affected.setdefault(key,[]).append(bounds)
        for i,key in enumerate(ids):
            start,old,new,_ = entries[key]
            field = ("Beide Fassungen" if key in affected else "Worttranskript") if key[0]=="word" else "Lesefassung"
            tree.insert("","end",iid=str(i),values=("☑",clock(start),field,old,new))
        detail = ScrolledText(preview,wrap="word",height=6,font=self.text_font)
        detail.pack(fill="x",padx=8)

        def details(_=None):
            if not tree.selection():
                return
            key = ids[int(tree.selection()[0])]
            lines = [entries[key][3]]
            for bounds in affected.get(key,()):
                old = bodies[bounds]
                chunks = []
                pos = 0
                for linked,start,end,new in draft_hits[bounds]:
                    chunks.extend((old[pos:start],new if linked in selected else old[start:end]))
                    pos = end
                lines.extend(("", "Lesefassung bisher: "+old,"Mit Auswahl: "+"".join(chunks)+old[pos:]))
            detail.configure(state="normal")
            detail.delete("1.0","end")
            detail.insert("1.0","\n".join(lines))
            detail.configure(state="disabled")

        def update():
            status.set(f"{len(selected)} von {len(ids)} Fundstellen ausgewählt · Ganze Aufnahme")
            accept.state(["!disabled"] if selected else ["disabled"])
            details()

        def toggle(item):
            if item:
                tree.selection_set(item)
                tree.focus(item)
                key = ids[int(item)]
                selected.symmetric_difference_update((key,))
                tree.set(item,"use","☑" if key in selected else "☐")
                update()
            return "break"

        def click(event):
            if tree.identify_region(event.x,event.y)=="cell" and tree.identify_column(event.x)=="#1":
                tree.focus_set()
                return toggle(tree.identify_row(event.y))
        tree.bind("<Button-1>",click)
        tree.bind("<space>",lambda _: toggle(tree.focus()))
        tree.bind("<<TreeviewSelect>>",details)

        def close():
            preview.destroy()
            self.grab_set()

        def apply():
            try:
                # Die Auswahl bezieht sich auf die Regeln der angezeigten Vorschau.
                if remembered() != rules:
                    raise ValueError("Die Merkregeln wurden geändert. Öffne die Vorschau erneut.")
                apply_rules(self.store, rules, plan, selected=selected)
            except Exception as exc:
                messagebox.showerror("Änderungen übernehmen", str(exc), parent=preview)
                return
            close()
            self.reload_at_position()
            self.info.configure(text=f"{len(selected)} ausgewählte Fundstellen übernommen.")

        buttons = ttk.Frame(preview, padding=8)
        buttons.pack(fill="x")
        accept = ttk.Button(buttons, text="Auswahl übernehmen", command=apply)
        accept.pack(side="left")
        tree.selection_set("0")
        tree.focus("0")
        tree.focus_set()
        update()
        ttk.Button(buttons, text="Abbrechen", command=close).pack(side="right")
        preview.protocol("WM_DELETE_WINDOW", close)

    def reload_at_position(self):
        point = self.rows[self.index].start if self.rows else 0
        film = self.films[self.area-1] if self.area else None
        self.rows = paragraphs(self.store, (film["start"], film["end"]) if film else None)
        self.index = next((i for i,p in enumerate(self.rows) if p.end > point), 0)
        self.display()

    def replace_dialog(self, preset=None):
        if not self.rows:
            return
        left, right = self.fields
        original = left.get("1.0", "end-1c")
        revised = right.get("1.0", "end-1c")
        tokens = TOKEN
        spans = list(re.finditer(tokens,original))
        target_spans = list(re.finditer(tokens,revised))
        before, after = [m[0] for m in spans], [m[0] for m in target_spans]
        edits = [(original[spans[a].start():spans[b-1].end()], revised[target_spans[c].start():target_spans[d-1].end()]) for op,a,b,c,d in SequenceMatcher(None,before,after).get_opcodes()
                 if op == "replace"]
        old, new = edits[0] if len(edits) == 1 else ("","")
        for field in self.fields:
            if field.tag_ranges("sel"):
                selected = " ".join(field.get("sel.first", "sel.last").split())
                if selected:
                    if selected != old:
                        new = ""
                    old = selected
                    break
        if preset is not None:
            old, new = preset
        if not self.save():
            return
        dialog = AnchoredDialog(self, kind="reading_editor.replace_dialog")
        dialog.title("Schreibweise in der ganzen Aufnahme korrigieren")
        dialog.transient(self)
        dialog.grab_set()
        frame = ttk.Frame(dialog,padding=12)
        frame.pack(fill="both",expand=True)
        try:
            rules = remembered()
        except Exception as exc:
            dialog.destroy()
            self.grab_set()
            messagebox.showerror("Gespeicherte Schreibweisen",str(exc),parent=self)
            return
        if old and not new:
            new = next((v for k,v in rules.items() if k.casefold() == old.casefold()), "")
        source = tk.StringVar(dialog,old)
        target = tk.StringVar(dialog,new)
        keep = tk.BooleanVar(dialog,False)
        ttk.Label(frame,text="Erkanntes Wort oder Wortfolge").pack(anchor="w")
        entry = ttk.Combobox(frame,textvariable=source,values=list(rules),width=42)
        entry.pack(fill="x")
        entry.bind("<<ComboboxSelected>>",lambda _: target.set(rules[source.get()]))
        ttk.Label(frame,text="Richtige Schreibweise (genau so wird sie übernommen)").pack(anchor="w",pady=(8,0))
        target_entry = ttk.Entry(frame,textvariable=target)
        target_entry.pack(fill="x")
        ttk.Checkbutton(frame,text="Für neue Transkriptionen in allen Projekten auf diesem PC merken",
                        variable=keep).pack(anchor="w",pady=8)
        note = tk.StringVar(dialog)
        ttk.Label(frame,textvariable=note,wraplength=430).pack(anchor="w")

        def close():
            dialog.destroy()
            self.grab_set()

        def remove():
            key = next((k for k in rules if k.casefold() == source.get().strip().casefold()), None)
            if key not in rules:
                note.set("Wähle eine gespeicherte Schreibweise aus der Liste.")
                return
            forget(key)
            del rules[key]
            entry.configure(values=list(rules))
            keep.set(False)
            note.set("Merkregel entfernt. Bisherige Textkorrekturen bleiben erhalten.")

        def run(save):
            old, new = " ".join(source.get().split()), " ".join(target.get().split())
            replacements = {old:new}
            try:
                plan = batch_plan(self.store,replacements)
                drafts = sum(previous != body for _,_,previous,_,body,_ in plan[1])
                counts = f"{len(plan[0])} Wortstellen im Transkript, {drafts} redigierte Absätze"
                if not save:
                    examples = [f"{clock(a)}  {before} → {after}"
                                for a,_,_,_,after,before in plan[0][:4]]
                    examples += [f"Absatz bei {clock(a)}: {body[:90]}"
                                 for a,_,previous,_,body,_ in plan[1] if previous != body][:2]
                    memory = "Merkregel wird beim Anwenden gespeichert." if keep.get() else "Nur diese Aufnahme."
                    note.set("\n".join([f"Vorschau für „{new}“: {counts}.", *examples, memory]))
                    return
                if not plan[0] and not drafts and not keep.get():
                    note.set("Keine passenden Stellen zu ändern.")
                    return
                apply_rules(self.store,replacements,plan,remember=keep.get())
            except Exception as exc:
                note.set(str(exc))
                return
            memory = " · Merkregel gespeichert" if keep.get() else ""
            close()
            self.reload_at_position()
            self.info.configure(text=f"{self.info.cget('text')} · „{new}“ übernommen · {counts}{memory}")

        row = ttk.Frame(frame)
        row.pack(fill="x",pady=6)
        ttk.Button(row,text="Vorschau anzeigen",command=lambda: run(False)).pack(side="left")
        action = ttk.Button(row,command=lambda: run(True))
        action.pack(side="left",padx=4)

        def buttons_changed(*_):
            action.configure(text=("Regel speichern und auf ganze Aufnahme anwenden" if keep.get()
                                   else "Auf ganze Aufnahme anwenden"))
            plural = regular_plural(source.get().strip(),target.get().strip())
            note.set(f"Mehrzahl wird mitgeprüft: {plural[0]} → {plural[1]}" if plural else "")

        for var in (source,target,keep):
            var.trace_add("write",buttons_changed)
        buttons_changed()
        other = ttk.Frame(frame)
        other.pack(fill="x")
        ttk.Button(other,text="Merkregel entfernen",command=remove).pack(side="left")
        ttk.Button(other,text="Schließen",command=close).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW",close)
        (target_entry if old else entry).focus_set()

    def change_scope(self, _):
        if not self.save():
            self.scope.current(self.area)
            return
        self.area = self.scope.current()
        film = self.films[self.area-1] if self.area else None
        self.rows = paragraphs(self.store, (film["start"],film["end"]) if film else None)
        self.index = 0
        self.display()

    def move(self, direction):
        if self.rows and self.save():
            self.index = max(0, min(len(self.rows)-1,self.index+direction))
            self.display()

    def hear(self):
        if not self.rows:
            return
        self.cancel.set()
        self.cancel = event = Event()
        para = self.rows[self.index]
        rec = self.store.cat.recording(self.store.key)
        path = self.store.cat.path(rec["speech"] or self.store.key)

        def play():
            pcm = excerpt(path, rec["speech_offset"], para.start, para.end-para.start)
            listen(pcm, cancel=event)

        def done(future):
            if not event.is_set() and future.exception():
                messagebox.showerror("Original anhören", str(future.exception()), parent=self)
        run_background(self,play,done)

    def close(self):
        if self.save():
            self.cancel.set()
            self.destroy()


def spelling_dictionary(owner):
    try:
        rules = remembered()
    except Exception as exc:
        messagebox.showerror("Gemerkte Schreibweisen", str(exc), parent=owner)
        return
    dialog = AnchoredDialog(owner, kind="reading_editor.spelling_dictionary")
    dialog.title("Gemerkte Schreibweisen")
    dialog.transient(owner)
    frame = ttk.Frame(dialog, padding=12)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="Diese Regeln gelten für neue Transkriptionen in allen Projekten auf diesem PC.").pack(anchor="w")
    table = ttk.Treeview(frame, columns=("old","new"), show="headings", selectmode="browse", height=9)
    for key, label in (("old","Erkannte Schreibweise"),("new","Gewünschte Schreibweise")):
        table.heading(key,text=label)
    table.pack(fill="both",expand=True,pady=6)
    for old,new in rules.items():
        table.insert("","end",values=(old,new))
    info = tk.StringVar(dialog, value=f"{len(rules)} gemerkte Schreibweisen")
    ttk.Label(frame,textvariable=info).pack(anchor="w")
    def remove():
        selection = table.selection()
        if not selection:
            return
        item = selection[0]
        old = table.set(item,"old")
        try:
            forget(old)
        except Exception as exc:
            messagebox.showerror("Merkregel entfernen",str(exc),parent=dialog)
            return
        table.delete(item)
        info.set("Merkregel entfernt. Bisherige Textkorrekturen bleiben erhalten.")
        button.state(["disabled"])
    tools = ttk.Frame(frame)
    tools.pack(fill="x")
    button = ttk.Button(tools,text="Merkregel entfernen",command=remove)
    button.pack(side="left")
    button.state(["disabled"])
    table.bind("<<TreeviewSelect>>",lambda _: button.state(["!disabled"] if table.selection() else ["disabled"]))
    ttk.Button(tools,text="Schließen",command=dialog.destroy).pack(side="right")
    dialog.grab_set()
