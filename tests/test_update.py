#!/usr/bin/env python3
"""Installing and starting, with the clock's own machine code in an emulator (pip install unicorn bleak): Xiaomi's update
receiver from the Bluetooth write down to the single transfers to the flash memory chip, the boot loader, and starter.c.

  test_update.py [options of patch.py]        needs the backup of the clock with RAM and boot ROM, see clocks.py
"""
import asyncio, contextlib, io, multiprocessing, struct, sys, time, traceback, types, zlib
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import *

from clocks import A, BK, HERE, OWN, SECOND, flash, patch, ram, rom, stock
import update

BASE, STOP, MESSAGES = 0x07FC0000, 0x07FD7FF0, 0x07FA0000
SLOT, END, SIZE = {1: 0x4000, 2: 0x1F000}, {1: 0x1F000, 2: 0x36000}, len(stock)
own_flash = flash; flash = flash[:SLOT[2]] + b"\xff" * (END[2] - SLOT[2]) + flash[END[2]:]      # slot 2 empty, as in a clock that nobody has changed
LAST = flash[SLOT[1] + 3]; NEXT = LAST + 1 & 255                 # number of the stock firmware and of what comes after it
o = patch.arguments().parse_args([str(OWN / "stock_flash_1.bin"), "-", *(a for a in sys.argv[1:] if a != "-v")])
with contextlib.redirect_stdout(io.StringIO()):                  # both builds in one starter, as in the installation page
    BUILT = [(app, *patch.build(app, **patch.settings(o))) for app in (patch.stock(p) for p in (BK / "stock_flash_1.bin", BK / "second_clock/stock_flash_1.bin") if p.exists())]
full, changes, symbols = next(x[1:] for x in BUILT if x[0] == stock)
small, starter_symbols = patch.starter([(app, *x) for app, _, *x in BUILT])
older = full[:-1] + bytes([full[-1] ^ 1])                        # some other program
MARKS = (64 + len(small) + 4095) // 4096 * 4096 - 16


class Chip:
    """Flash memory chip, byte by byte between select and deselect."""
    def __init__(self, data, asleep=False):
        self.mem, self.asleep, self.enabled, self.busy, self.sent, self.ops, self.wrong, self.faults, self.protected, self.upset = bytearray(data), asleep, False, 0, None, [], [], 0, False, None

    def select(self): self.sent = bytearray()

    def out(self):                                               # what it says during the next byte
        n = len(self.sent)
        if self.asleep or not n: return 0xFF
        c = self.sent[0]
        if c == 5: self.busy = max(0, self.busy - 1); return (self.busy > 0) | self.enabled << 1      # busy for two looks after each change
        if self.busy: self.wrong.append(f"command {c:02x} while busy"); return 0xFF
        if c == 3 and n >= 4:
            v = self.mem[(int.from_bytes(self.sent[1:4], "big") + n - 4) % len(self.mem)]
            if self.faults and n == 5000: self.faults -= 1; v ^= 16      # a wrong bit in a long reading
            return self.upset(v) if self.upset else v
        return 0x13 if c in (0x90, 0x9F) else 0xFF

    def byte(self, v): r = self.out(); self.sent.append(v); return r

    def transfer(self, v, bits):
        r = 0
        for i in range(bits - 8, -1, -8): r = r << 8 | self.byte(v >> i & 255)
        return r

    def deselect(self):
        s, self.sent = self.sent, None
        if not s: return
        if s[0] == 0xAB: self.asleep = False
        if self.asleep: return
        if s[0] == 0xB9: self.asleep = True
        if s[0] == 6: self.enabled = True
        if s[0] in (2, 0x20):
            if not self.enabled: self.wrong.append(f"{s[0]:02x} without permission"); return
            if self.protected: self.enabled = False; return
            a = int.from_bytes(s[1:4], "big")
            if s[0] == 0x20: a &= ~4095; self.mem[a:a + 4096] = b"\xff" * 4096
            else:
                for i, v in enumerate(s[4:]): self.mem[a & ~255 | a + i & 255] &= v      # only 1 -> 0, within a page
            self.ops.append((a, bytes(self.mem[a & ~255:(a | 255) + 1]) if s[0] == 2 else None)); self.enabled, self.busy = False, 3


class Program:
    """A running program in the emulator."""
    def __init__(self, memory, chip):
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS); self.chip = chip; self.bits = 8
        u.mem_map(0x07F00000, 0x20000); u.mem_write(0x07F00000, rom); u.mem_map(BASE, 0x18000); u.mem_write(BASE, memory); u.mem_map(MESSAGES, 0x10000)
        for a in (0x40000000, 0x50000000, 0xE0000000): u.mem_map(a, 0x10000)

    def bus(self, mode, select, deselect, transfer):             # routines of the program for the flash memory's bus
        self.at(mode, lambda v, *_: setattr(self, "bits", {0: 8, 1: 16, 2: 32}[v])); self.at(select, lambda *_: self.chip.select()); self.at(deselect, lambda *_: self.chip.deselect())
        self.at(transfer, lambda v, *_: self.ret(self.chip.transfer(v & (1 << self.bits) - 1, self.bits)))

    def at(self, addr, f): self.u.hook_add(UC_HOOK_CODE, lambda u, *_: f(*(u.reg_read(UC_ARM_REG_R0 + i) for i in range(4))), begin=addr, end=addr)
    def ret(self, v): self.u.reg_write(UC_ARM_REG_R0, v); self.u.reg_write(UC_ARM_REG_PC, self.u.reg_read(UC_ARM_REG_LR))
    def peek(self, a, n): return bytes(self.u.mem_read(a, n))

    def call(self, addr, *args):
        u = self.u
        for i, a in enumerate(args): u.reg_write(UC_ARM_REG_R0 + i, a)
        u.reg_write(UC_ARM_REG_SP, MESSAGES + 0xFF00); u.reg_write(UC_ARM_REG_LR, STOP | 1); u.emu_start(addr | 1, STOP, count=300_000_000)
        assert u.reg_read(UC_ARM_REG_PC) == STOP, f"{addr:08x} did not return"
        return u.reg_read(UC_ARM_REG_R0)


# ----------------------------------------------------------------------------------------------------------- a start
def boot(chip, known={}):
    """The real boot loader -> what it puts at the start of the RAM. It only reads: the same flash memory gives the same result"""
    key = hash(bytes(chip.mem))
    if key not in known: known[key] = load(chip)
    return known[key]

def load(chip):
    moved = lambda a: a - 0x07FC01A0 + 0x07FD6000                # it copies itself there first
    p = Program(flash[8:8 + struct.unpack(">H", flash[6:8])[0]], chip); p.bus(*map(moved, (0x07FC0982, 0x07FC08DC, 0x07FC08EA, 0x07FC09D6))); p.u.mem_map(0, 0x18000)
    load.wrote = wrote = watch(p.u); p.u.emu_start(0x07FC00A0 | 1, 0x07FD69BA)      # up to its main program
    p.at(moved(0x07FC0554), lambda to, a, n, _: (p.u.mem_write(to, bytes(chip.mem[a:a + n])), wrote.update(range(to % BASE, to % BASE + n)), p.ret(n)))      # reading, faster
    assert p.call(moved(0x07FC01A0)) == 0; return p.peek(0, SIZE)

def watch(u):
    """Collects where a program writes into the RAM, which is also at 0 after a restart"""
    wrote = set(); f = lambda _, __, a, n, *___: wrote.update(range(a % BASE, a % BASE + n))
    for a in (0, BASE): u.hook_add(UC_HOOK_MEM_WRITE, f, begin=a, end=a + 0x17FFF)
    return wrote

def boot_rom(chip):
    """The chip's own program from the reset on, with a model of clocks, pins and SPI. It looks for somebody at the pins and then takes the boot loader from the flash memory -> the RAM, where it wrote"""
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS); put = lambda a, v: u.mem_write(a, struct.pack("<H", v)); get = lambda a: struct.unpack("<H", u.mem_read(a, 2))[0]
    for a, n, what in ((0, 0x20000, rom), (0x07F00000, 0x20000, rom), (0x07F40000, 0x10000, b""), (0x07F80000, 0x10000, (BK / "stock_otp_1.bin").read_bytes()), (BASE, 0x18000, b"\xa5" * 0x18000), (0x40000000, 0x10000, b""), (0x50000000, 0x10000, b""), (0xE000E000, 0x1000, b"")):
        u.mem_map(a, n); u.mem_write(a, what)
    wrote = watch(u); p0, said, asked, done, late = [0xFFFF], [0xFF], [0], [], struct.unpack_from("<I", rom, 0xD0C)[0]
    def look(_, __, a, *___):
        v = get(a)
        if a == 0x50000014: p = get(0x50000010); put(a, 0xD0 | (4 if p & 2 else 8) | (1 if p & 4 else 2))      # power is where it was asked for, the crystal is ready
        if a == 0x5000000A: put(a, v & 31 | {0: 0x80, 1: 0x40}.get(v & 3, 0x20))      # the chosen clock runs
        if a == 0x50001014: put(a, 0x60)                         # serial port: everything sent, nothing received
        if a == 0x50001200: put(a, v | 0x2000)                   # SPI: ready
        if a == 0x50001202: put(a, said[0])
    def set_(_, __, a, n, v, ___):
        if a == 0x50001202: said[0] = chip.byte(v & 255) if chip.sent is not None and [get(0x50003006 + 2 * n) & 31 for n in (0, 5, 6)] == [7, 5, 6] else 0xFF      # clock, in, out at the pins of this board
        if 0x50003000 <= a <= 0x50003004:
            p0[0] = {0: v, 2: p0[0] | v, 4: p0[0] & ~v}[a & 7]
            if p0[0] & 8 and chip.sent is not None: chip.deselect()
            if not p0[0] & 8 and chip.sent is None: chip.select()
        if a == 0x50000012 and v & 0x8000: done.append(v & 3); u.emu_stop()
    def wait(*_):                                                # the timer says that nobody has answered in time
        asked[0] += 1
        if asked[0] % 400 == 0: u.mem_write(late, b"\1\0\0\0")
    u.hook_add(UC_HOOK_MEM_READ, look, begin=0x50000000, end=0x5000FFFF); u.hook_add(UC_HOOK_MEM_WRITE, set_, begin=0x50000000, end=0x5000FFFF); u.hook_add(UC_HOOK_MEM_READ, wait, begin=late, end=late + 3)
    sp, pc = struct.unpack("<II", rom[:8]); u.reg_write(UC_ARM_REG_SP, sp); u.emu_start(pc | 1, STOP, count=30_000_000); assert done == [2], f"does not start a program from the RAM: {done}"
    return bytes(u.mem_read(BASE, 0x18000)), wrote


class Starter(Program):
    """starter.c with the flash memory at its pins: commands bit by bit, data through the SPI hardware"""
    def __init__(self, image, chip, quick=False):
        super().__init__(image.ljust(0x18000, b"\xa5")[:0x18000], chip); self.level, self.n, self.input, self.output, self.remap, self.checked = 0b0001000, 0, 0, 0xFF, None, None
        self.u.mem_write(0x50000014, b"\xff\xff"); self.u.mem_write(0x50000012, b"\x24\x00")
        hook = lambda kind, f, a, b: self.u.hook_add(kind, f, begin=a, end=b)
        hook(UC_HOOK_MEM_WRITE, self.pins, 0x50003002, 0x50003005); hook(UC_HOOK_MEM_WRITE, self.restart, 0x50000012, 0x50000013)
        hook(UC_HOOK_MEM_WRITE, self.spi, 0x50001202, 0x50001203); hook(UC_HOOK_MEM_WRITE, lambda u, *_: u.mem_write(0x50001200, b"\x11\0"), 0x50001206, 0x50001207)
        hook(UC_HOOK_MEM_READ, lambda u, *_: u.mem_write(0x50001202, bytes([self.input, 0])), 0x50001202, 0x50001203)
        if quick: self.at(starter_symbols["read"] & ~1, self.whole)

    def whole(self, a, to, n, _):
        """Long readings in one go"""
        d, x = bytearray(self.chip.mem[a:a + n]), self.chip.upset
        if n < 1000 or self.chip.asleep: return
        for i in x.which if x else ():
            if 0 <= i - x.n - 1 < n: d[i - x.n - 1] = x.how(d[i - x.n - 1])
        if x: x.n += n
        self.u.mem_write(to, bytes(d)); self.ret(0)

    def spi(self, u, _, addr, size, v, __):
        if self.checked is not self.chip.sent:                   # once per command: clock on, 8 bits, pins connected, chip selected, clock line low
            self.checked = self.chip.sent; half = lambda a: struct.unpack("<H", self.peek(a, 2))[0]
            assert half(0x50000004) & 0x800 and half(0x50001200) == 0x11 and half(0x50003006) == 0x307 and half(0x50003010) == 5 and not self.level & 9 and not self.n, "SPI hardware not ready"
        self.input = self.chip.byte(v & 255); u.mem_write(0x50001200, b"\x11\x20")

    def pins(self, u, _, addr, size, v, __):
        old, self.level = self.level, self.level | v if addr & 2 else self.level & ~v
        rose, fell = self.level & ~old, old & ~self.level
        if fell & 8: self.chip.select(); self.n = 0; self.output = 0xFF
        if rose & 8: self.chip.deselect()
        if not self.level & 8 and rose & 1:                      # clock: both sides take a bit
            if not self.n: self.output = self.chip.out()
            self.input = self.input << 1 & 255 | self.level >> 6 & 1
            u.mem_write(0x50003000, struct.pack("<H", (self.output >> 7 - self.n & 1) << 5)); self.n += 1
            if self.n == 8: self.chip.sent.append(self.input); self.n = 0

    def restart(self, u, _, addr, size, v, __):
        if v & 0x8000: self.remap = v & 3; u.emu_stop()

    def run(self):
        sp, pc = struct.unpack("<2I", self.peek(BASE, 8)); self.u.reg_write(UC_ARM_REG_SP, sp); self.u.emu_start(pc, STOP, count=300_000_000)
        assert self.remap in (0, 2) and self.peek(0x50003100, 2) != b"\0\0", f"starter hangs at {self.u.reg_read(UC_ARM_REG_PC):08x}"
        return self.remap


NAME = A(patch.VERSION_AT) - BASE
def running(own=2, trial=False, careful=False):
    """What starter.c makes of the stock firmware in RAM"""
    m = bytearray(full); m[A(patch.SLOT_AT) - BASE] = own; m[patch.NOTE_AT - BASE:patch.NOTE_AT - BASE + 4] = struct.pack("<I", patch.NOTE_BEFORE)
    for at, new in patch.careful(stock, symbols) if careful else (): m[at - BASE:at - BASE + len(new)] = new
    if trial: m[symbols["trial"] - BASE:symbols["trial"] - BASE + 4] = struct.pack("<I", SLOT[own] + MARKS); m[NAME + 1] = ord("t")
    return bytes(m)

def flipped(m, a, mask): m = bytearray(m); m[a] ^= mask; return m
variant = bytes(flipped(stock, 5 * 4096 + 100, 1))               # like another build of the stock firmware with the same number
rest = lambda m: m[:NAME] + m[NAME + 14:]
KNOWN = {rest(m): (what, state) for m, what, state in [(stock, "stock", "mi"), (full, "changed", "LL"), (older, "other", "LL"), (variant, "another build", "mi")] + [(running(own, on, slow), ("careful" if slow else "changed") + ", on trial" * on + ", starter in slot 1" * (own == 1), "Lt" if on else "LL") for own in (1, 2) for on in (True, False) for slow in (True, False)]}
def told(report):
    """What starter.c says when something did not work: a letter and two numbers of 21 bits"""
    x = 0
    for c in report[1:]: x = x << 6 | c - 48
    a, b, k = x >> 21, x & 0x1FFFFF, chr(report[0]); place = lambda v: f"{(BASE if v >> 16 & 1 else 0x07F00000) + (v & 0xFFFF) * 2:08x}"
    return {"C": lambda: f"C {place(a)} {place(b)} {a >> 17 << 4 | b >> 17}", "S": lambda: f"S {a << 21 | b}", "F": lambda: f"F {a} {b:x}", "D": lambda: f"D {a:x}"}.get(k, lambda: k)()
def describe(got):
    """Which program is this, and what does its name say?"""
    what, state = KNOWN.get(rest(got), ("damaged stock" if sum(a != b for a, b in zip(got, stock)) == 1 else "nothing useful", got[NAME:NAME + 2].decode("latin1"))); name = got[NAME:NAME + 14]
    if name == b"miaomiaoce.com" or name[6:] == (b" careful" if "careful" in what else b" changed"): assert name[:2].decode() == state, name; return what
    assert name[:2] == (b"Lx" if state == "mi" else state.encode()) and name[2:6] == patch.VERSION[2:], name
    assert update.said(name)[:2] == ({"mi": "gave up", "Lt": "on trial", "LL": "confirmed"}[state], int(patch.VERSION[2:])) and [x for x in told(name[6:]).split() if x not in update.said(name)[2].replace(",", "").split()] == [], (told(name[6:]), update.said(name)); return f"{what}{', gave up' * (state == 'mi')}: {told(name[6:])}"

class Upset:
    """Falsifies some of the bytes that are read, counted from the first one of a start"""
    def __init__(self, which, how): self.which, self.how, self.n = which, how, -1
    def __call__(self, v): self.n += 1; return self.how(v) if self.n in self.which else v

def start(mem, asleep=True, faults=0, protected=False, upset=None, quick=False, ram=None):
    """A complete start with this flash memory -> which program runs at the end; mem gets changed like the chip. ram: what is still there from before, None = the power was gone"""
    chip = Chip(mem, asleep); chip.log = []
    for _ in range(3):
        chip.asleep = False; got = boot(chip); chip.asleep = asleep
        if got[:len(small)] != small: break
        p = Starter(got[:len(small)] + (ram or b"")[len(small):], chip, quick); chip.faults, chip.protected, chip.upset, upset = faults, protected, upset, None
        if p.run() == 2: got = p.peek(BASE, SIZE); break
    else: got = b""
    assert not chip.wrong, chip.wrong; start.ops = chip.ops; mem[:] = chip.mem; start.image = got
    return describe(got) if got else "nothing useful"

WATCHDOG, FAULT = A(0x07FC05C4), A(0x07FC05DC)                         # where the processor goes when the program hangs or fails
def crashed(image, why=WATCHDOG, at=0x07FCC44E, by=0x07FCC46C, time=1798300000):
    """The memory after this program has crashed there: its own code runs until it restarts the chip"""
    p = Program(image.ljust(0x18000, b"\xa5"), Chip(flash)); p.u.mem_write(0x07FD4660, struct.pack("<I", time)); frame = struct.pack("<8I", 0, 0, 0, 0, 0, by | 1, at, 1 << 24); p.u.mem_write(0x07FD3000, frame); restarts = []
    p.u.hook_add(UC_HOOK_MEM_WRITE, lambda u, _, a, n, v, d: (restarts.append(v & 3), u.emu_stop()) if v & 0x8000 else None, begin=0x50000012, end=0x50000013)
    p.u.reg_write(UC_ARM_REG_SP, 0x07FD3000); p.u.reg_write(UC_ARM_REG_LR, 0xFFFFFFF9); p.u.emu_start(why | 1, STOP, count=1000); assert restarts == [0], restarts; return p.peek(BASE, 0x18000)


# --------------------------------------------------------------------------------------------------------- a clock in use
class Clock(Program):
    """Passes on the messages between Bluetooth stack (8), update service (0x11) and application (4) like the kernel."""
    def __init__(self, image, data, asleep=False, mtu=247):
        memory = bytearray(ram)                                  # the running system, with the new program in it
        for i, (a, b) in enumerate(zip(stock, image)):
            if a != b: memory[i] = b
        super().__init__(bytes(memory), Chip(data, asleep)); self.bus(*map(A, (0x07FC18A6, 0x07FC1800, 0x07FC180E, 0x07FC18EE)))
        self.queue, self.sent, self.next, self.answers, self.notify, self.restarted, self.mtu, self.packets, self.trouble = [], {}, 0, [], None, False, mtu, 0, []
        self.lose = self.damage = None; self.version, self.hardware = b"0097", b"F2_A1" if SECOND else b"F2_LN"
        self.at(0x07F1BBB0, self.new_message); self.at(0x07F1BBE2, lambda p, *_: (self.queue.append((*self.sent[p], p)), self.ret(0))); self.at(0x07F027E4, lambda *_: (setattr(self, "restarted", True), self.ret(0)))

    def new_message(self, n, to, by, size, *_):
        p = MESSAGES + 0x1000 + self.next * 0x200; self.next = (self.next + 1) % 64; self.sent[p] = (n, to, by, size); self.u.mem_write(p, bytes(size)); self.ret(p)

    def work(self):
        while self.queue:
            n, to, by, size, p = self.queue.pop(0); v = self.peek(p, size)
            if to & 255 == 4: self.call(A(0x07FC4804), n, p, to, by)
            elif to == 0x11: self.call(A({0xFC04: 0x07FC2EF8, 0xFC05: 0x07FC2E7C}[n]), n, p, to, by)
            elif n == 0xC10 and v[0] == 0x12: self.notify(None, v[8:8 + v[6]])
            elif n == 0xC16: self.answers.append(v[2])
            elif n == 0xE04: self.call(A(0x07FC83DC))               # it ends the connection: what it does then
            else: self.trouble.append(f"unexpected message {n:x} to {to:x}")

    def write(self, index, data):                                # attribute of the update service, first one: 25
        self.u.mem_write(MESSAGES, struct.pack("<3H", 25 + index, 0, len(data)) + data); self.answers.clear()
        self.call(A(0x07FC2F28), 0xC15, MESSAGES, 0x11, 8); self.work()
        if self.answers != [0]: self.trouble.append(f"write to {index} answered {self.answers}")


class Client:
    """In place of bleak's."""
    INDEX = {update.MEM_DEV: 2, update.GPIO_MAP: 4, update.PATCH_LEN: 8, update.PATCH_DATA: 10, update.STATUS: 13}
    def __init__(self, clock, timeout): self.clock = clock; self.services = self
    async def __aenter__(self): self.clock.packets = 0; return self
    async def __aexit__(self, *_): pass
    def get_characteristic(self, uuid):
        """How much fits into a packet becomes known half a second later"""
        since, mtu = time.monotonic(), self.clock.mtu
        class Characteristic: max_write_without_response_size = property(lambda _: mtu - 3 if time.monotonic() - since > 0.5 else 20)
        x = Characteristic(); x.uuid = uuid; return x
    async def read_gatt_char(self, uuid): return {update.SOFTWARE: self.clock.version, update.HARDWARE: self.clock.hardware, update.SERIAL: b"B123" + (b"0098" if SECOND else b"FFFF") + b"4567C8DE90"}[uuid]
    async def start_notify(self, uuid, f): self.clock.notify = f; self.clock.write(13, b"\1\0")
    async def write_gatt_char(self, c, data, response):
        c, k = getattr(c, "uuid", c), self.clock
        if c == update.PATCH_DATA:
            if k.packets == k.lose: raise ConnectionError
            if k.packets == k.damage: data = data[:9] + bytes([data[9] ^ 4]) + data[10:]
            k.packets += 1
        assert response == (c != update.PATCH_DATA); k.write(self.INDEX[c], data)


update.BleakClient = Client
def attempt(clock, data, lose=None, damage=None, **more):
    clock.lose, clock.damage = lose, damage
    try: asyncio.run(update.talk(clock, data, lambda x: None, **more)); return "ok"
    except (update.Refused, ConnectionError, TimeoutError) as e: return str(e).split(" Take")[0] or "lost"

def with_slot(code, n=2, data=flash, number=NEXT, valid=0xAA):
    """The flash memory with this program in slot n"""
    p = bytearray(update.stamped(update.package(code), SECOND)[:-1]); p[2:4] = valid, number; return data[:SLOT[n]] + bytes(p).ljust(END[n] - SLOT[n], b"\xff") + data[END[n]:]

package, small_package = update.package(full), update.package(small)
MOVED = with_slot(older, 1, with_slot(stock, 2), LAST)            # a clock that Xiaomi's app has updated: the known firmware is in slot 2
SITUATIONS = {"stock firmware, slot 2 empty": (stock, flash, False), "changed firmware, slot 2 in use": (full, with_slot(older), True), "starter in slot 2": (running(), with_slot(older + b"starter"), True)}
if own_flash != flash: SITUATIONS["stock firmware, slot 2 as in the backup"] = (stock, own_flash, False)      # from an installation that this clock has refused


def loader():
    got = [start(bytearray(x)) for x in (flash, with_slot(full), with_slot(older))]; yield got == ["stock", "changed", "other"], f"boot loader: slot 2 empty, new, other: starts {got}"
    m = bytearray(with_slot(full)); m[SLOT[2] + 5000] ^= 1; yield start(m) == "stock", "boot loader: one wrong bit in slot 2: starts slot 1"

def complete(name, code, packets):
    image, before, asleep = SITUATIONS[name]; c = Clock(image, before, asleep); r = attempt(c, update.package(code)); want = with_slot(code)
    n = (64 + len(code) + 4095) // 4096 * 4096                   # sectors that get erased
    yield r == "ok" and c.packets == packets and c.chip.mem[:SLOT[2] + n] == want[:SLOT[2] + n] and c.chip.mem[SLOT[2] + n:] == before[SLOT[2] + n:] and not c.trouble + c.chip.wrong, f"from the {name}: {r}, {c.packets} packets, slot 2 as from install.py, everything else untouched {(c.trouble + c.chip.wrong)[:3]}"
    yield c.restarted, "   restarts at the end of the connection"
    state, starts, first = bytearray(before), [], "changed" if code == full else "changed, on trial"      # power failure after any of the changes to the flash memory
    for i, (a, page) in enumerate(c.chip.ops):
        if page is None: state[a:a + 4096] = b"\xff" * 4096
        else: state[a & ~255:(a | 255) + 1] = page
        if i < 12 or i > len(c.chip.ops) - 12 or i % 16 == 0: starts.append(start(bytearray(state)))
    yield state == c.chip.mem and starts[-1] == first and set(starts[:-1]) == {"stock"}, f"   power failure after each of the {len(c.chip.ops)} changes ({len(starts)} tried): the stock firmware starts, after the last change: {starts[-1]}"

def lost(name, data, after):
    image, before, asleep = SITUATIONS[name]
    c = Clock(image, before, asleep); r = [attempt(c, data, lose=after), start(bytearray(c.chip.mem)), attempt(c, data), start(bytearray(c.chip.mem))[:7]]
    yield r == ["lost", "stock", "ok", "changed"], f"{name}: connection lost after {after} packets, a restart, second attempt: {r}"
    c = Clock(image, before, asleep); attempt(c, data, lose=after); c = Clock(stock, c.chip.mem); r = [attempt(c, data), start(bytearray(c.chip.mem))[:7]]
    yield r == ["ok", "changed"] and c.chip.mem[:SLOT[2]] == flash[:SLOT[2]], f"{name}: connection lost, restart, second attempt from the stock firmware: {r}"

def refused(name):
    image, before, asleep = SITUATIONS[name]
    c = Clock(image, before, asleep); r = attempt(c, package, damage=77); yield "checksum" in r and start(bytearray(c.chip.mem)) == "stock" and not c.restarted, f"{name}: one wrong bit on the way: refused ({r}), a restart would start the stock firmware"
    c = Clock(image, before, asleep); r = attempt(c, update.package(full + bytes(50000))); yield "size" in r and c.chip.mem == before, f"{name}: too large: refused ({r}), nothing changed"
    c = Clock(image, before, asleep); c.notify = lambda _, x: got.append(x[0]); got = []; c.write(13, b"\1\0")
    for i, x in ((2, struct.pack("<I", update.SLOT2)), (4, struct.pack("<I", update.PINS)), (8, struct.pack("<H", 488)), (10, package[:244]), (10, package[244:488])): c.write(i, x)
    yield got == [update.STARTED] and c.chip.mem == before, f"{name}: blocks of two packets, as in Dialog's description: no answer, nothing changed (seen on the real clock)"

def protected():
    for code, what in ((older, "in use"), (small, "a starter")):
        data = bytearray(with_slot(code)); c = Clock(stock, data)
        r = [attempt(c, small_package), attempt(c, package, only_start=True)]; yield all("replace the stock" in x for x in r) and c.chip.mem == data and not c.restarted, f"stock firmware runs, slot 2 is {what}: would take slot 1, refuses to write and to remove, nothing changed"

def removing():
    for name in list(SITUATIONS)[1:]:
        c = Clock(*SITUATIONS[name]); r = attempt(c, update.package(bytes(SIZE)), only_start=True); s = start(bytearray(c.chip.mem))
        yield r == "ok" and c.restarted and c.packets == 1 and s == "stock" and c.chip.mem[:SLOT[2]] == flash[:SLOT[2]], f"remove, {name}: one packet, restarts, {s} firmware starts"

def strange():
    for what, more in (("another version", {"version": b"0085"}), ("another display", {"hardware": b"F2_W4"})):
        c = Clock(stock, flash); vars(c).update(more); r = attempt(c, small_package); yield "this clock says" in r and c.chip.mem == flash and not c.sent, f"{what}: refused before anything is sent ({r})"
    for name, n in FITTING: c = Clock(stock, flipped(flash, 0x38401, flash[0x38401] ^ n << 4)); c.hardware = b"F2_" + name; r = [attempt(c, small_package), start(bytearray(c.chip.mem))]; yield r == ["ok", "changed, on trial"], f"display {name.decode()}: {r}"
    c = Clock(*SITUATIONS["starter in slot 2"]); c.hardware = b"F2_W4"; r = attempt(c, package, only_start=True); yield r == "ok" and start(bytearray(c.chip.mem)) == "stock", "another display with the changed firmware: remove works"

def narrow(mtu, data):
    c = Clock(full, with_slot(older), True, mtu); r = attempt(c, data); m = bytearray(c.chip.mem); s = start(m)
    yield r == "ok" and s[:7] == "changed" and m[:SLOT[2]] == flash[:SLOT[2]] and not c.trouble + c.chip.wrong, f"computer with packets of only {mtu - 3} bytes: {r}, {c.packets} packets, {s}"


# ------------------------------------------------------------------------------------------------------------- the starter
def trial(where):
    before = with_slot(small, 2) if where == 2 else with_slot(small, 1, MOVED, NEXT + 1); tail = "" if where == 2 else ", starter in slot 1"; m = bytearray(before); s = start(m)
    tried = bytearray(before); tried[SLOT[where] + MARKS + 1] = 0
    yield s == "changed, on trial" + tail and m == tried, f"starter in slot {where}: first start: {s}; notes only the attempt"
    first = start.image; again = bytearray(m); r = [start(again), start(again)]; gone = bytearray(tried); gone[SLOT[where] + 2] = 0
    yield r == ["stock, gave up: P", "stock"] and again == gone, f"   the batteries were out before a phone set the time: {r}, starter made invalid"
    slow = bytearray(tried); slow[SLOT[where] + MARKS + 2] = 0
    for why, name in ((WATCHDOG, "hangs"), (FAULT, "fails")):
        x = bytearray(m); r = [start(x, ram=crashed(first, why))]; second = start.image; same = x == slow; y, z = bytearray(x), bytearray(x)
        r += [start(y, ram=crashed(second, why, 0x07F02984, 0x07FC1236)), start(y)]; r += [start(z), start(z)]; off = bytearray(slow); off[SLOT[where] + 2] = 0
        yield same and y == z == off and r == ["careful, on trial" + tail + ": C 07fcc44e 07fcc46c 96", "stock, gave up: C 07f02984 07fc1236 96", "stock", "stock, gave up: P", "stock"], f"   it {name} on trial: a careful attempt, which says where it happened; then once more, or the batteries out: {r}"
    x = bytearray(m); left = bytearray(first.ljust(0x18000, b"\xa5")); left[0x07FD4660 - BASE:0x07FD4664 - BASE] = struct.pack("<I", 1798300000); r = start(x, ram=bytes(left)); yield x == slow and r == f"careful, on trial{tail}: S 1798300000", f"   restarted without a crash: {r}"
    c = Clock(second, slow, True); set_time(c, 1798300000); sure = bytearray(slow); sure[SLOT[where] + MARKS] = 0; kept = bytearray(c.chip.mem); r = [start(kept) for _ in range(3)]
    yield c.peek(A(patch.VERSION_AT), 6) == patch.VERSION and kept == sure and r == ["careful" + tail] * 3 and not start.ops, f"   a phone sets the time in the careful attempt: confirmed, stays careful: {r}, nothing written any more"
    c = Clock(stock, again); r = [attempt(c, small_package), start(bytearray(c.chip.mem))]; other = 3 - where
    yield r == ["ok", "changed, on trial" + tail] and c.chip.mem[SLOT[other]:END[other]] == before[SLOT[other]:END[other]], f"   can be installed again: {r}"
    c = Clock(running(where, True), m, True); same = c.peek(A(patch.VERSION_AT), 6) == b"Lt" + patch.VERSION[2:]; set_time(c, 1798300000); same &= c.peek(A(patch.VERSION_AT), 6) == patch.VERSION; kept = bytearray(c.chip.mem); sure = bytearray(tried); sure[SLOT[where] + MARKS] = 0
    r = [start(kept) for _ in range(3)]; yield same and kept == sure and r == ["changed" + tail] * 3 and kept == sure and not start.ops, f"   a phone sets the time: confirmed in the flash memory; after that: {r}, nothing written any more"
    c = Clock(running(where), kept, True); r = [attempt(c, small_package), start(bytearray(c.chip.mem))]
    yield r == ["ok", "changed, on trial" + tail] and c.chip.mem[SLOT[other]:END[other]] == kept[SLOT[other]:END[other]], f"   next update from the changed firmware: {r}, replaces the starter in slot {where}, not the stock firmware"

def set_time(c, now):
    """A phone writes the time: Xiaomi's handler, up to the point where it sets the time chip"""
    if not hasattr(c, "set"): c.set = []; c.at(A(0x07FC905A), lambda t, *_: (c.set.append(t), c.ret(0)))
    n = len(c.set); c.u.mem_write(MESSAGES, struct.pack("<3HIb", 0, 0, 5, now, 0)); c.call(A(0x07FC7952), 0, MESSAGES); assert c.set[n:] == [now] and not c.chip.wrong, (c.set, c.chip.wrong)

FITTING = [(b"WF", 0), (b"LN", 1), (b"W2", 2), (b"W3", 3), (b"A1", 6)]        # displays
DOUBTS = {**{f"display type {n}": (flipped(with_slot(small), 0x38401, flash[0x38401] ^ n << 4), "changed, on trial" if n in dict(FITTING).values() else f"stock, gave up: D {n << 4 | flash[0x38401] & 15:x}", {}) for n in range(16)},
          "another firmware in the other slot": (with_slot(small, 2, with_slot(older, 1, flash, LAST)), "other", {}),
          "another build of the stock firmware with the same number": (with_slot(small, 2, with_slot(variant, 1, flash, LAST)), f"another build, gave up: F {SIZE} {zlib.crc32(variant) & 0x1FFFFF:x}", {}),
          "header of the stock firmware with another size and checksum": (flipped(flipped(with_slot(small), SLOT[1] + 4, 0x40), SLOT[1] + 9, 255), "changed, on trial", {}),
          "a wrong bit in the stock firmware: leaves it to the boot loader, which starts it like before the installation": (flipped(with_slot(small), SLOT[1] + 64 + 40000, 8), "damaged stock", {}),
          "no undisturbed reading": (with_slot(small), "stock", {"faults": 99}),
          "five disturbed readings in a row": (with_slot(small), "changed, on trial", {"faults": 5}),
          "flash memory awake": (with_slot(small), "changed, on trial", {"asleep": False}),
          "flash memory cannot be changed: starts the stock firmware itself": (with_slot(small), "stock, gave up: W", {"protected": True}),
          "the same with another firmware in the other slot": (with_slot(small, 2, with_slot(older, 1, flash, LAST)), "other", {"protected": True}),
          "the same, confirmed before": (flipped(with_slot(small), SLOT[2] + MARKS, 255), "changed", {"protected": True})}
def later(where):
    """Confirmed long ago, then it crashes: careful until the next start, nothing is written"""
    before = bytearray(with_slot(small) if where == 2 else with_slot(small, 1, MOVED, NEXT + 1)); before[SLOT[where] + MARKS] = before[SLOT[where] + MARKS + 1] = 0; m = bytearray(before); tail = "" if where == 2 else ", starter in slot 1"
    r = [start(m, ram=crashed(running(where), FAULT)), start(m, ram=bytes(start.image.ljust(0x18000, b"\xa5"))), start(m)]; yield m == before and r == [f"careful{tail}: C 07fcc44e 07fcc46c 96", "changed" + tail, "changed" + tail], f"starter in slot {where}, confirmed, crashes later: {r}"

def doubt(what):
    before, want, more = DOUBTS[what]; m = bytearray(before); s = start(m, **more); after = bytearray(before)
    if "protected" not in more:
        after[SLOT[2] + MARKS + 1] = 0
        if not want.startswith("changed"): after[SLOT[2] + 2] = 0   # its own valid flag
    yield s == want and m == after, f"starter: {what}: {s}"

SHORT = 78                                                       # so many bytes at the beginning: all the short readings
def disturbed(where, sure, part):
    """Every single byte of the short readings falsified, and whole pieces: a confirmed installation survives that. On trial at least the stock firmware does, and the clock always starts"""
    before = with_slot(small, 2) if where == 2 else with_slot(small, 1, MOVED, NEXT + 1); other = 3 - where; bad, n, seen = [], 0, {}
    if sure: before = flipped(flipped(before, SLOT[where] + MARKS, 255), SLOT[where] + MARKS + 1, 255)
    cases = [(f"byte {k}: {name}", [k], how) for k in range(SHORT) for name, how in (("one bit", lambda v, k=k: v ^ 1 << k % 8), ("all bits", lambda v: v ^ 255))]
    cases += [(f"bytes {k} to {k + 11}: {name}", range(k, k + 12), how) for k in range(0, SHORT, 4) for name, how in (("ones", lambda v: 255), ("zeros", lambda v: 0))]
    for what, which, how in cases[part::PARTS]:
        m = bytearray(before); r = [start(m, upset=Upset(which, how), quick=True), start(m, quick=True)]; n += 1
        for x in r: x = x.split(",")[0]; seen[x] = seen.get(x, 0) + 1
        if m[SLOT[other]:END[other]] != before[SLOT[other]:END[other]] or not all(x.split(",")[0] in ("changed", "careful", "changed" if sure else "stock") for x in r) or m[END[2]:] != before[END[2]:] or m[:SLOT[1]] != before[:SLOT[1]]: bad.append((what, r))
    yield not bad, f"starter in slot {where}, {'confirmed' if sure else 'on trial'}: {n} kinds of disturbed short readings: stock firmware untouched, both starts work {seen} {bad[:4]}"
PARTS = 4

def free_of_stock():
    """None of Xiaomi's code in the small image: longest piece it shares with the stock firmware"""
    def shared(n): seen = {app[i:i + n] for app, *_ in BUILT for i in range(len(app) - n)}; return [small[i:i + n] for i in range(len(small) - n) if small[i:i + n] in seen and len(set(small[i:i + n])) > 2]
    n = max(k for k in range(4, 40) if shared(k)); yield n <= 12, f"small image, {len(small)} bytes: shares at most {n} bytes in a row with the stock firmware ({shared(n)[0].hex()})"


def never_ready():
    """An A1 display that never says "ready": the stock firmware waits until the watchdog restarts the clock, the changed one goes on after about 3 s"""
    def waits(image, limit):                                         # -> does it come back? Its last sign of life for the watchdog
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS); u.mem_map(BASE, 0x18000); u.mem_write(BASE, image); u.mem_map(0x50000000, 0x10000); u.reg_write(UC_ARM_REG_SP, 0x07FD7E00); u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(0x07FCC448 | 1, STOP, count=limit); return u.reg_read(UC_ARM_REG_PC) == STOP, struct.unpack("<H", u.mem_read(0x50003100, 2))[0]
    r = [waits(stock, 3_000_000), waits(full, 20_000_000), waits(full, 30_000_000)]; yield r == [(False, 0), (False, 200), (True, 200)], f"display A1 that never gets ready: {r}"

def before_us():
    """Both run before starter.c at every restart. The note about a crash and the time of the program before must survive them"""
    n = struct.unpack(">H", flash[6:8])[0]; got, first = boot_rom(Chip(flash)); yield got[:n] == flash[8:8 + n], f"the chip's ROM starts the boot loader, {n} bytes"
    load(Chip(with_slot(small))); second = load.wrote; keep = {**{patch.NOTE_AT - BASE + i: "note" for i in range(12)}, **{0x14660 + i: "time" for i in range(4)}}
    def parts(s): e = sorted(s); a = [x for x in e if x - 1 not in s]; b = [x for x in e if x + 1 not in s]; return ", ".join(f"{BASE + x:08x} to {BASE + y:08x}" for x, y in zip(a, b) if y - x > 200)
    lost = {keep[x] for x in (first | second) & keep.keys()}; yield not lost and len(small) <= len(second), f"   it writes to {parts(first)}, the boot loader to {parts(second)}: note and time of a crash survive{f', NOT {lost}' if lost else ''}"

JOBS = [(loader,), (before_us,), *[(never_ready,)] * (not SECOND), (complete, "stock firmware, slot 2 empty", full, 290), (complete, "changed firmware, slot 2 in use", full, 290), *((complete, n, small, len(small_package) // 244 + 1) for n in SITUATIONS),
        *((lost, n, package, 100) for n in list(SITUATIONS)[:2]), *((lost, n, small_package, k) for n in SITUATIONS for k in (1, 9)), *((refused, n) for n in list(SITUATIONS)[:2]), (protected,), (removing,), (strange,), (narrow, 23, package), (narrow, 100, package), (narrow, 23, small_package),
        (trial, 2), (trial, 1), (later, 2), (later, 1), *((doubt, x) for x in DOUBTS), *((disturbed, n, sure, k) for n in (2, 1) for sure in (True, False) for k in range(PARTS)), (free_of_stock,)]
def run(i):
    got, since = [], time.monotonic()
    try:
        for x in JOBS[i][0](*JOBS[i][1:]): got.append(x)
    except Exception: got.append((False, f"{JOBS[i][0].__name__}: " + traceback.format_exc()))      # as text: not every exception can be passed on
    return got, time.monotonic() - since

if __name__ == "__main__":
    fails = 0
    with multiprocessing.get_context("fork").Pool() as pool:
        for part, seconds in pool.imap(run, range(len(JOBS))):
            for ok, text in part: fails += not ok; print("ok  " if ok else "FAIL", text, flush=True)
            if "-v" in sys.argv: print(f"     {seconds:.1f} s")
    print("FAILED" if fails else "ALL PASS"); sys.exit(bool(fails))
