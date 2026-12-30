"""The number people see for a statement: its Polis id plus one (owner Q58b).

Only user-facing text uses it; data, URLs, API fields and CSV exports keep the raw id. The
one exception is the published report's CSV, which numbers statements as the report does.
The frontend twin is ``v2/frontend/src/statement-number.ts``.
"""


def display_statement_number(tid: int) -> int:
    return tid + 1
