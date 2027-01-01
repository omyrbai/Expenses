
import html
from datetime import date, datetime
from zoneinfo import ZoneInfo
from decimal import Decimal, ROUND_HALF_UP

from fastapi import (
    APIRouter,
    Depends,
    Query,
    Header,
    HTTPException,
    Request,
    UploadFile,
    File,
    BackgroundTasks,
)
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy import func

from app.db.database import get_db
from app.db.models import User, Identity, Expense, Category, CategoryAlias, Tag, CashRegister
from app.schemas import (
    ExpenseCreate,
    ExpenseUpdate,
    ExpenseOut,
    ExpenseListItem,
    CategoryCreate,
    CategoryOut,
    CashRegisterCreate,
    CashRegisterOut,
    CashRegisterBalance,
    CategorySuggestRequest,
    CategorySuggestResponse,
    CategorySummaryItem,
    CategoryDetailSummary,
    TagListItem,
)
from app.services.telegram_auth import get_current_user, get_current_identity
from app.services.bot import handle_update, notify_recipients
from app.services.ai_receipt import extract_receipt
from app.services.ai_category import suggest_category_and_unit
from app.services.category_history import find_category_from_history
from app.core.config import settings


router = APIRouter(prefix="/api")


def auth_identity(
    db: Session = Depends(get_db),
    x_telegram_init_data: str | None = Header(default=None),
) -> Identity:
    return get_current_identity(db, x_telegram_init_data)


def auth(identity: Identity = Depends(auth_identity)) -> User:
    return identity.user

def get_notification_recipients(
    db: Session,
    actor_user_id: int,
) -> list[int]:
    rows = (
        db.query(Identity.telegram_id)
        .join(User, Identity.user_id == User.id)
        .filter(
            Identity.is_active.is_(True),
            User.is_active.is_(True),
            Identity.user_id != actor_user_id,
        )
        .all()
    )

    return [row[0] for row in rows]


@router.get("/health")
def health():
    return {"status": "ok", "app": settings.app_name}


@router.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    if (
            not settings.telegram_webhook_secret
            or x_telegram_bot_api_secret_token != settings.telegram_webhook_secret
    ):
        raise HTTPException(403, "Invalid webhook secret.")

    await handle_update(await request.json(), db)

    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(auth)):
    return {
        "id": user.id,
        "fullname": user.fullname,
        "role": user.role,
    }

@router.get("/cash-registers", response_model=list[CashRegisterOut])
def cash_registers(
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    return (
        db.query(CashRegister)
        .filter(CashRegister.is_active.is_(True))
        .order_by(CashRegister.name)
        .all()
    )


@router.post("/cash-registers", response_model=CashRegisterOut)
def add_cash_register(
    data: CashRegisterCreate,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    if data.owner_id is not None:
        owner = db.get(User, data.owner_id)

        if not owner:
            raise HTTPException(400, "Cash register owner does not exist.")
    obj = CashRegister(
        name=data.name.strip(),
        currency_code=data.currency_code.upper(),
        owner_id=data.owner_id,
    )

    db.add(obj)
    db.commit()
    db.refresh(obj)

    return obj


@router.get(
    "/cash-registers/balances",
    response_model=list[CashRegisterBalance],
)
def cash_register_balances(
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    today = datetime.now(ZoneInfo("Asia/Tashkent")).date()
    month_start = today.replace(day=1)

    month_income = (
        func.coalesce(func.sum(Expense.income), 0)
    )

    month_outcome = (
        func.coalesce(func.sum(Expense.outcome), 0)
    )

    month_records = (
        db.query(
            Expense.cash_register_id.label("cash_register_id"),
            month_income.label("income"),
            month_outcome.label("outcome"),
            func.count(Expense.id).label("record_count"),
        )
        .filter(Expense.expense_date >= month_start)
        .filter(Expense.expense_date <= today)
        .group_by(Expense.cash_register_id)
        .subquery()
    )

    all_time_records = (
        db.query(
            Expense.cash_register_id.label("cash_register_id"),
            func.coalesce(func.sum(Expense.income), 0).label("income"),
            func.coalesce(func.sum(Expense.outcome), 0).label("outcome"),
        )
        .group_by(Expense.cash_register_id)
        .subquery()
    )

    results = (
        db.query(
            CashRegister,
            User.fullname.label("owner_name"),
            func.coalesce(month_records.c.income, 0).label("month_income"),
            func.coalesce(month_records.c.outcome, 0).label("month_outcome"),
            func.coalesce(month_records.c.record_count, 0).label("record_count"),
            func.coalesce(all_time_records.c.income, 0).label("all_income"),
            func.coalesce(all_time_records.c.outcome, 0).label("all_outcome"),
        )
        .outerjoin(User, CashRegister.owner_id == User.id)
        .outerjoin(
            month_records,
            month_records.c.cash_register_id == CashRegister.id,
        )
        .outerjoin(
            all_time_records,
            all_time_records.c.cash_register_id == CashRegister.id,
        )
        .filter(CashRegister.is_active.is_(True))
        .order_by(CashRegister.name)
        .all()
    )

    return [
        {
            "id": row.CashRegister.id,
            "name": row.CashRegister.name,
            "currency_code": row.CashRegister.currency_code,
            "owner_id": row.CashRegister.owner_id,
            "owner_name": row.owner_name,
            "record_count": row.record_count,
            "income": row.month_income,
            "outcome": row.month_outcome,
            "balance": row.all_income - row.all_outcome,
        }
        for row in results
    ]


@router.get("/categories", response_model=list[CategoryOut])
def categories(
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    return (
        db.query(Category)
        .filter(Category.is_active.is_(True))
        .order_by(Category.type, Category.name)
        .all()
    )


@router.post(
    "/categories/suggest",
    response_model=CategorySuggestResponse,
)
def category_suggest(
    data: CategorySuggestRequest,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    reason = data.reason.strip()

    if not reason:
        raise HTTPException(400, "Description cannot be empty.")

    # 1. Check transaction history first.
    history_result = find_category_from_history(
        db=db,
        reason=reason,
        transaction_type=data.type,
    )

    history_category = (
        history_result.get("category")
        if history_result else None
    )

    history_unit = (
        history_result.get("unit")
        if history_result else None
    )

    # 2. Define the units supported by the frontend.
    allowed_units = [
        "kg", "g", "litr", "ml", "shtuk",
        "pachka", "korobka", "metr", "cm",
        "m2", "m3", "tonna", "saat", "kún",
    ]

    # 3. Start with reliable history results.
    result = {
        "status": "uncertain",
        "category_id": None,
        "category_name": None,
        "confidence": 0,
        "reason": "",
        "unit": None,
        "unit_confidence": None,
        "category_source": "none",
        "unit_source": "none",
    }

    if history_category:
        result.update({
            "status": "existing",
            "category_id": history_category["id"],
            "category_name": history_category["name"],
            "confidence": history_category["confidence"],
            "reason": "Matched previous transactions.",
            "category_source": "history",
        })

    if history_unit:
        result.update({
            "unit": history_unit["value"],
            "unit_confidence": history_unit["confidence"],
            "unit_source": "history",
        })

    # 4. Use AI only if history could not identify
    # either category or unit reliably.
    if not history_category or not history_unit:

        existing_categories = (
            db.query(Category)
            .filter(
                Category.is_active.is_(True),
                Category.type == data.type,
            )
            .all()
        )

        try:
            ai_result = suggest_category_and_unit(
                reason=reason,
                transaction_type=data.type,
                categories=existing_categories,
                allowed_units=allowed_units,
            )

            # Use AI category only if history did not find one.
            if not history_category:
                result.update({
                    "status": ai_result["status"],
                    "category_id": ai_result.get("category_id"),
                    "category_name": ai_result.get("category_name"),
                    "confidence": ai_result.get("confidence", 0),
                    "reason": ai_result.get("reason", ""),
                    "category_source": "ai",
                })

            # Use AI unit only if history did not find one.
            if not history_unit and ai_result.get("unit"):
                result.update({
                    "unit": ai_result["unit"],
                    "unit_confidence": ai_result.get(
                        "unit_confidence", 0
                    ),
                    "unit_source": "ai",
                })

        except Exception:
            import logging
            logging.exception("Combined AI suggestion failed")

            # Keep any reliable history results.
            if not history_category and not history_unit:
                raise HTTPException(
                    503,
                    "Could not get an AI suggestion.",
                )

    return result

@router.post("/categories", response_model=CategoryOut)
def add_category(
    data: CategoryCreate,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    if data.parent_category_id:
        parent = db.get(Category, data.parent_category_id)

        if not parent or parent.type != data.type:
            raise HTTPException(
                400,
                "Parent category must have the same type.",
            )

    obj = Category(
        name=data.name.strip(),
        type=data.type,
        description=data.description,
        examples=data.examples,
        parent_category_id=data.parent_category_id,
    )

    seen_aliases = set()
    for raw_alias in data.aliases:
        alias = raw_alias.strip()
        normalized = alias.casefold()
        if alias and normalized not in seen_aliases:
            obj.aliases.append(CategoryAlias(
                alias=alias,
                normalized_alias=normalized,
            ))
            seen_aliases.add(normalized)

    db.add(obj)
    db.commit()
    db.refresh(obj)

    return obj


@router.get("/expenses", response_model=list[ExpenseListItem])
def list_expenses(
    start_date: date | None = None,
    end_date: date | None = None,
    kind: str | None = None,
    search: str | None = None,
    cash_register_id: int | None = None,
    category_id: int | None = None,
    created_by: int | None = None,
    tag_id: int | None = None,
    source: str | None = None,
    min_amount: Decimal | None = Query(default=None, ge=0),
    max_amount: Decimal | None = Query(default=None, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    q = (
        db.query(Expense)
        .options(
            joinedload(Expense.cash_register),
            joinedload(Expense.category),
            joinedload(Expense.creator),
            selectinload(Expense.tags),
        )
    )

    if start_date:
        q = q.filter(Expense.expense_date >= start_date)

    if end_date:
        q = q.filter(Expense.expense_date <= end_date)

    if kind == "outcome":
        q = q.filter(Expense.outcome.is_not(None))
    elif kind == "income":
        q = q.filter(Expense.income.is_not(None))
    elif kind not in (None, "all"):
        raise HTTPException(400, "Invalid transaction type.")

    if search:
        q = q.filter(Expense.reason.ilike(f"%{search.strip()}%"))

    if cash_register_id is not None:
        q = q.filter(Expense.cash_register_id == cash_register_id)

    if category_id is not None:
        q = q.filter(Expense.category_id == category_id)

    if created_by is not None:
        q = q.filter(Expense.created_by == created_by)

    if tag_id is not None:
        q = q.filter(Expense.tags.any(Tag.id == tag_id))

    if source is not None:
        if source not in ("manual", "receipt"):
            raise HTTPException(400, "Invalid record source.")
        q = q.filter(Expense.source == source)

    amount = func.coalesce(Expense.outcome, Expense.income)

    if min_amount is not None:
        q = q.filter(amount >= min_amount)

    if max_amount is not None:
        q = q.filter(amount <= max_amount)

    records = (
        q.order_by(
            Expense.expense_date.desc(),
            Expense.expense_time.desc(),
            Expense.id.desc(),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )

    return [
        {
            "id": record.id,
            "expense_date": record.expense_date,
            "expense_time": record.expense_time,
            "income": record.income,
            "outcome": record.outcome,
            "reason": record.reason,
            "quantity": record.quantity,
            "unit": record.unit,
            "unit_price": record.unit_price,
            "cash_register_id": record.cash_register_id,
            "cash_register_name": record.cash_register.name,
            "currency_code": record.cash_register.currency_code,
            "category_id": record.category_id,
            "category_name": (
                record.category.name if record.category else None
            ),
            "category_type": (
                record.category.type if record.category else None
            ),
            "created_by": record.created_by,
            "created_by_name": (
                record.creator.fullname if record.creator else None
            ),
            "tags": record.tags,
            "source": record.source,
        }
        for record in records
    ]


@router.post("/expenses", response_model=ExpenseOut)
def add_expense(
    data: ExpenseCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
    identity: Identity = Depends(auth_identity),
):
    cash = db.get(CashRegister, data.cash_register_id)

    if not cash or not cash.is_active:
        raise HTTPException(400, "Select an active cash register.")

    cat = db.get(Category, data.category_id)
    expected = "outcome" if data.outcome is not None else "income"

    if not cat or cat.type != expected or not cat.is_active:
        raise HTTPException(
            400,
            "Category type does not match record type.",
        )

    values = data.model_dump(exclude={"tags"})
    now = datetime.now(ZoneInfo("Asia/Tashkent"))
    values["expense_date"] = now.date()
    values["expense_time"] = now.time().replace(microsecond=0)
    # Calculate quantity when unit price is provided.
    total_amount = data.outcome if data.outcome is not None else data.income

    if data.unit_price is not None:
        quantity = total_amount / data.unit_price

        values["quantity"] = quantity.quantize(
            Decimal("0.0001"),
            rounding=ROUND_HALF_UP,
        )

    requested_tags = list(data.tags)

    obj = Expense(**values, created_by=user.id)

    # Deduplicate names without treating different tags as the same tag.
    unique_names = {}
    for raw_name in requested_tags:
        name = raw_name.strip()
        if name:
            unique_names.setdefault(name.casefold(), name)

    for name in unique_names.values():
        tag_obj = db.query(Tag).filter(func.lower(Tag.name) == name.lower()).one_or_none()
        if tag_obj is None:
            tag_obj = Tag(name=name)
            db.add(tag_obj)
            db.flush()
        obj.tags.append(tag_obj)

    db.add(obj)
    db.commit()
    db.refresh(obj)
    recipients = get_notification_recipients(
        db,
        user.id,
    )

    if recipients:
        actor_name = html.escape(user.fullname or "A household member")
        reason = html.escape(obj.reason)
        category_name = html.escape(cat.name)
        cash_name = html.escape(cash.name)

        is_income = obj.income is not None
        amount = obj.income if is_income else obj.outcome
        transaction_type = "Income" if is_income else "Outcome"
        currency = html.escape(cash.currency_code)

        message = (
            f"➕ <b>New {transaction_type.lower()} record</b>\n\n"
            f"<b>Added by:</b> {actor_name}\n"
            f"<b>Amount:</b> {amount:,.2f} {currency}\n"
            f"<b>Reason:</b> {reason}\n"
            f"<b>Category:</b> {category_name}\n"
            f"<b>Cash register:</b> {cash_name}\n"
            f"<b>Date:</b> {obj.expense_date}"
        )

        background_tasks.add_task(
            notify_recipients,
            recipients,
            message,
        )

    return obj


@router.post("/expenses/batch", response_model=list[ExpenseOut])
def add_expenses_batch(
    data: list[ExpenseCreate],
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
    identity: Identity = Depends(auth_identity),
):
    if not data:
        raise HTTPException(400, "No records provided.")

    if len(data) > 100:
        raise HTTPException(400, "Maximum 100 records per batch.")

    created_records = []
    notification_lines = []

    total_income = {}
    total_outcome = {}

    try:
        for item in data:
            # Validate cash register
            cash = db.get(CashRegister, item.cash_register_id)

            if not cash or not cash.is_active:
                raise HTTPException(
                    400,
                    f"Invalid or inactive cash register ID: {item.cash_register_id}",
                )

            # Validate category
            cat = db.get(Category, item.category_id)
            expected = "outcome" if item.outcome is not None else "income"

            if not cat or cat.type != expected or not cat.is_active:
                raise HTTPException(
                    400,
                    f"Category does not match record type for: {item.reason}",
                )

            # Create expense record
            values = item.model_dump(exclude={"tags"})
            now = datetime.now(ZoneInfo("Asia/Tashkent"))
            values["expense_date"] = now.date()
            values["expense_time"] = now.time().replace(microsecond=0)
            # Calculate quantity when unit price is provided.
            total_amount = item.outcome if item.outcome is not None else item.income

            if item.unit_price is not None:
                quantity = total_amount / item.unit_price

                values["quantity"] = quantity.quantize(
                    Decimal("0.0001"),
                    rounding=ROUND_HALF_UP,
                )

            requested_tags = list(item.tags)

            obj = Expense(
                **values,
                created_by=user.id,
            )

            # Deduplicate tags
            unique_names = {}

            for raw_name in requested_tags:
                name = raw_name.strip()

                if name:
                    unique_names.setdefault(name.casefold(), name)

            # Find or create tags
            for name in unique_names.values():
                tag_obj = (
                    db.query(Tag)
                    .filter(func.lower(Tag.name) == name.lower())
                    .one_or_none()
                )

                if tag_obj is None:
                    tag_obj = Tag(name=name)
                    db.add(tag_obj)
                    db.flush()

                obj.tags.append(tag_obj)

            db.add(obj)
            created_records.append(obj)
            is_income = obj.income is not None
            amount = obj.income if is_income else obj.outcome
            sign = "➕" if is_income else "➖"

            notification_lines.append(
                f"{sign} <b>{amount:,.2f} "
                f"{html.escape(cash.currency_code)}</b>\n"
                f"{html.escape(obj.reason)}"
            )
            currency_code = cash.currency_code

            if is_income:
                total_income[currency_code] = (
                        total_income.get(currency_code, Decimal("0")) + amount
                )
            else:
                total_outcome[currency_code] = (
                        total_outcome.get(currency_code, Decimal("0")) + amount
                )

        # Save everything together
        db.flush()
        db.commit()

        for obj in created_records:
            db.refresh(obj)

        recipients = get_notification_recipients(
            db,
            user.id,
        )

        if recipients:
            actor_name = html.escape(
                user.fullname or "A household member"
            )

            summary_lines = []

            currencies = sorted(
                set(total_income) | set(total_outcome)
            )

            for currency in currencies:
                income = total_income.get(currency, Decimal("0"))
                outcome = total_outcome.get(currency, Decimal("0"))
                balance = income - outcome

                currency = html.escape(currency)

                summary_lines.append(
                    f"➕{income:,.2f} {currency}"
                )

                summary_lines.append(
                    f"➖{outcome:,.2f} {currency}"
                )

                summary_lines.append(
                    f"💵{balance:+,.2f} {currency}"
                )

            message = (
                    "🟢\n\n"
                    f"👤 <b>{actor_name}</b>\n"
                    f"🧾 {len(created_records)} records\n\n"
                    + "\n\n".join(notification_lines)
                    + "\n\n──────────────\n"
                    + "\n".join(summary_lines)
            )

            background_tasks.add_task(
                notify_recipients,
                recipients,
                message,
            )
        return created_records

    except Exception:
        db.rollback()
        raise


@router.put("/expenses/{expense_id}", response_model=ExpenseOut)
def update_expense(
    expense_id: int,
    data: ExpenseUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
    identity: Identity = Depends(auth_identity),
):
    obj = db.get(Expense, expense_id)

    if not obj:
        raise HTTPException(404, "Record not found.")
    old_currency = obj.cash_register.currency_code
    old_values = {
        "expense_date": obj.expense_date,
        "expense_time": obj.expense_time,
        "income": obj.income,
        "outcome": obj.outcome,
        "reason": obj.reason,
        "quantity": obj.quantity,
        "unit": obj.unit,
        "unit_price": obj.unit_price,
        "cash_register_name": obj.cash_register.name,
        "category_name": obj.category.name,
        "tags": sorted(tag.name for tag in obj.tags),
    }
    fields = data.model_fields_set

    # Determine the effective cash register.
    cash_register_id = (
        data.cash_register_id
        if "cash_register_id" in fields
        else obj.cash_register_id
    )

    cash = db.get(CashRegister, cash_register_id)
    new_currency = cash.currency_code
    if not cash or not cash.is_active:
        raise HTTPException(400, "Select an active cash register.")

    # Determine the effective transaction amounts.
    outcome = (
        data.outcome
        if "outcome" in fields
        else obj.outcome
    )
    income = (
        data.income
        if "income" in fields
        else obj.income
    )

    if (outcome is None) == (income is None):
        raise HTTPException(
            400,
            "The transaction must have exactly one of income or outcome.",
        )

    # Determine and validate the effective category.
    category_id = (
        data.category_id
        if "category_id" in fields
        else obj.category_id
    )

    cat = db.get(Category, category_id)
    expected = "outcome" if outcome is not None else "income"

    category_changed = "category_id" in fields

    if (
            not cat
            or cat.type != expected
            or (category_changed and not cat.is_active)
    ):
        raise HTTPException(
            400,
            "Category type does not match record type or category is inactive.",
        )

    # Prepare only the fields explicitly supplied by the frontend.
    values = data.model_dump(exclude_unset=True, exclude={"tags"})

    # Calculate effective unit price and quantity.
    unit_price = (
        data.unit_price
        if "unit_price" in fields
        else obj.unit_price
    )

    amount = outcome if outcome is not None else income

    if "quantity" not in fields:
        if "unit_price" in fields or (
                "outcome" in fields or "income" in fields
        ):
            if unit_price is not None:
                quantity = amount / unit_price
                values["quantity"] = quantity.quantize(
                    Decimal("0.0001"),
                    rounding=ROUND_HALF_UP,
                )

    # Apply ordinary field changes.
    try:
        # Apply ordinary field changes.
        for field, value in values.items():
            setattr(obj, field, value)

        # Resolve and replace tags only when the frontend supplied them.
        if "tags" in fields:
            requested_tags = data.tags or []
            unique_names = {}

            for raw_name in requested_tags:
                name = raw_name.strip()

                if name:
                    unique_names.setdefault(name.casefold(), name)

            resolved_tags = []

            for name in unique_names.values():
                tag_obj = (
                    db.query(Tag)
                    .filter(func.lower(Tag.name) == name.lower())
                    .one_or_none()
                )

                if tag_obj is None:
                    tag_obj = Tag(name=name)
                    db.add(tag_obj)
                    db.flush()

                resolved_tags.append(tag_obj)

            obj.tags = resolved_tags
        # Collect fields whose values actually changed.
        new_values = {
            "expense_date": obj.expense_date,
            "expense_time": obj.expense_time,
            "income": obj.income,
            "outcome": obj.outcome,
            "reason": obj.reason,
            "quantity": obj.quantity,
            "unit": obj.unit,
            "unit_price": obj.unit_price,
            "cash_register_name": cash.name,
            "category_name": cat.name,
            "tags": sorted(tag.name for tag in obj.tags),
        }

        changed_fields = {
            field: {
                "old": old_values[field],
                "new": new_values[field],
            }
            for field in old_values
            if old_values[field] != new_values[field]
        }
        field_labels = {
            "expense_date": "Date",
            "expense_time": "Time",
            "income": "Income",
            "outcome": "Outcome",
            "reason": "Reason",
            "quantity": "Quantity",
            "unit": "Unit",
            "unit_price": "Unit price",
            "cash_register_name": "Cash register",
            "category_name": "Category",
            "tags": "Tags",
        }

        def format_change_value(field, value, currency_code=None):
            if value is None:
                return "—"

            if field in {"income", "outcome", "unit_price"}:
                formatted = f"{value:,.2f}"
                return f"{formatted} {currency_code}" if currency_code else formatted

            if field == "tags":
                return ", ".join(value) if value else "—"

            if field == "expense_date":
                return value.strftime("%Y-%m-%d")

            if field == "expense_time":
                return value.strftime("%H:%M")

            return str(value)

        db.commit()
        db.refresh(obj)

        if changed_fields:
            recipients = get_notification_recipients(db, user.id)

            if recipients:
                actor_name = html.escape(
                    user.fullname or "A household member"
                )

                change_lines = []

                for field, change in changed_fields.items():
                    label = field_labels.get(field, field)

                    old_value = format_change_value(
                        field,
                        change["old"],
                        old_currency,
                    )
                    new_value = format_change_value(
                        field,
                        change["new"],
                        new_currency,
                    )

                    change_lines.append(
                        f"<b>{html.escape(label)}:</b>\n"
                        f"<s>{html.escape(old_value)}</s> → "
                        f"<b>{html.escape(new_value)}</b>"
                    )

                message = (
                        "🟡\n\n"
                        f"👤 <b>{actor_name}</b>\n"
                        "✏️ Edited a record\n\n"
                        + "\n\n".join(change_lines)
                )

                background_tasks.add_task(
                    notify_recipients,
                    recipients,
                    message,
                )

        return obj

    except Exception:
        db.rollback()
        raise


@router.delete("/expenses/{expense_id}")
def delete_expense(
    expense_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
    identity: Identity = Depends(auth_identity),
):
    obj = db.get(Expense, expense_id)

    if not obj:
        raise HTTPException(404, "Record not found.")
    deleted_record = {
        "date": obj.expense_date,
        "time": obj.expense_time,
        "income": obj.income,
        "outcome": obj.outcome,
        "reason": obj.reason,
        "quantity": obj.quantity,
        "unit": obj.unit,
        "unit_price": obj.unit_price,
        "currency": obj.cash_register.currency_code,
        "cash_register": obj.cash_register.name,
        "category": obj.category.name if obj.category else "—",
        "tags": sorted(tag.name for tag in obj.tags),
    }
    db.delete(obj)
    db.commit()

    recipients = get_notification_recipients(db, user.id)

    if recipients:
        actor_name = html.escape(user.fullname or "A household member")
        reason = html.escape(deleted_record["reason"])
        currency = html.escape(deleted_record["currency"])

        is_income = deleted_record["income"] is not None
        amount = (
            deleted_record["income"]
            if is_income
            else deleted_record["outcome"]
        )
        sign = "➕" if is_income else "➖"
        transaction_type = "Income" if is_income else "Outcome"

        details = [
            f"🔴 <b>Deleted {transaction_type.lower()} record</b>",
            "",
            f"👤 <b>{actor_name}</b>",
            f"{sign} <b>{amount:,.2f} {currency}</b>",
            f"<b>Reason:</b> {reason}",
            f"<b>Date:</b> {deleted_record['date']}",
            f"<b>Category:</b> {html.escape(deleted_record['category'])}",
            f"<b>Cash register:</b> {html.escape(deleted_record['cash_register'])}",
        ]

        if deleted_record["quantity"] is not None:
            quantity = html.escape(str(deleted_record["quantity"]))
            unit = html.escape(deleted_record["unit"] or "")
            details.append(f"<b>Quantity:</b> {quantity} {unit}".strip())

        if deleted_record["unit_price"] is not None:
            details.append(
                f"<b>Unit price:</b> "
                f"{deleted_record['unit_price']:,.2f} {currency}"
            )

        if deleted_record["tags"]:
            tags = html.escape(", ".join(deleted_record["tags"]))
            details.append(f"<b>Tags:</b> {tags}")

        message = "\n".join(details)

        background_tasks.add_task(
            notify_recipients,
            recipients,
            message,
        )

    return {"deleted": True}


@router.get("/summary")
def summary(
    start_date: date | None = None,
    end_date: date | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    q = db.query(
        func.coalesce(func.sum(Expense.outcome), 0),
        func.coalesce(func.sum(Expense.income), 0),
    )

    if start_date:
        q = q.filter(Expense.expense_date >= start_date)

    if end_date:
        q = q.filter(Expense.expense_date <= end_date)

    outcome, income = q.one()

    return {
        "income": str(income),
        "outcome": str(outcome),
        "net": str(income - outcome),
    }


@router.get("/summary/by-member")
def summary_by_member(
    user_ids: list[int] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    q = (
        db.query(
            User.id,
            User.fullname,
            func.coalesce(func.sum(Expense.income), 0).label("income"),
            func.coalesce(func.sum(Expense.outcome), 0).label("outcome"),
        )
        .join(Expense, Expense.created_by == User.id)
    )

    if start_date:
        q = q.filter(Expense.expense_date >= start_date)

    if end_date:
        q = q.filter(Expense.expense_date <= end_date)

    if user_ids:
        q = q.filter(Expense.created_by.in_(user_ids))

    q = q.group_by(User.id, User.fullname).order_by(User.fullname)

    results = q.all()

    return [
        {
            "user_id": row.id,
            "fullname": row.fullname,
            "income": str(row.income),
            "outcome": str(row.outcome),
            "net": str(row.income - row.outcome),
        }
        for row in results
    ]


@router.get(
    "/summary/by-category",
    response_model=list[CategorySummaryItem],
)
def summary_by_category(
    start_date: date | None = None,
    end_date: date | None = None,
    kind: str = "all",
    user_ids: list[int] | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    if kind not in ("all", "income", "outcome"):
        raise HTTPException(400, "Invalid transaction type.")

    q = (
        db.query(
            Expense.category_id.label("category_id"),
            Category.name.label("category_name"),
            Category.type.label("category_type"),
            func.coalesce(func.sum(Expense.income), 0).label("income"),
            func.coalesce(func.sum(Expense.outcome), 0).label("outcome"),
            func.count(Expense.id).label("record_count"),
        )
        .join(Category, Expense.category_id == Category.id)
        .join(User, Expense.created_by == User.id)
    )

    if start_date:
        q = q.filter(Expense.expense_date >= start_date)

    if end_date:
        q = q.filter(Expense.expense_date <= end_date)

    if user_ids:
        q = q.filter(Expense.created_by.in_(user_ids))

    if kind == "income":
        q = q.filter(Expense.income.is_not(None))
    elif kind == "outcome":
        q = q.filter(Expense.outcome.is_not(None))

    q = q.group_by(
        Expense.category_id,
        Category.name,
        Category.type,
    )

    results = q.all()

    member_q = (
        db.query(
            Expense.category_id.label("category_id"),
            User.id.label("user_id"),
            User.fullname.label("fullname"),
            func.coalesce(
                func.sum(Expense.income), 0
            ).label("income"),
            func.coalesce(
                func.sum(Expense.outcome), 0
            ).label("outcome"),
        )
        .join(User, Expense.created_by == User.id)
        .join(Category, Expense.category_id == Category.id)
    )

    if start_date:
        member_q = member_q.filter(Expense.expense_date >= start_date)

    if end_date:
        member_q = member_q.filter(Expense.expense_date <= end_date)

    if user_ids:
        member_q = member_q.filter(Expense.created_by.in_(user_ids))

    if kind == "income":
        member_q = member_q.filter(Expense.income.is_not(None))
    elif kind == "outcome":
        member_q = member_q.filter(Expense.outcome.is_not(None))

    member_q = member_q.group_by(
        Expense.category_id,
        User.id,
        User.fullname,
    )

    member_results = member_q.all()

    members_by_category = {}

    for row in member_results:
        members_by_category.setdefault(row.category_id, []).append(
            {
                "user_id": row.user_id,
                "fullname": row.fullname,
                "income": row.income,
                "outcome": row.outcome,
            }
        )

    return [
        {
            "category_id": row.category_id,
            "category_name": row.category_name,
            "category_type": row.category_type,
            "income": row.income,
            "outcome": row.outcome,
            "record_count": row.record_count,
            "total": row.income if kind == "income" else (
                row.outcome if kind == "outcome" else row.income + row.outcome
            ),
            "members": members_by_category.get(row.category_id, []),
        }
        for row in results
    ]


@router.get(
    "/categories/{category_id}/summary",
    response_model=CategoryDetailSummary,
)
def category_detail_summary(
    category_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    category = db.query(Category).filter(
        Category.id == category_id
    ).first()

    if not category:
        raise HTTPException(404, "Category not found.")

    # Collect this category and all its descendants.
    descendant_ids = {category.id}
    current_ids = {category.id}

    while current_ids:
        children = (
            db.query(Category.id)
            .filter(Category.parent_category_id.in_(current_ids))
            .all()
        )

        current_ids = {
            row.id for row in children
        } - descendant_ids

        descendant_ids.update(current_ids)

    # Calculate direct and total amounts.
    def get_totals(category_ids):
        row = (
            db.query(
                func.count(Expense.id).label("record_count"),
                func.coalesce(func.sum(Expense.income), 0).label("income"),
                func.coalesce(func.sum(Expense.outcome), 0).label("outcome"),
            )
            .filter(Expense.category_id.in_(category_ids))
            .one()
        )

        return {
            "record_count": row.record_count,
            "income": row.income,
            "outcome": row.outcome,
        }

    direct = get_totals({category.id})
    total = get_totals(descendant_ids)

    # Calculate member totals across this category and descendants.
    member_rows = (
        db.query(
            User.id.label("user_id"),
            User.fullname.label("fullname"),
            func.coalesce(func.sum(Expense.income), 0).label("income"),
            func.coalesce(func.sum(Expense.outcome), 0).label("outcome"),
        )
        .join(Expense, Expense.created_by == User.id)
        .filter(Expense.category_id.in_(descendant_ids))
        .group_by(User.id, User.fullname)
        .all()
    )

    # Direct children and their direct record counts.
    children = (
        db.query(Category)
        .filter(Category.parent_category_id == category.id)
        .order_by(Category.name)
        .all()
    )

    child_counts = {}

    if children:
        child_rows = (
            db.query(
                Expense.category_id,
                func.count(Expense.id).label("record_count"),
            )
            .filter(
                Expense.category_id.in_([child.id for child in children])
            )
            .group_by(Expense.category_id)
            .all()
        )

        child_counts = {
            row.category_id: row.record_count
            for row in child_rows
        }

    return {
        "category_id": category.id,
        "category_name": category.name,
        "category_type": category.type,
        "description": category.description,
        "examples": category.examples,
        "parent_category_id": category.parent_category_id,
        "parent_category_name": category.parent.name if category.parent else None,
        "created_at": category.created_at,

        "direct_record_count": direct["record_count"],
        "direct_income": direct["income"],
        "direct_outcome": direct["outcome"],

        "total_record_count": total["record_count"],
        "total_income": total["income"],
        "total_outcome": total["outcome"],

        "subcategories": [
            {
                "category_id": child.id,
                "category_name": child.name,
                "category_type": child.type,
                "record_count": child_counts.get(child.id, 0),
            }
            for child in children
        ],

        "members": [
            {
                "user_id": row.user_id,
                "fullname": row.fullname,
                "income": row.income,
                "outcome": row.outcome,
            }
            for row in member_rows
        ],
    }


@router.get("/members")
def get_members(
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    members = (
        db.query(User)
        .filter(User.is_active.is_(True))
        .order_by(User.fullname)
        .all()
    )

    return [
        {
            "id": member.id,
            "fullname": member.fullname,
        }
        for member in members
    ]


@router.post("/receipts/extract")
async def receipt_extract(
    file: UploadFile = File(...),
    user: User = Depends(auth),
):
    raw = await file.read()

    if not raw:
        raise HTTPException(400, "Image is empty.")

    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(
            413,
            "Image must be 10 MB or smaller.",
        )

    return extract_receipt(raw, file.content_type or "")


@router.get("/tags", response_model=list[TagListItem])
def list_tags(
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    results = (
        db.query(
            Tag.id,
            Tag.name,
            func.count(Expense.id.distinct()).label("record_count"),
            func.max(Expense.expense_date).label("last_used_date"),
        )
        .outerjoin(Tag.expenses)
        .group_by(Tag.id, Tag.name)
        .order_by(Tag.name)
        .all()
    )

    return [
        {
            "id": row.id,
            "name": row.name,
            "record_count": row.record_count,
            "last_used_date": row.last_used_date,
        }
        for row in results
    ]