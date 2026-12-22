import io
import zipfile

import pytest

from cloud_storage import DEFAULT_MAX_UPLOAD_BYTES, InvalidFileError, validate_pdf, validate_resume
from cloud_storage.validation import DOC_MAGIC_BYTES, MAX_DOCX_ENTRIES


def _make_docx(extra_entries: int = 0) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "<w:document></w:document>")
        for i in range(extra_entries):
            zf.writestr(f"word/extra_{i}.xml", "<x/>")
    return buf.getvalue()


def test_valid_pdf_passes() -> None:
    valid_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF"
    validate_pdf(valid_bytes, "resume.pdf", content_type="application/pdf")


def test_valid_doc_passes() -> None:
    doc_bytes = DOC_MAGIC_BYTES + b"\x00" * 32
    ext, mime = validate_resume(doc_bytes, "resume.doc", content_type="application/msword")
    assert ext == ".doc"
    assert mime == "application/msword"


def test_valid_docx_passes() -> None:
    docx_bytes = _make_docx()
    ext, mime = validate_resume(
        docx_bytes,
        "resume.docx",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert ext == ".docx"
    assert mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_oversized_10mb_fails() -> None:
    oversized = b"%PDF-1.4\n" + b"0" * DEFAULT_MAX_UPLOAD_BYTES
    with pytest.raises(InvalidFileError, match="exceeds"):
        validate_resume(oversized, "large.pdf", content_type="application/pdf")


def test_txt_renamed_to_pdf_fails_magic_bytes() -> None:
    fake_pdf = b"Hello, I am actually a plain text file!"
    with pytest.raises(InvalidFileError, match="magic bytes"):
        validate_pdf(fake_pdf, "notes.pdf", content_type="application/pdf")


def test_spoofed_doc_and_docx_fail() -> None:
    with pytest.raises(InvalidFileError, match="OLE2"):
        validate_resume(b"not a doc", "fake.doc", content_type="application/msword")
    with pytest.raises(InvalidFileError, match="DOCX"):
        validate_resume(b"not a zip", "fake.docx")


def test_docx_zip_bomb_entry_limit_fails() -> None:
    bomb = _make_docx(extra_entries=MAX_DOCX_ENTRIES + 5)
    with pytest.raises(InvalidFileError, match="too many entries"):
        validate_resume(bomb, "bomb.docx")


def test_wrong_extension_fails() -> None:
    valid_bytes = b"%PDF-1.4\n%%EOF"
    with pytest.raises(InvalidFileError, match="extension"):
        validate_resume(valid_bytes, "resume.txt", content_type="application/pdf")
