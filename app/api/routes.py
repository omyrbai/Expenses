
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Request,
    UploadFile,
    File,
)
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.db.database import get_db
from app.db.models import User, Expense, Category, CategoryAlias, Tag, CashRegister
from app.schemas import (
    ExpenseCreate,
    ExpenseUpdate,
    ExpenseOut,
    CategoryCreate,
    CategoryOut,
    CashRegisterCreate,
    CashRegisterOut,
    CategorySuggestRequest,
    CategorySuggestResponse,
)
from app.services.telegram_auth import get_current_user
from app.services.bot import handle_update
from app.services.ai_receipt import extract_receipt
from app.services.ai_category import suggest_category_and_unit
from app.services.category_history import find_category_from_history
from app.core.config import settings


router = APIRouter(prefix="/api")


def auth(
    db: Session = Depends(get_db),
    x_telegram_init_data: str | None = Header(default=None),
):
    return get_current_user(db, x_telegram_init_data)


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
    obj = CashRegister(
        name=data.name.strip(),
        currency_code=data.currency_code.upper(),
    )

    db.add(obj)
    db.commit()
    db.refresh(obj)

    return obj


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


@router.get("/expenses", response_model=list[ExpenseOut])
def expenses(
    start_date: date | None = None,
    end_date: date | None = None,
    kind: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    q = db.query(Expense)

    if start_date:
        q = q.filter(Expense.expense_date >= start_date)

    if end_date:
        q = q.filter(Expense.expense_date <= end_date)

    if kind == "outcome":
        q = q.filter(Expense.outcome.is_not(None))

    if kind == "income":
        q = q.filter(Expense.income.is_not(None))

    return (
        q.order_by(
            Expense.expense_date.desc(),
            Expense.id.desc(),
        )
        .limit(500)
        .all()
    )


@router.post("/expenses", response_model=ExpenseOut)
def add_expense(
    data: ExpenseCreate,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    cash = db.get(CashRegister, data.cash_register_id)

    if not cash or not cash.is_active:
        raise HTTPException(400, "Select an active cash register.")

    if data.category_id:
        cat = db.get(Category, data.category_id)
        expected = "outcome" if data.outcome is not None else "income"

        if not cat or cat.type != expected or not cat.is_active:
            raise HTTPException(
                400,
                "Category type does not match record type.",
            )

    values = data.model_dump(
        exclude={
            "tags",
            "pending_category_name",
            "pending_category_type",
        }
    )

    # Calculate quantity when unit price is provided.
    total_amount = data.outcome if data.outcome is not None else data.income

    if data.unit_price is not None:
        quantity = total_amount / data.unit_price

        values["quantity"] = quantity.quantize(
            Decimal("0.0001"),
            rounding=ROUND_HALF_UP,
        )

    requested_tags = list(data.tags)
    if data.tag:
        requested_tags.append(data.tag)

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

    return obj


@router.post("/expenses/batch", response_model=list[ExpenseOut])
def add_expenses_batch(
    data: list[ExpenseCreate],
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    if not data:
        raise HTTPException(400, "No records provided.")

    if len(data) > 100:
        raise HTTPException(400, "Maximum 100 records per batch.")

    created_records = []

    try:
        for item in data:
            # Validate cash register
            cash = db.get(CashRegister, item.cash_register_id)

            if not cash or not cash.is_active:
                raise HTTPException(
                    400,
                    f"Invalid or inactive cash register ID: {item.cash_register_id}",
                )

            # Resolve AI-suggested new category
            if item.pending_category_name:
                expected_type = (
                    "outcome" if item.outcome is not None else "income"
                )

                if item.pending_category_type != expected_type:
                    raise HTTPException(
                        400,
                        f"Invalid suggested category type for: {item.reason}",
                    )

                category_name = item.pending_category_name.strip()

                if not category_name:
                    raise HTTPException(
                        400,
                        f"Suggested category name cannot be empty for: {item.reason}",
                    )

                if category_name:
                    category = (
                        db.query(Category)
                        .filter(
                            func.lower(Category.name) == category_name.lower(),
                            Category.type == expected_type,
                            Category.is_active.is_(True),
                        )
                        .one_or_none()
                    )

                    if category is None:
                        category = Category(
                            name=category_name,
                            type=expected_type,
                        )
                        db.add(category)
                        db.flush()

                    item.category_id = category.id


            # Validate category
            if item.category_id:
                cat = db.get(Category, item.category_id)
                expected = (
                    "outcome" if item.outcome is not None else "income"
                )

                if not cat or cat.type != expected or not cat.is_active:
                    raise HTTPException(
                        400,
                        f"Category does not match record type for: {item.reason}",
                    )

            # Create expense record
            values = item.model_dump(
                exclude={
                    "tags",
                    "pending_category_name",
                    "pending_category_type",
                }
            )

            # Calculate quantity when unit price is provided.
            total_amount = item.outcome if item.outcome is not None else item.income

            if item.unit_price is not None:
                quantity = total_amount / item.unit_price

                values["quantity"] = quantity.quantize(
                    Decimal("0.0001"),
                    rounding=ROUND_HALF_UP,
                )

            requested_tags = list(item.tags)

            if item.tag:
                requested_tags.append(item.tag)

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

        # Save everything together
        db.flush()
        db.commit()

        for obj in created_records:
            db.refresh(obj)

        return created_records

    except Exception:
        db.rollback()
        raise


@router.put("/expenses/{expense_id}", response_model=ExpenseOut)
def update_expense(
    expense_id: int,
    data: ExpenseUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    obj = db.get(Expense, expense_id)

    if not obj:
        raise HTTPException(404, "Record not found.")

    # Validate cash register.
    cash = db.get(CashRegister, data.cash_register_id)

    if not cash or not cash.is_active:
        raise HTTPException(400, "Select an active cash register.")

    # Validate category.
    if data.category_id:
        cat = db.get(Category, data.category_id)
        expected = "outcome" if data.outcome is not None else "income"

        if not cat or cat.type != expected or not cat.is_active:
            raise HTTPException(
                400,
                "Category type does not match record type.",
            )

    # Prepare updated values.
    values = data.model_dump(exclude={"tags"})

    # Recalculate quantity using the same logic as Add Record.
    total_amount = data.outcome if data.outcome is not None else data.income

    if data.unit_price is not None:
        quantity = total_amount / data.unit_price

        values["quantity"] = quantity.quantize(
            Decimal("0.0001"),
            rounding=ROUND_HALF_UP,
        )

    # Prepare tags.
    requested_tags = list(data.tags)

    if data.tag:
        requested_tags.append(data.tag)

    unique_names = {}

    for raw_name in requested_tags:
        name = raw_name.strip()

        if name:
            unique_names.setdefault(name.casefold(), name)

    try:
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

        # Update record fields.
        # created_by is deliberately not changed.
        for field, value in values.items():
            setattr(obj, field, value)

        # Replace existing tags with the updated tag list.
        obj.tags = resolved_tags

        db.commit()
        db.refresh(obj)

        return obj

    except Exception:
        db.rollback()
        raise


@router.delete("/expenses/{expense_id}")
def delete_expense(
    expense_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(auth),
):
    obj = db.get(Expense, expense_id)

    if not obj:
        raise HTTPException(404, "Record not found.")

    db.delete(obj)
    db.commit()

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
