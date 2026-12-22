"""Excel (.xlsx) bulk import (development plan 3.4.2): validate the whole file, report
every row error, then import in one transaction, or nothing at all.

- ``read_sheet`` reads the first sheet: a header row, then one record per row. Headers
  are matched to ``Column`` headers (or field names), ignoring case and spaces. Cell
  values are read, never formulas; a formula without a saved value is a row error.
- ``run_import`` creates every row through the module's own service (the same rules
  as the API, audit included), each in a savepoint, inside one transaction. If any row
  fails, or on a dry run, the transaction is rolled back. Errors are keyed like other
  API errors: ``rows[5].sale_price`` (Excel row 5).
- ``build_template`` writes a file with the headers, an example row and a help sheet.

Imports only create records; they never update existing ones.
"""

import io
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils.translation import gettext as _
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError as DRFValidationError

from .exception_handler import flatten_errors
from .exceptions import LedhaError

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ImportFileError(LedhaError):
    """The file itself cannot be used (not .xlsx, too big, wrong headers)."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "invalid_import_file"


class ImportRowsInvalid(LedhaError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "import_rows_invalid"


class CellText(serializers.CharField):
    """A text column whose cells Excel may have stored as numbers (codes, GST rates)."""

    def to_internal_value(self, data):
        if isinstance(data, int | Decimal) and not isinstance(data, bool):
            data = str(data)
        return super().to_internal_value(data)


@dataclass(frozen=True)
class Column:
    field: str
    header: str
    required: bool = False
    example: object = ""
    help: str = ""
    text: bool = False  # format the template column as text (codes with leading zeros)


@dataclass
class SheetRow:
    number: int  # Excel row number, as the user sees it
    values: dict
    errors: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class ImportResult:
    created: int
    dry_run: bool
    errors: dict[str, list[str]]


def _key(text: str) -> str:
    return re.sub(r"[\s_*]+", "", str(text or "")).lower()


def _value(cell_value):
    """Cell value → str, Decimal, bool or date. Never float (rule R2)."""
    if cell_value is None:
        return None
    if isinstance(cell_value, bool):
        return cell_value
    if isinstance(cell_value, float):
        return Decimal(repr(cell_value)) if cell_value != int(cell_value) else int(cell_value)
    if isinstance(cell_value, datetime):
        return cell_value.date()
    if isinstance(cell_value, int | date):
        return cell_value
    text = str(cell_value).strip()
    return text or None


def _open(upload, *, values_only: bool):
    from openpyxl import load_workbook

    upload.seek(0)
    return load_workbook(upload, read_only=True, data_only=values_only)


def read_sheet(upload, columns: Iterable[Column]) -> list[SheetRow]:
    columns = list(columns)
    if upload is None:
        raise ImportFileError(_("Attach an Excel file (.xlsx)."), fields={"file": [_("Required.")]})
    if upload.size > MAX_BYTES:
        raise ImportFileError(
            _("The file is larger than %(mb)s MB. Split it into smaller files.")
            % {"mb": MAX_BYTES // (1024 * 1024)},
            fields={"file": [_("Too large.")]},
        )
    if not str(upload.name).lower().endswith(".xlsx"):
        raise ImportFileError(
            _("Save the file as an Excel workbook (.xlsx) and try again."),
            fields={"file": [_("Not an .xlsx file.")]},
        )
    try:
        values_sheet = _open(upload, values_only=True).worksheets[0]
        formula_sheet = _open(upload, values_only=False).worksheets[0]
        value_rows = values_sheet.iter_rows(values_only=True)
        formula_rows = formula_sheet.iter_rows(values_only=True)
        header = next(value_rows, None)
        next(formula_rows, None)
    except Exception:  # openpyxl raises many kinds of errors for a broken file
        raise ImportFileError(
            _("This file could not be read as an Excel workbook."),
            fields={"file": [_("Unreadable.")]},
        ) from None

    by_key = {}
    for column in columns:
        by_key[_key(column.header)] = column
        by_key[_key(column.field)] = column
    positions: dict[int, Column] = {}
    unknown, seen = [], set()
    for index, title in enumerate(header or ()):
        if title is None or not str(title).strip():
            continue
        column = by_key.get(_key(title))
        if column is None:
            unknown.append(str(title))
        elif column.field in seen:
            unknown.append(_("%(title)s (twice)") % {"title": title})
        else:
            seen.add(column.field)
            positions[index] = column
    missing = [c.header for c in columns if c.required and c.field not in seen]
    if unknown or missing:
        problems = []
        if missing:
            problems.append(_("Missing columns: %(names)s.") % {"names": ", ".join(missing)})
        if unknown:
            problems.append(_("Unknown columns: %(names)s.") % {"names": ", ".join(unknown)})
        raise ImportFileError(
            " ".join(problems) + " " + _("Download the template to see the columns."),
            fields={"file": problems},
        )

    rows: list[SheetRow] = []
    for number, (values, formulas) in enumerate(zip(value_rows, formula_rows, strict=False), 2):
        row = SheetRow(number=number, values={})
        for index, column in positions.items():
            raw = values[index] if index < len(values) else None
            formula = formulas[index] if index < len(formulas) else None
            if raw is None and isinstance(formula, str) and formula.startswith("="):
                row.errors.setdefault(column.field, []).append(
                    _(
                        "This cell has a formula with no saved value. Open the file in Excel, "
                        "save it, and upload again (or paste values)."
                    )
                )
                continue
            value = _value(raw)
            if value is not None:
                row.values[column.field] = value
        if not row.values and not row.errors:
            continue  # empty row
        rows.append(row)
        if len(rows) > MAX_ROWS:
            raise ImportFileError(
                _("At most %(max)s rows per file. Split it into smaller files.")
                % {"max": MAX_ROWS},
                fields={"file": [_("Too many rows.")]},
            )
    if not rows:
        raise ImportFileError(_("The file has no rows to import."), fields={"file": [_("Empty.")]})
    return rows


def _row_errors(exc) -> dict[str, list[str]]:
    if isinstance(exc, DjangoValidationError):
        if hasattr(exc, "error_dict"):
            return {name: list(messages) for name, messages in exc.message_dict.items()}
        return {"": list(exc.messages)}
    if isinstance(exc, DRFValidationError):
        fields, general = flatten_errors(exc.detail)
        return {**fields, **({"": general} if general else {})}
    if exc.fields:
        return {name: [str(m) for m in messages] for name, messages in exc.fields.items()}
    return {"": [str(exc.message)]}


def run_import(rows: list[SheetRow], create_row: Callable[[dict], object], *, dry_run: bool):
    errors: dict[str, list[str]] = {}

    def add(number: int, found: dict[str, list[str]]) -> None:
        for name, messages in found.items():
            key = f"rows[{number}].{name}" if name and name != "__all__" else f"rows[{number}]"
            errors.setdefault(key, []).extend(str(m) for m in messages)

    created = 0
    with transaction.atomic():
        for row in rows:
            if row.errors:
                add(row.number, row.errors)
                continue
            try:
                with transaction.atomic():
                    create_row(row.values)
            except (DjangoValidationError, DRFValidationError, LedhaError) as exc:
                add(row.number, _row_errors(exc))
            else:
                created += 1
        if errors or dry_run:
            transaction.set_rollback(True)
    return ImportResult(created=created, dry_run=dry_run, errors=errors)


def build_template(columns: Iterable[Column], *, sheet_title: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    columns = list(columns)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title
    sheet.append([c.header + (" *" if c.required else "") for c in columns])
    sheet.append([c.example for c in columns])
    for index, column in enumerate(columns, 1):
        sheet.cell(row=1, column=index).font = Font(bold=True)
        letter = sheet.cell(row=1, column=index).column_letter
        sheet.column_dimensions[letter].width = max(14, len(column.header) + 4)
        if column.text:
            for row in range(2, MAX_ROWS + 2):
                sheet.cell(row=row, column=index).number_format = "@"
    sheet.freeze_panes = "A2"

    help_sheet = workbook.create_sheet(_("Help"))
    help_sheet.append([_("Column"), _("Required"), _("What to enter")])
    for cell in help_sheet[1]:
        cell.font = Font(bold=True)
    for column in columns:
        help_sheet.append([column.header, _("Yes") if column.required else "", column.help])
    help_sheet.column_dimensions["A"].width = 22
    help_sheet.column_dimensions["C"].width = 90
    help_sheet.append([])
    help_sheet.append([_("Delete the example row. Columns marked * are required.")])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
