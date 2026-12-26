"""Portable setup for a fresh consultation (#211, #212). No participant fields."""

import json

from services.consultation_setup import valid_setup
from services.admin_catalog import DuplicateSeedStatementsUnavailable, duplicate_statements
from services.text_rules import clean_text, fits

# Bound the synchronous work of one import, independent of the CSV paste UI.
MAX_SEEDS = 200


class IncompatibleConfiguration(ValueError):
    """The current setup cannot be loaded by this version. Never silently truncate it."""


def valid_round(value):
    if (not isinstance(value, dict)
            or set(value) != {'version', 'recommendationTier', 'seedStatements', 'shortTitle'}
            or type(value['version']) is not int or value['version'] != 1
            or value['recommendationTier'] not in ('simple', 'medium', 'complex')
            or not isinstance(value['shortTitle'], str) or len(value['shortTitle']) > 40
            or not isinstance(value['seedStatements'], list)
            or len(value['seedStatements']) > MAX_SEEDS):
        return False
    seen = set()
    for item in value['seedStatements']:
        if (not isinstance(item, dict) or set(item) != {'text', 'meta'}
                or not isinstance(item['meta'], bool) or not isinstance(item['text'], str)):
            return False
        text = clean_text(item['text'])
        if not text or not fits(text) or text.casefold() in seen:
            return False
        seen.add(text.casefold())
    return True


def portable_configuration(conversation, *, tier, buckets, copied_tids):
    """Allowlist the configuration. A prior duplicate can make participant text look
    like a seed. Exclude all such copies, failing closed if any provenance lacks a tid.
    """
    seeds = duplicate_statements(buckets, 'seeds')
    if seeds is None or None in copied_tids:
        raise DuplicateSeedStatementsUnavailable()
    config = {
        'title': conversation.title,
        'slug': conversation.slug,
        'homeLanguage': conversation.language,
        'homeWiki': conversation.reminder_wiki,
        'phaseRoute': conversation.phase_route,
        'introMarkdown': conversation.intro_text or '',
        'outroMarkdown': conversation.outro_text or '',
        'argumentTarget': (conversation.recommended_quantities or {}).get('argument_target'),
        'round': {
            'version': 1,
            'shortTitle': conversation.short_title or '',
            'recommendationTier': tier,
            'seedStatements': [{'text': seed.text, 'meta': seed.meta} for seed in seeds
                               if seed.source_tid not in copied_tids],
        },
    }

    if (not valid_setup(config) or not valid_round(config['round'])
            or len(json.dumps(config, ensure_ascii=False, indent=2).encode()) > 2 * 1024 * 1024):
        raise IncompatibleConfiguration()
    return config


def import_seeds(target, seeds, *, add_seeds_each, upstream_errors, audit):
    """Only for a newly created managed conversation. Never retry a partial write."""
    copied = 0
    try:
        if seeds:
            outcomes = add_seeds_each(
                target.polis_id, [clean_text(item['text']) for item in seeds],
                metas=[item['meta'] for item in seeds],
            )
            for created, _tid, _error, approved in outcomes:
                if created and approved:
                    copied += 1
    except upstream_errors:
        # The receipt covers all remaining rows. Error messages can contain seed text.
        pass
    receipt = {'copied': copied, 'failed': len(seeds) - copied}
    audit('conversation.import', conv_id=target.id, **receipt)
    return receipt
