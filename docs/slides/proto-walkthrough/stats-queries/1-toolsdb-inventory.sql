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
