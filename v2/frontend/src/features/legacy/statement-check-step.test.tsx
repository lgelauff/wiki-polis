import {act, renderHook} from '@testing-library/react';
import {afterEach, expect, test, vi} from 'vitest';

import * as queries from '../../api/queries';
import {CHECK_TIMEOUT_MS, useStatementChecks} from './statement-check-step';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test.each([true, false])('one shared deadline keeps completed tips (noticed: %s)', async (noticed) => {
  vi.useFakeTimers();
  const aborted: string[] = [];
  const check = vi.spyOn(queries, 'checkStatementDraft').mockImplementation(
    async (_slug, criterion, _draft, _parent, _token, signal) => {
      if (criterion === 'question') return {criterion, noticed, suggestion: null, existing: null};
      return new Promise((_resolve, reject) => {
        signal!.addEventListener('abort', () => {
          aborted.push(criterion);
          reject(signal!.reason);
        });
      });
    },
  );
  const {result} = renderHook(() => useStatementChecks(
    'test', 'token', ['question', 'framing', 'contact', 'topic', 'similar'], null,
  ));

  await act(async () => {
    const run = result.current.run('Should schools reopen?');
    expect(check).toHaveBeenCalledTimes(5);
    await vi.advanceTimersByTimeAsync(CHECK_TIMEOUT_MS - 1);
    expect(aborted).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    expect(await run).toEqual(noticed ? [{criterion: 'question', suggestion: null, existing: null}] : []);
  });
  expect(aborted).toEqual(['framing', 'contact', 'topic', 'similar']);
  expect(result.current.running).toBe(false);
  expect(result.current.step === null).toBe(!noticed);
});
