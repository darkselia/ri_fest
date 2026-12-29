from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from django.core.exceptions import ValidationError

from .formats import ALLOWED_EXTENSIONS

MAX_CONTENT_FILE_SIZE = 20 * 1024 * 1024
EXECUTABLE_EXTENSIONS = {
    ".apk",
    ".app",
    ".bat",
    ".bin",
    ".cgi",
    ".cmd",
    ".com",
    ".cpl",
    ".deb",
    ".dll",
    ".docm",
    ".dmg",
    ".exe",
    ".hta",
    ".iso",
    ".jar",
    ".js",
    ".jse",
    ".lnk",
    ".msi",
    ".msp",
    ".pif",
    ".pl",
    ".php",
    ".pptm",
    ".ps1",
    ".psm1",
    ".py",
    ".pyc",
    ".rb",
    ".reg",
    ".rpm",
    ".scr",
    ".sh",
    ".vbe",
    ".vbs",
    ".wsf",
    ".xll",
    ".xlsm",
    ".xlam",
}


class SvgTreeBuilder(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValidationError("SVG не должен содержать объявление DOCTYPE.")


def validate_content_file(upload):
    if upload.size > MAX_CONTENT_FILE_SIZE:
        raise ValidationError("Размер файла не должен превышать 20 МБ.")
    suffixes = [suffix.lower() for suffix in Path(upload.name).suffixes]
    if any(suffix in EXECUTABLE_EXTENSIONS for suffix in suffixes):
        raise ValidationError("Исполняемые файлы и документы с макросами запрещены.")
    suffix = suffixes[-1] if suffixes else ""
    if suffix not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            "Формат файла не поддерживается. Выберите файл из разрешённого списка."
        )
    try:
        header = upload.read(16)
        if header.startswith(
            (b"MZ", b"\x7fELF", b"#!", b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf")
        ):
            raise ValidationError("Исполняемые файлы загружать нельзя.")
        if suffix == ".png" and not header.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValidationError("Файл не является изображением PNG.")
        if suffix in {".jpg", ".jpeg"} and not header.startswith(b"\xff\xd8\xff"):
            raise ValidationError("Файл не является изображением JPEG.")
        if suffix == ".webp" and not (
            header.startswith(b"RIFF") and header[8:12] == b"WEBP"
        ):
            raise ValidationError("Файл не является изображением WebP.")
        if suffix == ".gif" and not header.startswith((b"GIF87a", b"GIF89a")):
            raise ValidationError("Файл не является изображением GIF.")
        if suffix == ".svg":
            upload.seek(0)
            parser = ElementTree.XMLParser(target=SvgTreeBuilder())
            try:
                root = ElementTree.parse(upload, parser=parser).getroot()
            except (ElementTree.ParseError, LookupError, ValueError):
                raise ValidationError("Файл не является изображением SVG.") from None
            if root.tag != "{http://www.w3.org/2000/svg}svg":
                raise ValidationError("Файл не является изображением SVG.")
        if suffix == ".xlsx":
            upload.seek(0)
            try:
                with ZipFile(upload) as book:
                    if not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(
                        book.namelist()
                    ):
                        raise ValidationError("Файл не является книгой XLSX.")
            except BadZipFile:
                raise ValidationError("Файл не является книгой XLSX.") from None
    finally:
        upload.seek(0)
