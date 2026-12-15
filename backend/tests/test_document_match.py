"""Tests for the wrong-standard upload guard (app.core.document_match)."""

from app.core.document_match import filename_designation_number, filename_matches_standard


def test_designation_number_from_common_filenames():
    assert filename_designation_number("ISO 10555-3 (2013) - Central venous catheters.pdf") == "10555"
    assert filename_designation_number("ASTM-D4169-14 - Shipping Containers.pdf") == "4169"
    assert filename_designation_number("ASTM  F1800 − 12.pdf") == "1800"
    assert filename_designation_number("IEC TR 80002-1 (2009) - Guidance.pdf") == "80002"
    assert filename_designation_number("ISO TS 37137-1 (2021) - Absorbable.pdf") == "37137"
    assert filename_designation_number("BS EN 13868 (2002) - Catheter Kink.pdf") == "13868"
    assert filename_designation_number("IEC 60320 - 1 IS (2001) Appliance couplers.pdf") == "60320"


def test_filenames_naming_no_standard_are_not_judged():
    for name in ["description.pdf", "Marketng - questions.pdf", "F3141-15.pdf", "notes 2024.docx"]:
        assert filename_matches_standard(name, "ISO 20737") is None, name


def test_matching_standard_passes():
    assert filename_matches_standard("ISO 10555-3 (2013) - Central venous catheters.pdf", "ISO 10555-3:2013") is True
    assert filename_matches_standard("ASTM D4169-22 - Shipping Containers and Systems.pdf", "ASTM D4169-22") is True
    assert filename_matches_standard("BS ISO 22679 (2021) - Cardiovascular occluders.pdf", "BS ISO 22679:2021") is True
    assert filename_matches_standard("IS 1293 (2005) - Plugs and Socket Outlets.pdf", "IS 1293:2005") is True
    assert filename_matches_standard("Graphical Symbols for Use on Equipment (ISO 7000).pdf", "ISO 7000") is True
    assert filename_matches_standard("ISO 14243-1-2009.pdf", "ISO 14243-1:2009") is True


def test_other_standards_file_is_flagged():
    cases = [
        ("ISO 10555-3 (2013) - Central venous catheters.pdf", "ISO 13940:2026"),
        ("ISO 14708-5 (2010) - Circulatory support devices.pdf", "ISO 17245:2015"),
        ("ISO 80369-20 - Общие методы испытаний.pdf", "ISO 6892-2:2018"),
        ("ASTM-D4169-14 - Shipping Containers.pdf", "ISO 81001-1:2021"),
        ("ASTM-D4169-14 - Shipping Containers.pdf", "ISO/IEEE 11073-10101:2020/AMD 1:2026"),
    ]
    for filename, ref in cases:
        assert filename_matches_standard(filename, ref) is False, (filename, ref)


def test_year_is_not_mistaken_for_the_standard_number():
    # The file names ISO 14971; the standard being uploaded to is ISO 24971:2020.
    assert filename_matches_standard("ISO 14971 (2019) - Risk management.pdf", "ISO 24971:2020") is False
    # A different edition of the same standard is fine.
    assert filename_matches_standard("ISO 10993-1 (2025) Biological evaluation.pdf", "ISO 10993-1:2018") is True
