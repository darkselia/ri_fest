"""Build whole-editor requests for schema behavior tests."""

from applications.models import FormField
from applications.schema import export_schema, schema_revision
from festivals.models import Festival
from festivals.services import save_festival


def save_form_field(
    festival_id, *, actor, field_id=None, changes, options=None, at=None
):
    festival = Festival.objects.get(pk=festival_id)
    rows = export_schema(festival)
    revision = schema_revision(festival, rows=rows)
    if field_id:
        row = next(row for row in rows if row["id"] == field_id)
    else:
        row = {"id": None, "options": [], "services": []}
        rows.append(row)
    row.update(changes)
    if options is not None:
        variants = row["options"]
        for values in options:
            option = next(
                (
                    item
                    for item in variants
                    if item.get("id") == values.get("id") and item.get("id") is not None
                ),
                None,
            )
            if values.get("delete") and option:
                variants.remove(option)
            elif option:
                option.update(values)
            else:
                variants.append(values.copy())
        variants.sort(key=lambda item: item.get("order", 0))
    save_festival(
        festival_id,
        actor=actor,
        changes={"_schema": rows, "_schema_revision": revision},
        at=at,
    )
    return (
        FormField.objects.get(pk=field_id)
        if field_id
        else FormField.objects.filter(festival_id=festival_id).order_by("-pk").first()
    )


def delete_form_field(festival_id, field_id, *, actor, at=None):
    festival = Festival.objects.get(pk=festival_id)
    rows = export_schema(festival)
    revision = schema_revision(festival, rows=rows)
    save_festival(
        festival_id,
        actor=actor,
        changes={
            "_schema": [row for row in rows if row["id"] != field_id],
            "_schema_revision": revision,
        },
        at=at,
    )
