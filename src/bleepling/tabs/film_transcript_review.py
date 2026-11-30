"""Full-film reading and audio review in the output step."""
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from pathlib import Path
import re
import json

from bleepling.services.chapter_markers import CutMarkers
from bleepling.services.reading_text import film_break_key, film_review_snapshot, reading_separators, save_film_review
from bleepling.services.time_service import format_time_point
from bleepling.utils.file_io import staged_output
from bleepling.utils.window_placement import AnchoredDialog


class FilmTranscriptReview(AnchoredDialog):
    def __init__(self, guide, rec, film):
        self.guide = guide
        self.film = film
        self.rec = rec
        self.store = CutMarkers(guide.cat, rec["id"], rec["transcript"])
        self.snapshot = film_review_snapshot(self.store, film["id"])
        if not self.snapshot[1]:
            raise ValueError("Dieser Film enthält keine erkannten Wörter.")
        super().__init__(guide)
        self.title(f"Fertiges Transkript prüfen · {film['title']}")
        self.geometry(f"{min(950,self.winfo_screenwidth())}x{min(740,self.winfo_screenheight()-80)}")
        area = ttk.Frame(self, padding=12)
        area.pack(fill="both", expand=True)
        ttk.Label(area, text=film["title"], style="SoundTitle.TLabel").pack(anchor="w")
        ttk.Label(area, text="Für einen Bleep den Namen markieren und rechtsklicken. Mit Enter setzt Du einen Leseabsatz.").pack(anchor="w")
        bar = ttk.Frame(area)
        bar.pack(fill="x", pady=(6, 0))
        for title, command in (("↶ Rückgängig", lambda: self.travel(-1)), ("↷ Wiederholen", lambda: self.travel(1)),
                               ("Auswahl bleepen …", self.bleep), ("Speichern", self.save)):
            ttk.Button(bar, text=title, command=command).pack(side="left", padx=(0, 5))
        find_bar = ttk.Frame(area)
        find_bar.pack(fill="x", pady=(6, 0))
        ttk.Label(find_bar, text="Im Filmtext suchen").pack(side="left")
        query = ttk.Entry(find_bar)
        query.pack(side="left", padx=5)
        def find():
            term = query.get().strip()
            if not term:
                return
            pos = self.field.search(term, "insert", stopindex="end", nocase=True)
            if not pos:
                pos = self.field.search(term, "1.0", stopindex="end", nocase=True)
            if pos:
                end = self.field.index(f"{pos}+{len(term)}c")
                self.field.tag_remove("sel", "1.0", "end")
                self.field.tag_add("sel", pos, end)
                self.field.mark_set("insert", end)
                self.field.see(pos)
                self.field.focus_set()
            else:
                self.status.set("Kein Treffer im Filmtext.")
        ttk.Button(find_bar, text="Weitersuchen", command=find).pack(side="left")
        query.bind("<Return>", lambda _: find())
        self.field = ScrolledText(area, wrap="word", font=guide.winfo_toplevel().sound_font,
                                  padx=12, pady=10, exportselection=False)
        self.field.pack(fill="both", expand=True, pady=8)
        self.status = tk.StringVar(self)
        ttk.Label(area, textvariable=self.status, wraplength=700).pack(anchor="w")
        bar = ttk.Frame(area)
        bar.pack(fill="x")
        for title, command in (("Als Word-Datei speichern …", self.word), ("Schließen", self.close)):
            ttk.Button(bar, text=title, command=command).pack(side="left", padx=(0, 5))
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Control-s>", lambda _: (self.save(), "break")[1])
        self.field.bind("<Button-3>", self.context_menu)
        for seq, direction in (("<<Undo>>",-1), ("<<Redo>>",1), ("<Control-z>",-1),
                               ("<Control-y>",1), ("<Control-Shift-Z>",1)):
            self.field.bind(seq, lambda _, d=direction: self.travel(d))
        self.timer = None
        self.field.bind("<<Modified>>", self.changed)
        self.load()

    def load(self):
        self.overrides = json.loads(self.store.cat.pref(film_break_key(self.store,self.film["id"]), "{}"))
        rows = self.snapshot[1]
        chunks = tuple(sep + row.body for sep,row in zip(reading_separators(rows,self.overrides),rows))
        self.restore(chunks)
        self.saved_chunks = chunks
        self.history = [(chunks, "1.0")]
        self.history_index = 0
        if any(row.review for row in rows):
            self.status.set("Gelb markierte Absätze haben eine geänderte Grundlage. Prüfe ihren aktuellen Wortlaut.")

    def restore(self, chunks):
        field = self.field
        field.delete("1.0", "end")
        ends = []
        for chunk, row in zip(chunks, self.snapshot[1]):
            field.insert("end", chunk, ("check_source",) if row.review else ())
            ends.append(field.index("end-1c"))
        field.tag_configure("check_source", background="#fff1bc", foreground="#312917")
        for i, end in enumerate(ends):
            field.mark_set(f"para_{i}", end)
            field.mark_gravity(f"para_{i}", "right")
        field.edit_modified(False)

    def chunks(self):
        start = "1.0"
        result = []
        for i in range(len(self.snapshot[1])):
            stop = f"para_{i}" if i+1 < len(self.snapshot[1]) else "end-1c"
            result.append(self.field.get(start, stop))
            start = stop
        return tuple(result)

    def changed(self, _event):
        if self.field.edit_modified():
            self.field.edit_modified(False)
            if self.timer is not None:
                self.after_cancel(self.timer)
            self.timer = self.after(450, self.checkpoint)

    def checkpoint(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        current = self.chunks()
        if self.history[self.history_index][0] != current:
            del self.history[self.history_index+1:]
            self.history.append((current, self.field.index("insert")))
            self.history = self.history[-80:]
            self.history_index = len(self.history)-1

    def travel(self, direction):
        self.checkpoint()
        dest = self.history_index + direction
        if 0 <= dest < len(self.history):
            chunks, pos = self.history[dest]
            self.restore(chunks)
            self.history_index = dest
            self.field.mark_set("insert",pos)
            self.field.see(pos)
        self.field.focus_set()
        return "break"

    def context_menu(self, event):
        field = self.field
        pos = field.index(f"@{event.x},{event.y}")
        if not field.tag_ranges("sel") or not (field.compare("sel.first","<=",pos) and field.compare(pos,"<","sel.last")):
            field.tag_remove("sel","1.0","end")
            if field.get(pos).strip():
                field.tag_add("sel",pos+" wordstart",pos+" wordend")
            field.mark_set("insert",pos)
        field.focus_set()
        if hasattr(self, "edit_menu"):
            self.edit_menu.destroy()
        menu = self.edit_menu = tk.Menu(self, tearoff=False)
        menu.add_command(label="Auswahl bleepen …",command=self.bleep,state="normal" if field.tag_ranges("sel") else "disabled")
        menu.add_separator()
        for title, seq in (("Rückgängig","<<Undo>>"),("Wiederholen","<<Redo>>"),("Ausschneiden","<<Cut>>"),
                           ("Kopieren","<<Copy>>"),("Einfügen","<<Paste>>"),("Alles auswählen","<<SelectAll>>")):
            menu.add_command(label=title,command=lambda s=seq:field.event_generate(s))
        try:
            menu.tk_popup(event.x_root,event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def save(self, bleep=None):
        if any(row.review for row in self.snapshot[1]) and not messagebox.askyesno(
            "Markierte Absätze übernehmen", "Hast Du die gelb markierten Absätze geprüft und möchtest "
            "ihren angezeigten Text als Lesefassung speichern?", parent=self
        ):
            return False
        try:
            self.checkpoint()
            chunks = self.chunks()
            bodies = [chunk.strip() for chunk in chunks]
            overrides = dict(self.overrides)
            rows = self.snapshot[1]
            predicted = reading_separators(rows, overrides, bodies)
            separators = [""]
            for previous, current in zip(chunks,chunks[1:]):
                tail = previous[len(previous.rstrip()):] if previous.strip() else ""
                separators.append(tail + current[:len(current)-len(current.lstrip())])
            if separators != predicted:
                overrides.update({str(row.start): sep for row, sep in zip(rows[1:],separators[1:])})
            save_film_review(self.store, self.film["id"], self.snapshot, bodies, bleep,
                             layout=(self.overrides, overrides))
            position = self.field.index("@0,0")
            old_rows = self.snapshot[1]
            self.snapshot = film_review_snapshot(self.store, self.film["id"])
            if bleep or [(r.start,r.end) for r in old_rows] != [(r.start,r.end) for r in self.snapshot[1]]:
                self.load()
                self.field.yview(position)
            else:
                self.saved_chunks = chunks
                self.overrides = overrides
                self.field.tag_remove("check_source","1.0","end")
            self.status.set("Bleep und Filmtext gespeichert." if bleep else "Filmtext gespeichert.")
            return True
        except Exception as exc:
            messagebox.showerror("Filmtext speichern", str(exc), parent=self)
            return False

    def close(self):
        if self.chunks() != self.saved_chunks:
            answer = messagebox.askyesnocancel("Filmtext", "Änderungen vor dem Schließen speichern?", parent=self)
            if answer is None or (answer and not self.save()):
                return
        self.guide.playback_cancel.set()
        self.destroy()

    def word(self):
        if any(m["status"] == "Offen" and any(m["start"] < b and m["end"] > a for a,b in self.snapshot[0])
               for m in self.store.cat.marks(*self.store.scope)):
            messagebox.showinfo("Word-Datei", "Prüfe zuerst die offenen Namensfundstellen dieses Films in Schritt 4.",
                                parent=self)
            return
        name = re.sub(r'[<>:"/\\|?*]', "_", self.film["title"])
        target = filedialog.asksaveasfilename(parent=self, title="Filmtext als Word-Datei speichern",
                                              initialfile=name+".docx", defaultextension=".docx",
                                              filetypes=[("Word-Dokument", "*.docx")])
        if target and self.save():
            try:
                from docx import Document
                from docx.shared import Cm, Pt
                from docx.oxml import OxmlElement
                from docx.oxml.ns import qn
                doc = Document()
                section = doc.sections[0]
                section.page_width, section.page_height = Cm(21), Cm(29.7)
                section.left_margin = section.right_margin = Cm(2.5)
                normal = doc.styles["Normal"]
                normal.font.name, normal.font.size = "Segoe UI", Pt(11)
                normal.paragraph_format.space_after = Pt(7)
                normal.paragraph_format.line_spacing = 1.2
                language = OxmlElement("w:lang")
                language.set(qn("w:val"), self.store.cat.project.language)
                normal.element.get_or_add_rPr().append(language)
                doc.core_properties.title = self.film["title"]
                doc.add_heading(self.film["title"], 0)
                for line in self.field.get("1.0","end-1c").splitlines():
                    if line.strip():
                        doc.add_paragraph(line.strip())
                with staged_output(Path(target)) as pending:
                    doc.save(str(pending))
                self.status.set("Word-Datei gespeichert.")
            except Exception as exc:
                messagebox.showerror("Word-Datei speichern", str(exc), parent=self)

    def bleep(self):
        field = self.field
        if not field.tag_ranges("sel"):
            self.status.set("Markiere zuerst den Namen oder die Wortfolge im Filmtext.")
            return
        first, last = field.index("sel.first"), field.index("sel.last")
        while field.compare(first,"<",last) and field.get(first).isspace():
            first = field.index(first+"+1c")
        while field.compare(first,"<",last) and field.get(last+"-1c").isspace():
            last = field.index(last+"-1c")
        if first == last:
            return
        # A partial selection should not leave half a name in the exported text.
        while field.compare(first, ">", "1.0") and field.get(first+"-1c", first).isalnum() and field.get(first).isalnum():
            first = field.index(first+"-1c")
        while field.get(last).isalnum() and field.get(last+"-1c", last).isalnum():
            last = field.index(last+"+1c")
        index = next((i for i in range(len(self.snapshot[1])) if field.compare(first,"<",f"para_{i}")),
                     len(self.snapshot[1])-1)
        final_index = next((i for i in range(index, len(self.snapshot[1]))
                            if field.compare(last,"<=",f"para_{i}")),len(self.snapshot[1])-1)
        words = [w for group in self.snapshot[2][index:final_index+1] for w in group]
        chosen = field.get(first,last).strip()
        if not chosen:
            return
        dialog = AnchoredDialog(self)
        dialog.title("Tonstelle für den Bleep prüfen")
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text=f"Markierter Text: {chosen}", wraplength=580).pack(anchor="w")
        ttk.Label(panel, text="Wähle die gesprochenen Wörter im Originalabsatz. Umschalt+Klick erweitert die Auswahl.").pack(anchor="w")
        box = tk.Listbox(panel, selectmode="extended", exportselection=False, width=60, height=12)
        scroll = ttk.Scrollbar(panel, command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        buttons = ttk.Frame(panel)
        buttons.pack(side="bottom", fill="x", pady=(6,0))
        scroll.pack(side="right", fill="y")
        box.pack(fill="both", expand=True)
        def norm(s):
            return re.sub(r"[^\w]+", " ", s.casefold()).strip()
        for w in words:
            box.insert("end", f"{format_time_point(w['start'])}    {w['text']}")
        matches = []
        wanted = norm(chosen)
        for i in range(len(words)):
            phrase = ""
            for j in range(i,len(words)):
                phrase = (phrase+" "+norm(words[j]["text"])).strip()
                if phrase == wanted and wanted:
                    matches.append((i,j))
                    break
                if not wanted.startswith(phrase):
                    break
        if len(matches)==1:
            a,b = matches[0]
            box.selection_set(a,b)
            box.see(a)
        def bounds():
            ids = box.curselection()
            if not ids or ids[-1]-ids[0]+1 != len(ids):
                messagebox.showinfo("Tonstelle", "Wähle eine zusammenhängende Wortfolge.", parent=dialog)
                return None
            left,right = next((a,b) for a,b in self.snapshot[0]
                              if a <= (words[ids[0]]["start"]+words[ids[0]]["end"])/2 < b)
            if (words[ids[-1]]["start"]+words[ids[-1]]["end"])/2 >= right:
                messagebox.showinfo("Tonstelle", "Wähle die Wörter vor und nach dem Schnitt getrennt.", parent=dialog)
                return None
            return max(left,words[ids[0]]["start"]), min(right,max(words[i]["end"] for i in ids))
        def hear(with_bleep):
            span = bounds()
            if span:
                a,b = span
                start,stop = max(0,a-1), min(self.rec["duration"],b+1)
                marks = self.store.cat.marks(*self.store.scope)
                saved = [m for m in marks if m["status"]=="Bleep"]
                if with_bleep:
                    saved.append(dict(start=a,end=b,status="Bleep"))
                self.guide.preview(self.store.cat.path(self.rec["output"] or self.rec["id"]),
                                   self.rec["output_offset"],start,stop-start,saved)
        def confirm():
            span = bounds()
            if not span:
                return
            field.delete(first,last)
            field.insert(first,"[Bleep]")
            if self.save(span):
                dialog.destroy()
            else:
                field.delete(first,first+"+7c")
                field.insert(first,original)
        original = field.get(first,last)
        for label, fn in (("Stelle anhören",lambda: hear(False)),("Mit Bleep anhören",lambda: hear(True)),
                          ("Bleep und Text speichern",confirm),("Abbrechen",dialog.destroy)):
            ttk.Button(buttons,text=label,command=fn).pack(side="left",padx=3)
        dialog.grab_set()
