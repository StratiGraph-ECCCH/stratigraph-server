#!/usr/bin/env bash
# fcn-up — accendi il nodo StratiGraph su questo computer: Caddy con https, il
# realm Keycloak, il server delle stanze, StratiField, il catalogo, le immagini.
#
# USO
#   ./fcn-up.sh [HOST] [--offline] [--demo] [--local-s3d] [--studio | --no-studio]
#               [--images | --source]
#
#   HOST           l'indirizzo con cui gli ALTRI dispositivi raggiungono il nodo.
#                  Vale per QUESTA corsa: senza, l'host è em.localhost. Solo un nodo
#                  da campo ha un nome che dura (FCN_HOST, scritto da fcn-field-setup.sh)
#                  Un nome .local (mDNS: Bonjour su macOS, avahi su Linux) o un indirizzo
#   --offline      niente build e niente EMStudio dev: riparte in 2-3 minuti, senza rete
#   --demo         popola studi, stanze e immagini dimostrative (si può ripetere)
#   --local-s3d    s3Dgraphy dal checkout locale (lo modifichi e lo provi subito)
#   --studio       pretende il dev server di EMStudio su /em/studio/
#   --no-studio    lo salta
#   --images       la STRADA DELLE IMMAGINI: i servizi dalle immagini pubblicate
#                  su GHCR (docker-compose.images.yml), niente build e niente
#                  repository compagni; `pull` prima di accendere
#   --source       la strada di sviluppo: build dai repository affiancati
#                  Senza nessuno dei due decide EM_NODE_ROAD in .env.dev, e senza
#                  quello il tipo di nodo: un nodo da campo va per immagini
#
# ESEMPI
#   ./fcn-up.sh                       # solo questo computer: https://em.localhost:8443
#   ./fcn-up.sh 192.168.1.214         # anche il telefono e gli altri della stessa Wi-Fi,
#                                     #   all'indirizzo numerico (vale se il router non
#                                     #   fa passare i nomi .local, come a casa il 31 ott)
#   ./fcn-up.sh mio-mac.local         # …oppure al nome .local, dove il router lo permette
#   ./fcn-up.sh --offline             # riaccendere senza rete (il nodo da campo: col suo nome)
#   ./fcn-up.sh --demo                # la prima volta, per avere qualcosa da guardare
#
# DOPO L'AVVIO
#   https://HOST:8443/em/            la vetrina: che cos'è il nodo e che cosa ci gira
#   https://HOST:8443/em/home/       la casa: le tue stanze (e, se sei operatore, il nodo)
#   https://HOST:8443/em/tools/      gli strumenti da installare
#   https://HOST:8443/chat/          StratiField
#   docker ps                        che cosa è acceso
#   ./fcn-down.sh                    spegne (i dati restano)
#
# ATTENZIONE · LE SESSIONI NON SOPRAVVIVONO AL RIAVVIO (stack di sviluppo)
#   Keycloak qui tiene le sessioni dentro il container: dopo ogni fcn-up chi era
#   dentro (EMStudio, StratiField, il browser) deve rifare l'accesso. EMStudio lo
#   mostra come «connection lost»: nel pannello del nodo, «Sign in as another user».
#   Il nodo da campo (--campo, fcn-field-setup.sh) tiene Keycloak su un volume e
#   le sessioni restano.
#
# EMSTUDIO DEV: /em/studio/ e /em/read/ sono il dev server Vite di EMStudio, che
# gira SULL'HOST (porta 5173); lo accende questo script se ../../EMStudio/frontend/
# node_modules c'è, e lo spegne ./fcn-down.sh.
#
# DATI: studi, stanze, bucket, realm e CA di Caddy stanno su volumi e restano fra
# un riavvio e l'altro. Solo ./fcn-down.sh --wipe li cancella.
#
# Il manuale: docs/DEPLOYMENT.md, «On your computer — the development node».
if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  awk 'NR==1{next} /^#/{sub(/^# ?/,"");print;next} /^[[:space:]]*$/{next} {exit}' "$0"; exit 0
fi
set -euo pipefail
cd "$(dirname "$0")"                     # stratigraph-server/dev-stack

# CHE MACCHINA È QUESTA. `platform.sh` non assume: chiede.
. ./platform.sh

HTTPS_PORT="${HTTPS_PORT:-8443}"
DEV_REALM="${DEV_REALM:-em-dev}"

# ── argomenti: hostname PRIMARIO opzionale + --local-s3d ─────────────────────
LOCAL_S3D="no"; DEMO="no"; ARG_HOST=""; STUDIO="auto"; BUILD="--build"
OFFLINE="no"; ROAD_ARG=""
for a in "$@"; do
  case "$a" in
    --local-s3d) LOCAL_S3D="yes" ;;
    --demo)      DEMO="yes" ;;
    --studio)    STUDIO="yes" ;;
    --no-studio) STUDIO="no" ;;
    #: --offline (31 ott 2026): l'avvio di un nodo che può non avere rete —
    #: quello che fa da sé all'accensione (`fcn-autostart.sh`). Niente build:
    #: anche con tutto in cache, una build chiede al registro i metadati delle
    #: immagini di base, e senza rete si ferma. Le immagini le ha già fatte il
    #: primo `fcn-up.sh`, a casa. E niente dev server di EMStudio.
    --offline)   BUILD=""; STUDIO="no"; OFFLINE="yes" ;;
    --images)    ROAD_ARG="images" ;;
    --source)    ROAD_ARG="source" ;;
    -*) echo "flag sconosciuto: $a (usa --local-s3d | --demo | --studio | --no-studio | --offline | --images | --source)"; exit 2 ;;
    *) ARG_HOST="$a" ;;
  esac
done

# ── 0 · `.env.dev` NON PUÒ CONTRADDIRE LA CORSA (9 novembre 2026) ─────────────
#
# Misurato il 9 novembre sul `.env.dev` di E.D.: in coda c'erano quattro righe
# scritte a mano il 31 ottobre per un telefono in rete locale, fra cui
#
#     REALM_FILE=./keycloak/realm-em-dev.192.168.1.214.json
#
# e con l'host di default nessuno esportava `REALM_FILE`: compose vedeva quella
# riga, Keycloak importava il realm di un'altra macchina, tutte le porte
# rispondevano 200 e il login moriva su `redirect_uri`. La mano più vecchia
# parlava perché lo script taceva.
#
# Le variabili che QUESTO script esporta le decide la corsa, a ogni corsa. Una
# loro assegnazione in `.env.dev` o è inerte (l'ambiente di shell batte
# `--env-file`) o, appena un ramo dimentica un export, è il valore di un'altra
# volta. Quindi ci si ferma e si dice quale riga togliere.
#
# ECCEZIONE, misurata e non supposta: `.env.dev.example` stesso porta tre di
# queste (`EM_DEV_DOMAIN`, `EM_PUBLIC_BASE`, `EM_IIIF_PUBLIC`) come default per
# chi accende il compose a mano, e ogni `.env.dev` nasce da lì. Rifiutarle
# fermerebbe ogni clone al primo avvio. Si tollerano SOLO le chiavi che il
# modello committato dichiara — lette dal modello, non ricopiate qui — e
# restano inerti perché qui sotto vengono esportate sempre.
FCN_EXPORTS="EM_SITE EM_DEFAULT_SNI EM_DEV_DOMAIN EM_IIIF_PUBLIC OIDC_ISSUER OIDC_PUBLIC_ORIGIN EM_PUBLIC_BASE REALM_FILE EM_EMSTUDIO_INTERNAL"
if [ -f .env.dev ]; then
  contraddizioni=""
  for v in $FCN_EXPORTS; do
    if [ -f .env.dev.example ] && grep -qE "^[[:space:]]*(export[[:space:]]+)?${v}=" .env.dev.example; then
      continue
    fi
    righe="$(grep -nE "^[[:space:]]*(export[[:space:]]+)?${v}=" .env.dev | cut -d: -f1 | tr '\n' ' ' || true)"
    [ -n "$righe" ] && contraddizioni="${contraddizioni}     ${v}  →  .env.dev riga ${righe}
"
  done
  if [ -n "$contraddizioni" ]; then
    echo "✖ $(pwd)/.env.dev assegna variabili che questo script decide a ogni corsa:" >&2
    printf '%s' "$contraddizioni" >&2
    echo >&2
    echo "  Togli quelle righe. Il loro valore lo calcola fcn-up.sh dall'host" >&2
    echo "  (./fcn-up.sh HOST); scritto qui è il valore di un'altra volta, e quando un" >&2
    echo "  ramo non lo esporta è quello che compose vede. Non accendo niente." >&2
    exit 1
  fi
fi

# ── 1 · Docker che risponde ──────────────────────────────────────────────────
#
# Era `colima status` SEMPRE, e Colima è di macOS: su Linux il demone è di
# sistema, su Windows non esiste. La domanda vera non è «che sistema è questo»
# ma **«docker risponde?»** — e colima è il rimedio su macOS quando la risposta
# è no, non un passo prima di averla chiesta.
sg_ensure_docker || exit 1

# ── 2 · host primario (browser) + gli indirizzi che Caddy serve ──────────────
#: UNA CORSA NON LASCIA TRACCE SULLA SUCCESSIVA (9 novembre 2026). Il 31
#: ottobre un host dato a mano veniva scritto in coda a `.env.dev` (FCN_HOST) e
#: riletto alla corsa dopo: la regola era provata nella direzione in cui l'host
#: c'è, e nella direzione in cui non c'è lasciava parlare l'ultima mano. Adesso
#: `PRIMARY` è l'argomento, oppure em.localhost.
#:
#: L'ECCEZIONE È IL NODO DA CAMPO, che si dichiara tale: un Raspberry che si
#: riaccende da solo (`fcn-autostart.sh` → `./fcn-up.sh --offline`) deve sapere
#: come si chiama. Il suo nome lo scrive `fcn-field-setup.sh` (field_setup.py),
#: nello stesso blocco in cui scrive `EM_NODE_KIND=field`, il gestore e
#: `EM_NODE_NAME`: è lì che il nodo da campo tiene la sua identità, e da lì
#: lo si legge — SOLO se il nodo è da campo. Questo script non scrive mai `.env.dev`.
env_dev_val() { [ -f .env.dev ] && grep -E "^$1=" .env.dev | tail -1 | cut -d= -f2- || true; }
FIELD="no"
[ "${EM_NODE_KIND:-$(env_dev_val EM_NODE_KIND)}" = "field" ] && FIELD="yes"
FIELD_HOST=""
if [ "$FIELD" = "yes" ]; then
  FIELD_HOST="$(env_dev_val FCN_HOST)"
elif [ -n "$(env_dev_val FCN_HOST)" ]; then
  echo "· .env.dev riga $(grep -nE '^FCN_HOST=' .env.dev | tail -1 | cut -d: -f1): FCN_HOST è il nome di un nodo da campo, e questo non lo è — la ignoro (puoi toglierla)."
fi
PRIMARY="${ARG_HOST:-${FIELD_HOST:-em.localhost}}"   # dove punta il browser (URL pubblici)
#: IN MINUSCOLO (31 ottobre 2026): il browser scrive l'host in minuscolo
#: («macbook-pro-di-emanuel.local») e Keycloak confronta le redirect URI come
#: stringhe, quindi un realm reso per «MacBook-Pro-di-Emanuel.local» — il nome
#: che `scutil` restituisce — rispondeva «Invalid parameter: redirect_uri» al
#: primo telefono. Un nome host non distingue maiuscole: lo si scrive una volta.
PRIMARY="$(printf '%s' "$PRIMARY" | tr '[:upper:]' '[:lower:]')"
# Il nome con cui l'altro computer può raggiungere questo (mai un IP: la CA
# interna di Caddy non fa certificati per un IP nudo). `scutil` su macOS,
# `hostname -s` altrove — la differenza sta in `platform.sh`, non qui.
BONJOUR="$(sg_local_hostname)"; [ -n "$BONJOUR" ] && BONJOUR="${BONJOUR}.local"
# Caddy serve em.localhost SEMPRE, + il primario e il nome mDNS se diversi (hostname, mai IP)
addrs="https://em.localhost"
[ "$PRIMARY" != "em.localhost" ] && addrs="$addrs, https://$PRIMARY"
[ -n "$BONJOUR" ] && [ "$BONJOUR" != "em.localhost" ] && [ "$BONJOUR" != "$PRIMARY" ] && addrs="$addrs, https://$BONJOUR"
export EM_SITE="$addrs"
# il certificato da dare a chi bussa senza un nome (un indirizzo numerico)
export EM_DEFAULT_SNI="$PRIMARY"
export EM_DEV_DOMAIN="$PRIMARY"

# ── 3 · gli URL PUBBLICI puntano all'host primario ───────────────────────────
# `/iiif/3` E NON `/iiif`: misurato l'8 settembre 2026, `/iiif` dà 404 e
# `/iiif/3` dà 200 — è l'Image API 3 di Cantaloupe, e `app/main.py:1863` scrive
# la forma attesa (`https://host/iiif/3`). Questo export era MORTO perché il
# compose cablava la riga, quindi il percorso sbagliato non si era mai visto:
# leggere la variabile senza correggere qui avrebbe rotto IIIF.
export EM_IIIF_PUBLIC="https://${PRIMARY}:${HTTPS_PORT}/iiif/3"
# ── §3 · QUESTO EXPORT È STATO TOLTO, e la sua assenza è la correzione ──────
#
# Era:  export EM_CATALOG_EMSTUDIO_URL="https://${PRIMARY}:${HTTPS_PORT}"
#
# cioè un'ORIGINE NUDA, senza percorso. Il catalogo la consuma come base di
# EMStudio (`stratigraph-catalog/app/deeplink.py:120-124`):
#
#     web = _base("EM_CATALOG_EMSTUDIO_URL")
#     "web": f"{web}/?study={quoted}&emjson=…"
#
# quindi il link diventava `https://<host>:8443/?study=…`, la HOME del nodo.
# Misurato dal vivo l'8 settembre, chiedendolo al catalogo che gira:
#
#     web = https://em.localhost:8443/?study=studio-x&emjson=…   → 302
#     https://em.localhost:8443/em/studio/?study=studio-x        → 200
#
# E NON serviva un host primario per rompersi: `PRIMARY` vale `em.localhost`
# quando non si passa niente, l'ambiente di shell batte `--env-file`, quindi
# questo export vinceva SEMPRE sul default `/em/studio` del compose. Il rinomino
# non peggiorava questa variabile: era già rotta in entrambe le direzioni.
#
# La correzione è togliere l'export, non aggiustarlo: è un indirizzo sullo stesso
# nodo, quindi sta in categoria 1 e il default relativo del compose lo segue da
# sé. Un export assoluto era esattamente lo sbaglio che la regola nomina.
# (Nessuna riga cambiata in stratigraph-catalog.)
# ⚠ VERIFICA: l'issuer OIDC dipende da come Caddy espone Keycloak nel Caddyfile.dev
export OIDC_ISSUER="https://${PRIMARY}:${HTTPS_PORT}/auth/realms/${DEV_REALM}"
# …and the origin Keycloak stamps into every token, so `iss` is ONE string
# whichever door it came through (the proxy, or the direct port).
export OIDC_PUBLIC_ORIGIN="https://${PRIMARY}:${HTTPS_PORT}"
# What a HANDOFF link names (`stratigraph://open?server=…`): the same host the
# browser is on, not a hardcoded em.localhost.
export EM_PUBLIC_BASE="https://${PRIMARY}:${HTTPS_PORT}/em"

# ── 3-ter · L'INDIRIZZO RESTA, ANCHE QUANDO QUESTA CORSA È FINITA ────────────
#
# Misurato il 22 dicembre 2026. Alle 22:00 la pila era accesa con
# `./fcn-up.sh 192.168.1.214`; alle 23:33 un `docker compose up -d --build` del
# solo StratiField, lanciato senza passare di qui, ha riportato quel contenitore
# a `em.localhost` mentre il server restava sull'indirizzo vero. Dal telefono:
# «offline», e la firma che apre Safari su un nome che da lì non esiste. Le due
# metà del nodo si contraddicevano, e nessuna delle due lo diceva.
#
# La causa non era il comando sbagliato: era che **l'indirizzo viveva solo nelle
# variabili esportate da una corsa**, e una corsa non è un posto dove le cose
# restano. Un export vale per i processi che quella corsa genera, e per nessun
# altro; chiunque accenda un servizio dopo, comunque lo accenda, parte dai
# valori di fabbrica senza che niente glielo dica.
#
# Da qui la regola: ciò che una corsa DECIDE, e che i contenitori devono
# continuare a leggere, lo scrive in un file che i servizi dichiarano nel
# compose. Non `.env.dev`, che è di chi sviluppa e che questo script non tocca
# (§0): un file generato, rifatto a ogni corsa, che nessuno modifica a mano e
# che perciò non può contraddire nessuno.
#
# Le manopole di `.env.dev` restano manopole: se qualcuno le ha scritte, questa
# è la mano che le rispetta.
INDIRIZZO_FILE=".fcn-indirizzo.env"
_sf_server="$(env_dev_val EM_STRATIFIELD_SERVER_URL)"
_sf_rooms="$(env_dev_val EM_STRATIFIELD_ROOM_SERVERS)"
_twin_url="$(sg_twinning_url "${EM_NODE_KIND:-$(env_dev_val EM_NODE_KIND)}" "$EM_PUBLIC_BASE" "${EM_TWINNING_URL:-$(env_dev_val EM_TWINNING_URL)}")"
{
  echo "# SCRITTO DA fcn-up.sh — non modificarlo a mano, la prossima corsa lo rifà."
  echo "# L'indirizzo con cui questo nodo è acceso: $(date '+%Y-%m-%d %H:%M:%S%z')"
  echo "OIDC_ISSUER=${OIDC_ISSUER}"
  echo "EM_PUBLIC_BASE=${EM_PUBLIC_BASE}"
  echo "EM_ROOM_SERVERS=${_sf_rooms:-${EM_PUBLIC_BASE}=http://stratigraph-server:8000}"
  echo "EM_SERVER_URL=${_sf_server:-http://stratigraph-server:8000}"
  # il biglietto di gemellaggio dice al campo questo indirizzo (solo per un
  # nodo istituzionale; uno già detto in .env.dev o nell'ambiente si rispetta)
  [ -n "$_twin_url" ] && echo "EM_TWINNING_URL=${_twin_url}"
} > "$INDIRIZZO_FILE"
echo "· indirizzo scritto in dev-stack/${INDIRIZZO_FILE}: lo leggono server, StratiField e catalogo"
echo "  anche quando li accende qualcun altro con un compose diretto."
[ -n "$_twin_url" ] && echo "· indirizzo del gemellaggio (EM_TWINNING_URL): ${_twin_url} — è quello che il biglietto dà al campo"

# ── 4 · su (con l'override s3Dgraphy-locale se richiesto) ─────────────────────
# ── 3-bis · IL REALM IMPARA IL NOME (prima di `up`, perché è un import) ──────
#
# Misurato sul Pi il 7 settembre 2026: `./fcn-up.sh fcn.local` fa emettere a
# Caddy un certificato per quel nome, la pagina ARRIVA da un'altra macchina —
# TLS a posto, CA fidata, Keycloak che risponde — e poi il login muore con
#
#     We are sorry…   Invalid parameter: redirect_uri
#
# perché le 28 redirect URI del client `em-console` sono cablate su
# `em.localhost:8443` e su `localhost`. L'argomento «host primario» era
# applicato a METÀ: Caddy lo imparava, il realm no. E `--help` lo offre dicendo
# «per l'altro computer», cioè promette esattamente la cosa che non funziona.
#
# `render_realm.py` RISPECCHIA le URI dell'autorità canonica per il nome nuovo:
# i percorsi restano quelli già dichiarati, cambia solo l'host, e un jolly nella
# parte host è rifiutato — sarebbe un open redirect.
#
# Il file reso è ignorato da git e il compose lo monta via `${REALM_FILE}`, il
# cui default è il file committato: senza argomenti, `up` monta esattamente
# quello di prima.
# ── 3-bis · IL NODO DA CAMPO (31 ottobre 2026) ───────────────────────────────
#
# `.env.dev` lo dice con `EM_NODE_KIND=field` (lo scrive `./fcn-field-setup.sh`).
# Allora tre cose cambiano, e solo quelle: il realm nasce SENZA account
# dimostrativi e con il segreto di em-server di questo nodo
# (`render_realm.py --campo`); Keycloak tiene i suoi dati su un volume e la
# lista degli accreditati è quella del nodo (`docker-compose.field.yml`);
# dopo l'avvio il gestore riceve il suo account (`accredit.sh`).
# (`FIELD` si decide più su, al §2: serve già per sapere come si chiama il nodo.)
# ── 3-ter · QUALE STRADA (1 novembre 2026) ───────────────────────────────────
#
# `source`: build dai repository affiancati, codice montato — il dev-stack.
# `images`: i servizi dalle immagini pubblicate, `docker-compose.images.yml`
# sopra il compose di base. Chi decide: il flag, poi `EM_NODE_ROAD`, poi il tipo
# di nodo (`sg_node_road` in platform.sh). Sulla strada delle immagini non c'è
# niente da costruire, nessun checkout di s3Dgraphy da montare e, di regola,
# nessun EMStudio accanto.
ROAD="$(sg_node_road "$ROAD_ARG")" || exit 1
if [ "$ROAD" = "images" ]; then
  BUILD=""
  if [ "$LOCAL_S3D" = "yes" ]; then
    echo "✖ --local-s3d monta il checkout di s3Dgraphy, e la strada delle immagini" >&2
    echo "  non monta codice: s3Dgraphy è quello dentro le immagini. Per provare un" >&2
    echo "  s3Dgraphy locale:  ./fcn-up.sh --source --local-s3d" >&2
    exit 1
  fi
  [ "$STUDIO" = "auto" ] && STUDIO="no"
  echo "· strada delle immagini: i servizi da GHCR (docker-compose.images.yml), niente build"
fi
#: IL DEFAULT È UN CASO (9 novembre 2026): `REALM_FILE` si esportava solo nei
#: due rami qui sotto, e con em.localhost compose vedeva quello che restava in
#: `.env.dev` — il realm di un'altra macchina. Il realm committato lo si DICE
#: con un export, non con un'omissione; i rami lo sostituiscono.
export REALM_FILE="./keycloak/realm-em-dev.json"
if [ "$FIELD" = "yes" ]; then
  if [ ! -f accredited.field.yaml ]; then
    echo "✖ il nodo è dichiarato «da campo» ma manca accredited.field.yaml." >&2
    echo "  Lo prepara, insieme ai segreti:" >&2
    echo "    ./fcn-field-setup.sh --orcid <il tuo iD> --name \"Nome Cognome\"" >&2
    exit 1
  fi
  REALM_RESO="keycloak/realm-em-dev.campo.json"
  set +e
  DEV_CLIENT_SECRET="${DEV_CLIENT_SECRET:-$(env_dev_val DEV_CLIENT_SECRET)}" \
    python3 render_realm.py --campo --host "$PRIMARY" --porta "$HTTPS_PORT" \
            --out "$REALM_RESO" --zitto
  rc=$?
  set -e
  if [ "$rc" != 0 ]; then
    echo "✖ non riesco a preparare il realm del nodo da campo (sopra il perché)." >&2
    exit 1
  fi
  export REALM_FILE="./$REALM_RESO"
  echo "· nodo da campo: realm senza account dimostrativi, Keycloak con i suoi dati su volume"
elif [ "$PRIMARY" != "em.localhost" ]; then
  REALM_RESO="keycloak/realm-em-dev.${PRIMARY}.json"
  set +e
  python3 render_realm.py --host "$PRIMARY" --porta "$HTTPS_PORT" \
          --out "$REALM_RESO"
  rc=$?
  set -e
  case "$rc" in
    0) export REALM_FILE="./$REALM_RESO" ;;
    3) : ;;                       #: già coperto: si monta il committato
    *) echo "✖ non so insegnare \`$PRIMARY\` al realm di Keycloak." >&2
       echo "  Caddy servirebbe quel nome e il login morirebbe con «Invalid" >&2
       echo "  parameter: redirect_uri» DOPO che tutto il resto ha funzionato," >&2
       echo "  che è il modo peggiore di fallire. Mi fermo qui." >&2
       exit 1 ;;
  esac
fi

# ── 4-zero · IL FILE CHE CHI CLONA NON HA ────────────────────────────────────
#
# `.env.dev` è in `.gitignore` (contiene i valori riempiti) e `.env.dev.example`
# è committato. Ma questa riga lo USA con `--env-file` senza controllarlo, e su
# un clone fresco `./fcn-up.sh` moriva prima di qualunque altra cosa con
#
#     couldn't find env file: …/dev-stack/.env.dev
#
# misurato il 9 ottobre 2026. È della stessa famiglia del `command not found`
# del compose: un primo avvio che si ferma alla prima riga, su una macchina che
# non è quella di chi ha scritto lo script.
#
# NON lo copio io: `.env.dev` porta credenziali (senza valore, ma credenziali) e
# crearlo è un atto di una persona — la stessa ragione per cui `fcn-trust-ca.sh`
# stampa il comando `sudo` invece di eseguirlo. Qui si stampa la riga da
# incollare, che è una cosa sola.
sg_need_env_dev || exit 1

# QUALE compose. Era `docker-compose` scritto a mano: è il binario autonomo, e
# su una macchina nuova (Docker Engine su Linux, Docker Desktop su Windows) non
# c'è — la PRIMA riga risponde `command not found`. `sg_compose_array` chiede
# quale dei due esiste e riempie l'array; se non c'è nessuno dei due dice cosa
# manca invece di proseguire al buio.
sg_compose_array || exit 1
COMPOSE+=(--env-file .env.dev -f docker-compose.dev.yml)
if [ "$ROAD" = "images" ]; then
  sg_compose_supports_images || exit 1
  COMPOSE+=(-f docker-compose.images.yml)
fi
[ "$FIELD" = "yes" ] && COMPOSE+=(-f docker-compose.field.yml)
if [ "$LOCAL_S3D" = "yes" ]; then
  COMPOSE+=(-f docker-compose.local-s3d.yml)
  #: E QUESTO È UN BIND MOUNT, NON UN `context:` — quindi il controllo dei
  #: fratelli qui sotto NON lo vede, perché `config` non lo elenca fra i
  #: contesti. Misurato l'8 settembre 2026: con la sorgente assente il mount
  #: RIESCE e monta una cartella VUOTA, il container parte sano, e
  #: `PYTHONPATH=/s3dgraphy-src` ricade sul wheel installato. Cioè
  #: `--local-s3d` non fa NIENTE, in silenzio: si edita s3Dgraphy, si riavvia,
  #: e non cambia niente. È la forma «funziona quasi», che costa ore.
  if [ ! -d ../../s3Dgraphy/src ]; then
    echo "✖ --local-s3d, ma \`../../s3Dgraphy/src\` non c'è." >&2
    echo "  Non è un \`context:\`, è un bind mount: docker monterebbe una" >&2
    echo "  cartella VUOTA, i container partirebbero sani e PYTHONPATH" >&2
    echo "  ricadrebbe sul wheel — cioè --local-s3d non farebbe niente, e" >&2
    echo "  senza dirlo." >&2
    echo >&2
    echo "      ./fcn-install.sh --local-s3d      (lo clona)" >&2
    exit 1
  fi
  echo "▶ modo s3Dgraphy LOCALE: StratiGraph Server/StratiGraph Catalog useranno ../../s3Dgraphy/src (edita e riavvia per testare)."
fi
# ── 4-bis · I FRATELLI, PRIMA DEI PULL ───────────────────────────────────────
#
# `fcn-install.sh` è il posto dove questo si prepara, ma `fcn-up.sh` è quello
# che la gente lancia — è il comando che sta nel README e nell'aiuto. Su un
# clone del solo `stratigraph-server`, misurato sul Pi il 7 settembre 2026:
#
#     unable to prepare context: path "/home/paul/stratigraph-stratifield" not found
#
# e quel messaggio è comparso DOPO cinque immagini scaricate. Il controllo costa
# un `test -d` per repository e va fatto qui, non solo nell'installer: un
# controllo che esiste solo sulla strada documentata protegge la strada
# documentata.
#
# I percorsi li chiede al compose — un solo posto che li sa, e sono già
# assoluti.
mancanti=""
for ctx in $("${COMPOSE[@]}" config 2>/dev/null              | sed -n 's/^[[:space:]]*context:[[:space:]]*//p' | sort -u); do
  [ -d "$ctx" ] || mancanti="$mancanti $ctx"
done
if [ -n "$mancanti" ]; then
  echo "✖ il compose costruisce da repository affiancati che non ci sono:" >&2
  for m in $mancanti; do echo "     $m" >&2; done
  echo >&2
  echo "  Non comincio a scaricare immagini: sul Pi lo stesso guaio è comparso" >&2
  echo "  dopo cinque pull, cioè dopo tutto il lavoro che rendeva inutile." >&2
  echo >&2
  echo "      ./fcn-install.sh$( [ "$LOCAL_S3D" = "yes" ] && echo " --local-s3d" )" >&2
  echo >&2
  echo "  li clona (gli indirizzi stanno in \`x-sibling-repos\`, nel compose)." >&2
  exit 1
fi

# ── 4-quater · EMSTUDIO: SI DECIDE ADESSO, SI ACCENDE DOPO `up` ───────────────
#
# Il dev server resta SULL'HOST e non diventa un container: `vite.config.ts` è
# scritto per passare da Caddy (`allowedHosts`), e un file-watcher dentro un
# bind mount di Colima perderebbe l'hot reload senza guadagnare niente. Quindi
# qui è supervisione, non containerizzazione.
#
# Il checkout lo prepara `fcn-install.sh` (clone, `npm install`, `build:reader`).
# Qui si guarda soltanto. `auto` = acceso se c'è, zitto se non c'è: un nodo di
# campo non ha EMStudio, e il compose lo dice già (`EM_EMSTUDIO_WEB_URL`,
# `EM_CATALOG_EMSTUDIO_URL` senza default). `--studio` invece lo pretende, e
# se manca si ferma QUI, prima dei pull — non dopo.
#
# `SG_STUDIO_DIR` e `SG_STUDIO_PIDFILE` esistono per le prove, come
# `SG_ANNOUNCE_PIDFILE`: girano su questo `dev-stack/` e non devono accendere
# (o spegnere) il Vite di chi le lancia.
STUDIO_DIR="${SG_STUDIO_DIR:-../../EMStudio}"
STUDIO_FRONTEND="$STUDIO_DIR/frontend"
STUDIO_PIDFILE="${SG_STUDIO_PIDFILE:-./emstudio-dev.pid}"
STUDIO_LOG="${STUDIO_PIDFILE%.pid}.log"
STUDIO_PROBE="http://localhost:5173/em/studio/"
studio_pronto="no"
[ -f "$STUDIO_FRONTEND/package.json" ] && [ -d "$STUDIO_FRONTEND/node_modules" ] \
  && command -v npm >/dev/null 2>&1 && studio_pronto="yes"
if [ "$STUDIO" = "auto" ]; then
  STUDIO="$studio_pronto"
elif [ "$STUDIO" = "yes" ] && [ "$studio_pronto" != "yes" ]; then
  echo "✖ --studio, ma il dev server di EMStudio non si può accendere:" >&2
  if [ ! -f "$STUDIO_FRONTEND/package.json" ]; then
    echo "     manca il checkout ($STUDIO_DIR)" >&2
  elif [ ! -d "$STUDIO_FRONTEND/node_modules" ]; then
    echo "     manca $STUDIO_FRONTEND/node_modules" >&2
  else
    echo "     npm non c'è su questa macchina (non lo installo io)" >&2
  fi
  echo >&2
  echo "      ./fcn-install.sh      (clona EMStudio e fa npm install)" >&2
  echo >&2
  echo "  oppure ./fcn-up.sh --no-studio. Non comincio a scaricare immagini." >&2
  exit 1
fi
#: DOVE IL NODO BUSSA PER SAPERE SE LO STUDIO RISPONDE (11 novembre 2026): il
#: Vite che questa corsa accende, oppure niente. Esportato SEMPRE — vuoto quando
#: lo studio non è nostro — per la regola del §0: una variabile che lo script
#: decide non si lascia a `.env.dev`.
if [ "$STUDIO" = "yes" ]; then
  export EM_EMSTUDIO_INTERNAL="http://host.docker.internal:5173/em/studio/"
else
  export EM_EMSTUDIO_INTERNAL=""
fi

# ── 4-sexies · LA STRADA DELLE IMMAGINI: PRIMA SI TIRA, POI SI ACCENDE ──────
#
# Il controllo dei fratelli qui sopra, su questa strada, non trova niente da
# controllare: `build: !reset null` toglie ogni `context:`. Si verifica che sia
# davvero così — un compose che avesse fuso invece di sostituire lo direbbe qui,
# non dopo — e poi `pull`, PRIMA di `up`, così un'immagine che manca si
# scopre con un messaggio solo e nessun container mezzo acceso.
#
# Con --offline NON si tira, e `up --pull never` garantisce che non ci provi da
# sé: si accende con le immagini che la macchina ha già (il pull l'ha fatto
# `fcn-install.sh` o un `fcn-up.sh` precedente, a casa, con la rete).
UP_PULL=""

# ── 4-septies · IL MOTORE FOTOGRAMMETRICO, ACCESO DI DEFAULT ─────────────────
#
# Dal 23 dicembre 2026 (E.D.) NodeODM parte con lo stack su ogni nodo: niente
# profilo da ricordare, niente nodo da personalizzare. L'interruttore è uno,
# `NODEODM_ENABLED=false` in `.env.dev`, e vale per tutti e due i lettori: il
# server dice «spento per scelta» e qui il contenitore non si tira né si
# accende (`--scale nodeodm=0` toglie anche quello che c'era).
#
# --offline e l'immagine che manca: un nodo da campo che si riaccende da solo
# senza rete (`fcn-autostart.sh`) e che non ha ancora mai tirato il motore —
# aggiornato a casa con `git pull` ma senza un `./fcn-up.sh` in rete — con
# `--pull never` farebbe fallire TUTTO `up` per un servizio solo. Allora il
# motore resta giù per questa corsa, e lo si dice; il resto del nodo si accende.
ENGINE_SCALE=""
ENGINE_IMAGE="$("${COMPOSE[@]}" config --images 2>/dev/null | grep -m1 'nodeodm' || true)"
if ! sg_engine_enabled; then
  ENGINE_SCALE="--scale nodeodm=0"
  echo "· motore fotogrammetrico: spento per scelta (NODEODM_ENABLED=false in .env.dev)"
elif [ "$OFFLINE" = "yes" ] && [ -n "$ENGINE_IMAGE" ] \
     && ! docker image inspect "$ENGINE_IMAGE" >/dev/null 2>&1; then
  ENGINE_SCALE="--scale nodeodm=0"
  echo "· motore fotogrammetrico: l'immagine $ENGINE_IMAGE non è su questa macchina" >&2
  echo "    e con --offline non la tiro — il resto del nodo si accende senza." >&2
  echo "    Con la rete:  ./fcn-up.sh   (la scarica, ~0,8 GB, 2,8 GB su disco)" >&2
else
  echo "· motore fotogrammetrico: acceso (NodeODM, ${ENGINE_IMAGE:-nodeodm}; per spegnerlo NODEODM_ENABLED=false in .env.dev)"
fi

if [ "$ROAD" = "images" ]; then
  if "${COMPOSE[@]}" --profile https config 2>/dev/null | grep -qE '^[[:space:]]+(build|context):'; then
    echo "✖ strada delle immagini, ma il compose reso costruisce ancora qualcosa." >&2
    echo "  docker-compose.images.yml non ha tolto un \`build:\` — non accendo." >&2
    exit 1
  fi
  if [ "$OFFLINE" = "yes" ]; then
    UP_PULL="--pull never"
  else
    echo "▶ scarico le immagini (pull)…"
    #: col motore spento non si tira nemmeno: è il suo peso (2,8 GB) la
    #: ragione per cui qualcuno lo spegne.
    TIRA_SERVIZI=()
    if [ -n "$ENGINE_SCALE" ]; then
      while IFS= read -r svc; do
        [ "$svc" = "nodeodm" ] || TIRA_SERVIZI+=("$svc")
      done < <("${COMPOSE[@]}" --profile https config --services 2>/dev/null)
    fi
    if ! "${COMPOSE[@]}" --profile https pull ${TIRA_SERVIZI[@]+"${TIRA_SERVIZI[@]}"}; then
      echo >&2
      echo "✖ il pull delle immagini non è riuscito: non accendo niente." >&2
      echo "  Le cause, dalla più probabile:" >&2
      echo "   · la RETE: niente Internet, o ghcr.io non raggiungibile da qui;" >&2
      echo "   · un TAG non ancora pubblicato: i tag sono in docker-compose.images.yml," >&2
      echo "     e ciascuno esiste su GHCR solo dopo il workflow «immagine» del suo repository;" >&2
      echo "   · l'ARCHITETTURA: questa macchina è $(uname -m), e un'immagine senza quella" >&2
      echo "     variante risponde «no matching manifest». Le nostre sono amd64 + arm64." >&2
      echo "  Se le immagini ci sono già su questa macchina:  ./fcn-up.sh --offline" >&2
      exit 1
    fi
  fi
fi

# shellcheck disable=SC2086  # BUILD, UP_PULL e ENGINE_SCALE vuoti non sono argomenti
"${COMPOSE[@]}" --profile https up -d $BUILD $UP_PULL $ENGINE_SCALE

# ── 3-ter · CADDY RILEGGE, E I CONTENITORI ORFANI SI DICONO ──────────────────
#
# Misurato il 30 novembre 2026 rinominando `stratigraph-chatbot` in
# `stratifield`: il Caddyfile è un montaggio, quindi compose NON ricrea Caddy
# quando il file cambia, e Caddy continuava a cercare il nome vecchio sulla
# rete. Risultato: `/chat/` rispondeva 502 mentre il servizio era sano. Un
# `reload` costa un decimo di secondo e toglie di mezzo un'intera classe di
# «ma il servizio è su e la rotta no».
if docker ps --format '{{.Names}}' | grep -qx em-dev-caddy; then
  if docker exec em-dev-caddy caddy reload --config /etc/caddy/Caddyfile \
       >/dev/null 2>&1; then
    echo "· Caddy ha riletto la sua configurazione"
  else
    echo "· Caddy non ha riletto la configurazione: se una rotta dà 502," >&2
    echo "    docker restart em-dev-caddy" >&2
  fi
fi

# Un servizio rinominato lascia indietro il contenitore col nome vecchio:
# compose lo chiama «orphan» in una riga di avviso inglese in mezzo all'output,
# e intanto quello resta acceso e può rispondere al posto del nuovo.
for vecchio in em-dev-chatbot; do
  if docker ps -a --format '{{.Names}}' | grep -qx "$vecchio"; then
    echo "· resta acceso un contenitore col nome vecchio: $vecchio"
    echo "    non serve più a niente, e si toglie con:  docker rm -f $vecchio"
  fi
done

# ── 4-bis-campo · IL GESTORE ENTRA ───────────────────────────────────────────
#
# Sul nodo da campo il realm non ha account: quello del gestore lo crea qui
# `accredit.sh` dalla lista del nodo, appena Keycloak risponde. Idempotente
# (un account che c'è già si aggiorna, nessuno si toglie). Se Keycloak tarda,
# lo DICE con il comando da rilanciare e il resto prosegue.
if [ "$FIELD" = "yes" ]; then
  kc_port="$(env_dev_val KEYCLOAK_PORT)"; kc_port="${kc_port:-8085}"
  kc_pronto="no"
  for _ in $(seq 1 90); do
    curl -s -o /dev/null --max-time 2 -f "http://localhost:${kc_port}/auth/realms/em-dev" \
      && { kc_pronto="yes"; break; }
    sleep 2
  done
  if [ "$kc_pronto" = "yes" ] && ./accredit.sh accredited.field.yaml >/dev/null 2>&1; then
    echo "· nodo da campo: gli account della lista del nodo ci sono (accredited.field.yaml)"
  else
    echo "⚠ nodo da campo: non ho potuto creare gli account della lista. Fra un minuto:" >&2
    echo "    ./accredit.sh accredited.field.yaml" >&2
  fi
fi

# ── 4-quinquies · EMSTUDIO, ACCESO ───────────────────────────────────────────
#
# IDEMPOTENTE, e lo dice: se la 5173 risponde già (un `fcn-up` di prima, o un
# `npm run dev` lanciato a mano in un altro terminale) non se ne avvia un
# secondo — Vite ripiegherebbe sulla 5174, che Caddy non guarda.
#
# `set -m` intorno al lancio: il processo nasce in un GRUPPO SUO, e il pid
# scritto è quello del gruppo. `npm run dev` è npm → sh → node, e
# `fcn-down.sh` spegne il gruppo intero: uccidere solo npm lascerebbe vite
# orfano e la porta occupata.
studio_attivo="no"
if [ "$STUDIO" = "yes" ]; then
  pid_vecchio="$(cat "$STUDIO_PIDFILE" 2>/dev/null || true)"
  if curl -s -o /dev/null --max-time 2 "$STUDIO_PROBE"; then
    studio_attivo="yes"
    if [ -n "$pid_vecchio" ] && kill -0 "$pid_vecchio" 2>/dev/null; then
      echo "· EMStudio: il dev server è già attivo su :5173 (pid $pid_vecchio): non ne avvio un secondo."
    else
      echo "· EMStudio: sulla :5173 risponde già un dev server che non ho acceso io: non ne avvio un secondo."
    fi
  elif [ -n "$pid_vecchio" ] && kill -0 "$pid_vecchio" 2>/dev/null; then
    studio_attivo="yes"
    echo "· EMStudio: il dev server è già avviato (pid $pid_vecchio) e non risponde ancora: non ne avvio un secondo."
    echo "  Il suo log: $STUDIO_LOG"
  else
    set -m
    ( cd "$STUDIO_FRONTEND" && exec nohup npm run dev ) >"$STUDIO_LOG" 2>&1 < /dev/null &
    pid_studio=$!
    set +m
    echo "$pid_studio" > "$STUDIO_PIDFILE"
    #: 30s: Vite parte in un paio di secondi, ma la prima volta ottimizza le
    #: dipendenze. Se non risponde lo DICE e prosegue — il resto del nodo è su.
    for _ in $(seq 1 30); do
      curl -s -o /dev/null --max-time 1 "$STUDIO_PROBE" && { studio_attivo="yes"; break; }
      kill -0 "$pid_studio" 2>/dev/null || break
      sleep 1
    done
    if [ "$studio_attivo" = "yes" ]; then
      echo "· EMStudio: dev server acceso su :5173 (pid $pid_studio, log $STUDIO_LOG)."
    else
      echo "⚠ EMStudio: ho lanciato \`npm run dev\` (pid $pid_studio) ma la :5173 non risponde." >&2
      echo "  Guarda il log: $STUDIO_LOG — il resto del nodo è acceso." >&2
    fi
  fi
fi

# ── 4-ter · L'ANNUNCIO SULLA RETE LOCALE ─────────────────────────────────────
#
# Solo se il nodo è stato aperto «per l'altro computer», cioè con un host
# primario: senza argomenti il nodo è di questa macchina e non si annuncia
# (e un annuncio rimasto da un avvio precedente si spegne). La porta è quella
# di Caddy e l'API sta sotto `/em`: il TXT lo dice, `node_finder` lo legge.
# In background; lo ferma `./fcn-down.sh`. Vedi `sg_announce_*` in platform.sh.
if [ "$PRIMARY" != "em.localhost" ]; then
  nome_annuncio="${BONJOUR%.local}"; nome_annuncio="${nome_annuncio:-${PRIMARY%.local}}"
  sg_announce_start "StratiGraph (${nome_annuncio})" "$HTTPS_PORT" /em https
else
  sg_announce_stop
fi

# ── 4-bis · --demo: aspetta, poi popola ──────────────────────────────────────
#
# Il pulsantone è un FLAG, non uno script nuovo: `up` accendeva già tutto e
# stampava gli indirizzi, ma restavano tre `python dev-stack/seed_*.py` da
# ricordare. Qui vengono eseguiti quelli che ci sono già.
#
# I seed sono idempotenti per costruzione (riusano per id/nome invece di
# creare), quindi due `--demo` di fila lasciano lo stesso stato. Non è una
# proprietà da rompere: se un seed comincia a duplicare, si aggiusta lui.
if [ "$DEMO" = "yes" ]; then
  HEALTH="https://${PRIMARY}:${HTTPS_PORT}/em/v1/health"
  echo
  echo "▶ --demo: aspetto che il nodo risponda (${HEALTH})…"
  # 90s: la PRIMA accensione costruisce le immagini e Keycloak importa il realm.
  # Se scade lo DICE e si ferma qui — proseguire al buio significherebbe tre
  # seed che falliscono uno dopo l'altro con tre errori diversi, nessuno dei
  # quali è la causa.
  ready="no"
  for _ in $(seq 1 45); do
    if curl -sk -o /dev/null --max-time 2 "$HEALTH"; then ready="yes"; break; fi
    sleep 2
  done
  if [ "$ready" != "yes" ]; then
    echo "✗ il nodo non ha risposto entro 90s. NON popolo: guarda i log con"
    echo "  ${COMPOSE[0]}${COMPOSE[1]:+ ${COMPOSE[1]}} -f docker-compose.dev.yml logs --tail=40 stratigraph-server"
    exit 1
  fi
  echo "✔ nodo su. Popolo…"
  # L'ORDINE conta: le immagini prima, perché seed-demo cita gli asset che
  # smoke_iiif mette nel bucket.
  for step in smoke_iiif.py seed_rooms.py seed-demo.py; do
    echo
    echo "── $step ──────────────────────────────────────────────"
    if ! python3 "$step"; then
      echo "✗ $step è fallito. Gli altri passi NON sono stati eseguiti."
      exit 1
    fi
  done
fi

# ── 5 · indirizzi + promemoria ───────────────────────────────────────────────
cat <<EOF

✔ FCN acceso$( [ "$LOCAL_S3D" = "yes" ] && echo " (s3Dgraphy locale)" ). Caddy serve: ${EM_SITE}
  Su questo computer:   https://${PRIMARY}:${HTTPS_PORT}/em/v1/health
  Il nodo (vetrina):    https://${PRIMARY}:${HTTPS_PORT}/em/
  Le mie stanze:        https://${PRIMARY}:${HTTPS_PORT}/em/home/
  Strumenti:            https://${PRIMARY}:${HTTPS_PORT}/em/tools/
  Catalogo:             https://${PRIMARY}:${HTTPS_PORT}/catalog/ui/
  Assistente di campo:  https://${PRIMARY}:${HTTPS_PORT}/chat/
$( [ "$studio_attivo" = "yes" ] && echo "  EMStudio (dev):       https://${PRIMARY}:${HTTPS_PORT}/em/studio/" )
$( # ── PER L'ALTRO COMPUTER: PROVATO, NON PROMESSO ─────────────────────────
   #
   # Misurato il 7 settembre 2026: avahi è attivo sul Pi e PUBBLICA, e da un Mac
   # sulla stessa LAN `ping fcn.local` risponde `cannot resolve`. La causa non è
   # il Pi: è l'access point che non propaga il multicast fra i client, che sugli
   # AP di consumo è la norma. Quindi quella riga era un indirizzo che non
   # funziona, stampato come se funzionasse — la stessa forma del `curl` senza
   # `-f`.
   #
   # Adesso si prova, e si dice COSA si è trovato. E si dice anche il limite
   # della sonda, che è il punto: da qui si può misurare solo che QUESTA macchina
   # risolve il nome. Che lo risolva l'altra è la cosa che serve e che da qui non
   # si vede.
   if [ -n "$BONJOUR" ] && [ "$BONJOUR" != "$PRIMARY" ]; then
     esito="$(sg_reaches "https://${BONJOUR}:${HTTPS_PORT}/em/v1/health" 4)"
     if [ "$esito" = "si" ]; then
       echo "  Per l'ALTRO computer: https://${BONJOUR}:${HTTPS_PORT}/em/v1/health"
       echo "      ✔ questo nome risponde DA QUI. Che risponda dall'altra macchina"
       echo "        dipende dal multicast fra i client del vostro access point,"
       echo "        e molti AP di consumo non lo propagano: da qui non lo vedo."
     else
       echo "  Per l'ALTRO computer: ⚠ \`${BONJOUR}\` NON risponde nemmeno da qui"
       echo "      ($([ "$esito" = "nome" ] && echo "il nome non si risolve" || echo "si risolve ma non risponde")) — non lo stampo come indirizzo buono."
       ip="$(sg_lan_ip)"
       if [ -n "$ip" ]; then
         echo "      Il ripiego è insegnare il nome all'ALTRA macchina, UNA riga:"
         echo "          $ip  ${BONJOUR}      → nel suo /etc/hosts"
         echo "        (su Windows: C:\\Windows\\System32\\drivers\\etc\\hosts)"
         echo "      E poi https://${BONJOUR}:${HTTPS_PORT}/em/v1/health da lì."
         echo "      NON l'IP nudo: la CA interna di Caddy non firma per un IP,"
         echo "      quindi il nome serve comunque — si insegna, non si aggira."
       fi
     fi
   fi )

Note:
  · la ROOT (/) è un cartello: elenca le rotte vere. Tutto il resto dà 404 (e non
    più 200 con un banner, che faceva sembrare "irraggiungibile" un nodo acceso).
  · certificato: se il browser lo rifiuta → ./fcn-trust-ca.sh (una volta; e dopo ogni --wipe).
$( # RILEVATO, mai eseguito: fcn-trust-ca.sh chiede una password di sistema, e uno
   # script che si blocca su un prompt dentro un giro non presidiato è una trappola.
   # La sonda è diretta — curl SENZA -k riesce solo se il sistema si fida della CA.
   # Se l'host non risponde affatto stampa comunque l'avviso: un promemoria in più
   # costa una riga, un blocco silenzioso costa un pomeriggio.
   if ! curl -s -o /dev/null --max-time 4 "https://${PRIMARY}:${HTTPS_PORT}/em/v1/health"; then
     # «su questo Mac» stampato su Debian, misurato sul Pi l'8 settembre 2026.
     # Piccolo, ed è la famiglia: una frase che afferma un fatto sulla macchina
     # senza chiederglielo. `sg_os` lo sa, e sta in `platform.sh` da due notti.
     # `if`/`elif` E NON `case`: questo blocco vive dentro un `$( … )` di un
     # heredoc, e là il `)` di un pattern (`macos)`) CHIUDE la sostituzione.
     # `bash -n` non lo vede, perché un heredoc si analizza solo quando si
     # espande — trovato eseguendo, con 13 prove rosse in una volta.
     sistema="$(sg_os)"
     dove="su questa macchina"
     if [ "$sistema" = "macos" ]; then dove="su questo Mac"
     elif [ "$sistema" = "wsl" ]; then dove="dentro WSL — e il negozio che conta è quello di Windows"
     elif [ "$sistema" = "windows" ]; then dove="su questo Windows"
     fi
     echo "  · ⚠ LA CA NON È FIDATA ${dove}: il browser rifiuterà la pagina e"
     echo "      un service worker non si registrerà. Rimedio, UNA volta:  ./fcn-trust-ca.sh"
     echo "      (chiede la password di sistema, per questo non lo faccio io.)"
   fi )
$( # ── GLI INDIRIZZI RESI, CHIESTI ALL'AMBIENTE CHE ESISTE ─────────────────
   #
   # La regola sugli indirizzi pubblici era scritta, provata e applicata — ma
   # all'ambiente che il repository si ASPETTA. L'8 settembre 2026, sul Pi,
   # dopo `./fcn-up.sh fcn.local`, il catalogo ha servito
   #
   #     web → http://localhost:5173/?study=studio-x&emjson=x
   #
   # cioè la macchina di chi clicca, perché quella macchina aveva un `.env.dev`
   # GIÀ ESISTENTE, germogliato dall'example quando la riga era attiva.
   # Correggere il seme non tocca la pianta.
   #
   # Quindi qui si chiede all'ambiente RESO. `check_addresses.py` legge le
   # esenzioni da `x-public-addresses.exempt` nel compose — la stessa lista che
   # legge la prova generale, non una copia — DICE e non corregge, non blocca, e
   # su un avvio pulito non stampa niente.
   #
   # `|| true` due volte: sotto `set -euo pipefail` un compose che non conosce
   # `--format json` farebbe morire il nodo dopo che è salito, per un controllo.
   if [ -f check_addresses.py ]; then
     reso_json="$("${COMPOSE[@]}" config --format json 2>/dev/null || true)"
     if [ -n "$reso_json" ]; then
       printf '%s' "$reso_json" \
         | python3 check_addresses.py --primario "$PRIMARY" --reso - \
                   --env-file .env.dev 2>/dev/null | sed 's/^/  /' || true
     fi
   fi )
  · dati: studi/stanze/asset/corpus PERSISTONO fra i riavvii (volumi named). ./fcn-down.sh li
    tiene; solo ./fcn-down.sh --wipe li cancella.
  · altro computer: serve un HOSTNAME (mai IP nudo, rompe il TLS della CA interna) e che le
    due macchine si vedano in rete (hotspot che isola → travel-router · Internet-Sharing · Tailscale).
    Per usarlo come primario:  ./fcn-up.sh ${BONJOUR:-<mac>.local}
$( [ "$LOCAL_S3D" = "yes" ] && echo "  · dopo aver editato s3Dgraphy:  ${COMPOSE[0]}${COMPOSE[1]:+ ${COMPOSE[1]}} -f docker-compose.dev.yml -f docker-compose.local-s3d.yml restart stratigraph-server stratigraph-catalog" )
Giù:  ./fcn-down.sh   (o --stop / --wipe$( [ "$(sg_os)" = "macos" ] && command -v colima >/dev/null 2>&1 && echo " / --colima" ) )
EOF

# ── 7 · LE DUE METÀ DICONO LO STESSO INDIRIZZO? ──────────────────────────────
#
# Alla fine e non all'inizio, perché è una domanda sul nodo ACCESO. Non ferma
# niente e non decide niente: dice soltanto se il server e StratiField
# dichiarano lo stesso issuer, che è la cosa che il 22 dicembre 2026 nessuna
# delle due metà, guardata da sola, sapeva dire.
if [ -x ./verifica-gli-indirizzi.sh ]; then
  echo
  ./verifica-gli-indirizzi.sh "https://${PRIMARY}:${HTTPS_PORT}" || true
fi
