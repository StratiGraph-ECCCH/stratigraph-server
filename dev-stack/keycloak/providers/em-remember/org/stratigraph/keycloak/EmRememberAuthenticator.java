/*
 * RESTA COLLEGATO, ANCHE PASSANDO DA ORCID.
 *
 * MICRO-angolo-6 (1 gen 2027) l'ha scritto in JavaScript; MICRO
 * «l'autenticatore in Java» (1 gen 2027, decisione di E.D. delle 15:38) lo
 * riscrive in Java, con lo stesso comportamento, perché un autenticatore in
 * JavaScript Keycloak 24 lo carica solo con la funzione d'anteprima `scripts`,
 * e a chi amministra un nodo si chiede un file, non una funzione in prova.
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
 * Lo aggancia `python -m app.stay_logged_in --apply`, e solo se Keycloak l'ha
 * caricato.
 */
package org.stratigraph.keycloak;

import org.keycloak.authentication.AuthenticationFlowContext;
import org.keycloak.authentication.Authenticator;
import org.keycloak.models.KeycloakSession;
import org.keycloak.models.RealmModel;
import org.keycloak.models.UserModel;
import org.keycloak.sessions.AuthenticationSessionModel;

public final class EmRememberAuthenticator implements Authenticator {

    /** il parametro della porta, come Keycloak lo tiene fra le note del client */
    static final String ASKED = "client_request_param_em_remember";
    /** la nota che il modulo della password mette (org.keycloak.events.Details.REMEMBER_ME) */
    static final String REMEMBER_ME = "remember_me";

    static final EmRememberAuthenticator SINGLETON = new EmRememberAuthenticator();

    @Override
    public void authenticate(AuthenticationFlowContext context) {
        AuthenticationSessionModel session = context.getAuthenticationSession();
        if ("1".equals(session.getClientNote(ASKED)) && context.getRealm().isRememberMe()) {
            session.setAuthNote(REMEMBER_ME, "true");
        }
        context.success();
    }

    @Override
    public void action(AuthenticationFlowContext context) {
        context.success();
    }

    @Override
    public boolean requiresUser() {
        return false;
    }

    @Override
    public boolean configuredFor(KeycloakSession session, RealmModel realm, UserModel user) {
        return true;
    }

    @Override
    public void setRequiredActions(KeycloakSession session, RealmModel realm, UserModel user) {
    }

    @Override
    public void close() {
    }
}
