import type {components} from '../../api/schema';
import {csv} from '../../csv';
import {displayStatementNumber} from '../../statement-number';

type Report = components['schemas']['ResultsReport'];
type Tally = components['schemas']['VoteTally'];

function percentage(value: components['schemas']['ReportedPercentage'] | undefined) {
  return typeof value === 'number' ? String(value) : null;
}

function columns(tally: Tally | null) {
  if (!tally) return ['unavailable', null, null, null];
  if (tally.belowFloor) return ['withheld', null, null, null];
  const shares = tally.percentages;
  if (!shares || typeof shares.agree !== 'number') return ['unavailable', null, null, null];
  return ['published', percentage(shares.agree), percentage(shares.pass), percentage(shares.disagree)];
}

export function canDownloadStatements(report: Report) {
  return report.publication === 'final' && !report.notPublished && report.resultsAvailable &&
    Boolean(report.statements.length || report.metaStatements?.length);
}

/** One row per published statement, numbered as the report shows it (from 1). Pick visible aggregates explicitly, never
 *  spread an object that might contain the reader's choices or group data. */
export function statementCsv(report: Report) {
  if (!canDownloadStatements(report)) return null;
  const round = (name: string) => ['status', 'agree_pct', 'pass_pct', 'disagree_pct'].map((key) => name + '_' + key);
  return csv([
    ['number', 'statement', 'meta', ...round('explore'), ...round('informed')],
    ...report.statements.map(({number, statement, initial, informed}) =>
      [number === null ? null : displayStatementNumber(number), statement, 'false', ...columns(initial), ...columns(informed)]),
    ...(report.metaStatements ?? []).map(({statement, tally}) =>
      [null, statement, 'true', ...columns(tally), 'not_asked', null, null, null]),
  ]);
}
