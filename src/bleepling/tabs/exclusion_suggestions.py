"""Select individual spellings from reviewed recordings for the project exclusion list."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from bleepling.services.recordings import review_name
from bleepling.services.recording_overview import recording_order


class ExclusionSuggestions(ttk.Frame):
    def __init__(self, parent, cat):
        super().__init__(parent)
        self.selected = {}
        self.rows = []
        records = sorted((r for r in cat.recordings() if r["transcript"]), key=recording_order)
        if not records:
            return
        ttk.Label(self, text="Vorschläge aus „Hörbar lassen“", style="SoundTitle.TLabel").pack(anchor="w")
        line = ttk.Frame(self)
        line.pack(fill="x", pady=4)
        ttk.Label(line, text="Aufnahme").pack(side="left")
        source = ttk.Combobox(line, state="readonly", values=[Path(r["path"]).name for r in records])
        source.pack(side="left", padx=6)
        ttk.Label(line, text="Suchen").pack(side="left")
        query = tk.StringVar(self)
        ttk.Entry(line, textvariable=query, width=20).pack(side="left", padx=6)
        self.summary = ttk.Label(self)
        self.summary.pack(anchor="w")
        area = ttk.Frame(self)
        area.pack(fill="both", expand=True)
        tree = ttk.Treeview(area, columns=("use","name","hits","mixed","pending"), show="headings",
                            selectmode="browse", height=6)
        for col, label, width in (("use","Wahl",58),("name","Schreibweise",220),
                                  ("hits","Hörbar",74),("mixed","Auch gebleept",140),("pending","Noch offen",105)):
            tree.heading(col,text=label,anchor="w")
            tree.column(col,width=width,stretch=col=="name")
        bar = ttk.Scrollbar(area,command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right",fill="y")
        tree.pack(fill="both",expand=True)
        ttk.Label(self,text="Ein Klick auf eine Zeile setzt oder entfernt ihr Häkchen.",
                  wraplength=600).pack(anchor="w",pady=4)

        def summary():
            self.summary.configure(text=f"{len(self.rows)} Schreibweisen · {len(self.selected)} zur Übernahme ausgewählt")

        def draw(*_):
            tree.delete(*tree.get_children())
            term = review_name(query.get())
            for row in self.rows:
                key = review_name(row["label"])
                if term in key:
                    tree.insert("", "end", iid=key, values=("☑" if key in self.selected else "☐",
                                row["label"],row["hits"],"Ja" if row["mixed"] else "",
                                "Ja" if row["pending"] else ""))
            summary()

        def toggle(key):
            if key:
                tree.focus(key)
                tree.selection_set(key)
                if key in self.selected:
                    del self.selected[key]
                    tree.set(key,"use","☐")
                else:
                    self.selected[key] = tree.set(key,"name")
                    tree.set(key,"use","☑")
                summary()
            return "break"

        def click(event):
            if tree.identify_region(event.x,event.y) in ("tree","cell"):
                tree.focus_set()
                return toggle(tree.identify_row(event.y))

        def load(_event=None):
            self.rows = cat.allowed_name_suggestions(records[source.current()]["id"])
            query.set("")

        def select_only_allowed():
            for row in self.rows:
                key = review_name(row["label"])
                if row["mixed"] or row["pending"]:
                    self.selected.pop(key, None)
                else:
                    self.selected[key] = row["label"]
            query.set("")

        ttk.Button(self, text="Alle ausschließlich hörbar gelassenen auswählen",
                   command=select_only_allowed).pack(anchor="w")

        tree.bind("<Button-1>", click)
        tree.bind("<space>",lambda _: toggle(tree.focus()))
        source.bind("<<ComboboxSelected>>", load)
        query.trace_add("write",draw)
        source.current(0)
        load()
