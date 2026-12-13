import colorsys
import csv
import io
import re
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from django.core.exceptions import ValidationError
from openpyxl import load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.utils.cell import range_boundaries
from openpyxl.writer.theme import theme_xml
from openpyxl.xml.functions import fromstring

from .formats import TABLE_EXTENSIONS

MAX_CELLS = 100000
MAX_ROWS = 5000
MAX_COLUMNS = 200
MAX_UNCOMPRESSED = 100 * 1024 * 1024
MAX_SHEETS = 20
MAX_WORKBOOK_OBJECTS = 500000
MAX_WORKBOOK_SHEETS = 50
MAX_ARCHIVE_ENTRIES = 4096


def _theme_colors(book):
    root = fromstring(book.loaded_theme or theme_xml)
    namespace = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    scheme = root.find(f".//{namespace}clrScheme")
    names = (
        "lt1",
        "dk1",
        "lt2",
        "dk2",
        *(f"accent{i}" for i in range(1, 7)),
        "hlink",
        "folHlink",
    )
    colors = []
    for name in names:
        entry = scheme.find(f"{namespace}{name}") if scheme is not None else None
        child = entry[0] if entry is not None and len(entry) else None
        colors.append(
            child.get("lastClr", child.get("val")) if child is not None else None
        )
    return colors


def _rgb(color, theme, palette):
    if not color:
        return None
    if color.type == "rgb":
        value = color.rgb
    elif (
        color.type == "theme"
        and isinstance(color.theme, int)
        and 0 <= color.theme < len(theme)
    ):
        value = theme[color.theme]
    elif (
        color.type == "indexed"
        and isinstance(color.indexed, int)
        and 0 <= color.indexed < len(palette)
    ):
        value = palette[color.indexed]
    else:
        return None
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9a-fA-F]{6}|[0-9a-fA-F]{8}", value
    ):
        return None
    value = value[-6:]
    if color.tint:
        red, green, blue = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
        hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
        lightness = (
            lightness * (1 + color.tint)
            if color.tint < 0
            else lightness * (1 - color.tint) + color.tint
        )
        red, green, blue = colorsys.hls_to_rgb(
            hue, max(0, min(1, lightness)), saturation
        )
        value = "".join(
            f"{round(component * 255):02X}" for component in (red, green, blue)
        )
    return "#" + value


def _font_style(font, theme, palette):
    rules = []
    name = getattr(font, "rFont", None) or getattr(font, "name", None)
    if isinstance(name, str) and re.fullmatch(r"[\w -]{1,80}", name):
        rules.append(f"font-family:'{name}'")
    if font.bold:
        rules.append("font-weight:bold")
    if font.italic:
        rules.append("font-style:italic")
    if font.sz:
        rules.append(f"font-size:{max(6, min(72, float(font.sz))):g}pt")
    if font.underline:
        rules.append("text-decoration:underline")
    if color := _rgb(font.color, theme, palette):
        rules.append(f"color:{color}")
    return rules


def _style(cell, theme, palette):
    rules = _font_style(cell.font, theme, palette)
    if cell.fill.patternType == "solid" and (
        color := _rgb(cell.fill.fgColor, theme, palette)
    ):
        rules.append(f"background-color:{color}")
    if cell.alignment.horizontal in {"left", "right", "center", "justify"}:
        rules.append(f"text-align:{cell.alignment.horizontal}")
    vertical = {"top": "top", "center": "middle", "bottom": "bottom"}
    if cell.alignment.vertical in vertical:
        rules.append(f"vertical-align:{vertical[cell.alignment.vertical]}")
    if cell.alignment.wrap_text:
        rules.append("white-space:pre-wrap")
    for edge in ("top", "bottom", "left", "right"):
        side = getattr(cell.border, edge)
        if side and side.style:
            color = _rgb(side.color, theme, palette) or "#222222"
            width = "2px" if side.style in {"medium", "thick", "double"} else "1px"
            rules.append(f"border-{edge}:{width} solid {color}")
    return ";".join(rules)


def _limits(rows, cols, total):
    if rows > MAX_ROWS or cols > MAX_COLUMNS or total > MAX_CELLS:
        raise ValidationError(
            "Таблица слишком большая: максимум 5000 строк, 200 столбцов и 100000 ячеек."
        )


def _validate_workbook_archive(archive):
    entries = archive.infolist()
    if len(entries) > MAX_ARCHIVE_ENTRIES:
        raise ValidationError("В книге слишком много вложенных файлов.")
    if sum(item.file_size for item in entries) > MAX_UNCOMPRESSED:
        raise ValidationError("Распакованная книга превышает 100 МБ.")
    if any(item.filename.lower().endswith("vbaproject.bin") for item in entries):
        raise ValidationError("Книги с макросами не поддерживаются.")
    objects = sheets = 0
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    for entry in entries:
        if not entry.filename.lower().endswith(".xml"):
            continue
        with archive.open(entry) as source:
            for _, element in ElementTree.iterparse(source, events=("end",)):
                if element.tag == namespace + "sheet":
                    sheets += 1
                    if sheets > MAX_WORKBOOK_SHEETS:
                        raise ValidationError("В книге слишком много листов.")
                elif element.tag in (namespace + "c", namespace + "row"):
                    objects += 1
                elif element.tag == namespace + "mergeCell":
                    min_col, min_row, max_col, max_row = range_boundaries(
                        element.attrib["ref"]
                    )
                    objects += (max_row - min_row + 1) * (max_col - min_col + 1)
                if objects > MAX_WORKBOOK_OBJECTS:
                    raise ValidationError("Книга слишком сложная для отображения.")
                element.clear()


def read_table_cached(asset, cache):
    if asset.pk not in cache:
        try:
            cache[asset.pk] = read_table(asset)
        except ValidationError as error:
            cache[asset.pk] = error
    result = cache[asset.pk]
    if isinstance(result, ValidationError):
        raise result
    return result


def read_table(asset):
    suffix = Path(asset.original_name).suffix.lower()
    if suffix not in TABLE_EXTENSIONS:
        raise ValidationError("Для таблицы выберите файл XLSX или CSV.")
    try:
        with asset.file.open("rb") as source:
            if suffix == ".csv":
                text = source.read().decode("utf-8-sig")
                try:
                    dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
                    delimiter = dialect.delimiter
                except csv.Error:
                    if any(char in text for char in ",;\t"):
                        raise ValidationError(
                            "Не удалось определить разделитель CSV. Используйте запятую, точку с запятой или табуляцию."
                        ) from None
                    delimiter = ","
                rows, width = [], 0
                for row in csv.reader(
                    io.StringIO(text, newline=""), delimiter=delimiter, strict=True
                ):
                    row_width = next(
                        (i for i in range(len(row), 0, -1) if row[i - 1].strip()), 0
                    )
                    width = max(width, row_width)
                    _limits(len(rows) + 1, width, (len(rows) + 1) * width)
                    rows.append(row[:width])
                while rows and not any(value.strip() for value in rows[-1]):
                    rows.pop()
                return {
                    "sheets": [
                        {
                            "name": asset.original_name,
                            "rows": [
                                {"cells": [{"value": value} for value in row]}
                                for row in rows
                            ],
                        }
                    ],
                    "missing_formula": False,
                }

            data = source.read()
        with ZipFile(io.BytesIO(data)) as archive:
            _validate_workbook_archive(archive)
        book = load_workbook(
            io.BytesIO(data), data_only=True, keep_links=False, rich_text=True
        )
        formulas = load_workbook(io.BytesIO(data), data_only=False, keep_links=False)
        try:
            sheets = [
                sheet for sheet in book.worksheets if sheet.sheet_state == "visible"
            ]
            if not sheets or len(sheets) > MAX_SHEETS:
                raise ValidationError("В книге должно быть от 1 до 20 видимых листов.")
            result, total, missing = [], 0, False
            theme, palette = _theme_colors(book), book._colors
            for sheet in sheets:
                formula_sheet = formulas[sheet.title]
                last_value_row = max(
                    (
                        cell.row
                        for cell in formula_sheet._cells.values()
                        if cell.value is not None and str(cell.value).strip()
                    ),
                    default=0,
                )
                last_value_col = max(
                    (
                        cell.column
                        for cell in formula_sheet._cells.values()
                        if cell.value is not None and str(cell.value).strip()
                    ),
                    default=0,
                )
                relevant_merges = [
                    area
                    for area in sheet.merged_cells.ranges
                    if area.min_row <= last_value_row and area.min_col <= last_value_col
                ]
                rows = max(
                    [last_value_row] + [area.max_row for area in relevant_merges]
                )
                cols = max(
                    [last_value_col] + [area.max_col for area in relevant_merges]
                )
                total += rows * cols
                _limits(rows, cols, total)
                merged, covered = {}, set()
                for area in relevant_merges:
                    _limits(area.max_row, area.max_col, total)
                    merged[(area.min_row, area.min_col)] = (
                        area.max_row - area.min_row + 1,
                        area.max_col - area.min_col + 1,
                    )
                    covered.update(
                        (r, c)
                        for r in range(area.min_row, area.max_row + 1)
                        for c in range(area.min_col, area.max_col + 1)
                        if (r, c) != (area.min_row, area.min_col)
                    )
                rendered, last_content_row = [], 0
                for row in (
                    sheet.iter_rows(min_row=1, max_row=rows, max_col=cols)
                    if rows
                    else ()
                ):
                    values = []
                    for cell in row:
                        if (cell.row, cell.column) in covered:
                            continue
                        formula = formula_sheet.cell(cell.row, cell.column)
                        if formula.data_type == "f" and cell.value is None:
                            missing = True
                        if formula.data_type == "f" or (
                            cell.value is not None and str(cell.value).strip()
                        ):
                            last_content_row = cell.row
                        rowspan, colspan = merged.get((cell.row, cell.column), (1, 1))
                        segments = None
                        if isinstance(cell.value, CellRichText):
                            segments = [
                                {
                                    "value": part.text
                                    if isinstance(part, TextBlock)
                                    else part,
                                    "style": ";".join(
                                        [
                                            "font-weight:normal",
                                            "font-style:normal",
                                            "text-decoration:none",
                                        ]
                                        + _font_style(part.font, theme, palette)
                                    )
                                    if isinstance(part, TextBlock)
                                    else "",
                                }
                                for part in cell.value
                            ]
                        values.append(
                            {
                                "value": "" if cell.value is None else cell.value,
                                "segments": segments,
                                "style": _style(cell, theme, palette),
                                "rowspan": rowspan,
                                "colspan": colspan,
                            }
                        )
                    height = sheet.row_dimensions[row[0].row].height if row else None
                    rendered.append(
                        {
                            "cells": values,
                            "height": max(10, min(300, float(height)))
                            if height
                            else None,
                        }
                    )
                last_content_row = max(
                    [last_content_row]
                    + [
                        area.max_row
                        for area in relevant_merges
                        if area.min_row <= last_content_row
                    ]
                )
                rendered = rendered[:last_content_row]
                widths = [91] * cols
                for dimension in sheet.column_dimensions.values():
                    dimension.reindex()
                    width = max(40, min(500, int((dimension.width or 13) * 7)))
                    for index in range(dimension.min, min(dimension.max, cols) + 1):
                        widths[index - 1] = width
                zoom = max(10, min(400, sheet.sheet_view.zoomScale or 100))
                result.append(
                    {
                        "name": sheet.title,
                        "rows": rendered,
                        "widths": widths,
                        "zoom": zoom,
                    }
                )
            return {"sheets": result, "missing_formula": missing}
        finally:
            book.close()
            formulas.close()
    except ValidationError:
        raise
    except Exception as error:
        raise ValidationError(
            "Не удалось прочитать таблицу. Проверьте XLSX или CSV в кодировке UTF-8."
        ) from error
