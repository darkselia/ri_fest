import json

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from applications.schema import prepare_schema
from content.blocks import validate_blocks
from festivals.models import Festival
from ri_fest.editor_limits import MAX_EDITOR_JSON_BYTES, validate_editor_size


def test_editor_limit_counts_utf8_bytes():
    validate_editor_size("я" * (MAX_EDITOR_JSON_BYTES // 2))
    with pytest.raises(ValidationError, match="превышают 1 МБ"):
        validate_editor_size("я" * (MAX_EDITOR_JSON_BYTES // 2 + 1))
    with pytest.raises(ValidationError, match="недопустимые символы"):
        validate_editor_size("\ud800")


def test_valid_large_page_blocks_and_oversized_data():
    blocks = [{"kind": "text", "text": "я" * 80000} for _ in range(6)]
    assert len(validate_blocks(json.dumps(blocks, ensure_ascii=False))) == 6
    blocks.append({"kind": "text", "text": "я" * 80000})
    with pytest.raises(ValidationError, match="превышают 1 МБ"):
        validate_blocks(json.dumps(blocks, ensure_ascii=False))


def test_oversized_schema_is_rejected_before_processing():
    with pytest.raises(ValidationError, match="превышают 1 МБ"):
        prepare_schema(Festival(), [{"label": "я" * (MAX_EDITOR_JSON_BYTES // 2)}])


@pytest.mark.django_db
def test_oversized_page_preview_and_save_keep_form_data(client, admin_user):
    client.force_login(admin_user)
    blocks = json.dumps(
        [{"kind": "text", "text": "я" * 80000} for _ in range(7)],
        ensure_ascii=False,
    )
    preview = client.post(
        reverse("admin:content_page_preview"), {"title": "Тест", "blocks": blocks}
    )
    assert preview.status_code == 400 and "превышают 1 МБ" in preview.text
    response = client.post(
        reverse("admin:content_page_add"),
        {"slug": "large-test", "title": "Тест", "blocks": blocks, "_save": "1"},
    )
    assert response.status_code == 200
    assert response.context["adminform"].form["blocks"].value() == blocks
