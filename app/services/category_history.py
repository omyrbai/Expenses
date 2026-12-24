
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import Expense, Category


def find_category_from_history(
    db: Session,
    reason: str,
    transaction_type: str,
) -> dict:

    reason = reason.strip()

    if not reason:
        return {
            "category": None,
            "unit": None,
        }

    query = db.query(Expense).filter(
        Expense.reason == reason,
    )

    if transaction_type == "outcome":
        query = query.filter(Expense.outcome.is_not(None))
    else:
        query = query.filter(Expense.income.is_not(None))

    records = query.all()

    # Find the most common category among categorized records.
    categorized_records = [
        record for record in records
        if record.category_id is not None
    ]

    category_result = None

    if categorized_records:
        category_counts = {}

        for record in categorized_records:
            category_counts[record.category_id] = (
                category_counts.get(record.category_id, 0) + 1
            )

        best_category_id = max(
            category_counts,
            key=category_counts.get,
        )

        confidence = (
            category_counts[best_category_id]
            / len(categorized_records)
        )

        if confidence >= 0.8:
            category = db.get(Category, best_category_id)

            if category and category.is_active:
                category_result = {
                    "id": category.id,
                    "name": category.name,
                    "confidence": confidence,
                    "matches": category_counts[best_category_id],
                    "total": len(categorized_records),
                }

    # Find the most common unit among records with a unit.
    unit_records = [
        record for record in records
        if record.unit
    ]

    unit_result = None

    if unit_records:
        unit_counts = {}

        for record in unit_records:
            normalized_unit = record.unit.strip().casefold()

            if normalized_unit:
                unit_counts[normalized_unit] = (
                    unit_counts.get(normalized_unit, 0) + 1
                )

        if unit_counts:
            best_unit = max(
                unit_counts,
                key=unit_counts.get,
            )

            confidence = (
                unit_counts[best_unit]
                / sum(unit_counts.values())
            )

            if confidence >= 0.8:
                unit_result = {
                    "value": best_unit,
                    "confidence": confidence,
                    "matches": unit_counts[best_unit],
                    "total": sum(unit_counts.values()),
                }

    return {
        "category": category_result,
        "unit": unit_result,
    }
