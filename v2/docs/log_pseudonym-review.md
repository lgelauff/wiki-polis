# Participant identity review (#261)

> **Append-only history, 2026-12-26.** Reviewed the v2 code at `29c6535e` and
> the changes in this review. Used synthetic accounts, SQLite and simulated
> voting-service responses. No production data or live services were used.

The review followed one account through two consultations, both voting rounds,
publication and an optional reveal. The governing rules are in
[Privacy](../pub_privacy.md), [Results access](../spec_results-access.md)
and [Functional design](../spec_functional-design.md).

| Surface | Finding |
|---|---|
| Join and return | The entry API suggests free names. The join API validates the name’s format, without requiring proof that it was suggested. Database uniqueness covers both the pseudonym and the account–consultation pair. A repeated join returns the original pseudonym. Both rounds use that participation. |
| Voting service and seeds | With trusted binding enabled, the server derives a subject for each account and consultation. The rounds share that subject and have separate sessions. Without binding, cross-device continuity is unavailable. The participant API selects statement fields and omits the seed author, upstream account fields and credentials. |
| Participants and roles | Organizers and site admins can see usernames alongside pseudonyms. Moderator-only rosters previously exposed account IDs matching the named role list and other consultations. They now use membership keys. Ban and unban validate the key against the consultation and viewer’s current role, return the same key and retain account IDs internally for the audit log. Cached moderator pages need a refresh. |
| Flags and log | The flag queue omits the reporter. Moderation decisions name the staff actor under the accountability policy. They do not identify the statement author. Ban targets use consultation pseudonyms. After closure the public log removes those pseudonyms and event times. |
| Reports and files | Stored reports exclude personal overlays. A joined reader gets their own pseudonym and applicable personal results on read. Synthetic `uid`, `subject` and `issuer` fields stayed out of report rows and offline analysis artifacts. The dataset endpoint describes availability only. There was no raw dataset download to verify. The separate site-admin updates download contains consenting subscribers’ names. |
| Reveal | The account must have joined. The server records its own Wikimedia name for this participation only, during the 30 days following the 30-day wait. Replays preserve that record. This review closed two gaps. Access-code and synthetic practice accounts have no reveal action, and numeric confirmation no longer counts as JSON `true`. The API returns the saved link to its owner. No public directory was found. |

Free text can identify its writer. This review did not assess that risk, database
operator access, deployment configuration or language-aware name generation.

Run the focused checks from `v2` with the test environment active.

```sh
python -m pytest tests/test_pseudonym_workflow.py tests/test_phase6_session_scope.py \
  tests/test_admin_participants_pseudonyms.py tests/test_admin_moderation_api.py \
  tests/test_moderation_log_statements.py tests/test_identity_reveal_api.py \
  tests/test_published_report_stored.py tests/test_polis_stats.py
```
