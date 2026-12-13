import logging
from pathlib import Path
from uuid import uuid4

from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible

logger = logging.getLogger(__name__)


def delete_content_file(storage, name):
    try:
        storage.delete(name)
    except OSError:
        logger.error("Не удалось удалить файл библиотеки из хранилища.")


@deconstructible
class PrivateContentStorage(FileSystemStorage):
    def url(self, name):
        raise ValueError("Файлы страниц не имеют прямого адреса.")


def content_file_path(instance, filename):
    return f"{uuid4().hex}{Path(filename).suffix.lower()}"
