import json
from pathlib import Path

from django.core.exceptions import ValidationError

from festivals.models import Festival
from ri_fest.rich_text import HTML_CLEANER

from .models import ContentFile, PageBlock
from .tables import read_table

BLOCK_FIELDS = (
    "kind",
    "title",
    "visible",
    "text",
    "description",
    "image_height",
    "file_id",
    "festival_id",
)
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_BLOCK_ID = 2**63 - 1


def _block_id(value, *, optional=False):
    if value is None or value == "":
        if optional:
            return None
        raise ValueError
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
        raise ValueError
    if not 1 <= number <= MAX_BLOCK_ID:
        raise ValueError
    return number


def serialize_blocks(version):
    return list(version.blocks.values(*BLOCK_FIELDS)) if version else []


def validate_blocks(value):
    block_number = None
    try:
        blocks = json.loads(value) if isinstance(value, str) else value
        if not isinstance(blocks, list) or len(blocks) > 200:
            raise ValueError
        result = []
        for block_number, block in enumerate(blocks, start=1):
            if (
                not isinstance(block, dict)
                or block.get("kind") not in PageBlock.Kind.values
            ):
                raise ValueError
            kind = block["kind"]
            title, text, description = (
                block.get(key, "") for key in ("title", "text", "description")
            )
            if not all(isinstance(item, str) for item in (title, text, description)):
                raise ValueError
            if len(title) > 255 or len(description) > 255 or len(text) > 100000:
                raise ValueError
            visible = block.get("visible", True)
            if not isinstance(visible, bool):
                raise ValueError
            file_id = (
                _block_id(block.get("file_id"), optional=kind == "festival")
                if kind in ("image", "file", "table", "festival")
                else None
            )
            festival_id = (
                _block_id(block.get("festival_id"), optional=True)
                if kind == "festival"
                else None
            )
            image_height = block.get("image_height") if kind == "image" else None
            if image_height in (None, ""):
                image_height = None
            elif isinstance(image_height, bool) or not str(image_height).isdigit():
                raise ValueError
            else:
                image_height = int(image_height)
                if not 1 <= image_height <= 10000:
                    raise ValueError
            if file_id is not None:
                asset = ContentFile.objects.get(pk=file_id)
                if (
                    kind in ("image", "festival")
                    and Path(asset.file.name).suffix.lower() not in IMAGE_EXTENSIONS
                ):
                    raise ValueError
                if kind == "table":
                    try:
                        read_table(asset)
                    except ValidationError as error:
                        raise ValidationError(
                            [
                                f"Блок {block_number}. {message}"
                                for message in error.messages
                            ]
                        ) from error
                file_id = asset.pk
            if festival_id is not None:
                festival_id = Festival.objects.get(pk=festival_id).pk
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
                )
            )
        return result
    except (
        ValueError,
        TypeError,
        json.JSONDecodeError,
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
