"""UI text for all supported languages.

Each language is one file in translations/ with one line per key (same order as keys.txt).
To add a language: copy en.txt to xx.txt, translate each line, and add one row to LANGS below.
"""
import os

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "translations")

# code: (native name, speech-recognition code, name used in AI prompts, text direction)
LANGS = {
    "pa": ("ਪੰਜਾਬੀ", "pa-IN", "Punjabi (Gurmukhi script)", "ltr"),
    "hi": ("हिन्दी", "hi-IN", "Hindi (Devanagari script)", "ltr"),
    "en": ("English", "en-IN", "English", "ltr"),
    "bn": ("বাংলা", "bn-IN", "Bengali", "ltr"),
    "mr": ("मराठी", "mr-IN", "Marathi", "ltr"),
    "gu": ("ગુજરાતી", "gu-IN", "Gujarati", "ltr"),
    "ta": ("தமிழ்", "ta-IN", "Tamil", "ltr"),
    "te": ("తెలుగు", "te-IN", "Telugu", "ltr"),
    "kn": ("ಕನ್ನಡ", "kn-IN", "Kannada", "ltr"),
    "ml": ("മലയാളം", "ml-IN", "Malayalam", "ltr"),
    "or": ("ଓଡ଼ିଆ", "or-IN", "Odia", "ltr"),
    "as": ("অসমীয়া", "as-IN", "Assamese", "ltr"),
    "ur": ("اردو", "ur-IN", "Urdu", "rtl"),
    "sa": ("संस्कृतम्", "hi-IN", "Sanskrit (Devanagari script)", "ltr"),
}


def _read(name):
    with open(os.path.join(_DIR, name), encoding="utf-8") as f:
        return f.read().rstrip("\n").split("\n")


KEYS = _read("keys.txt")
TR = {}
for _code in LANGS:
    _lines = _read(_code + ".txt")
    if len(_lines) != len(KEYS):
        raise ValueError(f"translations/{_code}.txt has {len(_lines)} lines, expected {len(KEYS)}")
    TR[_code] = dict(zip(KEYS, _lines))


def tr(code, key):
    return TR.get(code, TR["en"]).get(key) or TR["en"].get(key, key)


# ---- built-in crops: key -> {unit, rate, names{lang: name}} ----
CROPS = []
_rows = _read("crops.txt")
_header = _rows[0].split("|")
for _r in _rows[1:]:
    _p = _r.split("|")
    _d = dict(zip(_header, _p))
    CROPS.append({"key": _d["key"], "unit": _d["unit"], "rate": float(_d["rate"]),
                  "names": {c: _d[c] for c in LANGS if c in _d}})
CROP_BY_KEY = {c["key"]: c for c in CROPS}
