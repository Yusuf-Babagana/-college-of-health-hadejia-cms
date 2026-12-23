"""
Turns PDF pages into images for the in-app viewer, so a reader who may not
download is never sent the file itself.
"""
import threading
from io import BytesIO

import pypdfium2 as pdfium

TARGET_WIDTH = 1100  # pixels: sharp on a laptop, readable when zoomed on a phone
MAX_SCALE = 3

# PDFium is not thread-safe; only one call into it at a time per process.
_lock = threading.Lock()


class UnreadableDocument(Exception):
    pass


def _open(field_file):
    try:
        with field_file.open('rb') as handle:
            data = handle.read()
        return pdfium.PdfDocument(data)
    except (OSError, ValueError, pdfium.PdfiumError) as exc:
        raise UnreadableDocument(str(exc)) from exc


def page_count(field_file):
    with _lock:
        document = _open(field_file)
        try:
            return len(document)
        finally:
            document.close()


def render_page(field_file, number):
    """PNG bytes of page ``number`` (1-based). IndexError if there's no such page."""
    with _lock:
        document = _open(field_file)
        try:
            if not 1 <= number <= len(document):
                raise IndexError(number)
            page = document[number - 1]
            width, height = page.get_size()
            scale = min(MAX_SCALE, TARGET_WIDTH / max(width, 1), 2 * TARGET_WIDTH / max(height, 1))
            image = page.render(scale=scale).to_pil()
        except pdfium.PdfiumError as exc:
            raise UnreadableDocument(str(exc)) from exc
        finally:
            document.close()
    buffer = BytesIO()
    image.save(buffer, 'PNG')
    return buffer.getvalue()
