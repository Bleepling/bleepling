"""Ctrl+wheel text zoom without changing the application's shared Tk fonts."""
from tkinter import font


def restore_zoom(widget, key, shared=None):
    prefs = getattr(widget._root(),"view_settings",None)
    saved = prefs.values.get(key) if prefs else None
    if shared is not None or type(saved) is int and 6 <= saved <= 64:
        current = shared or font.Font(root=widget, font=widget.cget("font") or "TkDefaultFont")
        if type(saved) is int and 6 <= saved <= 64:
            current.configure(size=saved)
        widget._zoom_font = current
        widget.configure(font=current)


def zoom_event(event, text_font, key=None):
    direction = getattr(event, "delta", 0)
    if getattr(event, "num", None) in (4, 5):
        direction = 1 if event.num == 4 else -1
    if direction:
        size = text_font.actual("size")
        changed = max(6, min(64, size + (1 if direction > 0 else -1)))
        text_font.configure(size=changed)
        prefs = getattr(event.widget._root(),"view_settings",None)
        if key and prefs:
            prefs.put(key,changed)
    return "break"


ZOOM_EVENTS = ("<Control-MouseWheel>", "<Control-Button-4>", "<Control-Button-5>")


def install_text_zoom(root):
    def key(widget):
        return "font:" + type(widget.winfo_toplevel()).__name__ + ":" + widget.winfo_class()

    def mapped(event):
        widget = event.widget
        if hasattr(widget,"winfo_class") and not hasattr(widget,"_zoom_font"):
            restore_zoom(widget,key(widget))

    def zoom(event):
        widget = event.widget
        if not hasattr(widget,"winfo_class"):
            return
        if not hasattr(widget, "_zoom_font"):
            widget._zoom_font = font.Font(root=widget, font=widget.cget("font") or "TkDefaultFont")
            widget.configure(font=widget._zoom_font)
        return zoom_event(event, widget._zoom_font,key(widget))

    for kind in ("Text", "Listbox", "Entry", "TEntry", "TCombobox"):
        root.bind_class(kind,"<Map>",mapped,add="+")
        for sequence in ZOOM_EVENTS:
            root.bind_class(kind, sequence, zoom)
