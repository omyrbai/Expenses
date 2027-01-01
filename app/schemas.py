from datetime import date, time as dt_time, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ExpenseCreate(BaseModel):
    expense_date: date | None = None
    expense_time: dt_time | None = None
    outcome: Decimal | None = Field(default=None, gt=0)
    income: Decimal | None = Field(default=None, ge=0)
    reason: str = Field(min_length=1, max_length=255)

    tags: list[str] = Field(default_factory=list)
    quantity: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=4,
    )
    unit: str | None = Field(default=None, max_length=30)
    unit_price: Decimal | None = Field(default=None, gt=0)
    cash_register_id: int
    category_id: int

    source: Literal["manual", "receipt"] = "manual"

    @model_validator(mode="after")
    def exactly_one_amount(self):
        if (self.outcome is None) == (self.income is None):
            raise ValueError("Provide exactly one of outcome or income.")
        return self


class ExpenseUpdate(BaseModel):
    expense_date: date | None = None
    expense_time: dt_time | None = None

    outcome: Decimal | None = Field(default=None, gt=0)
    income: Decimal | None = Field(default=None, ge=0)

    reason: str | None = Field(default=None, min_length=1, max_length=255)

    tags: list[str] | None = None

    quantity: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=4,
    )
    unit: str | None = Field(default=None, max_length=30)
    unit_price: Decimal | None = Field(default=None, gt=0)

    cash_register_id: int | None = None
    category_id: int | None = None
    source: Literal["manual", "receipt"] | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_null_required_fields(cls, data):
        if not isinstance(data, dict):
            return data

        required_if_supplied = {
            "expense_date",
            "reason",
            "cash_register_id",
            "category_id",
            "source",
            "tags",
        }

        for field in required_if_supplied:
            if field in data and data[field] is None:
                raise ValueError(f"{field} cannot be null.")

        return data

    @model_validator(mode="after")
    def validate_amounts(self):
        amount_fields = {"outcome", "income"}

        # If neither amount is supplied, this is a partial update
        # that leaves the existing amount unchanged.
        if not amount_fields.intersection(self.model_fields_set):
            return self

        if (self.outcome is None) == (self.income is None):
            raise ValueError(
                "When changing an amount, provide exactly one of outcome or income."
            )

        return self


class TagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class TagListItem(BaseModel):
    id: int
    name: str
    record_count: int
    last_used_date: date | None

class CategoryMemberSummary(BaseModel):
    user_id: int
    fullname: str
    income: Decimal
    outcome: Decimal


class CategorySummaryItem(BaseModel):
    category_id: int
    category_name: str
    category_type: str

    income: Decimal
    outcome: Decimal
    record_count: int
    total: Decimal
    members: list[CategoryMemberSummary] = Field(default_factory=list)

    direct_record_count: int = 0
    total_record_count: int = 0
    total_income: Decimal = Decimal("0")
    total_outcome: Decimal = Decimal("0")


class CategoryDetailSummary(BaseModel):
    category_id: int
    category_name: str
    description: str | None = None
    examples: str | None = None
    category_type: str
    parent_category_id: int | None
    parent_category_name: str | None
    created_at: datetime

    direct_record_count: int
    direct_income: Decimal
    direct_outcome: Decimal

    total_record_count: int
    total_income: Decimal
    total_outcome: Decimal

    subcategories: list[dict] = Field(default_factory=list)
    members: list[CategoryMemberSummary] = Field(default_factory=list)


class ExpenseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    expense_date: date
    expense_time: dt_time | None
    outcome: Decimal | None
    income: Decimal | None
    reason: str
    tags: list[TagOut]
    quantity: Decimal | None
    unit: str | None
    unit_price: Decimal | None
    cash_register_id: int
    category_id: int
    created_by: int
    source: str
    created_at: datetime


class ExpenseListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    expense_date: date
    expense_time: dt_time | None

    income: Decimal | None
    outcome: Decimal | None
    reason: str

    quantity: Decimal | None
    unit: str | None
    unit_price: Decimal | None

    cash_register_id: int
    cash_register_name: str
    currency_code: str

    category_id: int
    category_name: str
    category_type: str

    created_by: int
    created_by_name: str | None

    tags: list[TagOut]
    source: str


class CategoryAliasCreate(BaseModel):
    alias: str = Field(min_length=1, max_length=100)


class CategoryAliasOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    alias: str
    normalized_alias: str


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    type: Literal["outcome", "income"]
    description: str | None = None
    examples: str | None = None
    aliases: list[str] = Field(default_factory=list)
    parent_category_id: int | None = None


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: str | None
    examples: str | None
    type: str
    parent_category_id: int | None
    is_active: bool
    aliases: list[CategoryAliasOut]


class CashRegisterCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    currency_code: str = Field(default="UZS", min_length=3, max_length=3)
    owner_id: int | None = None

class CashRegisterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    currency_code: str
    owner_id: int | None
    is_active: bool


class CashRegisterBalance(BaseModel):
    id: int
    name: str
    currency_code: str
    owner_id: int | None
    owner_name: str | None
    record_count: int
    income: Decimal
    outcome: Decimal
    balance: Decimal


class CategorySuggestRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=255)
    type: Literal["outcome", "income"]


class CategorySuggestResponse(BaseModel):
    status: Literal["existing", "new", "uncertain"] = "uncertain"
    category_id: int | None = None
    category_name: str | None = None
    confidence: float = 0
    reason: str = ""

    unit: str | None = None
    unit_confidence: float | None = None

    category_source: Literal["history", "ai", "none"] = "none"
    unit_source: Literal["history", "ai", "none"] = "none"