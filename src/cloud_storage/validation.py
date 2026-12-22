from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path

from cloud_storage.base import InvalidFileError

DEFAULT_MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))
DEFAULT_MAX_UPLOAD_BYTES = DEFAULT_MAX_UPLOAD_MB * 1024 * 1024
DEFAULT_MAX_PDF_BYTES = DEFAULT_MAX_UPLOAD_BYTES  # backward-compatible alias

PDF_MAGIC_BYTES = b"%PDF-"
DOC_MAGIC_BYTES = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
DOCX_MAGIC_BYTES = b"PK\x03\x04"

MAX_DOCX_ENTRIES = 500
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MB zip-bomb cap

EXTENSION_MIME_MAP: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".doc": {"application/msword", "application/octet-stream"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    },
}

CANONICAL_MIME_MAP: dict[str, str] = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _validate_docx_zip(file_bytes: bytes) -> None:
    if not file_bytes.startswith(DOCX_MAGIC_BYTES):
        raise InvalidFileError("File content does not match DOCX (ZIP) magic bytes.")
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise InvalidFileError(
                    f"DOCX archive has too many entries ({len(infos)} > {MAX_DOCX_ENTRIES})."
                )
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise InvalidFileError(
                    "DOCX uncompressed size exceeds safety limit (potential zip bomb)."
                )
            names = {info.filename for info in infos}
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise InvalidFileError(
                    "Invalid DOCX archive: missing [Content_Types].xml or word/document.xml."
                )
    except zipfile.BadZipFile as exc:
        raise InvalidFileError("File is not a valid DOCX/ZIP archive.") from exc


def validate_resume(
    file_bytes: bytes,
    filename: str,
    content_type: str | None = None,
    max_size_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> tuple[str, str]:
    """Validate a resume (.pdf, .doc, .docx) and return (extension, canonical_mime_type)."""
    if not file_bytes:
        raise InvalidFileError("File is empty.")

    ext = Path(filename).suffix.lower()
    if ext not in EXTENSION_MIME_MAP:
        allowed = ", ".join(sorted(EXTENSION_MIME_MAP))
        raise InvalidFileError(
            f"Invalid file extension '{ext or '(none)'}'. Allowed: {allowed}."
        )

    if content_type is not None:
        normalized_mime = content_type.split(";")[0].strip().lower()
        if normalized_mime not in EXTENSION_MIME_MAP[ext]:
            raise InvalidFileError(
                f"Invalid MIME type '{normalized_mime}' for {ext} file."
            )

    if len(file_bytes) > max_size_bytes:
        max_mb = max_size_bytes / (1024 * 1024)
        raise InvalidFileError(
            f"File size ({len(file_bytes)} bytes) exceeds the {max_mb:.1f} MB limit."
        )

    if ext == ".pdf":
        if not file_bytes.startswith(PDF_MAGIC_BYTES):
            raise InvalidFileError("File content does not match PDF magic bytes (%PDF-).")
    elif ext == ".doc":
        if not file_bytes.startswith(DOC_MAGIC_BYTES):
            raise InvalidFileError("File content does not match DOC (OLE2) magic bytes.")
    elif ext == ".docx":
        _validate_docx_zip(file_bytes)

    return ext, CANONICAL_MIME_MAP[ext]


def validate_pdf(
    file_bytes: bytes,
    filename: str,
    content_type: str | None = None,
    max_size_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> None:
    """Backward-compatible helper that validates a PDF file."""
    ext, _ = validate_resume(
        file_bytes=file_bytes,
        filename=filename,
        content_type=content_type,
        max_size_bytes=max_size_bytes,
    )
    if ext != ".pdf":
        raise InvalidFileError(f"Invalid file extension '{ext}'. Only .pdf is allowed.")
