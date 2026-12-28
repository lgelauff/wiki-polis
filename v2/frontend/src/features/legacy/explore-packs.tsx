import {useEffect, useRef} from 'react';
import {useMutation} from '@tanstack/react-query';

import {openExplorePack} from '../../api/queries';
import type {components} from '../../api/schema';
import {useMessage} from '../../i18n/messages';
import {choiceLabel} from '../../i18n/server-labels';
import {maintenanceCopy} from '../../maintenance';
import {LegacyVoteBar} from './vote-bar';

type Pack = components['schemas']['ExplorePack'];
type Review = components['schemas']['ExplorePackReview'];
type Context = {slug: string; csrfToken: string};

function PackTable({review, number}: {review: Review; number: number}) {
  const msg = useMessage();
  const caption = useRef<HTMLTableCaptionElement>(null);
  useEffect(() => { caption.current?.focus(); }, []);
  return <table className="explore-pack-table">
    <caption ref={caption} tabIndex={-1}>{msg('conv-pack-number', number)}</caption>
    <thead><tr>
      <th scope="col">{msg('conv-vote-statement-label')}</th>
      <th scope="col">{msg('conv-pack-own')}</th>
      {review.floor !== undefined && <th scope="col">{msg('conv-pack-everyone')}</th>}
    </tr></thead>
    <tbody>
      {review.answers.map(({text, choice, tally}, index) => (
        <tr key={index}>
          <th scope="row" dir="auto">{text}</th>
          <td>{choiceLabel(msg, choice)}</td>
          {review.floor !== undefined && <td>
            {tally ? <LegacyVoteBar tally={tally} floor={review.floor} /> : msg('conv-pack-meta')}
          </td>}
        </tr>
      ))}
      {!review.answers.length && (
        <tr><td colSpan={review.floor === undefined ? 2 : 3}>{msg('conv-pack-empty')}</td></tr>
      )}
    </tbody>
  </table>;
}

/** Don't prefetch personal replies, or record a view before someone opens it. */
function useOpenPack({slug, csrfToken}: Context, compare: boolean) {
  const msg = useMessage();
  const request = useMutation({
    gcTime: 0,
    mutationFn: (number: number) => openExplorePack(slug, number, compare, csrfToken),
  });
  const result = request.isPending ? <p role="status">{msg('common-loading')}</p>
    : request.isError ? <p role="alert">
        {maintenanceCopy(msg, request.error) ?? msg('conv-pack-unavailable')}{' '}
        <button type="button" className="btn-small btn-muted" onClick={() => request.mutate(request.variables)}>
          {msg('conv-review-retry')}
        </button>
      </p>
    : request.isSuccess ? <PackTable review={request.data} number={request.variables} /> : null;
  return {open: request.mutate, reset: request.reset, selected: request.variables, result};
}

export function PackCheckpoint({pack, reviewing, onReview, ...context}: Context & {
  pack: Pack; reviewing: boolean; onReview: (value: boolean) => void;
}) {
  const msg = useMessage();
  const heading = useRef<HTMLHeadingElement>(null);
  const review = useOpenPack(context, false);
  useEffect(() => { if (!reviewing) heading.current?.focus(); }, [reviewing]);
  return <section className="explore-review explore-pack">
    <h3 ref={heading} tabIndex={-1}>{msg('conv-pack-complete', pack.number, pack.size)}</h3>
    {pack.reviewable && <>
      <p className="muted">{msg('conv-pack-later')}</p>
      <button type="button" className="btn-small btn-muted" aria-expanded={reviewing}
        onClick={() => {
          if (reviewing) review.reset();
          else review.open(pack.number);
          onReview(!reviewing);
        }}>
        {msg(reviewing ? 'conv-pack-back' : 'conv-pack-review')}
      </button>
      {reviewing && review.result}
    </>}
  </section>;
}

/** Only offered on Intermediate results, after Explore voting has ended. */
export function PackComparisons({numbers, ...context}: Context & {numbers: number[]}) {
  const msg = useMessage();
  const review = useOpenPack(context, true);
  return <section className="explore-review explore-pack">
    <h3>{msg('conv-pack-compare')}</h3>
    <div className="v2-composer-btns">
      {numbers.map(number => (
        <button type="button" key={number} className="btn-small btn-muted"
          aria-expanded={review.selected === number}
          onClick={() => review.selected === number ? review.reset() : review.open(number)}>{msg('conv-pack-number', number)}</button>
      ))}
    </div>
    {review.result}
  </section>;
}
