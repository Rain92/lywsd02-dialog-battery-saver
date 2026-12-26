#!/usr/bin/env python3
"""Runs the original and the patched machine code in an emulator (pip install unicorn xiaomi-ble)
and compares what reaches the display, the pins after a wake-up and the transmitted packets.

  test_emulated.py PATCHED.bin [--short-waveform] [--rare-connect] [--ppm X] [--summer-time]      needs the backup of the clock with RAM and boot ROM, see clocks.py
"""
import calendar, re, struct, sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn.arm_const import *

from clocks import A as place, HERE, SECOND, flash as backup, ram, rom, stock

BASE, STOP = 0x07FC0000, 0x07FD7FF0
hooks_c = (HERE.parent / "da14585/hooks.c").read_text()
patched = Path(sys.argv[1]).read_bytes()


TASK_STATE = 0x07F1BF1A
TIMER, TICK, PACKET, SENSOR_BUSY, MEASURE, FLASH_SLEEP, HISTORY_0, FLASH_READ, FLASH_ERASE, FLASH_WRITE, RECORD, CHIP_SET, CHIP_READ = map(place, (
    0x07FC3DC0, 0x07FC8180, 0x07FC6800, 0x07FC9482, 0x07FC9542, 0x07FC4E12, 0x07FC0F30, 0x07FC981C, 0x07FC99F4, 0x07FC9996, 0x07FCA3CE, 0x07FC8F2C, 0x07FC8F8C))
PLACES = {TASK_STATE, TIMER, TICK, PACKET, SENSOR_BUSY, MEASURE, FLASH_SLEEP, HISTORY_0, FLASH_READ, FLASH_ERASE, FLASH_WRITE, RECORD, CHIP_SET, CHIP_READ}

class Clock:
    def __init__(self, image):
        mem = bytearray(ram)                                     # the running system, with the new program in it
        mem[place(0x07FD1A4C) - 0x07FC0000] = 1                  # with the display LN
        for i, (a, b) in enumerate(zip(stock, image)):
            if a != b: mem[i] = b
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        u.mem_map(0x07F00000, 0x20000); u.mem_write(0x07F00000, rom)
        u.mem_map(BASE, 0x18000); u.mem_write(BASE, bytes(mem))
        for a in (0x40000000, 0x50000000, 0xE0000000): u.mem_map(a, 0x10000)
        self.gpio, self.bus, self.timers, self.adv, self.steps = {}, [], [], [], 0
        self.sda = self.scl = 0; self.cs = 1; self.bits = []; self.state = 2; self.busy = 0; self.sensor = 1; self.log = []; self.rtc = 0; self.flash = None
        u.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=0x50003000, end=0x500030FF)
        u.hook_add(UC_HOOK_CODE, self.code)

    def write(self, u, _, addr, size, val, __):
        a = addr & 0xFF; val &= 0xFFFF
        port, reg = a >> 5, a & 31
        if reg in (2, 4) and port < 4:                           # set / reset register
            old = self.gpio.get(a & ~31, 0)
            self.gpio[a & ~31] = new = old | val if reg == 2 else old & ~val
            if port == 1:
                cs = new & 1
                if cs != self.cs:
                    if cs and self.bits: self.bus.append((len(self.bits), int("".join(map(str, self.bits)), 2)))
                    self.bits = []
                self.cs = cs
            if port == 2:
                scl, self.sda = new >> 4 & 1, new >> 3 & 1
                if scl and not self.scl and not self.cs: self.bits.append(self.sda)
                self.scl = scl
                if (old ^ new) & 4: self.bus.append(("reset", new >> 2 & 1))
        else:
            self.gpio[a] = val

    def ret(self, val=0):
        self.u.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF); self.u.reg_write(UC_ARM_REG_PC, self.u.reg_read(UC_ARM_REG_LR))

    def code(self, u, addr, size, _):
        self.steps += 1
        if addr not in PLACES: return
        r = lambda n: u.reg_read(UC_ARM_REG_R0 + n)
        if addr == TIMER: self.timers.append((r(0), r(1))); self.ret(5)
        elif addr == TASK_STATE: self.ret(self.state)
        elif addr == TICK and self.state == 3: self.ret(0)  # connected: the original's notifications are not modelled
        elif addr == PACKET: self.adv.append(bytes(u.mem_read(r(0), r(1)))); self.ret(0)
        elif addr == SENSOR_BUSY: self.ret(self.busy)             # sensor busy?
        elif addr == MEASURE: self.log.append('measure'); self.busy = self.sensor; self.ret(0)
        elif addr == FLASH_SLEEP: self.log.append('flash asleep'); self.ret(0)
        elif addr == HISTORY_0: self.ret(0)
        elif self.flash and addr == FLASH_READ: u.mem_write(r(0), bytes(self.flash[r(1):r(1) + r(2)])); self.ret(0)
        elif self.flash and addr == FLASH_ERASE: self.log.append(("erase", r(0))); self.flash[r(0):r(0) + 4096] = b"\xff" * 4096; self.ret(0)
        elif self.flash and addr == FLASH_WRITE: self.log.append(("write", r(1))); self.flash[r(1):r(1) + r(2)] = u.mem_read(r(0), r(2)); self.ret(0)
        elif addr == RECORD: self.log.append('hourly record'); self.ret(0)
        elif addr == CHIP_SET: self.log.append(("chip set", r(0))); self.rtc = r(0); self.ret(0)
        elif addr == CHIP_READ: self.log.append("chip read"); t = self.rtc; u.mem_write(place(0x07FD465C), bytes([t // 3600 % 24, t // 60 % 60, t % 60])); u.mem_write(place(0x07FD4660), struct.pack("<I", t)); self.ret(0)

    def call(self, addr, *args):
        u = self.u; self.steps = 0
        for i, a in enumerate(args): u.reg_write(UC_ARM_REG_R0 + i, a & 0xFFFFFFFF)
        u.reg_write(UC_ARM_REG_SP, place(0x07FD7E00)); u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(addr | 1, STOP, count=3_000_000)
        assert u.reg_read(UC_ARM_REG_PC) == STOP, f"{addr:08x} did not return, PC {u.reg_read(UC_ARM_REG_PC):08x}"
        return self.steps

    def take(self): b, self.bus = self.bus, []; return b
    def poke(self, a, *v): self.u.mem_write(a, bytes(v))
    def peek(self, a, n=1): return bytes(self.u.mem_read(a, n))


fails = 0
def check(ok, text):
    global fails; fails += not ok; print("ok  " if ok else "FAIL", text)


D = place(0x07FD46D0)
A, B = Clock(stock), Clock(patched)
def both(addr, *args, setup=None):
    out = []
    for c in (A, B):
        if setup: setup(c)
        c.take(); n = c.call(addr, *args); out.append((c.take(), n))
    return out

print("--- bytes on the display's lines, original against patched")
def time_values(h, m, t, hum):
    def f(c): c.poke(D + 15, h, m, 0); c.poke(place(D + 28), *struct.pack("<h", t)); c.u.mem_write(place(0x07FD45FA), struct.pack("<h", t)); c.poke(D + 2, hum); c.poke(D + 10, 1)
    return f
def commands(words):                                             # [(command, data bytes)]
    out = []
    for n, v in words: out.append((v, [])) if v < 256 else out[-1][1].append(v & 255)
    return out
for c in (A, B): c.call(place(0x07FCB860)); c.take(); c.u.mem_write(place(0x07FD472B), bytes([0, 3]) + bytes(17))       # cleared, medium waveform
PLUS, MINUS = 0x40, 0x80
def wave(*parts):                                                # frames of the parts -> 15 bytes
    return [x for g in parts for x in (*g, 1)] + [0] * (15 - 3 * len(parts))
def waves(w, b):                                                 # white and black frames -> waveforms for the three kinds of update
    x = (w + 1) // 3
    v = {"both ways": {0x20: wave((PLUS | w - 2 * x, MINUS | b), (PLUS | x,) * 2), 0x24: wave((MINUS | w - 2 * x, MINUS | b), (MINUS | x,) * 2), 0x25: wave((PLUS | w - 2 * x, PLUS | b), (PLUS | x,) * 2)},
         "only white": {0x20: wave((PLUS | w // 2,) * 2), 0x24: wave((MINUS | w // 2,) * 2), 0x25: wave((PLUS | w // 2,) * 2)},
         "only black": {0x20: wave((MINUS | b // 2,) * 2), 0x24: wave((MINUS | b // 2,) * 2), 0x25: wave((PLUS | b // 2,) * 2)}}
    for k in v.values(): k[0x23] = k[0x26] = k[0x20]
    return v
setting = lambda name: int(re.search(rf"#define {name}\s+(\d+)", hooks_c)[1])
WARM, SHORT = setting("WARM"), "--short-waveform" in sys.argv
COOL, W0, W1, BLACK = setting("COOL"), setting("WHITE_FRAMES"), setting("WHITE_WARM"), setting("BLACK_FRAMES")
white = lambda t: W0 - (min(W0 - W1, max(0, t - COOL) * (((W0 - W1) * 1024 + WARM - COOL - 1) // (WARM - COOL)) // 1024) & ~1)      # frames at t / 100 degrees
stock_wave = waves(92, 30)["both ways"]
check((white(COOL), white(WARM), white((COOL + WARM) // 2)) == (W0, W1, W0 - ((W0 - W1) // 2 & ~1)), f"frames to white: {white(COOL)} at {COOL / 100} C, {white((COOL + WARM) // 2)} in the middle, {white(WARM)} at {WARM / 100} C")
for h, m, t, hum, name in ((2, 41, 2620, 39, "only black"), (23, 59, -712, 99, "both ways"), (10, 0, 88, 5, "both ways"), (10, 5, 88, 5, "both ways"), (10, 6, 88, 5, "only black"),
                           (10, 7, 88, 5, "both ways"), (10, 8, 88, 5, "only black"), (10, 9, 88, 5, "only white"), (10, 9, 88, 5, "only black"),
                           (10, 9, COOL, 5, "both ways"), (10, 5, 1950, 5, "both ways"), (10, 6, 1950, 5, "only black"), (10, 7, 2222, 5, "both ways"), (10, 5, WARM, 5, "both ways"), (10, 6, WARM, 5, "only black"), (10, 8, WARM, 5, "only black"), (10, 9, WARM, 5, "only white"), (23, 59, 2105, 41, "both ways")):
    want = (waves(40, 40) if SHORT else waves(white(t), BLACK))[name]
    both(place(0x07FCA922), setup=time_values(h, m, t, hum))
    last = B.peek(place(0x07FD472D), 17); (a, na), (b, nb) = both(place(0x07FCB3D0), place(0x07FD4700))
    ca, cb = commands(a), commands(b); at = [x[0] for x in cb].index(0x1C) if (0x1C, [v ^ 255 for v in last] + [128]) in cb else 0; also = cb.pop(at) if at else None; same = [x for x in ca if not 0x20 <= x[0] <= 0x26] == [x for x in cb if not 0x20 <= x[0] <= 0x26]
    check(also and cb[at][0] == 0x18, f"update {h:02}:{m:02}: first tells the display's chip which picture it shows")
    check(len(a) == 113 == len(b) - 19 and all(x[0] == 9 for x in a + b) and same and [x[0] for x in ca] == [x[0] for x in cb], f"update {h:02}:{m:02} {t / 100:.1f} C {hum} %: same picture and settings; {na} -> {nb} instructions")
    check(all(dict(ca)[k] == v for k, v in stock_wave.items()) and all(dict(cb)[k] == v for k, v in want.items()), f"   waveform: {name}, {sum((v[0] & 63) + (v[1] & 63) + (v[3] & 63) + (v[4] & 63) for v in [want[0x24]])} frames")
for addr, name in ((place(0x07FCB8C4), "switch on"), (place(0x07FCB7CA), "switch off"), (place(0x07FCB8D2), "full refresh"), (place(0x07FCB860), "clear at power-up"), (place(0x07FCB82A), "reset")):
    (a, na), (b, nb) = both(addr); check(a == b and len(a) > 0, f"{name}: {len(a)} words, equal; {na} -> {nb} instructions")

print("--- pins after a wake-up")
sym = lambda at: at + 4 + ((lambda h, l: ((h & 0x7FF) << 12 | (l & 0x7FF) << 1) - ((h & 0x400) << 13))(*struct.unpack("<HH", patched[at - BASE:at - BASE + 4])))
pads = sym(place(0x07FC4C20))
regs = {"P1 level": 0x20, "P2 level": 0x40, "P0_7": 0x14, "P1_0": 0x26, "P1_1": 0x28, "P2_2": 0x4A, "P2_3": 0x4C, "P2_4": 0x4E}
A.gpio.clear(); A.call(place(0x07FCA488)); before = {k: A.gpio.get(v, 0) for k, v in regs.items()}
B.gpio.clear(); n1 = B.call(pads); first = {k: B.gpio.get(v, 0) for k, v in regs.items()}
check(first == before, "before the first heartbeat: the original routine")

print("--- one minute with the patched program")
heart = struct.unpack("<I", patched[place(0x07FC916C) - BASE:][:4])[0] & ~1
values = sym(place(0x07FC9510))
for i, v in ((20, 0), (25, 1), (8, 0), (22, 0), (24, 0), (26, 0), (18, 0), (10, 0)): B.poke(D + i, v)
def tick(now, step):                                             # one heartbeat, step seconds after the last
    B.timers.clear(); B.adv.clear(); B.log.clear(); B.take(); B.busy = 0
    B.poke(place(0x07FD4654), 1, 0, 1, 0); B.u.mem_write(place(0x07FD4654) + 12, struct.pack("<I", now - step)); B.call(heart)
def measured(t, h):
    B.busy = 0; B.u.mem_write(place(0x07FD6000), bytes([t >> 8 & 255, t & 255, h])); B.call(values, place(0x07FD6000))
hour = 1798250400 // 86400 * 86400 + 7 * 3600
tick(hour + 17 * 60, 1)
check(B.log == ["measure", "flash asleep"] and not B.take(), f"second 0: {B.log}, display waits for the values")
check([t[0] for t in B.timers] == [6000], f"next heartbeat in {B.timers[0][0] / 100:.0f} s")
measured(2620, 39); w = B.take(); check(w == [("reset", 0), ("reset", 1), (9, 4)] and B.timers[-1][0] == 10, f"values arrive: display reset and switched on {w}, then {B.timers[-1][0] * 10} ms")
shown = lambda: B.peek(place(0x07FD4700), 4)
check(shown() == bytes([0, 7, 1, 7]), f"picture says {shown().hex(' ')}")
state, nxt = B.timers[-1][1], None
B.timers.clear(); B.call(state & ~1); w = B.take(); check(len(w) == 132 and w[-1] == (9, 0x12), f"picture sent, {len(w)} words, refresh started")
first, poll = B.timers[-1]; check(first in ([86, 45] if SHORT else [n * 102 // 100 + 5 - W0 + W1 for n in (W0 + BLACK, W0)] + [BLACK * 102 // 100 + 5]), f"looks at the busy line after {first * 10} ms")
levels = [0, 0, 0x80]; polls = 0
while True:
    B.u.mem_write(0x50003000, struct.pack("<H", levels[polls])); B.timers.clear(); B.call(poll & ~1); w = B.take()
    if w: break
    polls += 1; check(B.timers[-1][0] == 1, "still busy: again in 10 ms")
check(w == [(9, 2), (9, 0x103)] and B.peek(D + 20) == b"\0" and not B.timers, f"ready: switched off at once {[hex(x[1]) for x in w]}, no timer left")
B.gpio.clear(); n2 = B.call(pads); second = {k: B.gpio.get(v, 0) for k, v in regs.items()}
check(second == before, f"pins after later wake-ups as before: {n1} -> {n2} instructions {'' if second == before else (before, second)}")
tick(hour + 30 * 60, 60); measured(2620, 39); w = B.take()
check(w[:2] == [("reset", 0), ("reset", 1)] and w[2:] == [(9, 4)], f"minute 30: full refresh at once {w}")
B.timers.clear(); B.call(state & ~1); w = B.take(); check(len(w) == 98 and shown() == bytes([0, 7, 3, 0]), f"picture sent twice, {len(w)} words, says {shown().hex(' ')}")
new = B.peek(place(0x07FD472D), 17); B.call(place(0x07FCA922)); check([x[1] & 255 for x in w if x[1] > 255][-18:-1] == [v ^ 255 for v in new], "it is the new picture, not the last one")
B.u.mem_write(0x50003000, struct.pack("<H", 0x80)); first, poll = B.timers[-1]; B.timers.clear(); B.call(poll & ~1); w = B.take()
check(first == 290 and w == [(9, 2), (9, 0x103)] and B.peek(D + 20) == b"\0", f"after {first * 10} ms switched off {[hex(x[1]) for x in w]}")

SUMMER = "--summer-time" in sys.argv
def set_time(t): global clock_time; clock_time = t; B.u.mem_write(place(0x07FD4654) + 12, struct.pack("<I", t))
step = 60; seconds = []; set_time(hour + 40 * 60)
def beat(standstill=False, wrong=None):                                  # one heartbeat; each one says when the next is due
    global clock_time, step
    clock_time += step; B.rtc = clock_time; B.timers.clear(); B.log.clear(); B.busy = 0; B.call(heart); B.poke(D + 20, 0); B.busy = 0; B.call(values, place(0x07FD6000)); B.poke(D + 20, 0)
    due = [(d, f) for d, f in B.timers if d == 1 or f == heart | 1]; polls, old = 0, clock_time
    while due[0][1] != heart | 1:                            # looks every 10 ms whether the chip has changed
        polls += 1; B.rtc += polls == 5 and not standstill; true = B.rtc; B.rtc = wrong if polls == 3 and wrong is not None else true
        B.timers.clear(); B.call(due[0][1] & ~1); due = B.timers[:]; assert len(due) == 1 and polls < 255; B.rtc = true if B.rtc == wrong else B.rtc
    read, clock_time = clock_time + (polls >= 5 and not standstill), B.rtc; seconds.append(old % 60); step = due[0][0] // 100
    return polls, [x[1] - read for x in B.log if x[0] == "chip set"], [x if isinstance(x, str) else x[0] for x in B.log if "chip" in x or "chip set" in x]
if "--ppm" in sys.argv:
    print("--- error of the time chip")
    ppm = float(sys.argv[sys.argv.index("--ppm") + 1]); k = round(abs(ppm) * 10)
    area = lambda: struct.unpack("<54I", B.peek(place(0x07FCE998), 216))
    beat(); a = area(); beat(); b = area(); at = [place(0x07FCE998) + 4 * i for i in range(54) if b[i] - a[i] == 60 * k]
    check(len(at) == 1, f"adds {60 * k / 10:.0f} us per minute")
    B.u.mem_write(at[0], struct.pack("<I", 10_000_000 - 3 * 60 * k + 1)); n0 = len(seconds)       # three minutes before the error reaches one second
    r = [beat() for _ in range(6)]; moved = [x[1] for x in r]; left = struct.unpack("<I", B.peek(at[0], 4))[0]
    check(moved == [[], [], [], [1 if ppm < 0 else -1], [], []], f"moves the chip by {[x for x in moved if x]} s, once"); check(seconds[n0:] == [0, 0, 0, 31, 0, 0], f"   heartbeats at seconds {seconds[n0:]}")
    check([x[0] for x in r] == [0, 0, 0, 5, 0, 0] and r[3][2] == ["chip read"] * 6 + ["chip set", "chip read"], f"   right after it changes: {r[3][2]}")
    want = 1 + (31 + (27 if ppm < 0 else 29) + 60) * k + (80_000 if ppm < 0 else -80_000)            # each step comes 8 ms late
    check(left == want % 2**32, f"   goes on counting from there: {want / 10:.0f} us")
    B.u.mem_write(at[0], struct.pack("<I", 10_000_000 - 1)); r = [beat(standstill=True) for _ in range(4)]
    check([x[0] for x in r] == [0, 250, 0, 0] and not any(x[1] for x in r), f"chip stands still: gives up after {r[1][0]} looks, goes on")
    for wrong in (946_684_800, 2_000_000_000, clock_time + 400 * 86400):
        B.u.mem_write(at[0], struct.pack("<I", 10_000_000 - 1)); r = [beat(wrong=wrong) for _ in range(4)]
        check([x[1] for x in r] == [[], [1 if ppm < 0 else -1], [], []], f"a wrong date is read once ({wrong}): moves the chip by {r[1][1]} s from the right time")
if SUMMER:
    print("--- summer time")
    def minutes(n):                                              # heartbeats -> [(time on the display, moved by)]
        out = []
        for _ in range(n): moved = beat()[1]; h, m = B.peek(D + 15, 2); out.append((f"{h:02}:{m:02}", sum(moved)))
        return out
    at = lambda *t: calendar.timegm((*t, 0)); zone = lambda m: B.u.mem_write(place(0x07FD4688), struct.pack("<h", m)); beat()
    spring = [("01:58", 0), ("01:59", 0), ("01:59", 3600), ("03:00", 0), ("03:01", 0)]
    for year, day in ((2027, 28), (2030, 31), (2035, 25)):
        set_time(at(year, 3, day, 1, 57)); got = minutes(5); check(got == spring, f"{day} March {year}: " + " ".join(f"{t}{f' ({d:+})' if d else ''}" for t, d in got))
    zone(60); set_time(at(2027, 3, 28, 0, 57)); got = minutes(5); check(got == spring, "   the same with the time chip on UTC and time zone +1"); zone(0)
    for t, text in ((at(2027, 3, 21, 1, 57), "a Sunday before"), (at(2027, 3, 29, 1, 57), "the day after"), (at(2027, 4, 25, 1, 57), "April"), (at(2027, 10, 31, 1, 57), "October, too early")):
        set_time(t); got = minutes(5); check(got == [("01:58", 0), ("01:59", 0), ("02:00", 0), ("02:01", 0), ("02:02", 0)], f"   nothing happens: {text}")
    autumn = [("02:58", 0), ("02:59", 0), ("02:59", -3600), ("02:00", 0), ("02:01", 0)]; again = [("02:58", 0), ("02:59", 0), ("03:00", 0), ("03:01", 0), ("03:02", 0)]
    for year, day in ((2027, 31), (2028, 29), (2036, 26)):
        set_time(at(year, 10, day, 2, 57)); got = minutes(5); check(got == autumn, f"{day} October {year}: " + " ".join(f"{t}{f' ({d:+})' if d else ''}" for t, d in got))
        set_time(at(year, 10, day, 2, 57)); check(minutes(5) == again, "   an hour later: 03:00 stays 03:00"); set_time(at(year, 10, day, 3, 57)); minutes(3)
    zone(60); set_time(at(2027, 10, 31, 1, 57)); got = minutes(5); check(got == autumn, "   the same with time zone +1"); set_time(at(2027, 10, 31, 2, 57)); minutes(3); zone(0)
print("--- after a long time without batteries")
HISTORY = range(0x4C000, 0x5F000, 16)
last = max(t for a in HISTORY for t in struct.unpack("<I", backup[a + 4:a + 8]) if t < 0xFFFFFFFF)
records = sum(backup[a:a + 4] != b"\xff" * 4 for a in HISTORY)
for days in (9, 11, 400):
    out = []
    for image in (stock, patched):
        c = Clock(image); c.flash = bytearray(backup); c.rtc = last + days * 86400
        c.call(place(0x07FC9A12)); c.call(place(0x07FCA22E)); c.log.clear(); c.call(place(0x07FC8478))                      # load the settings, look for the last record, check
        out.append((sorted({x[1] for x in c.log if x[0] == "erase"}), struct.unpack("<h", c.peek(place(0x07FD4688), 2))[0], sum(c.flash[a:a + 4] != b"\xff" * 4 for a in HISTORY), c.flash == backup))
    (e, z, n, _), new = out
    check((len(e), z, n) == ((0, 0, records) if days < 10 else (23, 480, 0)) and new == ([], 0, records, True), f"{days} days after the last record: the original erases {len(e)} sectors, time zone {z} min, {n} records left; changed: {len(new[0])} sectors, {new[1]} min, {new[2]} records left")
print("--- packets")
from xiaomi_ble.parser import XiaomiBluetoothDeviceData
from home_assistant_bluetooth import BluetoothServiceInfo
def decode(data):
    i, sd = 0, {}
    while i < len(data):
        n, t = data[i], data[i + 1]
        if t == 0x16: sd[f"0000{data[i + 3]:02x}{data[i + 2]:02x}-0000-1000-8000-00805f9b34fb"] = bytes(data[i + 4:i + n + 1])
        i += n + 1
    assert i == len(data), "packet structure"
    mac = sd["0000fe95-0000-1000-8000-00805f9b34fb"][5:11][::-1].hex(":").upper()
    p = XiaomiBluetoothDeviceData()
    u = p.update(BluetoothServiceInfo(name="LYWSD02", address=mac, rssi=-60, manufacturer_data={}, service_data=sd, service_uuids=[], source=""))
    return {k.key: v.native_value for k, v in u.entity_values.items() if k.key != "signal_strength"}, p.device_type if hasattr(p, "device_type") else None
for minute_, t, h, bat, want in ((17, 2620, 39, 88, {"temperature": 26.2, "humidity": 39.0}), (18, -712, 99, 88, {"temperature": -7.1, "humidity": 99.0}), (21, 2620, 39, 88, {"battery": 88})):
    B.adv.clear(); B.poke(D + 16, minute_); B.poke(place(0x07FD4624), bat); B.u.mem_write(place(0x07FD6000), bytes([t >> 8 & 255, t & 255, h])); B.call(values, place(0x07FD6000))
    got = decode(B.adv[-1]); check(len(B.adv) == 1 and {k: got[0].get(k) for k in want} == want, f"{len(B.adv[-1])} bytes, Home Assistant reads {got[0]}")
    for i, x in enumerate(b"\x02\x01\x06" + B.adv[-1]): B.poke(place(0x07FD693A) + i, x)
c0 = B.peek(place(0x07FD693A) + 11)[0]; B.call(pads); check(B.peek(place(0x07FD693A) + 11)[0] == (c0 + 1) % 256, "each wake-up counts the packet")
print("--- intervals and connections")
def set_minute(m): B.poke(place(0x07FD4654) + 9, m); B.poke(D + 16, m)
def header(minute_, old=0x1D40):                                 # the packet header after a wake-up in this minute
    set_minute(minute_); B.u.mem_write(place(0x07FD601A), struct.pack("<H", old)); B.call(pads); return struct.unpack("<H", B.peek(place(0x07FD601A), 2))[0]
event = struct.unpack("<I", B.peek(place(0x07FD79BC), 4))[0]; slow = int(re.search(r"--adv (\S+)", " ".join(sys.argv))[1]) if "--adv" in sys.argv else 16000; fast = min(slow, 3200)
def interval(minute_, now, mode=0, state=2):                     # what a heartbeat in this minute makes of the controller's interval
    B.u.mem_write(event + 0x6C, struct.pack("<H", now)); B.poke(event + 0x7E, mode); B.state = state
    set_time(hour + (240 + minute_) * 60 - step); beat(); B.state = 2; B.poke(event + 0x7E, 0); return struct.unpack("<H", B.peek(event + 0x6C, 2))[0]
check(struct.unpack("<H", B.peek(event + 0x6C, 2))[0] == 1600 and B.peek(event + 0x7E) == b"\0", "the snapshot of the original has 1600 x 0.625 ms = 1 s here")
interval(7, slow, state=3); got = [interval(8 + i, slow if i == 0 else fast) for i in range(12)]      # a connection, then 12 minutes without
check(got == [fast] * 9 + [slow] * 3 or got == [fast] * 10 + [slow] * 2, f"after a connection: {' '.join(str(round(x * .000625, 1)) for x in got)} s")
got = {m: interval(m, slow) for m in (*range(23, 60), *range(60, 67))}; check({m % 60 for m, x in got.items() if x != slow} == ({0, 30} if fast < slow else set()), f"later {fast * .000625:.0f} s only in minutes 0 and 30, otherwise {slow * .000625:.0f} s")
check(interval(31, fast) == slow and interval(30, slow, mode=2) == slow and interval(30, slow, state=3) == slow and interval(30, 1234) == 1234, "a connection's schedule or an unknown one is left alone")
[interval(m, slow) for m in range(31, 45)]
if "--rare-connect" in sys.argv:
    check(header(17) == 0x1D42 == header(5, 0x1D42) == header(59) and header(0, 0x1D42) == 0x1D40 == header(30, 0x1D42) == header(0), "connections only in minutes 0 and 30")
    interval(46, slow, state=3); interval(47, slow); check(header(17, 0x1D42) == 0x1D40, "and for some minutes after a connection")
else:
    check(header(17) == 0x1D40 == header(0) and header(17, 0x1D42) == 0x1D42, "packet header untouched: anyone may connect")
set_time(hour + 420 * 60 - step); beat(); beat()

print("--- battery")
supply, conversions = 3000, 0                                    # mV at the chip
def adc(u, _, addr, size, val, __):                              # channel 7 is the supply; the others only calibrate
    global conversions
    c = struct.unpack("<H", u.mem_read(0x50001500, 2))[0]
    if addr == 0x50001500: u.mem_write(addr, struct.pack("<H", c & ~2))            # ready at once
    if addr == 0x5000150A: conversions += 1; u.mem_write(addr, struct.pack("<H", int(supply / 3600 * 2047 / 2) if c >> 6 & 15 == 7 else 0x200))
for c in (A, B): c.u.hook_add(UC_HOOK_MEM_READ, adc, begin=0x50001500, end=0x5000150B)
def symbol(c):                                                   # battery symbol in the picture (sent as 0 = black)
    c.poke(D + 10, 1); c.take(); c.call(place(0x07FCA922)); c.call(place(0x07FCB3D0), place(0x07FD4700)); return [v & 255 for n, v in c.take() if v > 255][-7] >> 4 & 1 ^ 1
for supply, low in ((2950, 0), (2750, 0), (2500, 1)):
    for i in range(6): A.call(place(0x07FC80EE))                        # the stock firmware's measurement, mean of six
    minutes = set()
    for m in (*range(31, 59), *range(61, 89)):                   # without minutes 0, 29, 59: no model of clock chip and flash
        n = conversions; tick(hour + m * 60, 60); step = B.timers[-1][0]; minutes |= {m % 60} if conversions > n else set()
        measured(2620, 39); B.poke(D + 20, 0); B.poke(D + 18, 0)
    a, b = A.peek(place(0x07FD4624))[0], B.peek(place(0x07FD4624))[0]
    check(minutes == {5, 10, 15, 20, 25, 35, 40, 45, 50, 55} and step == 6000 and a == b and symbol(A) == symbol(B) == low, f"{supply / 1000:.2f} V: {b} % (original {a} %), symbol {symbol(B)}, measured every 5 minutes, still one wake-up a minute")

print("FAILED" if fails else "ALL PASS"); sys.exit(bool(fails))
