"""
polis_admin.py — Server-side Particiapi and Polis admin operations.

Participant-facing calls (PolisParticipantClient): use PARTICIAPI_BASE_URL (port 8000).
Auth disabled on Particiapi — no session cookie needed for these calls.
Only participant-scoped reads: statements, settings, results.

Admin calls (PolisServerClient): use POLIS_SERVER_URL (port 8001).
Requires a Polis system account (POLIS_ADMIN_EMAIL / POLIS_ADMIN_PASSWORD).
Handles all privileged operations: conversation creation, statement moderation,
strict-moderation toggle, seed statements, and conversation settings.

Direct Postgres reads (also via PolisServerClient): use POLIS_DATABASE_URL.
Used for featured candidates and stats — data not exposed by the Polis API.
"""

import logging
import os
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlparse

import requests

from http_pool import session as _http
from services import similar_statements
from services.polis_math import RoundOpinionMath, parse_round_opinion_math

logger = logging.getLogger(__name__)

_SAFE_ZINVITE = re.compile(r'^[A-Za-z0-9]{6,20}$')

# The issuer Particiapi files wiki-polis's trusted-sub bindings under
# (particiapi_issuers.issuer; see ref_cross-device-identity.md).
PARTICIAPI_ISSUER = 'wiki-polis'


# ── Direct-Postgres connection pool ───────────────────────────────────────────
# Stats / results / progress reads to Polis Postgres used to open and close a fresh
# connection per query. Under load (and the admin surfaces especially) that is a
# connect+teardown per call over the VPS private network. Pool connections per
# db_url instead. Size to the uWSGI threads-per-process; reconcile with the VPS
# Postgres max_connections. Override with POLIS_PG_POOL_MAXCONN.
_PG_POOL_MAXCONN = int(os.environ.get('POLIS_PG_POOL_MAXCONN', '20'))
_PG_POOLS: dict[str, object] = {}
_PG_POOLS_LOCK = threading.Lock()

# When the pool is exhausted we fall back to a one-off direct connection. Cap how many
# such one-offs can be open at once, per process, so a spike can't open unbounded
# connections and blow past Postgres max_connections (#275 M4). Total in-flight PG
# connections per process are then bounded by maxconn + fallback-max.
_PG_FALLBACK_MAX = int(os.environ.get('POLIS_PG_FALLBACK_MAX', str(_PG_POOL_MAXCONN)))
_pg_fallback_sem = threading.BoundedSemaphore(_PG_FALLBACK_MAX)

# How long opening a connection to Polis Postgres may take, in seconds. Without a limit
# an unreachable host holds the request for the system's TCP timeout (minutes). It
# applies to every Polis Postgres read, so it is generous: a connect over the private
# network takes milliseconds. Override with POLIS_PG_CONNECT_TIMEOUT. A connect_timeout
# written in the database URL itself wins.
_PG_CONNECT_TIMEOUT = int(os.environ.get('POLIS_PG_CONNECT_TIMEOUT', '5'))

# Once a connection is open, connect_timeout no longer applies and statement_timeout is
# enforced by the server, so neither helps when the server stops answering without
# closing the connection (a host gone or a network partition). A read then waits in the
# kernel until TCP gives up, about 15 minutes on Linux defaults. tcp_user_timeout closes
# the connection when data sent to the server stays unacknowledged for 10 seconds: the
# server's kernel acknowledges a query within milliseconds, however long the statement
# runs, so this ends only dead connections; 10 s is twice the connect limit, long enough
# for a retransmission or two on a congested link. Keepalives (first probe after 30 s idle,
# then every 10 s) close a connection whose server vanished after it received the query.
# A key written in the database URL itself wins.
_PG_TCP_KWARGS = {
    'keepalives': 1,
    'keepalives_idle': 30,
    'keepalives_interval': 10,
    'keepalives_count': 3,
    'tcp_user_timeout': 10000,
}


def _pg_connect_kwargs(db_url: str) -> dict:
    """Extra connect arguments: the connect timeout and the TCP limits on a dead
    connection, each unless the URL sets its own."""
    wanted = {'connect_timeout': _PG_CONNECT_TIMEOUT, **_PG_TCP_KWARGS}
    return {k: v for k, v in wanted.items()
            if not re.search(rf'(^|[?&\s]){k}\s*=', db_url or '')}


class PgFallbackExhausted(Exception):
    """Both the pool and the bounded one-off fallback are saturated — shed load
    (degrade to 'unavailable') rather than open an unbounded connection."""


def _get_pg_pool(db_url: str):
    """Return a process-wide ThreadedConnectionPool for db_url, built once.

    Returns None when psycopg2's pool is unavailable or the pool can't be built,
    so callers fall back to a one-off direct connection — Postgres reads then
    degrade in latency, not availability.
    """
    try:
        import psycopg2.pool
    except ImportError:
        return None
    pool = _PG_POOLS.get(db_url)
    if pool is not None:
        return pool
    with _PG_POOLS_LOCK:
        pool = _PG_POOLS.get(db_url)
        if pool is None:
            try:
                pool = psycopg2.pool.ThreadedConnectionPool(
                    1, _PG_POOL_MAXCONN, db_url, **_pg_connect_kwargs(db_url),
                )
            except Exception:
                logger.exception('Postgres connection pool init failed')
                return None
            _PG_POOLS[db_url] = pool
        return pool


def _reset_pg_pools() -> None:
    """Close and drop every pooled connection. For clean shutdown and tests."""
    with _PG_POOLS_LOCK:
        for pool in _PG_POOLS.values():
            try:
                pool.closeall()
            except Exception:
                pass
        _PG_POOLS.clear()


@contextmanager
def _pg_connection(db_url: str):
    """Yield a Postgres connection, returning it to the pool afterward.

    Prefers a pooled connection; falls back to a one-off direct connection if the
    pool is exhausted or unavailable. A connection that raises is discarded
    (never returned to the pool) so a broken/aborted-transaction connection is not
    handed to the next caller.
    """
    import psycopg2  # caller has already verified importability
    pool = _get_pg_pool(db_url)
    conn = None
    from_pool = False
    fallback_held = False
    try:
        if pool is not None:
            try:
                conn = pool.getconn()
                from_pool = True
            except psycopg2.pool.PoolError:
                conn = None  # exhausted — fall back to a bounded one-off connection
        if conn is None:
            # Bound the one-off fallback (#275 M4): if the fallback budget is also
            # saturated, shed the read rather than open an unbounded connection.
            if not _pg_fallback_sem.acquire(blocking=False):
                raise PgFallbackExhausted(db_url)
            fallback_held = True
            conn = psycopg2.connect(db_url, **_pg_connect_kwargs(db_url))
        yield conn
    except Exception:
        if conn is not None and from_pool and pool is not None:
            try:
                pool.putconn(conn, close=True)  # discard the broken connection
            except Exception:
                pass
            conn, from_pool = None, False
        raise
    finally:
        if conn is not None:
            try:
                if from_pool and pool is not None:
                    pool.putconn(conn)
                else:
                    conn.close()
            except Exception:
                pass
        if fallback_held:
            _pg_fallback_sem.release()

_HIDDEN_STATEMENTS_SQL = """
    SELECT z.zinvite, c.tid
    FROM zinvites z
    JOIN comments c ON c.zid = z.zid
    WHERE z.zinvite = ANY(%s) AND c.mod = -1
"""

# Returns all active statements with vote counts, seeds first then by agree rate.
# The agree-rate ordering is a heuristic proxy for group-representativeness when
# cluster data (math_main) is not yet available or computed.
# Counts use votes_latest_unique + COUNT(DISTINCT pid) so a participant is counted
# once at their CURRENT vote — raw `votes` + COUNT(*) would inflate every count by
# vote changes (see #269).
_STATEMENTS_SQL = """
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s),
    vote_stats AS (
      SELECT
        v.tid,
        COUNT(DISTINCT v.pid) FILTER (WHERE v.vote = -1)::int AS agree_count,
        COUNT(DISTINCT v.pid) FILTER (WHERE v.vote =  1)::int AS disagree_count,
        COUNT(DISTINCT v.pid) FILTER (WHERE v.vote =  0)::int AS pass_count
      FROM votes_latest_unique v, z WHERE v.zid = z.zid GROUP BY v.tid
    )
    SELECT
      c.tid,
      c.txt,
      c.mod,
      c.is_seed,
      COALESCE(vs.agree_count,    0) AS agree_count,
      COALESCE(vs.disagree_count, 0) AS disagree_count,
      COALESCE(vs.pass_count,     0) AS pass_count,
      c.is_meta,
      EXISTS (
        SELECT 1 FROM votes_latest_unique o
        WHERE o.zid = c.zid AND o.tid = c.tid AND o.pid <> c.pid
      ) AS has_responses,
      c.created
    FROM comments c
    JOIN z ON c.zid = z.zid
    LEFT JOIN vote_stats vs ON c.tid = vs.tid
    WHERE c.active = TRUE
    ORDER BY c.tid
"""

# Draft advice needs neither vote totals nor hidden statements. Select the
# newest approved and waiting texts here, before transporting any rows (#694).
_SIMILARITY_CANDIDATES_SQL = """
    SELECT c.tid, c.txt
    FROM comments c JOIN zinvites z ON z.zid = c.zid
    WHERE z.zinvite = %s AND c.active = TRUE AND c.mod IN (0, 1)
      AND (NOT %s OR c.tid = ANY(%s))
    ORDER BY c.tid DESC
    LIMIT %s
"""
_SIMILARITY_QUERY_TIMEOUT_MS = 500

_STRICT_MODERATION_SQL = """
    SELECT c.strict_moderation
    FROM conversations c JOIN zinvites z ON z.zid = c.zid
    WHERE z.zinvite = %s
"""

# The flags Polis's PUT /api/v3/comments overwrites. That endpoint requires
# active, mod, is_meta and velocity together and stores the first three, so a
# change to one of them must send the current value of the others (#415, #416).
# No active filter: a statement deactivated upstream must stay deactivated.
_STATEMENT_FLAGS_SQL = """
    SELECT c.tid, c.active, c.mod, c.is_meta, c.is_seed
    FROM comments c
    JOIN zinvites z ON z.zid = c.zid
    WHERE z.zinvite = %s AND c.tid = %s
"""

# The Polis system account (Q173, owner 2026-12-12). Proto creates every Polis
# conversation with one system account, the conversation's owner (conversations.owner).
# Seeding a statement through the moderator path casts an author pass from the owner's
# own pid (ref_polis-data-model.md, "Submitting a statement casts a vote"). Those passes
# are not responses, so the owner's pid is left out of every reported figure. It is
# found only by uid = conversations.owner in that zid, never by a fixed pid; when the
# owner has no participant row nothing is left out. NOT EXISTS, unlike NOT IN or
# NOT (pid = ANY(...)), stays true when the lookup finds nothing.
def _not_system_account(pid: str, zid: str) -> str:
    return (
        'NOT EXISTS (SELECT 1 FROM conversations sc'
        ' JOIN participants sp ON sp.zid = sc.zid AND sp.uid = sc.owner'
        f' WHERE sc.zid = {zid} AND sp.pid = {pid})'
    )


# Rank the complete Explore list. A seed's automatic pass must not move a
# statement over the response minimum, or change the share used by the report.
_FEATURED_CANDIDATES_SQL = f"""
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s),
    vote_stats AS (
      SELECT
        v.tid,
        COUNT(DISTINCT v.pid) FILTER (WHERE v.vote = -1)::int  AS n_agree,
        COUNT(DISTINCT v.pid) FILTER (WHERE v.vote =  1)::int  AS n_disagree,
        COUNT(DISTINCT v.pid) FILTER (WHERE v.vote =  0)::int  AS n_pass,
        COUNT(DISTINCT v.pid)::int                            AS n_votes
      FROM votes_latest_unique v, z
      WHERE v.zid = z.zid AND {_not_system_account('v.pid', 'v.zid')}
      GROUP BY v.tid
    )
    SELECT
      c.tid,
      c.txt,
      c.is_seed,
      COALESCE(vs.n_agree,    0) AS n_agree,
      COALESCE(vs.n_disagree, 0) AS n_disagree,
      COALESCE(vs.n_pass,     0) AS n_pass,
      COALESCE(vs.n_votes,    0) AS n_votes
    FROM comments c
    JOIN z ON c.zid = z.zid
    LEFT JOIN vote_stats vs ON c.tid = vs.tid
    -- A meta statement asks about the participant, not the topic: never featured (#415).
    WHERE c.active = TRUE AND c.mod = 1 AND c.is_meta = FALSE
    ORDER BY c.tid
    LIMIT %s
"""

# Per-statement vote counts for either Explore or informed voting.
# Uses votes_latest_unique (one vote per participant per statement) — the same
# table Polis math uses — so counts are deduplicated and authoritative.
# allowed_tids limits the query to the visible set in this round. Hidden tids
# are excluded by passing only the non-moderated set from the caller.
# excluded_pids is an array of Polis participant IDs (ints) to exclude from counts
# within this round only. Proto retains all votes after a ban (#660).
# The system account's votes are always left out (see _not_system_account).
# Raw vote sign: -1 = agree, +1 = disagree, 0 = pass (Polis convention).
_ROUND_VOTE_COUNTS_SQL = f"""
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s)
    SELECT
      v.tid,
      COUNT(DISTINCT v.pid) FILTER (WHERE v.vote = -1) AS n_agree,
      COUNT(DISTINCT v.pid) FILTER (WHERE v.vote =  1) AS n_disagree,
      COUNT(DISTINCT v.pid) FILTER (WHERE v.vote =  0) AS n_pass,
      COUNT(DISTINCT v.pid)                             AS n_voters
    FROM votes_latest_unique v, z
    WHERE v.zid = z.zid
      AND v.tid = ANY(%s)
      AND NOT (v.pid = ANY(%s))
      AND {_not_system_account('v.pid', 'v.zid')}
    GROUP BY v.tid
"""

# Total distinct participant count for either round, optionally
# excluding round-local pids, and never counting the system account.
# Used as the denominator for participation rate.
_ROUND_PARTICIPANT_COUNT_SQL = f"""
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s)
    SELECT COUNT(DISTINCT v.pid)
    FROM votes_latest_unique v, z
    WHERE v.zid = z.zid
      AND NOT (v.pid = ANY(%s))
      AND {_not_system_account('v.pid', 'v.zid')}
"""

# A pid is scoped to its zid. Match the shared Polis uid and count only people
# with a recorded response in both rounds, as in the per-round participant counts.
# Each round's system account is left out, by that round's own owner.
_MATCHED_ROUND_PARTICIPANT_COUNT_SQL = f"""
    WITH rounds AS (
        SELECT z2.zid AS p2_zid, z6.zid AS p6_zid
        FROM zinvites z2 CROSS JOIN zinvites z6
        WHERE z2.zinvite = %s AND z6.zinvite = %s AND z2.zid <> z6.zid
    )
    SELECT (
        SELECT COUNT(DISTINCT p2.uid)
        FROM participants p2
        JOIN participants p6 ON p6.zid = rounds.p6_zid AND p6.uid = p2.uid
        WHERE p2.zid = rounds.p2_zid
          AND NOT (p2.pid = ANY(%s))
          AND NOT (p6.pid = ANY(%s))
          AND {_not_system_account('p2.pid', 'p2.zid')}
          AND {_not_system_account('p6.pid', 'p6.zid')}
          AND EXISTS (
              SELECT 1 FROM votes_latest_unique v WHERE v.zid = p2.zid AND v.pid = p2.pid
          )
          AND EXISTS (
              SELECT 1 FROM votes_latest_unique v WHERE v.zid = p6.zid AND v.pid = p6.pid
          )
    )
    FROM rounds
"""

# The lifecycle page's two intersections with Explore (#463). Keep identity joins
# in Postgres. Like the report's matched-round count, a response includes a pass
# and a person counts once, irrespective of how many statements they answered.
# The current votes determine membership. Only the first response time needs
# append-only history, so a change of answer cannot reset that clock.
def _median_minutes(alias: str, opened: str) -> str:
    """No clock for a partial history, an unknown opening or a small sample."""
    return f"""
        CASE WHEN COUNT({alias}.uid) >= r.minimum
              AND COUNT({alias}.first_ms) = COUNT({alias}.uid)
              AND MIN({alias}.first_ms) >= r.{opened}
             THEN ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY {alias}.first_ms)
                         - r.{opened}) / 60000)::bigint END
    """


_PHASE_RETURNS_SQL = f"""
    WITH rounds AS (
        SELECT z2.zid AS explore, z6.zid AS informed,
               %s::bigint AS argument_opened, %s::bigint AS informed_opened, %s::int AS minimum
        FROM zinvites z2 LEFT JOIN zinvites z6 ON z6.zinvite = %s AND z6.zid <> z2.zid
        WHERE z2.zinvite = %s
    ),
    explorers AS (
        SELECT DISTINCT p2.uid
        FROM rounds r JOIN participants p2 ON p2.zid = r.explore
        WHERE NOT (p2.pid = ANY(%s))
          AND {_not_system_account('p2.pid', 'p2.zid')}
          AND EXISTS (
              SELECT 1 FROM votes_latest_unique v WHERE v.zid = p2.zid AND v.pid = p2.pid
          )
    ),
    arguments AS (
        SELECT pu.uid, MIN(a.at_ms) AS first_ms
        FROM UNNEST(%s::text[], %s::int[], %s::bigint[]) AS a(subject, tid, at_ms)
        JOIN particiapi_users pu ON pu.subject = a.subject
        JOIN particiapi_issuers pi ON pi.issid = pu.issid AND pi.issuer = %s
        JOIN rounds r ON TRUE
        JOIN comments c ON c.zid = r.explore AND c.tid = a.tid AND c.active AND c.mod >= 0
        GROUP BY pu.uid
    ),
    informed AS (
        SELECT p6.uid, MIN(h.created) AS first_ms
        FROM rounds r JOIN participants p6 ON p6.zid = r.informed
        JOIN explorers e ON e.uid = p6.uid
        LEFT JOIN votes h ON r.informed_opened IS NOT NULL AND h.zid = p6.zid AND h.pid = p6.pid
        WHERE NOT (p6.pid = ANY(%s))
          AND {_not_system_account('p6.pid', 'p6.zid')}
          AND EXISTS (
              SELECT 1 FROM votes_latest_unique v WHERE v.zid = p6.zid AND v.pid = p6.pid
          )
        GROUP BY p6.uid
    )
    SELECT COUNT(e.uid), COUNT(a.uid), {_median_minutes('a', 'argument_opened')},
           CASE WHEN r.informed IS NOT NULL THEN COUNT(i.uid) END,
           {_median_minutes('i', 'informed_opened')}
    FROM rounds r LEFT JOIN explorers e ON TRUE
    LEFT JOIN arguments a ON a.uid = e.uid
    LEFT JOIN informed i ON i.uid = e.uid
    GROUP BY r.explore, r.informed, r.argument_opened, r.informed_opened, r.minimum
"""


# Participant identity in Polis Postgres: wiki-polis binds each participant to Particiapi
# with a per-conversation SUBJECT (``_conversation_subject`` in app.py). Particiapi records
# that in ``particiapi_users(subject, issid, uid)`` + ``particiapi_issuers(issid, issuer)``,
# and the uid maps to the conversation's pid through ``participants(uid, zid)``. These
# queries used to go through ``xids`` instead: nothing writes ``xids`` under trusted-sub,
# and ``xids.zid`` (Polis migration 000015) does not exist on production, so they failed
# with "column x.zid does not exist".

# One person's read across multiple rounds. Every lookup is scoped to the
# Particiapi issuer, the subject in that consultation and that round's zid.
_OWN_ROUNDS_SQL = """
    WITH req AS (
        SELECT r.zinvite, r.subject
        FROM UNNEST(%s::text[], %s::text[]) AS r(zinvite, subject)
    ),
    zmap AS (
        SELECT zi.zinvite, zi.zid, req.subject
        FROM zinvites zi
        JOIN req ON req.zinvite = zi.zinvite
    ),
    pid_map AS (
        SELECT zmap.zinvite, zmap.zid, p.pid
        FROM zmap
        JOIN particiapi_users pu ON pu.subject = zmap.subject
        JOIN particiapi_issuers pi ON pi.issid = pu.issid AND pi.issuer = %s
        JOIN participants p ON p.uid = pu.uid AND p.zid = zmap.zid
    )
"""

# Continuity preflight (#96). Never request a session, create a uid, or send
# a uid/pid across the database boundary. Keep repeats in the input distinct.
_CONTINUITY_SQL = """
    WITH req AS (
        SELECT * FROM UNNEST(%s::text[], %s::text[], %s::text[])
        WITH ORDINALITY AS r(zinvite, previous, proposed, n)
    ), bindings AS (
        SELECT u.subject, u.uid FROM particiapi_users u
        JOIN particiapi_issuers i ON i.issid = u.issid AND i.issuer = %s
    ), checked AS (
        SELECT r.n, CASE
            WHEN COUNT(DISTINCT z.zid) <> 1 THEN 'ambiguous_round'
            WHEN COUNT(old.uid) = 0 THEN 'missing_current'
            WHEN COUNT(proposed.uid) = 0 THEN 'missing_alias'
            WHEN COUNT(DISTINCT old.uid) <> 1 OR COUNT(DISTINCT proposed.uid) <> 1
                OR MIN(old.uid) <> MIN(proposed.uid) THEN 'conflicting_identity'
            WHEN COUNT(other.uid) > 0 THEN 'conflicting_identity'
            WHEN COUNT(p.pid) = 0 THEN 'missing_participant'
            WHEN COUNT(p.pid) <> 1 THEN 'ambiguous_binding'
            ELSE 'verified'
        END AS status
        FROM req r
        LEFT JOIN zinvites z ON z.zinvite = r.zinvite
        LEFT JOIN bindings old ON old.subject = r.previous
        LEFT JOIN bindings proposed ON proposed.subject = r.proposed
        LEFT JOIN bindings other ON other.uid = old.uid AND other.subject NOT IN (r.previous, r.proposed)
        LEFT JOIN participants p ON p.zid = z.zid AND p.uid = old.uid
        GROUP BY r.n
    )
    SELECT status, COUNT(*) FROM checked GROUP BY status
"""


# A reaction is a deliberate response, including a pass. Ignore automatic
# author votes. Replacements count once. No choice or participant id is read
# into the application, only a count per requested round.
_OWN_REACTIONS_SQL = _OWN_ROUNDS_SQL + f"""
    SELECT z.zinvite, COUNT(DISTINCT c.tid)
    FROM zmap z
    LEFT JOIN pid_map p ON p.zinvite = z.zinvite AND p.zid = z.zid
    LEFT JOIN votes_latest_unique v ON v.zid = z.zid AND v.pid = p.pid
        AND {_not_system_account('v.pid', 'v.zid')}
    LEFT JOIN comments c ON c.zid = z.zid AND c.tid = v.tid AND c.pid <> p.pid
    GROUP BY z.zinvite
"""


# Authorship belongs to the Explore round only. The mapped informed copy is
# seeded by the system and has its own moderation decision. Return no item ids.
_OWN_FEATURED_SQL = _OWN_ROUNDS_SQL + f""",
    listed AS (
        SELECT * FROM UNNEST(%s::text[], %s::int[], %s::text[], %s::int[])
            AS selection(zinvite, tid, informed, informed_tid)
    )
    SELECT DISTINCT p.zinvite, s.tid
    FROM pid_map p
    JOIN listed s ON s.zinvite = p.zinvite
    JOIN comments c ON c.zid = p.zid AND c.tid = s.tid AND c.pid = p.pid
    WHERE c.active AND c.mod = 1 AND c.is_seed IS NOT TRUE AND c.is_meta IS NOT TRUE
      AND {_not_system_account('p.pid', 'p.zid')}
      AND (s.informed IS NULL OR EXISTS (
          SELECT 1 FROM zinvites z JOIN comments i ON i.zid = z.zid
          WHERE z.zinvite = s.informed AND i.tid = s.informed_tid AND i.active AND i.mod = 1
      ))
"""


def _own_round_params(subjects_by_zinvite: dict[str, str | None]) -> tuple | None:
    pairs = [(z, subject) for z, subject in subjects_by_zinvite.items()
             if _SAFE_ZINVITE.fullmatch(z or '') and subject]
    if not pairs:
        return None
    return [z for z, _ in pairs], [subject for _, subject in pairs], PARTICIAPI_ISSUER


# Progress on approved statements, including a pass as an answer.
_STATEMENTS_REMAINING_BULK_SQL = _OWN_ROUNDS_SQL + """,
    total_stmts AS (
        SELECT zmap.zinvite, COUNT(c.tid)::int AS n_total
        FROM comments c
        JOIN zmap ON c.zid = zmap.zid
        WHERE c.active = TRUE AND c.mod = 1
        GROUP BY zmap.zinvite
    ),
    voted_stmts AS (
        SELECT zmap.zinvite, COUNT(DISTINCT v.tid)::int AS n_voted
        FROM votes_latest_unique v
        JOIN zmap ON v.zid = zmap.zid
        JOIN pid_map pm ON pm.zid = v.zid AND pm.pid = v.pid
        JOIN comments c ON c.zid = zmap.zid AND c.tid = v.tid
          AND c.active = TRUE AND c.mod = 1
        GROUP BY zmap.zinvite
    )
    SELECT
        ts.zinvite,
        ts.n_total,
        COALESCE(vs.n_voted, 0) AS n_voted,
        GREATEST(0, ts.n_total - COALESCE(vs.n_voted, 0)) AS n_remaining
    FROM total_stmts ts
    LEFT JOIN voted_stmts vs USING (zinvite)
"""

# Statements awaiting moderation (mod = 0, still active) across MANY conversations, in
# one round trip, for Admin home (#538). zinvites is an ARRAY of text; a conversation
# with nothing pending has no row (the caller reads a missing zinvite as 0).
_PENDING_STATEMENTS_BULK_SQL = """
    WITH zmap AS (
        SELECT zi.zinvite, zi.zid
        FROM zinvites zi
        WHERE zi.zinvite = ANY(%s)
    )
    SELECT zmap.zinvite, COUNT(c.tid)::int AS n_pending
    FROM comments c
    JOIN zmap ON c.zid = zmap.zid
    WHERE c.active = TRUE AND c.mod = 0
    GROUP BY zmap.zinvite
"""

# Statement vote progress for MANY participants in ONE conversation, in a single
# query — the batched inverse of _STATEMENTS_REMAINING_BULK_SQL (one zinvite, many
# subjects, grouped by subject). Used by the admin participants page. Driving the result
# from `req` (the requested subjects) means every participant gets a row with n_total
# filled and n_voted = 0 when they have no recorded votes. Params: zinvite, text[] of
# subjects, issuer.
_STATEMENT_PROGRESS_BY_SUBJECT_SQL = """
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s),
    req AS (SELECT UNNEST(%s::text[]) AS subject),
    total AS (
        SELECT COUNT(c.tid)::int AS n_total
        FROM comments c, z
        WHERE c.zid = z.zid AND c.active = TRUE AND c.mod = 1
    ),
    pid_map AS (
        SELECT req.subject, p.pid
        FROM req
        JOIN particiapi_users pu ON pu.subject = req.subject
        JOIN particiapi_issuers pi ON pi.issid = pu.issid AND pi.issuer = %s
        JOIN z ON TRUE
        JOIN participants p ON p.uid = pu.uid AND p.zid = z.zid
    ),
    voted AS (
        SELECT pm.subject, COUNT(DISTINCT v.tid)::int AS n_voted
        FROM votes_latest_unique v
        JOIN z ON v.zid = z.zid
        JOIN pid_map pm ON pm.pid = v.pid
        JOIN comments c ON c.zid = z.zid AND c.tid = v.tid
          AND c.active = TRUE AND c.mod = 1
        GROUP BY pm.subject
    )
    SELECT
        req.subject,
        (SELECT n_total FROM total)                                        AS n_total,
        COALESCE(vd.n_voted, 0)                                            AS n_voted,
        GREATEST(0, (SELECT n_total FROM total) - COALESCE(vd.n_voted, 0)) AS n_remaining
    FROM req
    LEFT JOIN voted vd USING (subject)
"""

# Which statements each of many participants has answered in one conversation (#689).
# Every vote counts, a pass too, as in the participant's own list of votes.
_VOTED_STATEMENTS_BY_SUBJECT_SQL = """
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s),
    req AS (SELECT UNNEST(%s::text[]) AS subject)
    SELECT req.subject, v.tid
    FROM req
    JOIN particiapi_users pu ON pu.subject = req.subject
    JOIN particiapi_issuers pi ON pi.issid = pu.issid AND pi.issuer = %s
    JOIN z ON TRUE
    JOIN participants p ON p.uid = pu.uid AND p.zid = z.zid
    JOIN votes_latest_unique v ON v.zid = z.zid AND v.pid = p.pid
"""

# Personal votes: the logged-in participant's own votes in a given conversation,
# keyed by statement tid. Used to show "You: Agreed / Disagreed / Passed" on
# the results surfaces. Requires the participant's Polis pid.
_PERSONAL_VOTES_SQL = """
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s)
    SELECT v.tid, v.vote
    FROM votes_latest_unique v, z
    WHERE v.zid = z.zid AND v.pid = %s
"""

# One participant's own votes in one conversation, found by their conversation-scoped
# subject (the same subject -> uid -> pid path as the progress counts above), limited to
# the statements asked for. Params: zinvite, subject, issuer, int[] of tids. No row when
# the subject has no binding or no participant record in this conversation.
_OWN_VOTES_BY_SUBJECT_SQL = """
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s)
    SELECT v.tid, v.vote
    FROM z
    JOIN particiapi_users pu ON pu.subject = %s
    JOIN particiapi_issuers pi ON pi.issid = pu.issid AND pi.issuer = %s
    JOIN participants p ON p.uid = pu.uid AND p.zid = z.zid
    JOIN votes_latest_unique v ON v.zid = z.zid AND v.pid = p.pid
    WHERE v.tid = ANY(%s)
"""

# Pack order is the order of FIRST answers (#505), whatever mode the participant
# selected at the time. Replacing an answer changes its value, never its position.
# Exclude authors' automatic votes up front. Filter moderation AFTER slicing so
# removing a statement does not move somebody else's card into this pack.
_OWN_FIRST_ANSWERS_SQL = """
        SELECT p.zid, p.pid, v.tid, MIN(v.created) AS first_answer
        FROM zinvites z
        JOIN particiapi_users pu ON pu.subject = %s
        JOIN particiapi_issuers pi ON pi.issid = pu.issid AND pi.issuer = %s
        JOIN participants p ON p.uid = pu.uid AND p.zid = z.zid
        JOIN votes v ON v.zid = p.zid AND v.pid = p.pid
        JOIN comments c ON c.zid = v.zid AND c.tid = v.tid AND c.pid <> p.pid
        WHERE z.zinvite = %s
        GROUP BY p.zid, p.pid, v.tid
        ORDER BY first_answer, v.tid
"""
_OWN_EXPLORE_PACK_SQL = f"""
    WITH pack AS ({_OWN_FIRST_ANSWERS_SQL} LIMIT %s OFFSET %s)
    SELECT c.tid, c.txt, c.is_meta, v.vote
    FROM pack
    JOIN comments c ON c.zid = pack.zid AND c.tid = pack.tid
    JOIN votes_latest_unique v ON v.zid = pack.zid AND v.pid = pack.pid AND v.tid = pack.tid
    WHERE c.active = TRUE AND c.mod = 1
    ORDER BY pack.first_answer, pack.tid
"""
# The same order as a whole, hidden statements included: a pack is a range in it.
_OWN_EXPLORE_ORDER_SQL = f"""
    WITH answers AS ({_OWN_FIRST_ANSWERS_SQL})
    SELECT tid FROM answers ORDER BY first_answer, tid
"""


# How many responses one participant gave over the given rounds of a consultation, by
# their conversation-scoped subject: every statement they answered counts once, passes
# included. Params: text[] of zinvites, subject, issuer. Only the count leaves Postgres.
_OWN_RESPONSE_COUNT_SQL = """
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = ANY(%s))
    SELECT COUNT(*)
    FROM z
    JOIN particiapi_users pu ON pu.subject = %s
    JOIN particiapi_issuers pi ON pi.issid = pu.issid AND pi.issuer = %s
    JOIN participants p ON p.uid = pu.uid AND p.zid = z.zid
    JOIN votes_latest_unique v ON v.zid = z.zid AND v.pid = p.pid
"""

# The own-votes read runs inside a participant's page load, so it gives up early. This
# limits the statement; _PG_CONNECT_TIMEOUT limits opening the connection, and
# _PG_TCP_KWARGS a connection whose server stopped answering: about 10 s when the query
# is never acknowledged, up to about a minute when the server vanished after receiving
# it. Requests waiting for a connection during an outage queue behind each other, so
# under load the wait can be longer still.
_OWN_VOTES_TIMEOUT_MS = 2000

# How the answers to two statements combine, for every two of the given statements in
# one conversation: one row per (statement, statement, vote, vote) with the number of
# participants who gave that combination. Params: zinvite, int[] of tids, int[] of
# excluded pids. Only counts leave Postgres; no participant row does.
# Raw vote sign: -1 = agree, +1 = disagree, 0 = pass (Polis convention).
# The Polis system account (the participant whose uid is conversations.owner) is left
# out: seeding gives it a pass on every statement, which is not a response (Q173). NOT
# EXISTS, so a round without an owner row excludes nobody.
_ANSWER_PAIR_COUNTS_SQL = """
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s),
    v AS (
        SELECT v.pid, v.tid, v.vote
        FROM votes_latest_unique v, z
        WHERE v.zid = z.zid
          AND v.tid = ANY(%s)
          AND NOT (v.pid = ANY(%s))
          AND NOT EXISTS (SELECT 1 FROM conversations sc JOIN participants sp ON sp.zid = sc.zid AND sp.uid = sc.owner
                          WHERE sc.zid = v.zid AND sp.pid = v.pid)
    )
    SELECT a.tid, b.tid, a.vote, b.vote, COUNT(*)
    FROM v a
    JOIN v b ON b.pid = a.pid AND b.tid > a.tid
    GROUP BY a.tid, b.tid, a.vote, b.vote
"""

# Kept or changed, per featured statement: the answer in the Explore round against the
# answer in the informed round, for people who answered that statement in both rounds.
# The two rounds are two conversations; a person is matched by the Polis uid they share
# (as in the matched-round count above), never by a pid, which is scoped to its round.
# Params: Explore zinvite, informed zinvite, int[] of Explore tids and int[] of informed
# tids (parallel: the same statement in each round), excluded Explore pids, excluded
# informed pids. One row per (informed tid, Explore vote, informed vote) with the number
# of people. Only counts leave Postgres. The system account of each round is left out,
# as in the pair counts above (Q173).
_ANSWER_CHANGE_COUNTS_SQL = """
    WITH rounds AS (
        SELECT z2.zid AS p2_zid, z6.zid AS p6_zid
        FROM zinvites z2 CROSS JOIN zinvites z6
        WHERE z2.zinvite = %s AND z6.zinvite = %s AND z2.zid <> z6.zid
    ),
    statements AS (
        SELECT s.p2_tid, s.p6_tid
        FROM UNNEST(%s::int[], %s::int[]) AS s(p2_tid, p6_tid)
    )
    SELECT statements.p6_tid, v2.vote, v6.vote, COUNT(*)
    FROM rounds
    CROSS JOIN statements
    JOIN votes_latest_unique v2 ON v2.zid = rounds.p2_zid AND v2.tid = statements.p2_tid
    JOIN participants p2 ON p2.zid = v2.zid AND p2.pid = v2.pid
    JOIN participants p6 ON p6.zid = rounds.p6_zid AND p6.uid = p2.uid
    JOIN votes_latest_unique v6
      ON v6.zid = p6.zid AND v6.pid = p6.pid AND v6.tid = statements.p6_tid
    WHERE NOT (p2.pid = ANY(%s))
      AND NOT (p6.pid = ANY(%s))
      AND NOT EXISTS (SELECT 1 FROM conversations sc JOIN participants sp ON sp.zid = sc.zid AND sp.uid = sc.owner
                      WHERE sc.zid = p2.zid AND sp.pid = p2.pid)
      AND NOT EXISTS (SELECT 1 FROM conversations sc JOIN participants sp ON sp.zid = sc.zid AND sp.uid = sc.owner
                      WHERE sc.zid = p6.zid AND sp.pid = p6.pid)
    GROUP BY statements.p6_tid, v2.vote, v6.vote
"""

# The cross tables are an extra on the results page: a slow one is left out, not waited for.
_ANSWER_TABLES_TIMEOUT_MS = 5000

# Consultation snapshots (#500). One response per participant, round and
# statement. Keep votes on hidden statements except the author's automatic
# response to their own removed submission. Group by uid across both rounds,
# returning only the subject needed to deduplicate local argument contributors.
# A missing zinvite suppresses the entire result, even if the other round exists.
_CONSULTATION_COUNTS_SQL = f"""
    WITH rounds AS (
        SELECT zid, zinvite FROM zinvites WHERE zinvite = ANY(%s)
    ), voters AS (
        SELECT p.uid, COUNT(DISTINCT (v.zid, v.tid)) AS responses
        FROM rounds r JOIN votes_latest_unique v ON v.zid = r.zid
        JOIN participants p ON p.zid = v.zid AND p.pid = v.pid
        LEFT JOIN comments c ON c.zid = v.zid AND c.tid = v.tid
        WHERE {_not_system_account('v.pid', 'v.zid')}
          AND (c.pid IS DISTINCT FROM v.pid OR (c.active AND c.mod >= 0))
        GROUP BY p.uid
    ), visible AS (
        SELECT COUNT(*) AS statements FROM rounds r JOIN comments c ON c.zid = r.zid
        WHERE r.zinvite = %s AND c.active AND c.mod = 1
    )
    SELECT visible.statements, (
        SELECT pu.subject FROM particiapi_users pu
        JOIN particiapi_issuers pi ON pi.issid = pu.issid
        WHERE pi.issuer = %s AND pu.uid = voters.uid
    ), voters.responses
    FROM visible LEFT JOIN voters ON TRUE
    WHERE (SELECT COUNT(*) FROM rounds) = %s
"""

# The About figures. Participants and votes leave out the system account; the
# statement counts still count the statements it seeded.
_POLIS_STATS_SQL = f"""
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s),
    vd AS (
      SELECT v.pid, COUNT(*) FILTER (WHERE v.vote != 0) AS n
      FROM votes v
      WHERE v.zid = (SELECT zid FROM z)
        AND {_not_system_account('v.pid', 'v.zid')}
      GROUP BY v.pid
    ),
    vs AS (
      SELECT
        COUNT(pid)::int AS n_participants,
        COALESCE(SUM(n),0)::int AS n_votes,
        COALESCE(ROUND(AVG(n)::numeric,1),0)::float AS avg_votes,
        COALESCE(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY n::float),0) AS median_votes
      FROM vd
    ),
    ss AS (
      SELECT COUNT(*)::int AS n_statements,
             COUNT(*) FILTER (WHERE is_seed = TRUE)::int AS n_seed
      FROM comments c, z WHERE c.zid = z.zid AND active = TRUE AND mod >= 0
    )
    SELECT n_participants, n_votes, avg_votes, median_votes, n_statements, n_seed
    FROM vs, ss
"""

# Cumulative Overview series (#768). Match _POLIS_STATS_SQL above: a person's
# first response includes pass, votes cast count non-pass actions in the history.
# Polis stores created in milliseconds since the epoch. Only UTC days leave SQL.
_DAILY_ACTIVITY_SQL = f"""
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s),
    by_person AS (
        SELECT v.pid,
               (to_timestamp(v.created / 1000.0) AT TIME ZONE 'UTC')::date AS day,
               COUNT(*) FILTER (WHERE v.vote != 0) AS responses
        FROM votes v JOIN z ON z.zid = v.zid
        WHERE {_not_system_account('v.pid', 'v.zid')}
        GROUP BY v.pid, day
    ),
    activity AS (
        SELECT day, responses, ROW_NUMBER() OVER (PARTITION BY pid ORDER BY day) AS visit
        FROM by_person
    )
    SELECT day, COUNT(*) FILTER (WHERE visit = 1), COALESCE(SUM(responses), 0)::bigint
    FROM z LEFT JOIN activity ON TRUE
    GROUP BY day ORDER BY day
"""

# What blocks deleting a consultation. The passes Polis records for the system account when
# a statement is seeded are not responses, so a consultation nobody answered stays deletable.
_VALID_VOTE_COUNT_SQL = f"""
    WITH z AS (SELECT zid FROM zinvites WHERE zinvite = %s)
    SELECT COUNT(*)::int
    FROM votes_latest_unique v, z
    WHERE v.zid = z.zid
      AND {_not_system_account('v.pid', 'v.zid')}
"""


def _jsonb_array(value: str) -> str:
    """The jsonb value when it is an array, else an empty one: never a failed read."""
    return f"CASE WHEN jsonb_typeof({value}) = 'array' THEN {value} ELSE '[]'::jsonb END"


# Read only the aggregate fields from the same math environment as the Polis server.
# math_main.data is jsonb. Three more columns describe the system account only, so
# Python can take it out of the figures (services/polis_math.py):
# - the ids of the group clusters its pid sits in, worked out here from
#   data -> 'base-clusters' (parallel arrays 'id' and 'members'; members are pids) and
#   data -> 'group-clusters' (each {id, members}; members are base-cluster ids). No other
#   pid and no cluster membership leaves Postgres;
# - whether the saved math counted it: data -> 'user-vote-counts' is an object keyed by
#   the pid as text, over the same participants as data -> 'n'. Read from the snapshot,
#   not from the live votes, so a vote cast after the last math run changes nothing;
# - its votes as the saved math saw them, as [tid, vote] pairs: per statement its last
#   vote in the history (votes, by created) up to the math's last_vote_timestamp. The math
#   reads votes by created up to that point, so a vote or re-vote cast after the last math
#   run is not taken out of numbers that never held it.
_ROUND_OPINION_MATH_SQL = f"""
    WITH m AS (
        SELECT m.zid, m.data, m.last_vote_timestamp,
               m.data -> 'base-clusters' AS base_clusters,
               m.data -> 'group-clusters' AS group_clusters,
               m.data -> 'user-vote-counts' AS vote_counts
        FROM math_main m JOIN zinvites z ON z.zid = m.zid
        WHERE z.zinvite = %s AND m.math_env = 'prod'
    ),
    system_pid AS (
        SELECT p.pid
        FROM m
        JOIN conversations c ON c.zid = m.zid
        JOIN participants p ON p.zid = c.zid AND p.uid = c.owner
    )
    SELECT m.data -> 'n', m.group_clusters, m.data -> 'group-votes',
           m.data -> 'repness', m.data -> 'consensus',
           (SELECT COALESCE(jsonb_agg(DISTINCT g.cluster -> 'id'), '[]'::jsonb)
            FROM system_pid s
            CROSS JOIN LATERAL jsonb_array_elements(
                {_jsonb_array("m.base_clusters -> 'id'")}
            ) WITH ORDINALITY AS b(id, i)
            JOIN LATERAL jsonb_array_elements(
                {_jsonb_array("m.base_clusters -> 'members'")}
            ) WITH ORDINALITY AS bm(members, i) ON bm.i = b.i
            CROSS JOIN LATERAL jsonb_array_elements(
                {_jsonb_array("m.group_clusters")}
            ) AS g(cluster)
            WHERE jsonb_typeof(bm.members) = 'array'
              AND bm.members @> to_jsonb(s.pid)
              AND jsonb_typeof(g.cluster -> 'members') = 'array'
              AND (g.cluster -> 'members') @> b.id),
           EXISTS (SELECT 1 FROM system_pid s
                   WHERE jsonb_typeof(m.vote_counts) = 'object'
                     AND m.vote_counts ? s.pid::text),
           (SELECT COALESCE(jsonb_agg(jsonb_build_array(v.tid, v.vote) ORDER BY v.tid),
                            '[]'::jsonb)
            FROM system_pid s
            CROSS JOIN LATERAL (
                SELECT DISTINCT ON (h.tid) h.tid, h.vote
                FROM votes h
                WHERE h.zid = m.zid AND h.pid = s.pid AND h.created <= m.last_vote_timestamp
                ORDER BY h.tid, h.created DESC, h.vote
            ) v)
    FROM m
"""


# ── Participant client ────────────────────────────────────────────────────────

class PolisParticipantError(Exception):
    pass


class PolisParticipantClient:
    """Particiapi client — participant-facing reads only (port 8000)."""

    def __init__(self, particiapi_base: str):
        self._base = particiapi_base.rstrip('/')

    def _req(self, method: str, path: str, **kwargs):
        url = f"{self._base}/{path.lstrip('/')}"
        try:
            resp = _http.request(method, url, timeout=10, **kwargs)
        except requests.RequestException as exc:
            raise PolisParticipantError(str(exc)) from exc
        if not resp.ok:
            raise PolisParticipantError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json() if resp.content else {}

    def get_statements(self, conversation_id: str) -> tuple[list, list, list]:
        """Return (pending, approved, hidden).

        Particiapi has no moderation concept — all statements are returned as
        approved. pending and hidden are always empty.
        """
        data = self._req('GET', f'api/conversations/{conversation_id}/statements/')
        if not isinstance(data, dict):
            return [], [], []
        approved = [
            {'tid': int(tid), 'txt': s.get('text', ''), **s}
            for tid, s in data.items()
        ]
        return [], approved, []

    def get_settings(self, conversation_id: str) -> dict:
        try:
            return self._req('GET', f'api/conversations/{conversation_id}')
        except PolisParticipantError:
            return {}

    def get_results(self, conversation_id: str) -> dict | None:
        try:
            return self._req('GET', f'api/conversations/{conversation_id}/results/')
        except PolisParticipantError:
            return None


# ── Polis server admin client ─────────────────────────────────────────────────

POLIS_NOT_CONFIGURED_MESSAGE = (
    'Polis server is not configured. Set POLIS_SERVER_URL, '
    'POLIS_ADMIN_EMAIL, and POLIS_ADMIN_PASSWORD.'
)
POLIS_UNREACHABLE_MESSAGE = (
    'Could not reach Polis. Check the server connection and try again.'
)


def polis_server_config_error(url: str, email: str, password: str) -> str | None:
    """Return an operator-facing HTTP-admin config error, if any.

    Direct Postgres reads do not use this configuration, so callers invoke this
    only before HTTP admin operations rather than rejecting the entire client.
    """
    parsed = urlparse((url or '').strip())
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        return POLIS_NOT_CONFIGURED_MESSAGE
    if not (email or '').strip() or not password:
        return POLIS_NOT_CONFIGURED_MESSAGE
    return None


class PolisServerError(Exception):
    """Internal Polis failure with a safe message suitable for admin UI."""

    def __init__(self, message: str, *, admin_message: str | None = None):
        super().__init__(message)
        self.admin_message = admin_message or (
            'Could not complete the Polis operation. Check server logs for details.'
        )


class PolisServerClient:
    """Direct Polis server API client (port 8001 on VPS).

    Handles all privileged operations: conversation creation, statement moderation,
    strict-moderation toggle, seed statements, and conversation settings.
    Also queries Polis Postgres directly (db_url) for stats and featured candidates.
    """

    def __init__(self, polis_server_url: str, email: str, password: str,
                 db_url: str = ''):
        self._base     = polis_server_url.rstrip('/')
        self._email    = email
        self._password = password
        self._db_url   = db_url

    # Polis rejects plain HTTP form submissions unless the request appears to
    # come via HTTPS (checked via X-Forwarded-Proto). Since we call it over the
    # internal private network this header is safe to add.
    _HEADERS = {'X-Forwarded-Proto': 'https'}

    def _login(self) -> tuple[requests.Session, dict]:
        """Return (session, extra_headers) where extra_headers carries the auth token.

        Polis sets the token cookie with domain=POLIS_SERVER_NAME (e.g. polis.internal).
        That domain never matches our internal VPS hostname, so requests won't send the
        cookie automatically.  We extract the raw token from the response and return it
        as an explicit Cookie header for callers to merge into their requests.

        Uses the shared connection-pooled session (http_pool). Safe because the auth
        token is returned as an explicit header, never relied on via session cookies,
        and no session state is mutated here.
        """
        config_error = polis_server_config_error(
            self._base, self._email, self._password,
        )
        if config_error:
            raise PolisServerError(config_error, admin_message=config_error)

        sess = _http
        try:
            resp = sess.post(
                f'{self._base}/api/v3/auth/login',
                json={'email': self._email, 'password': self._password},
                headers=self._HEADERS,
                timeout=10,
            )
        except requests.RequestException as exc:
            raise PolisServerError(
                str(exc), admin_message=POLIS_UNREACHABLE_MESSAGE,
            ) from exc
        if not resp.ok:
            raise PolisServerError(
                f'Polis login failed (HTTP {resp.status_code}). '
                'Check POLIS_ADMIN_EMAIL / POLIS_ADMIN_PASSWORD env vars.',
                admin_message=(
                    'Could not authenticate with Polis. Check the admin credentials.'
                ),
            )
        token = resp.json().get('token')
        extra = {'x-polis': token} if token else {}
        return sess, extra

    # ── Conversations ─────────────────────────────────────────────────────────

    def create_conversation(self, title: str, strict_moderation: bool = False) -> str:
        """Create a Polis conversation and return its zinvite."""
        sess, auth_headers = self._login()
        headers = {**self._HEADERS, **auth_headers}
        try:
            resp = sess.post(
                f'{self._base}/api/v3/conversations',
                json={
                    'topic':             title,
                    'description':       '',
                    'is_active':         True,
                    'is_draft':          False,
                    'is_anon':           False,
                    'profanity_filter':  False,
                    'spam_filter':       False,
                    'strict_moderation': strict_moderation,
                },
                headers=headers,
                timeout=10,
            )
        except requests.RequestException as exc:
            raise PolisServerError(str(exc)) from exc
        if not resp.ok:
            raise PolisServerError(
                f'Polis conversation creation failed (HTTP {resp.status_code}): '
                f'{resp.text[:300]}'
            )
        # Response: {url: "...", zid: N}  — zinvite is the last path segment of url
        data = resp.json()
        url  = data.get('url', '')
        if url:
            slug = url.rstrip('/').rsplit('/', 1)[-1]
            if re.match(r'^[A-Za-z0-9]{6,20}$', slug):
                return slug
        raise PolisServerError('Polis returned no usable zinvite in response.')

    def set_strict_moderation(self, conversation_id: str, enabled: bool) -> None:
        sess, auth_headers = self._login()
        headers = {**self._HEADERS, **auth_headers}
        try:
            resp = sess.put(
                f'{self._base}/api/v3/conversations',
                json={'conversation_id': conversation_id, 'strict_moderation': enabled},
                headers=headers,
                timeout=10,
            )
        except requests.RequestException as exc:
            raise PolisServerError(str(exc)) from exc
        if not resp.ok:
            raise PolisServerError(
                f'Polis conversation settings update failed (HTTP {resp.status_code}): '
                f'{resp.text[:300]}'
            )

    def set_vis_type(self, conversation_id: str, vis_type: int) -> None:
        """Set the conversation's `vis_type` in Polis.

        Polis gates `GET /api/conversations/<id>/results/` on `vis_type <> 0`
        (surfaced as `results_available`), and defaults it to 0 — so results are
        hidden until this is set. We mirror it onto the results-phase toggle: a
        non-zero value makes the results visualisation available, 0 hides it.
        """
        sess, auth_headers = self._login()
        headers = {**self._HEADERS, **auth_headers}
        try:
            resp = sess.put(
                f'{self._base}/api/v3/conversations',
                json={'conversation_id': conversation_id, 'vis_type': vis_type},
                headers=headers,
                timeout=10,
            )
        except requests.RequestException as exc:
            raise PolisServerError(str(exc)) from exc
        if not resp.ok:
            raise PolisServerError(
                f'Polis vis_type update failed (HTTP {resp.status_code}): '
                f'{resp.text[:300]}'
            )

    def close_and_hide_conversation(self, conversation_id: str) -> None:
        """Deactivate a Polis conversation and hide results before local deletion."""
        sess, auth_headers = self._login()
        headers = {**self._HEADERS, **auth_headers}
        try:
            resp = sess.put(
                f'{self._base}/api/v3/conversations',
                json={
                    'conversation_id': conversation_id,
                    'is_active': False,
                    'vis_type': 0,
                },
                headers=headers,
                timeout=10,
            )
        except requests.RequestException as exc:
            raise PolisServerError(str(exc)) from exc
        if not resp.ok:
            raise PolisServerError(
                f'Polis conversation close/hide failed (HTTP {resp.status_code}): '
                f'{resp.text[:300]}'
            )

    # ── Statements ────────────────────────────────────────────────────────────

    def get_strict_moderation(self, zinvite: str) -> bool | None:
        """Whether Polis hides waiting statements from participants; None if unreadable.

        Read from Postgres: Particiapi's conversation answer does not carry this setting.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(_STRICT_MODERATION_SQL, (zinvite,), 'get_strict_moderation')
        return bool(rows[0][0]) if rows else None

    def get_statement_flags(self, zinvite: str, tid: int) -> dict | None:
        """Return {active, mod, is_meta, is_seed} for one statement, or None.

        None means the flags could not be read (no Postgres, a bad zinvite, a failed
        query) or the statement does not exist. Callers that write must then refuse.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(_STATEMENT_FLAGS_SQL, (zinvite, int(tid)),
                              'get_statement_flags')
        if not rows:
            return None
        _tid, active, mod, is_meta, is_seed = rows[0]
        return {'active': bool(active), 'mod': int(mod),
                'is_meta': bool(is_meta), 'is_seed': bool(is_seed)}

    def _put_statement(self, conversation_id: str, tid: int, *,
                       mod: int, active: bool, is_meta: bool, action: str) -> None:
        sess, auth_headers = self._login()
        self._put_statement_with(
            sess, {**self._HEADERS, **auth_headers}, conversation_id, tid,
            mod=mod, active=active, is_meta=is_meta, action=action,
        )

    def _put_statement_with(
        self, sess, headers: dict, conversation_id: str, tid: int, *,
        mod: int, active: bool, is_meta: bool, action: str,
    ) -> None:
        """PUT mod, active and is_meta for one statement on a logged-in session."""
        try:
            resp = sess.put(
                f'{self._base}/api/v3/comments',
                json={
                    'conversation_id': conversation_id,
                    'tid':             tid,
                    'mod':             mod,
                    'active':          active,
                    'is_meta':         is_meta,
                    # Required by Polis, but not stored (it updates active, mod, is_meta).
                    'velocity':        0.5,
                },
                headers=headers,
                timeout=10,
            )
        except requests.RequestException as exc:
            raise PolisServerError(str(exc)) from exc
        if not resp.ok:
            raise PolisServerError(
                f'Polis {action} failed (HTTP {resp.status_code}): {resp.text[:300]}'
            )

    def _require_flags(self, conversation_id: str, tid: int) -> dict:
        flags = self.get_statement_flags(conversation_id, tid)
        if flags is None:
            raise PolisServerError(
                f'The current state of statement {tid} could not be read; nothing was changed.',
                admin_message=POLIS_UNREACHABLE_MESSAGE,
            )
        return flags

    def moderate(self, conversation_id: str, tid: int, mod: int) -> None:
        """Set mod value on a statement (1=approved, 0=pending, -1=hidden).

        Reads the statement's current active and is_meta first and sends them back
        unchanged, so moderation never clears a meta mark or reactivates a statement
        (#416). Refuses when they cannot be read.
        """
        flags = self._require_flags(conversation_id, tid)
        self._put_statement(conversation_id, tid, mod=mod, active=flags['active'],
                            is_meta=flags['is_meta'], action='moderation')

    def set_meta(self, conversation_id: str, tid: int, is_meta: bool) -> None:
        """Mark or unmark a statement as meta, keeping its mod and active values (#415)."""
        flags = self._require_flags(conversation_id, tid)
        self._put_statement(conversation_id, tid, mod=flags['mod'], active=flags['active'],
                            is_meta=bool(is_meta), action='meta change')

    def _post_seed(self, sess, headers: dict, conversation_id: str, text: str) -> int | None:
        """POST a single seed statement to Polis and return its tid.

        Raises PolisServerError when the statement was not created. A 2xx response
        without a usable tid returns None: Polis has created the statement, so raising
        would invite a retry that adds it a second time (#240)."""
        try:
            resp = sess.post(
                f'{self._base}/api/v3/comments',
                json={
                    'conversation_id': conversation_id,
                    'txt':             text,
                    'is_seed':         True,
                    'vote':            0,
                },
                headers=headers,
                timeout=10,
            )
        except requests.RequestException as exc:
            raise PolisServerError(
                str(exc), admin_message=POLIS_UNREACHABLE_MESSAGE,
            ) from exc
        if not resp.ok:
            raise PolisServerError(
                f'Polis seed statement creation failed (HTTP {resp.status_code}): '
                f'{resp.text[:300]}'
            )
        try:
            return int(resp.json()['tid'])
        except (ValueError, TypeError, KeyError, AttributeError):
            logger.warning(
                'Seed statement in %s was created but Polis returned no usable tid '
                '(HTTP %s); it cannot be approved here', conversation_id, resp.status_code,
            )
            return None

    def _approve_seed(self, sess, headers: dict, conversation_id: str, tid: int,
                      is_meta: bool = False) -> bool:
        """Approve an organizer seed explicitly (#240), so its state does not depend
        on whether the Polis account happens to moderate this conversation.
        Returns False, and logs, when the statement exists but approval failed."""
        try:
            # A seed that was just created is active and not meta; the values are sent
            # as they should be, so no flag read is needed for a new statement. A copied
            # meta statement (#408) is made meta in the same write.
            self._put_statement_with(sess, headers, conversation_id, tid, mod=1,
                                     active=True, is_meta=bool(is_meta), action='moderation')
        except PolisServerError:
            logger.warning(
                'Seed statement %s in %s was created but not approved',
                tid, conversation_id, exc_info=True,
            )
            return False
        return True

    def add_seed(self, conversation_id: str, text: str) -> tuple[int | None, bool]:
        """Add an organizer seed statement (is_seed=True) and approve it.

        Returns (tid, approved). Raises PolisServerError when the statement could
        not be created; an approval failure after creation returns approved=False.
        A statement created without a usable tid returns (None, False): it exists,
        but cannot be approved without its id.
        """
        sess, auth_headers = self._login()
        headers = {**self._HEADERS, **auth_headers}
        tid = self._post_seed(sess, headers, conversation_id, text)
        if tid is None:
            return None, False
        return tid, self._approve_seed(sess, headers, conversation_id, tid)

    def bulk_add_seeds(
        self, conversation_id: str, texts: list[str]
    ) -> tuple[int, list[tuple[str, PolisServerError]], int]:
        """Add and approve multiple seed statements with a single login.

        Returns (successes, failures, failed_approvals): successes counts created
        statements, failures is a list of (text, exc) pairs for statements that
        were not created, and failed_approvals counts created statements whose
        approval failed. Raises PolisServerError only if login itself fails.
        """
        successes = failed_approvals = 0
        failures: list[tuple[str, PolisServerError]] = []
        for text, (created, tid, error, approved) in zip(
                texts, list(self.add_seeds_each(conversation_id, texts))):
            if not created:
                failures.append((text, error))
                continue
            successes += 1
            if not approved:
                failed_approvals += 1
        return successes, failures, failed_approvals

    def add_seeds_each(
        self, conversation_id: str, texts: list[str], metas: list[bool] | None = None,
    ) -> Iterator[tuple[bool, int | None, PolisServerError | None, bool]]:
        """Add and approve seed statements with a single login, yielding one outcome per
        text as it is done, so a caller that is stopped halfway knows what was made.

        Each outcome is (created, tid, error, approved), in the order of ``texts``: a
        statement that was not created has its error; one created without a usable tid has
        tid None and is not approved. ``metas``, when given, marks which texts are approved
        as meta statements. Raises PolisServerError (on the first ``next``) only if login
        itself fails. Nothing here logs a statement's text.
        """
        sess, auth_headers = self._login()
        headers = {**self._HEADERS, **auth_headers}
        for index, text in enumerate(texts):
            try:
                tid = self._post_seed(sess, headers, conversation_id, text)
            except (requests.RequestException, PolisServerError) as exc:
                yield (False, None, PolisServerError(str(exc)) if not isinstance(exc, PolisServerError) else exc, False)
                continue
            is_meta = bool(metas[index]) if metas is not None else False
            approved = tid is not None and self._approve_seed(
                sess, headers, conversation_id, tid, is_meta=is_meta)
            yield (True, tid, None, approved)

    def add_seed_return_id(self, conversation_id: str, text: str) -> int:
        """Add a seed statement and return the Polis statement ID (tid).
        Raises PolisServerError if the response is not JSON or does not include a tid."""
        sess, auth_headers = self._login()
        tid = self._post_seed(sess, {**self._HEADERS, **auth_headers}, conversation_id, text)
        if tid is None:
            raise PolisServerError('Polis returned no usable tid for seed statement.')
        return tid

    # ── Direct Postgres reads ─────────────────────────────────────────────────

    def _pg_query(self, sql: str, params: tuple, label: str, *,
                  timeout_ms: int | None = None,
                  log_error_text: bool = True) -> list[tuple] | None:
        """Run a parameterised Postgres query and return all rows, or None on failure.

        Returns None when db_url is absent, psycopg2 is unavailable, or the
        query raises. Callers are responsible for their own zinvite guard.
        With ``timeout_ms`` the query is cancelled by Postgres after that long and the
        result is None. Such a read is made inside a page load, so nothing is retried:
        not a cancelled query, and not a broken or refused connection either.
        With ``log_error_text=False`` a failure is logged as the label and the exception
        class only. A Postgres error text can quote the statement with its parameters
        filled in, so a read whose parameters name a participant must not log it.
        """
        try:
            import psycopg2  # importability check; used in _pg_connection
        except ImportError:
            logger.exception('psycopg2 not available — %s unavailable', label)
            return None
        # A pooled connection can be closed by the server during idle and the pool
        # does not pre-ping (unlike the SQLAlchemy/HTTP pools). Retry ONCE on a
        # connection-level error with a fresh borrow — _pg_connection has already
        # discarded the broken connection — so the first read after idle doesn't
        # spuriously report the stats/results as unavailable (#275 M2). Query-level
        # errors are not retried (a retry won't fix them).
        for attempt in (1, 2):
            try:
                with _pg_connection(self._db_url) as conn:
                    with conn.cursor() as cur:
                        if timeout_ms:
                            # SET LOCAL lasts until the rollback below, so the limit
                            # never follows the connection back into the pool.
                            cur.execute('SET LOCAL statement_timeout = %s', (int(timeout_ms),))
                        cur.execute(sql, params)
                        rows = cur.fetchall()
                    conn.rollback()  # end the implicit read-only txn before reuse
                return rows
            except psycopg2.extensions.QueryCanceledError:
                logger.warning('Postgres %s timed out', label)
                return None
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
                if attempt == 1 and not timeout_ms:
                    logger.warning('Postgres %s hit a stale/broken connection; retrying once', label)
                    continue
                if not log_error_text:
                    logger.warning('Postgres %s failed: %s', label, type(exc).__name__)
                    return None
                logger.exception('Postgres %s failed after retry', label)
                return None
            except Exception as exc:
                if not log_error_text:
                    logger.warning('Postgres %s failed: %s', label, type(exc).__name__)
                    return None
                logger.exception('Postgres %s failed', label)
                return None

    def get_similarity_candidates(
        self, zinvite: str, sibling_tids: list[int] | None = None,
    ) -> list[similar_statements.Candidate] | None:
        """Bounded, newest-first candidates for an optional draft check (#561, #694).

        None checks all eligible statements. An empty list means no siblings.
        The draft itself is never sent to Postgres.
        """
        if not self._db_url or not _SAFE_ZINVITE.fullmatch(zinvite or ''):
            return None
        if sibling_tids == []:
            return []
        rows = self._pg_query(
            _SIMILARITY_CANDIDATES_SQL,
            (zinvite, sibling_tids is not None, sibling_tids or [], similar_statements.MAX_CANDIDATES),
            'get_similarity_candidates', timeout_ms=_SIMILARITY_QUERY_TIMEOUT_MS,
            log_error_text=False,
        )
        if rows is None:
            return None
        return [
            similar_statements.Candidate(tid, text) for tid, text in rows
            if type(tid) is int and isinstance(text, str)
        ]

    def get_statements(self, zinvite: str) -> tuple[list, list, list] | None:
        """Return (pending, approved, hidden) from Postgres, or None if unavailable.

        mod=0 → pending, mod=1 → approved, mod=-1 → hidden.
        Returns None when db_url is absent so caller can fall back to Particiapi.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(_STATEMENTS_SQL, (zinvite,),
                              'get_statements — falling back to Particiapi')
        if rows is None:
            return None
        pending, approved, hidden = [], [], []
        for r in rows:
            s = {
                'tid':          r[0],
                'txt':          r[1],
                'mod':          r[2],
                'is_seed':      r[3],
                'agree_count':    r[4],
                'disagree_count': r[5],
                'pass_count':     r[6],
                'is_meta':        bool(r[7]),
                # Someone other than the author has responded (seeds carry the author's pass).
                'has_responses':  bool(r[8]),
                'created':        r[9],  # Polis epoch milliseconds
            }
            if r[2] == 1:
                approved.append(s)
            elif r[2] == -1:
                hidden.append(s)
            else:
                pending.append(s)
        return pending, approved, hidden

    def get_featured_candidates(self, zinvite: str,
                                max_statements: int | None = None) -> list[dict] | None:
        """Return candidate statements for featuring, or None if unavailable.

        Each item: {tid, text, is_seed, n_agree, n_disagree, n_pass, n_votes}.
        All approved, non-meta statements in Explore order by default.
        Returns None when db_url is absent or the query fails.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(_FEATURED_CANDIDATES_SQL, (zinvite, max_statements),
                              'get_featured_candidates')
        if rows is None:
            return None
        return [
            {'tid': r[0], 'text': r[1], 'is_seed': r[2],
             'n_agree': r[3], 'n_disagree': r[4], 'n_pass': r[5], 'n_votes': r[6]}
            for r in rows
        ]

    def get_round_opinion_math(self, zinvite: str) -> RoundOpinionMath | None:
        """Return server-internal opinion aggregates for a Polis round."""
        if not self._db_url or not _SAFE_ZINVITE.fullmatch(zinvite or ''):
            return None
        rows = self._pg_query(_ROUND_OPINION_MATH_SQL, (zinvite,), 'get_round_opinion_math')
        return parse_round_opinion_math(*rows[0]) if rows else None

    def get_consultation_counts(self, explore: str, informed: str | None):
        """Approved Explore statements and (scoped subject, responses) per voter."""
        rounds = [explore, informed] if informed else [explore]
        if not self._db_url or any(not _SAFE_ZINVITE.fullmatch(z or '') for z in rounds):
            return None
        rows = self._pg_query(
            _CONSULTATION_COUNTS_SQL, (rounds, explore, PARTICIAPI_ISSUER, len(rounds)),
            'get_consultation_counts', timeout_ms=_OWN_VOTES_TIMEOUT_MS,
        )
        if not rows:
            return None
        return int(rows[0][0]), [(name, int(n)) for _, name, n in rows if n is not None]

    def get_polis_stats(self, zinvite: str) -> dict | None:
        """Return conversation stats from Polis Postgres, or None if unavailable."""
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(_POLIS_STATS_SQL, (zinvite,), 'get_polis_stats')
        if rows is None:
            return None
        row = rows[0] if rows else None
        if not row or len(row) < 6:
            return None
        try:
            return {
                'n_participants': int(row[0]),
                'n_votes':        int(row[1]),
                'avg_votes':      float(row[2]),
                'median_votes':   float(row[3]),
                'n_statements':   int(row[4]),
                'n_seed':         int(row[5]),
            }
        except (ValueError, IndexError):
            return None

    def get_daily_activity(self, zinvite: str) -> dict[str, tuple[int, int]] | None:
        """Daily new respondents and votes cast. A missing round is not an empty one."""
        if not self._db_url or not _SAFE_ZINVITE.fullmatch(zinvite or ''):
            return None
        rows = self._pg_query(_DAILY_ACTIVITY_SQL, (zinvite,), 'get_daily_activity',
                              timeout_ms=2000, log_error_text=False)
        if not rows:
            return None
        if rows == [(None, 0, 0)]:
            return {}
        if any(day is None for day, _, _ in rows):
            return None
        return {day.isoformat(): (people, votes) for day, people, votes in rows}

    def get_valid_vote_count(self, zinvite: str) -> int | None:
        """Return latest valid Polis vote rows for one conversation, without the system account's.

        Uses votes_latest_unique so one participant contributes at most one current
        vote per statement. Returns None if Postgres is unavailable.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(_VALID_VOTE_COUNT_SQL, (zinvite,),
                              'get_valid_vote_count')
        if rows is None:
            return None
        return int(rows[0][0]) if rows else 0

    def get_round_vote_counts(
        self,
        zinvite: str,
        allowed_tids: list[int],
        excluded_pids: list[int] | None = None,
    ) -> dict[int, dict] | None:
        """Return per-statement vote counts for the round identified by zinvite.

        Queries votes_latest_unique (one vote per participant per statement).
        Only counts votes for tids in allowed_tids — caller passes the
        confirmed, non-moderated set so hidden statements are automatically
        excluded from aggregates.

        excluded_pids is an optional list of Polis participant IDs to suppress
        in this round only. Pass None or [] to retain all human responses.

        Returns dict[tid → {n_agree, n_disagree, n_pass, n_voters}], or None
        if the Postgres connection is unavailable.

        Raw Polis vote sign: -1 = agree, +1 = disagree, 0 = pass.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        if not allowed_tids:
            return {}
        pids = list(excluded_pids or [])
        rows = self._pg_query(
            _ROUND_VOTE_COUNTS_SQL,
            (zinvite, allowed_tids, pids),
            'get_round_vote_counts',
        )
        if rows is None:
            return None
        return {
            int(r[0]): {
                'n_agree':    int(r[1]),
                'n_disagree': int(r[2]),
                'n_pass':     int(r[3]),
                'n_voters':   int(r[4]),
            }
            for r in rows
        }

    def get_round_participant_count(
        self,
        zinvite: str,
        excluded_pids: list[int] | None = None,
    ) -> int | None:
        """Return the number of distinct participants who voted in the specified round.

        Excludes any round-local pids in excluded_pids.
        Returns None if Postgres is unavailable.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        pids = list(excluded_pids or [])
        rows = self._pg_query(
            _ROUND_PARTICIPANT_COUNT_SQL,
            (zinvite, pids),
            'get_round_participant_count',
        )
        if rows is None:
            return None
        return int(rows[0][0]) if rows else 0

    def get_matched_round_participant_count(
        self,
        p2_zinvite: str,
        p6_zinvite: str,
        *,
        p2_excluded_pids: list[int] | None = None,
        p6_excluded_pids: list[int] | None = None,
    ) -> int | None:
        """Count shared Polis users who responded in both rounds.

        Each exclusion list contains pids from its own round. Only the count
        leaves Postgres. Return None if either round or Postgres is unavailable.
        """
        if (not self._db_url or p2_zinvite == p6_zinvite
                or not _SAFE_ZINVITE.fullmatch(p2_zinvite or '')
                or not _SAFE_ZINVITE.fullmatch(p6_zinvite or '')):
            return None
        rows = self._pg_query(
            _MATCHED_ROUND_PARTICIPANT_COUNT_SQL,
            (p2_zinvite, p6_zinvite, list(p2_excluded_pids or []), list(p6_excluded_pids or [])),
            'get_matched_round_participant_count',
        )
        return int(rows[0][0]) if rows else None

    def get_phase_returns(
        self, explore: str, informed: str | None, *,
        argument_activity: list[tuple[str, int, int]] | None,
        argument_opened: int | None, informed_opened: int | None,
        explore_exclusions: list[int], informed_exclusions: list[int], minimum: int,
    ) -> dict | None:
        """One aggregate read. No subjects or individual timestamps in the result or logs."""
        if not self._db_url or not _SAFE_ZINVITE.fullmatch(explore or ''):
            return None
        if informed == explore or not _SAFE_ZINVITE.fullmatch(informed or ''):
            informed = None
        if informed is None and argument_activity is None:
            return None
        subjects, tids, times = (map(list, zip(*argument_activity))
                                 if argument_activity else ([], [], []))
        rows = self._pg_query(
            _PHASE_RETURNS_SQL,
            (argument_opened, informed_opened, minimum, informed, explore, explore_exclusions,
             subjects, tids, times, PARTICIAPI_ISSUER, informed_exclusions),
            'get_phase_returns', timeout_ms=2000, log_error_text=False,
        )
        if not rows:
            return None
        base, argued, argument_minutes, voted, informed_minutes = rows[0]
        result = {'explore': base}
        if argument_activity is not None:
            result['argument_mapping'] = (argued, argument_minutes)
        if informed and voted is not None:
            result['informed_voting'] = (voted, informed_minutes)
        return result

    def get_answer_pair_counts(
        self,
        zinvite: str,
        tids: list[int],
        excluded_pids: list[int] | None = None,
    ) -> dict[tuple[int, int], dict[tuple[int, int], int]] | None:
        """Count, for every two of the given statements, each combination of answers.

        Returns {(tid_a, tid_b): {(vote_a, vote_b): participants}} with tid_a < tid_b;
        a participant counts for a pair when they answered both statements. Votes are
        Polis's: -1 (agree), 1 (disagree), 0 (pass). Only these counts leave Postgres.
        Returns None when Postgres is unavailable or the read fails or times out.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        tids = sorted({int(tid) for tid in tids})
        if len(tids) < 2:
            return {}
        rows = self._pg_query(
            _ANSWER_PAIR_COUNTS_SQL,
            (zinvite, tids, list(excluded_pids or [])),
            'get_answer_pair_counts',
            timeout_ms=_ANSWER_TABLES_TIMEOUT_MS,
        )
        if rows is None:
            return None
        counts: dict[tuple[int, int], dict[tuple[int, int], int]] = {}
        for tid_a, tid_b, vote_a, vote_b, people in rows:
            counts.setdefault((int(tid_a), int(tid_b)), {})[(int(vote_a), int(vote_b))] = int(people)
        return counts

    def get_answer_change_counts(
        self,
        p2_zinvite: str,
        p6_zinvite: str,
        tid_pairs: list[tuple[int, int]],
        *,
        p2_excluded_pids: list[int] | None = None,
        p6_excluded_pids: list[int] | None = None,
    ) -> dict[int, dict[tuple[int, int], int]] | None:
        """Count, per statement, each (Explore answer, informed answer) combination.

        ``tid_pairs`` lists (Explore tid, informed tid) of the same statement. Returns
        {informed tid: {(explore vote, informed vote): people}}, counting only people
        who answered the statement in both rounds, matched by their shared Polis uid.
        Votes are Polis's: -1 (agree), 1 (disagree), 0 (pass). Only these counts leave
        Postgres. Returns None when either round or Postgres is unavailable, or the
        read fails or times out.
        """
        if (not self._db_url or p2_zinvite == p6_zinvite
                or not _SAFE_ZINVITE.fullmatch(p2_zinvite or '')
                or not _SAFE_ZINVITE.fullmatch(p6_zinvite or '')):
            return None
        pairs = sorted({(int(p2_tid), int(p6_tid)) for p2_tid, p6_tid in tid_pairs})
        if not pairs:
            return {}
        rows = self._pg_query(
            _ANSWER_CHANGE_COUNTS_SQL,
            (p2_zinvite, p6_zinvite, [pair[0] for pair in pairs], [pair[1] for pair in pairs],
             list(p2_excluded_pids or []), list(p6_excluded_pids or [])),
            'get_answer_change_counts',
            timeout_ms=_ANSWER_TABLES_TIMEOUT_MS,
        )
        if rows is None:
            return None
        counts: dict[int, dict[tuple[int, int], int]] = {}
        for p6_tid, explore_vote, informed_vote, people in rows:
            counts.setdefault(int(p6_tid), {})[(int(explore_vote), int(informed_vote))] = int(people)
        return counts

    def check_identity_continuity(self, pairs: list[tuple[str, str, str]]) -> dict[str, int] | None:
        """Check already provisioned subjects using the same issuer as live reads."""
        if (not self._db_url or not pairs
                or any(not _SAFE_ZINVITE.fullmatch(z or '') or not old or not new or old == new
                       for z, old, new in pairs)):
            return None
        rows = self._pg_query(
            _CONTINUITY_SQL, (*map(list, zip(*pairs)), PARTICIAPI_ISSUER),
            'identity_continuity', timeout_ms=10000, log_error_text=False,
        )
        if not rows:
            return None
        counts = dict(rows)
        allowed = {'ambiguous_round', 'missing_current', 'missing_alias', 'conflicting_identity',
                   'missing_participant', 'ambiguous_binding', 'verified'}
        if (len(rows) != len(counts) or counts.keys() - allowed
                or any(type(n) is not int or n <= 0 for n in counts.values())
                or sum(counts.values()) != len(pairs)):
            return None
        return counts

    def get_own_featured_rounds(
        self, candidates: list[tuple[str, int, str | None, int | None]],
        subjects: dict[str, str],
    ) -> set[str]:
        """Rounds with at least one approved, published selection by this caller."""
        return {z for z, _ in self.get_own_featured_matches(candidates, subjects)}

    def get_own_featured_matches(
        self, candidates: list[tuple[str, int, str | None, int | None]],
        subjects: dict[str, str],
    ) -> set[tuple[str, int]]:
        """Only exact matches, never a round-wide proxy for individual authorship."""
        if not self._db_url or not candidates:
            return set()
        if any(informed is not None and not _SAFE_ZINVITE.fullmatch(informed)
               for _, _, informed, _ in candidates):
            return set()
        params = _own_round_params({z: subjects.get(z) for z, *_ in candidates})
        if not params:
            return set()
        # Four parallel arrays for the published Explore and informed id pairs.
        rows = self._pg_query(
            _OWN_FEATURED_SQL, params + tuple(map(list, zip(*candidates))),
            'get_own_featured_rounds', timeout_ms=_OWN_VOTES_TIMEOUT_MS, log_error_text=False,
        )
        return {(z, tid) for z, tid in rows or ()}

    def get_own_reaction_counts(
        self, subjects_by_zinvite: dict[str, str | None],
    ) -> dict[str, int]:
        """Counts for the signed-in person (#483). An absent round means unknown."""
        params = _own_round_params(subjects_by_zinvite)
        if not self._db_url or not params:
            return {}
        rows = self._pg_query(
            _OWN_REACTIONS_SQL, params, 'get_own_reaction_counts',
            timeout_ms=_OWN_VOTES_TIMEOUT_MS, log_error_text=False,
        )
        return {zinvite: int(count) for zinvite, count in rows or ()}

    def get_statements_remaining_bulk(
        self,
        subjects_by_zinvite: dict[str, str | None],
    ) -> dict[str, int] | None:
        """Return statements remaining to vote on per conversation for one participant.

        subjects_by_zinvite: Polis zinvite (conv.polis_id) -> the participant's
            conversation-scoped Particiapi subject there, or None when there is none
            (no trusted-sub binding); those conversations get no count.

        Returns dict[zinvite -> n_remaining], or None if Postgres is unavailable.
        """
        progress = self.get_statement_progress_bulk(subjects_by_zinvite)
        if progress is None:
            return None
        return {zinvite: row['remaining'] for zinvite, row in progress.items()}

    def get_statement_progress_bulk(
        self,
        subjects_by_zinvite: dict[str, str | None],
    ) -> dict[str, dict] | None:
        """Return statement vote progress per conversation for one participant.

        Same input as get_statements_remaining_bulk. Returns
        dict[zinvite -> {total, voted, remaining}], or None if Postgres is unavailable.
        """
        if not self._db_url or not subjects_by_zinvite:
            return None
        params = _own_round_params(subjects_by_zinvite)
        if not params:
            return {}
        rows = self._pg_query(
            _STATEMENTS_REMAINING_BULK_SQL, params, 'get_statement_progress_bulk',
            log_error_text=False,
        )
        if rows is None:
            return None
        return {
            r[0]: {
                'total': int(r[1]),
                'voted': int(r[2]),
                'remaining': int(r[3]),
            }
            for r in rows
        }

    def get_hidden_statement_ids(self, zinvites: list[str]) -> dict[str, set[int]] | None:
        """Live Explore exclusions for featured cards, in one bounded read (#786).

        The decks need only ids. Avoid reading every text and counting every vote on
        every interaction. Standalone setups without the stats DB cannot moderate
        statements (_require_flags) and keep their local deck. A configured DB that
        stops answering is different: do not show or accept votes on unverified cards.
        """
        if not self._db_url:
            return {}
        if any(not _SAFE_ZINVITE.fullmatch(z or '') for z in zinvites):
            return None
        safe = sorted(set(zinvites))
        if not safe:
            return {}
        rows = self._pg_query(_HIDDEN_STATEMENTS_SQL, (safe,), 'get_hidden_statement_ids',
                              timeout_ms=_OWN_VOTES_TIMEOUT_MS)
        if rows is None:
            return None
        hidden = {}
        for zinvite, tid in rows:
            hidden.setdefault(zinvite, set()).add(int(tid))
        return hidden

    def get_pending_statement_counts(self, zinvites: list[str]) -> dict[str, int] | None:
        """Return {zinvite: statements awaiting moderation} for many conversations at once.

        One query for all of them (Admin home, #538). A requested zinvite with nothing
        pending maps to 0. Returns None when db_url is absent or the query fails, so the
        caller shows no count rather than a wrong one; it never raises.
        """
        if not self._db_url:
            return None
        safe = sorted({z for z in zinvites if _SAFE_ZINVITE.match(z or '')})
        if not safe:
            return {}
        rows = self._pg_query(_PENDING_STATEMENTS_BULK_SQL, (safe,),
                              'get_pending_statement_counts')
        if rows is None:
            return None
        counts = {zinvite: 0 for zinvite in safe}
        counts.update({r[0]: int(r[1]) for r in rows})
        return counts

    def get_statement_progress_for_participants(
        self,
        zinvite: str,
        subjects: list[str | None],
    ) -> dict[str, dict] | None:
        """Return statement vote progress for many participants in one query.

        The batched inverse of get_statement_progress_bulk: one conversation, many
        participant subjects (None entries, i.e. no trusted-sub binding, are skipped and
        get no count). Returns dict[subject -> {total, voted, remaining}], or None if
        Postgres is unavailable ({} when no subject is left). Every requested subject
        appears with total filled and voted = 0 when it has no recorded votes.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        subjects = [subject for subject in subjects if subject]
        if not subjects:
            return {}
        rows = self._pg_query(
            _STATEMENT_PROGRESS_BY_SUBJECT_SQL,
            (zinvite, subjects, PARTICIAPI_ISSUER),
            'get_statement_progress_for_participants',
        )
        if rows is None:
            return None
        return {
            r[0]: {'total': int(r[1]), 'voted': int(r[2]), 'remaining': int(r[3])}
            for r in rows
        }

    def get_voted_statements_for_participants(
        self,
        zinvite: str,
        subjects: list[str | None],
        *,
        timeout_ms: int | None = None,
    ) -> dict[str, set[int]] | None:
        """Return the statement ids (tids) each participant has answered, in one query.

        Same input as get_statement_progress_for_participants. Returns
        dict[subject -> set of tids], or None if Postgres is unavailable ({} when no
        subject is left). Every requested subject appears, with an empty set when it has
        no recorded votes. A caller inside a page load passes ``timeout_ms`` (see
        _pg_query): the read then gives up early and is not retried.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        subjects = [subject for subject in subjects if subject]
        if not subjects:
            return {}
        rows = self._pg_query(
            _VOTED_STATEMENTS_BY_SUBJECT_SQL,
            (zinvite, subjects, PARTICIAPI_ISSUER),
            'get_voted_statements_for_participants',
            timeout_ms=timeout_ms,
        )
        if rows is None:
            return None
        voted: dict[str, set[int]] = {subject: set() for subject in subjects}
        for subject, tid in rows:
            voted[subject].add(int(tid))
        return voted

    def get_personal_votes(
        self,
        zinvite: str,
        polis_pid: int,
    ) -> dict[int, int] | None:
        """Return the participant's own votes in a conversation keyed by tid.

        Returns dict[tid → vote] where vote is -1 (agree), +1 (disagree), or
        0 (pass). Returns None if Postgres is unavailable.
        """
        if not self._db_url or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(
            _PERSONAL_VOTES_SQL,
            (zinvite, polis_pid),
            'get_personal_votes',
        )
        if rows is None:
            return None
        return {int(r[0]): int(r[1]) for r in rows}

    def get_own_explore_pack(
        self, zinvite: str, subject: str | None, *, offset: int, size: int,
    ) -> list[dict] | None:
        """Current answers to the visible statements in one completed pack, never cached."""
        if not self._db_url or not subject or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(
            _OWN_EXPLORE_PACK_SQL, (subject, PARTICIAPI_ISSUER, zinvite, size, offset),
            'get_own_explore_pack', timeout_ms=_OWN_VOTES_TIMEOUT_MS, log_error_text=False,
        )
        if rows is None:
            return None
        return [{'tid': int(tid), 'txt': text, 'is_meta': bool(meta), 'vote': int(vote)}
                for tid, text, meta, vote in rows]

    def get_own_explore_order(self, zinvite: str, subject: str | None) -> list[int] | None:
        """The statements one participant answered, in the order of their first answers."""
        if not self._db_url or not subject or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        rows = self._pg_query(
            _OWN_EXPLORE_ORDER_SQL, (subject, PARTICIAPI_ISSUER, zinvite),
            'get_own_explore_order', timeout_ms=_OWN_VOTES_TIMEOUT_MS, log_error_text=False,
        )
        return None if rows is None else [int(tid) for tid, in rows]

    def get_own_response_count(
        self,
        zinvites: list[str],
        subject: str | None,
    ) -> int | None:
        """How many responses one participant gave over the given rounds, passes included.

        The participant is named by their conversation-scoped Particiapi subject, never by
        a pid; every statement they answered in a round counts once. Returns None when
        there is no subject or round, Postgres is unavailable, or the read fails or times
        out; it never raises. Nothing is stored here, and a failure is logged as the query
        label and the exception class only, as for get_own_votes.
        """
        zinvites = [zinvite for zinvite in zinvites if zinvite]
        if (not self._db_url or not subject or not zinvites
                or not all(_SAFE_ZINVITE.match(zinvite) for zinvite in zinvites)):
            return None
        rows = self._pg_query(
            _OWN_RESPONSE_COUNT_SQL,
            (zinvites, subject, PARTICIAPI_ISSUER),
            'get_own_response_count',
            timeout_ms=_OWN_VOTES_TIMEOUT_MS,
            log_error_text=False,
        )
        if not rows:
            return None
        return int(rows[0][0])

    def get_own_votes(
        self,
        zinvite: str,
        subject: str | None,
        tids: list[int],
    ) -> dict[int, int] | None:
        """Return one participant's own votes on the given statements, keyed by tid.

        The participant is named by their conversation-scoped Particiapi subject, never
        by a pid. Values are Polis's: -1 (agree), 1 (disagree), 0 (pass). A statement
        without a vote has no key. Returns None when there is no subject, Postgres is
        unavailable, or the read fails or times out; it never raises. Nothing is stored
        here. A failure is logged as the query label and the exception class, without
        the error text, because that text can quote the subject.
        """
        if not self._db_url or not subject or not _SAFE_ZINVITE.match(zinvite or ''):
            return None
        tids = sorted({int(tid) for tid in tids})
        if not tids:
            return {}
        rows = self._pg_query(
            _OWN_VOTES_BY_SUBJECT_SQL,
            (zinvite, subject, PARTICIAPI_ISSUER, tids),
            'get_own_votes',
            timeout_ms=_OWN_VOTES_TIMEOUT_MS,
            log_error_text=False,
        )
        if rows is None:
            return None
        return {int(r[0]): int(r[1]) for r in rows}
