import {useEffect, useRef, useState, type KeyboardEvent, type MouseEvent} from 'react';
import {useMutation, useQuery, useQueryClient} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import type {components} from '../../api/schema';
import {exploreAnswersQuery, putExploreVote} from '../../api/queries';
import {useMessage, type Message} from '../../i18n/messages';
import {choiceLabel} from '../../i18n/server-labels';
import {maintenanceCopy} from '../../maintenance';
import {accessLostRefusalCopy} from './access-lost';
import {consentRefusalCopy, useClearedByConsent} from './practice-consent';

type Choice = components['schemas']['ExploreVoteRequest']['choice'];

/** The participant opened the results of the pack this answer is in (#505). */
export const isAnswerLocked = (error: unknown) =>
  error instanceof ApiContractError && error.code === 'answer_locked';

export function voteErrorCopy(msg: Message, error: unknown) {
  if (isAnswerLocked(error)) return msg('conv-err-answer-locked');
  return accessLostRefusalCopy(msg, error) ?? consentRefusalCopy(msg, error)
    ?? maintenanceCopy(msg, error) ?? msg('conv-err-submit-vote');
}

export function VoteChoices({disabled, focus, selected, onVote}: {
  disabled: boolean;
  focus: boolean;
  selected?: Choice | null;
  onVote: (choice: Choice, keyboard: boolean) => void;
}) {
  const msg = useMessage();
  // A keyboard activation is a click with `detail === 0` that follows an Enter or Space keydown
  // on the same button. Assistive technology also clicks with `detail === 0`, but without a
  // keydown: it gets the pointer window, not the longer key window (p527-03).
  const keyed = useRef<EventTarget | null>(null);
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    keyed.current = event.key === 'Enter' || event.key === ' ' ? event.currentTarget : null;
  };
  const activate = (choice: Choice) => (event: MouseEvent<HTMLButtonElement>) => {
    const keyboard = event.detail === 0 && keyed.current === event.currentTarget;
    keyed.current = null;
    onVote(choice, keyboard);
  };
  return (
    <div className="vote-choice-row" id={selected === undefined ? 'vote-choice-row' : undefined}>
      {(['agree', 'pass', 'disagree'] as const).map(choice => (
        <button key={choice} type="button" className="vote-choice" data-type={choice === 'pass' ? 'neutral' : choice}
          disabled={disabled} onKeyDown={onKeyDown} onClick={activate(choice)}
          autoFocus={focus && choice === 'agree'} aria-pressed={selected ? selected === choice : undefined}>
          <span className={`vote-dot vote-dot--${choice}`} />{choiceLabel(msg, choice)}
        </button>
      ))}
    </div>
  );
}

/** Changing an earlier answer. The Explore panel holds this, not the list, so a failure is
 *  still reported after the list is closed. */
export function useAnswerChange(slug: string, csrfToken: string) {
  const client = useQueryClient();
  const [editing, setEditing] = useState<number | null>(null);
  const replace = useMutation({
    gcTime: 0,
    mutationFn: ({id, choice}: {id: number; choice: Choice}) => putExploreVote(slug, id, {choice}, csrfToken),
    onSuccess: receipt => {
      client.setQueryData(exploreAnswersQuery(slug).queryKey, rows => rows?.map(row =>
        row.statement.id === receipt.statementId ? {...row, choice: receipt.choice} : row));
      setEditing(null);
    },
    onError: error => {
      if (isAnswerLocked(error)) void client.invalidateQueries({queryKey: exploreAnswersQuery(slug).queryKey});
    },
  });
  useClearedByConsent(replace.error, replace.reset);
  function edit(id: number | null) {
    replace.reset();
    setEditing(id);
  }
  return {replace, editing, edit};
}

type ReviewProps = {
  slug: string;
  change: ReturnType<typeof useAnswerChange>;
  currentId: number | null;
  canChange: boolean;
  busy: boolean;
  paused: boolean;
};

/** Keep the queue and its progress untouched when changing a previous response.
 *  The current card already has its own receipt and change button. */
export function ExploreAnswerReview(props: ReviewProps) {
  const msg = useMessage();
  const [open, setOpen] = useState(props.currentId === null && !props.paused);
  const {error} = props.change.replace;
  return <>
    <details className="explore-review" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>{msg('conv-review-heading')}</summary>
      {open && <AnswerList {...props} />}
    </details>
    {/* The open list shows it next to the answer itself. */}
    {error && !(open && props.canChange) && <p role="alert">{voteErrorCopy(msg, error)}</p>}
  </>;
}

function AnswerList({slug, change: {replace, editing, edit}, currentId, canChange, busy}: ReviewProps) {
  const msg = useMessage();
  const answers = useQuery(exploreAnswersQuery(slug));
  const changeButton = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (replace.isSuccess) changeButton.current?.focus();
  }, [replace.isSuccess]);

  if (answers.isPending) return <p role="status">{msg('common-loading')}</p>;
  if (answers.isError) return (
    <p role="alert">
      {maintenanceCopy(msg, answers.error) ?? msg('conv-unavailable-body')}{' '}
      <button type="button" className="change-vote-btn" onClick={() => void answers.refetch()}>
        {msg('conv-review-retry')}
      </button>
    </p>
  );
  return (
    <ul>
      {answers.data.filter(row => row.statement.id !== currentId).map(({statement, voted, choice, locked}) => {
        const expanded = editing === statement.id;
        const textId = `review-statement-${statement.id}`;
        return (
          <li key={statement.id}>
            <p id={textId} dir="auto">{statement.text}</p>
            <div className="explore-review-response">
              <span aria-live="polite">
                {choice && <span className={`vote-dot vote-dot--${choice}`} />}{' '}
                {choice ? msg('conv-vote-you-voted', choiceLabel(msg, choice))
                  : voted ? msg('conv-p6-already-voted-hint') : msg('conv-review-authored')}
                {locked && <span className="muted"> {msg('conv-review-locked')}</span>}
              </span>
              {canChange && voted && !locked && (
                <button type="button" className="change-vote-btn" aria-expanded={expanded} aria-describedby={textId}
                  disabled={busy || replace.isPending}
                  onClick={event => {
                    changeButton.current = event.currentTarget;
                    edit(expanded ? null : statement.id);
                  }}>
                  {expanded ? msg('common-cancel') : msg('conv-vote-change')}
                </button>
              )}
            </div>
            {expanded && canChange && !locked && (
              <div role="group" aria-labelledby={textId}>
                <VoteChoices disabled={busy || replace.isPending} focus={false} selected={choice}
                  onVote={next => replace.mutate({id: statement.id, choice: next})} />
                {replace.error && <p role="alert">{voteErrorCopy(msg, replace.error)}</p>}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
