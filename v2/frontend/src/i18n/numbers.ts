import {useMemo} from 'react';

import {intlLocale} from './dates';
import {useLocale, useMessage} from './messages';
import type {components} from '../api/schema';

/** Percentages follow the interface language the reader chose, as dates do (see dates.ts for
 *  why `en` and `qqx` are pinned). `toFixed` always writes an English decimal point, so Dutch
 *  would read "62.5%" where it writes "62,5%".
 *
 *  The formatted number carries its own `%` sign: where it goes, and whether a space comes
 *  before it, is the locale's to decide ("62,5 %" in French, "%62,5" in Turkish), so the
 *  messages these are passed into leave it out. */
function formatter(locale: string, options: Intl.NumberFormatOptions) {
  try {
    return new Intl.NumberFormat(intlLocale(locale), options);
  } catch {
    // A tag Intl rejects must not blank the page: this runs in render.
    return new Intl.NumberFormat('en-GB', options);
  }
}

/** A percentage given out of 100: "62.5%" in English, "62,5%" in Dutch. `digits` is the fixed
 *  number of decimals, one by default. `signed` writes a plus on a gain, for a shift. */
export function formatPercent(locale: string, value: number, {digits = 1, signed = false} = {}): string {
  return formatter(locale, {
    style: 'percent',
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
    signDisplay: signed ? 'exceptZero' : 'auto',
  }).format(value / 100);
}

/** A whole count in the reader's interface language. */
export function formatCount(locale: string, value: number): string {
  return formatter(locale, {maximumFractionDigits: 0}).format(value);
}

/** A change in whole points with its sign: "+18", "−5". */
export function formatSignedCount(locale: string, value: number): string {
  return formatter(locale, {maximumFractionDigits: 0, signDisplay: 'exceptZero'}).format(value);
}

export function usePercentFormat() {
  const locale = useLocale();
  return useMemo(() => (value: number, options?: {digits?: number; signed?: boolean}) =>
    formatPercent(locale, value, options), [locale]);
}

type ReportedPercentage = components['schemas']['ReportedPercentage'];

/** A percentage of responses as the server reports it: a whole percent in the final report,
 *  a band before it (preliminary and intermediate results, a site admin's preview). The band
 *  is written in words ("10% to 20%"), so a screen reader reads it as a range. */
export function useReportedPercentFormat() {
  const format = usePercentFormat();
  const msg = useMessage();
  return (value: ReportedPercentage) => {
    const whole = (percent: number) => format(percent, {digits: 0});
    return typeof value === 'number'
      ? whole(value)
      : msg('results-percent-band', whole(value.lower), whole(value.upper));
  };
}

export function useParticipantCountFormat() {
  const locale = useLocale();
  const msg = useMessage();
  return (value: NonNullable<components['schemas']['ReportedParticipantCount']>) => {
    const number = formatter(locale, {maximumFractionDigits: 0});
    if (typeof value === 'number') return number.format(value);
    return value.lower === 0
      ? msg('results-count-under', number.format(value.upper + 1))
      : msg('results-count-range', number.format(value.lower), number.format(value.upper));
  };
}
