"""
Parser for ASTM Standards Tracker alert emails (pure, no I/O).

Format (from a real alert):

    Newly Approved ASTM Standards
    A1001/A1001M-26 - Standard Specification for High-Strength Steel Castings in
    Heavy Sections
    Committee A01.18, ASTM BOS Volume 01.02.
    View on ASTM Compass | View on astm.org

Only the "Newly Approved" section is understood. Entries under any other heading
are reported in `unsupported_sections` and NOT returned, so an unrecognised
section (withdrawn, replaced, ...) can never be misfiled as a new standard.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser

SUPPORTED_SECTION = "approved"

# A100/A100M-26, B477-21(2026), D1234-20a, E1-19e1, joint ISO/ASTM52941-26 ...
# The look-behind stops a match starting in the middle of a longer token
# (ISO/ASTM52941-26 must not be read as "TM52941-26").
_DESIGNATION = (
    r"(?<![A-Za-z0-9/])"
    r"(?:ISO/ASTM\d{3,5}|[A-Z]{1,2}\d{1,5}(?:/[A-Z]{1,2}\d{1,5}M)?)"
    r"-\d{2}[a-z]?(?:\(\d{4}\))?(?:e\d+)?"
)

_ENTRY_RE = re.compile(
    rf"(?P<designation>{_DESIGNATION})\s+[-–—]\s+"
    r"(?P<title>.+?)\s+"
    r"Committee\s+(?P<committee>[A-Z0-9.]+),\s*ASTM\s+BOS\s+Volume\s+(?P<volume>\d+(?:\.\d+)*)",
)
_HEADING_RE = re.compile(r"((?:[A-Z][a-z]+ ){1,4}ASTM Standards)\b")


@dataclass
class AstmEntry:
    designation: str  # A1001/A1001M-26
    title: str
    committee: str  # A01.18
    bos_volume: str  # 01.02
    section: str  # "approved" or the raw heading text

    @property
    def is_joint(self) -> bool:
        return self.designation.startswith("ISO/ASTM")

    @property
    def iso_reference(self) -> str:
        if self.is_joint:  # ISO/ASTM52941-26 -> "ISO/ASTM 52941-26"
            return "ISO/ASTM " + self.designation.removeprefix("ISO/ASTM")
        return f"ASTM {self.designation}"

    @property
    def base_reference(self) -> str:
        """Family key without the year: A1001/A1001M -> A1001, ISO/ASTM52941-26 -> 52941."""
        return base_key(self.designation)

    @property
    def edition(self) -> str:
        return designation_year(self.designation)[1]


@dataclass
class WorkItem:
    wk_number: str  # WK101640
    kind: str  # "revision" | "new" | "other"
    target_designation: str  # A751-25 (revisions only, else "")
    title: str  # text after "Revision of <designation>"


@dataclass
class ParsedAlert:
    entries: list[AstmEntry] = field(default_factory=list)
    work_items: list[WorkItem] = field(default_factory=list)
    unsupported_sections: dict[str, int] = field(default_factory=dict)


def base_key(reference: str) -> str:
    """
    Family key shared by every edition of a standard, from a designation or a
    stored iso_reference. Metric twins collapse: E8/E8M-22, E8M-13 and E8-22 -> "E8".
    Works on the app's existing ASTM records, e.g. "ASTM D4092:2013" -> "D4092".
    """
    ref = reference.strip()
    for prefix in ("ISO/ASTM", "ASTM"):
        ref = ref.removeprefix(prefix).strip()
    m = re.match(r"^([A-Z]{0,2}\d{1,5})(?:/[A-Z]{1,2}\d{1,5}M)?(M?)", ref)
    return m.group(1) if m else ref


def designation_year(designation: str) -> tuple[tuple[int, int], str]:
    """
    Sort key and edition label. B477-21(2026) -> ((2021, 2026), "2026");
    A1001-26 -> ((2026, 0), "2026"). A reapproval year outranks the original year.
    """
    colon = re.search(r":(\d{4})\b", designation)  # existing records like "ASTM D4092:2013"
    if colon:
        return (int(colon.group(1)), 0), colon.group(1)
    m = re.search(r"-(\d{2})[a-z]?(?:\((\d{4})\))?", designation)
    if not m:
        return (0, 0), ""
    yy = int(m.group(1))
    year = 2000 + yy if yy <= 50 else 1900 + yy
    reapproved = int(m.group(2)) if m.group(2) else 0
    return (year, reapproved), str(reapproved or year)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        if tag in ("script", "style"):
            self._skip += 1
        else:
            self.parts.append(" ")

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        self.parts.append(" ")

    def handle_data(self, data):  # noqa: ANN001
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    p = _TextExtractor()
    p.feed(html)
    return "".join(p.parts)


_WORK_ITEM_RE = re.compile(
    r"\bWK(?P<num>\d{3,7})\s+[-\u2013\u2014]\s+(?P<text>.+?)"
    r"(?=\s+WK\d{3,7}\s+[-\u2013\u2014]\s+|\s+The ASTM Standards Tracker|\s*$)"
)
_REVISION_RE = re.compile(r"^Revision of\s+(?P<desig>\S+)\s+(?P<title>.+)$")


def parse_alert_text(text: str) -> ParsedAlert:
    # NFKC folds the PDF/HTML ligatures ("ﬁ" -> "fi"); then collapse all
    # whitespace so wrapped titles and single-line HTML parse identically.
    flat = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()

    headings = [(m.start(), m.group(1)) for m in _HEADING_RE.finditer(flat)]
    result = ParsedAlert()

    for m in _ENTRY_RE.finditer(flat):
        heading = ""
        for pos, name in headings:
            if pos < m.start():
                heading = name
        section = SUPPORTED_SECTION if "approved" in heading.lower() else (heading or "unknown")
        if section != SUPPORTED_SECTION:
            result.unsupported_sections[section] = result.unsupported_sections.get(section, 0) + 1
            continue
        result.entries.append(
            AstmEntry(
                designation=m.group("designation"),
                title=m.group("title").strip(),
                committee=m.group("committee"),
                bos_volume=m.group("volume"),
                section=section,
            )
        )

    for m in _WORK_ITEM_RE.finditer(flat):
        body = m.group("text").strip()
        rev = _REVISION_RE.match(body)
        if rev:
            item = WorkItem(f"WK{m.group('num')}", "revision", rev.group("desig"), rev.group("title"))
        else:
            kind = "new" if body.lower().startswith("new ") else "other"
            item = WorkItem(f"WK{m.group('num')}", kind, "", body)
        result.work_items.append(item)
    return result
