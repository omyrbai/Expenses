from datetime import datetime, date, time
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, Enum,
    ForeignKey, Numeric, String, Table, Text, Time, func, Index,
    UniqueConstraint,
)

from sqlalchemy.dialects.mysql import BIGINT

from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import CHAR

from app.db.database import Base


expense_tags = Table(
    "expense_tags",
    Base.metadata,
    Column("expense_id", BIGINT(unsigned=True), ForeignKey("expenses.id", ondelete="CASCADE", onupdate="CASCADE"),
           primary_key=True),
    Column("tag_id", BIGINT(unsigned=True), ForeignKey("tags.id", ondelete="CASCADE", onupdate="CASCADE"),
           primary_key=True),
    Index("idx_expense_tags_tag", "tag_id"),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        primary_key=True,
        autoincrement=True,
    )
    fullname: Mapped[str | None] = mapped_column(String(150), nullable=True)
    role: Mapped[str] = mapped_column(
        Enum("owner", "admin", "member"),
        default="member",
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.current_timestamp(),
    )

    expenses: Mapped[list["Expense"]] = relationship(back_populates="creator")
    identities: Mapped[list["Identity"]] = relationship(back_populates="user")


class Identity(Base):
    __tablename__ = "identities"

    id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        primary_key=True,
        autoincrement=True,
    )
    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("users.id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.current_timestamp(),
    )

    user: Mapped["User"] = relationship(back_populates="identities")


class CashRegister(Base):
    __tablename__ = "cash_registers"
    __table_args__ = (UniqueConstraint("name", "currency_code", name="uq_cash_registers_name_currency"),)

    id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        primary_key=True,
        autoincrement=True,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    currency_code: Mapped[str] = mapped_column(
        CHAR(3),
        default="UZS",
        nullable=False,
    )
    owner_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("users.id", onupdate="CASCADE"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        Index("idx_categories_parent", "parent_category_id"),
        Index("idx_categories_type", "type"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        primary_key=True,
        autoincrement=True,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    examples: Mapped[str | None] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Enum("outcome", "income"), nullable=False)
    parent_category_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("categories.id", ondelete="SET NULL", onupdate="CASCADE"),
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())

    parent: Mapped["Category | None"] = relationship(remote_side="Category.id", back_populates="children")
    children: Mapped[list["Category"]] = relationship(back_populates="parent")
    aliases: Mapped[list["CategoryAlias"]] = relationship(back_populates="category", cascade="all, delete-orphan")


class CategoryAlias(Base):
    __tablename__ = "category_aliases"
    __table_args__ = (
        UniqueConstraint("category_id", "normalized_alias", name="uq_category_alias"),
        Index("idx_category_alias_normalized", "normalized_alias"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        primary_key=True,
        autoincrement=True,
    )
    category_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("categories.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
    )
    alias: Mapped[str] = mapped_column(String(100), nullable=False)
    normalized_alias: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())

    category: Mapped[Category] = relationship(back_populates="aliases")


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        primary_key=True,
        autoincrement=True,
    )
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())

    expenses: Mapped[list["Expense"]] = relationship(secondary=expense_tags, back_populates="tags")


class Expense(Base):
    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint(
            """
            (
                outcome IS NOT NULL
                AND outcome > 0
                AND income IS NULL
            )
            OR
            (
                income IS NOT NULL
                AND income >= 0
                AND outcome IS NULL
            )
            """,
            name="chk_expenses_amount",
        ),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="chk_expenses_quantity"),
        CheckConstraint("unit_price IS NULL OR unit_price > 0", name="chk_expenses_unit_price"),
        Index("idx_expenses_reason", "reason"),
        Index("idx_expenses_date", "expense_date"),
        Index("idx_expenses_category", "category_id"),
        Index("idx_expenses_cash_register", "cash_register_id"),
        Index("idx_expenses_created_by", "created_by"),
        Index("idx_expenses_source", "source"),
    )

    id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        primary_key=True,
        autoincrement=True,
    )
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    expense_time: Mapped[time | None] = mapped_column(Time)
    outcome: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    income: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    unit: Mapped[str | None] = mapped_column(String(30))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    cash_register_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("cash_registers.id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    category_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("categories.id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    created_by: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("users.id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    source: Mapped[str] = mapped_column(Enum("manual", "receipt"), default="manual", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp(), onupdate=func.current_timestamp())

    creator: Mapped[User] = relationship(back_populates="expenses")
    cash_register: Mapped[CashRegister] = relationship()
    category: Mapped[Category] = relationship()
    tags: Mapped[list[Tag]] = relationship(secondary=expense_tags, back_populates="expenses")
