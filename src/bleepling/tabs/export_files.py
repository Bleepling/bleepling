"""Choose individual output files, their names and their common destination."""
import math
import os
import re
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from bleepling.services.omissions import duration as kept_duration, kept_ranges, omissions
from bleepling.utils.window_placement import AnchoredDialog
from bleepling.tabs.film_cards import assignment, card_path


def safe_stem(title):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip()[:120].rstrip(" .")


def pick_outputs(owner, scope, medium, selected):
    cat = owner.cat
    active = owner.active()
    folder = cat.export_folder(active, medium)
    rows = []
    lengths = []
    records = cat.recordings() if scope in ("Kapitel","Tag","Alle Aufnahmen") else [active]
    for rec in records:
        key = rec["id"]
        stem = Path(rec["path"]).stem
        if scope == "Tag" and rec["day"] != active["day"]:
            continue
        if scope == "Kapitel":
            if not cat.path(key).is_file():
                continue
            removed = omissions(cat,key)
            for chapter in cat.chapters(key):
                if chapter["is_film"]:
                    cid = chapter["id"]
                    on = key == active["id"] and (selected is None or cid in selected)
                    lengths.append(kept_duration(kept_ranges(chapter["start"],chapter["end"],removed)))
                    rows.append(((key,cid),stem,chapter["title"],on))
        elif medium == "Audio" or rec["width"]:
            start = max(0,min(rec["position"]-5,rec["duration"]-60)) if scope.startswith("Prüfmuster") else 0
            end = min(rec["duration"],start+60) if scope.startswith("Prüfmuster") else rec["duration"]
            lengths.append(kept_duration(kept_ranges(start,end,omissions(cat,key))))
            rows.append(((key,0),stem,stem + ("-Probe" if scope.startswith("Prüfmuster") else ""),True))
    if not rows:
        raise ValueError("Für diese Auswahl sind keine Ausgaben vorhanden.")
    dialog = AnchoredDialog(owner, kind="export_file_selection")
    dialog.title("Dateien für die Ausgabe auswählen")
    dialog.grab_set()
    frame = ttk.Frame(dialog,padding=12)
    frame.pack(fill="both",expand=True)
    transcript = tk.BooleanVar(dialog, value=scope=="Kapitel" or (medium=="Video" and not scope.startswith("Prüfmuster")))
    ttk.Checkbutton(frame, text="Transkript als TXT mitspeichern", variable=transcript).pack(anchor="w")
    film_cards = scope=="Kapitel" and medium=="Video"
    attached = {row[0]: card for row in rows if film_cards and (card := assignment(cat, *row[0]))}
    template = tk.BooleanVar(dialog, value=film_cards and cat.pref("film-titelvorlage")=="1")
    seconds = tk.StringVar(dialog, value=cat.pref("film-titelvorlage-sekunden","3"))
    both = tk.BooleanVar(dialog, value=cat.pref("film-titelvorlage-am-ende")=="1")
    if film_cards:
        line = ttk.Frame(frame)
        line.pack(fill="x")
        ttk.Checkbutton(line,text="Vorlage für Filme ohne eigene Karte",variable=template).pack(side="left")
        ttk.Spinbox(line,from_=0.1,to=600,increment=.5,width=5,textvariable=seconds).pack(side="left",padx=4)
        ttk.Label(line,text="Sekunden").pack(side="left")
        end_card = ttk.Checkbutton(line, text="Auch am Ende zeigen", variable=both)
        end_card.pack(side="left", padx=8)
        def enable_end(*_):
            end_card.state(["!disabled"] if template.get() else ["disabled"])
        template.trace_add("write", enable_end)
        enable_end()
    ttk.Label(frame,text="Jeder angehakte Film wird als eigene Datei gespeichert." if scope=="Kapitel"
              else "Die gesamte Aufnahme wird ausgegeben, einschließlich Vor- und Nachlauf." if scope=="Aufnahme"
              else "Wähle die gewünschten Dateien.").pack(anchor="w")
    line = ttk.Frame(frame)
    line.pack(fill="x",pady=5)
    destination = tk.StringVar(dialog,value=str(folder))
    ttk.Label(line,text="Zielordner").pack(side="left")
    ttk.Entry(line,textvariable=destination,width=48).pack(side="left",fill="x",expand=True,padx=6)
    def choose():
        chosen = filedialog.askdirectory(parent=dialog,initialdir=destination.get() or folder,mustexist=True)
        if chosen:
            destination.set(chosen)
    ttk.Button(line,text="Ordner wählen …",command=choose).pack(side="left")
    area = ttk.Frame(frame)
    area.pack(fill="both",expand=True)
    tree = ttk.Treeview(area,columns=("use","source","name"),show="headings",height=min(12,len(rows)),selectmode="browse")
    for col,title,width in (("use","Ausgeben",80),("source","Aufnahme",180),("name","Dateiname",300)):
        tree.heading(col,text=title)
        tree.column(col,width=width,stretch=col!="use")
    preview = None
    cfg = cat.project.read_settings()
    fixed = cfg.get("render_cards",{}).get("intro",{})
    if medium=="Video" and (film_cards or fixed):
        from PIL import Image, ImageTk
        preview = tk.Canvas(area,width=312,height=176,background="#282828",highlightthickness=0)
        preview.pack(side="right",fill="both",expand=True,padx=(8,0))
        pending = None
        loaded = False
        def current_card():
            nonlocal loaded
            card = attached.get(rows[current][0]) if current is not None else None
            if card:
                with Image.open(card_path(owner, card, rows[current][2])) as source:
                    image = source.convert("RGB")
            elif template.get():
                designer = owner.app.titlecards_tab
                if not loaded:
                    loaded = designer.load_state(redraw=False)
                if not loaded:
                    raise ValueError("Bitte zuerst eine Titelkarte gestalten.")
                image = designer.render_image(show_placeholders=False,film_title=film_title.get().strip())
            elif fixed:
                with Image.open(cat.project.root/fixed["path"]) as source:
                    image = source.convert("RGB")
            else:
                raise ValueError("Kein Vorspann ausgewählt")
            return image

        def play_card():
            from bleepling.tabs.timed_card import timed_card
            try:
                card = attached.get(rows[current][0])
                delay = card["seconds"] if card else seconds.get() if template.get() else fixed.get("seconds",3)
                timed_card(dialog,current_card(),delay)
            except (ValueError,OSError) as exc:
                messagebox.showerror("Titelkartenvorschau",str(exc),parent=dialog)
        ttk.Button(frame,text="Karte für eingestellte Dauer ansehen",command=play_card).pack(anchor="w")
        def paint():
            nonlocal pending, loaded
            pending = None
            preview.delete("all")
            w,h = preview.winfo_width(),preview.winfo_height()
            try:
                image = current_card()
                image.thumbnail((max(1,w),max(1,h)),Image.Resampling.LANCZOS)
                preview.photo = ImageTk.PhotoImage(image,master=dialog)
                preview.create_image(w/2,h/2,image=preview.photo)
            except (OSError, ValueError) as exc:
                preview.create_text(w/2,h/2,text=str(exc),fill="white",width=max(1,w-8))
        def refresh_card(*_):
            nonlocal pending
            if pending is not None:
                preview.after_cancel(pending)
            pending = preview.after(100,paint)
        preview.bind("<Configure>",refresh_card)
        preview.bind("<Destroy>",lambda _: preview.after_cancel(pending) if pending is not None else None)
        template.trace_add("write",refresh_card)
    scroll = ttk.Scrollbar(area,command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right",fill="y")
    tree.pack(fill="both",expand=True)
    names = [safe_stem(r[2]) for r in rows]
    enabled = [r[3] for r in rows]
    from bleepling.services.export_size import reference_rate, size_range, size_label
    records_by_id = {r["id"]:r for r in records}
    reference = {key:reference_rate(cat,records_by_id[key]) for key in {r[0][0] for r in rows}} if medium=="Video" else {}
    estimate_label = ttk.Label(frame)
    estimate_label.pack(anchor="w",pady=3)
    def update_size(*_):
        lo = hi = 0
        cards = cfg.get("render_cards",{}) if medium=="Video" else {}
        try:
            lead = float(seconds.get().replace(",",".")) if template.get() else cards.get("intro",{}).get("seconds",0)
        except ValueError:
            estimate_label.configure(text="Bitte eine gültige Dauer eingeben.")
            return
        for i,row in enumerate(rows):
            if enabled[i]:
                rec = records_by_id[row[0][0]]
                tail = lead if template.get() and both.get() else cards.get("outro",{}).get("seconds",0)
                length = lengths[i]+(2*attached[row[0]]["seconds"] if row[0] in attached else lead+tail)
                lower,upper = size_range(length,rec["width"],rec["height"],cfg,medium=="Video",reference.get(rec["id"]))
                lo += lower
                hi += upper
        estimate_label.configure(text=f"Geschätzte Mediengröße für die Auswahl: {size_label(lo,hi)} (je Fassung)")
    for var in (seconds,template,both):
        var.trace_add("write",update_size)
    update_size()
    def display(i):
        return ("☑" if enabled[i] else "☐",rows[i][1],names[i])
    for i in range(len(rows)):
        tree.insert("","end",iid=str(i),values=display(i))
    line = ttk.Frame(frame)
    line.pack(fill="x",pady=6)
    ttk.Label(line,text="Dateiname ohne Endung").pack(side="left")
    name = tk.StringVar(dialog)
    ttk.Entry(line,textvariable=name).pack(side="left",fill="x",expand=True,padx=6)
    titles = [attached.get(row[0], {}).get("card_text", row[2]) for row in rows]
    film_title = tk.StringVar(dialog)
    if film_cards:
        title_line = ttk.Frame(frame)
        title_line.pack(fill="x", pady=(0,6))
        card_label = ttk.Label(title_line,text="Titel auf der Folie")
        card_label.pack(side="left")
        title_entry = ttk.Entry(title_line,textvariable=film_title)
        title_entry.pack(side="left",fill="x",expand=True,padx=6)
    if preview is not None:
        film_title.trace_add("write", refresh_card)
    current = None
    def change_title(*_):
        if current is not None:
            titles[current] = film_title.get()
    film_title.trace_add("write",change_title)
    def change_name(*_):
        if current is not None:
            names[current] = name.get()
            tree.item(str(current),values=display(current))
    def select(_=None):
        nonlocal current
        if tree.selection():
            current = int(tree.selection()[0])
            if film_cards:
                card = attached.get(rows[current][0])
                title_entry.configure(state="readonly" if card else "normal")
                card_label.configure(text=f"Eigene Karte · Anfang und Ende je {card['seconds']:g} s" if card else "Titel auf der Folie")
            name.set(names[current])
            film_title.set(titles[current])
    name.trace_add("write",change_name)
    tree.bind("<<TreeviewSelect>>",select)
    first = next((i for i,on in enumerate(enabled) if on),0)
    tree.selection_set(str(first))
    tree.focus(str(first))
    tree.see(str(first))
    select()
    def toggle(item):
        if item:
            i=int(item)
            enabled[i]=not enabled[i]
            tree.item(item,values=display(i))
            update_size()
        return "break"
    tree.bind("<space>",lambda _:toggle(tree.focus()))
    tree.bind("<Button-1>",lambda e:toggle(tree.identify_row(e.y)) if tree.identify_column(e.x)=="#1" else None)
    def select_all(mode):
        for i in range(len(rows)):
            enabled[i] = mode=="all" or (mode=="current" and rows[i][0][0]==active["id"])
            tree.item(str(i),values=display(i))
        update_size()
    line = ttk.Frame(frame)
    line.pack(fill="x")
    ttk.Button(line,text="Alle auswählen",command=lambda:select_all("all")).pack(side="left")
    if scope=="Kapitel":
        ttk.Button(line,text="Alle dieser Aufnahme",command=lambda:select_all("current")).pack(side="left")
    ttk.Button(line,text="Auswahl leeren",command=lambda:select_all("none")).pack(side="left")
    result = None
    def accept():
        nonlocal result
        folder = Path(destination.get().strip()).expanduser()
        files = {row[0]:names[i].strip() for i,row in enumerate(rows) if enabled[i]}
        error = ""
        if not files:
            error = "Bitte mindestens eine Datei anhaken."
        elif not folder.is_absolute() or not folder.is_dir():
            error = "Bitte einen vorhandenen Zielordner auswählen."
        elif any(not n or safe_stem(n)!=n or getattr(os.path, "isreserved", lambda _: False)(n) for n in files.values()):
            error = "Bitte gültige Dateinamen mit höchstens 120 Zeichen eingeben."
        elif len({n.casefold() for n in files.values()})!=len(files):
            error = "Zwei Ausgaben haben denselben Namen. Bitte benenne eine davon um."
        if error:
            messagebox.showerror("Dateiauswahl",error,parent=dialog)
            return
        card_titles = {}
        duration = None
        if template.get():
            try:
                duration = float(seconds.get().replace(",","."))
                if not math.isfinite(duration) or duration <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Titelkarte","Bitte eine positive Anzeigedauer eingeben.",parent=dialog)
                return
            card_titles = {row[0]:titles[i].strip() for i,row in enumerate(rows) if enabled[i] and row[0] not in attached}
            if not all(card_titles.values()):
                messagebox.showerror("Titelkarte","Bitte für jeden angehakten Film einen Folientitel eingeben.",parent=dialog)
                return
        result = (folder.resolve(),files,transcript.get(),card_titles,duration,both.get())
        dialog.destroy()
    ttk.Button(line,text="Auswahl übernehmen",command=accept).pack(side="right")
    ttk.Button(line,text="Abbrechen",command=dialog.destroy).pack(side="right",padx=4)
    dialog.wait_window()
    return result
