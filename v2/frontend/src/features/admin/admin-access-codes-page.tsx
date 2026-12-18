import {useCallback, useEffect, useId, useRef, useState, type ChangeEvent, type FormEvent} from 'react';
import {flushSync} from 'react-dom';
import {useQueryClient, useSuspenseQuery} from '@tanstack/react-query';

import type {components} from '../../api/schema';
import {
  adminAccessCodeBatchesQuery,
  adminLifecycleQuery,
  adminSettingsQuery,
  postAdminAccessCodeBatch,
  postAdminAccessCodeBatchWithdrawal,
  postAdminAccessCodeImport,
  postAdminAccessCodeWithdrawal,
} from '../../api/queries';
import {admissionName} from './admin-invitations-page';
import {AdminSettingsFrame} from './admin-settings-page';
import {useAnnouncer} from './admin-announcer';
import {AdminTime} from './admin-time';
import {LegacyToast, type LegacyToastMessage} from '../legacy/legacy-toast';
import {useMessage} from '../../i18n/messages';

type Batch = components['schemas']['AdminAccessCodeBatch'];
type Batches = components['schemas']['AdminAccessCodeBatches'];
type Limits = components['schemas']['AdminAccessCodeLimits'];
type ImportOutcome = components['schemas']['AdminAccessCodeImportReceipt']['outcome'];

/** Codes that were just made: held by the page component, in memory, and nowhere else. */
type NewCodes = {batchId: number; label: string; codes: string[]};

/** Under this many codes, the counts of a batch can show who of a few people joined. */
const SMALL_BATCH = 5;

/** One request at a time for a form that sends or receives codes.
 *
 *  Deliberately not a React Query mutation. The mutation cache keeps each mutation's
 *  variables and result after the page is left, and here those are access codes. A
 *  plain call keeps them in this component and nowhere else. */
function useOneAtATime() {
  const busy = useRef(false);
  const [pending, setPending] = useState(false);
  const run = useCallback(async (request: () => Promise<void>) => {
    // A second Enter or click while the first is on its way would send it twice.
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    try {
      await request();
    } finally {
      busy.current = false;
      setPending(false);
    }
  }, []);
  return {pending, run};
}

/** Today as year-month-day, for the label a new batch is prefilled with. */
function today(): string {
  return new Date().toISOString().slice(0, 10);
}

/**
 * Settings › Access codes (#544; the address is still `…/settings/vouchers`).
 *
 * The page never asks the server for a code and the server never sends one here: the
 * list is counts per batch. Only their keyed hashes are stored, so a code cannot be
 * shown again after it was made.
 *
 * The tab is in the strip only while access is by code. Reached by an old link when it
 * is not, the page says once that the codes are not in effect and shows the list muted,
 * as Invitations does.
 */
export function AdminAccessCodesPage({conversationId, csrfToken}: {
  conversationId: number;
  csrfToken: string;
}) {
  const msg = useMessage();
  const queryClient = useQueryClient();
  const {data} = useSuspenseQuery(adminAccessCodeBatchesQuery(conversationId));
  const {data: settings} = useSuspenseQuery(adminSettingsQuery(conversationId));
  const {data: lifecycle} = useSuspenseQuery(adminLifecycleQuery(conversationId));
  const inEffect = settings.conversation.gatingType === 'voucher';
  // The once-only lists of new codes. Component state on purpose: not the query cache,
  // not a mutation, not browser storage, not the address. Leaving the page (another tab
  // of Settings is another page) unmounts this component and the codes are gone.
  const [newCodes, setNewCodes] = useState<NewCodes[]>([]);
  const addNewCodes = useCallback((made: NewCodes) => setNewCodes((lists) => [made, ...lists]), []);
  // Lists that were downloaded or sent to the printer. While one is neither, closing or
  // reloading the tab asks first: the codes cannot be shown again. The browser writes
  // that question itself. Moving to another console page is not caught: the router here
  // cannot hold a navigation.
  const [saved, setSaved] = useState<ReadonlySet<number>>(() => new Set());
  const markSaved = useCallback((batchId: number) => {
    setSaved((ids) => new Set(ids).add(batchId));
  }, []);
  const unsaved = newCodes.some((made) => !saved.has(made.batchId));
  useEffect(() => {
    if (!unsaved) return undefined;
    const ask = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    globalThis.addEventListener('beforeunload', ask);
    return () => globalThis.removeEventListener('beforeunload', ask);
  }, [unsaved]);
  // Which list the print stylesheet shows: set just before the print dialog opens.
  const [printing, setPrinting] = useState<number | null>(null);
  const print = useCallback((batchId: number) => {
    markSaved(batchId);
    flushSync(() => setPrinting(batchId));
    // The mark comes off when the browser says printing is over, so that printing the
    // page later prints the page. Not straight after print(): in some browsers that
    // call returns before the print is made, and the whole page would be printed.
    const told = 'onafterprint' in globalThis;
    if (told) globalThis.addEventListener('afterprint', () => setPrinting(null), {once: true});
    globalThis.print();
    // A browser that never says so: there print() has to be trusted to wait.
    if (!told) setPrinting(null);
  }, [markSaved]);
  // Organizers and site admins make and withdraw codes; a moderator reads the counts.
  // New codes are only offered while access is by code: otherwise they let nobody in.
  const canAdd = data.capabilities.manage && inEffect;
  // The counts are all the cache ever holds of this page: an answer's batches go in, its
  // codes never do.
  const showBatches = useCallback((batches: Batch[]) => {
    queryClient.setQueryData<Batches>(
      adminAccessCodeBatchesQuery(conversationId).queryKey,
      (current) => current ? {...current, batches} : current,
    );
  }, [queryClient, conversationId]);
  // A row action says its result through the console's announcer, and its failure in a
  // toast, as on Invitations; a form says its own under itself.
  const announcer = useAnnouncer();
  const {announce} = announcer;
  const [toast, setToast] = useState<LegacyToastMessage | null>(null);
  const dismissToast = useCallback(() => setToast(null), []);
  const batchWithdrawn = useCallback((batches: Batch[], count: number) => {
    showBatches(batches);
    announce(msg('admin-codes-withdraw-batch-done', count));
  }, [showBatches, announce, msg]);
  const failed = useCallback(() => {
    setToast({id: Date.now(), category: 'error', message: msg('adminconv-command-failed')});
  }, [msg]);
  // A typed code may have been one of a batch: read the counts again.
  const codeWithdrawn = useCallback(() => {
    void queryClient.invalidateQueries({queryKey: adminAccessCodeBatchesQuery(conversationId).queryKey});
  }, [queryClient, conversationId]);
  const unavailableId = useId();
  const listHeadingId = useId();
  return (
    <AdminSettingsFrame
      conversationId={conversationId}
      gatingType={settings.conversation.gatingType}
      lifecycle={lifecycle}
      tab="vouchers"
      toast={<LegacyToast toast={toast} onDismiss={dismissToast} />}
      announcer={announcer}
    >
      <div className={inEffect ? undefined : 'admin-muted'}>
        {!inEffect && <p className="admin-note" id={unavailableId}>
          {msg('admin-codes-unavailable', admissionName(msg, settings.conversation))}
        </p>}
        {canAdd && <GenerateForm conversationId={conversationId} csrfToken={csrfToken}
          limits={data.limits} onBatches={showBatches} onCodes={addNewCodes} />}
        {newCodes.map((made) => <NewCodesSheet key={made.batchId} made={made}
          title={data.conversation.title} slug={data.conversation.slug}
          entryPath={data.links.entry}
          printing={printing === made.batchId} onPrint={() => print(made.batchId)}
          onDownloaded={() => markSaved(made.batchId)} />)}
        {canAdd && <ImportForm conversationId={conversationId} csrfToken={csrfToken}
          limits={data.limits} onBatches={showBatches} />}
        {/* One row per batch: its label, the day it was made and three counts. Not a
            table: the counts are read per batch, not compared down a column. */}
        <section aria-labelledby={listHeadingId}
          aria-describedby={inEffect ? undefined : unavailableId}>
          <h2 id={listHeadingId}>{msg('admin-codes-list-heading')}</h2>
          {data.batches.length ? (
            <ul className="admin-rows">
              {data.batches.map((batch) => <BatchRow key={batch.id} batch={batch}
                conversationId={conversationId} csrfToken={csrfToken}
                canManage={data.capabilities.manage}
                onWithdrawn={batchWithdrawn} onFailed={failed} />)}
            </ul>
          ) : <p className="admin-empty">{msg('admin-codes-empty')}</p>}
        </section>
        {/* Withdrawing stays possible while the codes are not in effect: a code that
            leaked is worth withdrawing whatever the access setting is today. */}
        {data.capabilities.manage && <WithdrawCodeForm conversationId={conversationId}
          csrfToken={csrfToken} onWithdrawn={codeWithdrawn} />}
      </div>
    </AdminSettingsFrame>
  );
}

/** One batch: label, counts, the day it was made, and for an organizer the withdrawal of
 *  its unused codes. That cannot be undone, so it is red and asks first. Codes in use
 *  are not touched here: such a code is withdrawn by typing it, or per participant. */
function BatchRow({batch, conversationId, csrfToken, canManage, onWithdrawn, onFailed}: {
  batch: Batch;
  conversationId: number;
  csrfToken: string;
  canManage: boolean;
  onWithdrawn: (batches: Batch[], count: number) => void;
  onFailed: () => void;
}) {
  const msg = useMessage();
  const {pending, run} = useOneAtATime();
  const name = batch.label ?? msg('admin-codes-batch-unlabelled');
  // The button leaves the row once nothing is left to withdraw; focus goes to the row's
  // text, where the new counts are.
  const textRef = useRef<HTMLDivElement>(null);
  const focusText = useRef(false);
  useEffect(() => {
    if (focusText.current && batch.counts.unused === 0) {
      focusText.current = false;
      textRef.current?.focus();
    }
  });

  function withdraw() {
    if (!globalThis.confirm(msg('admin-codes-withdraw-batch-confirm', name, batch.counts.unused))) return;
    void run(async () => {
      try {
        const receipt = await postAdminAccessCodeBatchWithdrawal(conversationId, batch.id, csrfToken);
        focusText.current = true;
        onWithdrawn(receipt.batches, receipt.withdrawn);
      } catch {
        onFailed();
      }
    });
  }

  return (
    <li className="admin-row" data-row-id={batch.id}>
      <div className="admin-row__text" ref={textRef} tabIndex={-1}>
        {name}
        <span className="admin-row__suffix">
          {' · '}
          {msg('admin-codes-counts', batch.counts.unused, batch.counts.redeemed, batch.counts.withdrawn)}
        </span>
      </div>
      <div className="admin-row__counts"><AdminTime value={batch.createdAt} /></div>
      {canManage && batch.counts.unused > 0 && <div className="admin-row__actions">
        <button type="button" className="admin-row__text-button admin-row__text-button--danger"
          disabled={pending} onClick={withdraw}>
          {msg('admin-codes-withdraw-batch')}
          {' '}<span className="sr-only">{`— ${name}`}</span>
        </button>
      </div>}
    </li>
  );
}

/** Withdraw one code by typing it, in use or not.
 *
 *  The answer says that nobody gets in with the code and, when somebody had joined with
 *  it, that their account is logged out. It says the first also for a code that never
 *  existed or was withdrawn before, and it never says whose account: an organizer who
 *  handed a code to someone they know must not learn that person's pseudonym here.
 *
 *  The typed code is this form's state until it is sent, then it is cleared. */
function WithdrawCodeForm({conversationId, csrfToken, onWithdrawn}: {
  conversationId: number;
  csrfToken: string;
  onWithdrawn: () => void;
}) {
  const msg = useMessage();
  const headingId = useId();
  const hintId = useId();
  const [code, setCode] = useState('');
  const [result, setResult] = useState<{inUse: boolean} | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const {pending, run} = useOneAtATime();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!code.trim() || !globalThis.confirm(msg('admin-codes-withdraw-code-confirm'))) return;
    void run(async () => {
      try {
        const receipt = await postAdminAccessCodeWithdrawal(conversationId, {code}, csrfToken);
        setResult({inUse: receipt.accountLoggedOut});
        setFailed(false);
        setCode('');
        onWithdrawn();
      } catch {
        setResult(null);
        setFailed(true);
      }
      setAttempt((value) => value + 1);
    });
  }

  return (
    <section className="admin-form" aria-labelledby={headingId}>
      <h2 id={headingId}>{msg('admin-codes-withdraw-code-heading')}</h2>
      <form onSubmit={submit}>
        <label className="admin-field admin-field--medium">
          {msg('voucher-page-label')}
          <input type="text" name="code" required value={code} autoComplete="off"
            autoCapitalize="characters" spellCheck={false} aria-describedby={hintId}
            onChange={(event) => setCode(event.target.value)} />
        </label>
        <p className="admin-status" id={hintId}>{msg('voucher-page-hint')}</p>
        <div className="admin-form__actions">
          <button type="submit" className="admin-button" disabled={pending}>
            {msg('admin-codes-withdraw-code-submit')}
          </button>
        </div>
        {/* Always mounted, keyed per attempt, so the same answer twice is read twice. */}
        <div role="status">
          {result && <p className="admin-status" key={attempt}>
            {msg(result.inUse ? 'admin-codes-withdraw-code-done-in-use' : 'admin-codes-withdraw-code-done')}
          </p>}
        </div>
        {failed && <p className="admin-error" role="alert" key={attempt}>{msg('adminconv-command-failed')}</p>}
      </form>
    </section>
  );
}

/** Make new codes: a required label, prefilled, and how many. */
function GenerateForm({conversationId, csrfToken, limits, onBatches, onCodes}: {
  conversationId: number;
  csrfToken: string;
  limits: Limits;
  onBatches: (batches: Batch[]) => void;
  onCodes: (made: NewCodes) => void;
}) {
  const msg = useMessage();
  const headingId = useId();
  const smallId = useId();
  const [label, setLabel] = useState(() => msg('admin-codes-label-default', today()));
  const [count, setCount] = useState('');
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const {pending, run} = useOneAtATime();
  const number = /^\d+$/.test(count) ? Number(count) : 0;
  const small = number >= 1 && number < SMALL_BATCH;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const sentLabel = label.trim();
    if (!sentLabel || number < 1 || number > limits.codesPerRequest) return;
    void run(async () => {
      try {
        const receipt = await postAdminAccessCodeBatch(
          conversationId, {label: sentLabel, count: number}, csrfToken,
        );
        onBatches(receipt.batches);
        onCodes({batchId: receipt.batchId, label: sentLabel, codes: receipt.codes});
        setCount('');
        setFailed(false);
      } catch {
        setFailed(true);
      }
      setAttempt((value) => value + 1);
    });
  }

  return (
    <section className="admin-form" aria-labelledby={headingId}>
      <h2 id={headingId}>{msg('admin-codes-generate-heading')}</h2>
      <form onSubmit={submit}>
        <label className="admin-field admin-field--medium">
          {msg('admin-codes-label')}
          <input type="text" name="label" required maxLength={255} value={label}
            onChange={(event) => setLabel(event.target.value)} />
        </label>
        <label className="admin-field admin-field--short">
          {msg('admin-codes-generate-count')}
          <input type="number" name="count" required min={1} max={limits.codesPerRequest}
            step={1} inputMode="numeric" value={count}
            aria-describedby={small ? smallId : undefined}
            onChange={(event) => setCount(event.target.value)} />
        </label>
        {/* Always mounted, so the warning is read out when the number makes it appear. */}
        <div role="status">
          {small && <p className="admin-status" id={smallId}>{msg('admin-codes-generate-small', SMALL_BATCH)}</p>}
        </div>
        <div className="admin-form__actions">
          <button type="submit" className="admin-button admin-button--primary" disabled={pending}>
            {msg('admin-codes-generate-submit')}
          </button>
        </div>
        {failed && <p className="admin-error" role="alert" key={attempt}>{msg('adminconv-command-failed')}</p>}
      </form>
    </section>
  );
}

/** A code in groups of four, as it is easiest to read and type. Spaces do not matter at
 *  entry. */
function grouped(code: string): string {
  return code.match(/.{1,4}/g)?.join(' ') ?? code;
}

/** One line per code: the code and the link that enters it. A value with a comma or a
 *  quote is quoted, though a made code and its link have neither. The file imports as it
 *  is on this page (#473). */
function codesCsv(codes: string[], link: (code: string) => string): string {
  const cell = (value: string) => (/[",\r\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value);
  return ['code,url', ...codes.map((code) => `${cell(code)},${cell(link(code))}`)].join('\r\n') + '\r\n';
}

/** Hand the browser a file built here, from memory: nothing is fetched. */
function download(filename: string, text: string) {
  const address = URL.createObjectURL(new Blob([text], {type: 'text/csv;charset=utf-8'}));
  const anchor = document.createElement('a');
  anchor.href = address;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(address);
}

/** The new codes of one batch, shown this once: the list, a download and a print.
 *
 *  The list is text. The links are written out and are not anchors: following one would
 *  use the code up in the organizer's own browser. Printing prints this section alone
 *  (see `.admin-codes__sheet--printing` in console.css). */
function NewCodesSheet({made, title, slug, entryPath, printing, onPrint, onDownloaded}: {
  made: NewCodes;
  title: string;
  slug: string;
  entryPath: string;
  printing: boolean;
  onPrint: () => void;
  onDownloaded: () => void;
}) {
  const msg = useMessage();
  const headingId = useId();
  const link = (code: string) => `${globalThis.location.origin}${entryPath}?v=${encodeURIComponent(code)}`;
  return (
    <section className={`admin-codes__sheet${printing ? ' admin-codes__sheet--printing' : ''}`}
      aria-labelledby={headingId}>
      <h2 id={headingId}>{msg('admin-codes-new-heading', made.label)}</h2>
      <p className="admin-codes__print-title">{title}</p>
      <div role="status" className="admin-codes__screen-only">
        <p className="admin-status">{msg('admin-codes-new-once', made.codes.length)}</p>
      </div>
      <div className="admin-form__actions admin-codes__screen-only">
        <button type="button" className="admin-button"
          onClick={() => {
            download(`access-codes-${slug}.csv`, codesCsv(made.codes, link));
            onDownloaded();
          }}>
          {msg('admin-codes-new-download')}
        </button>
        <button type="button" className="admin-button" onClick={onPrint}>
          {msg('admin-codes-new-print')}
        </button>
      </div>
      <ul className="admin-codes__list">
        {made.codes.map((code) => (
          <li key={code}>
            <span className="admin-codes__code">{grouped(code)}</span>
            <span className="admin-codes__link">{link(code)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Import the organizers' own codes: a label, and the list pasted or read from a file.
 *
 *  A chosen file is read in the browser into the text field, so there is one list and
 *  one way to send it. The answer says how many codes were saved, counts the ones left
 *  out as duplicates or flagged as easy to guess without showing them (they may be
 *  codes that work), and lists the lines that are no code at all. */
function ImportForm({conversationId, csrfToken, limits, onBatches}: {
  conversationId: number;
  csrfToken: string;
  limits: Limits;
  onBatches: (batches: Batch[]) => void;
}) {
  const msg = useMessage();
  const headingId = useId();
  const [label, setLabel] = useState(() => msg('admin-codes-label-default', today()));
  const [codes, setCodes] = useState('');
  const [outcome, setOutcome] = useState<ImportOutcome | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const {pending, run} = useOneAtATime();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const lines = codes.split('\n').filter((line) => line.trim());
    if (!label.trim() || !lines.length) return;
    void run(async () => {
      try {
        const receipt = await postAdminAccessCodeImport(
          conversationId, {label: label.trim(), codes: lines}, csrfToken,
        );
        onBatches(receipt.batches);
        setOutcome(receipt.outcome);
        setFailed(false);
        // Saved codes leave the page; a list of which nothing was saved stays, so it
        // can be corrected.
        if (receipt.outcome.added) setCodes('');
      } catch {
        setOutcome(null);
        setFailed(true);
      }
      setAttempt((count) => count + 1);
    });
  }

  async function readFile(event: ChangeEvent<HTMLInputElement>) {
    const input = event.target;
    const file = input.files?.[0];
    if (!file) return;
    setCodes(await file.text());
    input.value = '';
  }

  return (
    <section className="admin-form" aria-labelledby={headingId}>
      <h2 id={headingId}>{msg('admin-codes-import-heading')}</h2>
      <form onSubmit={submit}>
        <label className="admin-field admin-field--medium">
          {msg('admin-codes-label')}
          <input type="text" name="label" required maxLength={255} value={label}
            onChange={(event) => setLabel(event.target.value)} />
        </label>
        <label className="admin-field admin-field--medium">
          {msg('admin-codes-import-codes')}
          <textarea name="codes" rows={6} required value={codes} autoComplete="off"
            spellCheck={false} onChange={(event) => setCodes(event.target.value)} />
        </label>
        <label className="admin-field admin-field--medium">
          {msg('admin-codes-import-file')}
          <input type="file" name="codes_file" accept=".txt,.csv,text/plain,text/csv"
            onChange={(event) => void readFile(event)} />
        </label>
        <div className="admin-form__actions">
          <button type="submit" className="admin-button admin-button--primary" disabled={pending}>
            {msg('admin-codes-import-submit')}
          </button>
        </div>
        {/* The status line is always mounted, keyed per attempt, so a repeat is read again. */}
        <div role="status">
          {outcome && <div key={attempt}>
            <p className="admin-status">
              {outcome.added ? msg('admin-codes-imported', outcome.added) : msg('admin-codes-import-none')}
              {outcome.duplicates > 0 && ` ${msg('admin-codes-import-duplicates', outcome.duplicates)}`}
              {outcome.weak > 0 && ` ${msg('admin-codes-import-weak', outcome.weak, limits.weakCodeLength)}`}
            </p>
            {outcome.rejected.length > 0 && <>
              <p className="admin-status">
                {msg('admin-codes-import-rejected', outcome.rejected.length,
                  limits.codeMinLength, limits.codeMaxLength)}
              </p>
              <ul className="admin-codes__rejected">
                {outcome.rejected.map((line, index) => <li key={index}>{line}</li>)}
              </ul>
            </>}
          </div>}
        </div>
        {failed && <p className="admin-error" role="alert" key={attempt}>{msg('adminconv-command-failed')}</p>}
      </form>
    </section>
  );
}
