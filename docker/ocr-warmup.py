import os
import sys

os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "0")
os.environ.setdefault("FLAGS_use_mkldnn", "0")

from paddleocr import PaddleOCR

PaddleOCR(lang="ru", use_textline_orientation=True)
print("[ocr-warmup] PaddleOCR models ready.", flush=True)
sys.exit(0)
