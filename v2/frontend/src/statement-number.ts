/** The number people see for a statement: its Polis id plus one, so a consultation's first
 *  statement is #1, not #0 (owner Q58b). Only what is shown changes: data, URLs, anchors,
 *  API payloads and CSV exports keep the raw Polis id. The one exception is the published
 *  report's CSV, which numbers statements as the report does. */
export function statementNumber(tid: number): number {
  return tid + 1;
}

/** `statementNumber` as text, for a "#N" suffix or a message parameter. */
export function displayStatementNumber(tid: number): string {
  return String(statementNumber(tid));
}

/** The Polis id of a number an organizer typed (the inverse of `statementNumber`). */
export function statementIdFromNumber(number: number): number {
  return number - 1;
}
