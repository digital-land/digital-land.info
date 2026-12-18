from pathlib import Path

TEMPLATE_PATH = (
    Path(__file__).resolve().parents[2] / "application" / "templates" / "fact.html"
)


def test_fact_template_has_no_dead_dlfrontend_script():
    """Fact pages must not call the removed DLFrontend.SubNavTabs global (#669)."""
    source = TEMPLATE_PATH.read_text(encoding="utf-8")
    assert "DLFrontend" not in source
    assert "SubNavTabs" not in source
    assert "block pageScripts" not in source
