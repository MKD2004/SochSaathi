"""Photo -> question + steps + boxes (CLAUDE.md §3.1).

The student confirms every line before anything is diagnosed (§3.2), so OCR mistakes are
never blamed on the student.

Orientation: EXIF orientation is applied first. Phones and chat apps often strip EXIF, so
Gemini also reports how far the page is rotated; if it is not upright we rotate the image and
read it again, so the boxes match the upright image that the student sees.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

from google.genai import types
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field, ValidationError

from . import llm

PROMPT = (Path(__file__).parent / "prompts" / "ocr.md").read_text(encoding="utf-8")
MAX_SIDE = 2000
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}


class OCRError(RuntimeError):
    """Reading failed. The message is shown to the student, so keep it kind."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


# --- Schema sent to Gemini --------------------------------------------------

class OCRStep(BaseModel):
    latex: str
    box_2d: Optional[list[int]] = None


class OCRResult(BaseModel):
    rotation_degrees: int = 0
    question: str = ""
    question_box_2d: Optional[list[int]] = None
    steps: list[OCRStep] = Field(default_factory=list)
    annotations: list[str] = Field(default_factory=list)


# --- Output -----------------------------------------------------------------

class ReadLine(BaseModel):
    latex: str
    bbox: Optional[tuple[int, int, int, int]] = None


class ReadResult(BaseModel):
    question: str
    question_bbox: Optional[tuple[int, int, int, int]] = None
    steps: list[ReadLine]
    annotations: list[str]
    rotated_by: int          # degrees clockwise we rotated the upload
    model: str


def clean_box(box: Optional[list[int]]) -> Optional[tuple[int, int, int, int]]:
    """Clamp to 0–1000 and order the corners. Anything unusable becomes None."""
    if not box or len(box) != 4:
        return None
    try:
        ymin, xmin, ymax, xmax = (max(0, min(1000, int(v))) for v in box)
    except (TypeError, ValueError):
        return None
    ymin, ymax = sorted((ymin, ymax))
    xmin, xmax = sorted((xmin, xmax))
    if ymax - ymin < 2 or xmax - xmin < 2:
        return None
    return (ymin, xmin, ymax, xmax)


def prepare_image(data: bytes) -> Image.Image:
    """Validate an upload and return an RGB image with EXIF orientation applied."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise OCRError("That photo is over 10 MB. Please upload a smaller one.")
    try:
        img = Image.open(io.BytesIO(data))
        fmt = img.format
        img.load()
    except (UnidentifiedImageError, OSError):
        raise OCRError("I couldn't open that file as a photo. Please upload a JPEG or PNG.")
    if fmt not in ALLOWED_FORMATS:
        raise OCRError("Please upload a JPEG or PNG photo.")
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    return img


def to_jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _read(img: Image.Image) -> tuple[OCRResult, str]:
    part = types.Part.from_bytes(data=to_jpeg(img), mime_type="image/jpeg")
    try:
        return llm.generate_json([part, PROMPT], OCRResult, model_env="GEMINI_OCR_MODEL")
    except llm.LLMError:
        raise OCRError("I couldn't read your photo right now. Please try again, or type your working.", status=502)


def read_photo(img: Image.Image) -> tuple[ReadResult, Image.Image]:
    """Returns the transcription and the upright image it refers to."""
    result, model = _read(img)
    rotated = result.rotation_degrees % 360
    if rotated in (90, 180, 270):
        img = img.rotate(-rotated, expand=True)   # PIL rotates counter-clockwise
        result, model = _read(img)                # boxes must refer to the upright image
    else:
        rotated = 0
    steps = [ReadLine(latex=s.latex.strip(), bbox=clean_box(s.box_2d))
             for s in result.steps if s.latex and s.latex.strip()]
    return ReadResult(
        question=result.question.strip(),
        question_bbox=clean_box(result.question_box_2d),
        steps=steps,
        annotations=[a for a in result.annotations if a.strip()],
        rotated_by=rotated,
        model=model,
    ), img


# --- Read cache ------------------------------------------------------------------------
# A photo Gemini has already read is not sent again: the same bytes give the same read
# (and the demo keeps working through a model outage). Keyed by the SHA-256 of the upload;
# only upright reads are cached, so the boxes always refer to the image as uploaded.

def _cache_path(key: str):
    from . import store
    d = store.DATA_DIR / "ocr_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{key}.json"


def cached_read(key: str) -> Optional[ReadResult]:
    p = _cache_path(key)
    if not p.exists():
        return None
    try:
        return ReadResult.model_validate_json(p.read_text(encoding="utf-8"))
    except ValidationError:
        return None


def save_read(key: str, read: ReadResult) -> None:
    if read.rotated_by == 0:
        _cache_path(key).write_text(read.model_dump_json(), encoding="utf-8")
