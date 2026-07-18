"""Shared parent/child models for the test suite: User -> Address (one-to-many)."""

from __future__ import annotations

from typing import List

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    addresses: Mapped[List["Address"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Address(Base):
    __tablename__ = "addresses"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(120))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    user: Mapped["User"] = relationship(back_populates="addresses")


def seed(session) -> None:
    """Insert 5 users, each with 2 addresses."""
    for i in range(5):
        user = User(
            name=f"user{i}",
            addresses=[
                Address(email=f"user{i}-a@example.com"),
                Address(email=f"user{i}-b@example.com"),
            ],
        )
        session.add(user)
    session.commit()
