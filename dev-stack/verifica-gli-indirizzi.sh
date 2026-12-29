#!/usr/bin/env bash
# verifica-gli-indirizzi — le due metà del nodo dicono lo stesso indirizzo?
#
#   ./verifica-gli-indirizzi.sh                      # su em.localhost:8443
#   ./verifica-gli-indirizzi.sh 192.168.1.214        # su un indirizzo vero
#   ./verifica-gli-indirizzi.sh https://fcn.local:8443
#
# PERCHÉ ESISTE (22 dicembre 2026). Il server e StratiField prendono l'issuer
# dalla stessa configurazione, e per una notte intera non l'hanno preso dalla
# stessa corsa: il server stava su `192.168.1.214`, StratiField era tornato a
# `em.localhost` dopo una ricostruzione fatta senza passare da `fcn-up.sh`. Dal
# telefono si vedeva «offline» e la firma apriva un nome che da lì non esiste —
# due sintomi che non nominano la causa.
#
# Un nodo con due issuer è un nodo che non lo dice da nessuna parte: ogni metà,
# guardata da sola, risponde di sì. Questa prova guarda tutte e due INSIEME, che
# è l'unico modo in cui la differenza esiste.
#
# Esce 0 se concordano, 1 se divergono, 2 se una delle due non risponde: tre
# esiti diversi perché chiedono tre cose diverse — niente da fare, rimettere
# d'accordo, o accendere.
set -u

GREZZO="${1:-em.localhost}"
case "$GREZZO" in
  http://*|https://*) BASE="${GREZZO%/}" ;;
  *:*)                BASE="https://${GREZZO%/}" ;;
  *)                  BASE="https://${GREZZO}:${HTTPS_PORT:-8443}" ;;
esac

#: SU WSL IL NOME NON SI RISOLVE DA QUI, ED È NORMALE (29 dicembre 2026,
#: misurato sul desktop di casa: `Desktop-Casa.local` muto da dentro WSL,
#: buono dal Mac). Il nome `.local` lo pubblica Windows via mDNS e WSL non lo
#: chiede a Windows. Questa prova confronta gli issuer, non misura la rete:
#: quindi su WSL, quando il nome non si risolve (curl 6), si chiede allo stesso
#: nodo per 127.0.0.1 col nome giusto (`--resolve`), e lo si dice.
. "$(dirname "$0")/platform.sh"
RISOLVI=()
HOST="${BASE#*://}"; HOST="${HOST%%/*}"
NOME="${HOST%:*}"; PORTA="${HOST##*:}"; [ "$PORTA" = "$HOST" ] && PORTA=443
if [ "$(sg_os)" = "wsl" ]; then
  curl -sk -o /dev/null --max-time 4 "${BASE}/em/v1/health" 2>/dev/null
  if [ "$?" = "6" ]; then
    RISOLVI=(--resolve "${NOME}:${PORTA}:127.0.0.1")
  fi
fi

leggi() {  # $1 = prefisso della faccia; stampa l'issuer, o niente
  curl -sk --max-time 10 ${RISOLVI[@]+"${RISOLVI[@]}"} "${BASE}/$1/v1/auth-config" 2>/dev/null \
    | python3 -c 'import sys,json
try: print((json.load(sys.stdin).get("issuer") or "").strip())
except Exception: pass' 2>/dev/null
}

echo "▶ gli indirizzi di ${BASE}"
if [ ${#RISOLVI[@]} -gt 0 ]; then
  echo "    (da dentro WSL \`${NOME}\` non si risolve, ed è normale: lo pubblica Windows."
  echo "     Ho chiesto allo stesso nodo per 127.0.0.1, col suo nome.)"
fi
EM="$(leggi em)"
CHAT="$(leggi chat)"

muti=""
[ -z "$EM" ] && muti="il server (/em)"
[ -z "$CHAT" ] && muti="${muti:+$muti e }StratiField (/chat)"
if [ -n "$muti" ]; then
  echo "  ~ ${muti}: nessuna risposta da ${BASE}."
  echo "    Non è un disaccordo: è una metà spenta, o un indirizzo che da qui non si raggiunge."
  exit 2
fi

echo "    server     (/em)    $EM"
echo "    StratiField(/chat)  $CHAT"
if [ "$EM" = "$CHAT" ]; then
  echo "  ✓ le due metà dichiarano lo stesso issuer"
  exit 0
fi

cat >&2 <<FINE
  ✖ LE DUE METÀ DEL NODO NON DICONO LO STESSO INDIRIZZO.

    Chi firma su una delle due riceve un token che l'altra rifiuta, e dal
    telefono si vede «offline» senza che niente nomini la causa.

    Succede quando un servizio è stato acceso da solo con un compose diretto
    PRIMA del 22 dicembre 2026, oppure quando «dev-stack/.fcn-indirizzo.env»
    non c'è e il servizio è ripartito dai valori di fabbrica.

    Il rimedio è rimetterli d'accordo da una parte sola:

        cd dev-stack && ./fcn-up.sh <lo stesso host di prima>

    che riscrive «.fcn-indirizzo.env» e da lì in poi vale anche per chi accende
    un servizio per conto suo.
FINE
exit 1
