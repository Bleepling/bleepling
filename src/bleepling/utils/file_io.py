from __future__ import annotations

from contextlib import contextmanager
from shutil import copy2
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def staged_output(target: Path, *, allow_empty: bool = False, text_sidecar: bool = False):
    """Publish a completed file on the same volume in a single replace."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".bleepling-") as folder:
        pending = Path(folder) / target.name
        yield pending
        if not allow_empty and pending.stat().st_size == 0:
            raise OSError(f"Die erzeugte Datei ist leer: {target.name}")
        if not text_sidecar:
            pending.replace(target)
            return
        sidecar = target.with_suffix(".txt")
        prepared = pending.with_suffix(".txt")
        if not prepared.is_file() or not prepared.stat().st_size:
            raise OSError("Das Kapiteltranskript fehlt.")
        # Scheitert später der Austausch der Mediendatei, muss auch das Transkript wieder zum alten Stand passen.
        backup = Path(folder) / "vorheriges-transkript.bak"
        if sidecar.exists():
            copy2(sidecar, backup)
        prepared.replace(sidecar)
        try:
            pending.replace(target)
        except BaseException:
            if backup.exists():
                backup.replace(sidecar)
            else:
                sidecar.unlink()
            raise


def atomic_write_text(target: Path, text: str, *, encoding: str = "utf-8") -> None:
    with staged_output(target, allow_empty=True) as pending:
        pending.write_text(text, encoding=encoding)
