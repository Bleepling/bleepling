"""Local dictionary lookup for the transcript. No transcript text leaves the computer."""
import os
from functools import lru_cache
from itertools import islice
from pathlib import Path


@lru_cache(maxsize=2)
def dictionary(language):
    from spylls.hunspell import Dictionary

    if language == "Englisch":
        return Dictionary.from_files("en_US")
    for root in (Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "LibreOffice/share/extensions/dict-de",
                 Path("/usr/share/hunspell")):
        for name in ("de_DE_frami", "de_DE"):
            base = root / name
            if base.with_suffix(".aff").is_file() and base.with_suffix(".dic").is_file():
                return Dictionary.from_files(str(base))
    raise ValueError("Für Deutsch wird das deutsche LibreOffice- oder Hunspell-Wörterbuch benötigt.")

@lru_cache(maxsize=32768)
def recognized(language, word):
    if word in {"Dr.", "Prof."} or (language == "Deutsch" and word in {"Doktor", "Professor"}):
        return True
    return dictionary(language).lookup(word)


@lru_cache(maxsize=512)
def suggestions(language, word):
    if recognized(language, word):
        return ()
    return tuple(islice(dictionary(language).suggest(word), 5))
