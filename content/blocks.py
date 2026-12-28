import json
from pathlib import Path

from django.core.exceptions import ValidationError

from festivals.models import Festival
from ri_fest.editor_limits import validate_editor_size
from ri_fest.rich_text import HTML_CLEANER

from .formats import IMAGE_EXTENSIONS
from .models import ContentFile, ContentTableSheet, PageBlock
from .table_cache import TABLE_RENDER_VERSION
from .tables import read_table_cached

BLOCK_FIELDS = (
    "kind",
    "title",
    "visible",
    "text",
    "description",
    "image_height",
    "file_id",
    "festival_id",
    "count_template_id",
)
MAX_BLOCK_ID = 2**63 - 1


class InvalidBlock(ValueError):
    pass


def _block_id(value, *, optional=False):
    if value is None or value == "":
        if optional:
            return None
        raise InvalidBlock
    if type(value) is int:
        number = value
    elif (
        isinstance(value, str)
        and value.isascii()
        and value.isdigit()
        and len(value) <= 19
    ):
        number = int(value)
    else:
        raise InvalidBlock
    if not 1 <= number <= MAX_BLOCK_ID:
        raise InvalidBlock
    return number


def serialize_blocks(version):
    return list(version.blocks.values(*BLOCK_FIELDS)) if version else []


def _block_references(block):
    kind = block.get("kind")
    return {
        "count_template_id": _block_id(block.get("count_template_id"), optional=True)
        if kind == "festival"
        else None,
        "file_id": _block_id(block.get("file_id"), optional=kind == "festival")
        if kind in ("image", "file", "table", "festival")
        else None,
        "festival_id": _block_id(block.get("festival_id"), optional=True)
        if kind == "festival"
        else None,
    }


def validate_blocks(value, *, table_cache=None, authorize=None):
    if table_cache is None:
        table_cache = {}
    validate_editor_size(value)
    block_number = None
    try:
        try:
            blocks = json.loads(value) if isinstance(value, str) else value
        except ValueError:
            raise InvalidBlock from None
        if not isinstance(blocks, list) or len(blocks) > 200:
            raise InvalidBlock
        if authorize is not None:
            references = []
            for block_number, block in enumerate(blocks, start=1):
                if (
                    not isinstance(block, dict)
                    or block.get("kind") not in PageBlock.Kind.values
                ):
                    raise InvalidBlock
                references.append(_block_references(block))
            authorize(references)
        result = []
        for block_number, block in enumerate(blocks, start=1):
            if (
                not isinstance(block, dict)
                or block.get("kind") not in PageBlock.Kind.values
            ):
                raise InvalidBlock
            kind = block["kind"]
            title, text, description = (
                block.get(key, "") for key in ("title", "text", "description")
            )
            if not all(isinstance(item, str) for item in (title, text, description)):
                raise InvalidBlock
            if len(title) > 255 or len(description) > 255 or len(text) > 100000:
                raise InvalidBlock
            visible = block.get("visible", True)
            if not isinstance(visible, bool):
                raise InvalidBlock
            references = _block_references(block)
            file_id = references["file_id"]
            festival_id = references["festival_id"]
            image_height = block.get("image_height") if kind == "image" else None
            if image_height in (None, ""):
                image_height = None
            elif (
                isinstance(image_height, bool)
                or not str(image_height).isascii()
                or not str(image_height).isdigit()
                or len(str(image_height)) > 5
            ):
                raise InvalidBlock
            else:
                image_height = int(image_height)
                if not 1 <= image_height <= 10000:
                    raise InvalidBlock
            if file_id is not None:
                asset = ContentFile.objects.get(pk=file_id)
                if (
                    kind in ("image", "festival")
                    and Path(asset.file.name).suffix.lower() not in IMAGE_EXTENSIONS
                ):
                    raise InvalidBlock
                if kind == "table":
                    try:
                        if ContentTableSheet.objects.filter(
                            file=asset, version=TABLE_RENDER_VERSION
                        ).exists():
                            if not asset.file.storage.exists(asset.file.name):
                                raise ValidationError("Файл таблицы не найден.")
                        else:
                            read_table_cached(asset, table_cache)
                    except ValidationError as error:
                        raise ValidationError(
                            [
                                f"Блок {block_number}. {message}"
                                for message in error.messages
                            ]
                        ) from error
                file_id = asset.pk
            count_template_id = references["count_template_id"]
            if festival_id is not None:
                festival = Festival.objects.get(pk=festival_id)
                templates = list(
                    festival.application_templates.values_list("pk", flat=True)
                )
                if count_template_id is None and len(templates) == 1:
                    count_template_id = templates[0]
                elif (
                    templates or count_template_id is not None
                ) and count_template_id not in templates:
                    raise ValidationError(
                        f"Блок {block_number}. Выберите шаблон для подсчёта анкет этого фестиваля."
                    )
            elif count_template_id is not None:
                raise InvalidBlock
            result.append(
                dict(
                    kind=kind,
                    title=title,
                    visible=visible,
                    text=(
                        HTML_CLEANER.clean(text) if kind in ("text", "festival") else ""
                    ),
                    description=description,
                    image_height=image_height,
                    file_id=file_id,
                    festival_id=festival_id,
                    count_template_id=count_template_id,
                )
            )
        return result
    except (
        InvalidBlock,
        ContentFile.DoesNotExist,
        Festival.DoesNotExist,
    ):
        raise ValidationError(
            (f"Блок {block_number}. " if block_number is not None else "")
            + "Проверьте тип блока, его содержимое и выбранный файл или фестиваль."
        ) from None


def replace_blocks(version, blocks):
    version.blocks.all().delete()
    PageBlock.objects.bulk_create(
        [
            PageBlock(version=version, position=index, **block)
            for index, block in enumerate(blocks)
        ]
    )
