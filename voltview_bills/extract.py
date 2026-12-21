"""Open a file safely and expose its text, page by page.

This layer never guesses at content. It only reports what kind of file it is
and whether there is readable text in it, so the pipeline can refuse loudly
(encrypted, scanned, not a PDF) instead of returning empty or wrong data.
"""
import hashlib
import io
from dataclasses import dataclass, field

import pdfplumber
from pypdf import PdfReader


class UnreadableDocument(Exception):
    """Raised with a flag code when a file cannot be read as a text PDF."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass
class PdfDoc:
    filename: str
    data: bytes
    sha256: str
    page_count: int
    _pdf: object = field(repr=False, default=None)

    def text(self, page_index: int, crop: tuple | None = None) -> str:
        page = self._pdf.pages[page_index]
        if crop:
            page = page.crop(crop)
        return page.extract_text() or ""

    def all_text(self) -> str:
        return "\n".join(self.text(i) for i in range(self.page_count))

    def pages_without_text(self) -> list[int]:
        """1-based page numbers with (almost) no text layer: scans or photos."""
        return [i + 1 for i in range(self.page_count) if len(self.text(i).strip()) < 40]

    def rotated_pages(self) -> list[int]:
        """1-based page numbers turned sideways or upside down."""
        out = []
        for i, page in enumerate(self._pdf.pages):
            if (getattr(page, "rotation", 0) or 0) % 360:
                out.append(i + 1)
        return out

    def page_size(self, page_index: int) -> tuple[float, float]:
        p = self._pdf.pages[page_index]
        return p.width, p.height

    def close(self):
        if self._pdf:
            self._pdf.close()


def open_document(filename: str, data: bytes, allow_scanned: bool = False) -> PdfDoc:
    """allow_scanned=True keeps image-only PDFs open so they can go to the AI reader,
    which reads page images. Without it, an image-only PDF is refused."""
    sha = hashlib.sha256(data).hexdigest()
    if not data.startswith(b"%PDF"):
        raise UnreadableDocument("NOT_A_PDF", "The file is not a PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            # Many supplier PDFs are locked against editing but open without a password.
            # Only a PDF that needs a password to open is refused.
            raise UnreadableDocument("PASSWORD_PROTECTED", "The PDF is password protected.")
    except UnreadableDocument:
        raise
    except Exception as e:      # pypdf raises several kinds of error on damaged files
        raise UnreadableDocument("CORRUPT_PDF", f"The PDF could not be opened: {e}")
    pdf = None
    try:
        pdf = pdfplumber.open(io.BytesIO(data), password="")
        doc = PdfDoc(filename=filename, data=data, sha256=sha, page_count=len(pdf.pages), _pdf=pdf)
        if doc.page_count == 0:
            raise ValueError("it has no pages")
        text_chars = sum(len(doc.text(i).strip()) for i in range(doc.page_count))
    except Exception as e:      # damage pypdf tolerated but pdfminer can't read: refuse the file, not the request
        if pdf is not None:        # not "if pdf:", which asks a damaged file for its page count again
            try:
                pdf.close()
            except Exception:
                pass
        raise UnreadableDocument("CORRUPT_PDF", f"The PDF could not be read: {str(e)[:120] or type(e).__name__}")
    if text_chars < 50 and not allow_scanned:
        doc.close()
        raise UnreadableDocument(
            "NO_TEXT_LAYER",
            "The PDF has no readable text (likely a scan or photo).",
        )
    return doc
