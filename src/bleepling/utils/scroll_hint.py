"""Show a non-interactive lower edge when a view has more content below."""
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText


def install_scroll_hint(event):
    view = event.widget
    if not isinstance(view, (tk.Canvas, tk.Text, tk.Listbox, ttk.Treeview)):
        return
    if isinstance(view, tk.Canvas) and not view.cget("yscrollcommand"):
        return
    if getattr(view, "_has_scroll_hint", False):
        return
    # ScrolledText manages its outer frame on behalf of the text widget.
    box = view.frame if isinstance(view, ScrolledText) else view
    manager = box.winfo_manager()
    if manager not in ("grid", "pack"):
        return
    view._has_scroll_hint = True
    layout = box.grid_configure if manager == "grid" else box.pack_configure
    info = box.grid_info() if manager == "grid" else box.pack_info()
    raw_padding = info.get("pady", 0)
    padding = raw_padding if isinstance(raw_padding, tuple) else box.tk.splitlist(str(raw_padding))
    top = box.winfo_pixels(padding[0]) if padding else 0
    bottom = box.winfo_pixels(padding[-1]) if padding else 0
    height = 20
    hint = tk.Canvas(box.master, highlightthickness=0, borderwidth=0, takefocus=False)
    hint._scroll_target = view
    previous = str(view.cget("yscrollcommand"))
    visible = False

    def draw(e):
        hint.delete("all")
        background = ttk.Style(hint).lookup("TFrame", "background") or hint.cget("background")
        start = [value // 257 for value in hint.winfo_rgb(background)]
        for y in range(e.height):
            fraction = y / max(1, e.height - 1)
            color = "#" + "".join(f"{round(a+(b-a)*fraction):02x}" for a,b in zip(start,(49,98,145)))
            hint.create_line(0,y,e.width,y,fill=color)
        x = e.width // 2
        hint.create_line(x-6,9,x,15,x+6,9,width=2,fill="white",capstyle="round",joinstyle="round")

    def place():
        hint.place(in_=box, relx=0, rely=1, relwidth=1, height=height)
        hint.tk.call("raise", hint._w)

    def update(first, last):
        nonlocal visible
        if previous:
            view.tk.call(*view.tk.splitlist(previous), first, last)
        if not box.winfo_ismapped() or box.winfo_manager() != manager:
            return
        needed = float(first) < float(last) < 1.0
        if needed == visible:
            return
        visible = needed
        layout(pady=(top,bottom+height) if visible else (top,bottom))
        if visible:
            place()
        else:
            hint.place_forget()

    hint.bind("<Configure>", draw)
    box.bind("<Unmap>", lambda _: hint.place_forget(), add="+")
    box.bind("<Map>", lambda _: place() if visible else None, add="+")
    view.bind("<Destroy>", lambda _: hint.destroy() if hint.winfo_exists() else None, add="+")
    view.configure(yscrollcommand=update)
