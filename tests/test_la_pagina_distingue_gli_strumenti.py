"""La pagina dell'operatore distingue gli errori degli strumenti da quelli
del nodo, con la versione dello strumento (MICRO-DTC9, punto 4)."""

from pathlib import Path

from app import main as main_module

PAGE = Path(main_module.__file__).parent / "node_admin"


def test_il_pannello_ha_il_filtro_e_la_versione_dello_strumento():
    js = (PAGE / "modules" / "problems.js").read_text(encoding="utf-8")
    assert 'const ORIGINS = ["", "node", "tools"]' in js
    assert 'name="origin"' in js
    assert "d.tool_version" in js and 'p.kind === "client"' in js


def test_le_parole_ci_sono_in_inglese_e_in_italiano():
    i18n = (PAGE / "i18n.js").read_text(encoding="utf-8")
    for key in ("problems.origin.tools", "problems.origin.node", "problems.tool",
                "problems.toolVersion", "problems.tools.on", "problems.tools.off",
                "problems.consentAt", "problems.sameAs"):
        assert i18n.count(f'"{key}"') == 2, key
