from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4


@dataclass(frozen=True)
class HandbookHeading:
    level: int
    title: str
    anchor: str
    line_index: int
    end_index: int
    parent_anchor: str | None


def markdown_anchor(value: str) -> str:
    text = value.strip().lower()
    for source, target in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(source, target)
    text = re.sub(r"`+", "", text)
    text = re.sub(r"[^a-z0-9\s_-]+", "", text)
    return re.sub(r"[\s_-]+", "-", text).strip("-") or "abschnitt"


def _split_heading(line: str) -> tuple[int, str, str | None] | None:
    match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
    if not match:
        return None
    title = match.group(2).strip()
    explicit = re.search(r"\s*\{#([A-Za-z0-9_.:-]+)\}\s*$", title)
    if explicit:
        return len(match.group(1)), title[: explicit.start()].strip(), explicit.group(1)
    return len(match.group(1)), title, None


def parse_handbook_headings(markdown: str) -> list[HandbookHeading]:
    lines = markdown.splitlines()
    raw: list[tuple[int, str, str, int, str | None]] = []
    used: set[str] = set()
    parents: dict[int, str] = {}
    pending_anchor: str | None = None
    pending_help_id: str | None = None
    in_code = False

    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        anchor_match = re.match(r'^<a\s+(?:id|name)=["\']([^"\']+)["\']\s*></a>$', stripped, re.I)
        if anchor_match:
            pending_anchor = anchor_match.group(1)
            continue
        help_match = re.match(r"^<!--\s*help-id:\s*([A-Za-z0-9_.:-]+)\s*-->$", stripped)
        if help_match:
            pending_help_id = help_match.group(1)
            continue
        heading = _split_heading(line)
        if heading is None:
            continue
        level, title, explicit = heading
        anchor = explicit or pending_anchor or pending_help_id or markdown_anchor(title)
        pending_anchor = None
        pending_help_id = None
        base = anchor
        suffix = 2
        while anchor in used:
            anchor = f"{base}-{suffix}"
            suffix += 1
        used.add(anchor)
        parent_anchor = next(
            (parents[parent_level] for parent_level in range(level - 1, 0, -1) if parent_level in parents),
            None,
        )
        parents[level] = anchor
        for deeper in [key for key in parents if key > level]:
            parents.pop(deeper, None)
        raw.append((level, title, anchor, index, parent_anchor))

    return [
        HandbookHeading(
            level=level,
            title=title,
            anchor=anchor,
            line_index=line_index,
            end_index=raw[position + 1][3] if position + 1 < len(raw) else len(lines),
            parent_anchor=parent_anchor,
        )
        for position, (level, title, anchor, line_index, parent_anchor) in enumerate(raw)
    ]


def list_handbook_headings(markdown: str) -> list[tuple[str, int, str]]:
    return [(heading.anchor, heading.level, heading.title) for heading in parse_handbook_headings(markdown)]


def strip_manual_toc(markdown: str) -> str:
    lines = markdown.splitlines()
    headings = parse_handbook_headings(markdown)
    toc = next((item for item in headings if item.title.strip().lower() == "inhaltsverzeichnis"), None)
    if toc is None:
        title = headings[0] if headings else None
        if title is None:
            return "# Anwenderhandbuch\n\n## Inhaltsverzeichnis\n\n" + markdown.rstrip() + "\n"
        insert_at = title.end_index
        kept = lines[:insert_at] + ["", "## Inhaltsverzeichnis", ""] + lines[insert_at:]
        return "\n".join(kept).rstrip() + "\n"
    next_heading = next(
        (item for item in headings if item.line_index > toc.line_index and item.level <= toc.level),
        None,
    )
    end = next_heading.line_index if next_heading else len(lines)
    kept = lines[: toc.line_index + 1] + [""] + lines[end:]
    return "\n".join(kept).rstrip() + "\n"


def _format_date_de(value: date) -> str:
    months = (
        "Januar", "Februar", "März", "April", "Mai", "Juni",
        "Juli", "August", "September", "Oktober", "November", "Dezember",
    )
    return f"{value.day}. {months[value.month - 1]} {value.year}"


def _remove_omitted_links(markdown: str, included: set[str]) -> str:
    pattern = re.compile(r"\[([^\]]+)\]\(#([A-Za-z0-9_.:-]+)\)")
    output: list[str] = []
    in_code = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        if not in_code:
            line = pattern.sub(lambda match: match.group(0) if match.group(2) in included else match.group(1), line)
        output.append(line)
    return "\n".join(output)


def _rewrite_local_image_paths(markdown: str, source: Path) -> str:
    pattern = re.compile(r"(!\[[^\]]*\]\()([^)\s]+)([^)]*\))")

    def replace(match: re.Match[str]) -> str:
        target = match.group(2).strip("<>")
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith("#"):
            return match.group(0)
        decoded = unquote(target)
        candidates = [(source.parent / decoded).resolve()]
        normalized = decoded.replace("\\", "/")
        if normalized.startswith("../"):
            candidates.append((source.parent / normalized[3:]).resolve())
        candidates.append((source.parent.parent / decoded).resolve())
        resolved = next((candidate for candidate in candidates if candidate.exists()), None)
        if resolved is None:
            return match.group(0)
        return f"{match.group(1)}<{resolved.as_posix()}>{match.group(3)}"

    return pattern.sub(replace, markdown)


def build_handbook_excerpt(
    markdown: str,
    selected_anchors: list[str],
    *,
    handbook_title: str,
    exported_on: date | None = None,
) -> str:
    headings = parse_handbook_headings(markdown)
    by_anchor = {heading.anchor: heading for heading in headings}
    selected = list(dict.fromkeys(anchor for anchor in selected_anchors if anchor))
    if not selected:
        raise ValueError("Für den Handbuchauszug wurde kein Abschnitt ausgewählt.")
    unknown = [anchor for anchor in selected if anchor not in by_anchor]
    if unknown:
        raise ValueError(f"Unbekannte Handbuch-Sprungmarke: {unknown[0]}")

    selected_set = set(selected)
    full: set[str] = set()
    ancestors: set[str] = set()
    for heading in headings:
        current: HandbookHeading | None = heading
        while current is not None:
            if current.anchor in selected_set:
                full.add(heading.anchor)
                break
            current = by_anchor.get(current.parent_anchor or "")
    for anchor in selected:
        current = by_anchor.get(by_anchor[anchor].parent_anchor or "")
        while current is not None:
            ancestors.add(current.anchor)
            current = by_anchor.get(current.parent_anchor or "")

    title_anchor = headings[0].anchor if headings else ""
    toc_anchor = next((item.anchor for item in headings if item.title.strip().lower() == "inhaltsverzeichnis"), "")
    for excluded in (title_anchor, toc_anchor):
        full.discard(excluded)
        ancestors.discard(excluded)
    # Übergeordnete Abschnitte liefern die Gliederung. Ihren Text übernehmen wir nur, wenn sie ebenfalls zur Auswahl gehören.
    included = full | ancestors
    lines = markdown.splitlines()
    output = [
        f"# {handbook_title} - Auszug",
        "",
        f"Exportiert am: {_format_date_de(exported_on or date.today())}",
        "",
        f"Dieser Auszug enthält ausgewählte Abschnitte aus dem {handbook_title}. Die ursprüngliche Kapitelnummerierung wurde beibehalten.",
        "",
        "Ausgewählte Bereiche:",
        "",
        *(f"- {by_anchor[anchor].title}" for anchor in selected),
        "",
        "## Inhaltsverzeichnis",
        "",
    ]
    for heading in headings:
        if heading.anchor not in included:
            continue
        output.extend([f"{'#' * heading.level} {heading.title} {{#{heading.anchor}}}", ""])
        if heading.anchor in full:
            output.extend(lines[heading.line_index + 1 : heading.end_index])
    return _remove_omitted_links("\n".join(output).rstrip() + "\n", included)


def _atomic_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _apply_pdf_outlines(pdf_path: Path, outline_path: Path) -> None:
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as exc:
        raise RuntimeError("Für hierarchische PDF-Lesezeichen wird das Python-Paket pypdf benötigt.") from exc
    if not outline_path.exists():
        raise RuntimeError("Microsoft Word hat keine Überschriftenpositionen für die PDF-Lesezeichen geliefert.")
    raw = json.loads(outline_path.read_text(encoding="utf-8-sig"))
    entries = raw if isinstance(raw, list) else ([raw] if raw else [])
    reader = PdfReader(pdf_path)
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    parents: dict[int, object] = {}
    for entry in entries:
        level = max(1, int(entry.get("level", 1)))
        page_index = min(max(int(entry.get("page", 1)) - 1, 0), len(reader.pages) - 1)
        parent = next(
            (parents[parent_level] for parent_level in range(level - 1, 0, -1) if parent_level in parents),
            None,
        )
        item = writer.add_outline_item(str(entry.get("title", "Abschnitt")), page_index, parent=parent)
        parents[level] = item
        for deeper in [key for key in parents if key > level]:
            parents.pop(deeper, None)
    temporary = pdf_path.with_name(f".{pdf_path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("wb") as stream:
            writer.write(stream)
        os.replace(temporary, pdf_path)
    finally:
        temporary.unlink(missing_ok=True)


def build_handbook(
    source: Path,
    *,
    handbook_title: str,
    output_stem: str,
    output_dir: Path,
    export_format: str = "both",
    include_ids: list[str] | None = None,
    reference_docx: Path | None = None,
    cover: str = "",
) -> list[Path]:
    if export_format not in {"docx", "pdf", "both"}:
        raise ValueError(f"Unbekanntes Exportformat: {export_format}")
    pandoc = shutil.which("pandoc")
    if not pandoc:
        raise RuntimeError("Pandoc wurde nicht gefunden.")
    markdown = source.read_text(encoding="utf-8-sig")
    selected = include_ids or []
    prepared = (
        build_handbook_excerpt(markdown, selected, handbook_title=handbook_title)
        if selected
        else strip_manual_toc(markdown)
    )
    if cover:
        heading, _, body = prepared.partition("\n")
        prepared = f"{heading}\n\n{cover}\n\n{body}"
    prepared = _rewrite_local_image_paths(prepared, source)
    stem = output_stem
    if selected:
        suffix = selected[0] if len(selected) == 1 else "auswahl"
        safe = re.sub(r"[^A-Za-z0-9_-]+", "-", suffix).strip("-")[:80] or "auswahl"
        stem = f"{output_stem}_Auszug_{safe}"
    output_dir.mkdir(parents=True, exist_ok=True)
    docx_target = output_dir / f"{stem}.docx" if export_format in {"docx", "both"} else None
    pdf_target = output_dir / f"{stem}.pdf" if export_format in {"pdf", "both"} else None

    with tempfile.TemporaryDirectory(prefix="handbook_export_") as temp_name:
        temp = Path(temp_name)
        md_path = temp / "handbook.md"
        docx_path = temp / "handbook.docx"
        pdf_path = temp / "handbook.pdf"
        outline_path = temp / "outline.json"
        md_path.write_text(prepared, encoding="utf-8")
        command = [
            pandoc,
            str(md_path),
            "--from=gfm+attributes",
            "--resource-path",
            os.pathsep.join((str(source.parent), str(source.parent.parent))),
            "--output",
            str(docx_path),
        ]
        if reference_docx and reference_docx.exists():
            command.extend(("--reference-doc", str(reference_docx)))
        subprocess.run(command, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True, capture_output=True, text=True)

        finalizer = Path(__file__).with_name("finalize_word.ps1")
        powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        if not powershell:
            raise RuntimeError("Windows PowerShell wurde nicht gefunden.")
        finalize_command = [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(finalizer),
            "-DocxPath",
            str(docx_path),
            "-Title",
            handbook_title,
        ]
        if pdf_target is not None:
            finalize_command.extend(("-PdfPath", str(pdf_path), "-OutlinePath", str(outline_path)))
        result = subprocess.run(finalize_command, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), capture_output=True, text=True)
        if result.returncode:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(f"Microsoft Word konnte den Handbuchexport nicht abschließen.\n{detail}")
        if pdf_target is not None and not pdf_path.exists():
            raise RuntimeError("Microsoft Word meldete keinen Fehler, hat aber keine PDF-Datei erzeugt.")
        if pdf_target is not None:
            _apply_pdf_outlines(pdf_path, outline_path)

        outputs: list[Path] = []
        if docx_target is not None:
            _atomic_copy(docx_path, docx_target)
            outputs.append(docx_target)
        if pdf_target is not None:
            _atomic_copy(pdf_path, pdf_target)
            outputs.append(pdf_target)
        return outputs
