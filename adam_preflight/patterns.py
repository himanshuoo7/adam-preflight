"""ADaM variable-name patterns with placeholders, as the IG writes them.

  xx, zz   two digits, zero-padded (TRT01P, ANL01FL)
  y, w     one or two digits, not zero-padded (CRIT1FL, PH1SDT)
  *        any root (*FL, *GRyN)
Lower-case letters are only ever placeholders: real ADaM names are upper-case.
"""
from __future__ import annotations

import re
from functools import lru_cache

_TOKENS = [
    ("xx", r"(?P<xx>\d{2})"),
    ("zz", r"(?P<zz>\d{2})"),
    ("y", r"(?P<y>[1-9]\d?)"),
    ("w", r"(?P<w>[1-9]\d?)"),
]


@lru_cache(maxsize=None)
def compile_pattern(pat: str) -> re.Pattern:
    out, i, used = [], 0, set()
    while i < len(pat):
        if pat.startswith("--", i):  # SDTM-style domain prefix: --TERM is AETERM, CMTERM ...
            out.append(r"(?P<dd>[A-Z]{2})" if "dd" not in used else r"(?P=dd)")
            used.add("dd")
            i += 2
            continue
        if pat[i] == "*":
            out.append(r"(?P<star>[A-Z0-9_]*?)" if "star" not in used else r"[A-Z0-9_]*?")
            used.add("star")
            i += 1
            continue
        for tok, rx in _TOKENS:
            if pat.startswith(tok, i):
                name = tok
                out.append(rx if name not in used else f"(?P={name})")
                used.add(name)
                i += len(tok)
                break
        else:
            out.append(re.escape(pat[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def has_placeholder(pat: str) -> bool:
    return "*" in pat or "--" in pat or bool(re.search(r"[a-z]", pat))


def matches(pat: str, names) -> list[tuple[str, dict]]:
    """Every name matching the pattern, with its captured placeholder values."""
    rx = compile_pattern(pat)
    out = []
    for n in names:
        m = rx.match(n)
        if m:
            out.append((n, {k: v for k, v in m.groupdict().items() if v is not None}))
    return out


def instantiate(pat: str, caps: dict) -> str:
    """Fill placeholders captured from another name: TRTxxP + {xx: '01'} -> TRT01P."""
    s = pat
    if "dd" in caps:
        s = s.replace("--", caps["dd"], 1)
    for tok in ("xx", "zz"):  # TRT{xx-1}P: the index before the captured one
        if tok in caps:
            s = s.replace("{%s-1}" % tok, str(int(caps[tok]) - 1).zfill(2))
    if "star" in caps and "*" in s:
        s = s.replace("*", caps["star"], 1)
    for tok, _ in _TOKENS:
        if tok in caps:
            s = re.sub(tok, caps[tok], s, count=1) if tok in ("xx", "zz") else \
                re.sub(r"(?<=[A-Z0-9*])" + tok + r"(?=[A-Z0-9]|$)", caps[tok], s, count=1)
    return s
