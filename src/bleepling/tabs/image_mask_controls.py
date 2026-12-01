"""Draw a rectangle on the fitted source picture and finish it at the playback cursor."""
import math
import json
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk

from bleepling.services.image_masks import DEFAULT_STYLE, STAMP_SIZES, mask_style, masks, save_mask, validate_style
from bleepling.services.recordings import stamp
from bleepling.services.time_service import format_time_point as clock


def paint_stamp(canvas, box, style):
    x, y, r, b = box
    canvas.create_rectangle(x, y, r, b, fill=style["fill"], outline="")
    label = style["label"]
    if label:
        pixels = max(1, int(min((b-y)*STAMP_SIZES[style["size"]], (r-x)/(len(label)*.75))))
        item = canvas.create_text((x+r)/2, (y+b)/2, text=label, fill=style["ink"], font=("Arial", -pixels))
        left, top, right, bottom = canvas.bbox(item)
        if left < x or right > r or top < y or bottom > b:
            canvas.delete(item)


def paint_masks(player):
    canvas = player.screen
    left, top, width, height = player.image_bounds

    def bounds(rect):
        x, y, right, bottom = rect
        return (left + math.floor(x * width), top + math.floor(y * height),
                left + math.ceil(right * width), top + math.ceil(bottom * height))

    for mask in player.image_masks:
        when = player.picture_time
        if when is None or not mask["start"]-.001 <= when <= mask["end"]+.001:
            continue
        paint_stamp(canvas, bounds([mask[k] for k in ("x0","y0","x1","y1")]), mask.get("style", DEFAULT_STYLE))
    if player.draft_rect:
        canvas.create_rectangle(*bounds(player.draft_rect), outline="#ffd54b", width=3, dash=(6, 3))


class MaskControls(ttk.Frame):
    lead_times = {"0 s": 0, "0,5 s": 0.5, "1 s": 1}

    def __init__(self, player, cat, key):
        super().__init__(player)
        self.player, self.cat, self.key = player, cat, key
        self.source = stamp(cat.path(key))
        self.drawing = False
        self.anchor = self.start = None
        self.action = ttk.Button(self, text="Bildbereich schwärzen …", command=self.toggle)
        self.action.pack(side="left")
        ttk.Label(self, text="Vorlauf").pack(side="left", padx=(8, 3))
        self.lead = ttk.Combobox(self, values=tuple(self.lead_times), width=5, state="readonly")
        previous = cat.pref("image_mask_lead", "0,5 s")
        self.lead.set(previous if previous in self.lead_times else "0,5 s")
        self.lead.pack(side="left")
        self.lead.bind("<<ComboboxSelected>>", self.change_lead)
        self.manage = ttk.Button(self, command=self.show_list)
        self.manage.pack(side="left", padx=4)
        ttk.Button(self, text="Stempel gestalten …", command=self.design).pack(side="left")
        self.cancel = ttk.Button(self, text="Verwerfen", command=self.reset)
        self.reload()
        for event, callback in (("<ButtonPress-1>",self.press),("<B1-Motion>",self.drag),
                                ("<ButtonRelease-1>",self.release)):
            player.screen.bind(event, callback, add="+")

    def reload(self):
        self.player.image_masks = masks(self.cat, self.key)
        self.manage.configure(text=f"Schwärzungen ({len(self.player.image_masks)})")
        self.player.paint()

    def reset(self):
        self.drawing = False
        self.start = self.anchor = self.player.draft_rect = None
        self.player.screen.configure(cursor="")
        self.cancel.pack_forget()
        self.action.configure(text="Bildbereich schwärzen …", state="normal")
        self.player.message.set(self.player.playback_note)
        self.player.paint()

    def toggle(self):
        p = self.player
        if self.start is None:
            if p.playing:
                p.pause()
            self.drawing = True
            p.screen.configure(cursor="crosshair")
            self.action.configure(text="Rechteck im Bild ziehen", state="disabled")
            self.cancel.pack(side="left")
            p.message.set("Im angehaltenen Bild den zu verdeckenden Bereich mit der Maus aufziehen.")
            return
        if p.playing:
            p.pause()
        try:
            if self.source != stamp(self.cat.path(self.key)):
                raise ValueError("Die Aufnahme wurde geändert. Bitte Schritt 5 erneut öffnen.")
            if p.position < self.frame_start or p.position <= self.start:
                raise ValueError("Gehe zuerst zum letzten Bild, das geschwärzt werden soll.")
            save_mask(self.cat, self.key, self.start, p.position, p.draft_rect)
        except (ValueError, OSError) as exc:
            messagebox.showwarning("Bildschwärzung", str(exc), parent=self)
            return
        self.reset()
        self.reload()
        p.message.set("Schwärzung gespeichert. Sie wird beim erneuten Ausgeben in den Film eingerechnet.")

    def point(self, event, clamp):
        x, y, w, h = self.player.image_bounds
        u, v = (event.x-x)/w, (event.y-y)/h
        if not clamp and not (0 <= u <= 1 and 0 <= v <= 1):
            return None
        return max(0,min(1,u)), max(0,min(1,v))

    def press(self, event):
        p = self.player
        if self.drawing and not p.playing and p.picture_time is not None and not p.future and not p.pending_frame:
            self.anchor = self.point(event, False)
            self.frame_start = p.picture_time

    def drag(self, event):
        if self.anchor is not None:
            x,y = self.anchor
            u,v = self.point(event, True)
            self.player.draft_rect = (min(x,u),min(y,v),max(x,u),max(y,v))
            self.player.paint()

    def release(self, event):
        if self.anchor is None:
            return
        self.drag(event)
        self.anchor = None
        x,y,r,b = self.player.draft_rect
        _,_,w,h = self.player.image_bounds
        if (r-x)*w < 3 or (b-y)*h < 3:
            self.player.draft_rect = None
            self.player.paint()
            return
        self.drawing = False
        self.player.screen.configure(cursor="")
        self.action.configure(text="Schwärzung hier beenden", state="normal")
        self.update_start()

    def change_lead(self, event):
        self.cat.remember("image_mask_lead", self.lead.get())
        if self.start is not None:
            self.update_start()

    def update_start(self):
        self.start = max(0, self.frame_start - self.lead_times[self.lead.get()])
        self.player.message.set(f"Beginn {clock(self.start)}. Bis zum letzten betroffenen Bild abspielen oder springen.")

    def design(self):
        if self.player.playing:
            self.player.pause()
        dlg = tk.Toplevel(self)
        dlg.title("Stempel gestalten")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()
        pane = ttk.Frame(dlg, padding=12)
        pane.pack(fill="both", expand=True)
        settings = mask_style(self.cat)
        label = tk.StringVar(dlg, settings["label"])
        size = tk.StringVar(dlg, settings["size"])
        ttk.Label(pane, text="Für alle Bildschwärzungen in diesem Projekt").pack(anchor="w")
        preview = tk.Canvas(pane, width=340, height=94, highlightthickness=0)
        preview.pack(pady=8)
        def values():
            return dict(settings, label=label.get().strip(), size=size.get())
        def refresh(*_):
            preview.delete("all")
            paint_stamp(preview, (8, 8, 332, 86), values())
        def choose(key):
            color = colorchooser.askcolor(color=settings[key], parent=dlg)[1]
            if color:
                settings[key] = color
                refresh()
        colors = ttk.Frame(pane)
        colors.pack(anchor="w")
        ttk.Button(colors, text="Flächenfarbe …", command=lambda: choose("fill")).pack(side="left")
        ttk.Button(colors, text="Schriftfarbe …", command=lambda: choose("ink")).pack(side="left", padx=4)
        ttk.Label(pane, text="Stempeltext (leer für eine reine Farbfläche)").pack(anchor="w", pady=(8, 0))
        ttk.Entry(pane, textvariable=label).pack(fill="x")
        ttk.Label(pane, text="Schriftgröße").pack(anchor="w", pady=(8, 0))
        ttk.Combobox(pane, values=tuple(STAMP_SIZES), state="readonly", textvariable=size).pack(anchor="w")
        label.trace_add("write", refresh)
        size.trace_add("write", refresh)
        refresh()
        def save():
            try:
                style = validate_style(values())
            except ValueError as exc:
                messagebox.showwarning("Stempeltext", str(exc), parent=dlg)
                return
            self.cat.remember("image_mask_style", json.dumps(style))
            self.reload()
            dlg.destroy()
        buttons = ttk.Frame(pane)
        buttons.pack(anchor="e", pady=(10, 0))
        ttk.Button(buttons, text="Abbrechen", command=dlg.destroy).pack(side="left")
        ttk.Button(buttons, text="Für Projekt übernehmen", command=save).pack(side="left", padx=4)

    def show_list(self):
        p = self.player
        p.pause()
        dlg = tk.Toplevel(self)
        dlg.title("Gespeicherte Bildschwärzungen")
        dlg.transient(self.winfo_toplevel())
        listing = tk.Listbox(dlg, width=58, height=10, exportselection=False)
        listing.pack(fill="both", expand=True, padx=8, pady=8)
        items = masks(self.cat,self.key)
        for m in items:
            listing.insert("end", f"{clock(m['start'])} bis {clock(m['end'])}    ·    "
                           f"Position {m['x0']:.0%} von links, {m['y0']:.0%} von oben")
        def selected():
            sel = listing.curselection()
            return items[sel[0]] if sel else None
        def jump():
            m = selected()
            if m:
                p.seek(m["start"])
                dlg.destroy()
        def remove():
            m = selected()
            if m and messagebox.askyesno("Schwärzung entfernen", "Diesen Bildbereich wieder freigeben?", parent=dlg):
                self.cat.change("DELETE FROM image_mask WHERE id=? AND rec=?", (m["id"], self.key))
                self.reload()
                dlg.destroy()
        row = ttk.Frame(dlg)
        row.pack(fill="x",padx=8,pady=6)
        ttk.Button(row,text="Zum Beginn",command=jump).pack(side="left")
        ttk.Button(row,text="Entfernen",command=remove).pack(side="left",padx=5)
        ttk.Button(row,text="Schließen",command=dlg.destroy).pack(side="right")
        listing.bind("<Double-1>",lambda _:jump())
