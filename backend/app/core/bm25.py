"""
BM25 ranking for the standards search (pure, no I/O).

Okapi BM25 over weighted fields (a "BM25F-lite": each field's term counts are
multiplied by a weight and summed before saturation, so a hit in the reference
or title outweighs one buried in a document summary).

Matching rules, chosen so typing feels right:
  * every query word must match (AND); if nothing matches all of them, fall
    back to documents matching any (OR), ranked below nothing — BM25 still
    orders them, so the best partial matches come first;
  * the LAST query word also matches by prefix ("casti" finds "casting"),
    because that is the word the user is still typing;
  * light stemming on both sides ("castings" == "casting");
  * standard designations are split into their parts and metric twins fold
    ("ASTM A131/A131M-26" is findable by "a131", "A131M" or "131").
"""

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field

K1 = 1.2
B = 0.75

# Field weights: how much one occurrence in that field counts.
FIELD_WEIGHTS = {
    "reference": 4.0,
    "title": 2.5,
    "committee": 2.0,
    "tags": 1.0,
}

# Bonus when the whole query appears verbatim in the reference, so typing an
# exact designation ("F138-26") floats that standard above fuzzy matches.
REFERENCE_PHRASE_BONUS = 3.0

_STOPWORDS = frozenset(
    "a an and are as at be by for from in is it of on or the to with".split()
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_METRIC_TWIN_RE = re.compile(r"^([a-z]{1,2}\d+)m$")  # a131m -> a131


def stem(word: str) -> str:
    """Conservative suffix stripping; must be idempotent enough to apply to both sides."""
    if len(word) <= 3 or word.isdigit():
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("sses"):
        return word[:-2]
    for suffix in ("ings", "ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            if suffix == "s" and word.endswith("ss"):
                return word
            return word[: -len(suffix)]
    return word


def tokenize(text: str, *, keep_stopwords: bool = False) -> list[str]:
    """Lowercase alphanumeric tokens, stemmed, with designation helpers added."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    out: list[str] = []
    for raw in _TOKEN_RE.findall(text):
        if not keep_stopwords and raw in _STOPWORDS:
            continue
        out.append(stem(raw))
        twin = _METRIC_TWIN_RE.match(raw)
        if twin:  # a131m also indexes as a131
            out.append(twin.group(1))
    return out


@dataclass
class _Doc:
    key: str
    length: float
    reference_norm: str


@dataclass
class BM25Index:
    docs: list[_Doc] = field(default_factory=list)
    # term -> {doc position -> weighted term frequency}
    postings: dict[str, dict[int, float]] = field(default_factory=lambda: defaultdict(dict))
    avg_len: float = 0.0

    @classmethod
    def build(cls, records: list[dict]) -> "BM25Index":
        """
        records: [{"key": str, "reference": str, "title": str, "committee": str, "tags": str}]
        Missing fields are treated as empty.
        """
        idx = cls()
        total_len = 0.0
        for pos, rec in enumerate(records):
            length = 0.0
            tf: dict[str, float] = defaultdict(float)
            for name, weight in FIELD_WEIGHTS.items():
                for tok in tokenize(rec.get(name) or ""):
                    tf[tok] += weight
                    length += weight
            for tok, w in tf.items():
                idx.postings[tok][pos] = w
            idx.docs.append(
                _Doc(
                    key=str(rec["key"]),
                    length=length,
                    reference_norm=" ".join(tokenize(rec.get("reference") or "", keep_stopwords=True)),
                )
            )
            total_len += length
        idx.avg_len = total_len / len(idx.docs) if idx.docs else 0.0
        return idx

    # ── querying ────────────────────────────────────────────────────────────
    def _term_postings(self, term: str, *, prefix: bool) -> dict[int, float]:
        exact = self.postings.get(term)
        if not prefix or len(term) < 2:
            return exact or {}
        merged: dict[int, float] = {}
        for vocab_term, posting in self.postings.items():
            if vocab_term == term or vocab_term.startswith(term):
                for pos, w in posting.items():
                    merged[pos] = merged.get(pos, 0.0) + w
        return merged

    def search(self, query: str) -> list[tuple[str, float]]:
        """Return [(key, score)] best first. Empty list when nothing matches."""
        terms = tokenize(query)
        if not terms or not self.docs:
            return []
        n = len(self.docs)
        per_term: list[dict[int, float]] = []
        for i, term in enumerate(terms):
            posting = self._term_postings(term, prefix=(i == len(terms) - 1))
            if posting:
                per_term.append(posting)
        if not per_term:
            return []

        scores: dict[int, float] = defaultdict(float)
        matched_terms: dict[int, int] = defaultdict(int)
        for posting in per_term:
            df = len(posting)
            idf = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
            for pos, tf in posting.items():
                norm = 1.0 - B + B * (self.docs[pos].length / (self.avg_len or 1.0))
                scores[pos] += idf * (tf * (K1 + 1.0)) / (tf + K1 * norm)
                matched_terms[pos] += 1

        # AND first; if no document has every term, keep the partial matches.
        all_terms = len(terms)
        full = [p for p, c in matched_terms.items() if c >= all_terms and len(per_term) == all_terms]
        candidates = full or list(scores)

        phrase = " ".join(tokenize(query, keep_stopwords=True))
        results = []
        for pos in candidates:
            score = scores[pos]
            if phrase and phrase in self.docs[pos].reference_norm:
                score += REFERENCE_PHRASE_BONUS
            results.append((self.docs[pos].key, score))
        results.sort(key=lambda r: (-r[1], r[0]))
        return results
