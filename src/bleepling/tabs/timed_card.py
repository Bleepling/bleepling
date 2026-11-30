"""Show a title card for its configured on-screen duration."""
import math
from tkinter import ttk
from PIL import Image, ImageTk
from bleepling.utils.window_placement import AnchoredDialog


def timed_card(owner, image, seconds):
    seconds = float(str(seconds).replace(",", "."))
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Bitte eine positive Anzeigedauer eingeben.")
    preview = AnchoredDialog(owner, kind="timed_card")
    preview.title(f"Titelkartenvorschau · {seconds:g} Sekunden")
    picture = image.copy()
    picture.thumbnail((min(960,owner.winfo_screenwidth()*3//4),
                       min(540,owner.winfo_screenheight()*2//3)), Image.Resampling.LANCZOS)
    label = ttk.Label(preview)
    label.photo = ImageTk.PhotoImage(picture,master=preview)
    label.configure(image=label.photo)
    label.pack(expand=True)
    preview.bind("<Escape>",lambda _:preview.destroy())
    started = False
    def mapped(event):
        nonlocal started
        # Die Anzeigedauer läuft ab dem ersten Einblenden des Vorschaufensters.
        if event.widget is preview and not started:
            started = True
            preview.after(max(1,round(seconds*1000)),preview.destroy)
    preview.bind("<Map>",mapped,add="+")
