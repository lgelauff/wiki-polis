import {useEffect, useId, useRef, useState} from 'react';
import {useMutation, useQueryClient} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import {
  adminFeaturedWorkspaceQuery, adminFlagQueueQuery, adminStatementWorkspaceQuery,
  argumentMappingQuery, exploreStateQuery, informedVotingQuery, intermediateResultsQuery,
  moderationLogQuery, putAdminFeaturedText, putAdminStatementText, resultsReportQuery,
} from '../../api/queries';
import {useMessage} from '../../i18n/messages';
import {cleanText, countCharacters, MAX_CHARACTERS} from '../../text-rules';
import {displayStatementNumber} from '../../statement-number';

type Target = {
  conversationId: number;
  statementId: number;
  featuredId?: number;
  initialText: string;
  csrfToken: string;
};

/** One editor for both Statements and the shortcut on a featured selection (#757). */
function CorrectText({statementId, featuredId, initialText, conversationId, csrfToken, onDone, onClosed, onCancel}: Target & {
  onDone: () => void;
  onClosed: () => void;
  onCancel: () => void;
}) {
  const msg = useMessage();
  const ids = useId();
  const [text, setText] = useState(initialText);
  const cleaned = cleanText(text);
  const characters = countCharacters(cleaned);
  const overLimit = Math.max(0, characters - MAX_CHARACTERS);
  const save = useMutation({
    mutationFn: () => featuredId === undefined
      ? putAdminStatementText(conversationId, statementId, {text: cleaned}, csrfToken)
      : putAdminFeaturedText(conversationId, featuredId, {text: cleaned}, csrfToken),
    onSuccess: onDone,
    onError: (failure) => {
      if (failure instanceof ApiContractError && failure.code === 'correction_closed') onClosed();
    },
  });
  const code = save.error instanceof ApiContractError ? save.error.code : null;
  const error = save.error
    ? (code === 'correction_closed' ? msg('featured-correct-closed')
      : code === 'duplicate_statement' ? msg('featured-correct-duplicate')
      : msg('adminconv-command-failed'))
    : null;
  const describedBy = [`${ids}-hint`, `${ids}-count`, error ? `${ids}-error` : null]
    .filter(Boolean).join(' ');
  return (
    <div className="admin-row__edit">
      <label htmlFor={`${ids}-text`}>{msg('featured-correct-label', displayStatementNumber(statementId))}</label>
      <textarea id={`${ids}-text`} rows={3} value={text} autoFocus
        aria-describedby={describedBy} aria-invalid={overLimit > 0 || !cleaned || undefined}
        onChange={(event) => setText(event.target.value)} />
      <p className="settings-hint" id={`${ids}-hint`}>{msg('featured-correct-hint')}</p>
      <p className="settings-hint" id={`${ids}-count`}>
        {overLimit > 0 ? msg('conv-composer-over-limit', overLimit) : msg('conv-composer-charcount', characters)}
      </p>
      {error && <p className="field-error" id={`${ids}-error`} role="alert">{error}</p>}
      <div className="admin-row__actions">
        <button type="button" className="admin-button admin-button--primary"
          disabled={save.isPending || !cleaned || overLimit > 0}
          onClick={() => save.mutate()}>{save.isPending ? msg('admin-saving') : msg('admin-save')}</button>
        <button type="button" className="btn-muted" onClick={onCancel}>{msg('common-cancel')}</button>
      </div>
    </div>
  );
}

/** The button sits among the row controls and its editor takes the full width. */
export function useStatementCorrection({slug, canCorrect, ...target}: Target & {
  slug: string;
  canCorrect: boolean;
}) {
  const msg = useMessage();
  const client = useQueryClient();
  const {conversationId, statementId} = target;
  const [correcting, setCorrecting] = useState(false);
  // Save and Cancel close the form; focus goes back to the button that opened it.
  const correctButton = useRef<HTMLButtonElement>(null);
  const [returnFocus, setReturnFocus] = useState(false);
  useEffect(() => {
    if (returnFocus && !correcting) {
      correctButton.current?.focus();
      setReturnFocus(false);
    }
  }, [returnFocus, correcting]);
  const closeCorrecting = () => { setCorrecting(false); setReturnFocus(true); };
  function refresh() {
    // Drop inactive copies too, so another tab of this consultation opens on the new text.
    const keys = [
      adminStatementWorkspaceQuery(conversationId), adminFeaturedWorkspaceQuery(conversationId),
      adminFlagQueueQuery(conversationId), moderationLogQuery(slug), exploreStateQuery(slug),
      informedVotingQuery(slug), argumentMappingQuery(slug), intermediateResultsQuery(slug),
      resultsReportQuery(slug), {queryKey: ['admin-report-preview', conversationId]},
    ];
    for (const {queryKey} of keys) {
      client.removeQueries({queryKey, type: 'inactive'});
      void client.invalidateQueries({queryKey, type: 'active'});
    }
  }

  return {
    button: canCorrect && !correcting && (
      <button type="button" className="admin-row__text-button" ref={correctButton}
        onClick={() => setCorrecting(true)}
        aria-label={`${msg('featured-correct-button')} — #${displayStatementNumber(statementId)}`}>
        {msg('featured-correct-button')}
      </button>
    ),
    editor: correcting && (
      <CorrectText {...target} onDone={() => { closeCorrecting(); refresh(); }}
        onClosed={refresh} onCancel={closeCorrecting} />
    ),
  };
}
