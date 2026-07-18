"""Pytest integration for n-plus-one-sniffer.

Bind the sniffer to your engine by defining an ``nplusone_engine`` fixture that
returns the SQLAlchemy engine (sync ``Engine`` or ``AsyncEngine``) you want
watched::

    import pytest
    from myapp.db import engine

    @pytest.fixture
    def nplusone_engine():
        return engine

Then either request the ``n_plus_one`` fixture to inspect findings yourself, or
mark a test with ``@pytest.mark.no_n_plus_one`` to make it fail automatically
when an N+1 pattern is detected.
"""

from __future__ import annotations

import pytest

from ._core import catch_n_plus_one

_DEFAULT_THRESHOLD = 3


def pytest_addoption(parser):
    group = parser.getgroup("n-plus-one-sniffer")
    group.addoption(
        "--n-plus-one-threshold",
        action="store",
        type=int,
        default=None,
        dest="n_plus_one_threshold",
        help=(
            "Number of duplicate queries tolerated before a fingerprint is "
            "flagged as a suspected N+1 (default: 3)."
        ),
    )
    parser.addini(
        "n_plus_one_threshold",
        help="Default duplicate-query threshold for n-plus-one-sniffer.",
        default=None,
    )


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "no_n_plus_one(threshold=3): fail the test if an N+1 query pattern is "
        "detected. Requires an 'nplusone_engine' fixture.",
    )


def _resolve_threshold(request, override=None) -> int:
    if override is not None:
        return int(override)
    cli = request.config.getoption("n_plus_one_threshold")
    if cli is not None:
        return int(cli)
    ini = request.config.getini("n_plus_one_threshold")
    if ini not in (None, ""):
        return int(ini)
    return _DEFAULT_THRESHOLD


@pytest.fixture
def n_plus_one(request):
    """Yield an active :class:`NPlusOneSniffer` bound to ``nplusone_engine``.

    Inspect ``sniffer.violations`` / ``sniffer.report()`` after the block.
    """
    engine = request.getfixturevalue("nplusone_engine")
    threshold = _resolve_threshold(request)
    with catch_n_plus_one(engine, threshold=threshold) as sniffer:
        yield sniffer


_SNIFFER_ATTR = "_nplusone_marker_sniffer"


@pytest.fixture(autouse=True)
def _no_n_plus_one_guard(request):
    """Start a sniffer for tests carrying ``@pytest.mark.no_n_plus_one``.

    The pass/fail decision is made in :func:`pytest_runtest_call` so that a
    detected N+1 is reported as a test *failure*, not a teardown *error*.
    """
    marker = request.node.get_closest_marker("no_n_plus_one")
    if marker is None:
        yield
        return

    override = marker.kwargs.get("threshold")
    threshold = _resolve_threshold(request, override=override)
    engine = request.getfixturevalue("nplusone_engine")
    sniffer = catch_n_plus_one(engine, threshold=threshold).start()
    setattr(request.node, _SNIFFER_ATTR, sniffer)
    try:
        yield
    finally:
        sniffer.stop()  # detaches the listener; finalises violations


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """Fail the call phase if a ``no_n_plus_one`` test tripped the sniffer."""
    res = yield  # runs the test; re-raises if the test itself failed
    sniffer = getattr(item, _SNIFFER_ATTR, None)
    if sniffer is not None:
        # Listener is still attached here; _finalize just reads live counts.
        sniffer._finalize()
        if sniffer.violations:
            pytest.fail(sniffer.report(), pytrace=False)
    return res
