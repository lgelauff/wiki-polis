import {useCallback, useState} from 'react';
import {useSuspenseQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {
  adminLifecycleQuery,
  adminParticipantRosterQuery,
  adminSettingsQuery,
} from '../../api/queries';
import {useDateFormat} from '../../i18n/dates';
import {useMessage, type Message} from '../../i18n/messages';
import {AdminShell} from './admin-shell';
import {AdminTime} from './admin-time';
import {PersonAccessControl, PersonWithdrawAccess} from './admin-person-access';
import {AdminComing} from './admin-coming';
import {AdminTabStrip} from './admin-tab-strip';
import {contentTabs} from './admin-content-tabs';
import {ruleCode, ruleText} from './eligibility-policy-field';
import {LegacyToast, type LegacyToastMessage} from '../legacy/legacy-toast';

type Participant = components['schemas']['AdminParticipant'];

/** The person as this page names them: the Wikimedia username for an organizer or a site
 *  admin, the pseudonym for a moderator-only viewer, to whom the roster sends no username
 *  (owner decision, 2026-10-08). */
function personName(participant: Participant): string {
  return participant.username ?? participant.pseudonym;
}

type EligibilityLabel = components['schemas']['AdminParticipantEligibility']['labels'][number];

/** A wiki-based consultation's label for a person (#406 part e), in words. */
function eligibilityLabel(msg: Message, label: EligibilityLabel): string {
  switch (label) {
    case 'invited': return msg('participants-label-invited');
    case 'eligible': return msg('participants-label-eligible');
    case 'no_longer_eligible': return msg('participants-label-no-longer-eligible');
  }
}

export function AdminParticipantsPage({
  conversationId,
  csrfToken,
}: {
  conversationId: number;
  csrfToken: string;
}) {
  const msg = useMessage();
  const {date} = useDateFormat();
  const {data} = useSuspenseQuery(adminParticipantRosterQuery(conversationId));
  const {data: settings} = useSuspenseQuery(adminSettingsQuery(conversationId));
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  const [toast, setToast] = useState<LegacyToastMessage | null>(null);
  const dismissToast = useCallback(() => setToast(null), []);
  /** A count's label, with its phase named once the informed opinion phase has opened. */
  const inPhase = (label: string, phase: 'explore' | 'informed') => (data.informedStarted
    ? msg('participants-th-in-phase', label,
      msg(phase === 'explore' ? 'phase-label-submission' : 'phase-label-informed_voting'))
    : label);

  return (
    <AdminShell
      title={msg('adminconv-doc-title', lifecycle.conversation.title)}
      data={lifecycle}
      gatingType={settings.conversation.gatingType}
      section="content"
      subPage={msg('adminconv-card-participants')}
      toast={<LegacyToast toast={toast} onDismiss={dismissToast} />}
    >
      <div className="admin-page">
        <h1>{msg('admin-shell-content')}</h1>
        <AdminTabStrip label={msg('admin-content-tabs-aria')}
          tabs={contentTabs(conversationId, msg)} current="participants" />

        {(!data.dataAvailability.statementProgress
          || data.dataAvailability.informedProgress === false) && (
          <p className="admin-note">{msg('participants-progress-unavailable')}</p>
        )}

        {data.participants.length ? (
          <ul className="admin-rows">
            {data.participants.map((participant) => {
              const progress = participant.statementProgress;
              const informed = participant.informedProgress ?? null;
              // Only on a wiki-based consultation, and only for an organizer or a site
              // admin: the roster sends a moderator no eligibility at all.
              const eligibility = participant.eligibility;
              return (
                <li className="admin-row" key={participant.participantId}>
                  <div className="admin-row__text">
                    {personName(participant)}
                    {/* Statuses as plain text beside the name, like "Blocked". */}
                    {eligibility?.labels.map((label) => (
                      <span className="admin-row__suffix" key={label} data-eligibility-label={label}>
                        {' · '}{eligibilityLabel(msg, label)}
                      </span>
                    ))}
                    {participant.access.banned && (
                      <span className="admin-row__suffix">
                        {' · '}{msg('participants-banned')}
                        {participant.access.changedAt && <>
                          {` ${msg('participants-banned-since')} `}
                          <AdminTime value={participant.access.changedAt} />
                        </>}
                        {/* The reason, once, beside the name: as on Moderation › People. */}
                        {participant.access.summary && ` · ${participant.access.summary}`}
                      </span>
                    )}
                  </div>
                  {/* Today's columns, as facts about the person: progress and the argument
                      counts are what the roster returns, in the words the page already used. */}
                  <dl className="admin-row__facts">
                    {/* Once the informed opinion phase has opened, each count says its phase
                        (#690): Explore's stays, the informed one comes beside it. */}
                    <div>
                      <dt>{inPhase(msg('participants-th-voted'), 'explore')}</dt>
                      <dd>{progress ? `${progress.voted} / ${progress.total}` : '—'}</dd>
                    </div>
                    <div>
                      <dt>{inPhase(msg('participants-th-remaining'), 'explore')}</dt>
                      <dd>{progress ? progress.remaining : '—'}</dd>
                    </div>
                    {data.informedStarted && <>
                      <div data-phase="informed">
                        <dt>{inPhase(msg('participants-th-voted'), 'informed')}</dt>
                        <dd>{informed ? `${informed.voted} / ${informed.total}` : '—'}</dd>
                      </div>
                      <div data-phase="informed">
                        <dt>{inPhase(msg('participants-th-remaining'), 'informed')}</dt>
                        <dd>{informed ? informed.remaining : '—'}</dd>
                      </div>
                    </>}
                    <div>
                      <dt>{msg('participants-th-args-submitted')}</dt>
                      <dd>{participant.arguments.submitted}</dd>
                    </div>
                    <div>
                      <dt>{msg('participants-th-args-voted')}</dt>
                      <dd>{participant.arguments.prioritized}</dd>
                    </div>
                    <div>
                      <dt>{msg('participants-th-last-engagement')}</dt>
                      <dd>{participant.lastEngagementAt
                        ? <AdminTime value={participant.lastEngagementAt} moment />
                        : msg('participants-no-actions')}</dd>
                    </div>
                    {/* What explains the label: the policy's rules the stored check found
                        not met, and the day of that check. Never what was observed. */}
                    {eligibility?.rulesNotMet && eligibility.rulesNotMet.length > 0 && (
                      <div data-eligibility="rules-not-met">
                        <dt>{msg('participants-th-rules-not-met')}</dt>
                        <dd>
                          <ul>
                            {eligibility.rulesNotMet.map((rule, index) => (
                              <li key={index}>{ruleText(msg, rule) ?? <code>{ruleCode(rule)}</code>}</li>
                            ))}
                          </ul>
                        </dd>
                      </div>
                    )}
                    {eligibility?.checkedOn && (
                      <div data-eligibility="last-check">
                        <dt>{msg('participants-th-last-check')}</dt>
                        {/* A day, not a moment: the roster sends no time of day, and there
                            is none on hover either (so not AdminTime). */}
                        <dd><time dateTime={eligibility.checkedOn}>{date(eligibility.checkedOn)}</time></dd>
                      </div>
                    )}
                  </dl>
                  <div className="admin-row__actions">
                    <PersonAccessControl
                      conversationId={conversationId}
                      participant={participant}
                      name={personName(participant)}
                      csrfToken={csrfToken}
                      onFeedback={setToast}
                    />
                    {/* By pseudonym, never by username: a code account has none, and
                        this action must name the person only as they take part. */}
                    <PersonWithdrawAccess
                      conversationId={conversationId}
                      participant={participant}
                      name={participant.pseudonym}
                      csrfToken={csrfToken}
                      onFeedback={setToast}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="admin-empty">{msg('participants-empty')}</p>
        )}

        {/* The spec splits this page into a moderator's columns and an organizer's and adds
            the batch label and the joined day. The roster carries none of those fields yet. */}
        <AdminComing what="the moderator and organizer roles per person, their batch, and the day they joined" issue={664} />
      </div>
    </AdminShell>
  );
}
