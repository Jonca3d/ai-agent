import base64
import os
import tempfile
from pathlib import Path

from src.core.domain.models import MediaAttachment

os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "0")


class PaddleOCRUnavailableError(RuntimeError):
    pass


def box_center_y(box):
    return sum(point[1] for point in box) / 4


def box_left_x(box):
    return min(point[0] for point in box)


def collect_lines(page, y_threshold=10):
    blocks = []

    polys = page.get("rec_polys") or page.get("dt_polys")
    texts = page["rec_texts"]

    for box, text in zip(polys, texts):
        cy = box_center_y(box)
        x = box_left_x(box)

        blocks.append(
            {
                "text": text,
                "cy": cy,
                "x": x,
            }
        )

    blocks.sort(key=lambda block: block["cy"])

    lines = []

    for block in blocks:
        for line in lines:
            if abs(block["cy"] - line["cy"]) <= y_threshold:
                line["blocks"].append(block)
                line["cy"] = sum(item["cy"] for item in line["blocks"]) / len(line["blocks"])
                break
        else:
            lines.append(
                {
                    "cy": block["cy"],
                    "blocks": [block],
                }
            )

    result_lines = []

    for line in lines:
        line["blocks"].sort(key=lambda block: block["x"])
        result_lines.append(" ".join(block["text"] for block in line["blocks"]))

    return result_lines


class OCRService:
    def __init__(self, lang="ru", use_textline_orientation=True):
        try:
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise PaddleOCRUnavailableError("paddleocr is not installed.") from exc

        self.ocr = PaddleOCR(lang=lang, use_textline_orientation=use_textline_orientation)

    def extract_lines(self, image_path: str | bytes) -> list[str]:
        result = self.ocr.predict(image_path)
        if not result or not result[0]:
            return []
        return collect_lines(result[0])

    def extract_text(self, image_path: str | bytes) -> str:
        return "\n".join(self.extract_lines(image_path))


_ocr_service: OCRService | None = None


def get_ocr_service() -> OCRService:
    global _ocr_service
    if _ocr_service is None:
        _ocr_service = OCRService()
    return _ocr_service


def extract_lines_from_attachment(attachment: MediaAttachment) -> tuple[list[str], str]:
    image_bytes = base64.b64decode(attachment.data_base64, validate=True)
    suffix = _suffix_from_attachment(attachment)

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as image_file:
        image_file.write(image_bytes)
        image_path = image_file.name

    try:
        lines = get_ocr_service().extract_lines(image_path)
        text = "\n".join(lines)
        print(f"OCR text: {text}")
        return lines, text
    finally:
        Path(image_path).unlink(missing_ok=True)


def extract_text_from_attachment(attachment: MediaAttachment) -> str:
    _, text = extract_lines_from_attachment(attachment)
    return text


def _suffix_from_attachment(attachment: MediaAttachment) -> str:
    if attachment.filename:
        suffix = Path(attachment.filename).suffix
        if suffix:
            return suffix

    return {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
    }.get(attachment.mime_type.lower(), ".img")
