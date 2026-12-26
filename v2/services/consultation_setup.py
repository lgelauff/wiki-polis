"""Portable, non-personal round setup shared by creation and Settings."""

import re

from services import reminder_wikis

SETUP_FIELDS = frozenset({'homeWiki', 'homeLanguage', 'argumentTarget'})
LANGUAGE_TAG = re.compile(r'[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*')


def wiki_options():
    return [{'id': key, 'approved': reminder_wikis.is_approved(key)}
            for key in reminder_wikis.known_wikis()]


def valid_setup(body):
    """Missing fields preserve older clients. Never accept a caller's approval status."""
    if 'homeWiki' in body:
        wiki = body['homeWiki']
        if not isinstance(wiki, str) or not reminder_wikis.is_known_wiki(wiki):
            return False
    if 'homeLanguage' in body:
        tag = body['homeLanguage']
        if not isinstance(tag, str) or len(tag) > 10 or not LANGUAGE_TAG.fullmatch(tag):
            return False
    target = body.get('argumentTarget')
    return target is None or (type(target) is int and 1 <= target <= 1000)


def quantities(tier, current, edits):
    # #211 sets a solicitation goal. It never changes voting budgets or phase gates.
    target = edits.get('argumentTarget', (current or {}).get('argument_target'))
    return {'tier': tier, **({'argument_target': target} if target is not None else {})}


def setup_changes(body):
    fields = {}
    if 'homeLanguage' in body:
        fields['language'] = body['homeLanguage'].lower()
    if 'homeWiki' in body:
        fields['reminder_wiki'] = body['homeWiki']
    return fields
