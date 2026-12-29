IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}
IMAGE_EXTENSIONS = frozenset(IMAGE_MIME_TYPES)
TABLE_EXTENSIONS = frozenset({".xlsx", ".csv"})
ALLOWED_EXTENSIONS = (
    IMAGE_EXTENSIONS
    | TABLE_EXTENSIONS
    | frozenset(
        {
            ".mp4",
            ".webm",
            ".mov",
            ".m4v",
            ".mp3",
            ".wav",
            ".ogg",
            ".m4a",
            ".flac",
            ".pdf",
            ".txt",
            ".docx",
            ".pptx",
            ".odt",
            ".ods",
            ".odp",
            ".zip",
            ".7z",
            ".rar",
            ".tar",
            ".gz",
        }
    )
)


def image_content_security_policy(content_type):
    if content_type == IMAGE_MIME_TYPES[".svg"]:
        return "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return "default-src 'none'; sandbox"
