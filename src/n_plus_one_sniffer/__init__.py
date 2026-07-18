"""n-plus-one-sniffer: catch N+1 query patterns in SQLAlchemy 2.0 code.

Public API::

    from n_plus_one_sniffer import catch_n_plus_one, NPlusOneError

    with catch_n_plus_one(engine, threshold=3) as sniffer:
        ...
    print(sniffer.report())
"""

from ._core import (
    NPlusOneError,
    NPlusOneSniffer,
    Violation,
    catch_n_plus_one,
    fingerprint_sql,
)

__version__ = "0.1.0"

__all__ = [
    "catch_n_plus_one",
    "NPlusOneSniffer",
    "Violation",
    "NPlusOneError",
    "fingerprint_sql",
    "__version__",
]
