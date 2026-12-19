import {Component, type ReactNode} from 'react';
import {useSuspenseQuery} from '@tanstack/react-query';
import {useParams} from 'react-router-dom';

import {ApiContractError} from '../../api/client';
import {resultsReportQuery} from '../../api/queries';
import {ConversationWorkspacePage} from '../legacy/conversation-workspace-page';
import {LegacyShell} from '../legacy/legacy-shell';
import {LoginPrompt} from '../legacy/login-prompt';
import {FinalReportLegacyPage} from '../legacy/final-report-page';
import {useMessage} from '../../i18n/messages';

/** Signed in, but not a participant: the server refuses the results (403). Say so in the
 *  page instead of leaving it blank. */
function ResultsJoinRequired() {
  const msg = useMessage();
  return <LegacyShell><p role="status">{msg('results-join-required')}</p></LegacyShell>;
}

/** The results are not open yet (409). Say so instead of leaving the page blank. */
function ResultsNotOpen() {
  const msg = useMessage();
  return <LegacyShell><p role="status">{msg('results-not-open')}</p></LegacyShell>;
}

export class ResultsAccessBoundary extends Component<
  {children: ReactNode},
  {error: unknown | null}
> {
  state: {error: unknown | null} = {error: null};

  static getDerivedStateFromError(error: unknown) {
    return {error};
  }

  render() {
    if (this.state.error instanceof ApiContractError && this.state.error.code === 'unauthorized') {
      return <LoginPrompt />;
    }
    if (this.state.error instanceof ApiContractError && this.state.error.code === 'forbidden') {
      return <ResultsJoinRequired />;
    }
    if (this.state.error instanceof ApiContractError && this.state.error.code === 'conflict') {
      return <ResultsNotOpen />;
    }
    if (this.state.error) throw this.state.error;
    return this.props.children;
  }
}

export function ResultsPage({slug}: {slug: string}) {
  const {data} = useSuspenseQuery(resultsReportQuery(slug));
  return data.publication === 'preliminary'
    ? <ConversationWorkspacePage initialTab="p6-results" />
    : <FinalReportLegacyPage report={data} />;
}

export function ResultsRoute() {
  const {slug = ''} = useParams();
  return <ResultsAccessBoundary>
    <ResultsPage slug={slug} />
  </ResultsAccessBoundary>;
}
