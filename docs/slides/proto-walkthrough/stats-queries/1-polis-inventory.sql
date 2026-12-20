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
