import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
import unittest

from bleepling.utils.scroll_hint import install_scroll_hint


class ScrollHintTests(unittest.TestCase):
    def test_more_content_and_end(self):
        root = tk.Tk()
        root.attributes("-alpha", 0)
        self.addCleanup(root.destroy)
        root.geometry("540x230")
        errors = []
        root.report_callback_exception = lambda *exc: errors.append(str(exc[1]))
        root.bind_all("<Map>", install_scroll_hint, add="+")
        for widget in (tk.Listbox, ttk.Treeview, tk.Text, ScrolledText, tk.Canvas):
            with self.subTest(widget=widget):
                frame = ttk.Frame(root)
                frame.pack(fill="both", expand=True)
                view = widget(frame)
                if widget == tk.Listbox:
                    view.insert("end", *map(str, range(80)))
                elif widget == ttk.Treeview:
                    for i in range(80):
                        view.insert("", "end", text=str(i))
                elif widget == tk.Canvas:
                    view.configure(scrollregion=(0, 0, 400, 1500), yscrollcommand=lambda a,b: None)
                else:
                    view.insert("1.0", "Text\n"*80)
                view.pack(fill="both", expand=True)
                root.update()
                self.assertFalse(errors, errors)
                hint = next(c for c in frame.winfo_children() if getattr(c, "_scroll_target", None) is view)
                self.assertTrue(hint.winfo_ismapped())
                view.yview_moveto(1)
                root.update()
                self.assertFalse(hint.winfo_ismapped())
                view.yview_moveto(0)
                root.update()
                self.assertTrue(hint.winfo_ismapped())
                frame.destroy()
                root.update()
                self.assertFalse(errors, errors)
