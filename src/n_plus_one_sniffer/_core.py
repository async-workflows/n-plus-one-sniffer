"""Core N+1 detection engine.

Registers a SQLAlchemy ``before_cursor_execute`` event listener on the target
engine, fingerprints each executed statement so that the same query template run
with different bound parameters collapses to a single fingerprint, and flags any
fingerprint that executes more than ``threshold`` times inside a monitored block.
"""

from __future__ import annotations

import os
import re
import sys
import traceback
from dataclasses import dataclass, field
from typing import Iterable, Optional

from sqlalchemy import event

__all__ = [
    "Violation",
    "NPlusOneSniffer",
    "catch_n_plus_one",
    "NPlusOneError",
    "fingerprint_sql",
]

_GUIDE_URL = (
    "https://www.async-workflows.com/advanced-query-patterns-and-bulk-data-operations/"
    "complex-joins-and-relationship-loading-strategies/"
    "using-selectinload-vs-joinedload-for-n1-prevention/"
)

# Paths that are never "application code" when we hunt for the origin frame.
_LIB_MARKERS = (
    os.sep + "sqlalchemy" + os.sep,
    os.sep + "site-packages" + os.sep,
    os.sep + "dist-packages" + os.sep,
    os.sep + "_pytest" + os.sep,
    os.sep + "pluggy" + os.sep,
)
_SELF_DIR = os.path.dirname(os.path.abspath(__file__))


class NPlusOneError(AssertionError):
    """Raised when an N+1 query pattern is detected and raising is requested."""


# ---------------------------------------------------------------------------
# SQL fingerprinting
# ---------------------------------------------------------------------------

_STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
_NUMBER_LITERAL = re.compile(r"\b\d+\.?\d*\b")
# Bound-parameter placeholders across drivers: ?, %s, %(name)s, :name, $1
_BOUND_PARAM = re.compile(r"%\([^)]*\)s|%s|:\w+|\$\d+|\?")
_IN_LIST = re.compile(r"\bIN\s*\(\s*(?:\?\s*,\s*)*\?\s*\)", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")


def fingerprint_sql(statement: str) -> str:
    """Collapse a SQL statement to a parameter-agnostic fingerprint.

    Literal values, bound-parameter placeholders and variable-length ``IN``
    lists are normalised so that the same template executed many times with
    different parameters yields one stable fingerprint.
    """
    text = statement
    text = _STRING_LITERAL.sub("?", text)
    # Normalise every driver placeholder to a single "?" first, then literals.
    text = _BOUND_PARAM.sub("?", text)
    text = _NUMBER_LITERAL.sub("?", text)
    # Collapse "IN (?, ?, ?)" of any arity to "IN (?)".
    text = _IN_LIST.sub("IN (?)", text)
    text = _WHITESPACE.sub(" ", text).strip()
    return text


# ---------------------------------------------------------------------------
# Recommendation heuristic
# ---------------------------------------------------------------------------

_FROM_TABLE = re.compile(
    r"\bFROM\s+[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE
)
# Simple "WHERE <col> = ?" (either operand order), the classic lazy-load probe.
_SIMPLE_FK_WHERE = re.compile(
    r"\bWHERE\s+(?:[`\"\[]?\w+[`\"\]]?\.)?[`\"\[]?\w+[`\"\]]?\s*=\s*\?"
    r"|\bWHERE\s+\?\s*=\s*(?:[`\"\[]?\w+[`\"\]]?\.)?[`\"\[]?\w+",
    re.IGNORECASE,
)


def _table_of(statement: str) -> Optional[str]:
    match = _FROM_TABLE.search(statement)
    return match.group(1) if match else None


def recommend(statement: str) -> tuple[str, str]:
    """Return ``(strategy, explanation)`` for a flagged statement."""
    has_join = re.search(r"\bJOIN\b", statement, re.IGNORECASE) is not None
    simple_fk = _SIMPLE_FK_WHERE.search(statement) is not None

    if simple_fk and not has_join:
        strategy = "selectinload"
        explanation = (
            "This looks like a per-parent foreign-key lookup "
            "(SELECT ... WHERE fk = ?) repeated once per parent row. That is the "
            "classic collection N+1. Use selectinload(Parent.relationship): it "
            "emits a single extra SELECT ... WHERE fk IN (...) batched across all "
            "parents, and unlike joinedload it will not multiply your rows on a "
            "one-to-many. joinedload is the better pick only for to-one "
            "relationships. See the guide: " + _GUIDE_URL
        )
    elif has_join:
        strategy = "joinedload"
        explanation = (
            "The repeated query joins tables, which usually means a to-one "
            "relationship is being loaded lazily per row. joinedload pulls it in "
            "the same SELECT via a LEFT OUTER JOIN and avoids the extra round "
            "trips; for a to-many, prefer selectinload to avoid a cartesian "
            "product. subqueryload is a further alternative for large batches. "
            "See the guide: " + _GUIDE_URL
        )
    else:
        strategy = "selectinload"
        explanation = (
            "This statement repeats many times inside one block, which likely "
            "means a relationship is being resolved lazily in a loop. Eager-load "
            "it with selectinload (to-many) or joinedload (to-one). See the "
            "guide: " + _GUIDE_URL
        )
    return strategy, explanation


# ---------------------------------------------------------------------------
# Origin frame capture
# ---------------------------------------------------------------------------


def _is_lib_frame(filename: str) -> bool:
    if filename.startswith(_SELF_DIR):
        return True
    if any(marker in filename for marker in _LIB_MARKERS):
        return True
    # Standard library / frozen importlib frames.
    if filename.startswith("<") or filename.startswith(sys.prefix + os.sep + "lib"):
        return True
    return False


def _capture_origin() -> Optional[str]:
    """Return "path:line in func" for the nearest application frame, if any."""
    stack = traceback.extract_stack()
    # Walk from the innermost frame outward; the first non-library frame is the
    # user code that triggered the query.
    for frame in reversed(stack):
        if not _is_lib_frame(frame.filename):
            return f"{frame.filename}:{frame.lineno} in {frame.name}"
    return None


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


@dataclass
class Violation:
    """A structured N+1 finding."""

    fingerprint: str
    sql: str
    count: int
    threshold: int
    table: Optional[str]
    strategy: str
    explanation: str
    origin: Optional[str]

    def __str__(self) -> str:  # pragma: no cover - exercised via report()
        loc = self.origin or "unknown location"
        table = self.table or "?"
        return (
            f"N+1 suspected: {self.count} executions "
            f"(threshold {self.threshold}) of a query on '{table}'\n"
            f"  origin:   {loc}\n"
            f"  sql:      {self.sql}\n"
            f"  fix:      likely {self.strategy}\n"
            f"  why:      {self.explanation}"
        )


@dataclass
class _Record:
    fingerprint: str
    sample_sql: str
    count: int = 0
    table: Optional[str] = None
    origin: Optional[str] = None


# ---------------------------------------------------------------------------
# Sniffer
# ---------------------------------------------------------------------------


class NPlusOneSniffer:
    """Context manager that watches an engine for N+1 query patterns.

    Works with a sync :class:`~sqlalchemy.engine.Engine` and with an
    :class:`~sqlalchemy.ext.asyncio.AsyncEngine` (it hooks the underlying
    ``sync_engine``).
    """

    def __init__(self, engine, threshold: int = 3, raise_on_violation: bool = False):
        # An AsyncEngine exposes the real DBAPI engine as ``.sync_engine``.
        self._target = getattr(engine, "sync_engine", engine)
        self.engine = engine
        self.threshold = threshold
        self.raise_on_violation = raise_on_violation
        self._records: dict[str, _Record] = {}
        self.violations: list[Violation] = []
        self._active = False

    # -- event listener -----------------------------------------------------

    def _on_execute(self, conn, cursor, statement, parameters, context, executemany):
        fp = fingerprint_sql(statement)
        record = self._records.get(fp)
        if record is None:
            record = _Record(
                fingerprint=fp,
                sample_sql=_WHITESPACE.sub(" ", statement).strip(),
                table=_table_of(statement),
                origin=_capture_origin(),
            )
            self._records[fp] = record
        record.count += 1

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> "NPlusOneSniffer":
        if self._active:
            return self
        self._records.clear()
        self.violations.clear()
        event.listen(self._target, "before_cursor_execute", self._on_execute)
        self._active = True
        return self

    def stop(self) -> None:
        if not self._active:
            return
        event.remove(self._target, "before_cursor_execute", self._on_execute)
        self._active = False
        self._finalize()

    def _finalize(self) -> None:
        self.violations = []
        for record in self._records.values():
            if record.count > self.threshold:
                strategy, explanation = recommend(record.sample_sql)
                self.violations.append(
                    Violation(
                        fingerprint=record.fingerprint,
                        sql=record.sample_sql,
                        count=record.count,
                        threshold=self.threshold,
                        table=record.table,
                        strategy=strategy,
                        explanation=explanation,
                        origin=record.origin,
                    )
                )
        # Loudest offenders first.
        self.violations.sort(key=lambda v: v.count, reverse=True)

    # -- context-manager protocol ------------------------------------------

    def __enter__(self) -> "NPlusOneSniffer":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.stop()
        if exc_type is not None:
            return False
        if self.raise_on_violation and self.violations:
            raise NPlusOneError(self.report())
        return False

    # -- reporting ----------------------------------------------------------

    def report(self) -> str:
        """Return a human-readable report of all violations."""
        if not self.violations:
            return "No N+1 query patterns detected."
        header = (
            f"Detected {len(self.violations)} suspected N+1 "
            f"query pattern(s) (threshold={self.threshold}):"
        )
        blocks: Iterable[str] = (str(v) for v in self.violations)
        return header + "\n\n" + "\n\n".join(blocks)


def catch_n_plus_one(
    engine, threshold: int = 3, raise_on_violation: bool = False
) -> NPlusOneSniffer:
    """Return a :class:`NPlusOneSniffer` ready for use as a context manager.

    Example::

        with catch_n_plus_one(engine, threshold=3) as sniffer:
            run_the_code()
        if sniffer.violations:
            print(sniffer.report())
    """
    return NPlusOneSniffer(
        engine, threshold=threshold, raise_on_violation=raise_on_violation
    )
