# Looking after a node

*For the person who keeps one node running: the Raspberry Pi of a trial, the
field node of a campaign, the institutional node of a partner. You can use a
terminal; you did not write the server, and you do not need to read its code.
You will come to this page for one of two reasons: you have to do something,
or something is not working. The first is told in the order a season
follows; the second is at the end, under
[When it does not work](#when-it-does-not-work).*

This page explains the job and leaves the details to the pages that already
have them. Every variable, one by one, is in [Running a node](DEPLOYMENT.md);
the first day of an institutional node, with real requests, is in
[The first day](FIRST-DAY.md); every gesture of the console and the request
behind it are in [The node console](NODE-CONSOLE.md) and
[The node's own API](NODE-ADMIN-API.md); profiles and roles are in
[People, profiles and roles](ROLES-AND-USERS.md) and
[User management](USER-MANAGEMENT.md); what travels between two nodes is in
[Field ↔ cloud synchronisation](SYNC-FIELD-TO-CLOUD.md). When this page sends
you there, the answer is there and not here.

## What a node is

A node is the place where the studies of a project live as rooms, where the
people who work on them are known by their ORCID iD, and where the field
tools, EMStudio and Blender meet the same graph. It is always the same
software, and it declares what kind of node it is with one setting,
`EM_NODE_KIND`. A **personal** node is one person's computer and needs almost
no looking after; a **field** node goes to the excavation, often works with no
internet, and lets its team in with a password; an **institutional** node has
a public name, is reachable from anywhere, and lets people in with ORCID.

The kind is a decision of whoever installs the node, and the node holds itself
to it: the console checks it but never changes it. The Pi of a trial is
usually declared `institutional`, because it stands in for the institutional
node a real campaign will have. A node that declares no kind still works, and
the console keeps asking you to declare one. Where the setting is written, on
each way of installing a node, is at the top of
[Running a node](DEPLOYMENT.md#the-one-setting-that-is-the-same-everywhere--em_node_kind).

You can always ask a node what it is. Its **card**, `GET /v1/node` under its
address (for example `https://em.localhost:8443/em/v1/node`), needs no login
and says its name, its kind, its version, how people log in there and whether
it has trial users. The console says the same thing in its top bar, and
*Node health* adds what this kind of node still lacks.

## How people come in, and which door each node has

Every person is an ORCID iD, on every node. What changes from node to node is
how the node makes sure the iD belongs to the person in front of it.

| node | how a person logs in | what you do first |
|---|---|---|
| institutional | with ORCID | add the person in *People* before they log in for the first time |
| field | surname (or iD) and a password the person chooses | make sure they travel with the ticket, then give them their enrolment code or QR card |
| personal | the node's own password | nothing |

**On the first day of a field or institutional node, write who manages it.**
In the console, *Node health* → *The node's card* → *Who manages this node*:
one line, a person or an office. The line starts empty and the node never
fills it by itself, not even with the operators of its register, because the
card is public and a name goes there only when somebody writes it knowing
that. Until it is written the door has no name to give whoever asks for
access, and on a field node the sentence «not on the list» of the login by
name points nowhere. The preflight says so as advice
(`preflight: advice — Nobody has written who manages this node…`) and so does
*Node health*, among the other advice on the kind of node (`no-manager`);
neither stops the node. A personal node does not need it.

**On an institutional node** the door is ORCID. The realm lets a person in
only if an account with their iD already exists, so you add the person in
*People* first: the node creates the account, and the first time they log in
with ORCID it is linked to it. A colleague from outside, invited to a room with a link,
needs the same step. The link opens the room, not the node. An institutional
node gives no field passwords and offers none at its door, with one exception,
the trial users, described below. The first operator is a special case,
because nobody is inside yet to add them: [The first day](FIRST-DAY.md) tells
how that account is made outside the node.

**On a field node** the door is a password, and there are three ways to get
one. The usual way is the **one-time enrolment code**. When the institutional
node issues the twinning ticket (see below), it makes a code for each person
of the ticket whose iD ORCID has verified. Each person can read their own code
at the institutional node, whose manager can also print them as **cards with
a QR code** (*Synchronisation* → the field node → *Print the cards*, typing
the field node's address each time, because the institutional node does not
know it). The person frames the QR with their phone's camera, the field node's
enrolment page opens with their name already written, and they choose their
password. A code works once. It stays valid for 72 hours from the moment the
field node accepts the ticket, and never after the end of the campaign. The
second way is for somebody who arrives on site and is not in the ticket: you,
as the field node's manager, issue them a code from the *Field* panel, and you
vouch for their iD when you type it. If the iD is wrong, their work will hang
on an identity that does not exist, so read the check digit back to them. The
third way is the reset: in the same *Field* panel you find the person by name
and give them a temporary password, which they replace with their own at their
next login. After that, people log in with their **surname** and their
password. Two people with the same surname are told apart by their passwords.
On a field node a password may be as short as four characters, because it is
typed on a phone many times a day on the site's own network. The node says so
on its card and in the receipt it signs for the institutional node, so that
nobody mistakes it for a lapse.

The QR that opens the *enrolment page* must not be confused with the QR each
room shows under *On the phone* in *Your rooms*: that one opens StratiField
inside the room, for somebody who is already logged in.

### «Stay logged in on this computer», and the one file it needs

The login page has a box, empty by default: ticked, the session lasts
fourteen days on that browser, closed or not; «Log out» ends it. For people
who log in with a password this is a setting of the realm and nothing more.
For people who come through ORCID, Keycloak needs **one file** in its
`/opt/keycloak/providers/` folder, `em-remember.jar`, a small compiled Java
authenticator that ships with the server (`dev-stack/keycloak/providers/`).
No preview feature of Keycloak has to be switched on. After putting the file
there and restarting Keycloak, run `python -m app.stay_logged_in --apply` once
from the server; if the file is ever missing, the same command detaches it, so
that logging in with ORCID keeps working, only without the long session. The
node's card says what holds: `sign_in.remember_orcid`. On a house's Keycloak
the file is the house's to install:
[the realm's README](../dev-stack/keycloak/README.md) has the commands and the
clicks.

### A field node does not talk to ORCID, and that is not a fault

A field node is not registered with ORCID. It has no fixed address and no
public domain, and in a trench it usually has no internet either. So it
**never** offers «Log in with ORCID», not even when a network is there. This
is the job it was built for, not a broken setting. ORCID checks the iD once, at
the institutional node. The field node inherits that check through the signed
ticket and stands as guarantor for the person until the two nodes talk again.
If something on a field node says that its ORCID provider has no client, that
is a true sentence about a door that does not exist there, not an alarm.
The people you added without any check (from the *Field* panel, or by hand
without a network) are marked «not verified» until the two nodes are
reconciled. After reconciliation, the ones who have logged in with ORCID at the
institutional node lose the mark by themselves. How that works is in
[The node's own API](NODE-ADMIN-API.md#verified-not-verified-reconciled-ed-26-dec-2026).

## Trial users, and the red notice

A node under test needs people who can get in quickly, with a short password
and without ORCID, and the Pi of a trial is exactly that situation. For this
the node has **trial users**. A trial user is a person in the register that
you mark as such in *People* (the person → *Trial user*), giving a reason and
ticking an explicit confirmation. A fictitious test iD (`0000-0000-…`, a range
ORCID never issues) is a trial user by definition, but an institutional node
refuses those iDs, so on the Pi trial users are real people with their own
iD.

The mark gives no power. It is neither a profile nor a role. It only opens a
weaker door: a trial user's password may be four characters long on any
node, and on an institutional node the password door, closed to everybody else,
opens for trial users only. They log in at the realm's page with their iD and
that password.

**A weak password on a trial node is a declared choice, and it ends with the
trial.** While there is at least one trial user, the node counts them and says
so everywhere: on its card, at the door of the console, in the information
every room sends to the editor, in the preflight, and in the console itself as
a large red notice under the top bar, on every panel. The notice cannot be
closed, and that is the point: it is there so that you remember to switch the
trial users off. It goes away when the last trial user does, either because
the person is taken off the node or because their mark is removed. On an
institutional node, removing the mark also removes the person's password from
the realm, so the door closes by itself.

Do this **before real data or people from outside the project arrive**. A
four-character password guards a room as well as four characters can, and a
node that holds somebody else's study, or a file under embargo, is no longer a
trial. The old node-wide switch for this, `EM_NODE_TRIAL`, does nothing any
more. If it is still in your configuration, the preflight and the console
tell you to remove it.

## Twinning a field node with its institutional node

A field node and its institutional node are paired for a campaign with a
**ticket** and a **receipt**, and the field node is always the one that
calls: the institutional node never has to reach the trench.

At the institutional node, in *Synchronisation*, the manager issues a ticket
for the field node: which rooms go down, who will manage the field node, when
the campaign ends, and when the nodes synchronise. The ticket is a file; it
carries the institutional node's key, the people of those rooms and the checks
of their enrolment codes, **never a password**, and it is valid for seven days.
The screen also shows a **fingerprint**, twelve pairs of characters. The two
managers read it to each other aloud, by phone or face to face; that moment,
and not the file, is where trust passes from one node to the other.

At the field node, in the same panel, you import the ticket and type the
fingerprint as you heard it. If it does not match, nothing is written. If it
does, the field node trusts the institutional node, knows its address, takes
in the people and the policy, and gives you a **receipt** signed with its own
key. The receipt goes back to the institutional node, whose manager imports
it. Until then the institutional node still calls the field node «expected»
and refuses its calls. A ticket works once; a new campaign is a new ticket.
On the day after the end of the campaign the twinning stops and says so on
both nodes. What is already on the field node stays there.

Before the field node leaves, with a network, do three things: twin it, check
that the trust list is not empty (*Node health* warns you if it is), and
**encrypt its disk**. Revoking a field node's trust stops it being accepted
from then on. It does not call back what is already written on its disk, and
a field node that carries files under embargo must be on an encrypted disk
(FileVault on a Mac, LUKS on a Pi: the steps are in
[The node's own API](NODE-ADMIN-API.md#the-fields-disk-encryption-is-an-operating-recommendation)).

The gestures by hand (the key, the trust list, the address, the test knock,
the package of people) are still in *Synchronisation*, folded under «The four
gestures by hand», for whoever repairs a pair. You should not need them to
start a season.

## What travels, and in what order

When the two nodes synchronise, each round does the same thing in the same
order, and the order is worth knowing because it explains most of what you
will see in the reports.

**The people go first.** Who is in each room, with which role, and who was
taken out travel on a lane of their own, before anything else, in every mode
and even outside the time window. A change of access is tiny and is about
safety; a file is large and is about comfort, so a role taken away in the
morning does not wait behind eight gigabytes of photogrammetry. A role that
came from the other node follows it, up or down, for as long as nobody has
changed it here. Once a manager of the room changes it on this node, it
belongs to this node, and the report shows both roles so that a person can
decide.

Then come the records of the files (stamps, rights, provenance), then the
**files** themselves, and last the **graph** of the room. A room is never
delivered while it cites files the other node does not have, so a graph never
points at bytes that are not there. A big file travels in pieces and, if the
line drops or the machine is switched off, resumes from where it stopped. A
round can be **graph only**, in which case the missing files are marked «in
transit» and arrive at a later round. A time window (for example «graph only by
day, everything at night») is honoured only if the two nodes' clocks agree to
within ten minutes; otherwise the round sends everything and says why. Who
made each change travels with it: the node that delivers it is written
nowhere. The details, with the reasons, are in
[Field ↔ cloud synchronisation](SYNC-FIELD-TO-CLOUD.md).

## The few things to look at now and then

You do not need to watch a node. A few checks, done at the right moments, are
enough.

**The preflight**, after every change to the configuration and after every
update. It is the check the node runs on its own configuration. It says what
is missing, and it also declares what is weak on purpose: trial users, the
field's short passwords, a retired variable still set. On the dev stack and on
a Pi it is one command on the machine:

    docker exec em-dev-server python -m app.preflight

It writes one line per thing declared, one line per piece of advice
(`preflight: advice — …`: today only the empty «Who manages this node»,
never a reason not to start), and ends with
`preflight: configuration complete — starting.` On OpenShift it runs by itself
before the server starts (see `deploy/openshift/README.md`, «The preflight»).
The preflight reads the configuration and the register as they are *now*,
while the card and the console show what the *running* server knows. If the
two disagree, the server has not been restarted since the change.

**The card**, whenever you are not sure which node you are talking to. Check
the kind, the name, the version (it should be the one you installed), and
`trial`, which should be off on a node that real people use.

**Node health**, once a week during a campaign and before every synchronisation
of large files. Its first card says what class of machine this is and how much
**free space** is left, including the largest file a synchronisation can still
receive (half the free space, because a file briefly takes twice its size
while it arrives). Below that it shows every service the node depends on, in
five states. `not configured` and `off by choice` are not failures: a node
with no catalogue is not a broken node. Then come the node's checks, in
sentences. This is also where a room whose document will not read appears,
with a button to diagnose and repair it. A repair never deletes anything.

**The trust list**, at the start and end of every campaign: which nodes this
node accepts, and whether each one should still be there. A field node whose
campaign is over, or whose disk may have been lost, comes off the list.

**Who holds the keys**, whenever somebody leaves the project. Four things make
a node: its **private key** (`node-key.pem`, beside the register of people),
which signs in the node's name and never leaves the machine; the **Keycloak
administrator credentials** the server uses to create accounts; the list of
**operators** (the iDs the deployment names in `EM_OPERATORS`, and the people
given the *super* profile in *People*); and, on a field node, the **disk
passphrase** or recovery key. Know who has each one. If the private key may
have left the machine, the other nodes take this node off their trust lists
and a new key is made.

**Before an update**, read the «Da sapere prima di aggiornare» notes at the top
of the `CHANGELOG.md` for the version you are going to, and back up the
database and the rooms' data folder. On the images road, an update means
changing the version in `dev-stack/docker-compose.images.yml` and running
`./fcn-up.sh` while there is a network ([Running a node](DEPLOYMENT.md)
explains both roads). Then run the preflight and look at the card again.

**The Problems panel**, when somebody tells you something went wrong. The node
keeps its own register of errors, grouped, with a case number (`P-…`) that
also appears in the answer the person received. Its export is one file with
the secrets and the iDs removed, ready to send.

## When it does not work

Four problems come up again and again. In each one the node usually already
says what is wrong, in a sentence. Read it before changing anything.

**A phone cannot find the node.** Safari says it *cannot find the server*, or
StratiField says *node absent*, while the computer is clearly on. Most of the
time the router does not pass names ending in `.local`. Start the node at its
numeric address instead (`./fcn-up.sh 192.168.1.214`) and ask the router to
always give the node that address. If the page opens but the camera, the
microphone or the position do not work, the phone does not trust the node's
certificate: a browser withholds those three from a page it does not trust,
and says nothing. Install and trust the certificate on each phone, at home,
before leaving. [Running a node](DEPLOYMENT.md#when-something-does-not-answer)
has the table of symptoms, and the reasons behind the certificate are in
[«Two shapes, and the certificate tells them apart»](DEPLOYMENT.md#two-shapes-and-the-certificate-tells-them-apart).

**A person cannot get in.** First ask which node and which door. On a field
node there is no ORCID button, and there should not be one. If an enrolment
code is refused, the answer says why: already used (and when), expired, wrong
(with the attempts left), or unknown for that iD. An expired or used code is
replaced by a code from the *Field* panel, or by a temporary password. On an
institutional node, a person who has never been added in *People* is stopped by
the realm with a sentence saying their iD is not accredited: add them. A
password refused on an institutional node by somebody who is not a trial user
is the rule working as intended. If that person is testing, mark them as a
trial user. If they are not, they log in with ORCID. After a restart of the
dev stack everybody logs in again, because its login sessions do not
survive a restart.

**The two nodes do not talk.** In *Synchronisation*, press *Knock* next to the
other node. The knock tries one signed question and answers either
«reached» or the reason it failed. The usual reasons are a name that does not
resolve from inside the node (write the numeric address), a certificate that
does not name the address used, a receipt that never went back to the
institutional node (the field node is still «expected» there), a ticket more
than seven days old, or a campaign that has ended. If files do not arrive but
the people and the graph do, look at the mode and the window of the policy,
and at the clock line on the same panel: a window is ignored when the clocks
are more than ten minutes apart, and the report says so.

**The node looks healthy and creates nobody.** The console works and
*People* accepts a new person, but their first login with ORCID fails, or the
answer says the account could not be made. This is almost always the
Keycloak administrator credentials the server uses, which are separate from
Keycloak's own administrator password. Change one without the other and
nothing complains until somebody tries to log in. *Node health* tries the
credentials and says `kc-admin-refused` when Keycloak refuses them. After you
correct them, **recreate** the server's container: a plain restart keeps the old
values. The full story, which once cost a day, is in
[Running a node](DEPLOYMENT.md#keycloaks-admin-credentials--the-setting-that-fails-in-silence).

## When this page is not enough

Write first to whoever gave you the node. For a field node, that is the
manager of the institutional node it is twinned with. For an institutional
node or the Pi of a trial, it is the StratiGraph project. For something the
software does wrong, open an issue at
<https://github.com/StratiGraph-ECCCH/stratigraph-server/issues> with the case
number from *Problems*, the node's card, and the export of the problem, never
a password or a token.
