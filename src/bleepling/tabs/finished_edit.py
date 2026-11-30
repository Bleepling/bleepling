"""Trim a finished video, or add still images, while keeping the original export."""
import math
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from bleepling.services.finished_edit import finish_copy, inspect_movie
from bleepling.services.recording_workflow import Workflow
from bleepling.services.time_service import format_time_point, parse_time_point
from bleepling.utils.background import run_background
from bleepling.utils.window_placement import AnchoredDialog


def edit_finished(player, catalogue, job, source, cursor):
    duration,_,_ = inspect_movie(source)
    dlg = AnchoredDialog(player,kind="finished_edit")
    dlg.title("Nachschnitt und Titelkarten")
    dlg.grab_set()
    box = ttk.Frame(dlg,padding=12)
    box.pack(fill="both",expand=True)
    box.columnconfigure(1,weight=1)
    start = tk.StringVar(dlg,value=format_time_point(max(0,min(cursor,duration))))
    end = tk.StringVar(dlg,value=format_time_point(duration))
    for i,(caption,var) in enumerate((("Neuer Beginn",start),("Neues Ende",end))):
        ttk.Label(box,text=caption).grid(row=i,column=0,sticky="w")
        ttk.Entry(box,textvariable=var,width=16).grid(row=i,column=1,sticky="w")
    def point(var):
        parsed = parse_time_point(var.get().strip())
        if parsed:
            return parsed.seconds
        return float(var.get().replace(",","."))
    ttk.Button(box,text="Gesamte Laufzeit verwenden",command=lambda:(start.set(format_time_point(0)),end.set(format_time_point(duration)))).grid(row=1,column=2)
    cards = {}
    for i,(side,caption) in enumerate((("intro","Neue Karte vorne"),("outro","Neue Karte hinten"))):
        path = tk.StringVar(dlg)
        secs = tk.StringVar(dlg,value="3")
        cards[side] = path,secs
        row=4+i
        def choose(var=path):
            result=filedialog.askopenfilename(parent=dlg,initialdir=catalogue.project.titlecards_output_dir,
                                               filetypes=[("Titelbilder","*.png *.jpg *.jpeg *.bmp *.webp")])
            if result:
                var.set(result)
        ttk.Button(box,text=caption+" …",command=choose).grid(row=row,column=0,sticky="w")
        ttk.Entry(box,textvariable=path,width=36).grid(row=row,column=1,sticky="ew")
        times = ttk.Frame(box)
        times.grid(row=row,column=2,sticky="w")
        ttk.Spinbox(times,from_=.1,to=600,increment=.5,width=5,textvariable=secs).pack(side="left")
        ttk.Label(times,text="Sek.").pack(side="left")
        def play_card(var=path,duration_var=secs):
            from PIL import Image
            from bleepling.tabs.timed_card import timed_card
            try:
                if not var.get():
                    raise ValueError("Bitte zuerst eine Titelkarte auswählen.")
                with Image.open(var.get()) as image:
                    timed_card(dlg,image,duration_var.get())
            except (OSError,ValueError) as exc:
                messagebox.showerror("Titelkartenvorschau",str(exc),parent=dlg)
        ttk.Button(times,text="Vorschau",command=play_card).pack(side="left")
        ttk.Button(times,text="Entfernen",command=lambda var=path:var.set("")).pack(side="left")
    def use_template():
        designer = player.master.app.titlecards_tab
        if not designer.load_state(redraw=False):
            messagebox.showerror("Titelkarte","Bitte zuerst eine gemeinsame Titelkarte gestalten.",parent=dlg)
            return
        title = simpledialog.askstring("Titelkarte","Titel auf der Folie",initialvalue=source.stem,parent=dlg)
        if title and title.strip():
            try:
                cards["intro"][0].set(str(designer.film_card(title.strip())))
            except Exception as exc:
                messagebox.showerror("Titelkarte",str(exc),parent=dlg)
    ttk.Button(box,text="Gemeinsame Vorlage als Vorspann …",command=use_template).grid(row=6,column=2)
    import json
    text = tk.BooleanVar(dlg,value=bool(json.loads(job["spec"]).get("chapter_transcript")))
    ttk.Checkbutton(box,text="Passendes Transkript als TXT speichern",variable=text).grid(row=6,column=0,columnspan=2,sticky="w")
    status = tk.StringVar(dlg)
    ttk.Label(box,textvariable=status).grid(row=7,column=0,columnspan=3,sticky="w")
    running = None
    percent = 0
    def tick():
        if running:
            status.set(f"Schnittkopie wird erstellt · {percent:.0f} %")
            dlg.after(350,tick)
    def close():
        if running:
            running.pause()
        else:
            dlg.destroy()
    dlg.protocol("WM_DELETE_WINDOW",close)
    def save():
        nonlocal running
        try:
            a,b = point(start),point(end)
            if not 0<=a<b<=duration+.001:
                raise ValueError("Beginn und Ende müssen innerhalb des Films liegen.")
            selected = {side:dict(path=Path(path.get()),seconds=float(sec.get().replace(",",".")))
                        for side,(path,sec) in cards.items() if path.get()}
            if any(not math.isfinite(c["seconds"]) or c["seconds"]<=0 or not c["path"].is_file() for c in selected.values()):
                raise ValueError("Bitte ein vorhandenes Bild und eine positive Dauer wählen.")
            destination = filedialog.asksaveasfilename(parent=dlg,title="Neue Schnittkopie speichern",initialdir=source.parent,
                initialfile=source.stem+"-Nachschnitt.mp4",filetypes=[("MP4-Video","*.mp4")],defaultextension=".mp4")
            if not destination:
                return
            with_text = text.get()
            flow = running = Workflow(catalogue)
            button.state(["disabled"])
            def progress(info):
                nonlocal percent
                percent=info["percent"]
            def done(result):
                nonlocal running
                running=None
                button.state(["!disabled"])
                try:
                    target=result.result()
                except InterruptedError:
                    status.set("Abgebrochen.")
                except Exception as exc:
                    messagebox.showerror("Nachschnitt",str(exc),parent=dlg)
                else:
                    messagebox.showinfo("Nachschnitt",f"{target.name} ist fertig und unter „Ausgabe und Aufträge“ verfügbar.",parent=dlg)
                    dlg.destroy()
            run_background(dlg,lambda:finish_copy(flow,job,source,Path(destination),a,b,selected,with_text,progress),done)
            tick()
        except Exception as exc:
            messagebox.showerror("Nachschnitt",str(exc),parent=dlg)
    button=ttk.Button(box,text="Als neue MP4 speichern …",command=save)
    button.grid(row=8,column=1,pady=6)
    ttk.Button(box,text="Abbrechen",command=close).grid(row=8,column=2)
    dlg.bind("<Destroy>",lambda e: running.pause() if e.widget is dlg and running else None,add="+")
