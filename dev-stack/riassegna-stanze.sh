#!/usr/bin/env bash
# Le stanze rimaste senza gestore, ridate a un'identità che esiste.
#
# PERCHÉ ESISTE. Il 25 dicembre 2026 le identità di prova della pila sono
# cambiate — l'utente `dev` da «Dev User» `0000-0002-1825-0097` a «Test editor A»
# `0000-0000-0000-001X`, e due altri realm users con lo stesso criterio: nessuna
# identità di prova deve puntare a una persona vera. Le stanze nate prima
# restano del vecchio ORCID, e su un nodo già avviato si vedono «di nessuno»:
# `GET /v1/rooms/{id}/sync-plan` risponde 403 «not a member» mentre
# `POST …/sync` passa, perché quell'utente è operatore.
#
# Niente è perduto: le stanze e i loro byte sono dove erano. Questo script fa in
# blocco il gesto che il nodo offre per una stanza alla volta
# (`PUT /v1/admin/rooms/{id}/owner`, il salvataggio di una stanza senza gestore),
# e lo fa dire prima di farlo.
#
#   ./dev-stack/riassegna-stanze.sh --to 0000-0002-5065-7970 --dry-run
#   ./dev-stack/riassegna-stanze.sh --to 0000-0002-5065-7970
#   ./dev-stack/riassegna-stanze.sh --to <iD> --from 0000-0002-1825-0097 --yes
#
# `--to`      a chi vanno (obbligatorio). Dev'essere una persona che il nodo
#             conosce: se non c'è, `PUT /v1/admin/people/<iD>` la crea.
# `--from`    solo le stanze di QUEL proprietario. Senza, tutte quelle il cui
#             proprietario non è fra le persone del nodo — che è la definizione
#             di «senza gestore» che usa il nodo stesso.
# `--dry-run` elenca e basta.
# `--yes`     niente domanda (per gli script; a mano meglio di no).
#
# Il token si prende da `token.sh`, come ogni altro script qui: nessuna password
# sulla riga di comando. Il nodo rifiuta con 409 una stanza che un gestore ce
# l'ha ancora, e quel rifiuto qui è una riga «saltata», non un errore: è il
# nodo che fa il suo mestiere.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NODE="${EM_NODE_URL:-http://localhost:8000}"
TO=""; FROM=""; DRY=0; YES=0

while [ $# -gt 0 ]; do
    case "$1" in
        --to)      TO="${2:-}"; shift 2 ;;
        --from)    FROM="${2:-}"; shift 2 ;;
        --dry-run) DRY=1; shift ;;
        --yes|-y)  YES=1; shift ;;
        -h|--help) sed -n '2,31p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "✖ argomento sconosciuto: $1 (--help)" >&2; exit 2 ;;
    esac
done
[ -n "$TO" ] || { echo "✖ serve --to <ORCID>: a chi vanno le stanze (--help)" >&2; exit 2; }

TOKEN="$("$HERE/token.sh")" || { echo "✖ niente token: la pila è accesa?" >&2; exit 1; }

stanze="$(curl -sS --max-time 30 -H "Authorization: Bearer $TOKEN" "$NODE/v1/admin/rooms")" \
    || { echo "✖ $NODE non risponde" >&2; exit 1; }
persone="$(curl -sS --max-time 30 -H "Authorization: Bearer $TOKEN" "$NODE/v1/admin/people")"

# bash 3.2 (quello di macOS) non ha `mapfile`: la lista passa da un file.
ELENCO="$(mktemp)"
trap 'rm -f "$ELENCO" /tmp/riassegna.out' EXIT
TO="$TO" FROM="$FROM" python3 - "$stanze" "$persone" > "$ELENCO" <<'PY'
import json, os, sys
stanze = json.loads(sys.argv[1]); persone = json.loads(sys.argv[2])
stanze = stanze if isinstance(stanze, list) else stanze.get("rooms", [])
persone = persone if isinstance(persone, list) else persone.get("people", [])
conosciuti = {str(p.get("orcid") or "") for p in persone}
voluto, a = os.environ.get("FROM", ""), os.environ["TO"]
for r in stanze:
    owner = str(r.get("owner") or "")
    if r.get("trashed_at") or owner == a:
        continue
    if (owner == voluto) if voluto else (owner not in conosciuti):
        print(f"{r.get('room_id')}\t{owner}\t{(r.get('title') or '')[:48]}")
PY

QUANTE="$(wc -l < "$ELENCO" | tr -d ' ')"
if [ "$QUANTE" -eq 0 ]; then
    echo "· nessuna stanza da riassegnare: tutte hanno un gestore che il nodo conosce."
    exit 0
fi

# IL NODO SI DIFENDE, e va detto prima. `PUT …/owner` è il salvataggio di una
# stanza SENZA gestore: se il vecchio proprietario è ancora fra le persone del
# nodo, il nodo risponde 409 e fa bene — non è un suo difetto, è la regola.
if [ -n "$FROM" ]; then
    if printf '%s' "$persone" | FROM="$FROM" python3 -c '
import json, sys, os
persone = json.load(sys.stdin)
persone = persone if isinstance(persone, list) else persone.get("people", [])
sys.exit(0 if os.environ["FROM"] in {str(p.get("orcid") or "") for p in persone} else 1)'; then
        cat >&2 <<AVVISO
· $FROM è ancora fra le persone di questo nodo, quindi quelle stanze un gestore
  ce l'hanno e il nodo rifiuterà il salvataggio con 409. Due strade:
    · toglierla dal nodo (DELETE /v1/admin/people/$FROM) e rilanciare questo script;
    · oppure, stanza per stanza e dal proprietario:
      PUT /v1/rooms/<stanza>/members/$TO  {"role": "owner"}
AVVISO
    fi
fi

echo "Stanze da passare a $TO — $QUANTE:"
awk -F'\t' '{printf "  %-34s ←  %s   %s\n", $1, $2, $3}' "$ELENCO"
[ "$DRY" -eq 1 ] && { echo; echo "· --dry-run: non ho scritto niente."; exit 0; }

if [ "$YES" -eq 0 ]; then
    printf '\nProcedo? [s/N] '
    read -r risposta
    case "$risposta" in s|S|si|SI|sì|y|Y) ;; *) echo "· lasciato com'era."; exit 0 ;; esac
fi

fatte=0; saltate=0; male=0
while IFS="$(printf '\t')" read -r stanza proprietario titolo; do
    [ -n "$stanza" ] || continue
    codice="$(curl -sS -o /tmp/riassegna.out -w '%{http_code}' --max-time 30 -X PUT \
        -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
        -d "{\"orcid\": \"$TO\"}" "$NODE/v1/admin/rooms/$stanza/owner")"
    case "$codice" in
        200|201) fatte=$((fatte+1)); echo "  ✓ $stanza" ;;
        409)     saltate=$((saltate+1)); echo "  · $stanza — ha ancora un gestore, saltata" ;;
        *)       male=$((male+1)); echo "  ✖ $stanza — $codice: $(head -c 160 /tmp/riassegna.out)" ;;
    esac
done < "$ELENCO"
echo "passate: $fatte · saltate: $saltate · rifiutate: $male"
[ "$male" -eq 0 ]
