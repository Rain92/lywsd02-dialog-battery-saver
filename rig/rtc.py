#!/usr/bin/env python3
"""The clock's time chip: how wrong is it, how fast does it drift?

  rtc.py measure [SECONDS]     compare it with this computer's network time (default 15 s, changes nothing)
  rtc.py set                   set it to this computer's local time, exact to a few milliseconds

Drift for patch.py --ppm: measure, wait an hour or more, measure again. The chip has its own small
battery and crystal, so the clock may do anything in between except being set.
"""
import calendar, json, struct, subprocess, sys, time
from pathlib import Path
import rig, swd

HERE = Path(__file__).resolve().parent
LOG = HERE.parent / "captures/rtc.json"                  # [[computer's time, error in seconds], ...]
CODE, STACK, JOB = 0x07FC4000, 0x07FC7E00, 0x07FC7F00
FIRST = 1.0                                              # s from the start of the chip until it counts for the first time
now = time.time
bcd = lambda v: (v >> 4) * 10 + (v & 15)
to_bcd = lambda v: v // 10 << 4 | v % 10


class Chip:
    """da14585/clockchip.c in the RAM of the stopped clock"""
    def __init__(self):
        self.w = w = swd.Swd(swd.Probe(1000))
        w.attach()
        w.write(swd.DHCSR, 0xA05F000B)
        code = (HERE.parent / "da14585/clockchip.bin").read_bytes()
        self.code = struct.unpack(f"<{(len(code) + 3) // 4}I", code.ljust((len(code) + 3) // 4 * 4, b"\0"))
        w.write(CODE, *self.code)
        if tuple(w.read(CODE, len(self.code))) != self.code:
            raise SystemExit("helper program did not arrive intact")

    def start(self, regs=None):
        w = self.w
        w.write(JOB, 1 if regs else 0, 0, 0, 0, 0, 0, *(regs or [0] * 9))
        w.reg(13, STACK); w.reg(15, CODE); w.reg(16, 0x01000000)
        w.write(swd.DHCSR, 0xA05F0009)

    def until(self, ok, what):
        t = now()
        while not ok(j := self.w.read(JOB, 15)):
            if now() - t > 3:
                raise SystemExit(what)
        return j

    def time(self):
        """Wait for its next second -> (computer's time at that moment, the chip's time)"""
        n = self.until(lambda j: j[2] == 2 and j[3], "the time chip does not answer")[3]
        j = self.until(lambda j: j[3] != n, "the time chip stands still")
        tries = []
        for _ in range(8):                               # the quickest look at the cycle counter is the most exact one
            a = now(); c = self.w.read(0xE000E018)[0]; b = now()
            tries.append((b - a, (a + b) / 2, c))
        _, t, c = min(tries)
        r = [bcd(v & m) for v, m in zip(j[8:15], (127, 127, 63, 63, 7, 31, 255))]
        start = calendar.timegm((2000 + r[6], r[5], r[3], r[2], r[1], r[0]))
        t -= ((j[5] - c) & 0xFFFFFF) / 16e6              # so long ago
        later = (bcd(j[4]) - r[0]) % 60                  # seconds since the date was read, whole minutes to be added
        return t, start + later + 60 * round((t - self.began - later) / 60), j

    def finish(self):
        """Let the helper end its last transfer before the power goes off"""
        self.w.write(JOB + 4, 2)
        self.until(lambda j: j[2] == 3, "the time chip was left in the middle of a transfer")

    def error(self, seconds):
        self.began = now()
        got = []
        while not got or now() - self.began < seconds:
            t, chip, j = self.time()
            got.append((t, chip - t - offset(t)))
        if j[8] & 0x80:
            print("The chip's flag says that its supply was too low since it was last set: check the small battery.")
        mid = sorted(e for _, e in got)[len(got) // 2]
        return got[len(got) // 2][0], mid, max(abs(e - mid) for _, e in got)


def offset(t):
    return time.localtime(t).tm_gmtoff


def main(argv):
    if argv[1:2] not in (["measure"], ["set"]):
        raise SystemExit(__doc__)
    if subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], capture_output=True, text=True).stdout.strip() != "yes":
        print("Warning: this computer's clock is not synchronized with the network.")
    old = json.loads(LOG.read_text()) if LOG.exists() else []
    with rig.Supply(None, rig.SWD_MV) as s:
        rig.restart(s); time.sleep(1)
        chip = Chip()
        try:
            if argv[1] == "set":
                t0 = int(now()) + 3                      # this second begins when the chip counts for the first time
                c = time.localtime(t0 - 1)
                chip.start([0, 0, *map(to_bcd, (c.tm_sec, c.tm_min, c.tm_hour, c.tm_mday, (c.tm_wday + 1) % 7, c.tm_mon, c.tm_year % 100))])
                chip.until(lambda j: j[2] == 1, "the time chip does not answer")
                time.sleep(t0 - FIRST - 0.0027 - now())
                chip.w.write(JOB + 4, 1)
                old = []
            else:
                chip.start()
            t, e, spread = chip.error(4 if argv[1] == "set" else float(argv[2]) if len(argv) > 2 else 15)
            chip.finish()
        finally:
            chip.w.p.close()
    print(f"{time.strftime('%d.%m. %H:%M:%S', time.localtime(t))}: the time chip is {abs(e):.4f} s {'ahead' if e > 0 else 'behind'} (+- {spread * 1000:.1f} ms)")
    for t1, e1 in old[:1]:
        d = e - e1; whole = round(d); d -= whole         # patch.py --ppm moves the chip by whole seconds
        print(f"since {time.strftime('%d.%m. %H:%M:%S', time.localtime(t1))}: {d * 1000:+.1f} ms{f' and {whole:+d} s in whole seconds' if whole else ''}"
              f" = {d / (t - t1) * 1e6:+.2f} ppm (+- {0.002 / (t - t1) * 1e6:.2f}) = {d / (t - t1) * 86400 * 30.4:+.0f} s per month")
    LOG.parent.mkdir(exist_ok=True)
    LOG.write_text(json.dumps(old + [[t, e]]))
    if argv[1] == "set" and abs(e) > 0.02:
        raise SystemExit("The time chip did not start at the right moment: please set it again.")


if __name__ == "__main__":
    main(sys.argv)
