#!/usr/bin/env bash
# The password for the field, for ONE ORCID iD.
#
#   ./dev-stack/offline-password.sh 0000-0002-1825-0097
#
# «L'accesso sul campo» (E.D., 1 Oct 2026): without internet a person signs in to
# the node with the iD and a password of the node, and the node attests the
# identity until the network comes back. The rule is the one the API applies
# (`POST /v1/admin/people/{orcid}/password`, `app/people.py::password_way`,
# E.D., 26 Dec 2026) — a password is given when ONE of these holds:
#
#   1. ORCID verified the iD HERE: the Keycloak user is LINKED to the realm's
#      ORCID identity provider (asked of Keycloak, as before);
#   2. a TRUSTED institutional node attests it: read from the node's register
#      of people (`verified_by` + the trust list), never from Keycloak — the way
#      a field node has, since it never talks to ORCID;
#   3. the node manager added the person knowingly without a network
#      (`unverified`): discouraged, never forbidden; the person is marked «not
#      verified» until the reconciliation, and this script says so.
#
# When none holds, the refusal says what is missing and how to get it.
#
# The register is read where it is: `EM_PEOPLE_DIR` when set (a directory with
# `people.json` and `trusted-nodes.json`), otherwise inside the server's
# container (`EM_SERVER_CONTAINER`, default em-dev-server) with the server's own
# code and configuration.
#
# The password is chosen BY THE PERSON AT THE PROMPT (asked twice, not echoed):
# never an argument, never an environment variable, never in a log. It is
# TEMPORARY: the person changes it at the first use (Keycloak asks).
# Non-interactively it reads the two lines from stdin.
#
# Exit: 0 set · 1 Keycloak unreachable · 2 not an iD / the two entries differ /
#       too short · 3 no user for this iD (not accredited: ./accredit.sh) ·
#       4 none of the ways holds (the sentence says which and how).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=kc-admin.sh
source "$HERE/kc-admin.sh"

case "${1:-}" in
    ""|-h|--help) sed -n '2,36p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
esac
ORCID="$(python3 "$HERE/../app/accredited.py" --check "$1")" || exit 2

kc_login
ID="$(kc_user_id "$ORCID")"
if [[ -z "$ID" ]]; then
    KC_EXIT=3 kc_die "$ORCID has no user on this node: it is not accredited.
  Add it to dev-stack/accredited.yaml and run ./accredit.sh; then the person
  logs in once with ORCID, and only then the offline password can be given."
fi

LINKED="$(kc_api GET "/users/$ID/federated-identity" | python3 -c '
import json, sys
try:
    links = json.load(sys.stdin)
except ValueError:
    links = []
print("yes" if any(l.get("identityProvider") == sys.argv[1] for l in links) else "")' \
    "$KC_ORCID_IDP")"
# the second and third ways are read from the register of people, never from
# Keycloak: one JSON line from `python -m app.people password-way`
register_rule() {
    local container="${EM_SERVER_CONTAINER:-em-dev-server}"
    if [[ -n "${EM_PEOPLE_DIR:-}" ]]; then
        (cd "$HERE/.." && python3 -m app.people password-way "$1")
    elif command -v docker >/dev/null 2>&1 \
            && [[ "$(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null)" == true ]]; then
        docker exec "$container" python -m app.people password-way "$1"
    else
        printf '{"way": null, "why": "the register of people could not be read (no EM_PEOPLE_DIR, and no running container %s): set EM_PEOPLE_DIR to the directory with people.json, or run this where the node runs"}\n' "$container"
        return 5
    fi
}
json_field() {
    python3 -c 'import json,sys
try:
    print(json.loads(sys.stdin.read() or "{}").get(sys.argv[1]) or "")
except ValueError:
    print("")' "$1"
}

WAY="orcid"
if [[ -z "$LINKED" ]]; then
    RULE="$(register_rule "$ORCID" || true)"
    WAY="$(printf '%s' "$RULE" | json_field way)"
    if [[ -z "$WAY" ]]; then
        WHY="$(printf '%s' "$RULE" | json_field why)"
        case "$WHY" in
            "the register of people could not be read"*|"this process sees no register"*) WHY="$ORCID never logged in with ORCID on this node (no link to the identity
  provider «${KC_ORCID_IDP}»), and the other way — attested by a trusted institutional
  node — could not be checked: $WHY" ;;
            "") WHY="the register of people gave no answer for $ORCID" ;;
        esac
        KC_EXIT=4 kc_die "$WHY"
    fi
    if [[ "$WAY" == declared ]]; then
        echo "⚠ $(printf '%s' "$RULE" | json_field note)" >&2
    fi
fi

ask() {
    local prompt="$1" value
    if [[ -t 0 ]]; then
        read -r -s -p "$prompt" value; echo >&2
    else
        IFS= read -r value || true
    fi
    printf '%s' "$value"
}
P1="$(ask "offline password for $ORCID: ")"
P2="$(ask "again: ")"
[[ "$P1" == "$P2" ]] || KC_EXIT=2 kc_die "the two entries differ: nothing changed"
# il minimo: 4 su un nodo che si dichiara da campo, 8 altrove (E.D., 29 dic
# 2026, `app/field_entry.py`): la stessa regola del server, dichiarata là
MIN_LEN=8
[[ "$(kc_env_of EM_NODE_KIND "")" == field ]] && MIN_LEN=4
# …e 4 per un utente di collaudo su ogni nodo (E.D., 1 gen 2027,
# `field_entry.min_length_for`): la password debole è della persona
[[ "$WAY" == trial || "$WAY" == test ]] && MIN_LEN=4
[[ ${#P1} -ge $MIN_LEN ]] || KC_EXIT=2 kc_die "at least $MIN_LEN characters: nothing changed"

# The password goes through stdin (a here-string is a shell builtin), so it is in
# no command line; the here-string's own trailing newline is the one removed.
BODY="$(python3 -c '
import json, sys
value = sys.stdin.read()
value = value[:-1] if value.endswith("\n") else value
print(json.dumps({"type": "password", "temporary": True, "value": value}))' <<< "$P1")"
P1=""; P2=""
kc_api PUT "/users/$ID/reset-password" - <<< "$BODY" >/dev/null
BODY=""
[[ "$KC_CODE" == 204 ]] || kc_die "Keycloak refused the password (HTTP $KC_CODE): \
the realm's password policy may want more"
case "$WAY" in
    attested) BY=" (attested by «$(printf '%s' "$RULE" | json_field verified_by)»)" ;;
    declared) BY=" (NOT VERIFIED: reconcile at the first contact with the institutional node)" ;;
    *)        BY="" ;;
esac
echo "✔ $ORCID: temporary offline password set$BY. The person changes it the first time they log in."
