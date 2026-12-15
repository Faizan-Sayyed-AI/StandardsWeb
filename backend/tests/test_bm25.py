from app.core.bm25 import BM25Index, stem, tokenize

RECORDS = [
    {"key": "a131", "reference": "ASTM A131/A131M-26", "title": "Standard Specification for Structural Steel for Ships", "committee": "A01.02", "tags": ""},
    {"key": "a1001", "reference": "ASTM A1001/A1001M-26", "title": "Standard Specification for High-Strength Steel Castings in Heavy Sections", "committee": "A01.18", "tags": "castings foundry"},
    {"key": "f138", "reference": "ASTM F138-26", "title": "Standard Specification for Wrought 18Chromium-14Nickel-2.5Molybdenum Stainless Steel Bar and Wire for Surgical Implants", "committee": "F04.12", "tags": ""},
    {"key": "f139", "reference": "ASTM F139-26", "title": "Standard Specification for Wrought Stainless Steel Sheet and Strip for Surgical Implants", "committee": "F04.12", "tags": ""},
    {"key": "iso9001", "reference": "ISO 9001:2015", "title": "Quality management systems - Requirements", "committee": "ISO/TC 176/SC 2", "tags": "audit certification"},
    {"key": "iso14001", "reference": "ISO 14001:2015", "title": "Environmental management systems - Requirements with guidance for use", "committee": "ISO/TC 207/SC 1", "tags": ""},
]
IDX = BM25Index.build(RECORDS)


def keys(q):
    return [k for k, _ in IDX.search(q)]


def test_stemming_and_designation_tokens():
    assert stem("castings") == stem("casting") == "cast"
    assert stem("class") == "class"
    assert "a131" in tokenize("ASTM A131/A131M-26") and "a131m" in tokenize("A131M")
    assert tokenize("the quality of steel") == ["quality", "steel"]


def test_word_order_does_not_matter():
    # old behaviour: "casting steel" (not a substring) found nothing
    assert keys("casting steel")[0] == "a1001"
    assert keys("steel casting")[0] == "a1001"


def test_plural_and_prefix():
    assert keys("casting")[0] == "a1001"
    assert "a1001" in keys("cast")          # stem match
    assert keys("quali")[0] == "iso9001"    # prefix on the word being typed


def test_exact_designation_ranks_first():
    assert keys("F138-26")[0] == "f138"
    assert keys("ASTM A131")[0] == "a131"
    assert keys("a131m")[0] == "a131"       # metric twin
    assert keys("ISO 9001")[0] == "iso9001"


def test_reference_beats_body_text():
    # "steel" is in several titles; shorter, more specific record should not lose to noise
    ranked = keys("stainless steel surgical")
    assert set(ranked[:2]) == {"f138", "f139"}
    assert ranked[0] == "f139"              # shorter title scores higher (length norm)


def test_all_terms_required_when_possible():
    assert keys("surgical wire") == ["f138"]        # only f138 has both


def test_falls_back_to_any_term():
    ranked = keys("surgical quality")               # no doc has both
    assert set(ranked) >= {"f138", "f139", "iso9001"}


def test_tags_are_searched():
    assert keys("foundry") == ["a1001"]
    assert keys("audit")[0] == "iso9001"


def test_no_match_and_empty_query():
    assert keys("zzzzqqq") == []
    assert keys("the of") == []                      # only stopwords
    assert keys("") == []
    assert BM25Index.build([]).search("steel") == []


def test_committee_search():
    assert keys("F04.12") and set(keys("F04.12")[:2]) == {"f138", "f139"}


def test_deterministic_order():
    assert keys("steel") == keys("steel")
