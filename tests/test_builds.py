#!/usr/bin/env python3
"""Xiaomi has built version 1.1.2_0097 twice. Is the table in patch.py right that translates the addresses? Compares, at every
address that hooks.c, patch.py or a test uses, the code or the text there with the one in the first build. Calls, and words
with an address, have to lead to the translated place. Needs both backups: backup/ and backup/second_clock/.

  test_builds.py
"""
import re, struct, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE.parent / "da14585"))
import patch
BASE = patch.BASE; one, two = (patch.stock(HERE.parent / "backup" / d / "stock_flash_1.bin") for d in ("", "second_clock")); at = patch.SEPTEMBER.at
half = lambda b, a: struct.unpack_from("<H", b, a - BASE)[0]
word = lambda b, a: struct.unpack_from("<I", b, a - BASE)[0]
inside = lambda b, a: BASE <= a < BASE + len(b) - 4

def known(a):
    try: return at(a)
    except ValueError: return None

def target(b, a): h, l = half(b, a), half(b, a + 2); return a + 4 + ((h & 0x7FF) << 12 | (l & 0x7FF) << 1) - ((h & 0x400) << 13)

def same_word(x, y, notes, where):
    """A loaded value: a number, or an address"""
    if BASE <= x < BASE + 0x18000 and not x & 0xFFF == 0:
        t = known(x & ~1)
        if t is None: notes.append(f"{where:08x} loads {x:08x} -> {y:08x}, not in the table"); return True
        return y == t | x & 1
    return x == y

def follow(b, a):
    """Jumps without a condition: the compiler puts constants and pieces of functions in other places"""
    for _ in range(4):
        if half(b, a) >> 11 != 0x1C: break
        a += 4 + (half(b, a) & 0x3FF) * 2 - (half(b, a) & 0x400) * 2
    return a

def compare(a, n=24):
    """n instructions from there on, up to the end of the function -> number of equal ones, what is not certain, or the difference"""
    x, y, notes = a, at(a), []
    for i in range(n):
        x, y = follow(one, x), follow(two, y); p, q = half(one, x), half(two, y); size = 2
        if p >> 11 == 0x1E and half(one, x + 2) >> 14 == 3:                    # bl
            s, t = target(one, x), target(two, y); size = 4
            if BASE <= s < BASE + 0x18000:
                if known(s) is None: notes.append(f"{x:08x} calls {s:08x} -> {t:08x}, not in the table")
                elif known(s) != t: return i, notes, f"{x:08x} calls {s:08x}, there {t:08x}"
            elif s != t: return i, notes, f"{x:08x} calls {s:08x}, there {t:08x}"
        elif p >> 12 == 13 and p >> 8 == q >> 8:                                # a jump with a condition
            s, t = (z + 4 + (v & 127) * 2 - (v & 128) * 2 for z, v in ((x, p), (y, q)))
            if s - x != t - y and known(s) is not None and known(s) != t: return i, notes, f"{x:08x} jumps to {s:08x}, there {t:08x}"
            if s - x != t - y and known(s) is None: notes.append(f"{x:08x} jumps to {s:08x} -> {t:08x}, not in the table")
        elif p >> 11 == 9 and q >> 8 == p >> 8:                                 # ldr rx, [pc, #n]
            s, t = (x + 4 & ~3) + (p & 255) * 4, (y + 4 & ~3) + (q & 255) * 4
            if inside(one, s) and inside(two, t) and not same_word(word(one, s), word(two, t), notes, x): return i, notes, f"{x:08x} loads {word(one, s):08x}, there {word(two, t):08x}"
        elif p >> 11 == 0x14 and q >> 11 == 0x14: pass                          # adr: a text
        elif p != q: return i, notes, f"{x:08x}: {p:04x}, there {q:04x}"
        if p >> 8 == 0xBD or p & 0xFF87 == 0x4700: return i + 1, notes, None    # pop {.., pc}, bx
        x += size; y += size
    return n, notes, None

# Looked at one by one: other instructions, but they do the same
FINE = {0x07FC1236: ("07fc1236: fba5, there fb9f", "in the middle of a call, only the example of a place where a program has crashed"),
        0x07FCA922: ("07fca92a: 3030, there 302c", "one variable less in front of the content of the display, at() knows it"),
        0x07FCADD6: ("07fcadd8 loads 07fd4700, there 07fd46d0", "counts from another place, reaches the same variable"),
        0x07FCAE90: ("07fcae94 loads 07fd4700, there 07fd46d0", "counts from another place, reaches the same variable")}
ALONE = {0x07FC00A0, 0x07FC01A0, patch.A1_SHOW, *range(0x07FCC3B4, 0x07FCC4FC, 2)}      # the boot loader, the same in both clocks, and the drivers for A1, which are different programs

if __name__ == "__main__":
    fails = 0; uses = {}
    for f in ("da14585/hooks.c", "da14585/patch.py", "tests/test_days.py", "tests/test_emulated.py", "tests/test_update.py"):
        text = (HERE.parent / f).read_text()
        if f.endswith("patch.py"): text = text[text.index("BUILDS ="):]
        for g in re.finditer(r"0x07F[CD][0-9A-Fa-f]{4}", text): uses.setdefault(int(g[0], 16) & ~1, set()).add(f.split("/")[1])
    code = [a for a in sorted(uses) if a < 0x07FCCA60]; data = [a for a in sorted(uses) if 0x07FCCA60 <= a < BASE + len(one)]; rest = [a for a in sorted(uses) if a >= BASE + len(one)]
    for a in code:
        if a <= BASE or known(a) is None: ok = a <= BASE or a in ALONE; fails += not ok; print("ok  " if ok else "FAIL", f"{a:08x}: {'start of the RAM' if a <= BASE else 'only for one of the builds' if ok else 'NOT IN THE TABLE'}, used by {', '.join(sorted(uses[a]))}"); continue
        if 0x07FC0600 <= a < 0x07FC0610 or a == 0x07FC916C or a == 0x07FC3F68: n, notes, bad = 1, [], None if a == 0x07FC3F68 and one[a - BASE:a - BASE + 14] == two[at(a) - BASE:at(a) - BASE + 14] or a != 0x07FC3F68 and at(word(one, a) & ~1) == word(two, at(a)) & ~1 else "other contents"      # words and a text
        else: n, notes, bad = compare(a)
        fine = FINE.get(a, ("", ""))[0] == (bad or ""); fails += not fine; print("ok  " if fine else "FAIL", f"{a:08x} -> {at(a):08x}: {bad or f'{n} instructions'}", *(f"({x})" for x in [*notes, *FINE.get(a, ("",))[1:]]))
    for name, (lo, hi) in patch.AREAS.items():
        if name == "epd": continue
        same = one[lo - BASE:hi - BASE] == two[at(lo) - BASE:at(hi) - BASE]; fails += not same; print("ok  " if same else "FAIL", f"area {name}: the same debug texts in both builds")
    print("     data:", ", ".join(f"{a:08x} -> {known(a) or 0:08x}" for a in data)); print("     variables:", ", ".join(f"{a:08x} -> {known(a) or 0:08x}" for a in rest))
    print("FAILED" if fails else "ALL PASS"); sys.exit(bool(fails))
