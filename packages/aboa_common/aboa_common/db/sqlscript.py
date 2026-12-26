"""Split a SQL script into single statements.

asyncpg (via SQLAlchemy) prepares every statement, and a prepared statement may contain only one
command, so migrations execute scripts statement by statement. The splitter understands
single-quoted strings (with '' escapes), double-quoted identifiers, dollar-quoted bodies
($$ ... $$ / $tag$ ... $tag$), and -- line comments (which are dropped outside bodies).
"""

import re

_DOLLAR_TAG = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$")


def _quoted_end(sql: str, start: int, quote: str) -> int:
    """Index just past the closing quote of a quoted run starting at ``start``."""
    i = start + 1
    while i < len(sql):
        if sql[i] == quote:
            if i + 1 < len(sql) and sql[i + 1] == quote:  # doubled quote = escaped
                i += 2
                continue
            return i + 1
        i += 1
    raise ValueError(f"unterminated {quote} quote starting at offset {start}")


def split_statements(sql: str) -> list[str]:
    statements: list[str] = []
    buf: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "-" and sql.startswith("--", i):
            end = sql.find("\n", i)
            i = n if end == -1 else end
            continue
        if c in ("'", '"'):
            end = _quoted_end(sql, i, c)
            buf.append(sql[i:end])
            i = end
            continue
        if c == "$" and (m := _DOLLAR_TAG.match(sql, i)):
            tag = m.group(0)
            close = sql.find(tag, m.end())
            if close == -1:
                raise ValueError(f"unterminated dollar quote {tag} at offset {i}")
            buf.append(sql[i : close + len(tag)])
            i = close + len(tag)
            continue
        if c == ";":
            if stmt := "".join(buf).strip():
                statements.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(c)
        i += 1
    if tail := "".join(buf).strip():
        statements.append(tail)
    return statements


def execute_script(sql: str) -> None:
    """Run each statement of ``sql`` through Alembic (works online and in --sql mode)."""
    from alembic import op

    for statement in split_statements(sql):
        op.execute(statement)
