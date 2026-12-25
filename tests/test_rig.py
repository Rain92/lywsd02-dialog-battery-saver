#!/usr/bin/env python3
"""Rig tests against a simulated PPK2 on a pseudo-terminal. No hardware is touched."""
import errno, json, os, pty, signal, stat, struct, subprocess, sys, tempfile, threading, time, zipfile
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "rig"))
import rig, swd
from ppk2_api.ppk2_api import PPK2_API

LENGTH = {0x0C: 2, 0x0D: 3, 0x11: 2}
META = "Calibrated: 1\n" + "".join(f"R{i}: {r}\nGS{i}: {1+i/10}\nGI{i}: {1-i/50}\nO{i}: {90+i}\nS{i}: {i/1e8}\nI{i}: {-i/1e8}\nUG{i}: 1.0{i}\n"
        for i, r in enumerate((1031.64, 101.65, 10.15, 0.94, 0.043))) + "HW: 9173\nIA: 56\nEND"

class FakePPK2(threading.Thread):
    def __init__(self, log=None):
        super().__init__(daemon=True)
        self.m, s = pty.openpty(); self.port = os.ttyname(s); os.close(s)
        self.log, self.mv, self.power, self.stream, self.logfile, self.drop = [], None, None, False, log, False
        self.start()
    def note(self, e):
        self.log.append(e)
        if self.logfile: open(self.logfile, "a").write(e + "\n")
    def run(self):
        buf, seq, pend, k, t0 = b"", np.random.default_rng(1), b"", 0, 0
        os.set_blocking(self.m, False)
        while True:
            try: buf += os.read(self.m, 4096)
            except BlockingIOError: pass
            except OSError as e:
                if e.errno != errno.EIO: raise
            while buf and len(buf) >= LENGTH.get(buf[0], 1):
                c, buf = buf[:LENGTH.get(buf[0], 1)], buf[LENGTH.get(buf[0], 1):]
                if c[0] == 0x19: os.write(self.m, META.encode())
                elif c[0] == 0x0D: self.mv = (c[1] - 3) * 256 + c[2] - 32 + 800; self.note(f"mv {self.mv}")
                elif c[0] == 0x0C: self.power = bool(c[1]); self.note("ON" if self.power else "OFF")
                elif c[0] == 0x11: self.note({1: "AMPERE", 2: "SOURCE"}[c[1]])
                elif c[0] == 0x06: self.stream, k, t0 = True, 0, time.monotonic()
                elif c[0] == 0x07: self.stream = False
            if self.stream:                      # 100 kS/s in real time, with sample counter
                due = int((time.monotonic() - t0) * rig.RATE) - k
                if due > 0:
                    idx = np.arange(k, k + due); k += due
                    if self.drop: idx = idx[idx // 512 % 4 == 0]      # like the real one: whole blocks
                    pend += (seq.integers(200, 3000, len(idx)) | (1 << 14) | ((idx & 63) << 18)).astype("<u4").tobytes()
                try: pend = pend[os.write(self.m, pend):] if pend else pend
                except BlockingIOError: pass
            else: pend = b""
            time.sleep(0.0005)

def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name, info); FAILS.append(name) if not ok else None
FAILS = []
g = np.random.default_rng(7)

def convert(tmp):
    # 1. conversion equals the reference implementation, including spikes after range changes
    f = FakePPK2(); p = PPK2_API(f.port, timeout=1); p.get_modifiers(); p.current_vdd = 3000
    n = 40000
    ranges = np.repeat(g.integers(0, 4, n // 50), 50); words = (g.integers(100, 16000, n) | (ranges << 14)).astype("<u4")
    ref = np.array(p.get_samples(words.tobytes())[0]); c = rig.Converter(p)
    mine = np.concatenate([c(x) for x in np.array_split(words, 13)])
    err = np.abs(mine - ref) / np.maximum(np.abs(ref), 1)
    check("conversion matches ppk2_api", len(ref) == n and err[300:].max() < 1e-3, f"max error {err[300:].max():.1e}")

def limits(tmp):
    # 2. voltage limit, busy port
    for mv in (3301, 5000, 1000):
        f = FakePPK2()
        try: rig.Supply(f.port, mv); ok = False
        except SystemExit: ok = not f.log
        check(f"{mv} mV refused, nothing sent", ok)
    f = FakePPK2(); holder = subprocess.Popen([sys.executable, "-c", f"import time;h=open({f.port!r},'rb',0);print(1,flush=True);time.sleep(20)"], stdout=subprocess.PIPE)
    holder.stdout.readline()
    try: rig.Supply(f.port); ok = False
    except SystemExit as e: ok = "in use" in str(e) and not f.log
    check("port used by another program: refused, nothing sent", ok); holder.kill()

def record(tmp):
    # 3. measure: order of commands, exact length, power off at the end, also after an error or SIGTERM
    def order_ok(log): return log[0] == "OFF" and "mv 3000" in log and log.index("mv 3000") < log.index("ON") and log[-1] == "OFF" and "AMPERE" not in log
    f = FakePPK2(); out = tmp / "a.ppk2"
    with rig.Supply(f.port) as s: s.on(); rate = rig.record(s, 4, out)
    time.sleep(.1)
    check("measure: off, set 3000 mV, on, off", order_ok(f.log), f.log)
    check("keeps up with 100 kS/s", abs(rate - 1e5) < 2500, f"{rate:.0f}")
    check("recording has the right length", abs(zipfile.ZipFile(out).getinfo("session.raw").file_size / 6 - 400000) < 12000)
    f = FakePPK2(); f.drop = True
    with rig.Supply(f.port) as s: s.on(); rate = rig.record(s, 2, tmp / "d.ppk2")
    check("lost blocks: real rate is stored, times stay right", abs(rate - 25000) < 2500 and abs(rig.load_ms(tmp / "d.ppk2")[0].size * rig.load_ms(tmp / "d.ppk2")[2] - 2) < .1, f"{rate:.0f}")
    f = FakePPK2()
    try:
        with rig.Supply(f.port) as s: s.on(); raise RuntimeError
    except RuntimeError: pass
    time.sleep(.1); check("power off after an error", order_ok(f.log))
    f = FakePPK2(); env = dict(os.environ)
    q = subprocess.Popen([sys.executable, ROOT / "rig/rig.py", "--port", f.port, "measure", "60", tmp / "b.ppk2", "--settle", "0"], env=env, stderr=subprocess.DEVNULL)
    t = time.time()
    while "ON" not in f.log and time.time() - t < 15: time.sleep(.05)
    time.sleep(.5); q.terminate(); q.wait(10); time.sleep(.2); check("power off when stopped", order_ok(f.log))

def pins(tmp):
    # SWD pulses must never fall between two pieces, and pieces must reproduce the data
    import random
    ok = True
    for _ in range(50000):
        w = random.getrandbits(34); o, c = swd.pieces(w, 34); bits, prev = [], None
        for k, d in zip(o[::2], o[1::2]):
            q = [d >> i & 1 for i in range(k)]; ok &= 1 <= k <= 8 and not (prev == 1 and q[0] == 0); prev = q[-1]; bits += q
        ok &= bits == [w >> i & 1 for i in range(34)] and len(o) == 2 * c
    check("SWD data never falls while the clock rests", ok)
    # probe: SWD is used only while the clock is powered; a sleeping clock is caught awake, then really restarted
    f = FakePPK2(); seen = []
    class P:
        def close(self): seen.append(f.power)
    class W:
        tries = 0
        def __init__(self, p): self.p = p
        def connect(self):
            W.tries += 1; time.sleep(.05); seen.append(f.power)
            if W.tries < 5: raise swd.SwdError("asleep")
        def halt(self): seen.append(f.power)
        def attach(self): time.sleep(.05); seen.append(f.power)
        def read(self, a): return [0x410cc200]
    rig.swd = type("M", (), dict(Probe=P, Swd=W, CPUID=0, SwdError=swd.SwdError))
    with rig.Supply(f.port, rig.SWD_MV) as s: rig.probe(s)
    check("SWD only while powered", len(seen) == 9 and all(seen) and "mv 3300" in f.log, (seen, f.log))
    power = [x for x in f.log if x in ("ON", "OFF")]
    check("real restart: on, caught awake, off, on", W.tries == 5 and "ON OFF ON" in " ".join(power), power)

def analysis(tmp):
    # 5. analysis of a synthetic clock with known content, in the app's file layout
    sec, r = 180, rig.RATE; ua = np.full(sec * r, 3.0, "<f4") + g.normal(0, .5, sec * r).astype("<f4")
    for t in np.arange(1, sec, 2.0): ua[int(t * r):int(t * r) + 400] = 5000            # radio: 4 ms, 5 mA every 2 s = 10 uA
    for t in range(30, sec, 60): ua[t * r - r // 10:t * r + r * 9 // 10] = 600                              # display: 1 s, 0.6 mA per minute = 10 uA
    rec = np.zeros(len(ua), [("ua", "<f4"), ("bits", ">u2")]); rec["ua"] = ua
    with zipfile.ZipFile(tmp / "s.ppk2", "w") as z:
        z.writestr("metadata.json", json.dumps({"metadata": {"samplesPerSecond": r}, "formatVersion": 2})); z.writestr("session.raw", rec.tobytes())
    res = rig.analyze(tmp / "s.ppk2"); by = {x["name"][:4]: x for x in res["groups"]}
    check("average", abs(res["average_uA"] - ua.mean(dtype=float)) < .01); check("floor", abs(res["floor_uA"] - 3) < .1)
    check("radio share", by["very"]["count"] == 90 and abs(by["very"]["every_s"] - 2) < .01 and abs(by["very"]["average_uA"] - 10) < .2)
    check("display share", by["long"]["count"] == 3 and abs(by["long"]["every_s"] - 60) < .01 and abs(by["long"]["average_uA"] - 9.95) < .2)

def timechip(tmp):
    # 6. error of the time chip, from what the helper program in the clock would show
    import math, rtc
    class W:
        def __init__(self, error): self.error, self.t0 = error, time.time() - .02
        def chip(self, t): return t + rtc.offset(t) + self.error
        def read(self, a, n=1):
            t = time.time()
            if a == 0xE000E018: return [int(-t * 16e6) & 0xFFFFFF]
            c, first = self.chip(t), math.floor(self.chip(self.t0)); s = math.floor(c); d = time.gmtime(first)
            return [0, 0, 2, s - first + 1, rtc.to_bcd(s % 60), int((c - s - t) * 16e6) & 0xFFFFFF, 0, 0,
                    *map(rtc.to_bcd, (d.tm_sec, d.tm_min, d.tm_hour, d.tm_mday, (d.tm_wday + 1) % 7, d.tm_mon, d.tm_year % 100))]
    def one(error):
        c = rtc.Chip.__new__(rtc.Chip); c.w = W(error); got[error] = c.error(2.2)
    got, errors = {}, (-.4938, .0004, .9996, 3.25, -58.7, 75.1, -3600.2, 86400.5)      # any minute, hour and day may change in between
    runs = [threading.Thread(target=one, args=(e,)) for e in errors]; [r.start() for r in runs]; [r.join() for r in runs]
    check("time chip: error found", all(abs(got[e][1] - e) < .003 for e in errors), " ".join(f"{got[e][1]:+.4f}" for e in errors))

GROUPS = (convert, limits, record, pins, analysis, timechip)
if len(sys.argv) > 1:
    with tempfile.TemporaryDirectory() as d: globals()[sys.argv[1]](Path(d))
    sys.exit(bool(FAILS))
runs = [subprocess.Popen([sys.executable, __file__, f.__name__], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for f in GROUPS]
outs = [r.communicate(timeout=90)[0] for r in runs]; print("".join(outs))
bad = [f.__name__ for f, r in zip(GROUPS, runs) if r.returncode]
print("FAILED: " + ", ".join(bad) if bad else "ALL PASS"); sys.exit(bool(bad))
