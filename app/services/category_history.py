from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import Expense, Category


def find_category_from_history(
    db: Session,
    reason: str,
    transaction_type: str,
) -> dict | None:

    reason = reason.strip()

    if not reason:
        return None

    query = (
        db.query(
            Category.id,
            Category.name,
            func.count(Expense.id).label("match_count"),
        )
        .join(Expense, Expense.category_id == Category.id)
        .filter(
            Expense.reason == reason,
            Category.type == transaction_type,
            Category.is_active.is_(True),
        )
    )

    if transaction_type == "outcome":
        query = query.filter(Expense.outcome.is_not(None))
    else:
        query = query.filter(Expense.income.is_not(None))

    results = (
        query
        .group_by(Category.id, Category.name)
        .order_by(func.count(Expense.id).desc())
        .all()
    )

    if not results:
        return None

    total_matches = sum(row.match_count for row in results)
    best_match = results[0]

    confidence = best_match.match_count / total_matches

    # Require at least 80% agreement between historical matches.
    if confidence < 0.8:
        return None

    return {
        "status": "existing",
        "category_id": best_match.id,
        "category_name": best_match.name,
        "confidence": confidence,
        "reason": (
            f"Matched {best_match.match_count} of "
            f"{total_matches} previously categorized records."
        ),
    }