#!/usr/bin/env python3
"""Test rig: the PPK2 powers the clock, a Pico (debugprobe) talks to it over SWD.

  rig.py measure 600 out.ppk2   power the clock, wait, record, print the analysis
  rig.py probe                  is SWD open? power-cycles the clock and only reads
  rig.py analyze FILE.ppk2      analyse a recording (also one saved by Nordic's app)

The PPK2 is the only supply; the Pico's 3V3 pin stays unconnected. SWD tools run only
while the clock is powered, so the Pico never feeds an unpowered chip through its pins.
"""
import argparse, json, os, queue, select, signal, subprocess, sys, threading, time, zipfile
from pathlib import Path
import numpy as np
import swd

HERE = Path(__file__).resolve().parent
MAX_MV = 3300          # the PPK2 can do 5000 mV, which would destroy the clock
MEASURE_MV, SWD_MV = 3000, 3300   # 3.3 V for SWD: matches the Pico's signal level
RATE = 100_000         # samples per second
CELLS_MAH = 440        # two CR2032 in parallel, nominal


# ---------------------------------------------------------------- power supply
class Supply:
    """Clock power. Always starts switched off and is switched off on every exit."""

    def __init__(self, port=None, mv=MEASURE_MV):
        from ppk2_api.ppk2_api import PPK2_API
        if not 1800 <= mv <= MAX_MV:
            raise SystemExit(f"Refusing {mv} mV: allowed is 1800-{MAX_MV} mV")
        port = port or self._find(PPK2_API)
        users = subprocess.run(["fuser", port], capture_output=True, text=True).stdout.split()
        if users:
            raise SystemExit(f"{port} is in use (process {' '.join(users)}): close the Power Profiler app first")
        self.ppk = PPK2_API(port, timeout=1, write_timeout=1, exclusive=True)
        self.ppk.toggle_DUT_power("OFF")
        self.ppk.stop_measuring()
        time.sleep(0.2)
        self.ppk._empty_serial_buffer()
        self.ppk.get_modifiers()
        self.ppk.use_source_meter()
        self.ppk.set_source_voltage(mv)
        self.is_on = False

    @staticmethod
    def _find(api):
        for _ in range(20):    # it re-appears a moment after a reset
            found = api.list_devices()
            if len(found) == 1:
                return found[0][0]
            if len(found) > 1:
                raise SystemExit("More than one PPK2 connected: choose one with --port")
            time.sleep(0.5)
        raise SystemExit("No PPK2 found")

    def on(self):
        self.ppk.toggle_DUT_power("ON")
        self.is_on = True

    def off(self):
        self.ppk.toggle_DUT_power("OFF")
        self.is_on = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self.ppk.stop_measuring()
        finally:
            self.off()
            self.ppk.ser.flush()
            time.sleep(0.1)
            # closed here, so that ppk2_api's destructor cannot reset the PPK2: it would
            # disappear from USB for a moment and the next command would fail
            self.ppk.ser.close()


class Converter:
    """Raw PPK2 words -> microamps. Same formula as ppk2_api, for whole arrays."""
    KEEP = 300             # samples of history the two spike filters need

    def __init__(self, ppk):
        m, order = ppk.modifiers, "01234"
        col = lambda k: np.array([m[k][i] for i in order])
        self.R, self.GS, self.GI, self.O, self.S, self.I, self.UG = map(col, ("R", "GS", "GI", "O", "S", "I", "UG"))
        self.mult, self.v = ppk.adc_mult, ppk.current_vdd / 1000
        self.k1 = 0.18 * 0.82 ** np.arange(self.KEEP)
        self.k4 = 0.06 * 0.94 ** np.arange(self.KEEP)
        self.tail = None

    def __call__(self, words):
        rng = np.minimum((words >> 14) & 7, 4).astype(np.intp)
        x = ((words & 0x3FFF) * 4.0 - self.O[rng]) * (self.mult / self.R[rng])
        x = self.UG[rng] * (x * (self.GS[rng] * x + self.GI[rng]) + self.S[rng] * self.v + self.I[rng])
        if self.tail is None:
            self.tail = (np.full(self.KEEP, x[0]), np.full(self.KEEP, rng[0]))
        x, rng = np.concatenate((self.tail[0], x)), np.concatenate((self.tail[1], rng))
        self.tail = (x[-self.KEEP:].copy(), rng[-self.KEEP:].copy())
        # the first samples after a range change are spikes: use the running average there
        change = np.flatnonzero(np.diff(rng)) + 1
        spike = np.unique((change[:, None] + np.arange(3)).ravel())
        spike = spike[(spike >= self.KEEP) & (spike < len(x))]
        out = x.copy()
        if len(spike):
            hist = x[spike[:, None] - np.arange(self.KEEP)]
            out[spike] = np.where(rng[spike] == 4, hist @ self.k4, hist @ self.k1)
        return (out[self.KEEP:] * 1e6).astype("<f4")


class Reader(threading.Thread):
    """Empties the port continuously: Linux buffers only about 4 kB, i.e. 10 ms of data."""

    def __init__(self, fd):
        super().__init__(daemon=True)
        self.fd, self.data, self.stop = fd, queue.SimpleQueue(), False

    def run(self):
        while not self.stop:
            if select.select([self.fd], [], [], 0.1)[0]:
                try:
                    self.data.put(os.read(self.fd, 65536))
                except BlockingIOError:
                    pass
                except OSError as e:
                    self.data.put(e)
                    return


def record(supply, seconds, path):
    """Record to a zip holding the same session.raw layout as Nordic's app.

    Some USB controllers fetch only about 31 of the 100 kS/s. The PPK2 then drops whole blocks
    of 512 samples, which its 6-bit sample counter cannot show. Averages stay right, but times
    must come from the clock on the wall: the real rate is stored in the file.
    """
    conv, rest, got = Converter(supply.ppk), b"", 0
    supply.ppk._empty_serial_buffer()
    reader = Reader(supply.ppk.ser.fileno())
    part = Path(f"{path}.part")
    part.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            with z.open("session.raw", "w", force_zip64=True) as f:
                reader.start()
                supply.ppk.start_measuring()
                t0 = now = time.monotonic()
                while now - t0 < seconds:
                    time.sleep(0.05)
                    chunks = [reader.data.get() for _ in range(reader.data.qsize())]
                    now = time.monotonic()
                    for c in chunks:
                        if isinstance(c, OSError):
                            raise SystemExit(f"Lost the PPK2 while recording: {c}")
                    buf = rest + b"".join(chunks)
                    n = len(buf) // 4
                    rest = buf[n * 4:]
                    if n:
                        rec = np.zeros(n, dtype=[("ua", "<f4"), ("bits", ">u2")])
                        rec["ua"] = conv(np.frombuffer(buf, "<u4", n))
                        f.write(rec.tobytes())
                        got += n
                supply.ppk.stop_measuring()
            rate = got / (now - t0)
            if rate < RATE / 10:
                raise SystemExit(f"PPK2 delivered only {rate:.0f} samples/s; kept as {part}")
            z.writestr("metadata.json", json.dumps({"metadata": {
                "samplesPerSecond": rate, "startSystemTime": int((time.time() - seconds) * 1000)},
                "formatVersion": 2}))
    finally:
        reader.stop = True
        reader.join(1)
    part.rename(path)
    print(f"{rate:.0f} samples/s ({rate / RATE:.0%} of the PPK2's rate)")
    return rate


# ------------------------------------------------------------------------ SWD
def release_pins():
    """A freshly plugged-in Pico pulls its pins down, which would add tens of microamps."""
    try:
        swd.Probe().close()
    except swd.SwdError:
        pass                                 # no Pico connected


def restart(supply, wait=12):
    """A real power cycle. Asleep, the clock lives on its capacitors for up to 2 seconds and would
    simply carry on. So first catch it awake over SWD: halted, it empties them at once."""
    supply.on()
    w = swd.Swd(swd.Probe())
    t = time.monotonic()
    try:
        while time.monotonic() - t < wait:       # it wakes up for every Bluetooth transmission
            try:
                w.connect()
                w.halt()
                break
            except swd.SwdError:
                pass
    finally:
        w.p.close()                              # release the pins before the power goes
    supply.off()
    time.sleep(2)
    supply.on()


def probe(supply):
    """Power-cycle the clock, halt it and identify it. Reads only."""
    restart(supply)
    time.sleep(0.5)
    w = swd.Swd(swd.Probe())
    try:
        w.attach()
        return w.read(swd.CPUID)[0]
    finally:
        w.p.close()


# ------------------------------------------------------------------- analysis
def load_ms(path, rate=None):
    """Recording -> mean and peak microamps for every millisecond."""
    with zipfile.ZipFile(path) as z:
        rate = rate or json.loads(z.read("metadata.json"))["metadata"]["samplesPerSecond"]
        step = max(1, round(rate / 1000))
        mean, peak, rest = [], [], b""
        with z.open("session.raw") as f:
            while chunk := f.read(6 * step * 20000):
                buf = rest + chunk
                n = len(buf) // (6 * step)
                rest = buf[n * 6 * step:]
                ua = np.frombuffer(buf, [("ua", "<f4"), ("bits", ">u2")], n * step)["ua"].reshape(n, step)
                mean.append(np.nanmean(ua, 1, dtype=float)); peak.append(np.nanmax(ua, 1))
    return np.concatenate(mean), np.concatenate(peak), step / rate


def analyze(path, gap=0.05, rate=None):
    ua, peak, dt = load_ms(path, rate)
    total, avg = len(ua) * dt, ua.mean()
    floor = float(np.median(ua))
    busy = np.flatnonzero(ua > floor + max(15.0, floor))
    res = {"seconds": total, "average_uA": avg, "floor_uA": floor, "groups": []}
    print(f"{path}: {total:.0f} s")
    print(f"average {avg:.1f} uA  ->  {CELLS_MAH * 1000 / avg / 730.5:.1f} months on {CELLS_MAH} mAh (nominal)")
    print(f"sleep floor {floor:.1f} uA (median)\n")
    if len(busy):
        cut = np.flatnonzero(np.diff(busy) > gap / dt)
        first, last = busy[np.r_[0, cut + 1]], busy[np.r_[cut, len(busy) - 1]]
        length = (last - first + 1) * dt
        cum = np.r_[0, np.cumsum((ua - floor) * dt)]
        charge = cum[last + 1] - cum[first]
        print(f"{'activity':<26}{'count':>6}{'every':>10}{'length':>10}{'peak':>10}{'charge':>10}{'average':>10}{'share':>7}")
        for name, lo, hi in (("very short (<8 ms)", 0, .008), ("short (8-60 ms)", .008, .06),
                             ("medium (60-300 ms)", .06, .3), ("long (>300 ms)", .3, 1e9)):
            s = (length >= lo) & (length < hi)
            if not s.any():
                continue
            every = float(np.median(np.diff(first[s])) * dt) if s.sum() > 1 else float("nan")
            pk = max(peak[a:b + 1].max() for a, b in zip(first[s], last[s])) / 1000
            part = charge[s].sum() / total
            res["groups"].append({"name": name, "count": int(s.sum()), "every_s": every, "average_uA": part})
            print(f"{name:<26}{s.sum():>6}{every:>8.2f} s{np.median(length[s]) * 1000:>7.0f} ms{pk:>7.2f} mA"
                  f"{np.median(charge[s]):>7.1f} uC{part:>7.1f} uA{part / avg:>7.0%}")
        rest = avg - floor - charge.sum() / total
        print(f"{'sleep floor':<26}{'':>46}{floor:>17.1f} uA{floor / avg:>6.0%}\n{'unassigned':<26}{rest:>63.1f} uA")
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="serial port of the PPK2 (default: find it)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure"); m.add_argument("seconds", type=float); m.add_argument("file")
    m.add_argument("--settle", type=float, default=300, help="seconds to wait after power-up")
    m.add_argument("--mv", type=int, default=MEASURE_MV)
    sub.add_parser("probe")
    a = sub.add_parser("analyze"); a.add_argument("file")
    a.add_argument("--rate", type=float, help="real samples per second (Nordic's app always claims 100000)")
    o = ap.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    if o.cmd == "analyze":
        analyze(o.file, rate=o.rate)
    elif o.cmd == "measure":
        if Path(o.file).exists():
            raise SystemExit(f"{o.file} already exists")
        with Supply(o.port, o.mv) as s:
            release_pins()
            time.sleep(3)
            s.on()
            time.sleep(o.settle)
            record(s, o.seconds, o.file)
        analyze(o.file)
    elif o.cmd == "probe":
        with Supply(o.port, SWD_MV) as s:
            print(f"SWD is open, CPUID {probe(s):08x} (expect 410cc200)")


if __name__ == "__main__":
    main()
