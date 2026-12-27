"""
Temporary one-time Excel migration helper for Expenses.

Place this file in the project root:
    /var/www/Expenses/import_legacy_data.py

Then add the small integration snippet shown in the accompanying instructions
to app/services/bot.py.

The workbook is downloaded and processed in memory. No Excel file is written
to disk. The parsed transaction rows remain in process memory only until the
owner approves/cancels the import or the application restarts.
"""

from __future__ import annotations

import asyncio
import gc
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from typing import Any

import httpx
from openpyxl import load_workbook
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

MAX_FILE_SIZE = 20 * 1024 * 1024  # 20 MB
SESSION_TTL_SECONDS = 20 * 60
AMOUNT_MULTIPLIER = Decimal("1000")
MONEY_QUANTUM = Decimal("0.01")
QUANTITY_QUANTUM = Decimal("0.0001")

# Only this Telegram-linked household user can run the migration.
# The Telegram identity must resolve to users.id=1 with role='owner'.
AUTHORIZED_OWNER_USER_ID = 1

# Excel worksheet row number, including the header row.
CAMEL_CASE_LAST_ROW = 6396

# In-memory state. It is intentionally lost if the application restarts.
_import_sessions: dict[int, dict[str, Any]] = {}
_pending_imports: dict[int, dict[str, Any]] = {}


@dataclass
class ImportedExpense:
    excel_row: int
    expense_id: int
    expense_date: date
    expense_time: dt_time
    outcome: Decimal | None
    income: Decimal | None
    reason: str
    quantity: Decimal | None
    unit_price: Decimal | None
    cash_register_id: int
    category_id: int | None
    created_by: int
    tag_ids: list[int]


class ImportValidationError(Exception):
    pass


# ---------------------------------------------------------------------------
# Telegram helpers
# ---------------------------------------------------------------------------

def _telegram_api_url(method: str) -> str:
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured.")
    return f"https://api.telegram.org/bot{settings.telegram_bot_token}/{method}"


async def _telegram_call(method: str, payload: dict[str, Any]) -> Any:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(_telegram_api_url(method), json=payload)
        response.raise_for_status()
        body = response.json()

    if not body.get("ok"):
        raise RuntimeError(f"Telegram API error: {body}")

    return body.get("result")


async def _send_message(chat_id: int, message: str) -> None:
    # Telegram text messages have a 4096-character limit.
    for start in range(0, len(message), 3900):
        await _telegram_call(
            "sendMessage",
            {"chat_id": chat_id, "text": message[start:start + 3900]},
        )


async def _download_document_to_memory(file_id: str) -> bytes:
    file_info = await _telegram_call("getFile", {"file_id": file_id})
    file_path = file_info.get("file_path")
    if not file_path:
        raise RuntimeError("Telegram did not return a file path.")

    url = f"https://api.telegram.org/file/bot{settings.telegram_bot_token}/{file_path}"

    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.get(url)
        response.raise_for_status()
        content = response.content

    if len(content) > MAX_FILE_SIZE:
        raise ImportValidationError(
            f"The workbook is too large. Maximum allowed size is "
            f"{MAX_FILE_SIZE // (1024 * 1024)} MB."
        )

    return content


# ---------------------------------------------------------------------------
# Parsing and description cleanup
# ---------------------------------------------------------------------------

def _normalise_header(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").strip().lower())


def _parse_integer(value: Any, field_name: str, excel_row: int,
                   *, optional: bool = False) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if optional:
            return None
        raise ImportValidationError(
            f"Row {excel_row}: {field_name} is empty."
        )

    try:
        number = Decimal(str(value).strip())
        if number != number.to_integral_value():
            raise ValueError
        result = int(number)
    except (InvalidOperation, ValueError, TypeError):
        raise ImportValidationError(
            f"Row {excel_row}: {field_name} must be an integer; got {value!r}."
        )

    if result < 0 or (not optional and result == 0):
        raise ImportValidationError(
            f"Row {excel_row}: {field_name} has an invalid value: {result}."
        )
    return result


def _parse_decimal(value: Any, field_name: str, excel_row: int,
                   *, optional: bool = False) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if optional:
            return None
        raise ImportValidationError(
            f"Row {excel_row}: {field_name} is empty."
        )

    try:
        # Excel numeric cells normally arrive as int/float. Replacing decimal
        # comma also supports text values such as "0,5".
        raw = str(value).strip().replace(",", ".")
        return Decimal(raw)
    except (InvalidOperation, ValueError):
        raise ImportValidationError(
            f"Row {excel_row}: {field_name} is not numeric: {value!r}."
        )


def _parse_date(value: Any, excel_row: int) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ImportValidationError(
        f"Row {excel_row}: Date is invalid: {value!r}."
    )


def _parse_time(value: Any, excel_row: int) -> dt_time:
    if isinstance(value, datetime):
        return value.time().replace(microsecond=0)
    if isinstance(value, dt_time):
        return value.replace(microsecond=0)
    if isinstance(value, timedelta):
        seconds = int(value.total_seconds()) % 86400
        return dt_time(
            hour=seconds // 3600,
            minute=(seconds % 3600) // 60,
            second=seconds % 60,
        )
    if isinstance(value, str):
        try:
            return dt_time.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ImportValidationError(
        f"Row {excel_row}: Time is invalid: {value!r}."
    )


def _parse_tag_ids(value: Any, excel_row: int) -> list[int]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return []

    # Column J may contain "3 6", "3, 6", or a single numeric Excel cell.
    if isinstance(value, (int, float, Decimal)):
        return [_parse_integer(value, "tags", excel_row)]

    tokens = re.findall(r"\d+", str(value))
    residue = re.sub(r"\d+", "", str(value))
    if residue.strip(" ,;\t\r\n"):
        raise ImportValidationError(
            f"Row {excel_row}: tags contains an unexpected value: {value!r}."
        )

    ids: list[int] = []
    for token in tokens:
        tag_id = int(token)
        if tag_id <= 0:
            raise ImportValidationError(
                f"Row {excel_row}: tag IDs must be positive."
            )
        if tag_id not in ids:
            ids.append(tag_id)
    return ids


def _split_camel_case(description: str) -> str:
    """
    Split only clear CamelCase boundaries.
    Example: BuyBookFromFriend -> Buy Book From Friend.
    Lowercase-only strings such as buymilkfromshop are not guessed/split.
    """
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", description)


def _remove_one_tag_occurrence(description: str, tag_name: str) -> str:
    """
    Remove only the first case-insensitive occurrence of tag_name.

    If whitespace exists on both sides, remove the following single whitespace
    character and keep the preceding one. This avoids joining adjacent words.
    If only one side has whitespace, remove that one whitespace character too.
    """
    if not tag_name:
        return description

    match = re.search(re.escape(tag_name), description, flags=re.IGNORECASE)
    if not match:
        return description

    start, end = match.span()
    remove_start, remove_end = start, end

    has_left_space = start > 0 and description[start - 1].isspace()
    has_right_space = end < len(description) and description[end].isspace()

    if has_right_space:
        remove_end += 1
    elif has_left_space:
        remove_start -= 1

    return description[:remove_start] + description[remove_end:]


def _clean_description(
    original: str,
    excel_row: int,
    tag_names: list[str],
) -> str:
    description = original.strip()

    if excel_row <= CAMEL_CASE_LAST_ROW:
        description = _split_camel_case(description)

    # Longer tag names first, so e.g. "car1" is removed before "car".
    for tag_name in sorted(tag_names, key=len, reverse=True):
        description = _remove_one_tag_occurrence(description, tag_name)

    return description.strip()


# ---------------------------------------------------------------------------
# Database validation and workbook preparation
# ---------------------------------------------------------------------------

REQUIRED_HEADERS = {
    "id": "Id",
    "date": "Date",
    "time": "Time",
    "out": "Out",
    "price": "Price",
    "reason": "Reason",
    "unit": "Unit",
    "peopleid": "PeopleID",
    "cashid": "CashID",
    "tags": "tags",
    "categoryid": "CategoryID",
}


def _load_reference_data(db: Session) -> dict[str, dict[int, Any]]:
    users = db.execute(
        text("SELECT id, is_active FROM users")
    ).mappings().all()

    registers = db.execute(
        text("SELECT id, is_active FROM cash_registers")
    ).mappings().all()

    categories = db.execute(
        text("SELECT id, type, is_active FROM categories")
    ).mappings().all()

    tags = db.execute(
        text("SELECT id, name FROM tags")
    ).mappings().all()

    existing_expense_ids = {
        int(row[0])
        for row in db.execute(text("SELECT id FROM expenses")).all()
    }

    return {
        "users": {int(row["id"]): row for row in users},
        "registers": {int(row["id"]): row for row in registers},
        "categories": {int(row["id"]): row for row in categories},
        "tags": {int(row["id"]): row for row in tags},
        "existing_expense_ids": existing_expense_ids,
    }


def _prepare_workbook(file_bytes: bytes, db: Session) -> tuple[list[ImportedExpense], dict[str, Any]]:
    """
    Parse first worksheet only. No file is written to disk.
    The workbook and BytesIO are closed/released before this function returns.
    """
    stream = BytesIO(file_bytes)
    workbook = None
    prepared: list[ImportedExpense] = []
    errors: list[str] = []
    seen_ids: set[int] = set()

    try:
        workbook = load_workbook(
            stream,
            read_only=True,
            data_only=True,
        )

        if not workbook.worksheets:
            raise ImportValidationError("The workbook has no worksheets.")

        worksheet = workbook.worksheets[0]
        rows = worksheet.iter_rows(values_only=True)

        header_row = next(rows, None)
        if not header_row:
            raise ImportValidationError("The first worksheet is empty.")

        header_map: dict[str, int] = {}
        for index, header in enumerate(header_row):
            key = _normalise_header(header)
            if key:
                header_map[key] = index

        missing = [
            display for key, display in REQUIRED_HEADERS.items()
            if key not in header_map
        ]
        if missing:
            raise ImportValidationError(
                "Missing required Excel columns: " + ", ".join(missing)
            )

        refs = _load_reference_data(db)
        tag_name_by_id = {
            tag_id: str(row["name"])
            for tag_id, row in refs["tags"].items()
        }

        def cell(row_values: tuple[Any, ...], key: str) -> Any:
            index = header_map[key]
            return row_values[index] if index < len(row_values) else None

        for excel_row, row_values in enumerate(rows, start=2):
            if not row_values or all(value is None for value in row_values):
                continue

            try:
                expense_id = _parse_integer(cell(row_values, "id"), "Id", excel_row)
                if expense_id in seen_ids:
                    raise ImportValidationError(
                        f"Row {excel_row}: duplicate Id {expense_id} inside workbook."
                    )
                if expense_id in refs["existing_expense_ids"]:
                    raise ImportValidationError(
                        f"Row {excel_row}: expenses.id={expense_id} already exists."
                    )
                seen_ids.add(expense_id)

                expense_date = _parse_date(cell(row_values, "date"), excel_row)
                expense_time = _parse_time(cell(row_values, "time"), excel_row)

                old_out = _parse_decimal(cell(row_values, "out"), "Out", excel_row)
                assert old_out is not None

                # Out < 0 => outcome; Out >= 0 => income.
                if old_out < 0:
                    outcome = (abs(old_out) * AMOUNT_MULTIPLIER).quantize(
                        MONEY_QUANTUM, rounding=ROUND_HALF_UP
                    )
                    income = None
                    transaction_type = "outcome"
                else:
                    outcome = None
                    income = (old_out * AMOUNT_MULTIPLIER).quantize(
                        MONEY_QUANTUM, rounding=ROUND_HALF_UP
                    )
                    transaction_type = "income"

                old_price = _parse_decimal(
                    cell(row_values, "price"), "Price", excel_row, optional=True
                )
                unit_price = None
                if old_price is not None:
                    if old_price <= 0:
                        raise ImportValidationError(
                            f"Row {excel_row}: Price must be greater than zero when supplied."
                        )
                    unit_price = (old_price * AMOUNT_MULTIPLIER).quantize(
                        MONEY_QUANTUM, rounding=ROUND_HALF_UP
                    )

                old_quantity = _parse_decimal(
                    cell(row_values, "unit"), "Unit", excel_row, optional=True
                )
                quantity = None
                if old_quantity is not None:
                    if old_quantity <= 0:
                        raise ImportValidationError(
                            f"Row {excel_row}: Unit/quantity must be greater than zero when supplied."
                        )
                    quantity = old_quantity.quantize(
                        QUANTITY_QUANTUM, rounding=ROUND_HALF_UP
                    )

                original_reason = cell(row_values, "reason")
                if original_reason is None or not str(original_reason).strip():
                    raise ImportValidationError(
                        f"Row {excel_row}: Reason is empty."
                    )
                reason = str(original_reason)

                created_by = _parse_integer(
                    cell(row_values, "peopleid"), "PeopleID", excel_row
                )
                user = refs["users"].get(created_by)
                if not user or not bool(user["is_active"]):
                    raise ImportValidationError(
                        f"Row {excel_row}: PeopleID {created_by} does not refer to an active user."
                    )

                cash_register_id = _parse_integer(
                    cell(row_values, "cashid"), "CashID", excel_row
                )
                register = refs["registers"].get(cash_register_id)
                if not register or not bool(register["is_active"]):
                    raise ImportValidationError(
                        f"Row {excel_row}: CashID {cash_register_id} does not refer to an active cash register."
                    )

                category_id = _parse_integer(
                    cell(row_values, "categoryid"),
                    "CategoryID",
                    excel_row,
                    optional=True,
                )
                if category_id is not None:
                    category = refs["categories"].get(category_id)
                    if not category or not bool(category["is_active"]):
                        raise ImportValidationError(
                            f"Row {excel_row}: CategoryID {category_id} does not refer to an active category."
                        )
                    if category["type"] != transaction_type:
                        raise ImportValidationError(
                            f"Row {excel_row}: CategoryID {category_id} is "
                            f"{category['type']}, but this transaction is {transaction_type}."
                        )

                tag_ids = _parse_tag_ids(cell(row_values, "tags"), excel_row)
                missing_tag_ids = [
                    tag_id for tag_id in tag_ids
                    if tag_id not in tag_name_by_id
                ]
                if missing_tag_ids:
                    raise ImportValidationError(
                        f"Row {excel_row}: unknown tag IDs: {missing_tag_ids}."
                    )

                tag_names = [tag_name_by_id[tag_id] for tag_id in tag_ids]
                cleaned_reason = _clean_description(
                    reason,
                    excel_row,
                    tag_names,
                )

                if not cleaned_reason:
                    raise ImportValidationError(
                        f"Row {excel_row}: description became empty after tag removal."
                    )
                if len(cleaned_reason) > 255:
                    raise ImportValidationError(
                        f"Row {excel_row}: cleaned description exceeds 255 characters."
                    )

                prepared.append(
                    ImportedExpense(
                        excel_row=excel_row,
                        expense_id=expense_id,
                        expense_date=expense_date,
                        expense_time=expense_time,
                        outcome=outcome,
                        income=income,
                        reason=cleaned_reason,
                        quantity=quantity,
                        unit_price=unit_price,
                        cash_register_id=cash_register_id,
                        category_id=category_id,
                        created_by=created_by,
                        tag_ids=tag_ids,
                    )
                )

            except ImportValidationError as exc:
                errors.append(str(exc))
            except Exception as exc:
                errors.append(
                    f"Row {excel_row}: unexpected validation error: {exc}"
                )

        if errors:
            # All-or-nothing policy: do not allow approval if any row is invalid.
            raise ImportValidationError(
                f"Validation found {len(errors)} error(s).\n"
                + "\n".join(errors[:40])
                + (
                    f"\n... and {len(errors) - 40} more error(s)."
                    if len(errors) > 40 else ""
                )
            )

        if not prepared:
            raise ImportValidationError("No transaction rows were found.")

        summary = {
            "rows": len(prepared),
            "first_id": min(item.expense_id for item in prepared),
            "last_id": max(item.expense_id for item in prepared),
            "outcome_total": sum(
                (item.outcome or Decimal("0")) for item in prepared
            ),
            "income_total": sum(
                (item.income or Decimal("0")) for item in prepared
            ),
            "tag_links": sum(len(item.tag_ids) for item in prepared),
        }

        return prepared, summary

    finally:
        if workbook is not None:
            workbook.close()
        stream.close()
        del workbook
        del stream
        gc.collect()


# ---------------------------------------------------------------------------
# Database insertion
# ---------------------------------------------------------------------------

def _insert_prepared_rows(db: Session, rows: list[ImportedExpense]) -> None:
    """
    Insert all transactions and their tag links in one DB transaction.
    Any failure rolls back the complete migration.
    """
    insert_expense = text("""
        INSERT INTO expenses (
            id,
            expense_date,
            expense_time,
            outcome,
            income,
            reason,
            tag,
            quantity,
            unit,
            unit_price,
            cash_register_id,
            category_id,
            created_by,
            source
        )
        VALUES (
            :id,
            :expense_date,
            :expense_time,
            :outcome,
            :income,
            :reason,
            NULL,
            :quantity,
            NULL,
            :unit_price,
            :cash_register_id,
            :category_id,
            :created_by,
            'manual'
        )
    """)

    insert_expense_tag = text("""
        INSERT INTO expense_tags (expense_id, tag_id)
        VALUES (:expense_id, :tag_id)
    """)

    # The webhook request may already have opened a read transaction.
    # End that read transaction before starting the all-or-nothing write.
    db.rollback()

    with db.begin():
        for item in rows:
            db.execute(
                insert_expense,
                {
                    "id": item.expense_id,
                    "expense_date": item.expense_date,
                    "expense_time": item.expense_time,
                    "outcome": item.outcome,
                    "income": item.income,
                    "reason": item.reason,
                    "quantity": item.quantity,
                    "unit_price": item.unit_price,
                    "cash_register_id": item.cash_register_id,
                    "category_id": item.category_id,
                    "created_by": item.created_by,
                },
            )

            for tag_id in item.tag_ids:
                db.execute(
                    insert_expense_tag,
                    {
                        "expense_id": item.expense_id,
                        "tag_id": tag_id,
                    },
                )


# ---------------------------------------------------------------------------
# Import command handler
# ---------------------------------------------------------------------------

def _is_private_message(message: dict[str, Any]) -> bool:
    return message.get("chat", {}).get("type") == "private"


def _get_command(text_value: str) -> str:
    first = (text_value or "").strip().split(maxsplit=1)[0].lower()
    return first.split("@", 1)[0]


def _authorize_owner(db: Session, telegram_id: int) -> bool:
    from app.db.models import Identity

    identity = (
        db.query(Identity)
        .filter(
            Identity.telegram_id == telegram_id,
            Identity.is_active.is_(True),
        )
        .first()
    )
    if not identity or not identity.user:
        return False

    return (
        identity.user.is_active
        and identity.user.id == AUTHORIZED_OWNER_USER_ID
        and identity.user.role == "owner"
    )


async def handle_import_update(update: dict[str, Any], db: Session) -> bool:
    """
    Call this before the existing /start handling in app/services/bot.py.

    Returns True if this module consumed the update; otherwise False.
    """
    message = update.get("message")
    if not message or not _is_private_message(message):
        return False

    sender = message.get("from") or {}
    telegram_id = sender.get("id")
    chat_id = message.get("chat", {}).get("id")

    if not telegram_id or not chat_id:
        return False

    message_text = message.get("text", "") or ""

    # Import commands are restricted to the active owner identity.
    if message_text.startswith("/import") or message_text.startswith("/approve") or message_text.startswith("/cancel"):
        if not _authorize_owner(db, int(telegram_id)):
            await _send_message(chat_id, "You are not authorized to run data migration.")
            return True

        command = _get_command(message_text)

        if command == "/import":
            _pending_imports.pop(int(telegram_id), None)
            _import_sessions[int(telegram_id)] = {
                "chat_id": int(chat_id),
                "status": "awaiting_file",
                "started_at": time.monotonic(),
            }
            await _send_message(
                chat_id,
                "Import mode activated.\n"
                "Please send the .xlsx workbook as a Telegram document.\n"
                "The file will be processed in memory and will not be saved on the server.",
            )
            return True

        if command == "/cancel":
            _import_sessions.pop(int(telegram_id), None)
            _pending_imports.pop(int(telegram_id), None)
            await _send_message(chat_id, "Import session cancelled. No records were imported.")
            return True

        if command == "/approve":
            pending = _pending_imports.get(int(telegram_id))
            if not pending:
                await _send_message(chat_id, "There is no validated import waiting for approval.")
                return True

            if time.monotonic() - pending["created_at"] > SESSION_TTL_SECONDS:
                _pending_imports.pop(int(telegram_id), None)
                _import_sessions.pop(int(telegram_id), None)
                await _send_message(chat_id, "The import preview expired. Send /import and upload the workbook again.")
                return True

            try:
                _insert_prepared_rows(db, pending["rows"])
                summary = pending["summary"]
                _pending_imports.pop(int(telegram_id), None)
                _import_sessions.pop(int(telegram_id), None)

                await _send_message(
                    chat_id,
                    "Import completed successfully.\n\n"
                    f"Imported records: {summary['rows']:,}\n"
                    f"Outcome total: {summary['outcome_total']:,.2f}\n"
                    f"Income total: {summary['income_total']:,.2f}\n"
                    f"Tag links created: {summary['tag_links']:,}\n\n"
                    "All transactions were inserted in one database transaction.",
                )
            except Exception as exc:
                db.rollback()
                await _send_message(
                    chat_id,
                    "Import failed. The database transaction was rolled back.\n"
                    f"Error: {str(exc)[:1500]}",
                )
            return True

    # Handle an uploaded workbook only when this owner has started import mode.
    session_state = _import_sessions.get(int(telegram_id))
    if not session_state:
        return False

    if time.monotonic() - session_state["started_at"] > SESSION_TTL_SECONDS:
        _import_sessions.pop(int(telegram_id), None)
        _pending_imports.pop(int(telegram_id), None)
        await _send_message(chat_id, "Import session expired. Send /import to start again.")
        return True

    document = message.get("document")
    if not document:
        if message_text:
            await _send_message(chat_id, "Please send the Excel workbook as a document, or send /cancel.")
            return True
        return False

    filename = str(document.get("file_name", ""))
    if not filename.lower().endswith(".xlsx"):
        await _send_message(chat_id, "Only .xlsx workbooks are accepted. Please send an .xlsx file.")
        return True

    file_size = int(document.get("file_size") or 0)
    if file_size and file_size > MAX_FILE_SIZE:
        await _send_message(
            chat_id,
            f"The workbook exceeds the {MAX_FILE_SIZE // (1024 * 1024)} MB size limit.",
        )
        return True

    await _send_message(chat_id, "Workbook received. Downloading into memory and validating...")

    file_bytes: bytes | None = None
    prepared_rows: list[ImportedExpense] | None = None

    try:
        file_bytes = await _download_document_to_memory(document["file_id"])
        prepared_rows, summary = _prepare_workbook(file_bytes, db)

        # Keep only parsed transaction data for the approval step.
        # The original workbook bytes are explicitly released.
        _pending_imports[int(telegram_id)] = {
            "rows": prepared_rows,
            "summary": summary,
            "created_at": time.monotonic(),
        }
        _import_sessions[int(telegram_id)]["status"] = "awaiting_approval"

        await _send_message(
            chat_id,
            "Workbook validation completed successfully.\n\n"
            f"Valid records: {summary['rows']:,}\n"
            f"Excel ID range: {summary['first_id']:,} – {summary['last_id']:,}\n"
            f"Outcome total: {summary['outcome_total']:,.2f}\n"
            f"Income total: {summary['income_total']:,.2f}\n"
            f"Tag links: {summary['tag_links']:,}\n\n"
            "No database records have been inserted yet.\n"
            "Review the totals, then send /approve to import or /cancel to stop.",
        )

    except ImportValidationError as exc:
        await _send_message(
            chat_id,
            "Workbook validation failed. Nothing was imported.\n\n"
            + str(exc)[:3500],
        )
        _import_sessions.pop(int(telegram_id), None)

    except Exception as exc:
        await _send_message(
            chat_id,
            "Could not process the workbook. Nothing was imported.\n"
            f"Error: {str(exc)[:1500]}",
        )
        _import_sessions.pop(int(telegram_id), None)

    finally:
        if file_bytes is not None:
            del file_bytes
        if prepared_rows is not None and int(telegram_id) not in _pending_imports:
            del prepared_rows
        gc.collect()

    return True
