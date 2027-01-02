import {PhaseSymbol} from './phase-symbol';
import type {components} from '../../api/schema';
import {useLocale, useMessage} from '../../i18n/messages';
import {formatCount, useReportedPercentFormat} from '../../i18n/numbers';
import {CorrectedNote, StatementLine, StatementNumber} from './report-sections';

type Report = components['schemas']['ResultsReport'];
type Family = components['schemas']['ResultsStatementFamilies']['list'][number];
type Wording = Family['wordings'][number];

/** Families shown open before "more" (mock-up v3). */
const FAMILY_ROWS = 5;

function Agree({wording}: {wording: Wording}) {
  const msg = useMessage();
  const percentage = useReportedPercentFormat();
  if (wording.agree === null) {
    const few = msg('report-families-too-few');
    return <span className="report-fam-unknown" role="img" aria-label={few} title={few} tabIndex={0}>?</span>;
  }
  const mark = wording.change && msg(wording.change === 'up' ? 'report-families-up' : 'report-families-down');
  return <>
    {percentage(wording.agree)}
    {mark && <a className={`report-fam-mark report-fam-mark--${wording.change}`} href="#report-edits" title={mark} aria-label={mark}>
      {wording.change === 'up' ? '▲' : '▼'}
    </a>}
  </>;
}

/** One family, closed to its first line; opened, its wordings as an indented table. A
 *  corrected statement (#600) shows its latest wording and "a" after its number; opened,
 *  its correction and note as on its card (owner Q57). */
function FamilyCard({family}: {family: Family}) {
  const msg = useMessage();
  const root = family.wordings[0]!;
  return <details className="report-fam">
    <summary><StatementNumber statement={root} />{root.statement}{' '}
      <span className="muted">{msg('report-families-wordings', family.wordings.length)}</span></summary>
    <table className="report-hl-table">
      <thead><tr>
        <th scope="col"><span className="sr-only">{msg('report-col-statement')}</span></th>
        <th scope="col" className="report-hl-num">{msg('report-hl-col-agree')}</th>
      </tr></thead>
      <tbody>{family.wordings.map((wording) => <tr key={wording.number}>
        <th scope="row" style={{paddingInlineStart: `${wording.depth * 1.2}rem`}}>
          {wording.depth > 0 && <span aria-hidden="true">↳ </span>}
          <StatementNumber statement={wording} /><StatementLine statement={wording} />
          {wording.seed && <span className="muted"> · {msg('report-families-seed')}</span>}
          <CorrectedNote statement={wording} />
        </th>
        <td className="report-hl-num"><Agree wording={wording} /></td>
      </tr>)}</tbody>
    </table>
  </details>;
}

/** Statement families (#729): which statement was edited into which, and the edits that
 *  clearly changed support. The server sends them with the full report only. */
export function ReportFamilies({report}: {report: Report}) {
  const msg = useMessage();
  const locale = useLocale();
  const families = report.statementFamilies;
  if (!families) return null;
  const withEdits = families.list.length;
  const edits = families.edits.reduce((sum, row) => sum + row.edits, 0);
  return <section className="report-section" aria-labelledby="report-families">
    <h2 className="report-section-heading" id="report-families">{msg('report-families-heading')} <PhaseSymbol phase="submission" /></h2>
    <p className="muted report-rule">{msg('report-families-intro')}</p>
    <p>{msg('report-families-count', families.statements, families.families, withEdits)}</p>
    {withEdits === 0 ? <p>{msg('report-families-none')}</p> : <>
      {families.list.slice(0, FAMILY_ROWS).map((family) => <FamilyCard family={family} key={family.wordings[0]!.number} />)}
      {withEdits > FAMILY_ROWS && <details className="report-more">
        <summary>{msg('report-hl-more', withEdits - FAMILY_ROWS)}</summary>
        {families.list.slice(FAMILY_ROWS).map((family) => <FamilyCard family={family} key={family.wordings[0]!.number} />)}
      </details>}
    </>}
    {edits > 0 && <>
      <h3 className="report-section-sub-heading" id="report-edits">{msg('report-edits-heading')}</h3>
      <p className="muted report-rule">{msg('report-edits-intro')}</p>
      <table className="report-hl-table">
        <thead><tr>
          <th scope="col"><span className="sr-only">{msg('report-families-heading')}</span></th>
          <th scope="col" className="report-hl-num">{msg('report-edits-col-edits')}</th>
          <th scope="col" className="report-hl-num">{msg('report-edits-col-more')}</th>
          <th scope="col" className="report-hl-num">{msg('report-edits-col-less')}</th>
        </tr></thead>
        <tbody>{families.edits.map((row) => <tr key={row.start}>
          <th scope="row">{msg(row.start === 'organizers' ? 'report-edits-row-organizers' : 'report-edits-row-participants')}</th>
          <td className="report-hl-num">{formatCount(locale, row.edits)}</td>
          <td className="report-hl-num">{formatCount(locale, row.more)}</td>
          <td className="report-hl-num">{formatCount(locale, row.less)}</td>
        </tr>)}</tbody>
      </table>
      <p className="muted report-rule">{families.markPoints
        ? msg('report-edits-marks-points', report.dataAvailability.responseFloor, families.markPoints)
        // A report published before the marks had a smallest change keeps its own marks and note.
        : msg('report-edits-marks', report.dataAvailability.responseFloor)}</p>
    </>}
  </section>;
}
