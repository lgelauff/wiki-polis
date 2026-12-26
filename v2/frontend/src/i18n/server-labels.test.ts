import {describe, expect, test} from 'vitest';

import type {Message} from './messages';
import {ApiContractError} from '../api/client';
import {accessKindLabel, accessPolicyLabel, joinErrorCopy, moderationAction, outputLabel, outputPending, outputTooltip, phaseLabel, refusedFields, roleLabel, routeLabel, statementErrorCopy, tabLabel, workspaceErrorCopy} from './server-labels';
import {maintenanceCopy} from '../maintenance';

/** A catalogue whose values are deliberately UNLIKE the server's English. Every assertion
 *  below distinguishes "read the catalogue" from "echoed the server label" -- which the
 *  integration fixtures cannot do, because there the two sources are byte-identical. */
const CATALOGUE: Record<string, string> = {
  'conv-tab-vote': 'CATALOGUE vote tab',
  'conv-consent-needed': 'CATALOGUE consent needed',
  'phase-label-submission': 'CATALOGUE explore',
  'phase-label-closed': 'CATALOGUE closed',
  'phase-label-cleanup': 'CATALOGUE cleanup',
  'phase-route-default_7': 'CATALOGUE default route',
  'output-report-label': 'CATALOGUE report',
  'output-report-tooltip': 'CATALOGUE report tooltip',
  'output-report-pending': 'CATALOGUE report pending',
  'admin-common-policy-open': 'CATALOGUE anyone with an account',
  'admin-common-policy-invited': 'CATALOGUE only people given access',
  'admin-access-admission-invited': 'CATALOGUE invitation list',
  'admin-access-admission-voucher': 'CATALOGUE access codes',
  'admin-access-admission-wiki': 'CATALOGUE wiki activity',
  'admin-shell-role-site-admin': 'CATALOGUE site admin',
  'admin-shell-role-organizer': 'CATALOGUE organizer',
  'admin-access-policy-refused-unlisted': 'CATALOGUE choose from the list',
  'admin-access-policy-unavailable': 'CATALOGUE list cannot be loaded',
  'admin-access-policy-not-configured': 'CATALOGUE list not configured',
  'read-only-error': 'CATALOGUE read only',
  'maintenance-error': 'CATALOGUE maintenance',
  'errorpage-503-message': 'CATALOGUE maintenance page',
  'modlog-action-banned': 'CATALOGUE banned',
  'modlog-action-other': 'CATALOGUE other action',
};

/** Stands in for banana: returns the key itself for a message it does not hold, which is
 *  the behaviour the fallback in `resolve()` has to detect. */
const msg: Message = (key, ...params) =>
  CATALOGUE[key] ?? (params.length ? `${key}(${params.join(',')})` : key);

describe('server identifier -> message', () => {
  test('the catalogue wins over the server label', () => {
    expect(tabLabel(msg, 'vote', 'Vote')).toBe('CATALOGUE vote tab');
    expect(phaseLabel(msg, 'submission', 'Explore')).toBe('CATALOGUE explore');
    expect(routeLabel(msg, 'default_7', 'Default 7-step path')).toBe('CATALOGUE default route');
  });

  test('an identifier the table does not know falls back to the server label', () => {
    expect(phaseLabel(msg, 'some_new_phase', 'Some New Phase')).toBe('Some New Phase');
    expect(tabLabel(msg, 'brand-new-tab', 'Brand New Tab')).toBe('Brand New Tab');
  });

  test('a key the catalogue does not hold falls back to the server label', () => {
    // 'informed_voting' is in the table; its message is absent from CATALOGUE above, so a
    // naive implementation returns the bare key and renders 'phase-label-informed_voting'
    // to the user -- as a tab's accessible name, in the tab-bar case.
    expect(phaseLabel(msg, 'informed_voting', 'Informed vote')).toBe('Informed vote');
    expect(tabLabel(msg, 'results', 'Intermediate results')).toBe('Intermediate results');
  });

  test('a missing key with no server label degrades to the identifier, never to a key', () => {
    expect(phaseLabel(msg, 'informed_voting')).toBe('informed_voting');
    expect(phaseLabel(msg, 'informed_voting', null)).toBe('informed_voting');
  });

  test('no identifier and no label render nothing rather than "undefined"', () => {
    expect(phaseLabel(msg, null, null)).toBe('');
    expect(phaseLabel(msg, undefined)).toBe('');
  });

  test('the cleanup window and the cleanup phase share one message', () => {
    expect(phaseLabel(msg, 'cleanup_window', 'Cleanup')).toBe('CATALOGUE cleanup');
    expect(phaseLabel(msg, 'cleanup', 'Cleanup')).toBe('CATALOGUE cleanup');
  });

  test('the terminal phase uses a phase-name key, not the admin status key', () => {
    expect(phaseLabel(msg, 'closed', 'Closed')).toBe('CATALOGUE closed');
  });

  test('an identifier colliding with Object.prototype does not reach msg()', () => {
    // A bare `table[id]` lookup would hand Object.prototype.constructor to msg().
    expect(phaseLabel(msg, 'constructor', 'Fallback')).toBe('Fallback');
    expect(tabLabel(msg, 'toString', 'Fallback')).toBe('Fallback');
    expect(routeLabel(msg, 'hasOwnProperty')).toBe('hasOwnProperty');
  });

  test('qqx stays visible: a parenthesised key is a real translation, not a miss', () => {
    // ?uselang=qqx renders '(conv-tab-vote)'. That differs from the key, so it must win --
    // this is why resolve() compares against the key rather than testing for emptiness.
    const qqx: Message = (key) => `(${key})`;
    expect(tabLabel(qqx, 'vote', 'Vote')).toBe('(conv-tab-vote)');
  });

  test('an output reads its label, tooltip and pending note from three separate tables', () => {
    // One table per field, so that a mix-up (the tooltip rendered as the label) shows here.
    expect(outputLabel(msg, 'report', 'Report')).toBe('CATALOGUE report');
    expect(outputTooltip(msg, 'report', 'After closing')).toBe('CATALOGUE report tooltip');
    expect(outputPending(msg, 'report', 'Published after cleanup')).toBe('CATALOGUE report pending');
    expect(outputLabel(msg, 'dataset', 'Dataset')).toBe('Dataset');
  });

  test('the role word is the console one, not the server one', () => {
    // The server sends "Global admin" as both identifier and label; the console never says
    // that on screen, so the table -- and not the server string -- decides what is shown.
    expect(roleLabel(msg, 'Global admin')).toBe('CATALOGUE site admin');
    expect(roleLabel(msg, 'Organizer')).toBe('CATALOGUE organizer');
    // 'Moderator' is in the table; its message is absent from CATALOGUE above, so a naive
    // implementation would render the bare key 'admin-shell-role-moderator'.
    expect(roleLabel(msg, 'Moderator')).toBe('Moderator');
  });

  test('a role the table does not know keeps the server string rather than showing a key', () => {
    // Same shape as moderationAction/roleLabel elsewhere: the server sends one string, so
    // it is both the identifier to look up and the fallback when the table misses.
    expect(roleLabel(msg, 'Some New Role')).toBe('Some New Role');
    expect(roleLabel(msg, null)).toBe('');
    // A prototype key must not reach msg() as a non-string.
    expect(roleLabel(msg, 'constructor')).toBe('constructor');
  });

  test('an access-policy value is read from the catalogue, never printed raw', () => {
    // The admin DTOs send no display label beside accessPolicy, so the identifier is the
    // only fallback -- which is exactly the raw word this table exists to keep off screen.
    expect(accessPolicyLabel(msg, 'public')).toBe('CATALOGUE anyone with an account');
    expect(accessPolicyLabel(msg, 'invite_only')).toBe('CATALOGUE only people given access');
    // 'demo' is in the table; its message is absent from CATALOGUE, so a naive
    // implementation would render the bare key 'admin-common-policy-practice'.
    expect(accessPolicyLabel(msg, 'demo')).toBe('demo');
    expect(accessPolicyLabel(msg, null)).toBe('');
  });

  test('a gated consultation is named by its kind of restriction, not by the access policy', () => {
    // accessPolicy is 'invite_only' for all three kinds; the gating type tells them apart.
    expect(accessKindLabel(msg, 'invite_only', 'invite_only')).toBe('CATALOGUE invitation list');
    expect(accessKindLabel(msg, 'invite_only', 'voucher')).toBe('CATALOGUE access codes');
    expect(accessKindLabel(msg, 'invite_only', 'wiki_based')).toBe('CATALOGUE wiki activity');
    // No gating type -- open, or a migrated row gated with no type yet -- keeps the
    // access-policy words; so does a kind this table does not know, and a prototype key.
    expect(accessKindLabel(msg, 'public', null)).toBe('CATALOGUE anyone with an account');
    expect(accessKindLabel(msg, 'invite_only', null)).toBe('CATALOGUE only people given access');
    expect(accessKindLabel(msg, 'invite_only', 'some_new_kind')).toBe('CATALOGUE only people given access');
    expect(accessKindLabel(msg, 'invite_only', 'constructor')).toBe('CATALOGUE only people given access');
    // A practice item is never gated: a gating type sent with it is not shown.
    expect(accessKindLabel(msg, 'demo', 'voucher')).toBe('demo');
  });

  test('a moderation-log action the page does not know gets a generic label, not its API token', () => {
    // The public log is read by anyone; a token such as 'StatementsMerged' is not a word.
    expect(moderationAction(msg, 'Banned')).toBe('CATALOGUE banned');
    expect(moderationAction(msg, 'SomeNewAction')).toBe('CATALOGUE other action');
    expect(moderationAction(msg, 'constructor')).toBe('CATALOGUE other action');
    // Only a catalogue that failed to load falls back to the token itself.
    expect(moderationAction((key) => key, 'SomeNewAction')).toBe('SomeNewAction');
  });
});

describe('a refused field, by its code (#454)', () => {
  const refusal = (details: unknown) => new ApiContractError('Check the highlighted settings.', 'validation_failed', details);

  test('each eligibility policy code is said from the catalogue, not in the server\'s English', () => {
    for (const [code, text] of [
      ['eligibility_policy_unlisted', 'CATALOGUE choose from the list'],
      ['eligibility_policies_unavailable', 'CATALOGUE list cannot be loaded'],
      ['eligibility_policies_not_configured', 'CATALOGUE list not configured'],
    ] as const) {
      expect(refusedFields(msg, refusal({
        fields: {eligibilityEventId: ['SERVER english'], title: ['SERVER title']},
        codes: {eligibilityEventId: code},
      }))).toEqual({eligibilityEventId: [text], title: ['SERVER title']});
    }
  });

  test('a code the console does not know, or none, keeps the server\'s text', () => {
    expect(refusedFields(msg, refusal({fields: {eligibilityEventId: ['SERVER english']},
      codes: {eligibilityEventId: 'something_new'}}))).toEqual({eligibilityEventId: ['SERVER english']});
    expect(refusedFields(msg, refusal({fields: {title: ['SERVER title']}}))).toEqual({title: ['SERVER title']});
  });

  test('anything but a validation refusal has no field messages', () => {
    expect(refusedFields(msg, new ApiContractError('x', 'slug_conflict', {codes: {slug: 'eligibility_policy_unlisted'}}))).toEqual({});
    expect(refusedFields(msg, new Error('network'))).toEqual({});
  });
});

test('read-only refusals use the catalogue across participant screens (#709)', () => {
  const refused = new ApiContractError('server English', 'read_only');
  for (const copy of [statementErrorCopy, joinErrorCopy, workspaceErrorCopy, maintenanceCopy]) {
    expect(copy(msg, refused)).toBe('CATALOGUE read only');
  }
});

describe('maintenance mode (#619)', () => {
  const refused = new ApiContractError('server English', 'maintenance');

  test('a refused write shows the maintenance notice, not the screen\'s own failure', () => {
    expect(statementErrorCopy(msg, refused)).toBe('CATALOGUE maintenance');
    expect(joinErrorCopy(msg, refused)).toBe('CATALOGUE maintenance');
    expect(workspaceErrorCopy(msg, refused)).toBe('CATALOGUE maintenance page');
    expect(maintenanceCopy(msg, refused)).toBe('CATALOGUE maintenance');
  });

  test('a statement refused for the missing consent tick says to tick it, not to try again', () => {
    expect(statementErrorCopy(msg, new ApiContractError('server English', 'consent_required')))
      .toBe('CATALOGUE consent needed');
  });

  test('any other error leaves the screen\'s own copy in place', () => {
    expect(maintenanceCopy(msg, new ApiContractError('x', 'conflict'))).toBeNull();
    expect(maintenanceCopy(msg, new Error('network'))).toBeNull();
  });
});
