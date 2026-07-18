"""Async-engine detection over aiosqlite.

The sniffer hooks the AsyncEngine's underlying ``sync_engine``, so the same
detection works. We drive the event loop with ``asyncio.run`` to avoid taking a
dependency on pytest-asyncio.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import StaticPool

from n_plus_one_sniffer import catch_n_plus_one

from .models import Address, Base, User, seed


async def _make_engine():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,  # share one in-memory connection
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine) as session:
        await session.run_sync(lambda s: seed(s))
    return engine


async def _run_n_plus_one():
    engine = await _make_engine()
    try:
        with catch_n_plus_one(engine, threshold=3) as sniffer:
            async with AsyncSession(engine) as session:
                users = (await session.scalars(select(User))).all()
                for user in users:
                    # Emit one addresses query per user — the N+1 shape,
                    # expressed explicitly because lazy access is unavailable
                    # under async without awaitable_attrs.
                    result = await session.scalars(
                        select(Address).where(Address.user_id == user.id)
                    )
                    _ = result.all()
        return sniffer
    finally:
        await engine.dispose()


async def _run_clean():
    engine = await _make_engine()
    try:
        with catch_n_plus_one(engine, threshold=3) as sniffer:
            async with AsyncSession(engine) as session:
                stmt = select(User).options(selectinload(User.addresses))
                users = (await session.scalars(stmt)).all()
                for user in users:
                    _ = list(user.addresses)  # already loaded, no query
        return sniffer
    finally:
        await engine.dispose()


def test_async_n_plus_one_detected():
    sniffer = asyncio.run(_run_n_plus_one())
    addr = [v for v in sniffer.violations if v.table == "addresses"]
    assert addr, sniffer.report()
    assert addr[0].count == 5
    assert addr[0].strategy == "selectinload"


def test_async_clean_with_selectinload():
    sniffer = asyncio.run(_run_clean())
    assert sniffer.violations == [], sniffer.report()
