# Admin console site map

> **Class: tracks-code reference.** Verified against `fd65ee78` (2026-10-09) by reading the
> routes in `v2/frontend/src/app.tsx`, the pages under `v2/frontend/src/features/admin/`,
> and the API checks they rely on, and by opening each page as an organizer, a moderator
> and a site admin without a role in a local build of that commit, on a consultation with
> access by access code and one with an invitation list.
> The signed-out sentence under **Roles** was updated afterwards, for the 401 on every admin
> API call (2026-10-09); that is checked by the test suite, not yet in a browser. The rows for
> the report preview, reminders, the updates download and correcting a featured statement were
> added on 2026-12-21 from the code, not checked in a browser.

The branch adds the dashboard, task list, consultation switcher, argument list and log
described below. These entries follow the route definitions and automated tests.

Where every admin page lives, who may open it, and where the old addresses lead. The
routes are defined in `v2/frontend/src/app.tsx`; the server serves them as app pages
through `_SPA_ROUTE_PATTERNS` in `v2/app.py`. A page address grants nothing by itself:
what a page shows comes from the API, and which API call needs which role is in
[`route_authorization_matrix.md`](route_authorization_matrix.md). Keep this page in step
when a route is added, moved or removed.

**Roles:**
- **Site admin**: the whole site. The site admin column below is what the code does
  today: a site admin passes every consultation's checks, with or without a role there.
  The admin console specification (epic #473, not in this repository) meant to keep site
  admins out of a consultation's contents unless they hold a role on it.
- **Organizer**: one consultation.
- **Moderator**: one consultation. An organizer passes every check a moderator passes.

**Everyone else** signed in, with no role, gets the access page ("Not allowed"). Signed
out, every admin page, `/site-admin` included, sends them to the login and back (the API
answers 401). A practice session counts as signed out on every admin page.

## Site level

| Address | Page | Who can open it |
|---|---|---|
| `/admin` | **Admin home**: the consultations where you hold a role, with your role, the status and links to pending actions across those consultations | anyone with a role, and site admins (a site admin with no role sees an empty list and the link to the dashboard) |
| `/site-admin` | **Site admin dashboard**: consultations, labels and activity, site-wide tasks, community requests, the Practice Environment, [new consultation or import](round_configuration.md), site admins | site admins |

Organizers and moderators can open Admin home from **You moderate** on their
consultations page. On both admin pages, label filters narrow the consultation list.
Tasks still cover every consultation you manage. Tasks for consultations hidden on the
site dashboard appear in a collapsed group there.

## One consultation: `/admin/conversations/<id>`

All three roles see Overview, Settings, Moderation and Content. Organizers and site
admins also see Log. The consultation switcher uses the list visible to this account.
The pages of
Settings, Moderation and Content carry a tab strip; the bare section address opens the
first tab. The sidebar's Settings link opens Basics, its Moderation link opens Flags (the
address in the lifecycle DTO is the old `…/flags`), and its Content link opens
Statements. The Settings tabs are Basics · Access · Invitations · Access codes · Roles · Beta;
Access codes is there only when access is by access code. The Overview links to none of
these pages itself: the sidebar and the tab strips reach every one of them, for every
role.

| Sidebar | Tab | Address | Organizer | Moderator | Site admin |
|---|---|---|---|---|---|
| Overview | (none) | `…/<id>` | phase stepper and statistics; readiness and Move on; scheduling the next phase; roles (list); configuration; "Ending the consultation" with only End participation (early, onto a shorter route), publishing the final report (from the Report phase) and the report preview; no links to other pages | phase stepper and statistics; no phase controls, only "Only an organizer or site admin can change phases" and, when a transition is scheduled, when the next phase starts; roles (list) | as organizer, plus reminders to staff and to participants, the lists of who agreed to updates, Pause, the advanced phase controls, adding and removing roles, and in "Ending the consultation" also delete, archive and reopen |
| Settings | Basics | `…/settings` → `…/settings/basics` | edit the setup, including home wiki, language and argument target, and [export it](round_configuration.md) | read-only (strict moderation as text) | as organizer, plus Practice Environment and wiki approval controls |
| | Access | `…/settings/access` | edit, one Save; the eligibility policy is chosen from canivote's list, with its rules in plain words under it | read-only (the policy, its label and its rules as text) | edit, one Save |
| | Invitations | `…/settings/invitations` (always a tab) | the list, Remove, and adding. While access is not an invitation list the tab looks the same but its content is greyed: a note on top saying what an invitation still does, adding disabled, the list muted; Remove still works | the list with usernames, read-only (greyed the same way when not in effect); of people invited because they joined, only the number | as organizer |
| | Access codes | `…/settings/vouchers` (a tab only when access is by access code, next to Invitations; the address keeps the earlier word "voucher") | per batch: its label, the day it was made, and how many codes are unused, used and withdrawn; never a code. While access is by code: make new codes under a label (shown once, with a CSV download and a printable list) and import their own codes (pasted or from a file). Always: withdraw a batch's unused codes, and withdraw one code by typing it (in use or not; the page says that nobody gets in with it and, if it was in use, that its account is logged out, never which participant) | the same counts, read-only; no form | as organizer |
| | Roles | `…/settings/roles` | the list | the list | the list, and change roles |
| | Beta | `…/settings/beta` | per feature on trial: what changes for participants, until when it can change, and a switch, one Save; now the open list of reasons in Arguments (#400) and the results of each pack during Explore (#505) | read-only | as organizer |
| Moderation | Queue | `…/moderation` → `…/moderation/queue` | check how long items have waited, approve or hide them | as organizer | as organizer |
| | Flags | `…/moderation/flags` | mark as handled, with a note | mark as handled, with a note | as organizer |
| | Featured | `…/moderation/featured` | add by statement number, remove; correct the text of an approved statement, in any phase; hide, unhide or delete arguments | the same, without correcting the text | as organizer |
| | People | `…/moderation/people` (pseudonyms only) | block, unblock | block, unblock | as organizer |
| Content | Statements | `…/content` → `…/content/statements` | approve, hide, back to unmoderated; add and import seed statements (before any phase is open, and while statement submission is open); mark a seed statement as meta | the same | as organizer |
| | Arguments | `…/content/arguments` | search, compare possible duplicates, choose which copy to keep visible and moderate individual arguments; in the Arguments beta (#400), add reasons as the organizers | as organizer, without adding reasons | as organizer |
| | Participants | `…/content/participants` | usernames, roles and join dates where available; on wiki-based access the labels Invited, Eligible and No longer eligible, with the day of the check and, when the policy list is already cached, the rules not met; block, unblock; withdraw the access of a participant who joined with an access code (by pseudonym; the page shows nothing about the code) | pseudonyms only, no labels; block, unblock | as organizer |
| Log | (none) | `…/log` | filter staff actions by category and person and export the current page as CSV | access page | limited to administrative actions without a consultation role, plus published moderation decisions after close |
| (none) | Report preview | `…/report-preview` (linked from "Ending the consultation" on the Overview) | the report as it stands before publication; after publication the link opens the published report | access page | as organizer, plus the report as participants would see it |
| (none) | Delete | `…/termination` (no console page links to it; the Overview has its own Delete) | access page | access page | the delete page; deletes only a consultation with no valid votes |

The roster omits individual access-code batches and redemption dates to protect
pseudonyms. The site dashboard counts code attempts in aggregate from the time
recording started. The public moderation log at `/c/<slug>/log` is separate from
the staff log. Its audience changes at close. Neither log offers a way to connect
an individual withdrawal to a pseudonym.

### Reviewing similar arguments (#232)

In Content › Arguments, choose **Show possible duplicates only**. Compare the
wording before choosing a copy to hide. The suggestions compare words within
one statement and one side. A small difference such as a negation can reverse
the meaning. Nothing changes until a moderator chooses an action.

**Hide as a duplicate** leaves one argument visible. The server checks that the
other copy is still visible on the same side of the same statement. **Unhide**
restores the argument. Each argument keeps its original author, wording and
ratings. A moderator cannot transfer endorsements or rewrite someone’s
argument. Editing a participant’s words would need a separate decision about
authorship and how to handle existing endorsements.

Participants rate the shuffled list. When rating ends, the argument map ranks
the visible arguments by endorsements. The participant download follows that
map and, after publication, the saved report. An older publication keeps its
original contents.

## Old addresses (bookmarks keep working)

| Old address | Now |
|---|---|
| `/app/admin` | `/site-admin` |
| `/app/admin/conversations/<id>/…` | the current pages also answer under `/app/admin/conversations/<id>/…` (Overview, every Settings, Moderation and Content tab, and `…/termination`) |
| `…/statements` | `…/content/statements` |
| `…/participants` | `…/content/participants` |
| `…/flags` | `…/moderation/flags` |
| `…/featured` | `…/moderation/featured` |
| `/admin/conversations/<id>/invites`, `/app/admin/conversations/<id>/invitations` | `…/settings/invitations` |
| `…/roles` | `…/settings/roles` |
| `/app/admin/conversations/<id>/moderation` | `…/moderation/flags` (under `/admin/…`, `…/moderation` opens Queue) |

`…/statements`, `…/participants`, `…/featured` and `…/roles` redirect under both `/admin/`
and `/app/admin/`; `…/flags` only under `/admin/`. Every redirect of a consultation page
lands under `/admin/conversations/<id>/` and keeps the query string and the `#fragment`.

## Ways in

- **From the participant site:** the "You moderate" list on the home page has an Admin
  link per consultation: the consultations where you hold a role, and every consultation
  for a site admin.
- **From the participant header:** an "admin" link to Admin home, shown to site admins only.
- **Inside the console:** the "Admin" mark at the top of the sidebar goes to Admin home
  (on Admin home itself it is plain text). Site admins also have "Site admin dashboard" in
  the sidebar.
