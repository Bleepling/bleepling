from __future__ import annotations
import ctypes
import json
import sys
import tkinter as tk
from pathlib import Path

from bleepling.utils.scroll_hint import install_scroll_hint
from bleepling.utils.file_io import atomic_write_text
from tkinter import ttk, messagebox, font as tkfont
from bleepling.tabs.project_guide import ProjectGuide, STEPS

from bleepling.tabs.project_tab import ProjectTab
from bleepling.tabs.recording_tabs import Overview, Review, Delivery
from bleepling.services.recordings import Catalogue
from bleepling.services.recording_workflow import Workflow
from bleepling.tabs.media_tab import MediaTab
from bleepling.tabs.cut_tab import CutTab
from bleepling.tabs.bleeping_tab import BleepingTab
from bleepling.tabs.ffmpeg_tab import FFmpegTab
from bleepling.tabs.targeted_edit_tab import TargetedEditTab
from bleepling.tabs.hit_review_tab import HitReviewTab
from bleepling.tabs.settings_tab import SettingsTab
from bleepling.tabs.titlecards_tab import TitleCardsTab
from bleepling.tabs.combined_review_tab import CombinedReviewTab
from bleepling.utils.handbook_dialog import open_handbook
from PIL import Image, ImageDraw, ImageTk


class BleeplingApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Bleepling – names out, privacy in")
        default_width = 1520
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        usable_y = 0
        usable_height = screen_height
        try:
            class RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rect = RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                usable_y = max(0, int(rect.top))
                usable_height = max(860, int(rect.bottom - rect.top) - 48)
        except Exception:
            pass
        width = min(default_width, screen_width)
        x = max(0, (screen_width - width) // 2)
        self.geometry(f"{width}x{usable_height}+{x}+{usable_y}")
        self.minsize(1200, 860)
        from bleepling.utils.view_settings import ViewSettings
        from bleepling.utils.window_placement import remember_window
        self.view_settings = ViewSettings(self._state_file().with_name("ansicht.json"))
        remember_window(self,self,"main")
        self.catalogue = self.workflow = None
        self.queue_running = False
        self.closing = False
        self.previous_tab = None
        self.saved_editors = {}
        self.project = None
        self.logo_img = None
        self.current_theme = "light"
        self.ui_scale = "normal"
        self._build()
        self.apply_theme(self.current_theme)
        if sys.platform == "win32" and sys.getwindowsversion().build >= 22000:
            self.after_idle(self.round_window_corners)
        self.after_idle(self.restore_last_project)

    def round_window_corners(self):
        frame = ctypes.c_void_p(int(self.tk.call("wm", "frame", self._w), 0))
        preference = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            frame, 33, ctypes.byref(preference), ctypes.sizeof(preference))

    def restore_last_project(self):
        if self.project is not None:
            return
        saved=self._read_state().get("last_project")
        if not saved:
            return
        try:
            project=self.project_tab.project_service.load_project(Path(saved))
            self.set_project(project)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.set_status(f"Letztes Projekt konnte nicht geöffnet werden. Bitte Projekt öffnen wählen. {exc}")

    def _asset(self, name: str) -> Path:
        return Path(__file__).resolve().parents[3] / "assets" / name

    def _state_file(self) -> Path:
        path = Path.home() / ".bleepling"
        path.mkdir(parents=True, exist_ok=True)
        return path / "app_state.json"

    def _read_state(self) -> dict:
        try:
            path = self._state_file()
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    def remember_recent_project(self, project_path: Path):
        try:
            data = self._read_state()
            data["last_project"] = str(project_path)
            atomic_write_text(self._state_file(), json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def get_recent_project(self) -> Path | None:
        try:
            data = self._read_state()
            last = data.get("last_project")
            if last:
                p = Path(last)
                if p.exists():
                    return p
        except Exception:
            pass
        return None

    def forget_recent_project(self, project_path: Path):
        try:
            data = self._read_state()
            last = data.get("last_project")
            if last and Path(last).resolve() == Path(project_path).resolve():
                data.pop("last_project", None)
                atomic_write_text(self._state_file(), json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def save_ui_prefs(self, theme: str | None = None, ui_scale: str | None = None):
        try:
            data = self._read_state()
            if theme is not None:
                data["theme"] = theme
            if ui_scale is not None:
                data["ui_scale"] = ui_scale
            atomic_write_text(self._state_file(), json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def load_ui_prefs(self):
        data = self._read_state()
        self.current_theme = data.get("theme", "light")
        self.ui_scale = data.get("ui_scale", "normal")

    def _build(self):
        self.load_ui_prefs()
        self.style = ttk.Style(self)
        self.sound_font = tkfont.Font(self, family="Segoe UI", size=13)
        for widget_class in ("Text", "Entry", "Listbox", "TEntry", "TCombobox", "Menu"):
            self.option_add(f"*{widget_class}.font", self.sound_font)
        self._button_surfaces = set()
        for widget_class in ("TButton", "TMenubutton"):
            self.bind_class(widget_class, "<Map>", lambda event: self.match_button_surface(event.widget), add="+")
        from bleepling.utils.text_zoom import install_text_zoom
        install_text_zoom(self)
        self.bind_all("<Map>", install_scroll_hint, add="+")
        self.bind_all("<MouseWheel>", self._on_global_mousewheel, add="+")
        self.bind_all("<Shift-MouseWheel>", self._on_global_shift_mousewheel, add="+")
        self.bind_all("<Button-4>", self._on_global_mousewheel_linux, add="+")
        self.bind_all("<Button-5>", self._on_global_mousewheel_linux, add="+")
        self.bind_all("<Button-3>", self._on_text_context_menu, add="+")

        self.header = ttk.Frame(self, style="Masthead.TFrame", padding=(18, 4))
        self.header.pack(fill="x", padx=10, pady=(6, 4))

        logo_path = self._asset("vogel1_logo_512.png")
        self.logo_source = None
        if logo_path.exists():
            with Image.open(logo_path) as image:
                self.logo_source = image.convert("RGBA")
        self.logo_label = ttk.Label(self.header, style="Brand.TLabel", text="🐤")
        self.logo_label.pack(side="left", padx=(0, 14))

        title_block = ttk.Frame(self.header, style="Masthead.TFrame")
        title_block.pack(side="left")
        self.title_lbl = ttk.Label(title_block, text="Bleepling", style="Brand.TLabel")
        self.title_lbl.pack(anchor="w")
        self.subtitle_lbl = ttk.Label(title_block, text="names out, privacy in", style="Tagline.TLabel")
        self.subtitle_lbl.pack(anchor="w")

        right = ttk.Frame(self.header, style="Masthead.TFrame")
        right.pack(side="right")
        self.handbook_btn = ttk.Button(right, text="Hilfe", style="Help.TButton", command=self.open_handbook)
        self.handbook_btn.pack(side="left", padx=(0, 8))
        self.save_btn = ttk.Button(right, text="Projekt speichern", command=self.save_project,
                                   style="Accent.TButton")
        self.save_btn.pack(side="left")

        self.workspace = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.workspace.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.workspace.bind("<Configure>", self.draw_workspace_edge)
        self.notebook = ttk.Notebook(self.workspace, style="Workspace.TNotebook")
        self.notebook.pack(fill="both", expand=True, padx=7, pady=7)

        self.status = tk.StringVar(value="Bereit.")

        self.project_tab = ProjectTab(self.notebook, self)
        self.media_tab = MediaTab(self.notebook, self)
        self.cut_tab = CutTab(self.notebook, self)
        self.bleeping_tab = BleepingTab(self.notebook, self)
        self.ffmpeg_tab = FFmpegTab(self.notebook, self)
        self.targeted_edit_tab = TargetedEditTab(self.notebook, self)
        self.hit_review_tab = HitReviewTab(self.notebook, self)
        self.combined_review_tab = CombinedReviewTab(self.notebook, self)
        self.titlecards_tab = TitleCardsTab(self.notebook, self)
        self.settings_tab = SettingsTab(self.notebook, self)

        self.overview = Overview(self.notebook, self)
        self.review = Review(self.notebook, self)
        self.delivery = Delivery(self.notebook, self)
        self.guide=ProjectGuide(self.notebook,self)
        self.step_tabs = []
        for index, title in enumerate(STEPS):
            page = ttk.Frame(self.notebook)
            self.notebook.add(page, text=f"{index + 1}. {title}")
            self.step_tabs.append(page)
        self.notebook.add(self.delivery, text="Aufträge")
        self.notebook.add(self.overview, text="Projektübersicht")
        self.notebook.add(self.review, text="Projektweite Namensprüfung")
        self.notebook.hide(self.review)
        tools = ttk.Menubutton(right, text="Weitere Werkzeuge")
        menu = tk.Menu(tools, tearoff=False)
        tools.configure(menu=menu)
        from bleepling.tabs.reading_editor import spelling_dictionary
        tools.pack(side="left", before=self.handbook_btn, padx=8)
        self.expert_tab = None
        self.tool_help = {}
        groups = (
            (("Projekt verwalten", self.project_tab, "6.-reiter-projekt"),
             ("Mediendateien verwalten", self.media_tab, "7.-reiter-medien"),
             ("Rohvideos zusammenfügen und Arbeitsclips erstellen", self.cut_tab, "8.-reiter-schnitt-kapitel")),
            (("Namenslisten und Treffer prüfen", self.combined_review_tab, "9.-reiter-pruefen-entscheiden"),
             ("Video oder Audio mit eigenen Einstellungen ausgeben", self.ffmpeg_tab, "10.-reiter-video-audio-ffmpeg"),
             ("Fertigen Film nachbearbeiten", self.targeted_edit_tab, "11.-reiter-gezielte-nachbearbeitung"),
             ("Titelkarten gestalten", self.titlecards_tab, "12.-reiter-titelkarten")),
        )
        for group in groups:
            for name, view, anchor in group:
                self.tool_help[str(view)] = anchor
                menu.add_command(label=name + " …", command=lambda n=name, v=view: self.show_tool(n, v))
            menu.add_separator()
        menu.add_command(label="Gemerkte Schreibweisen …", command=lambda: spelling_dictionary(self))
        self.tool_help[str(self.settings_tab)] = "13.-reiter-einstellungen-logs"
        menu.add_command(label="Einstellungen und Protokolle …",
                         command=lambda: self.show_tool("Einstellungen und Protokolle", self.settings_tab))
        self.bind("<F1>", lambda _: self.context_help())
        self.protocol("WM_DELETE_WINDOW", self.close_workspace)

        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self.status_label = ttk.Label(self, textvariable=self.status)
        self.status_label.pack(fill="x", padx=10, pady=(0, 8))

    def _on_tab_changed(self, event=None):
        selected_tab = None
        try:
            selected_tab = self.nametowidget(self.notebook.select())
        except Exception:
            pass
        if selected_tab is not None:
            try:
                if selected_tab in self.step_tabs:
                    index = self.step_tabs.index(selected_tab)
                    if self.previous_tab is not self.guide:
                        self.guide.refresh()
                    if self.guide.step != index:
                        self.guide.go(index)
                    self.display_step()
                    self.previous_tab = self.guide
                    return
                if self.previous_tab is self.guide and selected_tab is not self.guide:
                    self.guide.save_draft()
                    self.guide.last_view = None
                    self.guide.place_forget()
                self.previous_tab = selected_tab
                if (
                    selected_tab is self.review
                    and self.editor_changed(self.review)
                    and self.review.position_record
                    and self.catalogue
                    and str(self.review.position_record[0]) != self.catalogue.pref("active")
                ):
                    self.review.save_position()
                # Beim Zurückkehren innerhalb desselben Projekts bleiben die Eingaben im Expertenformular erhalten.
                if selected_tab is self.guide or not self.editor_changed(selected_tab):
                    selected_tab.refresh()
                    self.remember_editor(selected_tab)
            except Exception as exc:
                self.set_status(str(exc))

    def showing_step(self):
        return self.notebook.select() in {str(page) for page in self.step_tabs}

    def display_step(self):
        guide = self.guide
        target = self.step_tabs[guide.step]
        self.notebook.select(target)
        guide.place(in_=target, x=0, y=0, relwidth=1, relheight=1)
        guide.lift()

    def show_tool(self, name, view):
        if self.expert_tab is not None and self.expert_tab is not view:
            self.notebook.forget(self.expert_tab)
        self.expert_tab = view
        self.notebook.add(view, text=name)
        self.notebook.select(view)

    def context_help(self):
        tab = self.notebook.select()
        sections = {
            str(self.guide): "erste-aufnahme",
            str(self.overview): "erste-aufnahme",
            str(self.review): "korrektur",
            str(self.delivery): "zwei-tage",
        }
        self.open_handbook(f"arbeitsschritt-{self.guide.step + 1}" if self.showing_step()
                           else self.tool_help.get(tab) or sections.get(tab, self.notebook.tab(tab, "text")))

    def editor_values(self, tab):
        if tab in (self.combined_review_tab, self.bleeping_tab):
            return tuple(widget.get("1.0", "end-1c").strip() for widget in (tab.block_text, tab.allow_text))
        if tab is self.settings_tab:
            return tuple(
                self.tk.globalgetvar(str(v))
                for v in (
                    tab.mode,
                    tab.model_display,
                    tab.compute,
                    tab.paths,
                    tab.theme,
                    tab.render_backend,
                    tab.ui_scale,
                    tab.render_quality,
                    tab.render_preset,
                    tab.render_audio_bitrate,
                    tab.render_scale,
                )
            )
        if tab is self.review:
            return tuple(v.get() for v in (tab.start, tab.end, tab.label))
        return ()

    def remember_editor(self, tab):
        if tab is self.guide:
            return
        self.saved_editors[tab] = self.editor_values(tab)

    def editor_changed(self, tab):
        if tab is self.guide:
            return self.guide.last_view is not None and self.guide.draft_values() != getattr(
                self.guide, "saved_values", ()
            )
        return tab in self.saved_editors and self.editor_values(tab) != self.saved_editors[tab]

    def pending_editors(self):
        return [
            tab
            for tab in (
                self.guide,
                self.review,
                self.settings_tab,
                self.combined_review_tab,
                self.bleeping_tab,
            )
            if self.editor_changed(tab)
        ]

    def close_workspace(self):
        if self.closing:
            return
        if self.project and self.pending_editors():
            answer = messagebox.askyesnocancel(
                "Bleepling schließen",
                "Projekt vor dem Schließen speichern?\n\nJa speichert den aktuellen Arbeitsstand und schließt Bleepling. "
                "Nein schließt ohne zusätzliches Speichern. Bereits gespeicherte Entscheidungen bleiben erhalten. "
                "Mit Abbrechen arbeitest Du weiter.",
                parent=self,
                default="yes",
            )
            if answer is None or (answer and not self.save_project()):
                return
        self.closing = True
        if self.queue_running:
            self.workflow.pause()
        self._finish_close()

    def destroy(self):
        # Die Tk-Timer gehören zu diesem Interpreter. Ausstehende Rückrufe vor dem Zerstören ihrer Widgets stoppen.
        for timer in self.tk.splitlist(self.tk.call("after", "info")):
            self.tk.call("after", "cancel", timer)
        super().destroy()

    def _finish_close(self):
        if self.queue_running:
            self.after(150, self._finish_close)
        else:
            self.destroy()

    def set_project(self, project):
        if self.queue_running:
            raise ValueError("Bitte vor dem Projektwechsel die Warteschlange pausieren.")
        if self.project and project and self.guide.context:
            self.guide.save_draft()
        self.saved_editors.clear()
        self.catalogue = Catalogue(project) if project else None
        self.workflow = Workflow(self.catalogue) if self.catalogue else None
        self.project = project
        self.overview.refresh()
        self.guide.refresh()
        self.display_step()
        if not project:
            self.review.refresh()
            self.delivery.tree.delete(*self.delivery.tree.get_children())
            return
        self.overview.discover()
        try:
            self.remember_recent_project(project.root_path)
        except Exception:
            pass
        try:
            shown = project.root_path
        except Exception:
            shown = getattr(project, "root", "unbekannt")
        self.set_status(f"Projekt geladen: {shown}")

    def set_status(self, msg):
        self.status.set(msg)

    def _resolve_widget(self, widget):
        if isinstance(widget, str):
            try:
                return self.nametowidget(widget)
            except Exception:
                return None
        return widget

    def _is_text_context_widget(self, widget) -> bool:
        widget = self._resolve_widget(widget)
        if widget is None or not hasattr(widget, "winfo_class"):
            return False
        try:
            cls = widget.winfo_class()
        except Exception:
            return False
        return cls in {"Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "Combobox", "TCombobox"}

    def _widget_state_value(self, widget) -> str:
        try:
            return str(widget.cget("state"))
        except Exception:
            return "normal"

    def _widget_has_selection(self, widget) -> bool:
        try:
            if widget.winfo_class() == "Text":
                return bool(widget.tag_ranges("sel"))
            return bool(widget.selection_present())
        except Exception:
            return False

    def _clipboard_has_text(self) -> bool:
        try:
            self.clipboard_get()
            return True
        except Exception:
            return False

    def _place_insert_at_pointer(self, widget, event):
        try:
            cls = widget.winfo_class()
            if cls == "Text":
                widget.mark_set("insert", f"@{event.x},{event.y}")
            elif cls in {"Entry", "TEntry", "Spinbox", "TSpinbox", "Combobox", "TCombobox"}:
                widget.icursor(f"@{event.x}")
        except Exception:
            pass

    def _on_text_context_menu(self, event):
        widget = self._resolve_widget(getattr(event, "widget", None))
        if not self._is_text_context_widget(widget):
            return

        try:
            widget.focus_set()
        except Exception:
            pass
        if not self._widget_has_selection(widget):
            self._place_insert_at_pointer(widget, event)

        state = self._widget_state_value(widget)
        can_edit = state not in {"disabled", "readonly"}
        has_selection = self._widget_has_selection(widget)
        has_clipboard = self._clipboard_has_text()

        menu = tk.Menu(self, tearoff=0)
        menu.add_command(
            label="Ausschneiden",
            command=lambda: widget.event_generate("<<Cut>>"),
            state="normal" if can_edit and has_selection else "disabled",
        )
        menu.add_command(
            label="Kopieren",
            command=lambda: widget.event_generate("<<Copy>>"),
            state="normal" if has_selection else "disabled",
        )
        menu.add_command(
            label="Einfügen",
            command=lambda: widget.event_generate("<<Paste>>"),
            state="normal" if can_edit and has_clipboard else "disabled",
        )
        menu.add_separator()
        menu.add_command(label="Alles auswählen", command=lambda: widget.event_generate("<<SelectAll>>"))

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass
        return "break"

    def _find_scroll_target(self, widget, horizontal: bool = False):
        axis_method = "xview_scroll" if horizontal else "yview_scroll"
        while widget is not None:
            widget = self._resolve_widget(widget)
            # The workspace canvas paints the fixed frame around the notebook.
            if widget is None or widget is self.workspace:
                return None
            if not hasattr(widget, "winfo_class"):
                return None
            if hasattr(widget, "_scroll_target"):
                widget = widget._scroll_target
            cls = widget.winfo_class()
            # Drawing surfaces (video, timeline) have no scroll region. Scroll the enclosing page.
            if cls == "Canvas" and not widget.cget("scrollregion"):
                widget = widget.master
                continue
            if hasattr(widget, axis_method) and cls in {"Text", "Canvas", "Listbox", "Treeview"}:
                return widget
            widget = getattr(widget, "master", None)
        return None

    def _scroll_widget(self, widget, delta_units: int, horizontal: bool = False):
        if widget is None or delta_units == 0:
            return
        try:
            if horizontal:
                widget.xview_scroll(delta_units, "units")
            else:
                widget.yview_scroll(delta_units, "units")
        except Exception:
            pass

    def _widget_under_pointer(self):
        try:
            return self.winfo_containing(self.winfo_pointerx(), self.winfo_pointery())
        except Exception:
            return None

    def _on_global_mousewheel(self, event):
        widget = self._find_scroll_target(getattr(event, "widget", None) or self._widget_under_pointer(), horizontal=False)
        if widget is None:
            return
        delta = getattr(event, "delta", 0)
        units = -int(delta / 120) if delta else 0
        if units == 0 and delta:
            units = -1 if delta > 0 else 1
        self._scroll_widget(widget, units, horizontal=False)
        return "break"

    def _on_global_shift_mousewheel(self, event):
        widget = self._find_scroll_target(getattr(event, "widget", None) or self._widget_under_pointer(), horizontal=True)
        if widget is None:
            return
        delta = getattr(event, "delta", 0)
        units = -int(delta / 120) if delta else 0
        if units == 0 and delta:
            units = -1 if delta > 0 else 1
        self._scroll_widget(widget, units, horizontal=True)
        return "break"

    def _on_global_mousewheel_linux(self, event):
        widget = self._find_scroll_target(getattr(event, "widget", None) or self._widget_under_pointer(), horizontal=False)
        if widget is None:
            return
        num = getattr(event, "num", None)
        units = -1 if num == 4 else 1 if num == 5 else 0
        self._scroll_widget(widget, units, horizontal=False)
        return "break"

    def _is_danger_button(self, widget) -> bool:
        try:
            bg = str(widget.cget("bg")).lower()
        except Exception:
            bg = ""
        return bg in {"#c62828", "#b71c1c", "#b94a48", "#a53f3d", "#c85b57"}

    def _style_classic_button(self, widget):
        is_danger = self._is_danger_button(widget)
        normal_bg = "#c62828" if is_danger else self.btn_bg
        hover_bg = "#b71c1c" if is_danger else self.btn_active
        normal_fg = "white" if is_danger else self.fg
        hover_fg = "white"
        try:
            widget.configure(
                bg=normal_bg,
                fg=normal_fg,
                activebackground=hover_bg,
                activeforeground=hover_fg,
                highlightbackground=self.border,
                highlightcolor=self.border,
                disabledforeground=self.disabled_fg,
                relief="raised",
                bd=1,
                cursor="hand2",
            )
        except Exception:
            return

        def _enter(_event):
            try:
                widget.configure(bg=hover_bg, fg=hover_fg)
            except Exception:
                pass

        def _leave(_event):
            try:
                widget.configure(bg=normal_bg, fg=normal_fg)
            except Exception:
                pass

        try:
            widget.bind("<Enter>", _enter, add="+")
            widget.bind("<Leave>", _leave, add="+")
        except Exception:
            pass

    def save_project(self):
        if not self.project:
            self.set_status("Kein Projekt geladen.")
            return
        try:
            selected = self.guide if self.showing_step() else self.nametowidget(self.notebook.select())
            editors = list(dict.fromkeys([*self.pending_editors(), selected]))
            for editor in editors:
                if editor is self.guide and self.guide.step==1 and self.guide.last_view==1:
                    if not self.guide.sound.save(self.guide.day.get()):
                        return False
                elif editor is self.review and self.catalogue.pref("active"):
                    self.review.save_position()
                elif editor in (self.combined_review_tab,self.bleeping_tab):
                    editor.save_lists()
                elif editor is self.settings_tab:
                    editor.save_settings()
                self.remember_editor(editor)
            self.guide.save_draft()
            if self.guide.last_view is not None:
                self.guide.saved_values=self.guide.draft_values()
            self.set_status("Projekt gespeichert.")
            return True
        except Exception as e:
            self.set_status(f"Projekt speichern fehlgeschlagen: {e}")
            messagebox.showerror("Speichern fehlgeschlagen",str(e),parent=self)
            return False

    def open_handbook(self, anchor: str | None = None):
        return open_handbook(self, anchor=anchor)

    def set_running(self, is_running: bool):
        if is_running:
            self.rounded_control("Accent.TButton", ("#B94A48", "#AC4645", "#903A39", self.btn_bg),
                                 self.border)
            self.style.configure("Accent.TButton", background="#b94a48", foreground="white")
            self.style.map(
                "Accent.TButton",
                background=[("active", "#b94a48"), ("pressed", "#a53f3d")],
                foreground=[("active", "white")],
            )
        else:
            self.style.layout("Accent.TButton", self.style.layout("TButton"))
            self.style.configure("Accent.TButton", background=self.btn_bg, foreground=self.fg)
            self.style.map(
                "Accent.TButton",
                background=[("active", self.btn_active), ("pressed", self.btn_active)],
                foreground=[("active", self.fg)],
            )

    def apply_ui_scale(self, ui_scale: str):
        self.ui_scale = ui_scale
        scale_map = {
            "normal": {"base": 10, "small": 9, "title": 20},
            "etwas größer": {"base": 11, "small": 10, "title": 22},
            "groß": {"base": 12, "small": 11, "title": 24},
        }
        vals = scale_map.get(ui_scale, scale_map["normal"])
        self.title_lbl.configure(font=("Segoe UI", vals["title"] + 9, "bold"))
        self.subtitle_lbl.configure(font=("Segoe UI", vals["small"] + 4))
        if self.logo_source is not None:
            size = 112 + (vals["base"] - 10) * 6
            self.logo_img = ImageTk.PhotoImage(self.logo_source.resize((size, size), Image.Resampling.LANCZOS))
            self.logo_label.configure(image=self.logo_img)
        try:
            self.sound_font.configure(size=vals["base"] + 3)
            self.style.configure(".", font=self.sound_font)
            self.style.configure("TButton", font=("Segoe UI", vals["base"] + 1), padding=(9, 6))
            self.style.configure("TMenubutton", font=("Segoe UI", vals["base"] + 1), padding=(9, 6))
            self.style.configure("Accent.TButton", font=("Segoe UI", vals["base"] + 1))
            self.style.configure("TLabel", font=self.sound_font)
            self.style.configure("TNotebook.Tab", font=("Segoe UI", vals["base"] + 1), padding=(8, 5))
            self.style.configure("Treeview", font=self.sound_font,
                                 rowheight=self.sound_font.metrics("linespace") + 6)
            for style in ("Sound.TLabel", "Sound.TRadiobutton", "Sound.TEntry", "Sound.TCombobox"):
                self.style.configure(style, font=("Segoe UI", vals["base"] + 3))
            self.style.configure("SoundTitle.TLabel", font=("Segoe UI", vals["base"] + 4, "bold"))
            self.style.configure("Recording.Treeview", font=("Segoe UI", vals["base"] + 2),
                                 rowheight=round((vals["base"] + 2) * self.winfo_fpixels("1p") * 2.3))
            self.style.configure("Recording.Treeview.Heading", font=("Segoe UI", vals["base"] + 3, "bold"),
                                 padding=(5, 4))
            self.style.configure("Treeview.Heading", font=self.sound_font)
            self.style.configure("TEntry", font=self.sound_font)
            self.style.configure("TCombobox", font=self.sound_font)
            self.style.configure("TLabelFrame.Label", font=self.sound_font)
        except Exception:
            pass

        def apply_fonts(widget):
            for child in widget.winfo_children():
                cls = child.winfo_class()
                try:
                    if cls == "Button":
                        child.configure(font=("Segoe UI", vals["base"] + 1), padx=8, pady=5)
                    elif cls in ("Text", "Entry", "Listbox"):
                        child.configure(font=self.sound_font)
                except Exception:
                    pass
                apply_fonts(child)

        apply_fonts(self)
        try:
            self.update_idletasks()
        except Exception:
            pass

    def draw_workspace_edge(self, event=None):
        canvas = self.workspace
        w, h = canvas.winfo_width() - 1, canvas.winfo_height() - 1
        r = min(14, w // 2, h // 2)
        canvas.delete("outline")
        if r > 0:
            canvas.create_polygon(r, 1, w-r, 1, w, 1, w, r, w, h-r, w, h,
                                  w-r, h, r, h, 1, h, 1, h-r, 1, r, 1, 1,
                                  smooth=True, fill="", outline=self.border, tags="outline")

    def match_button_surface(self, button):
        parent = button.master
        if isinstance(parent, ttk.Widget):
            parent_style = parent.cget("style") or parent.winfo_class()
            background = self.style.lookup(parent_style, "background")
        else:
            background = parent.cget("background")
        if not background:
            return
        base = button.cget("style") or button.winfo_class()
        if base.startswith("Surface_"):
            base = base.split(".", 1)[1]
        style = f"Surface_{background.lstrip('#')}.{base}"
        if style not in self._button_surfaces:
            self.style.configure(style, background=background)
            self.style.map(style, background=[("disabled", background), ("!disabled", background)])
            self._button_surfaces.add(style)
        if button.cget("style") != style:
            button.configure(style=style)

    def rounded_control(self, style_name, fills, outline, *, selected=False):
        """Keep the native label, focus ring and bindings inside a stretchable rounded edge."""
        if not hasattr(self, "_control_images"):
            self._control_images = {}
        element = f"{self.current_theme}.{style_name}.rounded"
        if element not in self._control_images:
            images = []
            for fill in fills:
                tile = Image.new("RGBA", (80, 80))
                ImageDraw.Draw(tile).rounded_rectangle(
                    (0, 0, 79, 79), radius=27, fill=fill, outline=outline, width=3)
                images.append(ImageTk.PhotoImage(tile.resize((20, 20), Image.Resampling.LANCZOS), master=self))
            self._control_images[element] = images
            state = "selected" if selected else "pressed"
            self.style.element_create(element, "image", images[0], ("disabled", images[3]),
                                      (state, images[2]), ("active", images[1]), border=8, padding=2)
        layout = self.style.layout(style_name)
        options = dict(layout[0][1])
        options.pop("border", None)  # A filled image must be painted before the label.
        self.style.layout(style_name, [(element, options)])

    def apply_theme(self, theme_name: str):
        self.current_theme = theme_name
        if theme_name == "dark":
            bg = "#283442"
            fg = "#ffffff"
            fieldbg = "#324154"
            readonly_bg = "#3a495c"
            disabled_bg = "#425164"
            disabled_fg = "#d0d6df"
            select_bg = "#4f6580"
            border = "#455A75"
            btn_bg = "#3a495c"
            btn_active = "#2A74AE"
        else:
            bg = "#F5F6F7"
            fg = "#1D2733"
            fieldbg = "#ffffff"
            readonly_bg = "#ffffff"
            disabled_bg = "#f0f0f0"
            disabled_fg = "#6a6a6a"
            select_bg = "#cfe8ff"
            border = "#C8D8EA"
            btn_bg = "#F8FBFF"
            btn_active = "#2A74AE"

        self.btn_bg = btn_bg
        self.btn_active = btn_active
        self.fg = fg
        self.border = border
        self.disabled_fg = disabled_fg

        self.configure(bg=bg)
        self.style.theme_use("clam")
        self.style.configure(".", background=bg, foreground=fg, fieldbackground=fieldbg, bordercolor=border)
        self.style.configure("TFrame", background=bg)
        self.style.configure("TLabel", background=bg, foreground=fg)
        self.style.configure("TLabelFrame", background=bg, foreground=fg, bordercolor=border)
        self.style.configure("TLabelFrame.Label", background=bg, foreground=fg)
        masthead = "#EAF3FB" if theme_name != "dark" else "#14283C"
        self.style.configure("Masthead.TFrame", background=masthead)
        self.style.configure("Brand.TLabel", background=masthead, foreground="#173955" if theme_name != "dark" else "#FFFFFF")
        self.style.configure("Tagline.TLabel", background=masthead, foreground="#425D73" if theme_name != "dark" else "#F6D99E")
        surface = "#324154" if theme_name == "dark" else "#FAFBFC"
        self.style.configure("Recording.TFrame", background=surface)
        self.style.configure("Recording.TLabel", background=surface)
        self.style.configure("RecordingTitle.TLabel", background=surface, font=("Segoe UI", 13, "bold"))
        recording_blue = "#2A74AE"
        self.style.map("Recording.Treeview", background=[("selected", recording_blue)],
                       foreground=[("selected", "white")])
        self.style.configure("GuidePrimary.TButton",background=recording_blue,foreground="white",padding=(13,7))
        self.style.map("GuidePrimary.TButton",background=[("disabled",disabled_bg),("pressed","#21557B"),("active","#306C99")],foreground=[("disabled",disabled_fg),("active","white")])
        self.style.configure("TNotebook", background=bg, bordercolor=border)
        self.style.configure("TNotebook.Tab", background=btn_bg, foreground=fg, bordercolor=border)
        self.style.map(
            "TNotebook.Tab",
            background=[("selected", "#2A74AE"), ("active", "#236497")],
            foreground=[("selected", "white"), ("active", "white")],
        )

        self.style.configure("TButton", background=btn_bg, foreground=fg, bordercolor=border, relief="solid")
        self.style.map(
            "TButton",
            background=[("disabled", disabled_bg), ("pressed", "#14395B"), ("active", btn_active)],
            foreground=[("active", "white")],
        )
        self.style.configure("Accent.TButton", background=btn_bg, foreground=fg, bordercolor=border, relief="solid")
        self.style.map(
            "Accent.TButton",
            background=[("disabled", disabled_bg), ("pressed", "#14395B"), ("active", btn_active)],
            foreground=[("active", "white")],
        )

        # Share the contour across transport controls, notebook tabs and the tools menu.
        normal_fills = (btn_bg, btn_active, "#21557B", disabled_bg)
        self.rounded_control("TButton", normal_fills, border)
        self.rounded_control("TMenubutton", normal_fills, border)
        self.style.map("TMenubutton", foreground=[("disabled", disabled_fg), ("active", "white"), ("pressed", "white")])
        self.rounded_control("GuidePrimary.TButton",
                             (recording_blue, "#306C99", "#21557B", disabled_bg), border)
        help_fills = ("#FFE34A", "#FFEB70", "#F2D332", disabled_bg)
        self.style.configure("Help.TButton", background=help_fills[0], foreground="#312917")
        self.style.map("Help.TButton", foreground=[("disabled", disabled_fg), ("!disabled", "#312917")])
        self.rounded_control("Help.TButton", help_fills, "#B49B28")
        export_fills = ("#496B35", "#53783C", "#354F29", disabled_bg)
        self.style.configure("FilmExport.TButton", background=export_fills[0], foreground="white", padding=(13, 7))
        self.style.map("FilmExport.TButton", foreground=[("disabled", disabled_fg), ("!disabled", "white")])
        self.rounded_control("FilmExport.TButton", export_fills, "#354F29")
        red = "#993E3C"
        self.style.configure("TranscriptionRunning.TLabel", background=red, foreground="white",
                             font=self.style.lookup("SoundTitle.TLabel", "font"), padding=(8, 3))
        self.style.configure("TranscriptionRunning.TButton", background=red, foreground="white", padding=(13, 7))
        self.style.map("TranscriptionRunning.TButton", foreground=[("disabled", "white")])
        self.rounded_control("TranscriptionRunning.TButton", (red,) * 4, "#78302F")
        self.rounded_control("TNotebook.Tab", (btn_bg, "#366F99", recording_blue, disabled_bg),
                             border, selected=True)
        self.style.configure("TNotebook", borderwidth=0, tabmargins=(0, 2, 0, 3))
        self.draw_workspace_edge()
        self.style.layout("Workspace.TNotebook", [("Notebook.padding", {"sticky": "nsew"})])
        self.style.configure("Recording.Treeview", borderwidth=0)
        self.style.configure("TEntry", fieldbackground=fieldbg, foreground=fg, insertcolor=fg, bordercolor=border)
        self.style.configure("TCombobox", fieldbackground=fieldbg, foreground=fg, arrowcolor=fg, bordercolor=border)
        self.style.map(
            "TCombobox",
            fieldbackground=[("readonly", readonly_bg), ("disabled", disabled_bg)],
            foreground=[("readonly", fg), ("disabled", disabled_fg)],
            arrowcolor=[("readonly", fg), ("disabled", disabled_fg)],
        )

        self.style.configure("Treeview", background=fieldbg, foreground=fg, fieldbackground=fieldbg)
        self.style.configure("Treeview.Heading", background=btn_bg, foreground=fg)
        self.style.configure("Recording.Treeview.Heading", background=recording_blue, foreground="white",
                             bordercolor=recording_blue, lightcolor=recording_blue, darkcolor=recording_blue, relief="flat")

        try:
            self.option_add("*TCombobox*Listbox.background", fieldbg)
            self.option_add("*TCombobox*Listbox.foreground", fg)
            self.option_add("*TCombobox*Listbox.selectBackground", select_bg)
            self.option_add("*TCombobox*Listbox.selectForeground", fg)
        except Exception:
            pass

        def apply_to_children(widget):
            for child in widget.winfo_children():
                cls = child.winfo_class()
                try:
                    if cls in ("TButton", "TMenubutton"):
                        self.match_button_surface(child)
                    elif cls in ("Text", "Listbox"):
                        child.configure(
                            bg=fieldbg,
                            fg=fg,
                            insertbackground=fg,
                            highlightbackground=border,
                            highlightcolor=border,
                            selectbackground=select_bg,
                            selectforeground=fg,
                        )
                    elif cls == "Canvas":
                        child.configure(bg=bg, highlightbackground=border)
                    elif cls == "Entry":
                        child.configure(
                            bg=fieldbg,
                            fg=fg,
                            insertbackground=fg,
                            disabledbackground=disabled_bg,
                            disabledforeground=disabled_fg,
                            highlightbackground=border,
                            highlightcolor=border,
                        )
                    elif cls == "Button":
                        self._style_classic_button(child)
                except Exception:
                    pass
                apply_to_children(child)

        apply_to_children(self)
        self.apply_ui_scale(self.ui_scale)
