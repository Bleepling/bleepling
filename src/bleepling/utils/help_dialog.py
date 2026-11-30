from __future__ import annotations

from bleepling.utils.window_placement import AnchoredDialog
import tkinter as tk
from tkinter import ttk
from bleepling.utils.handbook_dialog import open_handbook


def show_help_dialog(owner, title: str, body: str, handbook_anchor: str | None = None) -> None:
    win = AnchoredDialog(owner.winfo_toplevel(), kind="help_dialog.show_help_dialog")
    win.title(title)
    win.transient(owner.winfo_toplevel())
    win.resizable(True, True)
    frame = ttk.Frame(win, padding=14)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    ttk.Label(frame, text=title, font=("Segoe UI", 10, "bold")).pack(anchor="w")
    msg = tk.Message(frame, text=body, width=620, justify="left")
    msg.pack(fill="both", expand=True, pady=(10, 12))
    button_row = ttk.Frame(frame)
    button_row.pack(fill="x")
    if handbook_anchor:
        ttk.Button(
            button_row,
            text="Passendes Kapitel im Handbuch öffnen",
            command=lambda: open_handbook(owner, handbook_anchor),
        ).pack(side="left")
    ttk.Button(button_row, text="Schließen", command=win.destroy, style="Accent.TButton").pack(side="right")
