"""Reference prices from your rate-list workbook (sheet "Variant Split", column "+1000").
A product whose title matches a model+variant in the sheet is only alerted when its price is <= that reference."""
import os, re
from typing import Dict, List, Optional, Tuple

SUFFIX = {"pro", "plus", "ultra", "max", "lite", "neo", "se", "fe", "power", "edge", "air", "mini", "go", "play",
          "turbo", "prime", "note", "flip", "fold", "gt", "x", "r", "s", "a"}


def _tok(s: str) -> List[str]:
    s = (s or "").lower().replace("+", " plus ").replace("&", " ")
    return re.findall(r"[a-z]+|\d+", s)


def title_variant(title: str) -> Optional[str]:
    t = (title or "").lower()
    ram = re.search(r"(\d+)\s*gb\s*ram", t)
    sto = re.search(r"(\d+)\s*(gb|tb)\s*(?:storage|rom|ssd|internal)", t) or re.search(r"(\d+)\s*(tb)\b", t)
    if ram and sto:
        n = int(sto.group(1)) * (1024 if sto.group(2) == "tb" else 1)
        n = 1024 if n == 1024 else n
        return f"{int(ram.group(1))}/{n}"
    return None


class RefPrices:
    def __init__(self, path: str, sheet: str = "Variant Split"):
        self.path, self.sheet, self.mtime = path, sheet, 0.0
        self.rows: List[Tuple[frozenset, Optional[str], float, str]] = []
        self.load()

    def load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        import openpyxl
        m = os.path.getmtime(self.path)
        if m == self.mtime:
            return
        ws = openpyxl.load_workbook(self.path, data_only=True, read_only=True)[self.sheet]
        best: Dict[Tuple[frozenset, Optional[str]], Tuple[float, str]] = {}
        for r in list(ws.iter_rows(min_row=2, values_only=True)):
            if not r or not r[1] or (len(r) > 10 and r[10]) or re.search(r"\d+/\d+", str(r[1])):
                continue                      # flagged / unsplit rows are ambiguous: never used as a reference
            rate = r[5] if isinstance(r[5], (int, float)) else (round(r[4], -2) if isinstance(r[4], (int, float)) else None)
            if rate is None:
                continue
            ref = r[6] if isinstance(r[6], (int, float)) else rate + 1000
            toks = frozenset(_tok(r[1]))
            if not toks:
                continue
            k = (toks, r[2])
            if k not in best or ref < best[k][0]:       # duplicate spellings: keep the strictest (lowest) reference
                best[k] = (float(ref), f"{r[1]} {r[2] or ''}".strip())
        self.rows = [(k[0], k[1], v[0], v[1]) for k, v in best.items()]
        self.mtime = m

    def match(self, title: str) -> Optional[Tuple[float, str]]:
        self.load()
        T = set(_tok(title))
        var = title_variant(title)
        best = None
        for toks, v, ref, name in self.rows:
            if not toks <= T:
                continue
            if v and var != v:
                continue
            if (T - toks) & SUFFIX & {"pro", "plus", "ultra", "max", "lite", "neo", "se", "fe", "power", "edge", "air", "mini", "r", "s", "x", "t"}:
                continue
            score = (len(toks), 1 if v else 0)
            if best is None or score > best[0]:
                best = (score, ref, name)
        return (best[1], best[2]) if best else None