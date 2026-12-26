import {useMessage} from '../../i18n/messages';
import {useContentFlag} from './legacy-content-flag';

/** This shortcut is offered after every response, independent of the vote. The
 *  ordinary flag picker also offers it without voting. */
export function UnclearStatementFlag({slug, statementId, csrfToken, disabled}: {
  slug: string;
  statementId: number;
  csrfToken: string;
  disabled: boolean;
}) {
  const msg = useMessage();
  const {mutation, refusal} = useContentFlag(slug, csrfToken);
  return (
    <div className="unclear-statement">
      {!mutation.data && <button className="change-vote-btn" type="button" disabled={disabled || mutation.isPending}
        onClick={() => mutation.mutate({contentType: 'statement', targetId: statementId, category: 'unclear'})}>
        {msg('conv-flag-unclear-action')}
      </button>}
      <span role="status">{mutation.data && msg('conv-flag-thanks')}</span>
      {refusal && <p className="error" role="alert">{refusal}</p>}
    </div>
  );
}
