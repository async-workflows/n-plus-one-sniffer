"""Sync-engine detection tests over sqlite."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, selectinload

from n_plus_one_sniffer import catch_n_plus_one, fingerprint_sql
from n_plus_one_sniffer._core import NPlusOneError

from .models import Address, Base, User, seed


@pytest.fixture
def engine():
    eng = create_engine("sqlite://")  # in-memory, single shared connection
    Base.metadata.create_all(eng)
    with Session(eng) as session:
        seed(session)
    return eng


def test_fingerprint_collapses_params():
    a = "SELECT addresses.id FROM addresses WHERE addresses.user_id = 1"
    b = "SELECT addresses.id FROM addresses WHERE addresses.user_id = 999"
    assert fingerprint_sql(a) == fingerprint_sql(b)


def test_n_plus_one_detected(engine):
    with catch_n_plus_one(engine, threshold=3) as sniffer:
        with Session(engine) as session:
            users = session.scalars(select(User)).all()
            for user in users:
                # Lazy access — fires one SELECT on addresses per user.
                _ = list(user.addresses)

    assert sniffer.violations, sniffer.report()
    addr = [v for v in sniffer.violations if v.table == "addresses"]
    assert addr, f"expected an addresses violation, got {sniffer.violations}"
    violation = addr[0]
    assert violation.count > 3
    assert violation.count == 5  # one lazy load per seeded user
    assert violation.strategy == "selectinload"
    assert "selectinload" in violation.explanation
    assert violation.origin is not None
    assert "test_sync.py" in violation.origin


def test_clean_with_selectinload(engine):
    with catch_n_plus_one(engine, threshold=3) as sniffer:
        with Session(engine) as session:
            stmt = select(User).options(selectinload(User.addresses))
            users = session.scalars(stmt).all()
            for user in users:
                _ = list(user.addresses)

    assert sniffer.violations == [], sniffer.report()
    assert sniffer.report() == "No N+1 query patterns detected."


def test_raise_on_violation(engine):
    with pytest.raises(NPlusOneError):
        with catch_n_plus_one(engine, threshold=3, raise_on_violation=True):
            with Session(engine) as session:
                for user in session.scalars(select(User)).all():
                    _ = list(user.addresses)


def test_threshold_respected(engine):
    # With a high threshold, 5 executions should not trip the sniffer.
    with catch_n_plus_one(engine, threshold=10) as sniffer:
        with Session(engine) as session:
            for user in session.scalars(select(User)).all():
                _ = list(user.addresses)
    assert sniffer.violations == []
