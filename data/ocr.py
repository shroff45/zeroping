# data/ocr.py
# Reads scanned pages and photos on this computer. The models come inside the
# rapidocr package, so nothing is downloaded and nothing is sent out.

from __future__ import annotations

import logging
from functools import lru_cache
from io import BytesIO
from threading import Lock

MAX_PAGES = 10
MAX_SIDE = 3500                  # pixels: enough for A4 at 300 dpi
MAX_PIXELS = 80_000_000          # refuse images that would fill the memory when opened
UNSURE = 0.80                    # pieces read with less confidence than this are reported

_lock = Lock()                   # one model, and Streamlit runs each visitor in its own thread


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import RapidOCR
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    return RapidOCR(params={"Global.log_level": "error"})


def read_image(data: bytes) -> tuple[str, int]:
    """Text of one photo or scan, and how many pieces were hard to read."""
    from PIL import Image
    with Image.open(BytesIO(data)) as image:
        return _read(image)


def read_scanned_pdf(data: bytes) -> tuple[str, int, int]:
    """Text of the first MAX_PAGES pages, unsure pieces, and the total number of pages."""
    import pypdfium2
    pdf = pypdfium2.PdfDocument(data)
    try:
        texts, unsure = [], 0
        for n in range(min(len(pdf), MAX_PAGES)):
            page = pdf[n]
            scale = min(200 / 72, MAX_SIDE / max(page.get_size()))
            text, bad = _read(page.render(scale=scale).to_pil())
            texts.append(text)
            unsure += bad
        return "\n".join(texts), unsure, len(pdf)
    finally:
        pdf.close()


def _read(image) -> tuple[str, int]:
    import numpy as np
    from PIL import ImageOps
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("image too large")
    image = ImageOps.exif_transpose(image).convert("RGB")       # phones store photos sideways
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    with _lock:
        out = _engine()(np.asarray(image)[:, :, ::-1])
    if out.txts is None:
        return "", 0
    pieces = [(box, text) for box, text in zip(out.boxes, out.txts) if text.strip()]
    return _lines(pieces), sum(score < UNSURE for score in out.scores)


def _lines(pieces: list) -> str:
    """Put pieces of text back into rows, left to right, so a label stays beside its value."""
    items = sorted(((float(b[:, 1].mean()), float(b[:, 0].min()), float(b[:, 0].max()),
                     float(b[:, 1].max() - b[:, 1].min()), t) for b, t in pieces))
    rows: list[list] = []
    for item in items:
        middle, height = item[0], item[3]
        if rows:
            last = rows[-1]
            if abs(middle - sum(i[0] for i in last) / len(last)) < 0.5 * min(height, last[-1][3]):
                last.append(item)
                continue
        rows.append([item])
    lines = []
    for row in rows:
        row.sort(key=lambda i: i[1])
        line = row[0][4]
        for before, item in zip(row, row[1:]):
            line += ("   " if item[1] - before[2] > item[3] else " ") + item[4]
        lines.append(line)
    return "\n".join(lines)
