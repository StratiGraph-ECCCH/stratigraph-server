"""Il cassetto di una stanza: la testa non si schiaccia, e le persone hanno un nome.

Due cose viste da E.D. il 18 dicembre 2026 guardando le proprie stanze.

**La prima è un guasto, e non è estetico.** Il cassetto è una colonna flex con
tre parti — testa, linguette, corpo — e nessuna diceva quanto valesse. In una
colonna flex questo significa che tutti si lasciano schiacciare: una stanza con
un lungo elenco di modifiche faceva crescere il corpo e sparire la fila delle
linguette (misurato su una copia della pagina: da 40 a 12 pixel, poi zero).
Sparendo le linguette non si arriva più a «Persone e ruoli»: **in una stanza
molto lavorata la condivisione diventava irraggiungibile**, e in una giovane no
— che è esattamente il modo in cui il guasto si nascondeva.

**La seconda è un campo che chiedeva la cosa sbagliata.** Per condividere una
stanza si poteva scrivere solo un ORCID; un nome digitato lì dentro finiva
interpretato come l'id di un gruppo, in silenzio. Il nodo i nomi li sa
(`GET /v1/people`), quindi ora li offre.
"""
import pathlib

ADMIN = pathlib.Path(__file__).resolve().parents[1] / "app" / "node_admin"


def _read(name):
    return (ADMIN / name).read_text(encoding="utf-8")


def test_la_testa_e_le_linguette_non_si_schiacciano():
    css = _read("kit.css")
    testa = [r for r in css.splitlines() if r.startswith(".k-dh {")][0]
    linguette = [r for r in css.splitlines() if r.startswith(".k-tabs {")][0]
    corpo = [r for r in css.splitlines() if r.startswith(".k-db {")][0]
    assert "flex: none" in testa, "la testa del cassetto si lascerebbe schiacciare"
    assert "flex: none" in linguette, "le linguette sparirebbero sotto un elenco lungo"
    # il corpo prende quello che resta E può scorrere: `min-height: 0` è la metà
    # che si dimentica, e senza cui un figlio flex cresce invece di scorrere
    assert "flex: 1" in corpo and "min-height: 0" in corpo
    assert "overflow: auto" in corpo


def test_la_ragione_sta_accanto_alla_regola():
    """Un `flex: none` senza la storia è una riga che qualcuno toglie."""
    css = _read("kit.css")
    assert "si lascia schiacciare" in css and "linguette" in css


def test_una_stanza_si_condivide_anche_per_nome():
    js = _read("modules/rooms.js")
    assert 'api.get("/people")' in js, "i nomi il nodo li sa già dire"
    assert "list=\"k-who\"" in js and "<datalist" in js
    assert "resolveWho" in js


def test_un_nome_ambiguo_si_chiede_invece_di_indovinare():
    js = _read("modules/rooms.js")
    assert "ambiguous" in js
    for lingua in ("rooms.people.ambiguous",):
        assert _read("i18n.js").count(f'"{lingua}"') == 2, "serve in tutte e due le lingue"


def test_il_campo_dice_che_cosa_accetta():
    i18n = _read("i18n.js")
    assert '"rooms.people.placeholder": "a name, an ORCID, or a group id"' in i18n
    assert '"rooms.people.placeholder": "un nome, un ORCID o l\'id di un gruppo"' in i18n


def test_le_porte_verso_gli_strumenti_sono_nel_cassetto():
    """Il contratto `stratigraph://open` esiste dal 4 settembre 2026, e dal 12
    novembre nessuna pagina lo chiedeva più: la pagina che disegnava le porte è
    caduta con `rooms_ui/` e il cassetto non le aveva riprese."""
    js = _read("modules/rooms.js")
    assert "/open`" in js and "tabOpen" in js
    assert '"open", t("rooms.tab.open")' in js
    # tre fatti diversi, detti diversi: si apre, si incolla, si va nel browser
    for door in ("door.scheme", "door.browser", "door.paste", "door.web"):
        assert door in js, door


def test_quello_che_non_si_apre_non_si_promette():
    """EMtools non registra lo schema: il suo link si copia e si incolla, e la
    frase lo dice invece di travestirlo da «apri»."""
    i18n = _read("i18n.js")
    assert '"rooms.open.copy": "Copia il collegamento"' in i18n
    assert "Open room from link" in i18n
    for chiave in ("rooms.tab.open", "rooms.open.desktop", "rooms.open.browser",
                   "rooms.open.page", "rooms.open.none", "rooms.open.copied"):
        assert i18n.count(f'"{chiave}"') == 2, chiave
