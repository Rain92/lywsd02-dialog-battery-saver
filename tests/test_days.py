#!/usr/bin/env python3
"""Runs the original and the changed program for hours in an emulator, with their timers and wake-ups and a simulated
display of each kind that fits (LN, A1, WF, W2, W3), and looks at the picture every minute (pip install unicorn).

  test_days.py PATCHED.bin [HOURS]        10 if not given, from 21:27 on; needs backup/ of the clock; for images without --night
"""
import heapq, random, struct, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC

BK = Path(__file__).resolve().parent.parent / "backup"; BASE, STOP, DISP = 0x07FC0000, 0x07FD7FF0, 0x07FD46D0
rom, ram = (BK / "boot_rom.bin").read_bytes(), (BK / "stock_ram_running.bin").read_bytes()
stock = (BK / "stock_flash_1.bin").read_bytes()[0x4040:0x4040 + 70556]


class Display:
    """9 bits per word, the first says "data". lines: (port, pin) of select, data, clock, reset (0 = reset)"""
    def __init__(self):
        self.level, self.bits, self.log, self.picture, self.data, self.command = [1, 0, self.clock, 1], [], [], None, [], 0
        self.on, self.pumped, self.until = None, 0.0, 0.0                 # charge pump: on since, seconds altogether; busy until
    def pins(self, ports, now):
        old, (sel, sda, clk, rst) = self.level, [ports[p] >> n & 1 for p, n in self.lines]; self.level = [sel, sda, clk, rst]
        if rst != old[3]: self.log.append((now, "reset")) if rst else self.pump(False, now)
        if clk and not old[2] and not sel and rst: self.bits.append(sda)
        if sel and not old[0] and self.bits:
            assert len(self.bits) == 9, f"{len(self.bits)} bits at {now}"; v = int("".join(map(str, self.bits[1:])), 2)
            if self.bits[0]: self.data.append(v)
            else: self.end(now); self.command, self.data = v, []; self.start(v, now)
        if sel != old[0]: self.bits = []
    def pump(self, on, now):
        if on and self.on is None: self.on = now
        if not on and self.on is not None: self.pumped += now - self.on; self.on = None
    def refresh(self, now): self.picture = self.new; self.until = now + self.takes; self.log.append((now, "refresh", self.kind)); assert self.on is not None, "refresh without charge pump"
    def end(self, now): pass
    kind, takes, new = 0, 1.2, None

class LN(Display):
    lines, clock, number, send, pictures = ((1, 0), (2, 3), (2, 4), (2, 2)), 0, 1, 0x07FCB3D0, 1      # pictures: for a full refresh, with the changed program
    def end(self, now):                                                  # a command with its data is complete
        if self.command == 0x18: self.new = bytes(x ^ 255 for x in self.data[:17])
        if self.command == 0x24: self.kind = "full" if self.data[0] & 63 > 40 and self.data[3] & 63 > 40 else "normal"
    def start(self, v, now):
        if v in (0x04, 0x02): self.pump(v == 4, now)
        if v == 0x12: self.refresh(now)

class WF(LN): number, send, pictures = 0, 0x07FCBB36, 3                  # the lines and commands of LN; an update, then the picture inverted and right
class W2(WF): number = 2
class W3(WF): number = 3

class A1(Display):
    lines, clock, number, send, pictures = ((2, 2), (1, 0), (1, 1), (2, 4)), 1, 6, 0x07FCC59E, 2
    def __init__(self): super().__init__(); self.words = []
    def end(self, now):
        if self.command == 0xA8: self.new = bytes(self.data)
    def start(self, v, now):
        self.words = self.words[-6:] + [v]
        if v in (0x2B, 0x28): self.pump(v == 0x2B, now)
        if v in (0x62, 0x64, 0x65): self.kind = {0x62: "fast", 0x64: "full", 0x65: "clear"}[v]      # the last command of each setting
        if v == 0xAF: self.refresh(now)


class Clock:
    """One program with a display, timers and sleep"""
    def __init__(self, image, display):
        mem = bytearray(ram)                                             # the running system, with the new program in it
        for i, (a, b) in enumerate(zip(stock, image)):
            if a != b: mem[i] = b
        self.image, self.display, self.now, self.queue, self.n, self.state, self.busy, self.wakes, self.glitches = image, display, 0.0, [], 0, 2, 0, 0, 0
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS); u.mem_map(0x07F00000, 0x20000); u.mem_write(0x07F00000, rom); u.mem_map(BASE, 0x18000); u.mem_write(BASE, bytes(mem))
        for a in (0x40000000, 0x50000000, 0xE0000000): u.mem_map(a, 0x10000)
        self.poke(0x07FD1A4C, display.number); self.poke(0x07FD4750, *bytes(21)); self.port, self.latched, self.epoch = [0] * 4, False, 0
        for i, v in ((20, 0), (25, 1), (8, 0), (22, 0), (24, 0), (26, 0), (18, 0), (10, 1)): self.poke(DISP + i, v)      # display idle
        u.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=0x50003000, end=0x500030FF); u.hook_add(UC_HOOK_MEM_READ, self.read, begin=0x50003000, end=0x50003001); u.hook_add(UC_HOOK_MEM_READ, self.adc, begin=0x50001500, end=0x5000150B)
        nothing = lambda: 0
        self.at = {0x07FC3DC0: self.timer, 0x07FC3E00: self.cancel, 0x07F1BF1A: lambda: self.state, 0x07FC9482: lambda: self.busy, 0x07FC9542: self.measure, 0x07FC8F8C: self.sync,
                   0x07FC6800: nothing, 0x07FC4E12: nothing, 0x07FC0F30: nothing, 0x07FCA3CE: nothing, 0x07FC8F2C: nothing, 0x07F1003A: nothing}      # packet, flash memory, history, time chip, notification
        for a in self.at: u.hook_add(UC_HOOK_CODE, self.code, begin=a, end=a)
    def poke(self, a, *v): self.u.mem_write(a, bytes(v))
    def arg(self, n): return self.u.reg_read(UC_ARM_REG_R0 + n)
    def code(self, u, addr, *_): v = self.at[addr](); u.reg_write(UC_ARM_REG_R0, v or 0); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    def timer(self): self.n = self.n % 250 + 1; heapq.heappush(self.queue, (round(self.now + self.arg(0) / 100, 3), self.n, self.arg(1))); return self.n
    def cancel(self): h = self.arg(0); self.queue = [q for q in self.queue if q[1] != h]; heapq.heapify(self.queue)
    def measure(self): self.busy = 1; heapq.heappush(self.queue, (round(self.now + .02, 3), 251, 0))
    def sync(self): t = int(self.epoch + self.now); self.poke(0x07FD465C, t // 3600 % 24, t // 60 % 60, t % 60); self.poke(0x07FD4660, *struct.pack("<I", t))
    def read(self, u, *_): self.now += 1e-6; u.mem_write(0x50003000, struct.pack("<H", 0x80 * (self.now >= self.display.until)))
    def adc(self, u, _, addr, *__):                                      # battery: 3.0 V
        c = struct.unpack("<H", u.mem_read(0x50001500, 2))[0]
        if addr == 0x50001500: u.mem_write(addr, struct.pack("<H", c & ~2))
        if addr == 0x5000150A: u.mem_write(addr, struct.pack("<H", 852 if c >> 6 & 15 == 7 else 0x200))
    def write(self, u, _, addr, size, v, __):
        port, reg = (addr & 0xFF) >> 5, addr & 31
        if reg in (0, 2, 4): self.port[port] = v & 0xFFFF if reg == 0 else self.port[port] | v if reg == 2 else self.port[port] & ~v
        if not self.latched: self.display.pins(self.port, self.now)
    def call(self, addr, *args):
        u = self.u
        for i, a in enumerate(args): u.reg_write(UC_ARM_REG_R0 + i, a & 0xFFFFFFFF)
        u.reg_write(UC_ARM_REG_SP, 0x07FD7E00); u.reg_write(UC_ARM_REG_LR, STOP | 1); u.emu_start(addr | 1, STOP, count=20_000_000)
        assert u.reg_read(UC_ARM_REG_PC) == STOP, f"{addr:08x} did not return, PC {u.reg_read(UC_ARM_REG_PC):08x}"
    def target(self, at): h, l = struct.unpack_from("<HH", self.image, at - BASE); return at + 4 + ((h & 0x7FF) << 12 | (l & 0x7FF) << 1) - ((h & 0x400) << 13)
    def wake(self):                                                      # the pin registers are lost in the sleep, the pins keep their level until the routine has set them again
        old = self.display.level[:]; self.wakes += 1; self.latched = True; self.port[:] = [0] * 4; self.call(self.target(0x07FC4C20)); self.latched = False; self.display.pins(self.port, self.now)
        self.glitches += [old[i] for i in (0, 2, 3)] != [self.display.level[i] for i in (0, 2, 3)] and self.wakes > 1
    def connect(self, on):
        self.state = 3 if on else 2
        if on: self.call(self.target(0x07FC82E4), 0x07FC8380); self.call(0x07FCAE90, 0)      # parts of the handlers at 0x07FC82E0 and 0x07FC83DC
        else: self.call(0x07FCA7C4, 0); self.call(0x07FCAE90, 1)
    def run(self, epoch, seconds, values, calls=(), look=lambda t: None):
        """calls: [(second, function)]; look(t) at the end of each minute"""
        self.epoch, calls, minute = epoch, sorted(calls, key=lambda c: c[0]), 60 - epoch % 60 - .5; self.poke(0x07FD4654, 1, 0, 1, 0); self.now = -1.0; self.sync(); self.now = 0.0
        heapq.heappush(self.queue, (0.0, 252, struct.unpack_from("<I", self.image, 0x07FC916C - BASE)[0]))
        while self.queue[0][0] < seconds:
            t, h, f = self.queue[0]
            while minute < min(t, calls[0][0] if calls else t): look(minute); minute += 60
            if calls and calls[0][0] < t: self.now = max(self.now, calls[0][0]); self.wake(); calls.pop(0)[1](); continue
            heapq.heappop(self.queue); self.now = max(self.now, t); self.wake()
            if h != 251: self.call(f & ~1); continue
            self.busy = 0; temp, hum = values(epoch + t); self.poke(0x07FD6000, temp >> 8 & 255, temp & 255, hum); self.call(self.target(0x07FC9510), 0x07FD6000)


def scene(patched, kind, hours, seed):
    """-> [(ok, text)]"""
    out, rnd = [], random.Random(seed); name = kind.__name__; check = lambda ok, text: out.append((bool(ok), f"{name}: {text}"))
    reference = Clock(stock, kind())
    def picture(h, m, t, hum):                                           # what the original sends for these values
        c = reference; c.queue.clear(); c.display.until = 0; c.wake(); c.poke(DISP + 15, h, m, 0); c.poke(DISP + 28, *struct.pack("<h", t)); c.poke(0x07FD45FA, *struct.pack("<h", t)); c.poke(DISP + 2, hum); c.poke(DISP + 10, 1)
        c.display.new = c.display.picture = None; c.display.pump(True, 0); c.call(0x07FCA922); c.call(kind.send, 0x07FD4700); return c.display.new
    walk = [(2150, 45)]
    for _ in range(int(hours * 60) + 90): t, h = walk[-1]; walk.append((max(-990, min(5000, t + rnd.choice((-130, -20, 0, 10, 40, 100)))), max(1, min(99, h + rnd.choice((-3, 0, 0, 1, 2))))))
    day = 1798243200; start = day + 21 * 3600 + 27 * 60 + 40; value = lambda t: walk[int(t - start + 40) // 60]
    def day_of(image, seconds, phones):
        c = Clock(image, kind()); d = c.display; wrong = []; d.takes = 1.2; pumped = [0.0]
        def look(t):
            x = int(start + t); now, near = value(x), {value(x)}; pumped.append(d.pumped)
            if any(a < t and t - 60 < b for (a, _), (b, _) in zip(phones[::2], phones[1::2])):      # the original's pace: it draws again within a minute only when the temperature differs by 0.3 degrees or more
                near |= {v for v in map(value, range(max(start, x - 3600), x, 60)) if abs(v[0] - now[0]) < 30 and v[1] == now[1]}
            want = {picture(x // 3600 % 24, x // 60 % 60, *v) for v in near}
            on = d.on is not None and not any(t - 3.5 < p < t for p, _ in phones)      # a phone that comes or goes in the last seconds of a minute: another picture, with the original too
            if d.picture not in want or on: wrong.append((f"{x // 3600 % 24:02}:{x // 60 % 60:02}", "pump still on" if on else "", d.picture and d.picture.hex(), *map(bytes.hex, want)))
        # from the second minute on: the first picture comes when the first minute ends
        c.run(start, seconds, value, [(t, lambda on=on: c.connect(on)) for t, on in phones], lambda t: look(t) if t > 60 else None); return c, d, wrong, pumped
    phones = [x for k in range(int(hours * 2)) for a in [rnd.uniform(60, 800) + k * 1800] for x in ((a, True), (a + rnd.uniform(20, 900), False))]
    quiet = min(hours, 2) * 3600
    (a, da, wa, pa), (b, db, wb, pb) = day_of(stock, quiet, []), day_of(patched, quiet, [])
    minutes = len(pb) - 1; check(not wb, f"{minutes} minutes: every picture like the original's for this time and these values, display off again{' ' + str(wb[:3]) if wb else ''}")
    ups = lambda d: [(int(start + t) // 60 % 60, k[0]) for t, w, *k in d.log if w == "refresh"]
    per = lambda d, half: [len([1 for m, _ in ups(d) if (m % 30 == 0) == half]) / max(1, len({int(start + t) // 60 for t, w, *_ in d.log if (int(start + t) // 60 % 30 == 0) == half})) for _ in (0,)][0]
    check(per(db, False) == 1 and per(db, True) == kind.pictures < per(da, True), f"one update per minute; minutes 0 and 30 with full refresh: {per(da, True):.0f} -> {per(db, True):.0f} updates")
    check(b.glitches == 0 and {int(start + t) // 60 % 60 for t, w, *_ in db.log if w == "reset"} <= (set(range(60)) if kind is LN else {0, 30}), f"select, clock and reset line do not move at {b.wakes} wake-ups (original: {a.wakes})")
    check(pb[-1] <= pa[-1], f"charge pump on for {pa[-1] / minutes * 60 / 60:.2f} -> {pb[-1] / minutes:.2f} s per minute, with values that change every minute and a display that needs {db.takes} s")
    def from_start(image, at):                                           # batteries in: the display's start-up routine, with empty display memory
        d = kind(); c = Clock(image, d); c.poke(DISP, *bytes(0x50)); c.poke(0x07FD4750, *bytes(21)); c.poke(0x07FD4654, *bytes(4)); c.now, ends = 0.0, []; c.wake(); c.call(0x07FCA7DA)
        c.run(day + 12 * 3600 + at, 200, lambda t: (2150, 45), [], lambda t: ends.append((d.picture, d.on)) if t > 20 else None); return ends
    starts = [(from_start(stock, t), from_start(patched, t)) for t in (1730, 1797, 1805)]      # 12:28:50, 12:29:57, 12:30:05
    check(all(len(x) == 3 and x == y and all(on is None and any(p) for p, on in x) for x, y in starts), "after the start: at the end of each minute the same picture as with the original")
    if hours > 2:
        c, d, w, p = day_of(patched, hours * 3600, phones); check(not w, f"{len(p) - 1} minutes, {len(phones) // 2} times with a phone connected: every picture right{' ' + str(w[:3]) if w else ''}"); check(c.glitches == 0, "   lines do not move at wake-ups")
    return out


if __name__ == "__main__":
    image, hours = Path(sys.argv[1]).read_bytes(), float(sys.argv[2]) if len(sys.argv) > 2 else 10
    with ProcessPoolExecutor(5) as ex: results = [x for f in [ex.submit(scene, image, k, hours, 5) for k in (LN, A1, WF, W2, W3)] for x in f.result()]
    for ok, text in results: print("ok  " if ok else "FAIL", text)
    fails = sum(not ok for ok, _ in results); print("FAILED" if fails else "ALL PASS"); sys.exit(bool(fails))
