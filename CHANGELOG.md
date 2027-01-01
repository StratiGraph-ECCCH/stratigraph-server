# Changelog — stratigraph-server

Le voci nuove in cima. Il numero di versione lo mette il bump, non questo file.

## Unreleased

### Da sapere prima di aggiornare (resta collegato, 1 gen 2027)

- **Il realm di un nodo già montato non cambia da solo** (si importa una volta): dopo
  l'aggiornamento, `python -m app.stay_logged_in --apply` nel container del server. Per la
  strada di ORCID Keycloak va ricreato col jar `em-remember.jar` nella cartella `providers`,
  **senza nessuna funzione d'anteprima** (la pila lo fa al prossimo `fcn-up.sh`), e poi si
  rilancia lo stesso comando; senza il jar la casella vale per la password soltanto. Comandi
  per il Mac, per il campo e per il nodo CNR in `dev-stack/keycloak/README.md`.

### Da sapere prima di aggiornare a 1.6.0.dev183

- La libreria è `s3dgraphy 1.6.0.dev253` (dalla dev247, saltando la dev252: valgono le note
  di tutte e due).
- **Alla prima apertura dopo l'aggiornamento ogni stanza con dei nodi si legge una volta**:
  si converte se ha dati in forma vecchia e ne si calcola il verdetto, che si scrive
  nell'intestazione del documento (`header.room_form`). Una conversione si salva subito; il
  verdetto da solo va nello store col prossimo salvataggio della stanza, e una stanza che
  nessuno scrive lo ricalcola una volta dopo ogni riavvio. Misurato sul Mac: 2.562
  nodi con 388 chiavi da spostare, 0,9 s; un documento già convertito col suo verdetto, 1 ms.
- **Il Turtle di `/v1/export-ttl` va letto con s3dgraphy 1.6.0.dev252 o successiva**, e lo
  dice in testa.

### Da sapere prima di aggiornare a 1.6.0.dev181

- **Fare un backup prima** (Postgres e la cartella dei dati delle stanze). Al primo avvio
  i permessi passano dai file a Postgres in una transazione sola, riletti e confrontati;
  i file restano al loro posto, ed `EM_PERMISSIONS_STORE=files` è il ritorno.
- **La verifica del deposito parte da sola** dopo l'avvio: rilegge con calma i byte e ne
  controlla l'impronta. Si regola con le variabili `EM_STORE_CHECK*`.
- La libreria è `s3dgraphy 1.6.0.dev247`.

### Cambiato

- **Il nome di ORCID viaggia come proposta** (1 gen 2027, MICRO «il nome che viaggia come proposta», decisione di E.D. delle 18:11, risposta alla domanda 1 del referto di MICRO-angolo-5, che lo metteva dopo il 21 gennaio). Misurato prima, su 22206ea: il nome non viaggiava; se una persona lo correggeva su orcid.org, il campo la chiamava come prima finché il gestore non lo riscriveva, e la ragione resta intera: sul campo il cognome è la chiave dell'ingresso col nome. Adesso la riga della persona che viaggia porta, per chi ha il nome scritto da ORCID, `orcid_name: {value, at, from}` (`app/travelling.py` §5; al centro `name_at` dice quando ORCID l'ha scritto). Il campo lo prende dalla risposta della riconciliazione e di ogni giro, e dal pacchetto, **come proposta** accanto al nome in uso (`Person.name_proposal*`), mai al suo posto; la porta dell'istituzionale lo ignora. Il gestore vede in `GET /v1/admin/people` `name_proposal` con `door` (le parole che apriranno la porta e quelle che smettono, calcolate con la regola dell'ingresso) e `same_name` (il codice dell'ingresso, riusato, con le persone del nodo nel cui nome stanno le parole nuove), e decide con `POST /v1/admin/people/{orcid}/name-proposal`: `accept` col nome rimandato come letto (409 `name_not_as_proposed` se è un altro; con un omonimo serve `same_name: true`, altrimenti 409 `same_name`), o `leave`. Accettato, il nome è di ORCID (`name_from: orcid`, nessuna terza provenienza) e si entra col cognome nuovo; chi è già dentro resta dentro. Lasciata, il nodo ricorda il nome lasciato sulla persona (`name_left`) e la stessa proposta non torna a nessun giro: torna solo un nome diverso. Nella console: Persone → la persona → Profilo, con la frase della porta, gli omonimi e la spunta «l'ho letto». `GET /v1/me/profile` porta `name_proposal` (`{name, current, source, from, at, arrived_at, waiting}` o `null`) per «Il mio account qui» di EMStudio. La busta resta alla versione 1: la versione pubblicata v1.6.0-dev.182 importa il pacchetto e tiene il suo nome, il codice di subito prima prende le righe ignorando `orcid_name` (provati in un processo loro). 12 prove nuove (`tests/test_il_nome_che_viaggia_come_proposta.py`), tutte rosse sul codice di prima. REST-API, NODE-ADMIN-API, SYNC-FIELD-TO-CLOUD.

- **La sessione che si rinnova anche dopo il cambio password** (1 gen 2027, MICRO, decisione di E.D. delle 18:11, risposta alla domanda 2 del referto di MICRO-angolo-4). Misurato prima, su b008e2c: `POST /v1/me/password` apriva una sessione nuova col client del nodo su ogni nodo che dà password sue, ma `refresh_at` c'era solo sul nodo da campo e `POST /v1/field-sign-in/refresh` rispondeva 409 («only a field node opens sessions by name») altrove — chiusura del commit dece948, 29 dicembre; la console, senza `refresh_at`, buttava il gettone di rinnovo. In Chrome, sul nodo personale, dopo il cambio nessun rinnovo, nessun avviso, e il primo passo oltre la durata del gettone falliva in silenzio. Adesso **il rinnovo vale su ogni nodo che dà password sue** — campo, personale, nodo non dichiarato, e l'utente di collaudo su un istituzionale — con la regola che c'era (`node_kind.gives_field_passwords`, più gli utenti di collaudo): `refresh_at` c'è sempre nella risposta del cambio. Su un istituzionale la persona si legge dal gettone che il realm ha appena dato al nodo (`field_entry.token_claims`), mai da quello che manda chi chiede: chi non è di collaudo ha 409 e nessun gettone; senza nessun utente di collaudo il nodo risponde 409 senza chiedere niente al realm. L'ingresso col nome resta del solo nodo da campo. 15 prove nuove (`tests/test_la_sessione_dopo_il_cambio_password.py`, una in Chrome senza testa sulla pagina vera di un nodo personale: il gettone dopo il cambio vale 20 s, la pagina rinnova e il passo dopo 25 s passa); una prova dell'angolo-4 aggiornata alla regola nuova. REST-API, README.

- **«Log in» in tutta la console, e un consiglio del preflight** (1 gen 2027, MICRO «le parole e un consiglio», proposte dei referti di MICRO-angolo-1 e -2 approvate da E.D.: «si seguono le vostre proposte»). I tre verbi: «Verifica la firma» / «Verify the signature» per ORCID da soli, «Accedi» / «Log in» per il nodo, «Entra» / «Enter» per la stanza. Misurato prima, su b073a66: la porta diceva già «Accedi» e «Log in», il resto della console inglese diceva «Sign in», «sign-in», «signed in» e «Sign out» in 39 frasi, e due a mano (`console.js`, la vetrina). Adesso la console inglese dice «Log in» e «Log out» ovunque (39 frasi, più le due scritte a mano, che ora passano da `t()` o sono cambiate). **Fuori posto, sistemati:** la console italiana chiamava «Firma» l'accesso al nodo (il pulsante di ripiego `action.signin`, il cancello, le righe del realm, «Rifirma», «non firmato», «Sei firmato») e usava «entrare» per il nodo (il reset del pannello Campo, il nome della cartolina, la pagina dell'iscrizione con «Entra adesso», la password del gestore, l'iD non verificato): 21 frasi ora dicono «Accedi», «accesso», «accede». Lo stesso nelle frasi italiane del nodo (`field_entry`, `trial`, `access_requests`, `my_account`, la password cambiata: «si entra con ORCID» → «si accede con ORCID»). Nelle frasi inglesi del nodo che arrivano alle persone (risposte REST, carta, frasi dell'ingresso col nome, iscrizione, richieste d'accesso, righe del preflight, `app.stay_logged_in`, `dev-stack/offline-password.sh`) «sign in» → «log in»; restano com'erano le descrizioni di OpenAPI (`summary`, per chi programma), i nomi di rotte e campi (`/v1/field-sign-in`, `sign_in`), la riga `FIELD SIGN-IN` del preflight e Windows. La frase del realm per un iD non accreditato dice «then log in again» nei tre file del realm (il realm vivo cambia solo a un nuovo import). Le lingue dei partner restano vuote. **Il consiglio:** su un nodo da campo o istituzionale con «Chi gestisce questo nodo» vuota, il preflight scrive `preflight: advice — Nobody has written who manages this node…` in tutti e due gli esiti, mai come rifiuto e senza cambiare l'uscita (`preflight.advice`, letto dalla stessa cartella del registro, `node_card.managed_by_on_disk`); il controllo del tipo di nodo nella console dice `no-manager` a livello `info`, come il nome che manca, e sparisce appena la riga è salvata. Sul campo la frase aggiunge che il «non sei in elenco» dell'ingresso col nome resta senza rimando. Sul personale niente. 15 prove nuove (`tests/test_le_parole_e_un_consiglio.py`, una col preflight vero in un sottoprocesso, anche su un nodo che non parte); sei prove aggiornate alle parole nuove. Batteria 3023 verdi, 6 saltate, 0 rosse. NODE-CONSOLE (i tre verbi, il consiglio), NODE-MAINTAINER (la riga del gestore fra le cose del primo giorno, il consiglio del preflight, il testo portato a «log in»).

- **L'autenticatore di «Resta collegato» è in Java, e Keycloak non chiede più una funzione d'anteprima** (1 gen 2027, MICRO «l'autenticatore in Java», decisione di E.D. delle 15:38: la via stabile, a chi amministra un nodo si chiede un file e non una funzione in prova). Misurato prima sul Mac: nessun JDK (`java`, `javac` rispondono «Unable to locate a Java Runtime»), niente Maven né Gradle; l'immagine di Keycloak 24.0.4 porta solo il JRE 17.0.11. `dev-stack/keycloak/providers/em-remember.jar` contiene adesso due classi Java (`org.stratigraph.keycloak.EmRememberAuthenticator` e la sua fabbrica, id `em-remember`), con lo stesso comportamento: senza `em_remember=1` o con la casella spenta nel realm non fa niente, non legge persone, non decide chi entra. Il jar lo fa `build_em_remember.py` in Docker, senza niente installato: `javac --release 17` da `eclipse-temurin:17.0.11_9-jdk` fissato per impronta, contro i jar di Keycloak presi dall'immagine 24.0.4, archivio con date e ordine fissi e l'impronta di ogni sorgente dentro; due costruzioni danno lo stesso jar byte per byte (`--verify`), e una prova senza Java controlla le impronte (`--check`). La pila e il componente OpenShift tornano senza `--features=scripts`. `python -m app.stay_logged_in` conosce il nome nuovo, e se in un flusso trova il passo in JavaScript della prima versione lo toglie e mette quello in Java. Provato su un Keycloak 24.0.4 usa-e-getta senza funzione d'anteprima: il jar si carica, `dev-stack/smoke_resta_collegato.py --chrome` tutto verde (con la password e con ORCID, in un Chrome vero chiuso e riaperto); tolto il jar il passo stacca il flusso e ORCID entra con sessione corta, rimesso lo riaggancia e la sessione torna ricordata. Prove di angolo-6 verdi (cambiate solo quelle che guardavano dentro il jar o la funzione d'anteprima); 14 prove nuove in `tests/test_l_autenticatore_in_java.py` (una ricompila in Docker e confronta byte per byte, con `EM_TEST_JAVA_BUILD=1`). Sul Mac niente di vivo toccato: Keycloak non ricreato, passo non rilanciato; il comando per quando lo si ricrea, col realm reso per 192.168.1.214, è nel README del realm. Batteria 3008 verdi, 6 saltate, 0 rosse. README del realm, README di OpenShift, REST-API, NODE-MAINTAINER

- **La persona che viaggia: lingua e immagine fra centro e campo** (1 gen 2027, MICRO-angolo-5, dallo studio «chi sono e dove lavoro»; E.D., 12:44: dentro lo scope del 21 gennaio). Misurato prima: il pacchetto firmato delle persone portava iD, nome, profilo proposto, attestazione e gruppi; lingua e immagine dell'angolo-4 restavano sul nodo dove la persona le aveva scelte, e togliere l'immagine non lasciava una data. Adesso (`app/travelling.py`) lingua e immagine viaggiano **nella stessa busta firmata e con la stessa lista di fiducia**: nel pacchetto (andata col biglietto o con l'esportazione, ritorno con l'esportazione dal campo; i byte delle immagini dopo le persone, 4 MB al massimo) e nella busta della riconciliazione (`POST /v1/sync/people`: il campo manda `travel` e `travel_ids`, l'istituzionale risponde con le sue righe e con le immagini che aspetta), che il campo chiama anche in coda a ogni giro automatico e del gemellaggio, e a mano con **`POST /v1/admin/people/travel`** (`GET` per l'ultimo viaggio con ciascun pari). **Vince l'ultimo cambio della persona**, con data e nodo d'origine (`lang_from`, `picture_from`); a pari data il nome del nodo, uguale sui due lati. Il gestore che toglie un'immagine lo fa sul suo nodo (`picture_by: manager`): lì ferma le immagini più vecchie che arrivano, e il gesto non viaggia. Il nome tiene le regole di `name_from` e non viaggia sopra quello scritto qui. **L'orologio**: chi riceve riporta le date al suo con la `made_at` della busta (sotto 2 s non conta); un cambio scritto prima che la macchina ripartisse (`boot_id` cambiato) va come `clock: "unknown"`, datato all'arrivo, e lo si dice nel resoconto e nel registro (`clock: not_known`). **L'immagine passa per ultima**, una per richiesta (`POST /v1/sync/people/picture`, firmata nei due versi), provata sull'impronta e sul quadrato di 256 px, mai ricodificata; una linea che cade lascia scritto il resto e l'immagine arriva al giro dopo (`picture.arriving` nel profilo, e una riga nella console). **Togliere viaggia quanto mettere**: resta una data senza impronta. Password, gettoni ed e-mail restano a casa: la prova controlla ogni chiave del pacchetto e della busta. La busta resta alla versione 1: **il codice di v1.6.0-dev.182 importa il pacchetto nuovo ignorando i campi nuovi** (provato in una prova, in un processo suo), e un istituzionale di prima risponde senza righe (`old_peer`, con la frase; il resto del giro si fa). Nel registro degli eventi `person.lang_arrived`, `person.picture_arrived`, `person.picture_removed` con `origin`, mai i byte. 18 prove nuove (`tests/test_la_persona_che_viaggia.py`); prova su due nodi veri in HTTP. REST-API, NODE-ADMIN-API, README aggiornati.
- **Il mio account qui: i propri dati e la propria password** (1 gen 2027, MICRO-angolo-4, dallo studio «chi sono e dove lavoro»; E.D., 12:44: dentro lo scope del 21 gennaio). Misurato prima: la password la cambiava solo il gestore (`POST /v1/admin/people/{orcid}/password`) o la persona alla prima volta (`/v1/enrol`, `must_choose`); nome, lingua e immagine non erano dati della persona. Adesso **`GET, PATCH /v1/me/profile`**: il nome si legge, con la frase che dice da dove viene e chi lo cambia (`name_from`: quello di ORCID si cambia su orcid.org, quello scritto dal gestore lo cambia il gestore; un nome diverso è `409 name_from_orcid` o `name_by_manager`); la lingua è della persona, una delle lingue della console, con la data. **L'immagine** (`PUT, GET, DELETE /v1/me/picture`, `GET /v1/people/{orcid}/picture`): PNG, JPEG o WebP riconosciuti dai primi byte, 1 MB al massimo in arrivo, oltre 40 milioni di pixel rifiutata prima di aprirla; il nodo la **ricodifica** sempre in un JPEG quadrato di 256 px, raddrizzato, senza un solo metadato (via EXIF e posizione); la legge chi ha un gettone di quel nodo, mai pubblica, mai sulla carta; si toglie con un gesto; il gestore può toglierla e non metterla (`DELETE /v1/admin/people/{orcid}/picture`), e una persona tolta la perde. File accanto al registro (`pictures/<iD>.jpg`). **La password** (`POST /v1/me/password`) dove il nodo dà password sue (campo e personali) o all'utente di collaudo: chiede quella attuale, usa il minimo dichiarato e **la stessa attesa dell'ingresso col nome** (una password attuale sbagliata conta là, un'attesa nata là vale qui); cambiata, tutte le sessioni della persona si chiudono e chi l'ha cambiata riceve una sessione nuova. Tutti i no con `reason`, `it`, `en`. `capabilities` dice `my_account`, `my_account_picture`, `my_account_password`. La pagina **«Le tue stanze»** mostra sotto le stanze **«Il mio account qui»**: iniziali o immagine, nome e profilo con la frase sulla provenienza, la lingua (proposta alla pagina, decide chi legge), l'immagine, «Cambia password», «Esci dal nodo». Nel registro degli eventi `person.lang_set`, `person.picture_set`, `person.picture_removed`, `person.password_changed`, mai una password né l'immagine. 28 prove nuove (`tests/test_il_mio_account_qui.py`, due in Chrome senza testa sulla pagina vera: lingua, immagine e password cambiate, la password vecchia rifiutata e la nuova accolta, in italiano e in inglese); prova con curl su un nodo da campo temporaneo con la Keycloak della pila. REST-API, NODE-ADMIN-API, README aggiornati.

- **Chiedere l'accesso a un nodo istituzionale** (1 gen 2027, MICRO-angolo-3, dallo studio «chi sono e dove lavoro»; E.D., 12:44: dentro lo scope del 21 gennaio). Misurato prima: sul realm che il nodo spedisce (flusso `em accredited first login`: «detect existing user» + «automatically link», nessun «create user») un iD senza account in Keycloak **non riceve gettoni**: Keycloak lo ferma con la frase del realm e il server non lo vede mai. Un iD con un account nel realm e fuori dal registro del nodo entra: `/v1/whoami` lo scrive nel registro (`added_at_sign_in`), dice `accredited: false`, e la persona ha un gettone valido e nessuna stanza, senza nessuna strada verso il gestore. Adesso **`/v1/whoami` dice `enrolled`**; chi non è iscritto, entrato con ORCID, può lasciare **una** richiesta (`GET, POST, DELETE /v1/access-request`): l'iD e il nome che ORCID ha verificato, due righe sue (500 caratteri), la data; mai anonima (`403 not_orcid` con la password del nodo); una per persona; 50 in attesa al massimo sul nodo (`429 full`); solo istituzionali, **spenta di fabbrica**, accesa dal gestore; la carta dice `access_requests: {on}`, senza numeri. Il gestore la trova in **Persone, in cima** («Richieste d'accesso · n»): «Accogli» scegliendo il profilo (lo stesso atto di aggiungere la persona in Persone, con l'account Keycloak), oppure «Chiudi» con una riga facoltativa che la persona legge; le stanze restano una decisione a parte. Chi ha chiesto legge lo stato («in attesa», «accolta», «chiusa», «ritirata») sulla pagina «Le tue stanze» e può ritirarla. **Dati personali**: la pagina dice chi la legge e quanto si tiene; in attesa si cancella dopo 90 giorni, con un esito dopo 30; il registro degli eventi tiene iD, data ed esito, mai il testo (`access_request.asked`, `.accepted`, `.closed`, `.withdrawn`, `.deleted`, `access_requests.switched`). Tutte le frasi in italiano e in inglese (`reason`, `it`, `en`). 27 prove nuove (`tests/test_chiedere_l_accesso.py`, due in Chrome senza testa guidato in tempo vero: la persona chiede dalla console, la gestrice accoglie da Persone, lei vede l'esito e la stanza che le è stata data, in italiano e in inglese). **Resta da decidere** (referto): come chiede chi non ha un account nel realm. REST-API e NODE-ADMIN-API aggiornati.

- **Resta collegato su questo computer** (1 gen 2027, MICRO-angolo-6, decisione di E.D. delle 13:55: «mi sto deloggando su una macchina con un browser che sto usando io»). Misurato prima su Keycloak 24.0.4: il realm non dichiarava niente sulle sessioni, quindi valevano i valori di fabbrica (30 minuti senza attività, 10 ore al massimo, «Remember me» spento), e il cookie della sessione spariva col browser; accesa, la casella non passava per ORCID; `reset-password` non chiudeva le sessioni aperte. Adesso la pagina d'accesso del realm ha la casella, **vuota di fabbrica**: «Resta collegato su questo computer — spuntala solo su un computer tuo» / «Stay logged in on this computer — tick it only on a computer of your own» (Keycloak 24 disegna un'etichetta sola, la riga sta lì dentro). Con la spunta la sessione dura **14 giorni** anche a browser chiuso; senza, tutto come prima; i gettoni d'accesso durano quanto prima (900 s su `em-console`), il refresh token quanto la sessione. **Chi entra con ORCID**: la porta mette la casella prima del passaggio e, spuntata, aggiunge `em_remember=1`; un autenticatore di poche righe in JavaScript (`dev-stack/keycloak/providers/em-remember.jar`, sorgenti accanto, rifatto byte per byte da `build_em_remember.py`), nel flusso che il realm fa girare dopo ogni accesso con ORCID, la porta alla sessione. Serve la funzione d'anteprima `scripts` di Keycloak: la pila e il componente OpenShift la accendono e montano il jar. Il flusso **non** sta nel file del realm (misurato: importato senza il jar rompe ogni accesso con ORCID): lo aggancia **`python -m app.stay_logged_in --apply`**, il passo ripetibile che porta l'impostazione su un realm che esiste senza toccare persone né password, solo dove l'autenticatore c'è, e lo stacca se manca. «Esci» cancella il ricordo su quel browser; una password cambiata dal nodo e una persona tolta chiudono **tutte** le sue sessioni (`keycloak_admin.end_sessions`, dopo `set_password`, `set_enabled(False)` e la password tolta di un utente di collaudo). La carta dice `sign_in.remember_days` e `sign_in.remember_orcid`, `/v1/auth-config` dice `remember_days` e `remember_param`; la ricevuta del gemellaggio non cambia; l'ingresso col nome sul campo resta com'è; le otto ore di «Apri con EMStudio» sono del nodo e non cambiano. La porta della console mostra la casella sotto «Accedi con ORCID» quando il nodo la dichiara. 30 prove nuove (`tests/test_resta_collegato.py`, tre in Chrome senza testa sulla console vera, in italiano e in inglese); `dev-stack/smoke_resta_collegato.py` su un Keycloak usa-e-getta, con un Chrome vero chiuso e riaperto. REST-API, README del realm, README di OpenShift aggiornati.

- **Le frasi dell'accesso sul nodo da campo, e l'attesa che cresce** (1 gen 2027, MICRO-angolo-2, dallo studio «chi sono e dove lavoro»; **cambia una regola del 29 dicembre**, confermato da E.D. il 1 gennaio alle 12:44, l'attesa decisa alle 13:38). Misurato prima: `POST /v1/field-sign-in` rispondeva con la stessa frase (`NOT_RIGHT`), lo stesso 401 e circa lo stesso tempo (una prova a vuoto su Keycloak) a un nome fuori elenco, a un iD sbagliato e a una password sbagliata, e un utente senza password qui riceveva la stessa frase; dieci errori con le stesse parole fermavano quelle parole per un quarto d'ora, in memoria. Adesso ogni esito porta **`reason`** per le macchine e la frase in **`it`** e **`en`** (in `detail` l'inglese, dove i client di prima la leggevano): `not_listed` (con la riga `managed_by` della carta, se c'è), `wrong_password`, `first_time` (in elenco e senza password qui; `card_code` dice se lo aspetta il codice della cartolina), `must_choose` (come prima), `too_many` e `same_name`; stati e chiavi di prima restano, la prova a vuoto su Keycloak è tolta. La distinzione la fa il nodo sul suo registro; con due omonimi nessun nome e nessun iD a schermo. **L'attesa è per persona**, dalla quinta password sbagliata: 30 s, poi 1, 2, 5 minuti, e lì resta; la risposta dice i secondi (`retry_after`, `Retry-After`); una password giusta azzera; chi è dentro resta dentro; mai la chiusura. Il pannello **Campo** mostra in cima chi aspetta, con «Togli l'attesa» (`GET /v1/admin/field/waits`, `DELETE /v1/admin/field/waits/{orcid}`, operatori; `person.field_wait` e `person.field_wait_lifted` nel registro degli eventi). La porta della console mostra la frase del nodo nella sua lingua (la chiave `porta.name.notRight` è uscita). L'istituzionale non cambia. La testa di `app/field_entry.py` e le prove del 29 dicembre riscritte con la data e la ragione; 22 prove nuove (`tests/test_le_frasi_dell_accesso.py`, una in Chrome senza testa sulla console vera, in italiano e in inglese); prova con curl e in Chrome su un nodo da campo vero con la Keycloak della pila. REST-API, NODE-ADMIN-API, README aggiornati.

- **La carta del nodo dice di chi è figlio e chi lo gestisce** (1 gen 2027, MICRO-angolo-1, dallo studio «chi sono e dove lavoro»). Misurato prima: `GET /v1/node` portava `kind`, `name`, `sign_in`, `trial`, `field_passwords` e niente del genitore né del gestore, anche su un campo gemellato. Adesso la carta porta **`parent`**, il nome che l'istituzionale si dà (quello con cui firma il biglietto), letto dal gemellaggio accettato; vuoto senza gemellaggio o a campagna finita; con due istituzionali, il più recente; solo il nome, nessuna chiave né indirizzo. E **`managed_by`**, una riga libera scritta dal gestore nella console (Salute del nodo, «Chi gestisce questo nodo», con accanto la frase che la carta è pubblica e la legge chiunque), vuota di fabbrica e mai riempita con gli operatori del registro; `GET, PUT /v1/admin/node-card`, operatori, al massimo 160 caratteri, nel registro degli eventi (`node.managed_by_set`). **I verbi sulla porta**: il pulsante del modulo col nome dice «Accedi» e non più «Entra» («Accedi» è del nodo, «Entra» della stanza, E.D. 25 dicembre); la seconda via resta «Accedi con l'account del nodo»; in inglese la porta dice «Log in» in tutte e quattro le frasi. 15 prove nuove (`tests/test_la_carta_del_nodo_dice_genitore_e_gestore.py`, una in Chrome senza testa sulla console vera), riscritte quelle dei due pulsanti. REST-API, NODE-ADMIN-API, NODE-CONSOLE aggiornati.

- **Il manuale del manutentore del nodo** (1 gen 2027, MICRO; E.D.: «servirà un manuale per il manutentore del nodo, proprio mirato»). `docs/NODE-MAINTAINER.md`, in inglese, per chi tiene in piedi un nodo senza conoscerne il codice: i tre tipi, quale porta ha ogni nodo (ORCID sull'istituzionale, cognome e password sul campo, il codice d'iscrizione e le cartoline col QR), il nodo da campo che non parla con ORCID per mestiere, gli utenti di collaudo e l'avviso rosso, il gemellaggio col biglietto e la ricevuta, che cosa viaggia e in che ordine (gli accessi per primi), le poche cose da guardare (preflight, carta, salute del nodo e spazio, lista di fiducia, chi ha le chiavi) e i quattro guasti che capitano davvero; rimanda agli altri documenti invece di ripeterli. Registrato in `docs/index.md`. Nessun codice.

- **Gli utenti di collaudo, al posto del modo collaudo** (1 gen 2027, MICRO; decisione di E.D. del 1 gennaio: «il modo collaudo potrebbe essere un'arma a doppio taglio… creerei degli utenti di collaudo più che un modo collaudo, che questo forse è più semplice da disabilitare»). **Da sapere prima di aggiornare: `EM_NODE_TRIAL` non fa più niente.** Non apre nessuna porta e non dichiara niente; se c'è ancora, il preflight (`EM_NODE_TRIAL IS SET AND DOES NOTHING`) e la console (controllo `trial-var-retired`) dicono di toglierla. Un nodo che l'aveva accesa, anche il nodo istituzionale vero, torna da solo un nodo normale del suo tipo; un Pi che la usava per la porta la perde e deve segnare le persone. Misurato prima: un nodo con gli interruttori accesi e zero persone di prova gridava lo stesso; un nodo con due persone di prova create e poi gli interruttori spenti taceva (carta `{"on": false}`, nessun controllo, nessuna riga nel preflight) mentre le persone restavano nel registro. Adesso **un segno sulla persona**: `POST /v1/admin/people/{orcid}/trial` con un perché (`why`) e la conferma esplicita (`i_confirm_trial_user: true`), operatori, nel registro degli eventi (`person.trial_marked`); `DELETE …/trial` lo toglie (`person.trial_unmarked`) e, su un istituzionale, toglie anche la password dall'account Keycloak. Un iD di prova è utente di collaudo per definizione. Tre conseguenze: la password corta (4 caratteri) è della persona su ogni nodo; su un istituzionale la porta della password si apre per gli utenti di collaudo soltanto (via `trial` di `password_way`) e per tutti gli altri la regola del 19 dicembre resta; il nodo li **conta** e lo dice sulla carta (`trial: {on, count, by, it, en, password_door?}`, il numero e mai i nomi), in `/v1/auth-config` (`trial`), nel `host_info` di ogni stanza (`trial`), nel preflight (`TRIAL USERS: n active`) e nella console, con un avviso fisso grosso e rosso sotto la barra, il controllo `trial-users` e, in Persone, l'etichetta, il filtro e la linguetta «Utente di collaudo». `GET /v1/admin/people` dice `trial_user`, `trial` e `password_min_length` per ogni persona, e `trial_users`. Sostituisce l'«istituzionale di prova» della mattina (`node_kind.trial_password_door` tolto, `trial.password_door` ora vuol dire «istituzionale con utenti di collaudo»). `EM_ALLOW_TEST_PEOPLE` resta com'è e un istituzionale continua a rifiutare gli iD finti: sul Pi gli utenti di collaudo sono persone vere col loro iD. 23 prove nuove (`tests/test_gli_utenti_di_collaudo.py`, due in Chrome senza testa sulla console vera); batteria 2853 verdi, 6 saltate, 0 rosse; riscritte le prove della porta del Pi e del modo collaudo. REST-API, NODE-ADMIN-API, NODE-CONSOLE, ROLES-AND-USERS, DEPLOYMENT, il README di `deploy/openshift` e il dev-stack aggiornati.

- **I ruoli che seguono le persone, e la corsia degli accessi** (1 gen 2027, MICRO; decisione di E.D. del 1 gennaio: «aggiornare i ruoli sull'istituzionale se sul campo vengono modificati… potrebbero viaggiare con una certa priorità»). Misurato prima: un ruolo cambiato sul nodo che manda (redattore → lettore, o all'incontrario) restava com'era su chi riceve, e `people` non diceva niente; la provenienza (`acl.arrived`) cadeva col cambio di ruolo della stanza ma **non con l'invito** (`POST /v1/join`), e col ruolo che segue il giro dopo avrebbe annullato l'invito; le persone viaggiavano solo dentro la busta della stanza, dopo i byte — un byte che non passava fermava anche l'accesso — e dietro il 409 di una stanza con qualcuno dentro (dove la fusione delle persone avveniva comunque, ma il mittente vedeva solo il rifiuto). Adesso **i ruoli seguono**: un membro il cui ruolo è arrivato da chi manda, e che nessuno qui ha toccato, prende il ruolo che chi manda dichiara, in salita e in discesa (`people.role_changed`, `{orcid, before, after}`); un ruolo dato qui o di prima del 1 gennaio resta e si dice (`kept`, con `role_here` e `role_there`); il proprietario non cambia mai; chi è tolto qui non rientra. L'invito fa cadere la provenienza. **La corsia degli accessi**: `POST /v1/sync/access` (parola `stratigraph-sync-access`) porta solo le persone di una o più stanze; il guidatore la manda all'inizio di ogni giro, prima dei byte, in ogni modo, e il giro automatico anche fuori dalla finestra (`mode: access`); nel ritiro è il passo `access` di `POST /v1/sync/pull`, il primo. Non rifiuta con qualcuno nella stanza, non crea stanze (`missing`), usa la stessa firma, la stessa lista di fiducia, la stessa fine campagna e la stessa `_merge_people`. La stanza continua a portare le persone: un pari più vecchio (404) le riceve come prima (`access.old_peer`), e una corsia che non passa non ferma il giro. Il resoconto della consegna ha `access`, quello del ritiro `pull.access`. 24 prove nuove (`tests/test_i_ruoli_che_seguono_e_la_corsia_degli_accessi.py`). REST-API, SYNC-FIELD-TO-CLOUD, NODE-ADMIN-API aggiornati.
- **Due pulsanti uguali sulla porta del nodo** (1 gen 2027, MICRO; E.D.: «non capisco qua che differenza c'è tra Entra ed Accedi»). Misurato prima, nel browser vero: su un nodo con l'ingresso col nome (`field_sign_in`) e senza ORCID (`orcid_idp` vuoto o `orcid_idp_ready: false`) la porta mostrava «Entra» e «Accedi», tutti e due `porta-main`, 52 px, peso 600. Adesso la via del realm non si chiama mai «Accedi» da sola ma «Accedi con l'account del nodo» (`porta.account`, italiano e inglese; `porta.signin` tolta); dove c'è il modulo col nome «Entra» è il solo pulsante grosso e l'account del nodo scende in una riga discreta in fondo, accanto a «Incolla invece un token» (`porta-foot`, `porta-account`); dove il realm è l'unica via resta il pulsante grosso con la parola nuova. Con ORCID non cambia niente. 13 prove nuove (`tests/test_due_pulsanti_uguali_sulla_porta.py`, sei combinazioni in Chrome senza testa). NODE-CONSOLE aggiornato.
- **La stanza resta nelle esportazioni dei riscontri sull'AI** (1 gen 2027, MICRO; decisione di E.D. del 1 gennaio, punto 3 del referto: senza la stanza non si sa di che cosa si parla). La colonna `room` torna in `feedback.csv`/`feedback.jsonl` dello zip (`POST /v1/admin/ai-feedback/export`) e in `GET /v1/phrasebook/feedback.csv`; il parlante resta lo pseudonimo, mai l'ORCID. README dello zip, docs/AI-FEEDBACK.md, REST-API, NODE-ADMIN-API, NODE-CONSOLE e prove aggiornati.
- **La porta di un nodo istituzionale senza ORCID, e le persone tolte** (1 gen 2027, MICRO;
  decisione di E.D. del 1 gennaio, dal collaudo della consegna di Templu Mare al Pi del 29
  dicembre). Misurato prima: un istituzionale in collaudo rifiutava la password da campo
  (`password_way` → «gives no field passwords»); una consegna con un membro in meno lasciava
  quel membro sull'istituzionale (la fusione aggiungeva soltanto); `GET /v1/admin/rooms`
  dava `your_role: owner` su ogni stanza a ogni operatore, e la console mostrava «il tuo
  ruolo: proprietario» e «Aggiungi» a chi non era membro. Adesso: **un istituzionale che si
  dichiara di prova** (`EM_NODE_TRIAL`) dà la password da campo, con le stesse tre vie e
  senza persone di prova, e lo dice sulla carta (`trial.password_door`, `sign_in.regime:
  trial`), nella console (controllo `trial-password-door`) e nel preflight; la porta è legata
  alla dichiarazione, nessun interruttore a parte. Un istituzionale che non si dichiara di
  prova rifiuta come prima. **Le assenze viaggiano**: l'elenco della stanza ricorda chi è
  stato tolto (`removed`, con data e autore) e, sul nodo che riceve, da dove è arrivato ogni
  membro (`arrived`); la consegna porta `acl.removed`, e chi riceve toglie solo chi gli era
  arrivato da quel nodo e nessuno lì ha toccato. Chi l'istituzionale ha aggiunto per conto
  suo resta; chi ha un ruolo di prima del 1 gennaio (provenienza non scritta) resta e si
  dice (`people.kept` nella risposta di `POST /v1/sync/room`); chi è tolto sul nodo che
  riceve non torna con la consegna (`people.not_readded`). Un ACL di prima si rilegge e si
  riscrive uguale. **La console non mente**: `your_role` in `GET /v1/admin/rooms` è il ruolo
  vero dell'operatore, o nullo. 22 prove nuove (`tests/test_la_porta_del_nodo_di_prova.py`).
  REST-API, NODE-ADMIN-API, deploy README

- **«Apri con EMStudio» dura finché si lavora, fino a otto ore** (1 gen 2027, MICRO;
  decisione di E.D. del 30 dicembre alle 10:05, punto 2 della nota della chat EMStudio).
  Misurato prima: la sessione nata dal biglietto d'ingresso (`emh_…`, registro in memoria)
  aveva la scadenza fissata al riscatto, dieci minuti, e il battito non la allungava;
  mezz'ora di lavoro finiva con `denied` e 4401, e la pagina diceva «accesso scaduto» col
  suo orologio, calcolato da `expires_in`. Adesso **la porta della stanza la rinnova** a
  passi di dieci minuti finché la persona è collegata (un frame qualunque, il battito basta)
  e ha ancora un ruolo (riletto a ogni passo), fino a otto ore dal riscatto. Il tetto sta in
  un posto solo, `handoff_tickets.SESSION_MAX_SECONDS`, con la ragione e la data. Il token
  resta lo stesso, la sua scadenza si sposta sul nodo, quindi vale anche per il REST. Ruolo
  tolto: nessun passo, alla scadenza 4401 come sempre; collegamento caduto o muto: nessun
  passo; una sessione scaduta non si riapre; chi torna domani rientra come oggi. La pagina
  lo sa da `host_info.session` (`renews`, `step`, `until`, `expires_in`) e dal frame
  `session_renewed`; `capabilities.handoff_renewal`. Il biglietto del collegamento chiesto
  con un token di «Apri con…» apre ancora e il rinnovo vale anche lì. 15 prove nuove
  (`tests/test_le_otto_ore_di_apri_con_emstudio.py`). REST-API.

- **I riscontri sull'AI: un pollice in su o in giù, e un commento se c'è** (1 gen 2027,
  MICRO, richiesta di E.D. del 29 dicembre, T7.3, WP4). Un posto solo sul nodo
  (`app/ai_feedback.py`, nel registro accanto ai consensi della voce, mai in una stanza) per
  ogni meccanismo in cui c'è l'AI: `voice.transcription`, `voice.understand`, `ask`,
  `assistant.proposal`, `extraction`, `image.reading`. Ogni riscontro porta meccanismo,
  verdetto, commento facoltativo, il riferimento all'oggetto giudicato (audio archiviato,
  registrazione, proposte, ricevuta della chiamata, frase, file), motore e versioni, la
  stanza e la data, e la persona **pseudonima con la regola dell'archivio audio** (lo stesso
  `speaker`, mai l'ORCID). La stessa persona sullo stesso oggetto cambia il suo pollice, non
  lo somma; una ricevuta che il nodo ricorda dà modello e ruolo (la parola del nodo), una
  che non ricorda si tiene e si marca. `POST /v1/ai-feedback`, `PATCH`/`DELETE
  /v1/ai-feedback/{id}`, `GET`/`DELETE /v1/me/ai-feedback` (la cancellazione su richiesta);
  per i gestori `GET`/`PUT /v1/admin/ai-feedback` (interruttore e meccanismi),
  `…/summary` (per meccanismo e per versione), `…/entries`, `DELETE
  …/people/{orcid}`, `POST …/export` (riscontri senza stanza, più gli audio nominati solo
  con consenso, presi dall'esportazione dell'archivio e scritti nel suo registro). La carta
  del nodo dice se e per quali meccanismi (`GET /v1/node` → `ai_feedback`),
  `capabilities.ai_feedback` in `/v1/health`. Una pagina della console, «Riscontri
  sull'AI». Niente MCP: il pollice è un gesto di una persona. **I riscontri del frasario
  stanno dentro**: `POST /v1/phrasebook/feedback` scrive un `voice.understand` (risponde
  anche con `id`), non chiede più `EM_PHRASEBOOK_DIR`, risponde 409 se il nodo l'ha spento;
  le righe vecchie di `feedback.jsonl` si importano una volta, pseudonime, e il file resta
  com'era. **Cambiato rispetto al 15 dicembre**: il CSV per la task force porta `speaker`
  al posto dell'ORCID e non ha più la colonna della stanza. Il contratto, in inglese, in
  `docs/AI-FEEDBACK.md`. 25 prove nuove (`tests/test_i_riscontri_sull_ai.py`).
- **Il biglietto monouso per aprire il collegamento alla stanza, e nessun gettone nei log**
  (1 gen 2027, MICRO, richiesta della chat «EMStudio · sviluppo», punto 1 della nota del 30
  dicembre). Misurato sulla pila di sviluppo con un gettone finto: il nodo scriveva
  l'indirizzo del WebSocket intero, `?token=` compreso, sulla riga di uvicorn
  `"WebSocket … [accepted]"` (logger `uvicorn.error`, non `uvicorn.access`), e Chrome lo
  stampa intero nella console quando il collegamento non si apre; Caddy non scrive log
  d'accesso (il Caddyfile di sviluppo non ha la direttiva `log`). **Subito, per tutti**: il
  nodo scrive `token=<hidden>`, `ticket=<hidden>`, `access_token=<hidden>` in ogni indirizzo
  dei suoi log (`problems.hide_url_secrets`, un filtro sui logger di uvicorn che riscrive gli
  argomenti uno per uno, così il formatter d'accesso di uvicorn resta intero), misurato su
  un uvicorn vero lanciato come nel Dockerfile. **Il biglietto**: `POST
  /v1/rooms/{id}/ws-ticket` col gettone in `Authorization` → `{ticket, expires_in: 30}`; la
  pagina apre `…/ws?ticket=…`. La porta lo consuma una volta, per quella stanza, entro trenta
  secondi, e ne ricava le pretese verificate all'emissione **con l'`exp` del gettone
  originale**: se il gettone scade prima dell'apertura il biglietto non vale, se scade dopo
  la regola del 4401 resta com'è. Già usato, scaduto, di un'altra stanza o mai esistito
  chiudono con lo stesso 4401 e la stessa frase; un biglietto rifiutato non ripiega su un
  `?token=` accanto. Stessa forma di `handoff_tickets.Tickets` (impronta, un riscatto sotto
  il lucchetto), **registro a parte** (`WS_TICKETS`): non si riscatta su `/v1/handoff/redeem`
  e quello d'ingresso non apre il socket. La rotta non decide chi entra: ruolo e politica di
  creazione restano alla porta. `ws_ticket` in `GET /v1/health` e in `host_info`; `?token=` e
  `Authorization` restano accettati, e quando chiudere il primo lo decide E.D. Forma intera
  del giro in REST-API. 22 prove nuove (`tests/test_il_biglietto_del_collegamento.py`).

- **I gruppi di layout arrivano a tutti quelli che stanno nella stanza** (29 dic 2026, MICRO,
  richiesta della chat «EMStudio · sviluppo» approvata da E.D. alle 13:25). Il frame `layout`
  porta una voce facoltativa `groups`, nella forma della specifica (s3Dgraphy SPEC-1.2-ED §2.6):
  `{id, name, members, parent?, description?}`, oppure `{id, dissolve: true}`. **Gruppo per
  gruppo** (decisione di E.D.): un record dice «questo gruppo è fatto così», intero, e la
  stanza tocca solo i gruppi nominati; **sciogliere va detto**, perché il silenzio non vuol più
  dire che il gruppo non c'è. Le regole sono di `s3dgraphy.layout_groups` (un nodo in un gruppo
  solo, un genitore che c'è e non chiude un cerchio, un nome, un id che non è di un nodo),
  chiamate attraverso `api` su un grafo finto che ha solo quello che quelle funzioni leggono
  (`app.rooms.apply_layout_groups`): nessuna copia delle regole nel server. Un nodo messo in un
  gruppo mentre sta in un altro si sposta (vince l'ultimo); il gruppo che l'ha perso è detto.
  Una voce che non regge rifiuta il frame intero con la frase della libreria
  (`layout_group_refused`, con `group`) o della forma (`layout_malformed`); niente è scritto.
  Gli id dei gruppi di layout valgono come quelli dei nodi in `positions`, in `folded` e come
  `space`, anche nello stesso frame che crea il gruppo. Un frame senza `groups`, `whole`
  compreso, lascia i gruppi dove sono (misurato). Chi manda `groups` riceve un `layout_result`
  con i gruppi come la stanza li ha scritti; gli altri il frame `layout` con `groups` (ogni
  gruppo cambiato, intero, e gli sciolti) e `author`. Detto alla porta in
  `host_info.layout_groups` e in `/v1/health` come `capabilities.room_layout_groups`. Stesso
  permesso del layout. La forma intera del frame `layout`, che fino a oggi era solo qui, è in
  `docs/REST-API.md` («Layout groups in a room»). 24 prove nuove
  (`tests/test_i_gruppi_di_layout_nella_stanza.py`).

- **Allineamento a s3dgraphy 1.6.0.dev253** (29 dic 2026, MICRO; decisione di E.D. della
  sera: la stanza converte). **La stanza converte il documento quando lo apre**
  (`app/room_form.py`, `ws.settle_form`, chiamata da `RoomRegistry.get` sulla copia di
  lavoro appena costruita): la dev253 toglie da `node.data` 44 chiavi (autore, data, licenza,
  strumento, nota…) e le fa nodi e archi, ma solo aprendo un file; il server legge i documenti
  in memoria e non convertiva mai. Misurato prima di cambiare: con un documento in forma
  vecchia e una pagina che scrive la nuova, chi legge `data.author` e chi legge `author_name`
  vedono due autori, e al contrario lo stesso; nessuno lo dice. Ora un controllo che non legge
  il grafo cerca le chiavi che `data_to_nodes.migrate` sposta; se ce ne sono, una passata sola
  per grafo converte con `migrate` e applica la differenza come operazioni (`add_node`,
  `add_edge`, `update_field` con `remove`), nel registro come quelle di chiunque, così il
  replay le porta a chi torna con una copia vecchia; nella stessa lettura si calcola il verdetto
  di `api.validate`. Tutto è scritto in `header.room_form` (`conversions` con libreria, ora,
  chiavi, operazioni; `verdict` con i record del tempo) e detto alla porta in
  `host_info.room_form`; la conversione si salva subito, il verdetto da solo no (sarebbe un
  salvataggio e una revisione che nessuno ha fatto) e va nello store col prossimo salvataggio. Non blocca niente: un file contraddittorio entra e si lavora. Un
  documento già convertito non si tocca; uno a cui una pagina vecchia ha rimesso `data.author`
  si riconverte alla prossima apertura. Un errore della passata non impedisce di aprire.
  Parità misurata con `load_container_file` su TempluMare_v11 (2.562 nodi): stessi tipi, stessi
  archi, stessi valori. **`POST /v1/validate`** porta `report.records` (dev252), con una prova.
  **Il Turtle di `POST /v1/export-ttl`** comincia con tre righe di commento — quale s3dgraphy
  l'ha scritto e che si legge bene solo dalla dev252 in su, perché una libreria fino alla dev251
  perde `is_after`, `has_same_time` e `changed_from` e scambia le coordinate senza dirlo — e
  porta `X-S3dgraphy-Version`; dopo il commento le triple sono quelle della libreria, byte per
  byte (`test_api` lo misura da lì). Misurato: la USD ha ora il tipo
  `crmarchaeo:A8_Stratigraphic_Unit` accanto a `em:DocumentaryVirtualSU` e non più
  `em:VirtualSU`; nessuna prova nostra si aspettava il vecchio. **`layout.groups`**: il server
  riscrive il layout solo in `Room.apply_layout`, sul posto, e una voce che non conosce resta
  (prova). **`remove_undeclared`**: il server non la chiama in nessun punto, e una prova lo
  tiene. **La descrizione accanto a un valore** arriva da un capo all'altro di una stanza
  (prova). Due prove di `test_il_modello_della_serie.py` seguono la libreria: l'US non punta più
  all'RM (dev248, MICRO-COL3) e la data del documento è una proprietà `absolute_time_start`
  (dev253, MICRO-PYA8); quella di `test_la_collocazione_promuove_a_rm.py` scrive il documento
  nella forma della dev253, e `test_lf2_versioni_fissate.py` confronta la versione fissata con
  la copia viva, che ha il verdetto prima dello store. 16 prove nuove
  (`tests/test_allineamento_dev253.py`); batteria 2683 verdi, 6 saltate, 4 rosse note (le tre
  della scorta, il pin nella batteria intera). REST-API («A study in its room after s3Dgraphy
  dev253»), README.

- **Entrare in un nodo da campo col telefono** (29 dic 2026, MICRO, cinque decisioni di
  E.D.; `app/field_entry.py`). **La cartolina col QR**: l'istituzionale stampa, da
  Sincronizzazione, una cartolina per ogni persona del biglietto che ha un codice, con il
  nome, l'iD, il codice e in chiaro quando scade (la data vera arriva firmata nella
  ricevuta; prima, la più tarda possibile). Il QR è un URL del nodo da campo,
  `…/home/enrol.html#v=1&id=…&n=…&c=…`, coi dati nel frammento, che non esce dal telefono;
  la pagina fa scegliere la password con `POST /v1/enrol`
  (`GET /v1/admin/twinning/fields/{field}/cards?field_url=…`). **Si entra col cognome**
  (`POST /v1/field-sign-in`, solo sul nodo che si dichiara da campo): due omonimi si
  distinguono con la password e nessun iD compare; un nome che non c'è risponde come una
  password sbagliata; la password temporanea del gestore si sostituisce lì; il rinnovo passa
  dal nodo (`/v1/field-sign-in/refresh`), col client riservato del nodo
  (`EM_FIELD_SIGNIN_CLIENT_ID`/`_SECRET`, nel compose `DEV_CLIENT_ID`/`DEV_CLIENT_SECRET`).
  **Quattro caratteri su ogni nodo da campo**, otto altrove, **dichiarati**: `sign_in` su
  `GET /v1/node`, una riga nel preflight, `password_min_length` in `/v1/auth-config`, e nella
  ricevuta del gemellaggio, che l'istituzionale tiene per campo (`field_sign_in`).
  **Il reset dal telefono**: il pannello «Campo» della console, stretto, sulla rotta di
  sempre, temporanea. **Il gestore del campo emette un codice dichiarando l'iD**
  (`POST /v1/admin/field/enrolment-code`): cifra di controllo verificata e mai corretta, il
  rischio scritto dove si scrive l'iD, la persona «non verificata», chi ha emesso nel
  registro; stessa forma e vita del codice del centro. La riconciliazione la porta
  all'istituzionale come proposta (`presented_how: field_code`, chi ha dichiarato, quando),
  e il clic del 27 dicembre la fa persona del nodo: **ai nodi da campo e alle sole stanze in
  cui è stata aggiunta, e a niente altro**. `_SECRETS` uguale; il modo collaudo resta spento
  di fabbrica. 33 prove nuove (`tests/test_entrare_col_telefono.py`).

- **Come si entra in un nodo da campo: il codice d'iscrizione, e il modo collaudo**
  (29 dic 2026, MICRO). Un nodo da campo non può far entrare con ORCID; reimpostare la
  password a mano su ogni nodo non era pensato. Il biglietto di gemellaggio porta ora, per
  ciascuna persona attestata, la **verifica** di un codice d'iscrizione monouso
  (`one_time_enrolment`: sale e scrypt, mai il codice; `app/enrolment.py`). Il codice
  (`K7Q4M-2XWPN`, ~50 bit) lo legge la persona sull'istituzionale entrando con ORCID
  (`GET /v1/me/enrolment-codes`), e l'operatore lo vede una volta nella risposta del
  biglietto. Sul campo vale **72 ore dall'accettazione**, mai oltre la fine della campagna,
  e si usa una volta: `POST /v1/enrol` (senza token) imposta la password scelta, non
  temporanea; seconda volta 409, scaduto 409, sbagliato 403, cinque sbagliati 423; un
  rifiuto di Keycloak o una password corta non lo consumano. La guardia `_no_secrets` non è
  toccata (`_SECRETS` uguale): il blocco ha un nome che dice che cos'è e una forma chiusa,
  controllata alla firma e all'accettazione. **Il modo collaudo** (`EM_NODE_TRIAL`, spento di
  fabbrica, `app/trial.py`): avviso fisso nella console sotto la barra e primo dei controlli
  del nodo, una riga nel preflight, `trial` sulla carta `GET /v1/node`; non cambia nessuna
  regola. 29 prove nuove. README, REST-API, NODE-ADMIN-API, deploy README, compose di
  sviluppo, esempio di `.env.dev`.
- **La rete in più di StratiField, dichiarata** (29 dic 2026, MICRO, dal nodo di classe C).
  `EM_STRATIFIELD_EXTRA_NETWORK` piena e rete esistente → `fcn-up.sh` aggiunge
  `docker-compose.extra-network.yml`, che dichiara il servizio `stratifield` anche su quella
  rete esterna: il collegamento torna a ogni ricreazione del contenitore, e con lo stesso `-f`
  anche a un `docker compose up` di un servizio solo. La rete di fabbrica resta
  `em-dev_default` (il file non ridichiara `default`). Vuota: il file non entra e il compose
  reso è identico a prima, verificato con `config`. Rete assente: il file non entra (una rete
  esterna mancante fa fallire l'`up` intero) e `sg_connect_extra_network` dice il comando da
  dare dopo. La grafia della classe sotto la A è `below_a`, minuscola, dappertutto nel nodo.
  `README-DEV`, `ARC-SPEECH-MOCK`, deploy README, esempio di `.env.dev`.
- **La voce vera sul nodo regge un riavvio** (29 dic 2026, MICRO, dal nodo di classe C).
  La strada delle immagini porta StratiField alla `1.6.0-dev.18` (era la dev.13, che non
  conosceva `EM_STRATIFIELD_ARC_TOKEN` né `EM_STRATIFIELD_ARC_COMMAND_MODE`; misurata sul
  registro: amd64 e arm64, s3Dgraphy 1.6.0.dev247). Le variabili della voce e l'`extra_hosts`
  di `EM_STRATIFIELD_HOST_ALIAS` non si ripetono nel compose delle immagini: compose le fonde
  da quello di sviluppo, verificato con `config` sulle due strade, senza e con le variabili.
  Nuova `EM_STRATIFIELD_EXTRA_NETWORK` facoltativa in `.env.dev`: `fcn-up.sh` collega
  `em-dev-stratifield` a quella rete dopo ogni accensione (`sg_connect_extra_network` in
  `platform.sh`), così il diario di ARC che ascolta solo su `127.0.0.1:5011` dell'host si
  raggiunge per nome (`http://stratigraph-diario-backend-1:5000`, rete
  `stratigraph-diario_default`). Nello script e non nel compose: una rete esterna che manca
  fa fallire l'`up` intero, e compose non sa dichiararla solo a variabile piena. Rete assente
  → una riga col comando, e il nodo si accende. `ARC-SPEECH-MOCK`, esempio di `.env.dev`.
- **Gli audio si conservano, anche quelli dei comandi, e con quale permesso** (29 dic 2026,
  MICRO, punto 1 delle decisioni di E.D.). Cambia la regola del 28 dicembre dei comandi come
  copie volanti: per la fase del progetto europeo il nodo tiene l'audio di comandi e diario in
  un archivio della voce (`app/voice_archive.py`) **accanto** alle stanze e mai dentro, nel suo
  spazio dei nomi del bucket (`voice-archive/…`, o una cartella su un nodo da campo), con la
  trascrizione, la frase del frasario riconosciuta, l'esito (confermato, corretto,
  annullato), il motore e la data. Niente ORCID, nome o stanza: un identificativo di parlante
  (HMAC dell'iD con un segreto del registro del nodo). I dati sono **pseudonimi, non
  anonimi**: la voce identifica chi parla, e nessun testo del nodo dice «anonimizzati».
  Ventiquattro mesi mobili dal giorno della registrazione, impostazione del nodo; la scadenza
  è scritta su ogni oggetto (metadati dell'audio e scheda) e la pulizia, un minuto dopo
  l'accensione e poi ogni sei ore, legge l'oggetto (`EM_VOICE_ARCHIVE_PURGE=0` la spegne). Due
  interruttori accesi di fabbrica, letti a ogni registrazione prima di leggere i byte: del
  nodo (`PUT /v1/admin/voice-archive`) e della persona (`PUT /v1/me/voice-consent`; un gestore
  per lei con `…/consents/{orcid}`). Il consenso tolto ferma le registrazioni dopo, toglie
  subito i suoi audio da ogni esportazione, e con `forget` li butta adesso. L'esportazione
  per la task force del frasario e per ARC (`POST /v1/admin/voice-archive/export`, uno zip
  col manifesto) prende solo chi ha il consenso, allora e adesso, e resta scritta con chi,
  quando, per che cosa e quali schede. `GET /v1/admin/voice-archive/phrases` mette prima le
  frasi che sbagliano, legate ai riscontri del frasario per la frase e mai per la riga, che
  porta l'ORCID. Il testo per chi parla, `GET /v1/voice/disclaimer` in italiano e inglese, è
  una **bozza** dichiarata (`status: draft`, `approved: false`) in attesa della parte etica
  del progetto e del responsabile della protezione dei dati del CNR; la carta del nodo lo
  porta e dice dove leggerlo. La forma è quella del contratto proposto da StratiField (`voice` nella carta,
  `GET`/`PUT /v1/me/voice-consent` con `consent` e `disclaimer_version`, deposito multipart
  con `audio` e `meta`, 403 col consenso tolto e 409 con l'archivio spento), con due
  correzioni: il deposito è `/v1/voice/archive`, senza stanza nel percorso, e gli id delle
  proposte non si tengono. 32 prove nuove (`tests/test_gli_audio_conservati.py`).
  REST-API, ARC-SPEECH-MOCK, README, deploy README

- **`--field` accetta WSL come Linux** (29 dic 2026, MICRO, dal nodo di classe C sul desktop
  di casa). `fcn-get.sh` e `fcn-install.sh --field` si fermavano perché `sg_os` risponde
  `wsl` e il ramo «sistema» conosceva solo `linux` e `macos`: adesso WSL prende il ramo di
  Linux con tre eccezioni dichiarate dove si applicano. Niente avahi (il nome `<pc>.local` lo
  pubblica Windows via mDNS). Alla fine di `fcn-up.sh` il nome che da dentro WSL non si
  risolve è detto normale, con il `curl -k` da dare da un'altra macchina e l'IP di Windows
  (non quello di WSL) per un `/etc/hosts` (`sg_tell_other_computer` in `platform.sh`).
  L'avviso della CA su WSL dice il negozio di Windows e il comando di PowerShell
  (`sg_tell_ca_untrusted`). `verifica-gli-indirizzi.sh`, chiamato da `fcn-up.sh` sul nome
  primario, era il falso allarme («nessuna risposta… un indirizzo che da qui non si
  raggiunge»): su WSL, quando il nome non si risolve, chiede allo stesso nodo per 127.0.0.1
  col suo nome (`curl --resolve`) e lo dice, e il confronto degli issuer si fa davvero.
  `fcn-trust-ca.sh` stampa per PowerShell il percorso vero, o
  `$env:USERPROFILE`, su una riga sola: prima stampava `%USERPROFILE%`, che PowerShell non
  espande, e andava a capo con `\`; e la frase dei «DUE STORE» perdeva la parola `curl`,
  che stava fra backtick in un heredoc e veniva eseguita. `fcn-autostart.sh on` su WSL mette il servizio di
  systemd di Linux se la distribuzione gira con systemd, altrimenti dice come accenderlo; e
  dice che WSL parte quando qualcuno entra in Windows. `fcn-get.sh` ritenta il clone tre
  volte (il primo era caduto a metà, «unexpected disconnect»), togliendo la cartella a metà,
  e non scrive né cancella una cartella che c'era già. Provato fingendo `uname` e
  `WSL_DISTRO_NAME`: la prova sul vero Windows spetta alla chat del nodo da campo. 15 prove
  nuove (`tests/test_wsl_e_linux.py`). README-DEV

- **Il nodo si guarda la macchina, si collauda e dice che classe è** (29 dic 2026, MICRO,
  punto 3 delle decisioni di E.D.). `app/node_class.py` legge processore e cuori, memoria
  della macchina e del container tenute distinte, GPU NVIDIA e la sua memoria, spazio libero,
  architettura, container, WSL, i modelli del diario; dove un dato non si legge dice «non lo
  so» e perché. Le soglie stanno in una tabella sola, con la provenienza e la data (la tabella
  provvisoria della chat del nodo da campo, 29 dic: B e C misurate, A stimata «da misurare»).
  Sotto 8 GB, 4 cuori o 40 GB liberi la risposta è subito «non arriva alla classe A». **Il
  collaudo breve** manda tre o quattro file vocali al motore streaming di ARC in `rec` e
  cronometra dallo Stop; gira in sottofondo un minuto dopo l'accensione, solo se su questa
  macchina non ce n'è uno, e non la ritarda né la impedisce (`EM_NODE_CLASS_PROBE=0` lo
  spegne). I numeri si tengono con data e macchina (`<registro>/node_class.json`); senza
  collaudo la classe poggia sui requisiti e la pagina dice che la prova manca. La classe sta
  nella carta del nodo (`GET /v1/node`, campo `node_class`) e in `GET /v1/node/class`, con il
  modo dei comandi per StratiField (`off`, `rec`, `both`); i gestori leggono la macchina
  intera e rifanno il collaudo (`GET /v1/admin/node-class`, `POST
  /v1/admin/node-class/probe`). La pagina è la prima scheda di «Salute del nodo»; da «Risorse»
  un rimando. Nella pila di sviluppo il server riceve `EM_ARC_STREAM_URL` e `EM_ARC_TOKEN`
  (per difetto quelli di StratiField) e cerca i file in `/srv/em-data/collaudo`. Le voci del
  kit non sono nel repository, che è pubblico. REST-API, NODE-CONSOLE, README

- **L'orologio del campo è un sistema di riferimento** (28 dic 2026, MICRO; E.D.: «se il
  server sa in che orario sta, e manda e registra quell'orario, poi si riesce a riconciliare
  come si riconcilia un sistema cartografico»). Ogni domanda firmata a un pari (la bussata, e
  la prima domanda di ogni giro) torna con l'ora del pari (`now` al millesimo, o
  l'intestazione `Date` al secondo da un pari di prima), e il nodo registra di quanto il suo
  orologio era fuori, con l'incertezza e il momento (`app/clock.py`, `<registro>/clock.json`).
  Una macchina ripartita non sa più; un orologio spostato a mano si riproietta; l'incertezza
  cresce di 5 s al giorno. Lo scarto si dichiara nella carta del nodo (`GET /v1/node`), in
  `GET`/`PUT /v1/admin/sync/auto`, nella bussata e nel resoconto di ogni giro, e nella pagina
  «Sincronizzazione» in parole («indietro di 3 ore rispetto a «centro», misurato oggi alle
  19:14»); «non lo so» quando non si è mai potuto misurare. **La finestra cede** davanti a un
  orologio ignoto o fuori di più di dieci minuti: il giro automatico manda tutto e lo dice
  (`window: {set_aside, why}`). Sulla pagina del campo la finestra si offre solo dopo il primo
  giro vero col pari (`first_rounds`). La porta firmata dice la sua ora (`now`) e annota l'ora
  della busta di chi chiede. L'orologio di sistema non si tocca mai, e il `ts` del registro
  delle operazioni resta com'è. 23 prove nuove, 3 aggiornate; REST-API, SYNC-FIELD-TO-CLOUD,
  NODE-CONSOLE.
- **StratiField trova il motore di ARC anche su Linux** (29 dic 2026, MICRO). Il servizio
  `stratifield` del compose di sviluppo ha una riga `extra_hosts` accesa solo da `.env.dev`:
  `EM_STRATIFIELD_HOST_ALIAS=host.docker.internal` la punta a `host-gateway` e sul nodo
  completo di classe C (Docker Engine in WSL) valgono gli stessi indirizzi del Mac,
  `ws://host.docker.internal:8020/ws` e `http://host.docker.internal:5011`. Vuota per difetto
  nomina `nessun-host.invalid`, sullo schema di `EM_PEER_HOST`: sotto colima il nome si
  risolve già e `host-gateway` sarebbe il ponte nella VM. L'esempio di `.env.dev` la porta
  commentata; `docs/ARC-SPEECH-MOCK.md` dice che il diario vero sulla 5011 si raggiunge così
  solo se il servizio offline di ARC ascolta anche verso il ponte di Docker, altrimenti
  `docker network connect`. Una prova nuova.
- **Il motore vero di ARC nella pila di sviluppo** (28 dic 2026, MICRO). Il servizio
  `stratifield` del compose di sviluppo passa a StratiField le variabili dei motori di ARC
  (`EM_STRATIFIELD_ARC_STREAM_URL`, `_OFFLINE_URL`, `_TOKEN`, `_ENGINE`, `_COMMAND_MODE`,
  `_MOCK`, `_STREAM_MOCK`, `_OFFLINE_MOCK`), tutte vuote di default: senza righe in `.env.dev`
  la pila è quella di prima. L'esempio di `.env.dev` ha il blocco commentato del motore
  streaming vero sul Mac (`ws://host.docker.internal:8020/ws`, il token come segnaposto) con
  l'offline sul finto, perché l'offline vero vuole CUDA. `docs/ARC-SPEECH-MOCK.md` dice come si
  passa dal finto al vero, che il finto resta per le prove, e la regola di E.D. sulle due vite
  dell'audio: il diario vive nel bucket e la copia di ARC si cancella dopo la trascrizione; i
  comandi sono copie volanti che non si conservano.
- **Un solo posto per fare coppia** (28 dic 2026, MICRO; E.D. davanti al nodo CNR: «non mi è
  chiaro come si aggiunge un nodo»). «Trasferimenti» esce dal menu: la chiave, la lista di
  fiducia e il pacchetto delle persone stanno nei gesti a mano di «Sincronizzazione», e il
  vecchio indirizzo `#transfers` porta lì (la console ora ha un indirizzo per pannello, `#<id>`).
  La pagina parla dal tipo di nodo dichiarato: sull'istituzionale «Aggiungi un nodo da campo»,
  sul campo «Collega questo nodo al centro», il gesto dell'altro nodo spiegato a parole; un nodo
  senza tipo vede quello di prima. Prima di partire, un preventivo: quanti file e GB, quanto
  spazio c'è di qua e di là, quanto tempo alla velocità misurata con quel nodo — e quello che non
  si sa si dice. Per questo la bussata riporta lo spazio del pari (`space`, misurato dal pari
  sul suo disco: `POST /v1/sync/ask` con `space: true`), il proprio (`space_here`) e la velocità
  misurata (`speed`); `EM_ASSET_DISK` dichiara il disco di un bucket. Sull'istituzionale il
  giro automatico del biglietto parte acceso, e le altre scelte stanno sotto «Più avanti».
- **Salute del nodo**: `speaks` e `capabilities` si leggono in parole, non più «[object Object]».
  Un volto pubblicato in `http://` su un nodo servito in `https://` (`EM_EMSTUDIO_WEB_URL` sul
  nodo CNR) è un rifiuto del `preflight` e un avviso nella console.

- **Il ritiro regge i file grandi come l'invio** (28 dic 2026, MICRO; E.D., ritorno «un solo
  posto per fare coppia», punto 4). Il campo che si porta a casa un file dal centro non lo tiene
  più in memoria: sotto i 64 MiB scende intero, a flusso, sul disco (`step: bytes`, una richiesta
  per foto); da 64 MiB in su il campo guarda il PROPRIO mezzo file e chiede il resto a pezzi da
  64 MiB (`POST /v1/sync/pull`, `step: piece` con `offset` e `length`), scritti a fette da 4 MiB.
  Il mezzo file è lo stesso `sync-<hex>.part` dell'invio (con `via: pull`): sopravvive a un
  riavvio, lo pulisce lo stesso giro con la stessa finestra, e il giro dopo riparte da dove era
  arrivato. Alla fine lo sha256 del file intero e la casa dei byte. L'istituzionale dà `bytes` e
  `piece` a fette dalla casa dei byte (`read_range`), mai il file intero; un pezzo fuori dal file
  è 416, oltre 256 MiB 413. Il resoconto del ritiro (`pull`) dice `large`, `arrived`,
  `resumed_from`, `resumable` come quello dell'invio. Un istituzionale di prima risponde 400 a
  `piece`: il file scende intero, a flusso, e `old_peer` lo dice. Misurato con
  `dev-stack/misura_file_grande.py --direction pull`: 7 GB, linea tagliata a 3 GB, ripresa da
  3 000 000 000 byte esatti, hash che torna, picco del kernel del processo che ritira 113,6 MB
  (118,0 MB col pari di prima, file intero a flusso).
- **`POST /v1/rooms/{id}/sync` lascia passare `large` e `old_peer`**: `SyncRunOut` non li aveva,
  e Pydantic li scartava in silenzio da stamattina (la prova col Pi li ha visti solo dentro
  `failed`). Una prova che chiama la rotta, non la funzione.
- **I file temporanei di un upload a flusso** (`put-*.part`) che un processo ucciso a metà lascia
  dietro di sé (4,59 GB sul Pi dopo un `docker stop`) li butta lo stesso giro dei mezzi file, un
  giorno dopo l'ultimo byte: una finestra loro, perché nessuno può riprenderli. Uno che il processo
  sta scrivendo non si tocca.

- **Il mezzo file sul nodo da campo** (28 dic 2026, MICRO; decisioni di E.D.). Quanto il
  ricevente tiene i byte di un file sincronizzato a metà dipende dal tipo di nodo dichiarato
  (`EM_NODE_KIND`): 7 giorni sull'istituzionale e su un nodo che non dichiara il tipo, 2 sul
  campo e sul personale, che vivono su dischi piccoli (il `.3tz` di Templu Mare è 6,58 GB).
  `EM_SYNC_PARTIAL_DAYS`, se scritta, vince sul tipo. E il ricevente pulisce da sé, non solo
  quando qualcuno bussa: un giro in sottofondo, il primo cinque minuti dopo l'avvio e poi ogni
  ora, butta i mezzi file più vecchi della finestra (`EM_SYNC_PARTIAL_SWEEP=0` lo spegne; le
  porte continuano a pulire). Un mezzo file che un pezzo sta scrivendo non si tocca mai.

- **I file grandi nella sincronizzazione** (28 dic 2026, MICRO). Il mittente non tiene più un
  file intero in memoria: chiede al pari `POST /v1/sync/bytes/offset` («dove sei arrivato con
  questo digest?») e manda il resto con `PATCH /v1/sync/bytes`, pezzi da 64 MiB letti dalla casa
  dei byte a fette da 4 MiB (sotto i 64 MiB il file va intero, a flusso, alla porta di sempre: una
  richiesta per foto, come prima) (misurato: 7 GB, RSS del mittente fra 103 e 112 MB). Se la linea
  cade, il ricevente tiene i byte arrivati e il giro dopo riparte dall'offset; lo sha256 si
  controlla sul file intero alla fine (422 e scarto se non torna), come gli upload della stanza.
  Il mezzo file resta 7 giorni dall'ultimo byte (`EM_SYNC_PARTIAL_DAYS`) e lo pulisce il
  ricevente alle sue porte. Il tempo concesso è il silenzio della linea (`EM_SYNC_SILENCE`,
  120 s), non la durata. Il resoconto del giro ha `large` (per i file da 64 MiB in su:
  `arrived`, `resumed_from`, `done`). Un pari di prima riceve il file intero a flusso dalla
  porta di sempre, senza ripresa, e il resoconto lo dice (`old_peer`). Nuovo
  `dev-stack/misura_file_grande.py`. In `docs/REST-API.md`.

- **Le quattro risposte sui nomi** (28 dic 2026, E.D.). Chi entra con ORCID lascia il suo nome
  nel registro delle persone (non nel grafo): un iD che il registro non conosce vi entra come
  `user` col nome di ORCID e `verification: orcid`; il nome scritto da chi amministra il nodo
  (`PUT /v1/admin/people/{orcid}`) è una correzione e nessun ingresso dopo lo sovrascrive
  (`name_from`: `orcid` · `hand`, in `GET /v1/admin/people` con `added_at_sign_in`). Una voce
  creata dall'ingresso tiene il nome e nient'altro: non rende accreditati, non conta come «sul
  nodo» per il soccorso di una stanza. `GET /v1/rooms/{id}/people` aggiunge gli autori delle
  operazioni del registro della stanza (`member: false` se non sono membri; una persona, una
  voce), `corrected_to` per un iD corretto e `operations_unread`. `GET /v1/people?ids=…` resta
  com'è, ora detto nella documentazione.

- **I nomi delle persone di una stanza** (28 dic 2026). `GET /v1/rooms/{id}/people`, solo per
  chi è membro della stanza (un accesso a sé o a un suo gruppo; una stanza pubblica non fa
  membri): per ciascuno iD, `name` dal registro delle persone (assente se il registro non lo
  conosce) e `verification`; `member: false` per chi non ha più accesso ma ha lasciato timbri
  nella stanza. Nessun ruolo, nessun gruppo, nessuna scrittura. L'indice dei timbri sa dire chi
  ha depositato in una stanza (`stamp_index.depositors`). In `docs/REST-API.md`.

- **La collocazione dichiarata promuove il documento a RM** (29 dic 2026).
  `POST /v1/rooms/{id}/documents/{doc}/placement`: le quattro componenti, ognuna con la sua
  origine e, per un `prior`, il sensore o le parole di chi colloca (conservate nella
  descrizione della trasformazione, la stessa frase di EMStudio). Decide il giudice di
  s3Dgraphy (`space_admission`): studio georiferito, quattro misurate; sistema locale, scala e
  orizzontamento misurati. Rifiutato, il documento resta documento (422, niente scritto); un
  RM ricollocato male resta nel grafo con i suoi legami e smette di mostrarsi, solo con
  `leaves_view: true` (altrimenti 409). In `docs/REST-API.md`.

- **Le ultime tre della coppia** (27 dic 2026).
  - *Tutte le persone del nodo nel biglietto*: nel pannello «Sincronizzazione» una casella,
    spenta per default, riempie `people` del biglietto con tutti gli iD che il nodo conosce
    (tranne un iD corretto in un altro); la riga sotto le conta prima di emettere, la risposta
    le riconta. Nessun campo nuovo nel formato del biglietto.
  - *La riconciliazione è un clic*: `GET /v1/admin/people` dice anche `presented_at`; nel
    pannello, accanto a ogni persona non verificata, da quale campo e quando è stata
    presentata, il bottone «Crea qui e apri la porta ORCID» (solo sull'istituzionale) con la
    frase su che cosa succede dopo, e «L'iD è sbagliato?», la correzione, che resta un rimando.
  - *Due campi sulla stessa stanza*: misurati (in `docs/NODE-ADMIN-API.md`). Ciò che ciascuno
    aggiunge arriva firmato da chi l'ha fatto, i byte tutti, il terzo giro non raddoppia; sullo
    stesso campo della stessa unità vince l'orologio più nuovo e il valore perdente non resta
    nel grafo dell'istituzionale. Nessuna regola di precedenza decisa.

- **Le risposte di E.D. alle dieci domande della notte** (27 dic 2026).
  - *La finestra senza fuso si rifiuta*: `PUT /v1/admin/sync/auto` con una `window` senza
    `tz`, o con un fuso che il nodo non conosce, risponde **422 e non scrive niente** (prima
    la scriveva spenta, e il giro tornava a mandare tutto). La frase dice che le ore sono
    quelle del campo, che il nodo non le indovina dall'orologio del server, e come si scrive
    (`"tz": "Europe/Rome"`). Lo stesso all'emissione di un biglietto. Senza `window` e con `{}`
    come prima; una finestra già scritta senza fuso si legge spenta con la sua frase e non
    impedisce di spegnere il giro.
  - *Il file in viaggio si dice*: `GET` e `HEAD` di `/v1/assets/{ref}` e
    `/v1/rooms/{id}/asset/{ref}` per un file che la stanza cita e i cui byte sono ancora al
    nodo che l'ha mandata «solo il grafo» restano **404**, ma il corpo porta
    `state: "in_transit"`, `room` e `home: {node, room, since}` (sulla testa
    `X-EM-State`, `X-EM-From-Node`, `X-EM-From-Room`, `X-EM-Since`), a chi ha un ruolo nella
    stanza che aspetta. Un file davvero mancante, trattenuto o nel cestino resta com'era.
  - *Il biglietto porta chi gestisce il campo*: `operators` in
    `POST /v1/admin/twinning/ticket` nomina gli iD che saranno operatori del campo (profilo
    proposto `super`, tutti gli altri `user`); la risposta li ripete per nome; l'accettazione
    applica il profilo solo a chi il campo non ha ancora, e lo dice per gli altri. L'import a
    mano (`people-transfer/import`) non cambia.
  - *L'indirizzo del gemellaggio*: `fcn-up.sh` scrive `EM_TWINNING_URL` in
    `.fcn-indirizzo.env` per un nodo `EM_NODE_KIND=institutional` (`sg_twinning_url` in
    `platform.sh`), e ne rispetta una già detta in `.env.dev` o nell'ambiente.
  - *L'embargo scende sul campo*: scritto in `docs/NODE-ADMIN-API.md`, accanto alla cifratura,
    che un campo che riceve materiale sotto embargo va su un disco cifrato e che revocare la
    fiducia non richiama i byte già scritti.

- **Il pannello «Sincronizzazione» nella console** (E.D., 25 e 27 dic 2026; MICRO del 28 dic).
  - Un modulo nuovo, `app/node_admin/modules/sincronizzazione.js`, per gli operatori, dopo
    «Trasferimenti»: *gemellare* (emetti il biglietto, importalo con l'impronta scritta come
    la si è sentita, la ricevuta che chiude il giro; i quattro gesti a mano e la bussata per
    chi ripara; ogni coppia col suo stato, anche a metà), *le politiche* (automatico, ogni
    quanto, stanze, finestra con l'ora del campo, che cosa fuori finestra), *che cosa sta dove*
    per stanza letto al momento dal piano (al sicuro di là, solo qui, in viaggio, da nessuna
    parte, da ritirare) con «manda adesso» che mostra il piano prima, *le persone della
    coppia* (attestate da chi, verificate qui, non verificate, corrette, presentate; la
    riconciliazione; l'aggiunta senza rete, sconsigliata e mai impedita). Italiano e inglese.
  - `POST /v1/admin/peers/{name}/knock`: la bussata di prova, con ciò che la risoluzione del
    nome risponde da questo nodo. Un nome che non si risolve (il `.local` fra Pi e Mac) ora si
    dice per nome in ogni chiamata a un pari, con la strada dell'indirizzo numerico.
  - `GET /v1/admin/sync/last`: l'ultima consegna riuscita, l'ultima fallita col perché e
    l'ultimo ritiro, per stanza e pari, in memoria da quando il processo è acceso.

- **Il biglietto di gemellaggio e il ritiro** (E.D., 27 dic 2026; MICRO del 29 dic).
  - *Il biglietto*: `POST /v1/admin/twinning/ticket` (istituzionale) emette per
    UN campo una busta firmata `em-twinning-ticket` — chiave e impronta, CA
    radice e URL a cui si risponde (`EM_TWINNING_URL`, `EM_TWINNING_CA_FILE`),
    stanze assegnate, il pacchetto delle persone di quelle stanze, le
    politiche iniziali, un nonce, la scadenza a sette giorni e la fine della
    campagna; nessuna password. La risposta porta l'impronta in gruppi di due
    cifre, da leggere a voce.
  - *L'accettazione*: `POST /v1/admin/twinning/accept` (campo) verifica firma,
    impronta dichiarata da chi importa, uso, scadenza e fine campagna, poi
    scrive in un gesto fiducia, pari, persone e politiche; il biglietto si
    consuma (il secondo import: 409 con quando) e la risposta porta la
    ricevuta firmata. `POST /v1/admin/twinning/receipt` (istituzionale) la
    prende: il campo da «atteso» diventa «visto» e la sua chiave entra nella
    lista di fiducia col nome con cui firma. `GET /v1/admin/twinning` mostra
    i due lati.
  - *Il ritiro*: la porta firmata `POST /v1/sync/pull` (passi `plan`,
    `stamps`, `bytes`, `corpus`, `room`) dà a un campo gemellato solo le
    stanze del suo biglietto e, in esse, ciò che l'istituzionale concede
    (`open` / `withheld` con la ragione: riparazione, cestino, embargo di una
    stanza fuori dal biglietto, casa altrove). `delivery.drive` prende un
    secondo tempo: dopo la spinta ritira, e il resoconto lo dice a parte
    (`pull`: presi, byte, tempi); un ritiro fallito non tocca `done`. Una
    stanza non ancora sul campo si prende soltanto (`push_skipped`).
    `GET /v1/admin/twinning/fields/{field}/waiting` e
    `…/peers/{peer}/waiting` dicono che cosa aspetta, calcolato al momento;
    `POST /v1/admin/twinning/peers/{peer}/round` fa il giro a mano.
  - *La fine della campagna*: dal giorno dopo, il gemellaggio smette e lo
    dice — nel piano, nella consegna, nel ritiro, in `GET /v1/admin/peers`
    (`twinning.ended`) e alle porte firmate dell'istituzionale (403 con la
    frase).
  - *La cifratura del disco del campo* è una raccomandazione di esercizio,
    scritta in `docs/NODE-ADMIN-API.md` per Mac e Pi: revocare le chiavi non
    richiama i byte già scritti.

- **Le persone del nodo da campo: verificate, non verificate, riconciliate**
  (E.D., 26 dic 2026; MICRO del 28 dic).
  - *La regola della password offline* è una sola, nell'API e in
    `dev-stack/offline-password.sh` (`people.password_way`): ORCID qui, oppure
    attestato da un nodo fidato (letto dal registro delle persone, non da
    Keycloak), oppure aggiunto sapendolo senza rete — scoraggiato, mai
    impedito. Il rifiuto dice quale strada manca e come ottenerla. Lo script
    legge il registro da `EM_PEOPLE_DIR` o dentro il contenitore del server
    (`python -m app.people password-way`); la password resta scelta dalla
    persona, su stdin.
  - *«Non verificata» si vede*: `verification` (`orcid` · `attested` ·
    `unverified` · `corrected` · `unknown`) in `GET /v1/admin/people` (con
    `unverified_note` e i conteggi), `PUT /v1/admin/people/{orcid}` (nuovo
    `unverified: true`), `GET /v1/whoami`, `GET /v1/people`. Un accesso ORCID
    visto da `/v1/whoami` scrive `orcid_verified_at`.
  - *La riconciliazione al rientro*: `POST /v1/admin/people/reconcile` sul
    campo presenta le persone non verificate alla porta firmata
    `POST /v1/sync/people` dell'istituzionale, che risponde firmato
    (`em-people-attest`): attestata, corretta o in attesa. Rilanciata non
    raddoppia niente.
  - *La correzione dell'iD*: `POST /v1/admin/people/{orcid}/correct` sposta
    ruoli, proprietà e gruppi all'iD giusto, tiene quello sbagliato come alias
    (`corrected_to`) e lo scrive nel registro del nodo; le firme nei documenti
    e nei timbri non si riscrivono.

- **Le versioni fissate, e i loro file** (MICRO-LF2, E.D. 26 dic 2026).
  - *Fissare una versione*: `POST /v1/rooms/{id}/versions` (nome obbligatorio,
    nota, chi e quando; editor e più), l'elenco, una con le sue impronte,
    `…/document` in sola lettura, `DELETE` (chi gestisce la stanza o
    l'operatore), `…/restore` come revisione nuova con le persone dentro come
    in DTC8. L'identità è quella di `pin_version` (`content_digest`) sui byte
    della stanza; registro in Postgres `room_pins`, una cartella o la memoria
    (`app/pinned.py`, `app/versions.py`). Le versioni vanno con la stanza
    eliminata per sempre.
  - *I file protetti*: il cestino chiede anche alle versioni fissate (sempre)
    e alle revisioni automatiche degli ultimi `EM_REVISION_PROTECT_DAYS` (90)
    giorni — ritiro, eliminazione dell'operatore anche in blocco, svuotamento;
    il 409 dice quale versione o revisione, e fino a quando; un file protetto
    non è un orfano.
  - *L'embargo è quello di oggi*: ripristinare tiene chiusi (libro delle
    riparazioni, `RepairBook.hold`) i file sotto embargo oggi che la versione
    aprirebbe; un embargo dello studio che la versione non ha → 409
    `embargo_would_lift`.
  - *Prima di ripristinare*: `…/versions/{pin}/before-restore`, i file
    presenti, nel cestino (recuperabili) e mancanti; il ripristino riprende dal
    cestino quelli che cita.
  - *La verifica del deposito* (`app/store_check.py`): un giro lento rilegge i
    byte e controlla l'impronta (`EM_STORE_CHECK*`); il guasto va nel registro
    dei problemi; `GET /v1/admin/store-check`, `POST …/run`.
  - *«Quali di questi hai?»*: `POST /v1/assets/held`, con il cancello di
    `GET /v1/assets/{ref}`, e `verified_at`.
  - *Lo scarico*: `GET /v1/rooms/{id}/download` e `…/versions/{pin}/download`
    (`em-room-download/1`), con ripresa per impronta e `Range`, per
    `room_export` di LF1.

- **Le politiche 3 e 4 del guidatore** (E.D., 25 dic 2026; MICRO del 27 dic).
  - *Solo il grafo, con poca linea*: `POST /v1/rooms/{id}/sync?peer=…&mode=graph`
    consegna timbri, corpus e stanza **senza i byte**. I file che il pari non ha
    partono come riferimenti **in viaggio** (`in_transit`, ognuno con la casa che
    ha sul mittente); la porta `POST /v1/sync/room` li accetta senza 409, li conta
    e li segna accanto alla casa del file (`asset_homes`, segno `away`), col nome
    del nodo letto dalla firma. Si chiudono da soli quando i byte arrivano; il
    giro pieno dopo richiede la differenza come sempre, nessun registro.
    `POST /v1/sync/ask` risponde `awaited`; `GET …/sync-plan` e il resoconto della
    consegna mostrano la lista `in_transit` col suo conto, accanto alle quattro
    famiglie; l'inventario della stanza segna le righe in viaggio.
  - *La finestra con l'ora del campo*: `PUT /v1/admin/sync/auto` accetta
    `window: {"from": "22:00", "to": "06:00", "tz": "Europe/Rome", "outside":
    "nothing"|"graph"}`. Senza `tz` (o con un fuso sconosciuto) la finestra si
    scrive ma resta spenta e la risposta lo dice; la mezzanotte scavalcata è il
    caso normale; ore scritte male → 422. `GET`/`PUT` mostrano `next_round`
    (quando, all'ora UTC e del campo, e che cosa farà) e `next_in_window`.
  - *Prima il leggero* (politica 5): no, per ora — nessun derivato creato dal nodo.

- **Il numero di pratica si legge anche da un'altra origine** (E.D., 26 dic 2026,
  domanda 1 di MICRO-PT128). `X-EM-Problem` e `X-EM-Room-Unreadable` sono fra gli
  header che il CORS mostra: EMStudio, sul web e sul desktop, li legge anche su un
  502 o un 503 voluti, dove il numero sta solo lì.
- **Gli errori degli strumenti arrivano al registro, col consenso** (MICRO-DTC9,
  26 dic 2026, «Concordo su tutto»).
  - `POST /v1/problems/report` è accesa (`EM_PROBLEMS_CLIENTS=0` la spegne):
    riceve solo da chi ha fatto l'accesso e solo con `consent: {"given": true,
    "at": …}`; senza, `403` e niente scritto. Un nodo senza accesso non riceve.
  - Campi ammessi, elenco chiuso: `error`, `trace`, `version`, `system`,
    `gesture`, `tool`; il resto si scarta senza leggerlo. Il nodo oscura anche
    lui percorsi del disco, indirizzi, stringhe opache, token ed e-mail; resta
    solo il nome di un file di codice. Tetto di 64 KiB e di 30 rapporti per
    persona e 600 per nodo ogni 10 minuti (`413`, `429`).
  - Una voce per persona (`same_as` unisce lo stesso errore), tenuta 30 giorni
    (`EM_PROBLEMS_CLIENT_DAYS`). `DELETE /v1/problems/consent` cancella tutto
    ciò che la persona ha mandato, anche quello ancora in coda.
  - La pagina dell'operatore distingue gli errori degli strumenti da quelli del
    nodo (filtro `origin`), con la versione dello strumento.
  - `/v1/health` → `tool_errors` dice se il nodo riceve, per quanti giorni
    tiene, le rotte, i campi e i tetti; `capabilities.tool_errors`.
- **L'embargo rovinato si segnala, e il nodo tiene un registro dei problemi**
  (MICRO-DTC8, 26 dic 2026, «ok alle 5 domande» di RIP2 e «un log sul server
  che registri tutti i problemi»).
  - *Un embargo rovinato non sparisce in silenzio* (`app/rights_damage.py`): nel
    documento che si legge si cercano i pezzi che portano o potrebbero portare
    diritti e che il cammino dei diritti salterebbe (un nodo d'embargo senza
    `id`, un `data` che non è un oggetto, un arco `has_embargo` che punta a
    niente, l'embargo dello studio che la libreria non legge…). Al cancello e
    nel giro all'accensione si apre il guasto di DTC6 d'origine `rights` e i
    file coinvolti restano chiusi nel libro delle riparazioni finché una
    persona non li riapre; quelli della stanza se non si sa quali. La stessa
    rovina riletta non li richiude. Misurato sulle 171 stanze del nodo di
    sviluppo: nessuna toccata.
  - *Ripristinare con persone dentro*: `restore-revision` si comporta come la
    riparazione — copia di lavoro congedata, `room_repaired` e 4409, punto di
    compattazione; la risposta dice `retired_members`.
  - *Una stanza che non si apre lo dice*: `room_unreadable` e chiusura 4503 sul
    socket, 503 con `X-EM-Room-Unreadable` sulle rotte, `may_repair` per chi può
    riparare (dalle concessioni, mai dal documento); `host_info.room_fault`.
  - *Il registro dei problemi* (`app/problems.py`): 5xx con traccia, righe
    WARNING/ERROR dei moduli, guasti delle stanze, sincronizzazioni fallite,
    accensioni e arresti, raggruppati con numero di pratica (`X-EM-Problem`).
    In Postgres (`node_problems`), in un file o in memoria; niente segreti né
    corpi, persone come id interno che scade; coda con tetto, 90 giorni e 5000
    voci regolabili; `GET /v1/admin/problems`, l'export in un file, «risolto» e
    la riapertura da sola; il pannello *Problemi* della pagina dell'operatore;
    righe del container con orario e livello. `POST /v1/problems/report` per
    gli strumenti c'è ma è spenta (`EM_PROBLEMS_CLIENTS=1`).

- **Le quattro risposte di E.D.** (MICRO-DTC7, 25 dic 2026, «ok a tutto
  comprese proposte» sulle domande di DTC3–DTC6).
  - *Le stanze rotte si scoprono all'accensione* (`app/room_sweep.py`): appena
    il nodo è pronto un giro in sottofondo legge il documento di ogni stanza
    con la lettura del cancello e apre i guasti di DTC6. Non ritarda l'avvio né
    `/v1/health`, non apre copie di lavoro, una stanza alla volta con una pausa,
    salta i documenti oltre `EM_ROOM_SWEEP_MAX_MB` (64 MB); `EM_ROOM_SWEEP=0` lo
    spegne; `/v1/health` dice a che punto è in `room_reads.sweep`, senza nomi.
  - *La prova generale dei permessi in Postgres*, su una copia dei file della
    pila e un Postgres a parte: `migrate --dry-run` con
    `EM_PERMISSIONS_STORE=postgres` spostava davvero le case all'import dei
    moduli. Corretto: la riga di comando fissa i file prima di importare, e
    chiude il suo pool.
  - *Le parole dell'autore*: chi può cambiare le parole di un file (autore, chi
    l'ha portato, editor della casa) ne manda gli appunti anche senza ruolo
    nella stanza, con `POST …/objects/{sha}/hints` o come quarta parte del
    deposito. Solo le parole: né byte, né timbro, né atti del record.
  - *La strada d'origine di un timbro*: `origin_via` in ogni deposito, sui tre
    archivi; la colonna si aggiunge senza toccare una riga, e i depositi di
    prima restano «non nota» (`null`). La sincronizzazione la conserva a ogni
    passaggio; un nodo che non la manda dà «non nota».
  - *Regola confermata*: fra due descrizioni vince la più recente, scritta in
    `docs/REST-API.md` col limite degli orologi.

- **Il timbro viaggia col registro fra campo e centro** (MICRO-DTC5, E.D. 25
  dic 2026, decisione 8 del primo studio). La corsia del corpus della
  sincronizzazione (`POST /v1/sync/corpus`) porta una sezione `stamps` accanto
  al registro: i byte del timbro in base64, digest, sha256, `covers`, i
  depositi; e `words`, la storia delle parole voce per voce. Mai fusi: chi
  riceve li passa a `stamp_index.dissolve` con `via: sync:<nodo>` e i depositi
  d'origine. Partono prima dei byte, in una busta propria; la domanda
  `POST /v1/sync/ask` chiede quali timbri il pari ha già (e con quali
  depositi), così rifare la consegna non aggiunge niente. Verso un pari vecchio
  i timbri restano a casa e il resoconto lo dice (`stamps.left_home`); da un
  pari vecchio, i timbri che manda come oggetti si prendono dal bucket come fa
  la migrazione (`stamp_index.dissolve_links`, che ora la migrazione usa).

- **Permessi in Postgres, bucket privato per regola** (MICRO-DTC3, E.D. 25
  dic 2026, decisioni 2, 3, 4, 6, 7 del primo studio). Le ACL per stanza e le
  case degli asset passano in `room_acl` e `asset_home`, dietro le interfacce
  di prima (`app/permissions_store.py`): al primo avvio con la tabella vuota i
  file entrano in una transazione sola, riletti e confrontati, o niente; i file
  restano; `EM_PERMISSIONS_STORE=files` è il ritorno e `python -m
  app.permissions_store back|verify|migrate` gli attrezzi. `digest_rights`
  (`app/digest_rights.py`) è la fotografia dell'indice dei digest con la
  revisione della stanza, senza il verdetto dell'embargo; il cancello non la
  legge. Nuova `GET|HEAD /v1/assets/sha256:<hex>`, l'indirizzo pubblico di un
  asset, dagli stessi cancelli della rotta per stanza, Range compreso. All'avvio
  il server prova una lettura e un elenco anonimi del bucket: log, campo
  `bucket_privacy` in `/v1/admin/storage`, e con `EM_REQUIRE_PRIVATE_BUCKET=1`
  (messo nel deploy OpenShift) non parte. Tolta dal `Caddyfile.dev` la strada
  `/assets/*` verso RustFS, che nessuno usava. Documentato che Cantaloupe legge
  il bucket con credenziali sue, e che bastano di sola lettura.

- **Il timbro nell'indice, byte per byte, e la descrizione che si aggiorna**
  (MICRO-DTC1, E.D. 25 dic 2026, dopo i due studi del 25). `POST
  …/objects/{sha}/stamp` non scrive più il timbro nel bucket e non lo
  riscrive: i byte ricevuti entrano nell'indice dei timbri
  (`app/stamp_index.py`, `dissolve`/`rehydrate`; Postgres `dtc_stamp` e
  `dtc_stamp_deposit`, o una directory accanto agli snapshot) e `stamp_ref` è
  lo sha256 di quei byte. **Due timbri che si contraddicono restano entrambi**:
  niente più 409, `…/dtc` risponde con l'elenco, `agree` e dove differiscono.
  Lo stesso timbro dalla stessa persona nella stessa stanza non aggiunge
  righe. I **timbri di cartella** (`digest_covers: members`) si accolgono
  senza un oggetto, legati ai membri. `POST …/objects` accetta una terza
  parte facoltativa `stamp`. Nuove: `GET …/objects/{sha}/stamp` (byte
  identici; con più timbri `300` e l'elenco), `GET …/stamp/{stamp}`, `POST
  /v1/rooms/{room}/stamps` (zip, nomi `.stamp.json` e `.also-<h8>` di
  dtcstamp). Atto nuovo del registro **`description`** (titolo e descrizione
  sul nodo risorsa, una voce per digest, con la storia), e all'arrivo di un
  timbro `self.label`/`self.description` riempiono solo ciò che è vuoto.
  `scripts/migra_timbri_nell_indice.py` per i timbri già nel bucket (i byte
  restano). `tests/test_stamp_index.py`, `tests/test_stamp_door.py`,
  `tests/test_migra_timbri_nell_indice.py`.

- **Che cosa diventa, nella stanza, il modello di una serie** (MICRO del 26 dic,
  regola di E.D. del 23 dic alle 20:15, con le quattro componenti del 24;
  s3Dgraphy dev238). La ricostruzione passa alla libreria le unità della serie,
  la data degli scatti, il nome della serie e l'epoca: ne esce un documento
  della campagna (gli scatti come file, le US con `has_documentation`) e, solo
  se il modello è collocato (`absolute`), un RM delle US, del documento e
  dell'epoca che copre la data, o di una «Stato attuale» nuova. ODM nudo
  (`local`) resta un file del documento: niente RM, niente epoca, niente
  trasformazione. **La data d'acquisizione** in ordine di fiducia — l'istante
  del campo (`taken_at` sull'evento di scatto), l'EXIF dei byte (Pillow), la
  data della serie — e `result.acquired_from` dice quale. **Mesh, nuvola,
  camere e archivio** arrivano come `products` sul D7 (prima restavano solo
  sul lavoro). **Una US nominata e assente non è più un 404**: il lavoro va
  avanti, non scrive l'arco, la nomina in `result.missing_subjects` e negli
  avvisi; senza `subject` valgono le US che la serie stessa nomina. Con una
  s3Dgraphy di prima (il pin resta a dev235 finché la dev238 non è su PyPI) il
  server scrive la forma vecchia (`NEW_LANDING`), e le prove della forma nuova
  si saltano dicendo perché. `tests/test_il_modello_della_serie.py`.

### Aggiunto

- **La scorta del nodo** (24 dic 2026, MICRO del 27 dic, dopo PT110 di
  EMStudio). Il nodo tiene in casa le risorse pubbliche di StratiGraph e le
  serve: `GET /v1/training/catalog`, `GET /v1/training/{pid}.emtraining`,
  `POST /v1/training/open` e `/check` con il motore di EMStudio preso com'è
  (`app/vendor/training/em_training.py` 1.1.0, allineato da `sync-scorta.sh`;
  `open` non scarica indirizzi: `403 url_not_served`), `GET /v1/scorta` con
  che cosa c'è e **che cosa non è arrivato e perché**, `POST
  /v1/admin/scorta/update` ai gestori. Un elenco solo (`scorta.json` di
  EMStudio). Da campo e istituzionale si riempie da sé, in sottofondo (alla
  partenza e a ogni ritorno della rete); ripresa dei download interrotti,
  sha256 prima di sostituire, riserva di disco per foto e modelli del campo.
  L'immagine porta percorsi e vocabolari A/B del giorno della build. Oggi
  entrano percorsi e vocabolari A/B; le altre voci dell'elenco sono dette come
  buchi (`not_built`). Console: pagina «Risorse». `docs/SCORTA.md`.

- **La ricostruzione dichiara gli stati della collocazione** (24 dic 2026,
  MICRO del 26 dic, s3dgraphy dev235). `POST /v1/photogrammetry` dichiara le
  quattro componenti della collocazione: in modo `local` scala, orizzontamento,
  orientamento e posizione `arbitrary` (ODM senza punti non ne misura nessuna),
  in `absolute` `control`; il lavoro lo ripete in `result.placement`.
  `subject` accetta una lista di US: un modello, un `has_linked_resource` per
  ciascuna (`result.subjects`); una US che non è nella stanza è `404` prima del
  lavoro. I rifiuti di s3Dgraphy su modo e marker (`absolute` senza punti, con
  meno di tre punti visti, senza CRS; punti in `local`; modo sconosciuto) sono
  `400` **prima del 202**: prima il motore girava e il lavoro falliva alla fine.
  Le viste della stanza (`roomview`, le registrazioni) non mostrano più nodi e
  archi tolti (lapidi del CRDT); `changes_since(detail=True)` le legge ancora
  per i nomi.

- **Il deposito di pyArchInit: tre punti** (14 dic 2026, decisioni di E.D. sulle
  segnalazioni di Enzo Cocca). (1) Un autore senza ORCID (`who.author` senza
  `who.author_orcid`) è tenuto per nome, e la risposta di `POST …/objects` porta
  il nuovo campo `warnings` con «author without ORCID: kept by name» (raccoglie
  gli avvisi degli atti). (2) Un `target.lot_name` che designa un lotto già nel
  registro di altro `dtc_kind` è rifiutato con `409`, come `lot_id`; l'id del
  nome viene da `s3dgraphy.dtc.named_acquisition_id`, non da una copia della
  regola. (3) `docs/REST-API.md` § «Correcting a story»: si corregge licenza,
  autore o embargo con `POST /v1/corpus/append`, atto `attribution`, con
  l'esempio vero. Richiede s3dgraphy con `named_acquisition_id` (dopo dev194).

- **Le famiglie diventano strumenti** (13 dic 2026, NIGHT MCP2). La superficie
  MCP offre, accanto alle operazioni generiche, gli strumenti tipizzati delle
  famiglie F01–F04, F07 (allegare), F08, F10, F11, letti dal frasario di
  stratigraph-templates (`sync-phrasebook.sh` → `app/vendor/phrasebook/`,
  `app/phrasebook.py`, `app/family_tools.py`). Ogni strumento propone e non
  scrive; porta la frase di rilettura in en/it e la classe di rischio. Le
  operazioni delicate (togliere, cancellare, cambiare un valore scritto) non
  sono mai dirette, nemmeno con la scrittura diretta accesa, e si confermano
  solo con un gesto esplicito (`gesture`: touch, click, keyboard; mai voice),
  in MCP e in REST. Campo `source` sull'operazione (registrazione, secondi,
  versione della trascrizione, motore, strada, frase), scritto nel registro, e
  `operations_from_recording` per ritrovare che cosa rivedere. F05 e F06
  dichiarati non disponibili con la ragione. `/v1/node` dichiara il frasario
  (`phrasebook`: versione, frasi locali da `EM_PHRASEBOOK_DIR`, famiglie);
  risorse `em://phrasebook` e `em://phrasebook/phrases`. `POST /v1/ask/usage`
  registra nel conto un uso diretto di un modello dell'elenco (trascrizione in
  streaming). Pagina nuova del manuale: `docs/MCP.md`, per ARC e ATRIUM.

### Cambiato

- **MinIO esce, RustFS entra** (18 ott 2026). MinIO community è deprecata; la
  prova del 17 ottobre aveva misurato RustFS 1.0.2 con smoke e suite invariati.
  - **Dev stack:** i servizi `minio` / `minio-init` diventano `rustfs` /
    `rustfs-init` (`rustfs/rustfs:1.0.2`, pinnata col digest; il bucket con una
    `PUT` SigV4, senza `mc`), volume nuovo `rustfs_data`, `Caddyfile.dev`
    `/assets/*` → `rustfs:9000`. In `.env.dev` le chiavi sono `RUSTFS_*`; server,
    catalogo e chatbot ricevono tutti `EM_ASSET_S3_*`. La pila di prova
    (`docker-compose.rustfs.yml`, `README-RUSTFS.md`) è tolta: ha fatto il suo.
  - **Server:** il client è `boto3` (`app/s3client.py`), non più `minio-py`;
    extra `[s3]` = `boto3>=1.34`. Via gli alias `Minio*`. Si leggono solo
    `EM_ASSET_S3_*` (e `EM_ASSET_S3_CONSOLE_URL`). Il controllo di salute del
    nodo si chiama `s3` e bussa a `<endpoint>/health`.
  - **Ovunque, lo stesso giorno:** il ruolo di produzione (`heriverse-ansible`),
    Heriverse-Docker, il catalogo, il chatbot, s3Dgraphy (`s3_backend`,
    `ingest_s3_resource`), EM-tools ed EMStudio. Gli asset della pila di
    sviluppo sono stati copiati e verificati (9672 oggetti, 5,77 GB); i nomi
    `MINIO_*` non sono più né letti né riconosciuti.

### Aggiunto

- **Il primo giorno di un nodo istituzionale** (19 nov 2026, mattina; punto 4
  dell'audit del 18). `docs/FIRST-DAY.md`, in inglese, con tre persone —
  l'archeologa che dirige lo scavo ed è la prima operatrice, il dottorando, la
  collega di un altro istituto invitata a leggere — e ogni passo eseguito
  sullo stack riavviato come nodo `institutional`: il primo operatore nominato
  da `EM_OPERATORS`, chi può creare una stanza il primo giorno, la stanza,
  l'invito, che cosa risponde il nodo all'invitata **prima** che abbia una
  stanza (nove porte, con le frasi del nodo), come si toglie qualcuno da una
  stanza e dal nodo. I passi che oggi si fanno a mano sono scritti come tali:
  l'utente Keycloak del primo operatore (il flusso di primo accesso collega e
  non crea), l'operatore su OpenShift (`EM_OPERATORS: ""` e nessun ruolo
  `em-operator` nel realm), i cinque account di sviluppo che il realm importato
  si porta dietro, la collega esterna che va aggiunta in People prima che il
  link serva, l'account non disabilitato su un realm i cui username non sono
  iD. Collegato da `docs/index.md` e da `docs/USER-MANAGEMENT.md`.
- **Quello che il nodo fa, scritto** (E.D. 19 nov 2026, notte). Delle 84 rotte
  `/v1` dello schema OpenAPI, 23 non comparivano in nessun documento.
  - **`docs/NODE-ADMIN-API.md`**: l'API della console — chi può bussare
    (`whoami` che non rifiuta, il `403` con la sua frase), persone per ORCID,
    password da campo, togliere una persona, la stanza che nessuno può più
    gestire, il registro, la chiave del nodo e la lista di fiducia, il
    pacchetto di persone firmato (export, preview che non cambia niente,
    import), il cestino. **`docs/VOCABULARIES-API.md`**: i due lati del
    gestore dei vocabolari, con la fascia C che non esce mai. Il `restore` di
    una stanza in `docs/REST-API.md`, accanto al cestino. Ogni esempio eseguito
    sullo stack di sviluppo il 18 novembre; le abbreviazioni dichiarate.
  - **`tests/test_docs_cover_routes.py`**: una rotta `/v1` che non compare in
    `docs/` (né nella prosa del README: la sua tabella non conta, è già tenuta
    uguale al codice) fa rosso. Eccezioni dichiarate nel test, oggi nessuna.
  - **Tre operationId doppi tolti**: `upload_status`, `get_asset` e
    `download_asset` erano un solo `api_route` per GET e HEAD; ora due
    registrazioni con `operation_id` espliciti, uguali a quelli che lo schema
    già pubblicava. FastAPI non avvisa più; il test lo controlla.
  - **Sphinx e Read the Docs** come in s3Dgraphy e stratigraph-templates:
    `docs/conf.py` (MyST, i documenti non riscritti; i link a file fuori da
    `docs/` mandati su GitHub da una trasformazione), `docs/requirements.txt`,
    `.readthedocs.yaml` (con `fail_on_warning: true`), `docs/index.md` come
    porta per tre lettori — il terzo, chi lavora in una stanza, dichiarato
    ancora senza manuale. `sphinx-build -W docs docs/_build` passa.

- **Il nodo dentro OpenShift** (E.D. 19 nov 2026, notte). `deploy/openshift/`:
  kustomize con `base/` (Deployment con init container di preflight, Service,
  Route sotto `/em` con `rewrite-target: /` come `handle_path` di Caddy,
  ConfigMap, Secret vuoto coi nomi delle chiavi, PVC), tre componenti «ve lo
  diamo noi» (`postgres-nostro`, `s3-nostro`, `keycloak-nostro` solo per prove)
  e due overlay (`casa`: tutto della casa; `portatile`: tutto nostro).
  `deploy/openshift/README.md` classifica le 101 variabili lette da `app/` più
  le due di s3Dgraphy in obbligatorie / facoltative col default / segrete;
  `ASKING-THE-HOUSE.md` è la pagina per gli amministratori.
  - **`app/preflight.py`** (`python -m app.preflight`): rifiuta con una frase
    per variabile un ambiente senza tipo di nodo, indirizzo pubblico https,
    OIDC, `EM_SNAPSHOT_DIR` scrivibile e store degli asset. Lo chiama solo il
    manifesto: il server, altrove, parte ancora senza configurazione.
  - **Le sonde chiedono tutte `/health`**: misurato, `/v1/node` risponde 200
    anche lui ma interroga i vicini (6 s se non rispondono).
  - `tests/test_preflight.py` 28: ogni obbligatoria tolta da sola è rifiutata
    per nome; ogni variabile letta dal codice è classificata nel README.

- **Il nodo serve i vocabolari che ha** (MICRO-PL02 «gestore dei vocabolari»,
  residuo (1) di MICRO-U, E.D. 18 nov 2026). La cartella è quella di s3Dgraphy,
  `vocab_dir()` (`EM_VOCABULARIES_DIR`, ora in `docs/DEPLOYMENT.md`).
  - **I pacchetti, per il gestore di un'altra macchina:**
    `GET /v1/vocabularies/catalog.json` nel formato di `vocab_catalog`
    (`{packages: [{id, version, snapshot_date, title, languages, license, tier,
    attribution, serves, sha256, url}]}`, `url` relativo: `<id>.emvocab.zip`,
    `?version=` se non è la più nuova) e `GET /v1/vocabularies/<id>.emvocab.zip`
    ricostruito dalla cartella (`s3dgraphy.vocabularies.vocab_package_bytes`;
    con uno s3Dgraphy che non l'ha, come il dev121 del pin, lo stesso zip fatto
    qui, leggendo sia `<id>/manifest.json` sia `<id>/<versione>/manifest.json`).
  - **Le letture del ponte di EMStudio** (`tools/em_vocab.py`) sul nodo, stesse
    forme: `GET /v1/vocab/installed`, `search`, `concepts`, `catalog`, `updates`
    — la pagina web funziona senza il ponte. `catalog`/`updates` vanno solo al
    catalogo centrale (un altro `url` è 400: una rotta pubblica non fa da proxy);
    `installed` non dice percorsi del disco del nodo.
  - **La fascia C non esce mai:** né lo stub né la copia scaricata sul nodo
    compaiono nel catalogo, in `installed`, in `search`, in `concepts`; lo zip
    risponde 403 con la ragione. Le letture sono pubbliche (un pacchetto A/B è
    fatto per viaggiare).
  - **Le scritture** del ponte (`POST /v1/vocab/install`, `remove`,
    `fetch-local`) stanno in `v1` (token) e chiedono la capacità di OPERATORE,
    lo stesso controllo di `/v1/admin/*`.
  - `app/vocabularies.py` (rotte dichiarate lì e montate da `main` su `v1_public`
    e `v1`, così `/docs` e la tabella del README le vedono), 7 test
    (`tests/test_vocabularies.py`).

- **Chi tiene un `.blend`: la prenotazione nella stanza** (MICRO-BLEND-OFFICINA-2,
  decisioni di E.D. D7/D8, 31 ott 2026). Verbo `hold` (`take` / `renew` /
  `release`, `force` per owner e admin) su una chiave = il percorso del `.blend`
  relativo al progetto; frame `holds` a tutti a ogni cambio (e alla porta, come
  quarto frame, solo se qualcuno tiene qualcosa); `hold_refused` con la frase e
  chi lo tiene. Scade 15 min dopo l'ultimo `take`/`renew` (non a ogni frame),
  una disconnessione non libera; un lettore vede ma non prende. In RAM come la
  presenza: un riavvio libera tutto, il `renew` successivo della stessa persona
  la riprende. Annunciato in `/v1/health` (`room_holds`) e in `host_info`
  (`holds`, `holds_ttl_seconds`). `app/holds.py`, `tests/test_holds.py`.

- **I gruppi chiusi viaggiano nelle stanze** (MICRO «globo, interazione» p.5,
  decisione di E.D., 23 ott 2026: tutto condiviso). Il frame `layout` porta
  anche `folded: {id: chiuso?}` (può portare solo quello): un gruppo del grafo
  va in `graphs.<id>.layout.folded_groups`, il gruppo che la vista di EMStudio
  fa per i paradati sciolti di un'unità (`implicit-pd:<unità>`, chiuso se
  nessuno lo apre) in `layout.open_implicit`. Si conserva come le posizioni
  (istantanea, REST, disco), passa agli altri, un id che il grafo non ha è
  scartato e detto, un lettore riceve `denied`. **Aprire un gruppo lo apre a
  tutti.** Come `moved_from` per le posizioni, la stanza ricorda in
  `layout.folded_from` i gruppi com'erano prima del primo cambiamento: chi entra
  dopo calcola la vista della Matrix su quella base, poi chiude e apre come gli
  altri (un layout intero la azzera). Detto in `host_info.layout_folded` e in
  `capabilities.room_layout_folded`. 10 test (`test_i_gruppi_chiusi_della_stanza.py`).

- **Le posizioni viaggiano nelle stanze** (MICRO «stanza, posizioni condivise»,
  decisioni di E.D., 23 ott 2026: anche quelle della Matrix sono della stanza).
  Prima il relay applicava le cinque operazioni del grafo e lasciava cadere un
  frame che non conosceva.
  - Frame `layout` sul socket, `{space, positions, whole?, swimlanes?, canvas?}`
    con il grafo nella busta: `space` vuoto è la Matrix (`layout.positions`), un
    id di gruppo è il suo interno (`layout.group_spaces`); `null` toglie una
    voce; `whole` sostituisce lo spazio («Ricalcola layout»).
  - Autorizzato come i verbi che scrivono (un lettore riceve `denied`),
    inoltrato agli altri con `author` e `connection_id`, **senza** passare da
    `em.apply_op`: vince l'ultimo arrivato. Tenuto in `graphs.<id>.layout` del
    documento della stanza, conta come lavoro da salvare (`unsaved`), quindi
    arriva nell'istantanea del JOIN (anche prima di un replay), nella lettura
    REST e sul disco. Non va nel registro delle operazioni.
  - `layout.moved_from`: da dove sono partiti i nodi della Matrix mossi dopo
    l'ultimo layout intero (`null` = non avevano posto). Chi entra dopo ci
    ricostruisce la base su cui gli altri hanno calcolato la loro vista, e poi
    sposta quei nodi; un layout intero lo azzera.
  - Limiti: 640 KB per frame (`layout_too_large`), 240 frame in 10 s per
    connessione (`layout_too_fast`), solo nodi del grafo (le voci sconosciute
    scartate e dette in `layout_result.dropped`; un gruppo che non c'è è
    `unknown_space`).
  - Dichiarato: `host_info.layout` (con `layout_limits`) e `/v1/health`
    `capabilities.room_layout`, `limits.layout_*`.

- **Cancellare una stanza, e tenere i suoi asset** (MICRO «spazio 3D 2»,
  Parte 6, decisioni di E.D., 16 ott 2026). L'API del nodo non aveva nessuna
  operazione per cancellare una stanza.
  - `DELETE /v1/rooms/{id}` con corpo `{"confirm": "<id>"}`: al **proprietario**
    della stanza e all'**operatore** del nodo (`app/operators.py`), a nessun
    altro — un admin della stanza è 403. Conferma assente o diversa → 400;
    stanza che non c'è → 404; qualcuno collegato → 409 (la sua sessione,
    uscendo, riscriverebbe il documento). La stanza si trova dai fatti DUREVOLI
    (registro, contenitore), mai aprendola: una copia vuota in memoria lasciata
    da una lettura non la rende cancellabile e non resta.
  - Toglie: la copia di lavoro (senza salvarla), il contenitore con **tutte**
    le sue revisioni in Postgres (un contenitore che un'altra stanza nomina
    resta, ed è detto), l'oplog, il record del registro, l'ACL (proprietario,
    membri, grant ai gruppi), gli inviti, gli upload riprendibili in sospeso,
    il registro dei `.blend` della stanza. I blob `.blend` restano.
  - **Gli asset non si cancellano mai con la stanza.** Uno che nessun'altra
    stanza cita (grafo) o tiene (upload), e che il corpus residente non
    documenta, diventa **orfano**: resta nello store, e il suo record in
    `asset_homes` porta `orphan: {orphaned_at, origin_room, deleted_by,
    media_type, size}`. Se la stanza era la casa, la casa passa alla prossima
    stanza che tiene i byte.
  - `GET /v1/admin/assets/orphans` (operatore; filtri `type`, `since`,
    `until`): gli orfani, ricontrollati a ogni chiamata — uno che un grafo cita
    di nuovo, ricaricato in una stanza, documentato nel corpus o sparito dallo
    store non è elencato.
  - `DELETE /v1/admin/assets/{ref}` resta com'era (409 su un asset citato da
    una stanza o dal corpus) e ora toglie anche il record dell'asset: un orfano
    cancellato esce dall'elenco.
  - Un orfano si **riusa** caricando gli stessi byte in una stanza: lo store
    non li riscrive (`created: false`), la stanza diventa la sua casa e il segno
    d'orfano cade. Caricato «in» un nome che non è una stanza resta orfano.
  - `GET`/`HEAD /v1/admin/assets/{ref}` («Scarica» nella lista degli orfani
    di EMStudio): l'operatore scarica un asset senza passare da nessuna stanza
    — un orfano non ne ha una che possa servirlo. Nessuna stanza letta, aperta
    o creata; i byte in streaming a pezzi (`read_range`), `Content-Type` il
    tipo registrato (altrimenti `application/octet-stream`), `Content-Length`,
    `ETag` il riferimento, `Content-Disposition: attachment;
    filename="<hex>.<ext>"`. 400 riferimento storto, 403 non operatore, 404
    non nello store.
  - `delete(room_id)` opzionale sugli store per stanza (snapshot ×3, registro,
    ACL, inviti, registro `.blend`), `UploadSessions.for_room`.
  - `tests/test_cancellare_una_stanza.py` (23 prove); `test_api.py` e
    `test_rooms_register.py` aggiornati: la cancellazione adesso esiste.

### Corretto

- **Una lettura su una stanza che non c'è non apre una copia di lavoro**
  (MICRO-HEAD-NON-APRE-LA-STANZA, 16 ott 2026). Misurato il 15 ottobre
  (s3Dgraphy, room-import, fase C): un `HEAD …/rooms/<id>/asset/sha256:…` su una
  stanza non ancora creata faceva costruire e TENERE al nodo una copia vuota in
  memoria; il `POST /v1/rooms` successivo scriveva le sezioni nello store, ma la
  semina veniva rifiutata («the graph … is not in this study») e alla chiusura la
  copia vuota era salvata sopra le sezioni.
  - `RoomRegistry.exists` / `RoomRegistry.find` (`app/rooms.py`): una lettura
    trova la stanza se è viva, dichiarata o ha il suo contenitore nello store
    (stanza di prima del registro), altrimenti `None`, senza aprire né tenere
    niente.
  - Le letture rispondono **404** su una stanza che non c'è: `GET`/`HEAD` di
    `…/asset/{ref}`, `GET …/asset-home/{ref}`, il manifest IIIF, e ogni
    `GET`/`HEAD` che passa da `_acting_role` (`GET /v1/rooms/{id}`, `…/members`,
    `…/blend-backups`, …). Prima rispondevano 200/403 e aprivano la stanza;
    `GET /v1/rooms/{id}` scriveva anche l'ACL (il bootstrap del proprietario).
    Le scritture (sessione WebSocket, `PUT` dei membri, operazioni) aprono la
    stanza come prima.
  - Uno store che non risponde alla domanda «esiste?» dà 503, non 404 né i byte.
  - `POST /v1/rooms` che scrive le sezioni lascia andare una copia aperta prima
    della nascita, se nessuno è collegato e non ha lavoro non salvato.
  - **Cambia per chi chiama**: leggere un asset attraverso il nome di una stanza
    mai creata ora è 404 (prima 200, «caso (i)»). Gli smoke `smoke.py` e
    `smoke_embargo_viewer.py` dichiarano la loro stanza prima di leggerla;
    `smoke_corpus_resident.py` si aspetta 404 per la stanza inventata.
