"""
Turn an uploaded TXT or text-based PDF into plain text.

Every problem with the file raises UploadError with a message that is safe to
show to the user. Nothing here touches the database, so a rejected upload
never creates a version.
"""

import io
import os

from django.conf import settings
from pypdf import PdfReader


class UploadError(Exception):
    """The uploaded file cannot be accepted. The message is shown to the user."""


ALLOWED_EXTENSIONS = (".txt", ".pdf")


def extract_text(uploaded_file):
    """Validate an uploaded file and return (file_name, text)."""
    if uploaded_file is None:
        raise UploadError("No file was uploaded. Attach a TXT or PDF file in the 'file' field.")

    # Keep only the base name, in case a client sends a path.
    file_name = os.path.basename(uploaded_file.name or "").strip()[:255]
    extension = os.path.splitext(file_name)[1].lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise UploadError("Unsupported file type. Upload a .txt file or a text-based .pdf file.")

    if uploaded_file.size == 0:
        raise UploadError("The file is empty.")
    if uploaded_file.size > settings.MAX_UPLOAD_BYTES:
        limit_kb = settings.MAX_UPLOAD_BYTES // 1024
        raise UploadError(f"The file is too large. The limit is {limit_kb} KB.")

    data = uploaded_file.read()
    text = _text_from_pdf(data) if extension == ".pdf" else _text_from_txt(data)

    if not text.strip():
        if extension == ".pdf":
            raise UploadError(
                "No text could be read from this PDF. Scanned or image-only PDFs are not supported."
            )
        raise UploadError("The file contains no text.")
    return file_name, text


def _text_from_txt(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UploadError("The file is not readable text. Save it as UTF-8 plain text and try again.")
    if "\x00" in text:
        raise UploadError("The file is not readable text. Save it as UTF-8 plain text and try again.")
    return text


def _text_from_pdf(data):
    if not data.lstrip().startswith(b"%PDF-"):
        raise UploadError("The file has a .pdf name but is not a PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UploadError("The PDF is password-protected. Upload an unprotected copy.")
        pages = [page.extract_text() or "" for page in reader.pages]
    except UploadError:
        raise
    except Exception:
        # pypdf raises many different errors for damaged files.
        raise UploadError("The PDF could not be read. It may be damaged.")
    # PostgreSQL text columns cannot store NUL characters.
    return "\n".join(pages).replace("\x00", "")
