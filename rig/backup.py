#!/usr/bin/env python3
"""Read-only copy of the clock: flash (twice, compared), OTP, registers.  backup.py DIR"""
import hashlib, struct, sys, time
from pathlib import Path
import rig, swd

CODE, STACK, JOB, BUF, CHUNK = 0x07FC4000, 0x07FC7E00, 0x07FC7F00, 0x07FC8000, 0x8000


class Target:
    def __init__(self, stub="reader"):
        self.w = w = swd.Swd(swd.Probe(1000))
        w.attach()
        w.write(swd.DHCSR, 0xA05F000B)               # halted, interrupts masked
        self.load(stub)

    def load(self, stub):
        w = self.w
        code = (Path(__file__).parent.parent / f"da14585/{stub}.bin").read_bytes()
        words = struct.unpack(f"<{(len(code) + 3) // 4}I", code.ljust((len(code) + 3) // 4 * 4, b"\0"))
        w.write(CODE, *words)
        if tuple(w.read(CODE, len(words))) != words:
            raise SystemExit("helper program did not arrive intact")

    def run(self, cmd, addr=0, length=0):
        w = self.w
        w.write(JOB, cmd, addr, length, BUF, 0)
        w.reg(13, STACK); w.reg(15, CODE); w.reg(16, 0x01000000)
        w.write(swd.DHCSR, 0xA05F0009)               # run, interrupts masked
        t = time.monotonic()
        while not w.read(swd.DHCSR)[0] >> 17 & 1:
            if time.monotonic() - t > 30:
                raise SystemExit("helper program hangs")
        done, *_, result = w.read(JOB, 5)
        if done != 0xD09E:
            raise SystemExit(f"helper program crashed (PC {w.reg(15):08x})")
        return result

    def data(self, cmd, addr, length):
        self.run(cmd, addr, length)
        return struct.pack(f"<{length // 4}I", *self.w.read(BUF, length // 4))


def main(out):
    out = Path(out); out.mkdir(exist_ok=True)
    with rig.Supply(None, rig.SWD_MV) as s:
        rig.restart(s); time.sleep(1)
        t = Target()
        try:
            jedec = t.run(1)
            print(f"flash ID {jedec:06x}", flush=True)
            size = 1 << (jedec & 0xFF)
            if jedec in (0, 0xFFFFFF) or not 1 << 16 <= size <= 1 << 22:
                raise SystemExit("implausible flash ID, stopping")
            (out / "stock_gpio_regs.bin").write_bytes(t.data(4, 0x50003000, 256))
            for name, cmd, total in (("stock_otp", 3, 0x10000), ("stock_flash", 2, size)):
                sums = []
                for k in (1, 2):
                    t0 = time.time()
                    d = b"".join(t.data(cmd, a, min(CHUNK, total - a)) for a in range(0, total, CHUNK))
                    (out / f"{name}_{k}.bin").write_bytes(d)
                    sums.append(hashlib.sha256(d).hexdigest())
                    print(f"{name}_{k}: {len(d)} bytes, {time.time() - t0:.0f} s, sha256 {sums[-1][:16]}", flush=True)
                print(f"  -> {'IDENTICAL' if sums[0] == sums[1] else 'DIFFERENT, do not trust'}", flush=True)
        finally:
            t.w.p.close()


if __name__ == "__main__":
    main(sys.argv[1])
