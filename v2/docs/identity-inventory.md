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
