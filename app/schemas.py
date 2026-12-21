
from datetime import date, time as dt_time, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ExpenseCreate(BaseModel):
    expense_date: date
    expense_time: dt_time | None = None

    outcome: Decimal | None = Field(default=None, gt=0)
    income: Decimal | None = Field(default=None, gt=0)

    reason: str = Field(min_length=1, max_length=255)
    tag: str | None = Field(default=None, max_length=50)

    quantity: Decimal | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=30)
    unit_price: Decimal | None = Field(default=None, gt=0)

    cash_register_id: int
    category_id: int | None = None
    source: Literal["manual", "receipt"] = "manual"

    @model_validator(mode="after")
    def exactly_one_amount(self):
        if (self.outcome is None) == (self.income is None):
            raise ValueError("Provide exactly one of outcome or income.")
        return self


class ExpenseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    expense_date: date
    expense_time: dt_time | None

    outcome: Decimal | None
    income: Decimal | None

    reason: str
    tag: str | None

    quantity: Decimal | None
    unit: str | None
    unit_price: Decimal | None

    cash_register_id: int
    category_id: int | None
    created_by: int
    source: str
    created_at: datetime


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    type: Literal["outcome", "income"]
    parent_category_id: int | None = None


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    type: str
    parent_category_id: int | None
    is_active: bool


class CashRegisterCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    currency_code: str = Field(default="UZS", min_length=3, max_length=3)


class CashRegisterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    currency_code: str
    is_active: bool
