# platform.sh — che macchina è questa, e cosa serve davvero accendere.
#
# Sourced, non eseguito:  . "$(dirname "$0")/platform.sh"
#
# ════════════════════════════════════════════════════════════════════════════
# ## PERCHÉ ESISTE, E IL MOTIVO NON È TEORICO
#
# Nicolò Paraciani non ha un Mac, e deve potersi fare un'idea dei servizi **come
# amministratore** — la console del nodo, la salute, lo storage. Misurato il
# 7 ottobre 2026, prima di qualunque package manager:
#
#     fcn-up.sh:39      `colima status` chiamato SEMPRE, senza chiedersi dove gira
#     fcn-up.sh:47      `scutil --get LocalHostName`, macOS e basta
#     fcn-down.sh:53    `colima stop`, idem
#     fcn-trust-ca.sh:30  `sudo security add-trusted-cert`, il portachiavi di macOS
#
# Su Linux Docker gira nativo e colima non serve. Su Windows colima non esiste, e
# lo script gira in WSL o in Git Bash — ma il browser che deve fidarsi della CA
# è quello di **Windows**: due negozi di certificati diversi, ed è la trappola
# che nessuno vede finché non ci sbatte.
#
# ## LA REGOLA: RILEVARE, NON ASSUMERE
#
# E per Docker la domanda vera non è «che sistema è questo» ma **«docker
# risponde?»**. `sg_docker_ready` la fa; colima resta il RIMEDIO su macOS quando
# la risposta è no, non un passo obbligatorio prima di averla chiesta.
#
# ## NESSUN PACKAGE MANAGER
#
# Non brew, non chocolatey: chiedono diritti di amministratore su un portatile
# istituzionale, ed è il punto in cui un IT dice di no. Sull'host servono Docker
# e una shell; tutto il resto è già nei container.

#: Che sistema è questo — `macos` | `linux` | `wsl` | `windows` | `unknown`.
#:
#: `wsl` è separato da `linux` di proposito: `uname -s` dice `Linux` e i comandi
#: sono quelli di Linux, ma il BROWSER è di Windows e la CA va aggiunta dall'altro
#: lato. Chiamarlo `linux` sarebbe la risposta giusta a una domanda diversa.
sg_os() {
  case "$(uname -s 2>/dev/null || echo unknown)" in
    Darwin) echo macos ;;
    Linux)
      #: `/proc/version` porta «microsoft» sotto WSL1 e WSL2. `WSL_DISTRO_NAME`
      #: è più leggibile ma non c'è quando lo script è lanciato da un servizio.
      if [ -n "${WSL_DISTRO_NAME:-}" ] || \
         grep -qiE "microsoft|wsl" /proc/version 2>/dev/null; then
        echo wsl
      else
        echo linux
      fi
      ;;
    MINGW*|MSYS*|CYGWIN*) echo windows ;;
    *) echo unknown ;;
  esac
}

#: Docker risponde? La domanda che decide, e l'unica che non dipende dal sistema.
sg_docker_ready() { docker info >/dev/null 2>&1; }

#: Il nome Bonjour di questa macchina, o "" — su macOS `scutil`, altrove il
#: nome che l'host dichiara. Mai un IP: la CA interna di Caddy non fa
#: certificati per un IP nudo.
sg_local_hostname() {
  case "$(sg_os)" in
    macos) scutil --get LocalHostName 2>/dev/null || true ;;
    linux|wsl)
      #: `hostname -s` c'è su ogni distribuzione; `hostnamectl` no (systemd).
      hostname -s 2>/dev/null || true
      ;;
    *) echo "" ;;
  esac
}

#: Assicura che Docker risponda, con il rimedio giusto per QUESTA macchina.
#: Ritorna 0 quando risponde, 1 quando non c'è niente da fare da qui.
sg_ensure_docker() {
  if sg_docker_ready; then return 0; fi
  case "$(sg_os)" in
    macos)
      #: colima SOLO qui, e solo perché la risposta è stata no. Se non è
      #: installato lo si dice invece di far fallire un `command not found`
      #: dentro un `if`.
      if command -v colima >/dev/null 2>&1; then
        echo "▶ Docker non risponde: avvio Colima…"
        colima start --cpu 4 --memory 8 --network-address
        docker context use colima >/dev/null 2>&1 || true
        sg_docker_ready && return 0
      fi
      echo "✖ Docker non risponde su questo Mac." >&2
      echo "  Avvia Colima (\`colima start\`) o Docker Desktop, poi rilancia." >&2
      return 1
      ;;
    linux)
      echo "✖ Docker non risponde." >&2
      echo "  Su Linux il demone è di sistema: \`sudo systemctl start docker\`," >&2
      echo "  e l'utente deve stare nel gruppo \`docker\` (\`sudo usermod -aG docker \$USER\`," >&2
      echo "  poi riapri la sessione). NIENTE colima: qui non serve." >&2
      return 1
      ;;
    wsl)
      echo "✖ Docker non risponde dentro WSL." >&2
      echo "  Due strade, e sono diverse:" >&2
      echo "   · Docker Desktop su Windows, con l'integrazione WSL accesa per" >&2
      echo "     questa distribuzione (Settings → Resources → WSL integration);" >&2
      echo "   · oppure il demone dentro la distribuzione:" >&2
      echo "     \`sudo service docker start\`." >&2
      return 1
      ;;
    windows)
      echo "✖ Docker non risponde." >&2
      echo "  Questa shell è Git Bash/MSYS: serve Docker Desktop avviato su" >&2
      echo "  Windows. NIENTE colima: su Windows non esiste." >&2
      return 1
      ;;
    *)
      echo "✖ Docker non risponde, e non riconosco questo sistema" \
           "($(uname -s 2>/dev/null))." >&2
      return 1
      ;;
  esac
}

#: Quale compose c'è su QUESTA macchina — stampato in una riga, per riempire un
#: array. `docker compose` (il plugin) prima, `docker-compose` (il binario
#: autonomo) come ripiego. Ritorna 1 quando non c'è nessuno dei due.
#:
#: ## PERCHÉ LA SONDA È `docker compose version` E NON `command -v docker`
#:
#: Misurato sul Mac di E.D. il 9 ottobre 2026:
#:
#:     docker compose version  → docker: unknown command: docker compose
#:     docker-compose version  → Docker Compose version 5.3.0
#:
#: `docker` C'È e il sottocomando NO. Una sonda che guarda il binario `docker`
#: direbbe «plugin presente» su questa macchina e costruirebbe un comando che
#: non esiste. L'unica domanda che risponde è chiedere al sottocomando di
#: presentarsi.
#:
#: ## E IL RIPIEGO NON È NECESSARIAMENTE IL LEGACY
#:
#: L'ordine resta `docker compose` prima, perché è quello che una macchina nuova
#: installa. Ma il ripiego non si chiama «vecchio» in una frase all'utente: qui
#: il `docker-compose` di Homebrew è **Compose 5.3.0**, un binario autonomo
#: corrente, e sull'unica macchina su cui questa stack è mai salita è il ramo
#: che FUNZIONA. Preferire l'altro è una scelta sul futuro, non un giudizio su
#: quello che c'è.
sg_compose() {
  if docker compose version >/dev/null 2>&1; then
    echo "docker compose"
    return 0
  fi
  if command -v docker-compose >/dev/null 2>&1; then
    echo "docker-compose"
    return 0
  fi
  echo "✖ Nessun Docker Compose su questa macchina." >&2
  echo "  Ho cercato, in quest'ordine:" >&2
  echo "   · \`docker compose\` — il plugin, quello che installano Docker" >&2
  echo "     Engine su Linux e Docker Desktop su Windows/macOS;" >&2
  echo "   · \`docker-compose\` — il binario autonomo." >&2
  echo "  Non c'è nessuno dei due. Se \`docker\` risponde ma il plugin manca," >&2
  echo "  è il pacchetto \`docker-compose-plugin\` (o \`docker-compose-v2\`)." >&2
  return 1
}

#: Riempie l'array `COMPOSE` col comando trovato. Esiste perché la parte
#: sbagliata è facilissima da scrivere:
#:
#:     COMPOSE=("$(sg_compose)")       # UN elemento con uno spazio dentro →
#:                                     # cerca un eseguibile chiamato
#:                                     # "docker compose" e non lo trova
#:
#: e perché `mapfile`, che sarebbe la risposta ovvia, **non esiste** nella bash
#: che gira questi script sul Mac di E.D.: misurato, GNU bash 3.2.57, dove
#: `mapfile` è un comando sconosciuto. `read -r -a` c'è da sempre.
#:
#: Uso:  sg_compose_array || exit 1   →  poi "${COMPOSE[@]}"
sg_compose_array() {
  local trovato
  trovato="$(sg_compose)" || return 1
  #: IFS locale: splitta sullo spazio e su nient'altro, e non lo lascia
  #: cambiato per il resto dello script.
  local IFS=' '
  read -r -a COMPOSE <<< "$trovato"
}

#: `.env.dev` c'è? Se no lo dice — la riga da incollare compresa — e ritorna 1.
#:
#: Era dentro `fcn-up.sh` (9 ottobre 2026: un clone fresco moriva con
#: «couldn't find env file»). Sta qui dal 3 ottobre perché lo vuole anche
#: `bump-s3dgraphy.sh --build`, che il 2 ottobre ha ricreato il server SENZA
#: `--env-file`: niente chiavi dell'object store, e il server è andato in crash a
#: ripetizione. Due script, un solo messaggio. Va chiamata da `dev-stack/`.
sg_need_env_dev() {
  [ -f .env.dev ] && return 0
  echo "✖ Manca \`dev-stack/.env.dev\`, e \`--env-file\` lo vuole." >&2
  if [ -f .env.dev.example ]; then
    echo "  È in .gitignore di proposito: porta i valori riempiti. Il modello c'è," >&2
    echo "  e per il dev-stack va bene così com'è:" >&2
    echo >&2
    echo "      cp .env.dev.example .env.dev" >&2
    echo >&2
    echo "  (dentro ci sono chiavi S3 di sviluppo e un realm em-dev: valori che" >&2
    echo "   sarebbero una vulnerabilità su qualcosa di raggiungibile.)" >&2
  else
    echo "  E non trovo nemmeno \`.env.dev.example\`: questo checkout è incompleto." >&2
  fi
  return 1
}

#: ## LE DUE STRADE (E.D., 1 novembre 2026)
#:
#: `source` — il dev-stack di sempre: build dai repository affiancati e mount
#: del loro codice. `images` — il nodo dalle immagini pubblicate su GHCR,
#: `docker-compose.images.yml` sopra il compose di base: nessun build, nessun
#: repository compagno.
#:
#: Chi decide, in quest'ordine: `$1` (il flag `--images`/`--source` di chi
#: chiama, già tradotto), `EM_NODE_ROAD` nell'ambiente, `EM_NODE_ROAD` in
#: `.env.dev`; e senza nessuno dei tre il TIPO di nodo — `images` per un nodo
#: da campo (`EM_NODE_KIND=field`), `source` per tutti gli altri. Stampa la
#: strada; un valore che non è nessuna delle due è un errore, non un default.
#: Va chiamata da `dev-stack/`.
sg_node_road() {
  local scelta="${1:-}" kind=""
  _sg_env_dev() { [ -f .env.dev ] && grep -E "^$1=" .env.dev | tail -1 | cut -d= -f2- || true; }
  [ -n "$scelta" ] || scelta="${EM_NODE_ROAD:-$(_sg_env_dev EM_NODE_ROAD)}"
  if [ -z "$scelta" ]; then
    kind="${EM_NODE_KIND:-$(_sg_env_dev EM_NODE_KIND)}"
    [ "$kind" = "field" ] && scelta="images" || scelta="source"
  fi
  case "$scelta" in
    images|source) echo "$scelta" ;;
    *) echo "✖ EM_NODE_ROAD=$scelta: le strade sono «images» o «source»." >&2
       return 1 ;;
  esac
}

#: La versione minima di Compose per `docker-compose.images.yml`: 2.24.4, la
#: prima che conosce `!override` (`!reset` c'è dalla 2.18). Un compose più
#: vecchio NON si ferma davanti al tag sconosciuto in modo affidabile, e il
#: guasto peggiore è quello silenzioso: liste di volumi FUSE invece che
#: sostituite, cioè i mount `../../` di nuovo dentro, su una macchina che non ha
#: quelle cartelle. Quindi si chiede la versione prima, e si dice.
#: Uso, dopo `sg_compose_array`:  sg_compose_supports_images || exit 1
SG_COMPOSE_MIN_IMAGES="2.24.4"
sg_compose_supports_images() {
  local v
  v="$("${COMPOSE[@]}" version --short 2>/dev/null | head -1 | sed -E 's/^v//; s/[^0-9.].*$//')"
  if [ -z "$v" ]; then
    echo "✖ non riesco a leggere la versione di \`${COMPOSE[*]}\`." >&2
    echo "  La strada delle immagini vuole Compose ${SG_COMPOSE_MIN_IMAGES} o più nuovo." >&2
    return 1
  fi
  if ! sg_version_at_least "$v" "$SG_COMPOSE_MIN_IMAGES"; then
    echo "✖ \`${COMPOSE[*]}\` è la versione $v; la strada delle immagini vuole" >&2
    echo "  Compose ${SG_COMPOSE_MIN_IMAGES} o più nuovo (\`!override\` in docker-compose.images.yml)." >&2
    echo "  Su Linux: il pacchetto docker-compose-plugin aggiornato (o get.docker.com);" >&2
    echo "  su macOS: brew upgrade docker-compose." >&2
    return 1
  fi
}

#: `sg_version_at_least 2.29.1 2.24.4` → 0. Numeri puntati, confrontati campo
#: per campo; `sort -V` non c'è sul `sort` di macOS più vecchio.
sg_version_at_least() {
  local IFS=.
  # shellcheck disable=SC2206
  local a=($1) b=($2) i x y
  for i in 0 1 2; do
    x="${a[$i]:-0}"; y="${b[$i]:-0}"
    [ "$x" -gt "$y" ] && return 0
    [ "$x" -lt "$y" ] && return 1
  done
  return 0
}

#: L'indirizzo di questa macchina sulla LAN, o "". Serve SOLO come ripiego da
#: stampare quando un nome non regge — mai come indirizzo da usare: la CA
#: interna di Caddy non firma per un IP nudo, quindi con l'IP il TLS non
#: funziona e il nome serve comunque. È per la riga di `/etc/hosts` da mettere
#: sull'ALTRA macchina.
#:
#: Rilevato, non assunto: `ipconfig getifaddr` su macOS (che vuole il nome
#: dell'interfaccia, e quello lo chiede a `route`), `ip route get` su Linux e
#: WSL. Mai `hostname -I`, che su una macchina con Docker elenca anche gli
#: indirizzi dei bridge e ne dà uno che nessun altro può raggiungere.
sg_lan_ip() {
  case "$(sg_os)" in
    macos)
      local iface
      iface="$(route -n get 1.1.1.1 2>/dev/null \
               | awk '/interface:/{print $2; exit}')"
      [ -n "$iface" ] && ipconfig getifaddr "$iface" 2>/dev/null || true
      ;;
    linux|wsl)
      #: `src` è l'indirizzo che il kernel userebbe per uscire: quello vero.
      ip route get 1.1.1.1 2>/dev/null \
        | sed -n 's/.*[[:space:]]src[[:space:]]\([0-9.]*\).*/\1/p' | head -1
      ;;
    *) echo "" ;;
  esac
}

#: Un indirizzo https risponde? Stampa `si` | `nome` | `muto` e ritorna 0/1.
#:
#:   si     ha risposto
#:   nome   il nome non si risolve       (curl 6)
#:   muto   si risolve e non risponde    (tutto il resto)
#:
#: Tre esiti e non due, perché sono tre frasi diverse da dire a chi legge — e
#: perché «non risolve» è la sola per cui il rimedio è una riga di `/etc/hosts`
#: e non un container da guardare.
#:
#: `-k`: qui si misura la RAGGIUNGIBILITÀ, non la fiducia nella CA — quella ha
#: già la sua sonda, senza `-k`, alla fine di `fcn-up.sh`.
sg_reaches() {
  local url="$1" rc
  curl -sk -o /dev/null --max-time "${2:-4}" "$url"; rc=$?
  case "$rc" in
    0)  echo si;   return 0 ;;
    6)  echo nome; return 1 ;;
    *)  echo muto; return 1 ;;
  esac
}

#: Le righe «per l'ALTRO computer» della fine di `fcn-up.sh`, dato il nome
#: `.local` di questa macchina e la porta. Stavano nell'heredoc di `fcn-up.sh`;
#: sono qui dal 29 dicembre 2026 perché su WSL dicono un'altra cosa, e dentro
#: un `$( … )` di un heredoc un `case` non si può scrivere (vedi fcn-up.sh).
#:
#: LA SONDA DA DENTRO WSL NON VEDE IL NOME, ED È NORMALE. Misurato sul desktop
#: di casa (classe C, 29 dic): `Desktop-Casa.local` non rispondeva da dentro
#: WSL e dal Mac sì. Il nome lo pubblica Windows via mDNS, e la distribuzione
#: non interroga il risolutore di Windows per i `.local`. Quindi su WSL un «no»
#: della sonda non è un guasto, e la frase lo dice, con il modo di verificarlo
#: dove la verifica vale: da un'altra macchina.
sg_tell_other_computer() {
  local nome="$1" porta="$2" esito ip
  esito="$(sg_reaches "https://${nome}:${porta}/em/v1/health" 4)"
  if [ "$esito" = "si" ]; then
    echo "  Per l'ALTRO computer: https://${nome}:${porta}/em/v1/health"
    echo "      ✔ questo nome risponde DA QUI. Che risponda dall'altra macchina"
    echo "        dipende dal multicast fra i client del vostro access point,"
    echo "        e molti AP di consumo non lo propagano: da qui non lo vedo."
    return 0
  fi
  if [ "$(sg_os)" = "wsl" ]; then
    echo "  Per l'ALTRO computer: https://${nome}:${porta}/em/v1/health"
    echo "      · da dentro WSL questo nome non si risolve, ED È NORMALE: su WSL il"
    echo "        nome sulla rete lo pubblica Windows (mDNS), e la sonda di WSL non"
    echo "        lo vede. Non è un guasto del nodo. Si verifica da un'ALTRA"
    echo "        macchina sulla stessa rete:"
    echo "            curl -k https://${nome}:${porta}/em/v1/health"
    echo "        (o aprendo l'indirizzo nel browser di quella macchina)."
    echo "      Se di là il nome non si risolve, lo si insegna all'altra macchina"
    echo "      con l'indirizzo di WINDOWS (in Windows: ipconfig), non quello che"
    echo "      vede WSL:   <ip di Windows>  ${nome}   → nel suo /etc/hosts"
    return 0
  fi
  echo "  Per l'ALTRO computer: ⚠ \`${nome}\` NON risponde nemmeno da qui"
  if [ "$esito" = "nome" ]; then
    echo "      (il nome non si risolve) — non lo stampo come indirizzo buono."
  else
    echo "      (si risolve ma non risponde) — non lo stampo come indirizzo buono."
  fi
  ip="$(sg_lan_ip)"
  if [ -n "$ip" ]; then
    echo "      Il ripiego è insegnare il nome all'ALTRA macchina, UNA riga:"
    echo "          $ip  ${nome}      → nel suo /etc/hosts"
    echo "        (su Windows: C:\\Windows\\System32\\drivers\\etc\\hosts)"
    echo "      E poi https://${nome}:${porta}/em/v1/health da lì."
    echo "      NON l'IP nudo: la CA interna di Caddy non firma per un IP,"
    echo "      quindi il nome serve comunque — si insegna, non si aggira."
  fi
}

#: L'avviso della CA non fidata, alla fine di `fcn-up.sh`, quando `curl` senza
#: `-k` non passa. Su WSL dice il negozio di WINDOWS e il comando esatto da dare
#: lì: il browser che apre il nodo è di Windows, e `curl` dentro WSL guarda il
#: negozio di Linux — che quindi non dice niente su quello che conta.
sg_tell_ca_untrusted() {
  case "$(sg_os)" in
    wsl)
      echo "  · ⚠ LA CA NON È FIDATA dentro WSL — ma il negozio che conta è quello di"
      echo "      Windows: il browser che apre il nodo è di Windows, e la CA va fidata"
      echo "      nel negozio di WINDOWS. Una volta:"
      echo "        1. qui:  ./fcn-trust-ca.sh   (copia la CA nel tuo profilo di Windows)"
      echo "        2. in Windows, PowerShell come Amministratore:"
      echo "             Import-Certificate -FilePath \"\$env:USERPROFILE\\caddy-em-root.crt\" -CertStoreLocation Cert:\\LocalMachine\\Root"
      echo "        3. chiudi DEL TUTTO il browser e riaprilo."
      echo "      Da qui vedo solo il negozio di WSL, non quello di Windows: se i passi"
      echo "      li hai già fatti, questo avviso torna e non vuol dire niente."
      ;;
    *)
      local dove="su questa macchina"
      case "$(sg_os)" in
        macos)   dove="su questo Mac" ;;
        windows) dove="su questo Windows" ;;
      esac
      echo "  · ⚠ LA CA NON È FIDATA ${dove}: il browser rifiuterà la pagina e"
      echo "      un service worker non si registrerà. Rimedio, UNA volta:  ./fcn-trust-ca.sh"
      echo "      (chiede la password di sistema, per questo non lo faccio io.)"
      ;;
  esac
}

# ════════════════════════════════════════════════════════════════════════════
# ## L'ANNUNCIO SULLA RETE LOCALE (`_stratigraph._tcp`)
#
# Misurato il 4 ottobre 2026: il Pi pubblica con avahi il NOME `fcn.local`, non
# un servizio, e il cercatore di nodi di s3Dgraphy (`tools/node_finder`,
# `dns-sd -B` / `avahi-browse -rpt _stratigraph._tcp`) non lo trovava. Il nodo
# personale (`scripts/personal_node.py --lan`) si annuncia già così; qui lo
# stesso meccanismo per lo stack, e SOLO quando `fcn-up.sh` riceve un host
# primario (cioè è stato aperto «per l'altro computer").
#
# La porta è quella di Caddy (https) e l'API sta sotto `/em`: il TXT lo dice
# (`scheme=https path=/em`), e `node_finder.url_of` lo legge — senza, il
# cercatore avrebbe costruito `http://host:8443`, che non risponde mai.
# Nessuna dipendenza nuova: `dns-sd` c'è su macOS, `avahi-publish` sui Linux
# con avahi (il Pi); senza nessuno dei due si dice e si va avanti.

SG_ANNOUNCE_SERVICE="_stratigraph._tcp"

#: Dove sta il pid dell'annuncio: fuori dal repository, sotto `$HOME` (le prove
#: girano con un `HOME` finto, quindi non possono fermare un annuncio vero), e
#: lo legge `fcn-down.sh`. `SG_ANNOUNCE_PIDFILE` lo sostituisce.
sg_announce_pidfile() { echo "${SG_ANNOUNCE_PIDFILE:-${HOME:-/tmp}/.cache/stratigraph/fcn-announce.pid}"; }

#: Il comando che annuncia, una parola per riga; ritorna 1 (e non stampa
#: niente) se questa macchina non ha né `dns-sd` né `avahi-publish`.
#:   sg_announce_cmd NOME PORTA PERCORSO SCHEMA
sg_announce_cmd() {
  local name="$1" port="$2" path="${3:-/}" scheme="${4:-https}"
  if command -v dns-sd >/dev/null 2>&1; then
    printf '%s\n' dns-sd -R "$name" "$SG_ANNOUNCE_SERVICE" local. "$port" \
      "path=$path" "scheme=$scheme"
  elif command -v avahi-publish >/dev/null 2>&1; then
    printf '%s\n' avahi-publish -s "$name" "$SG_ANNOUNCE_SERVICE" "$port" \
      "path=$path" "scheme=$scheme"
  else
    return 1
  fi
}

#: Ferma l'annuncio acceso da un `fcn-up.sh` precedente (se c'è). Silenzioso
#: quando non c'è niente da fermare; ritorna 0 sempre.
sg_announce_stop() {
  local pf pid
  pf="$(sg_announce_pidfile)"
  [ -f "$pf" ] || return 0
  pid="$(cat "$pf" 2>/dev/null || true)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    echo "· annuncio ${SG_ANNOUNCE_SERVICE} fermato (pid $pid)."
  fi
  rm -f "$pf"
  return 0
}

#: Accende l'annuncio in background e scrive il pid. Stampa una frase in ogni
#: caso: annunciato, o perché no.
#:   sg_announce_start NOME PORTA PERCORSO SCHEMA
sg_announce_start() {
  local cmd=() line pid
  sg_announce_stop >/dev/null
  while IFS= read -r line; do cmd+=("$line"); done < <(sg_announce_cmd "$@" || true)
  if [ "${#cmd[@]}" -eq 0 ]; then
    echo "· nessun annuncio sulla rete locale: questa macchina non ha né dns-sd né"
    echo "  avahi-publish (gli altri ti trovano solo scrivendo l'indirizzo)."
    return 0
  fi
  nohup "${cmd[@]}" >/dev/null 2>&1 &
  pid=$!
  mkdir -p "$(dirname "$(sg_announce_pidfile)")" 2>/dev/null || true
  echo "$pid" > "$(sg_announce_pidfile)"
  echo "· annunciato sulla rete locale come «$1» (${SG_ANNOUNCE_SERVICE}, ${cmd[0]}, pid $pid)."
}

#: IL MOTORE FOTOGRAMMETRICO — acceso di default (E.D., 23 dicembre 2026).
#: Risponde 0 (acceso) a meno che `NODEODM_ENABLED` — dall'ambiente, o
#: dall'ultima riga di `.env.dev` — dica di no con una delle parole che il
#: server stesso legge come «no» (`app/node_health.py::_enabled`: 0, false,
#: no, off). Lo stesso interruttore per due lettori: il server, che dice
#: «spento per scelta», e gli script, che allora non tirano né accendono il
#: contenitore. Va chiamata da `dev-stack/`.
sg_engine_enabled() {
  local v
  v="${NODEODM_ENABLED:-$( [ -f .env.dev ] && grep -E '^NODEODM_ENABLED=' .env.dev | tail -1 | cut -d= -f2- || true )}"
  v="$(printf '%s' "$v" | tr -d "\"' " | tr '[:upper:]' '[:lower:]')"
  case "$v" in
    0|false|no|off) return 1 ;;
    *) return 0 ;;
  esac
}

#: L'INDIRIZZO DEL GEMELLAGGIO (E.D., 27 dicembre 2026, domanda 10). Il server
#: non sa da sé a quale indirizzo un nodo da campo lo raggiungerà: il biglietto
#: (`POST /v1/admin/twinning/ticket`) prende l'URL dalla richiesta o da
#: `EM_TWINNING_URL`, e non lo indovina. Per un nodo ISTITUZIONALE `fcn-up.sh`
#: la scrive in `.fcn-indirizzo.env` con il prefisso dell'API, così il giorno
#: del gemellaggio non dipende da come è arrivata la richiesta.
#:
#:   sg_twinning_url TIPO BASE_PUBBLICA [DETTA]
#:
#: Stampa l'indirizzo da scrivere, o niente: DETTA (dall'ambiente o da
#: `.env.dev`) se c'è — si rispetta; altrimenti BASE_PUBBLICA (`EM_PUBLIC_BASE`,
#: `https://HOST:PORTA/em`) se il TIPO è `institutional`; per ogni altro tipo
#: niente, perché un campo o un banco personale non emettono biglietti.
sg_twinning_url() {
  local kind told
  kind="$(printf '%s' "${1:-}" | tr -d "\"' " | tr '[:upper:]' '[:lower:]')"
  told="$(printf '%s' "${3:-}" | tr -d "\"' ")"
  if [ -n "$told" ]; then
    printf '%s\n' "$told"
  elif [ "$kind" = "institutional" ] && [ -n "${2:-}" ]; then
    printf '%s\n' "${2%/}"
  fi
}

#: IL NOME DELLA RETE IN PIÙ (29 dicembre 2026, MICRO «la rete in più»).
#: `EM_STRATIFIELD_EXTRA_NETWORK` dall'ambiente o dall'ultima riga di
#: `.env.dev`, con un eventuale commento in coda e le virgolette tolti. Stampa
#: niente se è vuota. Un posto solo che la legge: `fcn-up.sh` per decidere se
#: aggiungere `docker-compose.extra-network.yml`, `sg_connect_extra_network`
#: per il collegamento. Va chiamata da `dev-stack/`.
sg_extra_network_name() {
  local net="${EM_STRATIFIELD_EXTRA_NETWORK:-$( [ -f .env.dev ] && grep -E '^EM_STRATIFIELD_EXTRA_NETWORK=' .env.dev | tail -1 | cut -d= -f2- || true )}"
  printf '%s' "$net" | sed 's/[[:space:]]*#.*$//' | tr -d "\"' "
}

#: UNA RETE IN PIÙ PER STRATIFIELD (E.D., 29 dicembre 2026, dal nodo di classe C).
#: Il backend del diario di ARC ascolta solo su `127.0.0.1:5011` dell'host, e
#: lì `host.docker.internal` non arriva: `em-dev-stratifield` lo raggiunge
#: entrando nella rete del progetto compose di ARC (`stratigraph-diario_default`)
#: e chiamandolo per nome, `http://stratigraph-diario-backend-1:5000`. Un
#: `docker network connect` dato a mano sparisce a ogni ricreazione del
#: contenitore; questa funzione lo ridà a ogni `fcn-up.sh`.
#:
#:   sg_connect_extra_network CONTENITORE [RETE]
#:
#: RETE, se manca, è `EM_STRATIFIELD_EXTRA_NETWORK` dall'ambiente o dall'ultima
#: riga di `.env.dev`. Vuota → non fa niente e non dice niente: è la pila di
#: prima. Rete che non c'è (ARC spento o mai installato) → lo dice e risponde
#: 0, perché il resto del nodo è acceso e sta bene. Contenitore già collegato →
#: lo dice e non tocca niente. Risponde 1 solo se il `connect` stesso fallisce.
#: Va chiamata da `dev-stack/`.
sg_connect_extra_network() {
  local box="${1:-}" net="${2:-}"
  [ -n "$net" ] || net="$(sg_extra_network_name)"
  [ -n "$net" ] && [ -n "$box" ] || return 0
  if ! docker network inspect "$net" >/dev/null 2>&1; then
    echo "· $box: la rete $net non c'è (il progetto compose che la crea è spento?)." >&2
    echo "    Quando c'è:  docker network connect $net $box" >&2
    return 0
  fi
  if ! docker container inspect "$box" >/dev/null 2>&1; then
    echo "· $box non c'è: non lo collego alla rete $net." >&2
    return 0
  fi
  if docker container inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$box" 2>/dev/null \
       | tr ' ' '\n' | grep -qx "$net"; then
    echo "· $box è già sulla rete $net"
    return 0
  fi
  if docker network connect "$net" "$box" >/dev/null 2>&1; then
    echo "· $box collegato alla rete $net (EM_STRATIFIELD_EXTRA_NETWORK)"
    return 0
  fi
  echo "⚠ non ho potuto collegare $box alla rete $net. A mano:" >&2
  echo "    docker network connect $net $box" >&2
  return 1
}
