from __future__ import annotations

from bisect import bisect_right
import base64
import html
import json
import mimetypes
import os
import re
import tempfile
import unicodedata
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from bleepling import __version__
from bleepling.utils.window_placement import AnchoredDialog
import tkinter as tk
from bleepling.handbook_export import build_handbook, build_handbook_excerpt, parse_handbook_headings
from bleepling.utils.handbook_navigation import contents, ranked_sections
from bleepling.utils.background import run_background
from bleepling.utils.file_io import atomic_write_text
from bleepling.utils.text_zoom import ZOOM_EVENTS, restore_zoom, zoom_event

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None

try:
    import markdown as markdown_lib
except Exception:
    markdown_lib = None


HANDBOOK_TITLE = "Bleepling – Anwenderhandbuch"
HANDBOOK_STAND = "30.11.2026"
HANDBOOK_INFO = f"Programmversion {__version__}   ·   Letzte Handbuchänderung {HANDBOOK_STAND}"
BIRD = "../assets/vogel1_logo_512.png"


def handbook_path() -> Path:
    return Path(__file__).resolve().parents[3] / "docs" / "Bleepling_Benutzerhandbuch.md"


def normalize_anchor(value: str) -> str:
    value = value.strip().lstrip("#").strip()
    value = value.replace("–", "-").replace("—", "-")
    value = value.replace("„", "").replace("“", "").replace('"', "")
    value = value.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    value = unicodedata.normalize("NFKD", value)
    value = value.encode("ascii", "ignore").decode("ascii")
    value = value.lower()
    value = re.sub(r"[^\w\s.-]", "", value)
    value = re.sub(r"\s+", "-", value)
    value = re.sub(r"-+", "-", value)
    return value.strip("-")


def heading_parts(value):
    match = re.search(r"\s*\{#([A-Za-z0-9_.:-]+)\}\s*$", value)
    return (value[:match.start()].strip(),match[1]) if match else (value,normalize_anchor(value))


def _strip_leading_numbering(value: str) -> str:
    return re.sub(r"^\d+(?:\.\d+)*[a-z]?\s*", "", value.strip(), flags=re.IGNORECASE)


def _display_plain_text(value: str) -> str:
    value = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r"\1", value)
    value = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", value)
    value = value.replace("**", "").replace("__", "").replace("`", "")
    value = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"\1", value)
    return value


def _normalize_local_anchor_links(markdown: str) -> str:
    def repl(match: re.Match[str]) -> str:
        label = match.group(1)
        target = match.group(2).strip()
        if not target.startswith("#"):
            return match.group(0)
        return f"[{label}](#{normalize_anchor(target)})"

    return re.sub(r"\[([^\]]+)\]\((#[^)]+)\)", repl, markdown)


def _inject_heading_ids(markdown: str) -> str:
    lines: list[str] = []
    for line in markdown.splitlines():
        match = re.match(r"^(#{1,6})\s+(.*)$", line)
        if not match:
            lines.append(line)
            continue
        hashes, title = match.groups()
        title, anchor = heading_parts(title)
        level = min(len(hashes), 6)
        title_html = html.escape(title)
        lines.append(f'<h{level} id="{anchor}">{title_html}</h{level}>')
    return "\n".join(lines)


def _markdown_to_html_fallback(markdown: str, base_path: Path) -> str:
    body: list[str] = []
    lines = markdown.splitlines()
    idx = 0
    in_ul = False
    in_ol = False
    table_rows: list[list[str]] = []
    paragraph: list[str] = []

    def close_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            body.append("</ul>")
            in_ul = False
        if in_ol:
            body.append("</ol>")
            in_ol = False

    def flush_paragraph() -> None:
        nonlocal paragraph
        if not paragraph:
            return
        text = " ".join(item.strip() for item in paragraph if item.strip())
        if text:
            body.append(f"<p>{_inline_markdown_to_html(text, base_path)}</p>")
        paragraph = []

    def flush_table() -> None:
        nonlocal table_rows
        if not table_rows:
            return
        if len(table_rows) >= 2 and all(re.fullmatch(r"[:\- ]+", cell or "") for cell in table_rows[1]):
            header = table_rows[0]
            rows = table_rows[2:]
        else:
            header = table_rows[0]
            rows = table_rows[1:]
        body.append("<table>")
        body.append("<thead><tr>" + "".join(f"<th>{_inline_markdown_to_html(cell, base_path)}</th>" for cell in header) + "</tr></thead>")
        if rows:
            body.append("<tbody>")
            for row in rows:
                body.append("<tr>" + "".join(f"<td>{_inline_markdown_to_html(cell, base_path)}</td>" for cell in row) + "</tr>")
            body.append("</tbody>")
        body.append("</table>")
        table_rows = []

    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()

        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            flush_paragraph()
            close_lists()
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            table_rows.append(cells)
            idx += 1
            continue

        flush_table()

        if not stripped:
            flush_paragraph()
            close_lists()
            idx += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_paragraph()
            close_lists()
            level = min(len(heading.group(1)), 6)
            title = heading.group(2).strip()
            title, anchor = heading_parts(title)
            body.append(f'<h{level} id="{html.escape(anchor)}">{_inline_markdown_to_html(title, base_path)}</h{level}>')
            idx += 1
            continue

        image_match = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
        if image_match:
            flush_paragraph()
            close_lists()
            alt = html.escape(image_match.group(1).strip())
            src = _html_image_src(base_path, image_match.group(2).strip())
            body.append(f'<p class="image"><img src="{src}" alt="{alt}"></p>')
            idx += 1
            continue

        bullet = re.match(r"^[-*]\s+(.*)$", stripped)
        if bullet:
            flush_paragraph()
            if in_ol:
                body.append("</ol>")
                in_ol = False
            if not in_ul:
                body.append("<ul>")
                in_ul = True
            indent = len(lines[idx]) - len(lines[idx].lstrip())
            body.append(f'<li style="margin-left:{indent / 4 * 1.5:g}em">{_inline_markdown_to_html(bullet.group(1), base_path)}</li>')
            idx += 1
            continue

        ordered = re.match(r"^\d+\.\s+(.*)$", stripped)
        if ordered:
            flush_paragraph()
            if in_ul:
                body.append("</ul>")
                in_ul = False
            if not in_ol:
                body.append("<ol>")
                in_ol = True
            body.append(f"<li>{_inline_markdown_to_html(ordered.group(1), base_path)}</li>")
            idx += 1
            continue

        if stripped.startswith(">"):
            flush_paragraph()
            close_lists()
            quote_lines = []
            while idx < len(lines) and lines[idx].strip().startswith(">"):
                quote_lines.append(lines[idx].strip().lstrip(">").strip())
                idx += 1
            body.append(f'<blockquote><p>{_inline_markdown_to_html(" ".join(quote_lines), base_path)}</p></blockquote>')
            continue

        paragraph.append(stripped)
        idx += 1

    flush_table()
    flush_paragraph()
    close_lists()
    return "\n".join(body)


def _inline_markdown_to_html(text: str, base_path: Path) -> str:
    placeholders: dict[str, str] = {}

    def stash(content: str) -> str:
        token = f"@@PLACEHOLDER_{len(placeholders)}@@"
        placeholders[token] = content
        return token

    def code_repl(match: re.Match[str]) -> str:
        return stash(f"<code>{html.escape(match.group(1))}</code>")

    def link_repl(match: re.Match[str]) -> str:
        label = html.escape(match.group(1))
        href = match.group(2).strip()
        if href.startswith("#"):
            target = "#" + normalize_anchor(href)
        else:
            resolved = _resolve_link_path(base_path, href)
            target = html.escape(resolved)
        return stash(f'<a href="{target}">{label}</a>')

    text = re.sub(r"`([^`]+)`", code_repl, text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link_repl, text)
    text = html.escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", text)
    for token, content in placeholders.items():
        text = text.replace(token, content)
    return text


def _resolve_link_path(base_path: Path, href: str) -> str:
    href = href.strip()
    if re.match(r"^[a-z]+://", href, re.IGNORECASE):
        return href
    if href.startswith("#"):
        return "#" + normalize_anchor(href)
    path = (base_path.parent / href).resolve()
    return path.as_uri()


def _html_image_src(base_path: Path, href: str) -> str:
    href = href.strip()
    if re.match(r"^[a-z]+://", href, re.IGNORECASE):
        return href
    path = (base_path.parent / href).resolve()
    if not path.exists():
        return html.escape(href)
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def render_markdown_html(markdown: str, base_path: Path) -> str:
    markdown = _normalize_local_anchor_links(contents(markdown))
    if markdown_lib is not None:
        prepared = _inject_heading_ids(markdown)
        prepared = re.sub(
            r"!\[([^\]]*)\]\(([^)]+)\)",
            lambda m: f'<p class="image"><img src="{_html_image_src(base_path, m.group(2))}" alt="{html.escape(m.group(1).strip())}"></p>',
            prepared,
        )
        body = markdown_lib.markdown(prepared, extensions=["tables", "sane_lists"])
    else:
        body = _markdown_to_html_fallback(markdown, base_path)
    cover = (f'<p>{HANDBOOK_INFO}</p><p class="image"><img width="250" alt="Bleepling" '
             f'src="{_html_image_src(base_path, BIRD)}"></p>')
    body = body.replace("</h1>", "</h1>" + cover, 1)
    return (
        "<!DOCTYPE html><html lang=\"de\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Bleepling – Anwenderhandbuch</title>"
        "<style>"
        "body{font-family:'Segoe UI',Arial,sans-serif;line-height:1.55;color:#1f2933;max-width:1100px;margin:0 auto;padding:32px 36px;background:#fff;}"
        "img{max-width:100%;height:auto;}h1,h2,h3,h4{color:#13293d;margin-top:1.5em;}h1{font-size:2rem;}h2{font-size:1.5rem;}h3{font-size:1.2rem;}"
        "table{border-collapse:collapse;width:100%;margin:1rem 0;}th,td{border:1px solid #c8d0d9;padding:8px;vertical-align:top;}th{background:#eef3f8;text-align:left;}"
        "blockquote{border-left:4px solid #7a9e7e;padding:0.2rem 1rem;margin:1rem 0;background:#f7fbf7;}"
        "code{background:#f2f4f7;padding:0.1rem 0.35rem;border-radius:4px;}a{color:#0b63ce;text-decoration:none;}a:hover{text-decoration:underline;}"
        ".image{text-align:center;margin:1.5rem 0;}header{display:flex;align-items:center;gap:1rem;padding:1rem;background:#edf5fa;border-radius:12px}header strong{font-size:1.4rem} @media print{body{padding:0}h2,h3{break-after:avoid}img{max-height:85vh}}"
        "</style></head><body>"
        f"{body}</body></html>"
    )


class HandbookDialog(AnchoredDialog):
    def __init__(self, owner, handbook_file: Path, anchor: str | None = None):
        super().__init__(owner.winfo_toplevel())
        self.owner = owner
        self.handbook_path = handbook_file
        self.title(HANDBOOK_TITLE)
        prefs = getattr(owner.winfo_toplevel(),"_read_state",dict)().get("handbook",{})
        self.geometry(f"{min(self.winfo_screenwidth(),prefs.get('width',1100))}x{min(self.winfo_screenheight(),prefs.get('height',820))}")
        self._saved_split = prefs.get("split",310)
        self._search_timer = None
        self.minsize(860, 620)
        self.transient(owner.winfo_toplevel())
        self._rendered_images: list[object] = []
        self._link_counter = 0
        self._heading_positions: dict[str, str] = {}
        self._heading_titles: dict[str, str] = {}
        self._heading_aliases: dict[str, str] = {}
        self._search_matches: list[tuple[str, str]] = []
        self._current_search_index = -1
        self._last_search_term = ""
        self._chapter_lines = []
        self._visible_chapter = None
        self.source = ""
        self.headings = []
        self._build()
        self._load_handbook()
        def show_spread(event):
            if event.width < 650:
                return
            self.pane.unbind("<Configure>", binding)
            width = event.width
            split = self._saved_split
            if not isinstance(split, int) or not 260 <= split <= width - 365:
                split = width // 3
            self.pane.sash_place(0,split,0)
            first = next((h.anchor for h in self.headings if h.level==2 and h.title!="Inhaltsverzeichnis"), None)
            target = self._resolve_anchor(anchor) if anchor else first
            if target and self.outline.exists(target):
                self.outline.item(target,open=True)
                self.outline.see(target)
                self.outline.focus(target)
                if anchor:
                    self.after_idle(lambda:self.jump_to_anchor(target))
        binding = self.pane.bind("<Configure>",show_spread,add="+")
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        with Image.open(handbook_path().parent / BIRD) as bird:
            self.bird = ImageTk.PhotoImage(bird.convert("RGBA").resize((250,250), Image.Resampling.LANCZOS),master=self)
        search_row = ttk.Frame(outer)
        search_row.grid(row=1,column=0,sticky="ew",pady=(0,8))
        with Image.open(handbook_path().parent.parent / "assets/vogel3_light_512.png") as bird:
            self.reading_bird = ImageTk.PhotoImage(bird.convert("RGBA").resize((54, 54), Image.Resampling.LANCZOS), master=self)
        ttk.Label(search_row, image=self.reading_bird).pack(side="right", padx=(6, 0))
        ttk.Label(search_row,text="Handbuch durchsuchen").pack(side="left",padx=(0,8))
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(search_row, textvariable=self.search_var, width=36)
        self.search_entry.pack(side="left")
        ttk.Button(search_row, text="Suchen", command=self.find_next).pack(side="left", padx=(8, 4))
        ttk.Button(search_row, text="Zurück", command=self.find_previous).pack(side="left", padx=4)
        ttk.Button(search_row, text="Weiter", command=self.find_next).pack(side="left", padx=4)
        self.search_status_var = tk.StringVar(value="")
        ttk.Label(search_row, textvariable=self.search_status_var, width=12).pack(side="left", padx=(8, 0))

        pane = self.pane = tk.PanedWindow(outer,orient="horizontal",sashwidth=6,
                                          sashrelief="ridge",borderwidth=0,showhandle=True)
        pane.grid(row=2,column=0,sticky="nsew")
        self.nav = ttk.Notebook(pane)
        pane.add(self.nav,minsize=260,width=310,stretch="never")
        outline_page = ttk.Frame(self.nav)
        results_page = ttk.Frame(self.nav)
        self.outline = ttk.Treeview(outline_page,show="tree",selectmode="extended")
        self.results = ttk.Treeview(results_page,columns=("auszug",),show="tree headings")
        self.results.heading("#0",text="Kapitel")
        self.results.heading("auszug",text="Textauszug")
        self.outline.column("#0",width=300)
        self.results.column("#0",width=145)
        self.results.column("auszug",width=180)
        for title,tree in (("Kapitel und Unterkapitel",self.outline),("Treffer",self.results)):
            self.nav.add(tree.master,text=title)
            bar = ttk.Scrollbar(tree.master,command=tree.yview)
            bar.pack(side="right",fill="y")
            tree.configure(yscrollcommand=bar.set)
            tree.pack(fill="both",expand=True)
            tree.bind("<<TreeviewSelect>>",lambda _,t=tree:self.jump_to_anchor(t.selection()[0]) if t.selection() else None)
        self.search_entry.bind("<Return>",lambda _: self.find_next())
        viewer = ttk.Frame(pane)
        pane.add(viewer,minsize=360,stretch="always")
        viewer.columnconfigure(0, weight=1)
        viewer.rowconfigure(0, weight=1)

        self.text = tk.Text(viewer, wrap="word", padx=16, pady=16, undo=False, cursor="arrow")
        self.text.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(viewer, orient="vertical", command=self.text.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        self.outline.tag_configure("reading",background="#dcecf6")
        def scrolled(first,last):
            yscroll.set(first,last)
            if not self._chapter_lines:
                return
            line = int(self.text.index("@0,0").split(".")[0])
            index = max(0,bisect_right(self._chapter_lines,line)-1)
            anchor = self.headings[index].anchor
            if anchor != self._visible_chapter:
                if self._visible_chapter:
                    self.outline.item(self._visible_chapter,tags=())
                self.outline.item(anchor,tags=("reading",))
                self._visible_chapter = anchor
        self.text.configure(yscrollcommand=scrolled)
        style = ttk.Style(self)
        nav_font = style.lookup("Treeview", "font") or "TkDefaultFont"
        self.reader_font = tkfont.Font(root=self, font=nav_font)
        self.reader_font.configure(size=max(13, self.reader_font.actual("size")))
        zoom_key = "font:HandbookDialog:reader"
        restore_zoom(self.text, zoom_key, shared=self.reader_font)
        self.text.tag_configure("body", spacing1=1, spacing3=6)
        self.text.tag_configure("h1", spacing1=14, spacing3=10)
        self.text.tag_configure("h2", spacing1=12, spacing3=8)
        self.text.tag_configure("h3", spacing1=10, spacing3=7)
        self.table_rows = []
        self.table_header_font = tkfont.Font(root=self, font=self.reader_font)
        self.text.bind("<Configure>", self._fit_tables, add="+")
        def size_reader_tags():
            size = self.reader_font.actual("size")
            family = self.reader_font.actual("family")
            style.configure("Handbook.Treeview", font=self.reader_font,
                            rowheight=self.reader_font.metrics("linespace") + 6)
            style.configure("Handbook.Treeview.Heading", font=(family, size, "bold"))
            for tag, scale in (("h1", 1.6), ("h2", 1.35), ("h3", 1.15)):
                self.text.tag_configure(tag, font=(family, round(size * scale), "bold"))
            self.table_header_font.configure(size=size, family=family, weight="bold")
            self._fit_tables()

        def zoom_reader(event):
            position = self.text.index("@0,0")
            zoom_event(event, self.reader_font, zoom_key)
            size_reader_tags()
            self.text.yview(position)
            return "break"

        size_reader_tags()
        def scroll_column(event):
            delta = event.delta
            if delta:
                steps = max(1, abs(delta) // 120)
                event.widget.yview_scroll(steps * (-3 if delta > 0 else 3), "units")
            return "break"

        for tree in (self.outline, self.results):
            tree.configure(style="Handbook.Treeview")
        for widget in (self.text, self.outline, self.results):
            widget.bind("<MouseWheel>", scroll_column)
            for sequence in ZOOM_EVENTS:
                widget.bind(sequence, zoom_reader)
        self.text.tag_configure("cover_image", justify="center", spacing1=8, spacing3=10)
        self.text.tag_configure("quote", lmargin1=22, lmargin2=22, foreground="#325b2b", spacing1=6, spacing3=6)
        self.text.tag_configure("bullet", lmargin1=18, lmargin2=34, spacing3=3)
        self.text.tag_configure("search_match", background="#FFF2B8")
        self.text.tag_configure("search_active", background="#F7E48B")

        button_row = ttk.Frame(outer)
        button_row.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        for label,command in (
            ("HTML exportieren …", lambda: self.export_dialog("HTML")),
            ("DOCX / PDF …", lambda: self.export_dialog("DOCX")),
            ("Im Browser öffnen", self.open_browser),
            ("Druckvorschau …", lambda: self.export_dialog("Druckvorschau")),
        ):
            ttk.Button(button_row,text=label,command=command,style="GuidePrimary.TButton").pack(side="left",padx=(0,6))
        ttk.Button(button_row,text="Schließen",command=self._close).pack(side="right")
        self.outline.bind("<Button-3>", self.chapter_menu)

        self.search_var.trace_add("write", lambda *_: self._schedule_search())
        self.bind("<Control-f>", lambda _e: self._focus_search())
        self.bind("<F3>", lambda _e: self.find_next())
        self.bind("<Shift-F3>", lambda _e: self.find_previous())

    def _schedule_search(self):
        self._reset_search()
        if self._search_timer is not None:
            self.after_cancel(self._search_timer)
            self._search_timer = None
        if self.search_var.get().strip():
            self._search_timer = self.after(240,self.find_next)
        else:
            self.results.delete(*self.results.get_children())
            self.nav.select(self.outline.master)

    def _focus_search(self):
        try:
            self.search_entry.focus_set()
            self.search_entry.selection_range(0, "end")
        except Exception:
            self.focus_set()
        return "break"

    def _close(self) -> None:
        root = self.owner.winfo_toplevel()
        if hasattr(root,"_state_file"):
            data = root._read_state()
            data["handbook"] = {"width":self.winfo_width(),"height":self.winfo_height(),"split":self.pane.sash_coord(0)[0]}
            try:
                atomic_write_text(root._state_file(),json.dumps(data,ensure_ascii=False,indent=2))
            except OSError:
                pass
        if getattr(root, "_bleepling_handbook_dialog", None) is self:
            root._bleepling_handbook_dialog = None
        self.destroy()

    def _load_handbook(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.table_rows.clear()
        self._rendered_images.clear()
        self._heading_positions.clear()
        self._heading_titles.clear()
        self._heading_aliases.clear()
        if not self.handbook_path.exists():
            self.text.insert("1.0", "Das Benutzerhandbuch wurde nicht gefunden.\n", ("body",))
            self.text.configure(state="disabled")
            return
        markdown = self.handbook_path.read_text(encoding="utf-8")
        self.source = markdown
        markdown = contents(markdown)
        self.headings = parse_handbook_headings(markdown)
        for h in self.headings:
            self.outline.insert(h.parent_anchor or "","end",iid=h.anchor,text=h.title,open=True)
        self._collect_heading_aliases(markdown)
        self._render_markdown(markdown)
        self._chapter_lines = [int(self._heading_positions[h.anchor].split(".")[0]) for h in self.headings]
        self.text.configure(state="disabled")

    def _collect_heading_aliases(self, markdown: str) -> None:
        for line in markdown.splitlines():
            match = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
            if not match:
                continue
            title = match.group(2).strip()
            title, anchor = heading_parts(title)
            plain = _strip_leading_numbering(title)
            self._heading_titles[anchor] = title
            self._heading_aliases[anchor] = anchor
            self._heading_aliases[normalize_anchor(plain)] = anchor

    def _render_markdown(self, markdown: str) -> None:
        lines = markdown.splitlines()
        table_rows: list[str] = []

        def flush_table() -> None:
            nonlocal table_rows
            if not table_rows:
                return
            self._insert_table(table_rows)
            table_rows = []

        for raw_line in lines:
            stripped = raw_line.strip()
            if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
                table_rows.append(stripped)
                continue

            flush_table()

            if not stripped:
                self.text.insert("end", "\n")
                continue

            heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
            if heading:
                level = min(len(heading.group(1)), 3)
                title = heading.group(2).strip()
                title, anchor = heading_parts(title)
                idx = self.text.index("end-1c")
                self._heading_positions[anchor] = idx
                cover = level == 1 and len(self._heading_positions) == 1
                self.text.insert("end", _display_plain_text(title) + "\n", (f"h{level}",))
                if cover:
                    self.text.insert("end", HANDBOOK_INFO + "\n", ("body",))
                    start = self.text.index("end-1c")
                    self.text.image_create("end", image=self.bird)
                    self.text.insert("end", "\n")
                    self.text.tag_add("cover_image", start, "end-1c")
                continue

            image_match = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
            if image_match:
                self._insert_image(image_match.group(2).strip(), image_match.group(1).strip())
                continue

            bullet = re.match(r"^[-*]\s+(.*)$", stripped)
            if bullet:
                depth = (len(raw_line) - len(raw_line.lstrip())) // 4
                tag = f"bullet_{depth}"
                margin = 18 + 24 * depth
                self.text.tag_configure(tag, lmargin1=margin, lmargin2=margin + 16, spacing3=3)
                self.text.insert("end", "• ", (tag,))
                self._insert_inline_segments(bullet.group(1), base_tags=("body", tag))
                self.text.insert("end", "\n")
                continue

            ordered = re.match(r"^(\d+)\.\s+(.*)$", stripped)
            if ordered:
                self.text.insert("end", f"{ordered.group(1)}. ", ("bullet",))
                self._insert_inline_segments(ordered.group(2), base_tags=("body", "bullet"))
                self.text.insert("end", "\n")
                continue

            if stripped.startswith(">"):
                quote = stripped.lstrip(">").strip()
                self._insert_inline_segments(quote, base_tags=("body", "quote"))
                self.text.insert("end", "\n")
                continue

            self._insert_inline_segments(stripped, base_tags=("body",))
            self.text.insert("end", "\n")

        flush_table()

    def _insert_image(self, href: str, alt: str) -> None:
        path = (self.handbook_path.parent / href).resolve()
        if Image is not None and ImageTk is not None and path.exists():
            try:
                img = Image.open(path)
                max_width = 760
                width, height = img.size
                if width > max_width:
                    ratio = max_width / float(width)
                    img = img.resize((int(width * ratio), int(height * ratio)))
                tk_img = ImageTk.PhotoImage(img)
                self._rendered_images.append(tk_img)
                self.text.image_create("end", image=tk_img)
                self.text.insert("end", "\n")
                return
            except Exception:
                pass
        self.text.insert("end", f"[Bild: {alt or path.name}]\n", ("body",))

    def _insert_table(self, table_lines: list[str]) -> None:
        rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in table_lines]
        if len(rows) >= 2 and all(re.fullmatch(r"[:\- ]+", cell or "") for cell in rows[1]):
            rows = [rows[0]] + rows[2:]
        columns = max(map(len, rows))
        # Longer columns get extra space while short headings remain readable.
        weights = [max(12, min(48, max(len(row[i]) for row in rows if i < len(row))))
                   for i in range(columns)]
        for index, row in enumerate(rows):
            frame = tk.Frame(self.text, background="#A6BAC8")
            background = "#D6E8F4" if index == 0 else ("#FFFFFF" if index % 2 else "#F1F6FA")
            cells = []
            for col in range(columns):
                label = tk.Label(frame, text=_display_plain_text(row[col]) if col < len(row) else "",
                                 font=self.table_header_font if index == 0 else self.reader_font,
                                 background=background, foreground="#203340", anchor="nw",
                                 justify="left", padx=6, pady=5, borderwidth=0)
                label.grid(row=0, column=col, sticky="nsew", padx=(1, 0), pady=(1, 0))
                cells.append(label)
            self.text.window_create("end", window=frame)
            self.text.insert("end", "\n")
            self.table_rows.append((frame, cells, weights, background))
            for widget in (frame, *cells):
                for sequence in ("<MouseWheel>", *ZOOM_EVENTS):
                    widget.bind(sequence, lambda event, seq=sequence: self._table_wheel(event, seq))
        self.text.insert("end", "\n")
        self._fit_tables()

    def _table_wheel(self, event, sequence):
        options = {"delta": event.delta} if "MouseWheel" in sequence else {}
        self.text.event_generate(sequence, **options)
        return "break"

    def _fit_tables(self, event=None):
        available = max(160, self.text.winfo_width() - 2 * sum(
            self.text.winfo_pixels(self.text.cget(option)) for option in ("padx", "borderwidth", "highlightthickness")
        ) - 2)
        for frame, cells, weights, _ in self.table_rows:
            if getattr(frame, "_table_width", None) == available:
                continue
            frame._table_width = available
            offset = 0
            total = sum(weights)
            for i, (cell, weight) in enumerate(zip(cells, weights)):
                width = available * (offset + weight) // total - available * offset // total
                offset += weight
                frame.columnconfigure(i, minsize=width)
                cell.configure(wraplength=max(1, width - 15))

    def _insert_inline_segments(self, text: str, base_tags: tuple[str, ...] = ("body",)) -> None:
        pattern = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
        last = 0
        for match in pattern.finditer(text):
            if match.start() > last:
                plain = _display_plain_text(text[last:match.start()])
                if plain:
                    self.text.insert("end", plain, base_tags)
            label = _display_plain_text(match.group(1))
            href = match.group(2).strip()
            self._insert_link(label, href, base_tags)
            last = match.end()
        if last < len(text):
            plain = _display_plain_text(text[last:])
            if plain:
                self.text.insert("end", plain, base_tags)

    def _insert_link(self, label: str, href: str, base_tags: tuple[str, ...]) -> None:
        tag = f"link_{self._link_counter}"
        self._link_counter += 1
        self.text.tag_configure(tag, foreground="#0b63ce", underline=True)
        self.text.tag_bind(tag, "<Enter>", lambda _e: self.text.configure(cursor="hand2"))
        self.text.tag_bind(tag, "<Leave>", lambda _e: self.text.configure(cursor="arrow"))
        self.text.tag_bind(tag, "<Button-1>", lambda _e, target=href: self._open_link(target))
        self.text.insert("end", label, (*base_tags, tag))

    def _open_link(self, href: str) -> None:
        if href.startswith("#"):
            self.jump_to_anchor(href)
            return
        if re.match(r"^[a-z]+://", href, re.IGNORECASE):
            webbrowser.open(href)
            return
        path = (self.handbook_path.parent / href).resolve()
        if not path.exists():
            messagebox.showwarning("Link öffnen", f"Die verlinkte Datei wurde nicht gefunden:\n\n{path}", parent=self)
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(path))
            else:
                webbrowser.open(path.as_uri())
        except Exception as exc:
            messagebox.showerror("Link öffnen", f"Die Datei konnte nicht geöffnet werden:\n\n{exc}", parent=self)

    def _resolve_anchor(self, target: str | None) -> str | None:
        if not target:
            return None
        normalized = normalize_anchor(target)
        if normalized in self._heading_positions:
            return normalized
        alias = self._heading_aliases.get(normalized)
        if alias and alias in self._heading_positions:
            return alias
        plain = normalize_anchor(_strip_leading_numbering(target))
        alias = self._heading_aliases.get(plain)
        if alias and alias in self._heading_positions:
            return alias
        for key, title in self._heading_titles.items():
            title_plain = normalize_anchor(_strip_leading_numbering(title))
            if normalized in {key, title_plain} or normalized in title_plain or title_plain in normalized:
                return key
        return None

    def jump_to_anchor(self, target: str | None) -> bool:
        anchor = self._resolve_anchor(target)
        if not anchor:
            return False
        position = self._heading_positions.get(anchor)
        if not position:
            return False
        self.text.yview(position)
        self.text.mark_set("insert", position)
        self.text.tag_remove("sel", "1.0", "end")
        line_end = f"{position} lineend"
        self.text.tag_add("sel", position, line_end)
        self.after(700, lambda: self.text.tag_remove("sel", "1.0", "end"))
        return True

    def _reset_search(self) -> None:
        self._last_search_term = ""
        self._current_search_index = -1
        self._clear_search_highlights()
        self.search_status_var.set("")

    def _clear_search_highlights(self) -> None:
        self.text.tag_remove("search_match", "1.0", "end")
        self.text.tag_remove("search_active", "1.0", "end")
        self._search_matches.clear()
        for _, cells, _, background in self.table_rows:
            for cell in cells:
                cell.configure(background=background)

    def _run_search(self, direction: int) -> None:
        term = self.search_var.get().strip()
        if not term:
            self._reset_search()
            return
        if term != self._last_search_term:
            self.results.delete(*self.results.get_children())
            for anchor, snippet in ranked_sections(self.source, term):
                self.results.insert(
                    "", "end", iid=anchor, text=self._heading_titles.get(anchor, anchor), values=(snippet,)
                )
            self.nav.select(self.results.master)
            self._last_search_term = term
            self._current_search_index = -1
        ids = self.results.get_children()
        if not ids:
            self.search_status_var.set("0 Treffer")
            return
        self._current_search_index = (self._current_search_index + direction) % len(ids)
        selected = ids[self._current_search_index]
        self.results.selection_set(selected)
        self.results.see(selected)
        self.jump_to_anchor(selected)
        self.text.tag_remove("search_match","1.0","end")
        start = self._heading_positions[selected]
        index = next(i for i,h in enumerate(self.headings) if h.anchor == selected)
        end = self._heading_positions[self.headings[index+1].anchor] if index+1 < len(self.headings) else "end"
        needles = [a or b for a, b in re.findall(r'"([^"]+)"|(\S+)', term.casefold())]
        for frame, cells, _, background in self.table_rows:
            in_section = self.text.compare(str(frame), ">=", start) and self.text.compare(str(frame), "<", end)
            for cell in cells:
                matched = in_section and any(n in cell.cget("text").casefold() for n in needles)
                cell.configure(background="#FFF2B8" if matched else background)
        for phrase, word in re.findall(r'"([^"]+)"|(\S+)',term):
            needle = phrase or word
            at = start
            while at := self.text.search(needle,at,stopindex=end,nocase=True):
                following = self.text.index(f"{at}+{len(needle)}c")
                self.text.tag_add("search_match",at,following)
                at = following
        self.search_status_var.set(f"{self._current_search_index + 1} / {len(ids)}")

    def find_next(self) -> None:
        if self._search_timer is not None:
            self.after_cancel(self._search_timer)
            self._search_timer=None
        self._run_search(1)

    def find_previous(self) -> None:
        self._run_search(-1)

    def open_browser(self, subset=None, *, printing=False):
        try:
            source = build_handbook_excerpt(self.source, subset, handbook_title=HANDBOOK_TITLE) if subset else self.source
            page = render_markdown_html(source,self.handbook_path)
            if printing:
                page = page.replace("</body>", '<script>window.addEventListener("load",()=>window.print())</script></body>')
            cache = Path(tempfile.gettempdir()) / "Bleepling-Handbuch"
            cache.mkdir(exist_ok=True)
            output = cache / ("Druckvorschau.html" if printing else "Anwenderhandbuch.html")
            atomic_write_text(output,page,encoding="utf-8")
            if not webbrowser.open(output.as_uri()):
                raise OSError("Der Standardbrowser konnte nicht geöffnet werden.")
        except (OSError,ValueError) as exc:
            messagebox.showerror("Handbuch öffnen",str(exc),parent=self)

    def chapter_menu(self,event):
        anchor = self.outline.identify_row(event.y)
        if anchor and self.outline.parent(anchor) and anchor != "inhaltsverzeichnis":
            menu = tk.Menu(self,tearoff=False)
            menu.add_command(label="Dieses Kapitel exportieren …",command=lambda:self.export_dialog("DOCX",anchor))
            menu.tk_popup(event.x_root,event.y_root)

    def export_dialog(self, initial_format="HTML", initial_anchor=None):
        win = AnchoredDialog(self, kind="handbook_dialog.export_dialog")
        win.title("Handbuch exportieren")
        win.transient(self)
        frame = ttk.Frame(win, padding=16)
        frame.pack(fill="both", expand=True)
        selected = list(self.outline.selection())
        if self.nav.select() == str(self.results.master) and self.results.selection():
            selected = list(self.results.selection())
        visible=self.text.index("@0,0")
        current=None
        part=None
        for heading in self.headings:
            pos=self._heading_positions.get(heading.anchor)
            if pos and self.text.compare(pos,"<=",visible) and heading.level>1 and heading.title!="Inhaltsverzeichnis":
                current=heading.anchor
                if heading.level==2:
                    part=current
        if initial_anchor:
            current = initial_anchor
            part = current
            while self.outline.parent(part) and self.outline.parent(self.outline.parent(part)):
                part = self.outline.parent(part)
        kind = tk.StringVar(value=initial_format)
        scope = tk.StringVar(value="Aktuelles Kapitel" if initial_anchor else "Gesamtes Handbuch")
        for title, var, options in (
            ("Format", kind, ["HTML", "DOCX", "PDF", "DOCX und PDF", "Druckvorschau"]),
            ("Umfang", scope, ["Gesamtes Handbuch", "Aktuelles Kapitel", "Aktueller Hauptabschnitt", "Markierte Kapitel"]),
        ):
            ttk.Label(frame, text=title).pack(anchor="w")
            ttk.Combobox(frame, textvariable=var, values=options, state="readonly").pack(
                fill="x", pady=(0, 8)
            )
        chapters = [h for h in self.headings if h.level > 1 and h.title != "Inhaltsverzeichnis"]
        tree_area = ttk.Frame(frame)
        tree_area.pack(fill="both",expand=True)
        tree = ttk.Treeview(tree_area,show="tree",height=10)
        bar = ttk.Scrollbar(tree_area,command=tree.yview)
        bar.pack(side="right",fill="y")
        tree.configure(yscrollcommand=bar.set)
        tree.pack(fill="both",expand=True)
        checked = set()
        def branch(anchor):
            nodes = [anchor]
            for child in tree.get_children(anchor):
                nodes.extend(branch(child))
            return nodes
        def roots():
            return [h.anchor for h in chapters if h.anchor in checked and tree.parent(h.anchor) not in checked]
        def redraw():
            for h in chapters:
                descendants = branch(h.anchor)
                icon = "☑" if h.anchor in checked else "◩" if checked.intersection(descendants) else "☐"
                tree.item(h.anchor,text=f"{icon}  {h.title}")
        for h in chapters:
            tree.insert(h.parent_anchor if tree.exists(h.parent_anchor or "") else "", "end", iid=h.anchor)
        def scope_changed(*_):
            if scope.get() == "Markierte Kapitel":
                return
            checked.clear()
            if scope.get()=="Gesamtes Handbuch":
                checked.update(h.anchor for h in chapters)
            else:
                anchor = current if scope.get()=="Aktuelles Kapitel" else part
                if anchor and tree.exists(anchor):
                    checked.update(branch(anchor))
                    tree.see(anchor)
            redraw()
        scope.trace_add("write",scope_changed)
        def toggle(anchor):
            if not anchor:
                return
            scope.set("Markierte Kapitel")
            nodes = branch(anchor)
            if anchor in checked:
                checked.difference_update(nodes)
                parent = tree.parent(anchor)
                while parent:
                    checked.discard(parent)
                    parent = tree.parent(parent)
            else:
                checked.update(nodes)
            redraw()
        def click(event):
            if tree.identify_element(event.x,event.y).endswith("indicator"):
                return
            row = tree.identify_row(event.y)
            if row:
                tree.focus(row)
                toggle(row)
                return "break"
        tree.bind("<Button-1>",click)
        tree.bind("<space>",lambda _:toggle(tree.focus()))
        actions = ttk.Frame(frame)
        actions.pack(fill="x",pady=4)
        ttk.Button(actions,text="Alles auswählen",command=lambda:scope.set("Gesamtes Handbuch")).pack(side="left")
        def clear():
            scope.set("Markierte Kapitel")
            checked.clear()
            redraw()
        ttk.Button(actions,text="Auswahl aufheben",command=clear).pack(side="left",padx=6)
        scope_changed()
        if selected and not initial_anchor and any(tree.exists(a) for a in selected):
            clear()
            for anchor in selected:
                if tree.exists(anchor):
                    checked.update(branch(anchor))
            redraw()
        def start():
            subset = roots() if scope.get() == "Markierte Kapitel" else []
            if scope.get() in ("Aktuelles Kapitel","Aktueller Hauptabschnitt"):
                anchor=current if scope.get()=="Aktuelles Kapitel" else part
                subset=[anchor] if anchor else []
            if scope.get() != "Gesamtes Handbuch" and not subset:
                messagebox.showinfo(
                    "Kapitel markieren", "Wähle im Inhaltsbaum ein oder mehrere Kapitel aus.", parent=win
                )
                return
            if kind.get() == "Druckvorschau":
                win.destroy()
                self.open_browser(subset,printing=True)
                return
            folder = filedialog.askdirectory(parent=win, title="Zielordner für das Handbuch")
            if not folder:
                return
            fmt = "both" if kind.get()=="DOCX und PDF" else kind.get().lower()
            target = Path(folder)
            stem = "Bleepling_Benutzerhandbuch"
            name = stem
            if subset:
                section = subset[0] if len(subset)==1 else "auswahl"
                safe = re.sub(r"[^A-Za-z0-9_-]+","-",section).strip("-")[:80] or "auswahl"
                name += "_Auszug_"+safe
            if any((target / (name + "." + ext)).exists() for ext in (("docx","pdf") if fmt=="both" else (fmt,))) and not messagebox.askyesno(
                "Datei ersetzen", "Vorhandene Handbuchdatei ersetzen?", parent=win
            ):
                return
            win.destroy()
            self.search_status_var.set("Export läuft")

            def work():
                if fmt == "html":
                    source = (
                        build_handbook_excerpt(self.source, subset, handbook_title="Bleepling")
                        if subset
                        else self.source
                    )
                    output = target / (name + ".html")
                    atomic_write_text(
                        output, render_markdown_html(source, self.handbook_path), encoding="utf-8-sig"
                    )
                    return [output]
                return build_handbook(
                    self.handbook_path,
                    handbook_title=HANDBOOK_TITLE,
                    output_stem=stem,
                    output_dir=target,
                    export_format=fmt,
                    include_ids=subset,
                    cover=f"{HANDBOOK_INFO}\n\n![Bleepling]({BIRD}){{width=2.6in}}",
                )

            def finished(future):
                try:
                    files = future.result()
                    messagebox.showinfo("Handbuch exportiert", "\n".join(item.name for item in files), parent=self)
                except Exception as exc:
                    messagebox.showerror("Handbuchexport", str(exc), parent=self)
                self.search_status_var.set("")

            run_background(self, work, finished)

        ttk.Button(frame, text="Weiter …",style="GuidePrimary.TButton", command=start).pack(pady=10)


def open_handbook(owner, anchor: str | None = None) -> HandbookDialog:
    root = owner.winfo_toplevel()
    existing = getattr(root, "_bleepling_handbook_dialog", None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.deiconify()
                existing.lift()
                existing.focus_set()
                if anchor:
                    existing.jump_to_anchor(anchor)
                else:
                    existing.text.yview_moveto(0)
                return existing
        except Exception:
            pass
    dialog = HandbookDialog(owner, handbook_path(), anchor=anchor)
    root._bleepling_handbook_dialog = dialog
    return dialog
