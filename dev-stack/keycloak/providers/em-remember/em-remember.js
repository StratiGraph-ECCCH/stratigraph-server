/*
 * RESTA COLLEGATO, ANCHE PASSANDO DA ORCID (1 gen 2027, MICRO-angolo-6).
 *
 * Keycloak 24 ricorda una sessione («Remember me») soltanto quando la casella
 * arriva col modulo della password: la strada del fornitore esterno non la
 * porta (misurato su 24.0.4: nessuna classe del broker legge la nota
 * `remember_me`). La porta del nodo e EMStudio chiedono allora la casella
 * PRIMA di mandare a ORCID e la passano nella richiesta come `em_remember=1`;
 * Keycloak tiene i parametri in più della richiesta come note del client
 * (`client_request_param_<nome>`). Questo autenticatore, nel flusso che il
 * realm fa girare dopo ogni accesso con ORCID (postBrokerLoginFlowAlias),
 * mette la nota che il modulo della password avrebbe messo. Nient'altro: non
 * legge persone, non decide chi entra, e senza la casella non fa niente.
 *
 * Si carica solo con `--features=scripts` e il jar in /opt/keycloak/providers.
 * Lo aggancia `python -m app.stay_logged_in --apply`, e solo se c'è.
 */
function authenticate(context) {
    var asked = authenticationSession.getClientNote("client_request_param_em_remember");
    if (asked == "1" && realm.isRememberMe()) {
        authenticationSession.setAuthNote("remember_me", "true");
    }
    context.success();
}
