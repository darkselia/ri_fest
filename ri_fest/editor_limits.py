import json

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder

MAX_EDITOR_JSON_BYTES = 1_000_000
EDITOR_SIZE_ERROR = (
    "Данные редактора превышают 1 МБ. Сократите содержимое и повторите сохранение."
)


def validate_editor_size(value):
    if not isinstance(value, str):
        try:
            value = json.dumps(
                value, ensure_ascii=False, separators=(",", ":"), cls=DjangoJSONEncoder
            )
        except (TypeError, ValueError):
            return
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValidationError(
            "Данные редактора содержат недопустимые символы."
        ) from None
    if size > MAX_EDITOR_JSON_BYTES:
        raise ValidationError(EDITOR_SIZE_ERROR)
