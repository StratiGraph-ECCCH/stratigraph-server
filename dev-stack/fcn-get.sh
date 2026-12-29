#!/usr/bin/env bash
# fcn-get — il PRIMO comando di un nodo da campo: scarica il codice e installa.
#
#   curl -fsSL https://raw.githubusercontent.com/StratiGraph-ECCCH/stratigraph-server/main/dev-stack/fcn-get.sh | bash
#
# E.D., 31 ottobre 2026: «anche scaricare il codice è parte della procedura; si
# clona con un comando e l'install pensa lui a tutto». Questo script fa due
# cose e poi passa la mano:
#
#   1 · il codice: `stratigraph-server` in ~/stratigraph (o in $STRATIGRAPH_HOME),
#       clonato la prima volta, aggiornato le volte dopo (solo fast-forward: un
#       nodo con modifiche locali lo DICE invece di inventare una fusione);
#   2 · `fcn-install.sh --field`, che installa quello che manca al sistema,
#       controlla tutto e scarica le IMMAGINI dei servizi da GHCR: dal 1
#       novembre 2026 un nodo da campo va per la strada delle immagini
#       (`docker-compose.images.yml`), e i repository compagni non servono.
#       Con `--source` (passato qui, arriva all'installer) si torna alla
#       strada di sviluppo, che li clona.
#
# Rilanciarlo è il modo di aggiornare il nodo, a casa, con la rete.
# Poi, una volta sola: ./fcn-field-setup.sh — e da lì in avanti ./fcn-up.sh.
set -euo pipefail

REPO="${STRATIGRAPH_REPO:-https://github.com/StratiGraph-ECCCH/stratigraph-server.git}"
DOVE="${STRATIGRAPH_HOME:-$HOME/stratigraph}"
SERVER="$DOVE/stratigraph-server"

echo ""
echo "▶ StratiGraph · nodo da campo · il codice in $DOVE"

if ! command -v git >/dev/null 2>&1; then
  case "$(uname -s)" in
    Linux)
      echo "  ⇣ git non c'è: lo installo (sudo apt-get install git)…"
      sudo apt-get update -qq && sudo apt-get install -y -qq git ;;
    Darwin)
      echo "  ✖ git non c'è: su un Mac lo dà «xcode-select --install» (o Homebrew)," >&2
      echo "    poi rilancia questo comando." >&2
      exit 1 ;;
    *) echo "  ✖ git non c'è, e non so installarlo su questo sistema." >&2; exit 1 ;;
  esac
fi

mkdir -p "$DOVE"
if [ -d "$SERVER/.git" ]; then
  echo "  ↻ aggiorno stratigraph-server…"
  git -C "$SERVER" pull --ff-only --quiet || {
    echo "  ✖ stratigraph-server ha modifiche locali o si è allontanato da GitHub:" >&2
    echo "    non lo fondo io. Guarda con: git -C \"$SERVER\" status" >&2
    exit 1
  }
else
  echo "  ⇣ scarico stratigraph-server…"
  #: TRE TENTATIVI (29 dicembre 2026, misurato sul desktop di casa: il primo
  #: clone è caduto a metà con «unexpected disconnect», il secondo è andato).
  #: Un clone caduto lascia una cartella a metà che il tentativo dopo
  #: rifiuterebbe: la si toglie, ed è nostra — è appena stata creata qui.
  #: Una cartella che c'era GIÀ (senza .git) non è nostra: non si clona sopra
  #: e soprattutto non si cancella.
  if [ -e "$SERVER" ] && [ -n "$(ls -A "$SERVER" 2>/dev/null)" ]; then
    echo "  ✖ $SERVER c'è già e non è un clone: non ci scrivo sopra." >&2
    echo "    Spostala, o scegli un'altra cartella con STRATIGRAPH_HOME=…" >&2
    exit 1
  fi
  for tentativo in 1 2 3; do
    git clone --quiet "$REPO" "$SERVER" && break
    rm -rf "$SERVER"
    if [ "$tentativo" -eq 3 ]; then
      echo "  ✖ il clone non è riuscito tre volte: la rete regge? Rilancia questo comando." >&2
      exit 1
    fi
    pausa="${FCN_GET_PAUSA:-$((tentativo * 5))}"
    echo "  ↻ il clone si è interrotto (tentativo $tentativo di 3): riprovo fra $pausa s…" >&2
    sleep "$pausa"
  done
fi
echo "  ✔ $(git -C "$SERVER" log -1 --format='%h %s' | cut -c1-70)"

#: gli altri repository del nodo, se ci sono già (la strada di sviluppo):
#: aggiornati allo stesso modo. Sulla strada delle immagini non ci sono, e il
#: ciclo non fa niente; quelli che mancano li clona fcn-install solo con --source
#: StratiField sta in `stratigraph-stratifield`. Chi ha ancora la cartella (o
#: il collegamento) col nome vecchio la tiene: si aggiorna lo stesso e lo si
#: dice, così nessuno si ritrova due copie senza accorgersene (30 nov 2026).
for altro in stratigraph-stratifield stratigraph-chatbot stratigraph-catalog; do
  if [ -d "$DOVE/$altro/.git" ]; then
    git -C "$DOVE/$altro" pull --ff-only --quiet \
      && echo "  ✔ $altro aggiornato" \
      || echo "  ⚠ $altro non si aggiorna da solo (modifiche locali?): lo lascio com'è" >&2
    if [ "$altro" = "stratigraph-chatbot" ]; then
      echo "    ↪ è StratiField col nome vecchio: il compose cerca" >&2
      echo "      stratigraph-stratifield, oppure la cartella che dici in" >&2
      echo "      STRATIFIELD_DIR." >&2
    fi
  fi
done

cd "$SERVER/dev-stack"
#: `< /dev/tty`: quando questo script arriva da `curl … | bash`, il suo stdin è
#: la pipe; l'installazione può chiedere (la password di sudo, per esempio) e
#: deve chiederlo alla persona, non alla pipe
#: …e solo se un terminale c'è DAVVERO: `-r /dev/tty` è vero anche dentro una
#: sessione senza terminale (ssh senza -t, un servizio), dove poi aprirlo
#: fallisce. Misurato sul Pi il 31 ottobre 2026; la prova è aprirlo.
if (: < /dev/tty) 2>/dev/null; then
  exec ./fcn-install.sh --field "$@" < /dev/tty
fi
exec ./fcn-install.sh --field "$@"
