import {Component, type ReactNode} from 'react';

import {ApiContractError} from '../../api/client';
import {InternalLink} from '../../internal-link';
import {LegacyShell} from '../legacy/legacy-shell';
import {LoginPrompt} from '../legacy/login-prompt';
import {useMessage} from '../../i18n/messages';

/** Signed in, but not a participant: the server refuses the results (403). Say so in the
 *  page instead of leaving it blank, and point to the join page. */
function ResultsJoinRequired({slug}: {slug: string}) {
  const msg = useMessage();
  return <LegacyShell>
    <div className="container" style={{maxWidth: 700}}>
      <p className="muted" role="status">{msg('results-join-required')}</p>
      <p><InternalLink className="btn-primary" href={`/accept/${encodeURIComponent(slug)}`}>{msg('home-action-join')}</InternalLink></p>
    </div>
  </LegacyShell>;
}

/** The results are not open yet (409). Say so instead of leaving the page blank. */
function ResultsNotOpen({intermediate}: {intermediate: boolean}) {
  const msg = useMessage();
  return <LegacyShell>
    <div className="container" style={{maxWidth: 700}}>
      <p className="muted" role="status">{intermediate ? msg('conv-results-unavailable') : msg('results-not-open')}</p>
    </div>
  </LegacyShell>;
}

/** Wraps a page whose data the server guards like the results (the report, the moderation
 *  log): a refusal becomes a message in the page instead of a blank one. */
export class ResultsAccessBoundary extends Component<
  {slug: string; children: ReactNode; conflict?: 'join' | 'intermediate'},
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
      return <ResultsJoinRequired slug={this.props.slug} />;
    }
    if (this.state.error instanceof ApiContractError && this.state.error.code === 'conflict') {
      return this.props.conflict === 'join'
        ? <ResultsJoinRequired slug={this.props.slug} />
        : <ResultsNotOpen intermediate={this.props.conflict === 'intermediate'} />;
    }
    if (this.state.error) throw this.state.error;
    return this.props.children;
  }
}
