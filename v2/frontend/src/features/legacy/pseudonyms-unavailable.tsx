import {Component, type ReactNode} from 'react';
import {useQueryErrorResetBoundary} from '@tanstack/react-query';

import {ApiContractError} from '../../api/client';
import {useMessage} from '../../i18n/messages';
import {LegacyShell} from './legacy-shell';

/** The join page could not be built because the server found no five free pseudonyms (#560):
 *  503 with code `pseudonyms_unavailable`. */
function isPseudonymsUnavailable(error: unknown): boolean {
  return error instanceof ApiContractError && error.code === 'pseudonyms_unavailable';
}

function PseudonymsUnavailablePage({onRetry}: {onRetry: () => void}) {
  const msg = useMessage();
  return (
    <LegacyShell>
      <div className="container" style={{maxWidth: 700, paddingTop: '3rem'}}>
        <h1 style={{fontSize: 24, fontWeight: 600, color: 'var(--ink)', margin: '0 0 .75rem'}}>{msg('errorpage-500-title')}</h1>
        <p id="pseudonyms-unavailable" role="alert" style={{color: 'var(--body)', fontSize: 15, lineHeight: 1.6, margin: '0 0 1.5rem'}}>{msg('accept-js-error')}</p>
        <p style={{margin: 0}}>
          <button type="button" className="btn-primary" onClick={onRetry}>{msg('forbidden-elig-try-again')}</button>
        </p>
      </div>
    </LegacyShell>
  );
}

class PseudonymsUnavailableCatch extends Component<
  {children: ReactNode; onReset: () => void},
  {error: unknown | null}
> {
  state: {error: unknown | null} = {error: null};

  /** Shows the join page again, and lets its failed read fetch anew instead of rethrowing. */
  reset = () => {
    this.props.onReset();
    this.setState({error: null});
  };

  static getDerivedStateFromError(error: unknown) {
    return {error};
  }

  render() {
    const {error} = this.state;
    if (isPseudonymsUnavailable(error)) return <PseudonymsUnavailablePage onRetry={this.reset} />;
    // Any other failure is not this boundary's: it goes on as it did without it.
    if (error) throw error;
    return this.props.children;
  }
}

/** Around the join route's entry read: when that read fails for want of free pseudonyms, the
 *  person gets the page's own "could not generate" message and a Try again, in place of the
 *  join form. */
export function PseudonymsUnavailableBoundary({children}: {children: ReactNode}) {
  const {reset} = useQueryErrorResetBoundary();
  return <PseudonymsUnavailableCatch onReset={reset}>{children}</PseudonymsUnavailableCatch>;
}
