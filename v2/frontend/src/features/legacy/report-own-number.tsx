import type {ReactNode} from 'react';

/** Keep the mark on the number, with a description that travels into the saved HTML. */
export function OwnNumber({label, children}: {label: string; children: ReactNode}) {
  return <mark className="report-own-number" title={label}>
    <span className="sr-only">{label} </span>{children}
  </mark>;
}
