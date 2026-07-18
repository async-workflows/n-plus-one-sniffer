"""Exercise the pytest plugin end-to-end with the ``pytester`` fixture."""

from __future__ import annotations

_USER_CONFTEST = '''
import pytest
from sqlalchemy import ForeignKey, String, create_engine
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, mapped_column, relationship, Session,
)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    addresses = relationship("Address", back_populates="user")


class Address(Base):
    __tablename__ = "addresses"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(120))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    user = relationship("User", back_populates="addresses")


@pytest.fixture
def nplusone_engine():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        for i in range(5):
            s.add(User(name=f"u{i}", addresses=[Address(email="a"), Address(email="b")]))
        s.commit()
    return engine
'''

_TEST_FILE = '''
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from conftest import User


@pytest.mark.no_n_plus_one
def test_lazy_loop_fails(nplusone_engine):
    with Session(nplusone_engine) as s:
        for user in s.scalars(select(User)).all():
            _ = list(user.addresses)


@pytest.mark.no_n_plus_one
def test_eager_passes(nplusone_engine):
    with Session(nplusone_engine) as s:
        stmt = select(User).options(selectinload(User.addresses))
        for user in s.scalars(stmt).all():
            _ = list(user.addresses)


def test_fixture_reports(n_plus_one, nplusone_engine):
    with Session(nplusone_engine) as s:
        for user in s.scalars(select(User)).all():
            _ = list(user.addresses)
'''


def test_marker_and_fixture(pytester):
    pytester.makeconftest(_USER_CONFTEST)
    pytester.makepyfile(test_generated=_TEST_FILE)
    result = pytester.runpytest()
    # marker: lazy fails, eager passes; fixture test passes (it only inspects).
    result.assert_outcomes(passed=2, failed=1)
    result.stdout.fnmatch_lines(["*selectinload*"])


def test_threshold_option_suppresses(pytester):
    pytester.makeconftest(_USER_CONFTEST)
    pytester.makepyfile(
        test_thresh='''
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from conftest import User


@pytest.mark.no_n_plus_one
def test_lazy_loop(nplusone_engine):
    with Session(nplusone_engine) as s:
        for user in s.scalars(select(User)).all():
            _ = list(user.addresses)
'''
    )
    # 5 lazy loads; a threshold of 10 must not flag them.
    result = pytester.runpytest("--n-plus-one-threshold=10")
    result.assert_outcomes(passed=1)


def test_marker_threshold_kwarg(pytester):
    pytester.makeconftest(_USER_CONFTEST)
    pytester.makepyfile(
        test_kwarg='''
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from conftest import User


@pytest.mark.no_n_plus_one(threshold=99)
def test_lazy_loop(nplusone_engine):
    with Session(nplusone_engine) as s:
        for user in s.scalars(select(User)).all():
            _ = list(user.addresses)
'''
    )
    result = pytester.runpytest()
    result.assert_outcomes(passed=1)
