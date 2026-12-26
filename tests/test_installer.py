#!/usr/bin/env python3
"""The installation page in a real browser (Chromium), its Bluetooth connected to a clock in the emulator: Xiaomi's update
receiver, the boot loader and starter.c run as in test_update.py (needs backup/ and pip install unicorn bleak).

  test_installer.py [SCREENSHOT_DIRECTORY] [--second-clock]
"""
import asyncio, base64, contextlib, io, json, multiprocessing, os, re, struct, subprocess, sys, tempfile, time, traceback, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread

if "--second-clock" in sys.argv: sys.argv.remove("--second-clock"); os.environ["SECOND_CLOCK"] = "1"
if __name__ == "__main__": os.environ["PICTURES"] = sys.argv[1] if len(sys.argv) > 1 else ""      # also for the other processes
HOME = "Europe/Berlin"; ZONE = os.environ["TZ"] = os.environ.get("ZONE", HOME); time.tzset()      # in another time zone the page has to take the image without summer time
pictures, sys.argv = Path(os.environ["PICTURES"]) if os.environ.get("PICTURES") else None, sys.argv[:1] + ["--summer-time"] * (ZONE == HOME)
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "da14585"))
import installer, patch, test_update as t, update
with contextlib.redirect_stdout(io.StringIO()): PAGE = installer.page(*(app for app, *_ in t.BUILT))
assert PAGE.count("PATIENCE = 300;") == PAGE.count("left + 4000") == 1; PAGE = PAGE.replace("PATIENCE = 300;", "PATIENCE = 12;").replace("left + 4000", "left + 500")      # this clock is quicker
VERSION, NAME = int(patch.VERSION[2:]), t.BASE + t.NAME; OWN = b"A1" if t.SECOND else b"LN"
ERASE = "ebe0ccd4-7a0a-4b0c-8a1a-6ff2997da3a6"


class Browser:
    """Chromium, controlled through its debugging pipe"""
    async def __aenter__(self, *more):
        self.home, self.n, self.waiting = tempfile.TemporaryDirectory(ignore_cleanup_errors=True), 0, {}
        (r1, w1), (r2, w2) = os.pipe(), os.pipe()
        def wire(): a, b = os.dup(r1), os.dup(w2); os.dup2(a, 3); os.dup2(b, 4)
        self.process = subprocess.Popen(["chromium", "--headless=new", "--remote-debugging-pipe", f"--user-data-dir={self.home.name}", "--no-first-run", "--lang=en", *self.options], preexec_fn=wire, pass_fds=(3, 4), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(r1); os.close(w2); self.out, self.events = w1, []; reader = asyncio.StreamReader(limit=1 << 27)
        await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(r2, "rb")); self.task = asyncio.create_task(self.read(reader)); return self

    def __init__(self, *options): self.options = options

    async def __aexit__(self, *_):
        with contextlib.suppress(Exception): await asyncio.wait_for(self.call("Browser.close"), 5)
        self.task.cancel(); self.process.wait(10); self.home.cleanup()

    async def read(self, reader):
        while True:
            m = json.loads((await reader.readuntil(b"\0"))[:-1])
            if "id" in m: self.waiting.pop(m["id"]).set_result(m)
            else: self.events.append(m)

    async def call(self, method, session=None, **params):
        self.n += 1; f = self.waiting[self.n] = asyncio.get_running_loop().create_future()
        os.write(self.out, json.dumps({"id": self.n, "method": method, "params": params, **({"sessionId": session} if session else {})}).encode() + b"\0")
        m = await f
        if "error" in m: raise RuntimeError(f"{method}: {m['error']}")
        return m["result"]

    async def tab(self, url, script="", width=1100, height=900, dark=False):
        target = (await self.call("Target.createTarget", url="about:blank"))["targetId"]; s = (await self.call("Target.attachToTarget", targetId=target, flatten=True))["sessionId"]
        await self.call("Page.enable", s); await self.call("Runtime.enable", s); await self.call("Emulation.setDeviceMetricsOverride", s, width=width, height=height, deviceScaleFactor=1, mobile=width < 600)
        await self.call("Emulation.setEmulatedMedia", s, features=[{"name": "prefers-color-scheme", "value": "dark" if dark else "light"}])
        if script: await self.call("Page.addScriptToEvaluateOnNewDocument", s, source=script)
        await self.call("Page.navigate", s, url=url); return Tab(self, s)


class Tab:
    def __init__(self, browser, session): self.b, self.s = browser, session

    async def js(self, code, gesture=False):
        r = await self.b.call("Runtime.evaluate", self.s, expression=code, awaitPromise=True, returnByValue=True, userGesture=gesture)
        if "exceptionDetails" in r: raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")

    async def state(self): return await self.js("[document.getElementById('step')?.textContent, document.getElementById('text')?.textContent, [...document.querySelectorAll('#buttons button')].map(b => b.textContent)]")

    async def until(self, step, seconds=60, has=""):
        """Waits until the page asks this, with these words in the text -> its text"""
        end = time.monotonic() + seconds
        while True:
            now, text, buttons = await self.state()
            if now == step and buttons and has in text or now == step == "This browser cannot use Bluetooth": return text
            if time.monotonic() > end: raise AssertionError(f"waits for '{step}', the page shows '{now}: {text}' {buttons}\n{await self.js('document.getElementById(`log`).textContent')}")
            await asyncio.sleep(.05)

    async def press(self, label): assert await self.js(f"(b => b && (b.click(), true))([...document.querySelectorAll('#buttons button')].find(b => b.textContent === {json.dumps(label)}))", True), f"no button '{label}': {await self.state()}"
    async def picture(self, name):
        if pictures: h = await self.js("document.documentElement.scrollHeight"); w = await self.js("innerWidth"); (pictures / f"{name}.png").write_bytes(base64.b64decode((await self.b.call("Page.captureScreenshot", self.s, captureBeyondViewport=True, clip={"x": 0, "y": 0, "width": w, "height": h, "scale": 1}))["data"]))


# In place of navigator.bluetooth: passes everything on to the server below
MOCK = """(() => {
  const call = async (...x) => { const r = await (await fetch(location.pathname + 'bt', { method: 'POST', body: JSON.stringify(x) })).json(); if (r.error) throw new DOMException(r.message, r.error); return r; };
  const device = new EventTarget(); device.id = 'a'; device.gatt = {
    connected: false, async connect() { await call('connect'); this.connected = true; return this; }, disconnect() { if (this.connected) { this.connected = false; call('disconnect'); } },
    async getPrimaryService(s) { this.check(); await call('service', s); return { getCharacteristic: async c => new Characteristic(c) }; }, check() { if (!this.connected) throw new DOMException('GATT Server is disconnected', 'NetworkError'); } };
  let status;
  class Characteristic extends EventTarget {
    constructor(id) { super(); this.id = id; }
    async op(...x) { device.gatt.check(); let r; try { r = await call(...x); } catch (e) { if (e.message === 'gone') device.gatt.connected = false; throw e; }
      for (const v of r.notify ?? []) setTimeout(() => { status.value = new DataView(Uint8Array.of(v).buffer); status.oncharacteristicvaluechanged?.({ target: status }); }, 1); return r; }
    async readValue() { return new DataView(Uint8Array.from((await this.op('read', this.id)).value).buffer); }
    writeValueWithResponse(v) { return this.op('write', this.id, [...v], true); }
    writeValueWithoutResponse(v) { return this.op('write', this.id, [...v], false); }
    async startNotifications() { status = this; await this.op('listen'); }
    async stopNotifications() { await this.op('deafen'); }
  }
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async t => { window.copied = t; } } });
  Object.defineProperty(navigator, 'bluetooth', { configurable: true, value: { getAvailability: async () => (await call('available')).value, requestDevice: async o => { const { id, name } = await call('choose', o.filters, o.optionalServices); device.id = id; return Object.assign(Object.create(device), { id, name, gatt: device.gatt }); } } });
})();"""


STARTING = Lock()                                                  # t.start keeps the program that it has started
class World:
    """A clock with its flash memory that restarts like the real one; troubles: {what: ...}"""
    ATTRIBUTES = {update.MEM_DEV: 2, update.GPIO_MAP: 4, update.PATCH_LEN: 8, update.PATCH_DATA: 10}
    def __init__(self, image=t.stock, mem=t.flash, **troubles):
        self.clock, self.troubles, self.off, self.starts, self.got, self.packets, self.log = t.Clock(image, mem), troubles, -34, [], [], 0, []; self.lock = Lock(); self.connected = 0

    def running(self): return self.clock.peek(NAME, 6)

    def restart(self):
        """crashes: the new program stops there, one time after the other. power: it is gone for a moment after that. again: one more start. late: only at the end of the next connection"""
        if self.troubles.pop("late", None): return
        mem = bytearray(self.clock.chip.mem); w = self.troubles
        with STARTING:
            self.starts.append(t.start(mem))
            for why, at, by in w.pop("crashes", ()): self.starts.append(t.start(mem, ram=t.crashed(t.start.image, why, at, by, int(time.time() + self.off) + time.localtime().tm_gmtoff - 5)))
            for what in ("power", "again"):
                if w.pop(what, None): self.starts.append(t.start(mem))
            self.clock = t.Clock(t.start.image, mem)

    def answer(self, op, *x):
        w = self.troubles
        if op == "available": return {"value": not w.pop("off", False)}
        if op == "choose":
            assert x[0] == [{"namePrefix": "LYWSD02"}]
            return {"error": "NotFoundError", "message": "User cancelled the requestDevice() chooser."} if w.pop("cancelled", False) else {"id": w.get("id", "a"), "name": w.get("name", "LYWSD02")}
        if op == "connect":
            self.connected += 1
            if w.get("unreachable", 0): w["unreachable"] -= 1; return {"error": "NetworkError", "message": "Connection attempt failed."}
            if w.get("forgotten"): return {"error": "NetworkError", "message": "Bluetooth Device is no longer in range."}
            return {}
        if op == "service": return {"error": "NotFoundError", "message": "No Services matching UUID found in Device."} if w.get("other_model") and x[0] == 0xFEF5 else {}
        if op == "disconnect":
            if self.clock.restarted: self.restart()
            return {}
        if op == "listen":                                         # stale: a system that takes notifications for switched on since the last connection
            self.clock.notify = lambda _, v: self.got.append(v[0])
            if not w.get("stale"): self.clock.write(13, b"\1\0")
            return {}
        if op == "deafen": w.pop("stale", 0); self.clock.write(13, b"\0\0"); return {}
        if op == "read": return {"value": list({0x2A26: w.get("version", b"1.1.2_0097"), 0x2A27: w.get("hardware", b"F2_" + OWN), 0x2A29: self.clock.peek(NAME, 14), "ebe0ccc4-7a0a-4b0c-8a1a-6ff2997da3a6": bytes([w.get("battery", 80)]),
                                                "ebe0ccb7-7a0a-4b0c-8a1a-6ff2997da3a6": struct.pack("<Ib", int(time.time() + self.off) + time.localtime().tm_gmtoff, 0)}[x[0]])}
        uuid, data, response = x[0], bytes(x[1]), x[2]
        if uuid == "ebe0ccb7-7a0a-4b0c-8a1a-6ff2997da3a6":
            now, zone = struct.unpack("<Ib", data); self.off = now - time.localtime().tm_gmtoff - time.time(); self.log.append(("time", self.off, zone))
            if not w.pop("deaf", False): t.set_time(self.clock, now)
            return {}
        assert response == (uuid != update.PATCH_DATA)
        if uuid == ERASE:                                          # would erase the history with one byte or, in the second build, with a word of 5 letters
            assert len(data) not in (1, 5); return {} if len(data) <= 5 and t.SECOND else {"error": "NotSupportedError", "message": "GATT operation failed for unknown reason."}
        if uuid == update.PATCH_DATA:
            self.packets += 1
            if self.packets in w.get("lose", ()): return {"error": "NetworkError", "message": "gone"}
            if len(data) > w.get("mtu", 247) - 3: return {} if w.get("silent") else {"error": "NotSupportedError", "message": "GATT operation failed for unknown reason."}
        self.got.clear(); self.clock.write(self.ATTRIBUTES[uuid], data); return {"notify": self.got[:]}


WORLDS = {}
class Server(BaseHTTPRequestHandler):
    def do_GET(self): self.reply(PAGE.encode(), "text/html; charset=utf-8")
    def do_POST(self):
        w, x = WORLDS[self.path.split("/")[1]], json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with w.lock: r = w.answer(*x)                              # one after the other: nobody can connect while it restarts
        self.reply(json.dumps(r).encode(), "application/json")
    def reply(self, data, kind): self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def log_message(self, *_): pass


INSTALLED = bytearray(t.with_slot(t.small)); t.start(INSTALLED); ON_TRIAL = bytes(INSTALLED); INSTALLED[t.SLOT[2] + t.MARKS] = 0; INSTALLED = bytes(INSTALLED)
NEW, DONE, LOOK, FITS, XIAOMI, FAILED = "This clock has the new software", "Done", "Look at the clock", "This clock fits", "The clock has Xiaomi's software again", "No luck this time"

async def install(tab, w, answer="Yes, keep it", seconds=30):
    await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(FITS); assert w.clock.chip.mem == t.flash; await tab.press("Install"); await tab.until(LOOK, seconds); await tab.press(answer)
def kept(w, name="changed"): m = bytearray(w.clock.chip.mem); return w.running() == patch.VERSION and [t.start(m), t.start(m)] == [name] * 2 and m[:t.SLOT[2]] == t.flash[:t.SLOT[2]]

async def smooth(tab, w):
    await tab.until("Connect the clock"); await tab.picture("1_connect"); await tab.press("Connect"); await tab.until(FITS); await tab.picture("2_fits"); await tab.press("Install"); await tab.until(LOOK); await tab.picture("3_look")
    assert w.running() == b"Lt" + patch.VERSION[2:] and w.starts == ["changed, on trial"]; await tab.press("Yes, keep it"); await tab.until(DONE); await tab.picture("4_done")
    [(_, off, zone)] = w.log; assert kept(w) and zone == 0 and -.5 < off < 1, off; await tab.press("More"); text = await tab.until(NEW); await tab.picture("5_more"); assert f"Version {VERSION}. Its time is right." == text
    await tab.press("Back to Xiaomi's software"); await tab.until(XIAOMI); assert w.starts[-1] == "stock" and w.packets == len(update.package(t.small)) // 180 + 2; return "install, confirm, time set, back to the stock firmware"
async def elsewhere(tab, w): await tab.until("Connect the clock"); assert "does not change by itself" in await tab.js("document.getElementById('summer').textContent"); return f"time zone {ZONE}: takes the version without summer time; " + await smooth(tab, w)
async def no(tab, w): await install(tab, w, "No, go back"); await tab.until(XIAOMI); assert w.starts == ["changed, on trial", "stock"], w.starts; return "'No, go back': the stock firmware runs again"
async def lossy(tab, w): await install(tab, w); await tab.until(DONE); assert kept(w) and w.packets > 30; return f"connection lost three times during the transfer: installed in the fourth attempt, {w.packets} packets"
async def narrow(tab, w): await install(tab, w, seconds=60); await tab.until(DONE); assert kept(w); return f"connection for packets of only 20 bytes: installed, {w.packets} packets"
async def middle(tab, w): await install(tab, w); await tab.until(DONE); assert kept(w) and w.packets == len(update.package(t.small)) // 180 + 1; return f"connection for packets of 182 bytes: installed at once, {w.packets} packets"
async def stale(tab, w): await install(tab, w); await tab.until(DONE); assert kept(w); return "notifications seem to be on, but are not: switched on afresh, installed"
CHOOSE = "Choose the clock once more"
async def nothing_chosen(w):
    """Until the list of the browser has been closed without a choice, and a moment for the page"""
    while "cancelled" in w.troubles: await asyncio.sleep(.05)
    await asyncio.sleep(.5)

async def forgotten(tab, w):
    await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(FITS); await tab.press("Install"); await tab.until(LOOK); w.troubles["forgotten"] = True; await tab.press("Yes, keep it"); await tab.until(CHOOSE, 5)
    w.troubles["cancelled"] = True; await tab.press("Choose"); await nothing_chosen(w); await tab.until(CHOOSE); del w.troubles["forgotten"]; await tab.press("Choose"); await tab.until(DONE); assert kept(w); return "the browser has forgotten the clock: asks for it at once, goes on where it was"
async def another(tab, w):
    await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(FITS); await tab.press("Install"); await tab.until(LOOK); w.troubles.update(forgotten=True, id="b", hardware=b"F2_W4"); await tab.press("Yes, keep it"); await tab.until(CHOOSE, 5)
    del w.troubles["forgotten"]; w.clock = t.Clock(t.stock, t.flash); await tab.press("Choose"); await tab.until("This clock has another display"); assert w.clock.chip.mem == t.flash and not w.log; await tab.press("Start again"); await tab.until("Connect the clock"); return "another clock chosen instead: is checked from the beginning, nothing written"
async def far(tab, w):
    await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(FAILED, 60); assert w.clock.chip.mem == t.flash; w.troubles.clear(); await tab.press("Try again"); await tab.until(FITS); return "clock out of reach: gives up after a while and says so, goes on when it is closer"
async def other_version(tab, w): await tab.until("Connect the clock"); await tab.press("Connect"); assert "1.1.2_0085" in await tab.until("This clock has another software version"); assert w.clock.chip.mem == t.flash; return "another version: refuses, nothing changed"
async def simulated(tab, w):
    name = w.troubles["hardware"].decode()[-2:]; await tab.until("Connect the clock"); await tab.press("Connect"); text = await tab.until(FITS); assert f"type {name}." in text and {"LN": "LN. The installation", "A1": "A1. The installation"}.get(name, "simulation") in text, text; await tab.picture(f"6_{name}"); await tab.press("Install"); await tab.until(LOOK); await tab.press("Yes, keep it"); await tab.until(DONE)
    m = bytearray(w.clock.chip.mem); assert w.running() == patch.VERSION and [t.start(m), t.start(m)] == ["changed"] * 2; return f"display {name}: says how far it has been tried, installed"
async def other_display(tab, w): await tab.until("Connect the clock"); await tab.press("Connect"); assert "type W4" in await tab.until("This clock has another display"); assert w.clock.chip.mem == t.flash; return "another display: refuses, nothing changed"
async def other_model(tab, w): await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until("This is a different model"); assert w.clock.chip.mem == t.flash; return "clock with other electronics: says so, although it speaks the same language"
async def newer(tab, w):
    await tab.until("Connect the clock"); await tab.press("Connect"); assert "Telink" in await tab.until("This is the newer version of the clock"); assert not w.connected and w.clock.chip.mem == t.flash; w.troubles.clear()
    await tab.press("Choose the clock again"); await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(FITS); return "newer clock with a Telink chip chosen: says so without connecting, then takes the older one"
BACK, HANGS, FAILS = "The clock runs Xiaomi's software", (t.WATCHDOG, 0x07FCC44E, 0x07FCC46C), (t.FAULT, 0x07F02984, 0x07FC1236)
async def begin(tab): await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(FITS); await tab.press("Install")
async def logged(tab, *what):
    """Is the log open, and can it be copied?"""
    assert await tab.js("document.querySelector('details').open"); await tab.press("Copy the log"); await asyncio.sleep(.2); text = await tab.js("window.copied"); assert all(x in text for x in what), text; assert "copied" in (await tab.state())[1]
async def crash(tab, w):
    await begin(tab); await tab.until(LOOK); assert w.starts == ["changed, on trial", "careful, on trial: C 07fcc44e 07fcc46c " + w.starts[1].split()[-1]], w.starts; await tab.press("Yes, keep it"); text = await tab.until(DONE); await tab.picture("7_careful")
    assert "more careful variant" in text and kept(w, "careful"), text; await logged(tab, '"says":"C 7fcc44e from 7fcc46c, '); ago = int((await tab.js("window.copied")).split("from 7fcc46c, ")[1].split()[0]); assert 5 <= ago < 40, ago; return f"the new firmware hangs: runs in the careful variant, the page says so and when it was ({ago} s before)"
async def crash_twice(tab, w):
    await begin(tab); text = await tab.until(BACK); await tab.picture("8_gave_up"); assert w.starts[2].startswith("stock, gave up: C 07f02984 07fc1236"), w.starts; assert "stopped twice" in text and "report" in text, text; await logged(tab, '"says":"C 7f02984 from 7fc1236, ', '"why":"C"'); m = bytearray(w.clock.chip.mem); assert t.start(m) == "stock"
    w.troubles["late"] = True; await tab.press("Start again"); await tab.until(FITS); await tab.press("Install"); await tab.until(LOOK); await tab.press("Yes, keep it"); await tab.until(DONE); assert kept(w); return "the careful variant fails as well: the stock firmware runs, the page says why. Installed again after that: does not take the old reason for the new one"
async def no_reason(tab, w): await begin(tab); text = await tab.until(BACK, 60); assert w.starts[-1] == "stock" and "not started" in text and "batteries out" in text, (text, w.starts); await logged(tab, '"version":0'); return "clock without a reason: the page says what to do"
async def power(tab, w): await begin(tab); text = await tab.until(BACK, 60); assert w.starts == ["changed, on trial", "stock, gave up: P"] and "power was gone" in text, (text, w.starts); return "the power is gone during the trial: the page speaks of the batteries"
OTHER = f"F {t.SIZE} {zlib.crc32(t.variant) & 0x1FFFFF:x}"
async def other_build(tab, w): await begin(tab); text = await tab.until(BACK, 60); assert w.starts == [f"another build, gave up: {OTHER}"] and "more than once" in text, (text, w.starts); await logged(tab, f'"says":"{OTHER}"'); return "another build of the stock firmware with the same number: runs unchanged, the page says which one"
async def in_use(tab, w): before = bytes(w.clock.chip.mem); await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(FITS); await tab.press("Install"); assert "batteries out for 10 seconds" in await tab.until(FAILED); assert w.clock.chip.mem == before; return "slot 2 in use, but not started: refused by the clock, the page says what helps"
async def cancelled(tab, w): await tab.until("Connect the clock"); await tab.press("Connect"); await nothing_chosen(w); await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(FITS); return "nothing chosen in the list: back to the start"
async def not_now(tab, w): await tab.until("Connect the clock"); await tab.press("Connect"); assert f"display type {OWN.decode()}." in await tab.until(FITS); await tab.press("Not now"); await tab.until("Connect the clock"); assert w.clock.chip.mem == t.flash; return "'Not now': back to the start"
async def off(tab, w): await tab.until("Bluetooth is off"); await tab.press("Done"); await tab.until("Connect the clock"); return "Bluetooth switched off: says so"
async def unsupported(tab, w): await tab.js("0"); await tab.until("This browser cannot use Bluetooth"); return "browser without Bluetooth: says so"
async def reloaded(tab, w): await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(LOOK); await tab.press("Yes, keep it"); await tab.until(DONE); assert kept(w); return "page closed during the trial: opened again, it goes on with the question"
async def deaf(tab, w): await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(LOOK); await tab.press("Yes, keep it"); await tab.until("That did not work"); await tab.press("Try again"); await tab.until(LOOK); await tab.press("Yes, keep it"); await tab.until(DONE); assert kept(w); return "confirmation does not arrive: noticed, asks again"
async def drifted(tab, w):
    await tab.until("Connect the clock"); await tab.press("Connect"); text = await tab.until(NEW); assert "It is 34 seconds slow." in text or "It is 35 seconds slow." in text, text; await tab.press("Set the time"); await tab.until(NEW, has="Its time is right."); assert w.clock.chip.mem == INSTALLED; return "clock with the new firmware, 34 s slow: says so, sets the time, writes nothing"
async def older(tab, w): await tab.until("Connect the clock"); await tab.press("Connect"); await tab.until(NEW); await tab.press(f"Install version {VERSION}"); await tab.until(LOOK); await tab.press("Yes, keep it"); await tab.until(DONE); assert kept(w); return "clock with an older version of the new firmware: update"

async def offered(tab, w):
    """An older version of the new firmware: is the newest offered? Only when something has changed for this display since then"""
    await tab.until("Connect the clock"); await tab.press("Connect"); text = await tab.until(NEW); buttons = await tab.js("[...document.querySelectorAll('#buttons button')].map(b => b.textContent).join('|')")
    v, kind, want = int(re.search(r"Version (\d+)", text)[1]), w.troubles["hardware"].decode()[-2:], w.troubles["offer"]; assert (f"Install version {VERSION}" in buttons) == want and len(buttons.split("|")) == 3 + want, buttons
    return f"version {v}, display {kind}: {'update offered' if want else 'no update offered, nothing has changed there'}"
def earlier(v=b"LL0010"): m = bytearray(t.running(2)); m[t.NAME:t.NAME + 6] = v; return bytes(m)
SCENES = [(smooth, {}), (no, {}), (lossy, {"lose": (1, 9, 20)}), (narrow, {"mtu": 23}), (narrow, {"mtu": 23, "silent": True}), (middle, {"mtu": 185}), (stale, {"stale": True}), (forgotten, {}), (another, {}), (far, {"unreachable": 99}), (other_version, {"version": b"1.1.2_0085"}), (other_display, {"hardware": b"F2_W4"}), *((simulated, {"hardware": b"F2_" + name, "mem": t.flipped(t.flash, 0x38401, t.flash[0x38401] & 0xF0 ^ n << 4)}) for name, n in t.FITTING if name != OWN), (other_model, {"other_model": True, "version": b"2.0.1_0060"}), (newer, {"name": "LYWSD02MMC"}), (crash, {"crashes": [HANGS]}), (crash_twice, {"crashes": [HANGS, FAILS]}), (no_reason, {"crashes": [HANGS, HANGS], "again": True}), (power, {"power": True}), (other_build, {"image": t.variant, "mem": t.with_slot(t.variant, 1, t.flash, t.LAST)}),
          (in_use, {"mem": t.with_slot(t.older)}), (cancelled, {"cancelled": True}), (not_now, {}), (off, {"off": True}), (unsupported, {}), (reloaded, {"image": t.running(2, True), "mem": ON_TRIAL}), (deaf, {"image": t.running(2, True), "mem": ON_TRIAL, "deaf": True}),
          (drifted, {"image": t.full, "mem": INSTALLED}), (older, {"image": earlier(), "mem": INSTALLED}), *((offered, {"image": earlier(v), "mem": INSTALLED, "hardware": b"F2_" + kind, "offer": offer}) for v, kind, offer in ((b"LL0012", b"LN", False), (b"LL0012", b"A1", True), (b"LL0016", b"LN", False), (b"LL0016", b"A1", False), (b"LL0016", b"WF", True), (b"LL0016", b"W2", False)))]

if ZONE != HOME: SCENES = [(elsewhere, {})]

async def scene(browser, port, i):
    f, setting = SCENES[i]; name = f"{f.__name__}{i}"; w = WORLDS[name] = World(**setting)
    try:
        tab = await browser.tab(f"http://127.0.0.1:{port}/{name}/", MOCK if f != unsupported else "delete Navigator.prototype.bluetooth")
        said = await f(tab, w); assert not w.clock.trouble and not w.clock.chip.wrong, (w.clock.trouble, w.clock.chip.wrong); return True, said
    except Exception: return False, f"{name}: {traceback.format_exc()}"

async def part(k):
    """Every PARTS-th scene in a browser of its own"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Server); Thread(target=server.serve_forever, daemon=True).start(); port = server.server_port
    async with Browser("--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows") as b:
        got = await asyncio.gather(*(scene(b, port, i) for i in range(k, len(SCENES), PARTS)))
        for name, w, h, dark in LOOKS[k:k + 1]:
            WORLDS[name] = World(); tab = await b.tab(f"http://127.0.0.1:{port}/{name}/", MOCK, w, h, dark); await tab.until("Connect the clock"); await tab.picture(name)
            got.append((await tab.js("document.documentElement.scrollWidth <= innerWidth"), f"fits the screen: {name}"))
    return got
def run(k): return asyncio.run(part(k))
PARTS, LOOKS = 6, [("phone", 360, 740, False), ("phone_dark", 390, 800, True), ("desktop_dark", 1100, 900, True), ("desktop", 1440, 900, False)]

if __name__ == "__main__" and ZONE != HOME: PARTS, LOOKS = 1, []; [(ok, text)] = run(0); print("ok  " if ok else "FAIL", text); sys.exit(not ok)
if __name__ == "__main__":
    other = subprocess.Popen([sys.executable, __file__], env={**os.environ, "ZONE": "America/New_York"}, stdout=subprocess.PIPE, text=True)
    with multiprocessing.get_context("spawn").Pool(PARTS) as pool: results = [x for got in pool.map(run, range(PARTS), 1) for x in got]
    text = other.communicate()[0]; results.append((other.returncode == 0 and text.startswith("ok"), text[5:].rstrip()))
    for ok, text in results: print("ok  " if ok else "FAIL", text)
    fails = sum(not ok for ok, _ in results); print("FAILED" if fails else "ALL PASS"); sys.exit(bool(fails))
