# Identity continuity and retention dry run

An operator can measure the effect of a proposed retention period without
changing the database. Run from `v2` with the usual Flask configuration and
read access to the application database. Keep counts within the operations
team, especially for small consultations.

```sh
flask --app app identity-inventory --days 180
flask --app app identity-inventory --days 37
```

The two examples compare the original interval in [#570](https://github.com/lgelauff/wiki-polis/issues/570)
and the newer proposal in [#335](https://github.com/lgelauff/wiki-polis/issues/335).
There is no default and no write mode. A cutoff includes the exact UTC instant
of permanent close plus the selected number of days. Pausing, archiving and
regenerating a report do not start or reset that clock.

Each run returns one JSON object. No names, per-consultation breakdowns,
identifiers, secrets or session contents are read into the report.

| Counts | Meaning |
|---|---|
| `legacy_accounts`, `legacy_memberships` | All version 1 Wikimedia accounts and their real consultation memberships, including those outside the cutoff. |
| `legacy_accounts_missing_wiki_id`, `unknown_version_accounts` | Stop and investigate any nonzero value before a migration. |
| `closed_consultations_with_links`, `links_at_cutoff`, `accounts_at_cutoff` | Distinct consultations, membership rows and distinct Wikimedia accounts at or beyond the cutoff. |
| `accounts_with_other_memberships` | Affected accounts that also participate in a newer or open consultation. |
| `eligibility_records_on_affected_accounts` | All verdicts on those accounts, counted once per policy. These can be shared across consultations. |
| `linked_opt_ins`, `linked_deliveries` | Reminder choices and delivery records linked to those membership rows. |

A failed query produces an error and no counts. Practice consultations, synthetic
guests and access-code accounts are excluded. The query reads local aggregates
only. It cannot verify identity continuity in Particiapi.

## Before changing anything

1. Confirm the retention period, the trigger date and the experience of people
   who sign in after a link expires. Review consent, account-scoped eligibility,
   [session isolation](prop_session-isolation.md), notification history, caches
   and backups. Shared records may still be needed for other consultations.
2. Require conversation-scoped aliases in Particiapi before any local key
   transition. A missing, conflicting or ambiguous mapping must stop the
   transition. Leave the existing account identifier in place until the owner
   verifies that each alias resolves to its existing voting identity.
3. Rehearse on staging with two devices and a returning participant. Verify
   unchanged participant and vote counts, unchanged per-statement tallies, no
   new voting identity, a repeatable dry run and a working rollback.
4. Keep continuity migration and erasure separate. A permanent alias can
   relink a person. Verify removal of scoped aliases and every other link while
   preserving contributions and pseudonyms before claiming anonymization.

This command cannot rotate keys, register aliases, erase records, or schedule a
job. Those operations and the final privacy wording remain subject to owner review.

## Verify existing bindings without signing anyone in (#96)

Run `flask --app app identity-continuity` with the deployed subject and
account secrets and read-only access to both databases. It does not call
the sign-in endpoint, enqueue work, change the local key version or create
a Particiapi mapping. Avoid driver SQL tracing and parameter logging.

This checks the issuer-scoped mappings used by wiki-polis today. The current
subject and the proposed one must each have one binding to the same UID,
with one PID for that UID in the requested round. A UID shared by a third
subject, a missing participant (including someone who never reached that
round), or a round mapped to multiple consultations needs investigation.
If a future alias service stores mappings in a separate table, first make
them visible through that service's supported read interface. Do not copy
them into the canonical table to make this check pass.

The output has counts only. `memberships` covers eligible legacy accounts
checked locally. `rounds` counts both configured rounds separately. For
example, one membership with a verified Explore identity and an absent
informed-round PID gives `rounds=2`, `verified=1`, `missing_participant=1`.
`blockers` adds unverified rounds to account problems (missing wiki ID,
unknown key version, collision or no usable real membership). This is a
count of problems, not unique people. Any blocker gives a nonzero exit.
A database error stops the run without printing partial counts.

Even zero blockers only verifies the current read paths. The owner must
still validate repeat sign-ins, vote history, the external alias resolver,
rollback and removal of expired aliases before any migration.

## Inspect retention conflicts (#570)

In the current publish flow, permanent close records publication time in
`closed_at`. An earlier consultation with a missing or inconsistent publication
record needs separate review. For the proposed 37-day cutoff:

* `links_before_reveal_expiry` counts affected memberships that are still
  within the existing cooldown or choice period. A positive count means
  that deleting the links would interfere with that flow.
* `links_with_public_username` and `linked_recognition_grants` count public
  name choices and unlisted sharing grants. A grant may be inactive.
* `linked_pass_signals`, `linked_content_flags`, `linked_command_receipts`,
  `linked_argument_choices` and `linked_argument_side_states` match both the
  affected person and the consultation. The argument choices must survive
  any future unlinking to preserve the published tallies.
* `mail_states_on_affected_accounts` counts shared, account-level delivery
  state. Removal of one membership does not establish that it can be removed.

These counts do not inspect server session contents, logs, older exports,
backups, invitations or the external service. No count authorizes deletion.
