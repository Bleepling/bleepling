"""Shared outline, generated contents and section search for the local handbook."""

import re

from bleepling.handbook_export import parse_handbook_headings


def contents(markdown, keep_markers=False):
    headings = parse_handbook_headings(markdown)
    entries = [
        f"{'    ' * max(0, h.level - 2)}- [{h.title}](#{h.anchor})"
        for h in headings[1:]
        if h.title != "Inhaltsverzeichnis"
    ]
    block = "## Inhaltsverzeichnis\n\n" + "\n".join(entries) + "\n"
    if "<!-- APP_TOC_START -->" not in markdown:
        return re.sub(r"(?m)^## Inhaltsverzeichnis\n\s*(?=#)",lambda _:block+"\n",markdown,count=1)
    if keep_markers:
        block = "<!-- APP_TOC_START -->\n" + block + "<!-- APP_TOC_END -->"
    return re.sub(
        r"<!-- APP_TOC_START -->.*?<!-- APP_TOC_END -->",
        block,
        markdown,
        flags=re.S,
    )


def ranked_sections(markdown, query):
    terms = [a or b for a, b in re.findall(r'"([^"]+)"|(\S+)', query.casefold())]
    if not terms:
        return []
    lines = markdown.splitlines()
    headers = parse_handbook_headings(markdown)
    results = []
    for i, h in enumerate(headers):
        if h.title == "Inhaltsverzeichnis":
            continue
        end = headers[i + 1].line_index if i + 1 < len(headers) else len(lines)
        body = " ".join(line.strip() for line in lines[h.line_index + 1 : end] if not line.startswith("!["))
        haystack = (h.title + " " + body).casefold()
        places = [haystack.find(t) for t in terms]
        if min(places) < 0:
            continue
        # Zuerst zählen Treffer im Titel, danach die Nähe der Suchbegriffe und bei Gleichstand die Reihenfolge im Handbuch.
        rank = (-sum(t in h.title.casefold() for t in terms), max(places) - min(places), i)
        pos = max(0, body.casefold().find(terms[0]) - 24)
        results.append((rank, h.anchor, body[pos : pos + 100]))
    return [(anchor, snippet) for _, anchor, snippet in sorted(results)]
