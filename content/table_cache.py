from django.db import transaction
from django.template.loader import render_to_string

from .models import ContentFile, ContentTableSheet
from .tables import read_table_cached

TABLE_RENDER_VERSION = 1


def prepare_table_sheets(asset, cache):
    sheets = ContentTableSheet.objects.filter(file=asset, version=TABLE_RENDER_VERSION)
    if sheets.exists():
        return None
    table = read_table_cached(asset, cache)
    return [
        ContentTableSheet(
            file=asset,
            version=TABLE_RENDER_VERSION,
            position=position,
            title=sheet["name"],
            html=render_to_string("content/blocks/table_sheet.html", {"sheet": sheet}),
        )
        for position, sheet in enumerate(table["sheets"])
    ]


def save_table_sheets(asset, prepared):
    if prepared is None:
        return
    with transaction.atomic():
        ContentFile.objects.select_for_update().get(pk=asset.pk)
        sheets = ContentTableSheet.objects.filter(file=asset)
        if sheets.filter(version=TABLE_RENDER_VERSION).exists():
            return
        sheets.delete()
        ContentTableSheet.objects.bulk_create(prepared)


def ensure_table_sheets(asset, cache):
    save_table_sheets(asset, prepare_table_sheets(asset, cache))
