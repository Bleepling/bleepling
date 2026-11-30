"""A film's saved title-card design and its display time at both ends."""
import json
import math
import tkinter as tk
from tkinter import ttk, messagebox

from bleepling.services.export_cards import image_hint
from bleepling.tabs.titlecards_tab import TitleCardsTab
from bleepling.utils.window_placement import AnchoredDialog


def assignment(cat, key, cid):
    return json.loads(cat.pref(f"filmkarte:{key}:{cid}", "null"))


def save_assignment(editor, cat, key, chapter, seconds):
    seconds = float(str(seconds).replace(",", "."))
    if not math.isfinite(seconds) or not 0 < seconds <= 600:
        raise ValueError("Bitte eine Anzeigedauer zwischen 0 und 600 Sekunden eingeben.")
    if not editor.save_state():
        raise ValueError("Die Gestaltung konnte nicht gespeichert werden.")
    text = editor.film_layout["titel"].strip()
    card = dict(layout=editor.film_layout, seconds=seconds, title=chapter["title"],
                path=cat.stored_path(editor.film_card(text)))
    if text != chapter["title"]:
        card["card_text"] = text
    cat.remember(f"filmkarte:{key}:{chapter['id']}", json.dumps(card))


def card_path(owner, card, title):
    path = owner.cat.project.root / card["path"]
    if ("card_text" in card or card["title"] == title) and path.is_file():
        return path
    title = card.get("card_text", title)
    editor = TitleCardsTab(owner, owner.app, film_title=title, layout=card["layout"])
    try:
        return editor.film_card(title)
    finally:
        editor.destroy()


def edit_film_card(owner, rec, chapter):
    cat = owner.cat
    key = rec["id"]
    card = assignment(cat, key, chapter["id"])
    dialog = AnchoredDialog(owner, kind="film_card_editor")
    dialog.title(f"Titelkarte für „{chapter['title']}“")
    dialog.geometry("1120x740")
    dialog.grab_set()
    top = ttk.Frame(dialog, padding=8)
    top.pack(fill="x")
    ttk.Label(top, text=f"Film: {chapter['title']}", wraplength=900,
              style="RecordingTitle.TLabel").pack(anchor="w")
    if not card:
        ttk.Label(top, text="Vorschlag aus der Projektvorlage mit dem Titel dieses Films.").pack(anchor="w")
    ttk.Label(top, text=image_hint(rec, cat.project.read_settings().get("render_scale",""))).pack(anchor="w")
    controls = ttk.Frame(dialog, padding=8)
    controls.pack(side="bottom", fill="x")
    seconds = tk.StringVar(dialog, value=card["seconds"] if card else
                           cat.pref("filmkarte-dauer", cat.pref("film-titelvorlage-sekunden", "3")))
    ttk.Label(controls, text="Am Anfang und Ende jeweils").pack(side="left")
    ttk.Spinbox(controls, textvariable=seconds, from_=0.1, to=600, increment=.5, width=6).pack(side="left")
    ttk.Label(controls, text="Sekunden").pack(side="left")
    editor = TitleCardsTab(dialog, owner.app, film_title=card.get("card_text", chapter["title"]) if card else chapter["title"],
                           layout=card["layout"] if card else None)
    editor.pack(fill="both", expand=True)
    def save():
        try:
            save_assignment(editor, cat, key, chapter, seconds.get())
        except (OSError, ValueError) as exc:
            messagebox.showerror("Titelkarte", str(exc), parent=dialog)
            return
        cat.remember("filmkarte-dauer", seconds.get())
        dialog.destroy()
    ttk.Button(controls, text="Diesem Film zuordnen", command=save).pack(side="right")
    ttk.Button(controls, text="Abbrechen", command=dialog.destroy).pack(side="right", padx=6)
    if card:
        def clear():
            cat.remember(f"filmkarte:{key}:{chapter['id']}", "null")
            dialog.destroy()
        ttk.Button(controls, text="Zuordnung lösen", command=clear).pack(side="right")
    owner.wait_window(dialog)
