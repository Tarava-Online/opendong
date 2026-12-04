"""Reads the module SQL files (``app/chat/sql``) for the migration of a host application.

Each file holds statements separated by lines that contain only ``--@`` (a ``;`` cannot be the
separator: function bodies use it). The tokens ``@OWNER@`` and ``@APP@`` are replaced by the
names of the schema owner role and the application role. The host must run each statement as
plain driver SQL (``exec_driver_sql``), not through ``sqlalchemy.text``: the files contain
``HH24:MI:SS`` and ``%ROWTYPE``, which a bind-parameter parser would misread.
The files are a fixed, ordered list: a released file is never edited, a change adds a new file
that a new migration loads.
"""

from pathlib import Path

SQL_DIR = Path(__file__).resolve().parent / "sql"

TABLES = "0001_tables.sql"
HELPERS = "0002_internal.sql"
READS = "0003_reads.sql"
WRITES = "0004_writes.sql"
GRANTS = "0005_grants.sql"

SEPARATOR = "--@"


def statements(name: str, *, owner: str, app: str) -> list[str]:
    """The statements of one module SQL file, roles substituted, in file order."""
    text = (SQL_DIR / name).read_text(encoding="utf-8")
    text = text.replace("@OWNER@", owner).replace("@APP@", app)
    chunks: list[list[str]] = [[]]
    for line in text.splitlines():
        if line.strip() == SEPARATOR:
            chunks.append([])
        else:
            chunks[-1].append(line)
    return [body for body in ("\n".join(chunk).strip() for chunk in chunks) if _has_sql(body)]


def _has_sql(chunk: str) -> bool:
    """False for an empty chunk or one that holds only comments."""
    return any(line.strip() and not line.strip().startswith("--") for line in chunk.splitlines())
