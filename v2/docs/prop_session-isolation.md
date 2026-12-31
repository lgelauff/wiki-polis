# Keeping Particiapi sessions out of ToolsDB

> **Proposal under discussion, not yet adopted** for [#360](https://github.com/lgelauff/wiki-polis/issues/360).
> Source review of `27208f95` on 2026-12-26. No live systems or data were inspected.

**Yes, this warrants a change.** A reader of the identity database or a copy
of it may also obtain live credentials for a participant’s Polis account. If
Particiapi is reachable and still accepts that session, the participant’s
private responses and ability to act under their identity may be at risk.
The impact depends on upstream permissions and network access. Source
review alone cannot establish whether anyone has had such access.

## What the code shows

[Flask](../app.py) uses ToolsDB for server-side sessions. The
[public-read exception](../web_sessions.py) covers only two anonymous browser
fields. A signed-in session can hold the account identifier, Wikimedia username
when applicable, and separate Particiapi states for Explore and Informed
opinion. Each [state](../services/explore.py) includes a cookie and CSRF token.
The older single-round fields mentioned in the issue have been superseded.
Owner, consultation and round checks guard against accidental reuse in the app.
They do not protect the stored credentials from a database reader.

The 30-day Flask lifetime renews with activity. The gateway rebinds on use
after six days, ahead of the [documented upstream default of seven days](../ref_cross-device-identity.md#session-expiry-7-days-and-the-re-bind).
Actual upstream expiry, local row cleanup and backup retention are separate.
The [ToolsDB backup script](../ops/backups/backup_toolsdb_b2.sh) currently
includes session data in a full dump.

## Recommended design

Keep the same browser login, authorization checks and server-to-server flow.
Move the **whole authenticated session** to a private, shared store with
separate access controls, automatic expiry and no routine database exports.
Leaving a usable Flask session identifier in an identity dump would still put
the login at risk. A compromised application remains outside this protection.

Keep the login lifetime independent of upstream expiry. With trusted subject
binding enabled, keep upstream state in a bounded, short-lived server cache
scoped to the login, owner, consultation and round.
On a miss, use the existing binding flow to recover the same Polis identity.
Include the informed-round worker cache in expiry and invalidation. If binding
fails, preserve the draft and offer a retry. Never silently create a new voter.

Without trusted binding, losing the upstream session can split a participant’s
responses between identities. Preserve existing anonymous sessions through
their normal lifetime. Verify continuity before switching those consultations
or defer their cutover until participation ends.

## Operator priorities

- Restrict access to session data and existing backups. Keep credentials
  out of logs, support exports and staging copies. Plan to omit session rows
  from routine backups and restore users signed out.
- Verify private upstream connectivity and the [transport requirements](../guide_deployment.md#environment-variables-reference).
  Confirm expiry and cleanup independently in both systems.
- Before rollout, use synthetic accounts to verify continuity across workers,
  devices, both rounds and cache expiry. Check that logout and account switches
  invalidate the affected login, and that unlinking or deleting an account
  invalidates all its sessions. Confirm that restores cannot revive them.
  Measure additional bind traffic and pause rollout if identity or progress changes.
