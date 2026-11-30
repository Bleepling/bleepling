"""Select omissions at the player cursor and audition the actual join."""
import tkinter as tk
from bisect import bisect_right
from tkinter import messagebox, ttk

from bleepling.services.omissions import add_omission, duration, film_time, kept_ranges, omissions, shift_boundary, slice_ranges
from bleepling.services.time_service import format_time_point as clock


class OmissionTab(ttk.Frame):
    def __init__(self, parent, cat, rec, player, button, parse):
        super().__init__(parent,padding=7)
        key = rec["id"]
        self.start = tk.StringVar(self)
        self.end = tk.StringVar(self)
        ttk.Label(self,text="Schraffierte Bereiche auf der Zeitachse werden ausgelassen. Setze beide Grenzen an der Abspielposition oder gib die Zeiten ein.",
                  wraplength=320).pack(anchor="w",pady=4)
        def capture(var):
            player.pause()
            var.set(clock(player.current()))
        for var,label in ((self.start,"Auslassen ab hier"),(self.end,"Weiter ab hier")):
            row = ttk.Frame(self)
            row.pack(fill="x",pady=2)
            button(row,label,lambda v=var:capture(v))
            ttk.Entry(row,textvariable=var,width=16).pack(side="right")
        def store():
            if not self.start.get() or not self.end.get():
                raise ValueError("Bitte zuerst den Beginn und das Ende der Unterbrechung setzen.")
            oid = add_omission(cat,key,parse(self.start.get()),parse(self.end.get()))
            self.start.set("")
            self.end.set("")
            refresh(oid)
        # Die Hauptaktionen haben eine eigene Zeile, damit die Liste unter den Zeitfeldern bleibt.
        save_row = ttk.Frame(self)
        save_row.pack(fill="x",pady=4)
        button(save_row,"Passage speichern",store)
        listing = ttk.Frame(self)
        listing.pack(fill="both",expand=True)
        self.tree = ttk.Treeview(listing,columns=("start","end"),show="headings",height=6,selectmode="browse")
        for col,text in (("start","Auslassen ab"),("end","Weiter ab")):
            self.tree.heading(col,text=text)
            self.tree.column(col,width=125)
        scroll = ttk.Scrollbar(listing,command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        self.tree.pack(fill="both",expand=True)
        status = tk.StringVar(self)
        ttk.Label(self,textvariable=status).pack(anchor="w")
        items = {}
        def refresh(oid=None):
            items.clear()
            self.tree.delete(*self.tree.get_children())
            for row in omissions(cat,key):
                item = str(row["id"])
                items[item]=row
                self.tree.insert("","end",iid=item,values=(clock(row["start"]),clock(row["end"])))
            player.timeline_omissions = list(items.values())
            player.draw_chapters()
            if items:
                item = str(oid) if str(oid) in items else next(iter(items))
                self.tree.selection_set(item)
                self.tree.see(item)
            status.set(f"{len(items)} Passage(n) · {clock(sum(r['end']-r['start'] for r in items.values()))} ausgelassen")
        def suggest_between(markers):
            player.pause()
            point = player.current()
            points = sorted({m["start"] for m in markers})
            if len(points) < 2 or not points[0] <= point <= points[-1]:
                raise ValueError("Setze eine Schnittmarke am Anfang und eine am Ende der Passage. "
                                 "Stelle den Abspielzeiger zwischen diese beiden Marken.")
            right = min(bisect_right(points, point), len(points) - 1)
            start, end = points[right-1], points[right]
            if not messagebox.askokcancel(
                "Passage zwischen Schnittmarken auslassen",
                f"Von {clock(start)} bis {clock(end)} auslassen?\nDauer: {clock(end - start)}"
                "\n\nDieser Abschnitt entfällt im Film mit Bild, Ton und Filmtranskript.",
                parent=self.winfo_toplevel(),
            ):
                return False
            refresh(add_omission(cat, key, start, end))
            return True

        self.suggest_between = suggest_between
        def selected():
            if not self.tree.selection():
                raise ValueError("Wähle eine gespeicherte Passage.")
            return items[self.tree.selection()[0]]
        def listen():
            row = selected()
            spans = kept_ranges(0,rec["duration"],list(items.values()))
            join = film_time(row["start"],spans)
            preview = slice_ranges(spans,max(0,join-3),min(duration(spans),join+3))
            if not preview:
                raise ValueError("Die Auslassungen umfassen die gesamte Aufnahme.")
            player.play(preview[0][0],preview[-1][1],spans=preview)
        def restore():
            cat.change("DELETE FROM omission WHERE rec=? AND id=?",(key,selected()["id"]))
            refresh()
        def adjust(edge, delta):
            oid = shift_boundary(cat, key, selected(), edge, delta)
            refresh(oid)
            listen()

        fine = ttk.LabelFrame(self, text="Grenze verschieben und Übergang anhören (ms)")
        fine.pack(fill="x", pady=3)
        for edge, caption in (("start", "Anfang"), ("end", "Ende")):
            row = ttk.Frame(fine)
            row.pack(fill="x")
            ttk.Label(row, text=caption, width=7).pack(side="left")
            for delta in (-100, -50, 50, 100):
                control = button(row, f"{delta:+d}", lambda e=edge, d=delta: adjust(e, d))
                control.configure(width=5)
        tools = ttk.Frame(self)
        tools.pack(fill="x",pady=4)
        button(tools,"Übergang prüfen",listen)
        button(tools,"Wieder einschließen",restore)
        self.tree.bind("<Double-1>",lambda _: tools.winfo_children()[0].invoke())
        refresh()
