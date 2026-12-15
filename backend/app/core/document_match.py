"""
Heuristics for spotting a document uploaded to the wrong standard.

Two signals, both deliberately conservative (they only refuse when fairly sure):
  - the filename names a different standard ("ISO 10555-3 ..." on ISO 13940);
  - the identical file is already attached to another standard.

A filename that names no standard at all ("report.pdf") is not judged.
"""

import re

# A body prefix, optional tag letters (TR, TS, EN, a series letter such as the D in
# ASTM D4169), then the standard's number. Case-sensitive so "is"/"to" never match.
_DESIGNATION = re.compile(
    r"\b(?:ISO|IEC|IEEE|ASTM|ANSI|ASME|BS|EN|IS|USP|AAPM|SCTE|DIN|JIS)\b"
    r"[\s_\-/.]*(?:[A-Z]{1,3}[\s_\-/.]*)?(\d{2,6})(?!\d)"
)
_NUMBER = re.compile(r"(?<!\d)\d{2,6}(?!\d)")


def filename_designation_number(filename: str) -> str | None:
    """The standard number a filename names (e.g. '10555' for 'ISO 10555-3 (2013).pdf'), or None."""
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    m = _DESIGNATION.search(stem.replace("−", "-").replace("–", "-"))
    return m.group(1) if m else None


def filename_matches_standard(filename: str, iso_reference: str) -> bool | None:
    """True/False if the filename names a standard that does/doesn't fit the reference; None if it names none."""
    named = filename_designation_number(filename)
    if named is None:
        return None
    return named in set(_NUMBER.findall(iso_reference))
