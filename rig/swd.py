"""SWD through a debugprobe Pico, built from raw bit sequences.

Why not OpenOCD: on this wiring a high-to-low step of SWDIO while SWCLK rests is seen by the
chip as an extra clock, and debugprobe's normal transfers make that step after every read.
Here SWDIO only ever falls together with a clock edge. debugprobe also rests the clock between
pieces of 8 bits, so pieces are cut where the data does not fall (see pieces()).
"""
import ctypes as C, struct, time

DHCSR, DEMCR, AIRCR, CPUID = 0xE000EDF0, 0xE000EDFC, 0xE000ED0C, 0xE000ED00


class SwdError(Exception):
    pass


class Probe:
    """CMSIS-DAP v2 over USB."""

    def __init__(self, khz=1000):
        L = self.L = C.CDLL("libusb-1.0.so.0")
        L.libusb_open_device_with_vid_pid.restype = C.c_void_p
        self.ctx = C.c_void_p()
        L.libusb_init(C.byref(self.ctx))
        h = L.libusb_open_device_with_vid_pid(self.ctx, 0x2E8A, 0x000C)
        if not h:
            raise SwdError("no debugprobe Pico found")
        self.h = C.c_void_p(h)
        if L.libusb_claim_interface(self.h, 0):
            raise SwdError("the Pico is in use by another program")
        self.cmd(2, 1)                                        # connect, SWD
        self.cmd(0x11, *struct.pack("<I", khz * 1000))
        self.cmd(0x13, 0)

    def cmd(self, *b):
        d, n = bytes(b), C.c_int()
        if self.L.libusb_bulk_transfer(self.h, 4, C.create_string_buffer(d, len(d)), len(d), C.byref(n), 500):
            raise SwdError("USB write failed")
        i = C.create_string_buffer(64)
        if self.L.libusb_bulk_transfer(self.h, 0x85, i, 64, C.byref(n), 1000) or i.raw[0] != d[0]:
            raise SwdError("USB read failed")
        return i.raw[1:n.value]

    def close(self):
        try:
            self.cmd(3)                                       # releases the pins
        finally:
            self.L.libusb_release_interface(self.h, 0)
            self.L.libusb_close(self.h)


def header(ap, rnw, a):
    b = (ap, rnw, a >> 2 & 1, a >> 3 & 1)
    return 1 | ap << 1 | rnw << 2 | b[2] << 3 | b[3] << 4 | (sum(b) & 1) << 5 | 0x80


def pieces(w, n):
    """Cut the n bits of w into sequences of at most 8 bits, never between a 1 and a 0."""
    out, count = [], 0
    while n:
        k = min(8, n)
        while k < n and w >> (k - 1) & 3 == 1:
            k -= 1
        out += [k, w & ((1 << k) - 1)]
        w >>= k; n -= k; count += 1
    return out, count


class Swd:
    def __init__(self, probe):
        self.p, self.errors = probe, 0

    def line_reset(self):
        """...and read DPIDR, which must be the first transfer."""
        r = self.p.cmd(0x1D, 6, 56, *b"\xff" * 7, 16, 0x9E, 0xE7, 56, *b"\xff" * 7, 2, 0, 8, 0xA5, 0x80 | 38)
        return self._read(r[1:6])

    def _read(self, b):
        v = int.from_bytes(b, "little")
        ack, data, par = v >> 1 & 7, v >> 4 & 0xFFFFFFFF, v >> 36 & 1
        if ack != 1:
            raise SwdError(f"ack {ack}")
        if data.bit_count() & 1 != par:
            raise SwdError("parity")
        return data

    def batch(self, ops):
        """ops: (ap, address, None to read | value to write). Returns the read values."""
        res, i = [], 0
        while i < len(ops):
            out, kinds, nin, seqs = [], [], 2, 0
            while i < len(ops):
                ap, a, val = ops[i]
                txn = [8, header(ap, val is None, a)]
                if val is None:
                    txn.append(0x80 | 38); ns, ni = 2, 5
                else:       # 1 in the turnaround: the pin still holds the header's last 1
                    data, k = pieces(1 | val << 1 | (val.bit_count() & 1) << 33, 34)
                    txn += [0x80 | 4, *data]; ns, ni = 2 + k, 1
                if len(out) + len(txn) > 62 or nin + ni > 64:
                    break
                out += txn; seqs += ns; nin += ni
                kinds.append(val is None); i += 1
            r = self.p.cmd(0x1D, seqs, *out)
            if r[0]:
                raise SwdError("probe error")
            r = r[1:]
            for is_read in kinds:
                if is_read:
                    res.append(self._read(r[:5])); r = r[5:]
                else:
                    if r[0] >> 1 & 7 != 1:
                        raise SwdError(f"write ack {r[0] >> 1 & 7}")
                    r = r[1:]
        return res

    def connect(self):
        idr = self.line_reset()
        # clear errors, select AP 0 bank 0, power up debug, keep data phases on WAIT/FAULT
        self.batch([(0, 0, 0x1E), (0, 8, 0), (0, 4, 0x50000001)])
        for _ in range(50):
            st, = self.batch([(0, 4, None)])
            if st >> 28 == 0xF:
                break
        else:
            raise SwdError(f"debug power-up not acknowledged (CTRL/STAT {st:08x})")
        self.batch([(1, 0, 0x23000012)])                      # words, auto-increment
        self.check()
        return idr

    def check(self):
        st, = self.batch([(0, 4, None)])
        if st & 0xB2:
            self.batch([(0, 0, 0x1E)])
            raise SwdError(f"bus error (CTRL/STAT {st:08x})")

    def read(self, addr, words=1):
        out = []
        while words:
            n = min(words, (0x400 - addr % 0x400) // 4)       # auto-increment wraps at 1 kB
            r = self.batch([(1, 4, addr)] + [(1, 12, None)] * n + [(0, 12, None)])
            out += r[1:]; addr += 4 * n; words -= n
        self.check()
        return out

    def write(self, addr, *vals):
        vals = list(vals)
        while vals:
            n = min(len(vals), (0x400 - addr % 0x400) // 4)
            self.batch([(1, 4, addr)] + [(1, 12, v & 0xFFFFFFFF) for v in vals[:n]] + [(0, 12, None)])
            addr += 4 * n; vals = vals[n:]
        self.check()

    # ---- core control
    def halt(self, tries=100):
        self.write(DHCSR, 0xA05F0003)
        for _ in range(tries):
            if self.read(DHCSR)[0] >> 17 & 1:
                return
        raise SwdError("core does not halt")

    def attach(self, tries=40):
        """Connect and halt with the watchdog frozen; retries, because sleep switches SWD off."""
        for k in range(tries):
            try:
                self.connect()
                self.halt()
                self.write(0x50003300, 8)
                return
            except SwdError as e:
                err = e
                time.sleep(0.037)
        raise SwdError(f"no connection: {err}")

    def resume(self):
        self.write(DHCSR, 0xA05F0001)

    def reg(self, n, val=None):
        """Core register n (0-15, 16 = xPSR); core must be halted."""
        if val is not None:
            self.write(0xE000EDF8, val)
        self.write(0xE000EDF4, n | (0x10000 if val is not None else 0))
        for _ in range(100):
            if self.read(DHCSR)[0] >> 16 & 1:
                return self.read(0xE000EDF8)[0] if val is None else None
        raise SwdError("register transfer timed out")
