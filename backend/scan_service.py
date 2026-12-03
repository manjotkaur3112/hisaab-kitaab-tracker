"""Handwriting-aware extraction for farmer ledgers and photographed receipts."""
import base64
import io
import os

from . import ai
from .ai import AIError, parse_json  # noqa: F401

ScanError = AIError

PROMPT = r'''You are an expert document reader for photographs of old handwritten and printed accounts,
restaurant cash memos, receipts, and farmer/workers' ledger pages. The image may be faded,
creased, stained, tilted, low contrast, or written in Punjabi (Gurmukhi), Hindi (Devanagari),
English, or a mixture. Handwriting may be cursive.

TASK: visually inspect the ENTIRE image, including the header, every table row, totals, taxes,
footer and handwritten notes. Do not merely summarize. Transcribe the visible text and preserve
which quantity, item, rate and amount belong to each row. Read columns by their position.

Return ONLY one valid JSON object with exactly this overall structure:
{
  "document_type": "receipt|worker_ledger|other|uncertain",
  "header": {"title":"", "business":"", "serial_number":"", "date":"",
              "waiter_number":"", "table_number":"", "name":""},
  "receipt": {"items":[{"quantity":null,"item":"","rate":null,"amount":null,"confidence":"high|medium|low"}],
              "subtotal":null,"tax":null,"service_charge":null,"grand_total":null,
              "currency":"INR","raw_text":"",
              "uncertain_fields":["field: possible readings"]},
  "entries": [{"worker":"", "date":"YYYY-MM-DD or empty", "quantity":0, "rate":0}],
  "payments": [{"worker":"", "date":"YYYY-MM-DD or empty", "amount":0,
                "kind":"cash or goods", "item":"", "shop":""}]
}

CRITICAL READING RULES:
- Copy text faithfully; do not invent names, dates, item names, quantities, prices or totals.
- If a character or word is uncertain, provide your best reading but mark confidence low and add
  the field plus alternative reading to uncertain_fields. Never silently guess.
- Keep item names in their original script when readable.
- Convert handwritten numeric values to numbers. Use null when a number cannot be read.
- Preserve decimal amounts (for example 6.30 means 6.30, not 630).
- Distinguish printed labels from handwritten values.
- For receipt rows, extract every visible line item with quantity, rate and amount separately.
- Read subtotal, taxes/charges and grand total independently. Do not calculate a missing value
  and present it as if it was written. You may note a mismatch in uncertain_fields.
- For worker ledger pages, additionally populate entries and payments. Do not turn ordinary
  restaurant bill items into worker payments or crop entries.
- Use empty arrays when no matching data exists.
- Include raw_text as a concise line-by-line transcription of all legible text.
- Output JSON only; no markdown or explanation.
'''

def _media_type(path):
    ext = os.path.splitext(path)[1].lower()
    return {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "image/jpeg")

def _prepare_image(path):
    """Apply gentle contrast/sharpness enhancement; retain original if Pillow fails."""
    try:
        from PIL import Image, ImageEnhance, ImageOps, ImageFilter
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im = ImageOps.autocontrast(im, cutoff=1)
            im = ImageEnhance.Contrast(im).enhance(1.25)
            im = ImageEnhance.Sharpness(im).enhance(1.35)
            # Upscale small photos to help read faint handwriting.
            if max(im.size) < 1800:
                scale = min(2.0, 1800 / max(im.size))
                im = im.resize((int(im.width * scale), int(im.height * scale)), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            im.save(out, format="JPEG", quality=94, optimize=True)
            return out.getvalue(), "image/jpeg"
    except Exception:
        with open(path, "rb") as f:
            return f.read(), _media_type(path)

def extract_from_image(path):
    image_bytes, mime = _prepare_image(path)
    encoded = base64.standard_b64encode(image_bytes).decode("ascii")
    contents = [{"parts": [{"inline_data": {"mime_type": mime, "data": encoded}},
                           {"text": PROMPT}]}]
    result = parse_json(ai.generate(contents, json_mode=True, task="photo_scan"))
    result.setdefault("document_type", "uncertain")
    result.setdefault("header", {})
    result.setdefault("receipt", {})
    result["receipt"].setdefault("items", [])
    result["receipt"].setdefault("uncertain_fields", [])
    result["receipt"].setdefault("raw_text", "")
    return result
