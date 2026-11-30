"""Project settings used by both guided and queued exports."""
import math
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from bleepling.models.project import COMPACT_EXPORT_SETTINGS
from bleepling.services.export_cards import image_hint
from bleepling.tabs.settings_tab import RENDER_PRESET_OPTIONS, RENDER_SCALE_OPTIONS
from bleepling.utils.window_placement import AnchoredDialog


def output_settings(owner):
    cat = owner.cat
    if not cat:
        raise ValueError("Bitte zuerst ein Projekt öffnen.")
    project = cat.project
    settings = project.read_settings()
    dialog = AnchoredDialog(owner, kind="output_settings")
    dialog.title("Ausgabeeinstellungen")
    dialog.grab_set()
    # Die Schaltflächenzeile vor dem Formular einplanen, damit sie auch bei kleiner wiederhergestellter Fenstergröße Platz hat.
    buttons = ttk.Frame(dialog, padding=(12, 6))
    buttons.pack(side="bottom", fill="x")
    frame = ttk.Frame(dialog, padding=14)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(1, weight=1)
    variables = {}
    fields = (
        ("Tonkanäle", "render_channels", ("Wie Quelle", "Mono")),
        ("Videoformat", "render_format", ("MP4", "MKV")),
        ("Auflösung", "render_scale", RENDER_SCALE_OPTIONS),
        ("Videoqualität (kleinerer Wert = höhere Qualität)", "render_quality", list(range(18, 39))),
        ("Kompressionsgeschwindigkeit", "render_preset", RENDER_PRESET_OPTIONS),
        ("Audio-Bitrate", "render_audio_bitrate", ["64k", "96k", "128k", "160k", "192k"]),
        ("Video-Encoder", "render_backend", ["auto", "gpu", "cpu"]),
    )
    for row, (label, key, choices) in enumerate(fields):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
        var = variables[key] = tk.StringVar(dialog, value=settings.get(key,choices[0]))
        ttk.Combobox(frame, textvariable=var, values=choices, state="readonly", width=34).grid(
            row=row, column=1, columnspan=3, sticky="ew", padx=(8, 0))

    def compact_profile():
        for key, value in COMPACT_EXPORT_SETTINGS.items():
            variables[key].set(value)

    ttk.Button(frame, text="Kleinere Datei", command=compact_profile).grid(row=7,column=1,sticky="w",pady=6)
    rec = cat.recording(int(cat.pref("active"))) if cat.pref("active") else None
    hint = ttk.Label(frame, wraplength=620)
    hint.grid(row=8, column=0, columnspan=4, sticky="w")
    def show_size(*_):
        hint.configure(text=image_hint(rec, variables["render_scale"].get()))
    variables["render_scale"].trace_add("write", show_size)
    show_size()
    cards = {}
    for index, (side, label) in enumerate((("intro", "Vorspann"), ("outro", "Abspann"))):
        row = 9 + index * 2
        saved = settings.get("render_cards", {}).get(side, {})
        image = tk.StringVar(dialog, value=saved.get("path", ""))
        duration = tk.StringVar(dialog, value=saved.get("seconds", 3))
        cards[side] = image, duration
        ttk.Label(frame,text=label + " (Standardbild)").grid(row=row,column=0,sticky="w")
        ttk.Entry(frame,textvariable=image,state="readonly").grid(row=row,column=1,sticky="ew",padx=8)
        def choose(var=image):
            directory = project.titlecards_output_dir
            path = filedialog.askopenfilename(parent=dialog, initialdir=directory if directory.is_dir() else project.root,
                                              filetypes=[("Bilder","*.png *.jpg *.jpeg *.bmp *.webp")])
            if path:
                var.set(cat.stored_path(Path(path)))
        ttk.Button(frame,text="Bild wählen …",command=choose).grid(row=row,column=2)
        ttk.Button(frame,text="Entfernen",command=lambda var=image: var.set("")).grid(row=row,column=3)
        ttk.Label(frame,text="Anzeigedauer in Sekunden").grid(row=row+1,column=0,sticky="w")
        ttk.Spinbox(frame,from_=0.1,to=600,increment=.5,textvariable=duration,width=8).grid(row=row+1,column=1,sticky="w",padx=8,pady=(0,8))

    def save():
        values = {key: v.get() for key,v in variables.items()}
        values["render_quality"] = int(values["render_quality"])
        selected = {}
        for side,(image,duration) in cards.items():
            if image.get():
                try:
                    seconds = float(duration.get().replace(",", "."))
                    if not math.isfinite(seconds) or seconds <= 0:
                        raise ValueError
                except ValueError:
                    messagebox.showerror("Anzeigedauer","Gib eine positive Dauer in Sekunden ein.",parent=dialog)
                    return
                if not (project.root / image.get()).is_file():
                    messagebox.showerror("Titelkarte","Das gewählte Bild ist nicht mehr vorhanden.",parent=dialog)
                    return
                selected[side] = dict(path=image.get(), seconds=seconds)
        values["render_cards"] = selected
        changes = {k:v for k,v in values.items() if v != settings.get(k, {} if k=="render_cards" else None)}
        if changes:
            try:
                project.write_settings(changes)
            except OSError as exc:
                messagebox.showerror("Speichern fehlgeschlagen", str(exc), parent=dialog)
                return
            expert = owner.app.settings_tab
            pending = owner.app.editor_changed(expert)
            for key in variables.keys() & changes.keys():
                if hasattr(expert,key):
                    getattr(expert,key).set(values[key])
            if not pending:
                owner.app.remember_editor(expert)
        dialog.destroy()

    ttk.Button(buttons,text="Abbrechen",command=dialog.destroy).pack(side="right")
    ttk.Button(buttons,text="Für dieses Projekt speichern",command=save).pack(side="right",padx=4)
    dialog.protocol("WM_DELETE_WINDOW", save)
    dialog.bind("<Control-s>", lambda _: save())
    dialog.minsize(360, 150)

    from bleepling.services.export_size import reference_rate, size_range, size_label
    if cat.pref("active"):
        rec = owner.active()
        selected = owner.selected_chapters() if hasattr(owner,"selected_chapters") else []
        from bleepling.services.omissions import kept_ranges, omissions, duration as kept_duration
        removed = omissions(cat,rec["id"])
        lengths = [kept_duration(kept_ranges(ch["start"],ch["end"],removed))
                   for ch in cat.chapters(rec["id"]) if ch["id"] in selected]
        scope = f"{len(lengths)} markierte Filme" if lengths else "ganze aktive Aufnahme"
        lengths = lengths or [kept_duration(kept_ranges(0,rec["duration"],removed))]
        video = (owner.medium if hasattr(owner,"medium") else owner.mode).get()=="Video"
        reference = reference_rate(cat,rec) if video else None
        estimate = ttk.Label(frame)
        estimate.grid(row=13,column=0,columnspan=4,sticky="w",pady=4)
        def update_size(*_):
            cfg = {key:var.get() for key,var in variables.items()}
            try:
                extra = sum(float(v.get().replace(",",".")) for img,v in cards.values() if video and img.get())
                low,high = size_range(sum(lengths)+extra*len(lengths),rec["width"],rec["height"],cfg,video,reference)
                basis = "bisherige Ausgabe" if reference else "Richtwert"
                estimate.configure(text=f"Geschätzte Mediengröße ({scope}): {size_label(low,high)} · {basis}")
            except ValueError:
                estimate.configure(text="Für die Schätzung bitte gültige Zahlen eingeben.")
        for var in [*variables.values(),*(v for pair in cards.values() for v in pair)]:
            var.trace_add("write",update_size)
        update_size()
