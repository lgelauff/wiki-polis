# Proto statistics, step 1: inventory

Two read-only queries. They return counts per conversation and each conversation's own settings: no usernames, pseudonyms, xids, pids or statement text. Paste each block whole, then paste the output back into the Claude session (or copy it to the exchange folder).

## A. Polis database: on the VPS (prompt `wiki-polis-backend`), production container

```bash
docker exec -i particiapp-docker_postgres_1 psql -U polis -d polis -v ON_ERROR_STOP=1 <<'SQL'
-- Step 1, Polis Postgres (VPS, production container). One row per Polis conversation.
-- Aggregates only: no statement text, no pid, no xid. Votes: -1 agree, 1 disagree, 0 pass.
COPY (
WITH v AS (
  SELECT zid, count(*) AS votes, count(DISTINCT pid) AS voters,
         sum((vote=-1)::int) AS agree, sum((vote=0)::int) AS pass, sum((vote=1)::int) AS disagree,
         min(modified) AS first_ms, max(modified) AS last_ms
  FROM votes_latest_unique GROUP BY zid),
pv AS (  -- responses per voter, for the median and the "10 or more" share
  SELECT zid, pid, count(*) AS n FROM votes_latest_unique GROUP BY zid, pid),
pvs AS (
  SELECT zid, percentile_cont(0.5) WITHIN GROUP (ORDER BY n) AS median_per_voter,
         sum((n>=10)::int) AS voters_10plus FROM pv GROUP BY zid),
c AS (
  SELECT zid, count(*) AS stmts, sum(is_seed::int) AS seed,
         sum((NOT is_seed)::int) AS by_participants,
         count(DISTINCT pid) FILTER (WHERE NOT is_seed) AS authors,
         sum((NOT is_seed AND mod=1)::int) AS p_accepted,
         sum((NOT is_seed AND mod=0)::int) AS p_pending,
         sum((NOT is_seed AND mod=-1)::int) AS p_rejected
  FROM comments GROUP BY zid),
p AS (SELECT zid, count(*) AS joined FROM participants GROUP BY zid),
m AS (SELECT DISTINCT ON (zid) zid,
         json_array_length((data->'group-clusters')::json) AS opinion_groups,
         json_array_length((data->'in-conv')::json) AS in_groups
      FROM math_main ORDER BY zid, modified DESC)
SELECT z.zinvite, co.zid, to_timestamp(co.created/1000)::date AS created,
       co.is_active, co.strict_moderation,
       p.joined, v.voters, v.votes, v.agree, v.pass, v.disagree,
       pvs.median_per_voter, pvs.voters_10plus,
       to_timestamp(v.first_ms/1000)::date AS first_vote,
       to_timestamp(v.last_ms/1000)::date AS last_vote,
       c.stmts, c.seed, c.by_participants, c.authors, c.p_accepted, c.p_pending, c.p_rejected,
       m.opinion_groups, m.in_groups
FROM conversations co JOIN zinvites z USING (zid)
LEFT JOIN v USING (zid) LEFT JOIN pvs USING (zid) LEFT JOIN c USING (zid)
LEFT JOIN p USING (zid) LEFT JOIN m USING (zid)
ORDER BY co.zid
) TO STDOUT WITH CSV HEADER;
SQL
```

## B. Proto app database: on Toolforge, after `become wiki-polis`

```bash
mysql --defaults-file=$HOME/replica.my.cnf -h tools.db.svc.wikimedia.cloud -B "$(awk -F' *= *' '$1=="user"{print $2}' $HOME/replica.my.cnf)__wiki-polis" <<'SQL'
-- Step 1, Proto app database (ToolsDB). One row per Proto conversation.
-- Aggregates only: no usernames, pseudonyms, xids or text. "people" = joined, not demo,
-- not a site admin, and no organizer/moderator role in that conversation.
SELECT c.id, c.slug, c.polis_id, c.phase6_polis_conversation_id AS p6_polis_id,
       c.language, c.access_policy, c.gated, c.phase_route,
       DATE(c.created_at) AS created, DATE(c.closed_at) AS closed, c.active, c.paused,
       CONCAT_WS('', IF(c.phase_submission,'S',''), IF(c.phase_personal_results,'R',''),
                 IF(c.phase_argument_mapping,'A',''), IF(c.phase_cleanup,'C',''),
                 IF(c.phase_informed_voting,'I',''), IF(c.phase_public_results,'P','')) AS phases_on,
       (SELECT COUNT(*) FROM participations pa WHERE pa.conversation_id=c.id) AS joined_all,
       (SELECT COUNT(*) FROM participations pa JOIN participants p ON p.id=pa.participant_id
         WHERE pa.conversation_id=c.id AND p.is_demo=0 AND p.is_global_admin=0
           AND NOT EXISTS (SELECT 1 FROM admin_roles r
                           WHERE r.participant_id=p.id AND r.conversation_id=c.id)) AS people,
       (SELECT COUNT(*) FROM participations pa JOIN participants p ON p.id=pa.participant_id
         WHERE pa.conversation_id=c.id AND p.is_demo=1) AS joined_demo,
       (SELECT COUNT(*) FROM participations pa JOIN participants p ON p.id=pa.participant_id
         WHERE pa.conversation_id=c.id AND p.account_kind='voucher') AS joined_voucher,
       (SELECT COUNT(*) FROM participations pa JOIN participants p ON p.id=pa.participant_id
         WHERE pa.conversation_id=c.id AND (p.is_global_admin=1 OR EXISTS (SELECT 1 FROM admin_roles r
           WHERE r.participant_id=p.id AND r.conversation_id=c.id))) AS joined_staff,
       (SELECT COUNT(*) FROM participations pa
         WHERE pa.conversation_id=c.id AND pa.revealed_at IS NOT NULL) AS revealed,
       (SELECT COUNT(*) FROM featured_statements f
         WHERE f.conversation_id=c.id AND f.confirmed_by_admin=1) AS featured,
       (SELECT COUNT(*) FROM arguments a JOIN featured_statements f ON f.id=a.featured_statement_id
         WHERE f.conversation_id=c.id AND a.proposer_pseudonym IS NULL) AS args_seeded,
       (SELECT COUNT(*) FROM arguments a JOIN featured_statements f ON f.id=a.featured_statement_id
         WHERE f.conversation_id=c.id AND a.proposer_pseudonym IS NOT NULL) AS args_by_people,
       (SELECT COUNT(*) FROM arguments a JOIN featured_statements f ON f.id=a.featured_statement_id
         WHERE f.conversation_id=c.id AND a.hidden=1) AS args_hidden,
       (SELECT COUNT(DISTINCT a.proposer_pseudonym) FROM arguments a
         JOIN featured_statements f ON f.id=a.featured_statement_id
         WHERE f.conversation_id=c.id) AS arg_authors,
       (SELECT COUNT(*) FROM argument_votes av JOIN arguments a ON a.id=av.argument_id
         JOIN featured_statements f ON f.id=a.featured_statement_id
         WHERE f.conversation_id=c.id) AS arg_votes,
       (SELECT COUNT(DISTINCT av.participant_id) FROM argument_votes av JOIN arguments a ON a.id=av.argument_id
         JOIN featured_statements f ON f.id=a.featured_statement_id
         WHERE f.conversation_id=c.id) AS arg_voters,
       (SELECT COUNT(*) FROM argument_side_states s JOIN featured_statements f ON f.id=s.featured_statement_id
         WHERE f.conversation_id=c.id AND s.skipped=1) AS arg_sides_skipped,
       (SELECT COUNT(*) FROM content_flags cf WHERE cf.conversation_id=c.id) AS flags,
       (SELECT COUNT(*) FROM statement_pass_signals ps WHERE ps.conversation_id=c.id) AS pass_reasons
FROM conversations c
ORDER BY c.id;
SQL
```

## What step 1 is for

It shows what is in both databases, so we can fix the definitions before counting:
- **Consultation**: which conversations count (not `access_policy = demo`, not test or staging slugs, a minimum size?), and how the Proto slug maps to the Polis zinvite (`polis_id`, plus `p6_polis_id` for the informed-opinion round).
- **Participant**: joined, not demo, not site admin, no organizer/moderator role in that conversation (`people`). Polis cannot see roles, so its `voters` still include staff; `joined_staff` shows how big that difference can be.
- **Statement by a participant**: Polis `is_seed = false`. Whether `p_pending` statements were shown depends on `strict_moderation`: when it is off, Polis shows them.
