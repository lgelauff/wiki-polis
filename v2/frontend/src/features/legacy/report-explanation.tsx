import {useEffect, type ReactNode, type RefObject} from 'react';

import {expandDetails} from './report-snapshot';

/** Keep the heading in the page outline and the explanation in the DOM, so the
 *  same content is available on screen, in print and in the saved HTML. */
export function ReportExplanation({heading, id, children}: {heading: string; id?: string; children: ReactNode}) {
  return <details className="report-explanation" id={id}>
    <summary><h3 className="report-section-sub-heading">{heading}</h3></summary>
    {children}
  </details>;
}

/** Ctrl+P and the browser menu bypass the report's Print button. */
export function useExpandOnPrint(root: RefObject<HTMLElement | null>) {
  useEffect(() => {
    let restore: (() => void) | undefined;
    function before() {
      if (root.current) restore ??= expandDetails(root.current);
    }
    function after() {
      restore?.();
      restore = undefined;
    }
    globalThis.addEventListener('beforeprint', before);
    globalThis.addEventListener('afterprint', after);
    return () => {
      globalThis.removeEventListener('beforeprint', before);
      globalThis.removeEventListener('afterprint', after);
      after();
    };
  }, [root]);
}
