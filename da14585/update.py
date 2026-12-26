#!/usr/bin/env python3
"""Wireless update: changes slot 2 of the clock over Bluetooth. The stock firmware in slot 1 stays.

  update.py                           list the clocks in reach
  update.py write IMAGE.bin ADDRESS   install an image made by patch.py, with or without --starter
  update.py remove ADDRESS            make slot 2 invalid, the stock firmware starts again

Uses the update service in Xiaomi's firmware (Dialog SUOTA), so it also works with a clock that still has the stock
firmware 1.1.2_0097. The clock runs from RAM and goes on when a transfer breaks off. If it restarts before the next
attempt, the boot loader finds no valid image in slot 2 and starts the stock firmware.
Xiaomi's receiver takes the older slot, patch.py changes it to always take slot 2. As long as the stock firmware is running,
that can only go wrong when slot 2 is valid but not started: the receiver would take slot 1. The image therefore carries
the version and build time of the stock firmware in this clock, and the receiver refuses to replace an image by the same one.
Needs a computer with Bluetooth and `pip install bleak`.
"""
import asyncio, re, struct, sys, time, zlib
from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError

MIBEACON = "0000fe95-0000-1000-8000-00805f9b34fb"
SOFTWARE, HARDWARE, MAKER, SERIAL = (f"00002a{x}-0000-1000-8000-00805f9b34fb" for x in ("28", "27", "29", "25"))
MEM_DEV, GPIO_MAP, PATCH_LEN = "8082caa8-41a6-4021-91c6-56f9b954cc34", "724249f0-5ec3-4b5f-8804-42345af08651", "9d84b9a3-000c-49d8-9183-855b673fda31"
PATCH_DATA, STATUS = "457871e8-d516-4ca1-9116-57d0b17b9cb2", "5f78df94-798c-46f5-990a-b3eb6a065c88"
SLOT2, END, RESTART = 0x13000002, 0xFE000000, 0xFD000000            # commands: update slot 2 in the flash memory, ...
PINS = 0x05060300                                                   # of the flash memory on this board
STARTED, OK = 0x10, 0x02
HINT = """ Take its batteries out for 10 seconds and try again.
If that does not help, slot 2 is damaged: the clock works with the stock firmware, but needs the wires (rig/install.py) for another one."""
ERRORS = {4: "checksum of the transfer", 5: "length of a block", 6: "writing the flash memory", 7: "block too large", 8: "wrong order", 0x11: "slot", 0x12: "header of the image",
          0x13: "size of the image", 0x14: "header of the flash memory", 0x15: "slot 2 is in use, it would replace the stock firmware." + HINT, 0x16: "reading the flash memory"}
SIZES, VERSION = (70556, 70472), b"0097"                             # of the stock firmware, which was built twice: in April and in September 2021
BUILT = (0x606D5870, 0x61458E70)
STARTER = b"LYWSD02 starter\0"                                       # at the address 16 of patch.py --starter


class Refused(Exception):
    pass


def package(code):
    """Header for the boot loader, program, checksum. The clock itself adds the number and at last the valid flag."""
    head = struct.pack("<4BII16sI", 0x70, 0x51, 0xFF, 0, len(code), zlib.crc32(code), (VERSION + b"\0").ljust(16, b"\xff"), BUILT[0])
    data = (head + b"\0").ljust(64, b"\xff") + code
    x = 0
    for b in data:
        x ^= b
    return data + bytes([x])


def stamped(data, second):
    """The receiver never replaces a program by one with the same version and build time. With those of the stock firmware that is in this clock, slot 1 is safe."""
    time, x = struct.pack("<I", BUILT[second]), data[-1]
    for b in data[28:32] + time:
        x ^= b
    return data[:28] + time + data[32:-1] + bytes([x])


def said(maker):
    """What the clock says in place of its manufacturer -> state (stock, confirmed, on trial, gave up), version, why it did not
    run at first or gave up. That is a letter and two numbers of 21 bits, 6 bits in each character, see starter.c"""
    m = re.fullmatch(rb"L([Ltx])(\d{4})(.)(.{7})", maker.rstrip(b"\0"), re.S)
    if not m:
        return "stock", 0, ""
    state, version, why, code = {b"L": "confirmed", b"t": "on trial", b"x": "gave up"}[m[1]], int(m[2]), m[3].decode("latin1"), m[4]
    if why == " ":
        return state, version, code.decode("latin1")
    x = 0
    for c in code:
        x = x << 6 | c - 48 & 63
    a, b = x >> 21, x & 0x1FFFFF
    place = lambda v: f"{(0x7FC0000 if v >> 16 & 1 else 0x7F00000) + (v & 0xFFFF) * 2:08x}"
    return state, version, {"C": f"C crashed at {place(a)}, called from {place(b)}, second {a >> 17 << 4 | b >> 17} of 256", "S": f"S restarted at {a << 21 | b}", "P": "P power was gone",
                            "F": f"F other firmware, {a} bytes, checksum & 0x1fffff = {b:x}", "D": f"D display {a:02x}", "W": "W flash memory cannot be written"}.get(why, why)


async def talk(device, data, progress, only_start=False):
    """Transfer and restart. only_start: the first block is enough to make slot 2 invalid."""
    status = asyncio.Queue()

    async def expect(want, what):
        got = (await asyncio.wait_for(status.get(), 15))[0]
        if got != want:
            raise Refused(f"{what}: {ERRORS.get(got, f'status {got:#x}')}")

    async with BleakClient(device, timeout=60) as c:
        if not c.services.get_characteristic(MEM_DEV):
            raise Refused("this clock has no update service")
        version = bytes(await c.read_gatt_char(SOFTWARE))
        if VERSION not in version:
            raise Refused(f"the image belongs to firmware 1.1.2_0097, this clock says {version!r}")
        name = bytes(await c.read_gatt_char(HARDWARE))              # for example F2_LN. Others: W4 W5 W6 A2 A3 A4, on which Xiaomi's program never draws
        if not only_start and name[-2:] not in (b"LN", b"A1", b"WF", b"W2", b"W3"):
            raise Refused(f"the changes are made for the displays LN, A1, WF, W2 and W3, this clock says {name!r}")
        data = stamped(data, bytes(await c.read_gatt_char(SERIAL))[4:8] == b"0098")      # the second build puts this into the serial number
        await c.start_notify(STATUS, lambda _, x: status.put_nowait(bytes(x)))
        await c.write_gatt_char(MEM_DEV, struct.pack("<I", SLOT2), response=True)
        await expect(STARTED, "start")
        await c.write_gatt_char(GPIO_MAP, struct.pack("<I", PINS), response=True)
        out = c.services.get_characteristic(PATCH_DATA)
        for _ in range(50):                                         # the computer may learn a moment after connecting that more than 20 bytes fit into a packet
            if out.max_write_without_response_size > 20:
                break
            await asyncio.sleep(0.1)
        most, size, at = min(244, out.max_write_without_response_size), 0, 0
        while at < len(data):
            block = data[at:at + most]                              # Xiaomi's version wants each block in a single packet
            if len(block) != size:
                size = len(block)
                await c.write_gatt_char(PATCH_LEN, struct.pack("<H", size), response=True)
            await c.write_gatt_char(out, block, response=False)
            await expect(OK, f"after {at} bytes")
            at += size
            progress(at / len(data))
            if only_start and at >= 64:                             # the header
                break
        else:
            await c.write_gatt_char(MEM_DEV, struct.pack("<I", END), response=True)
            await expect(OK, "end")
        try:
            await c.write_gatt_char(MEM_DEV, struct.pack("<I", RESTART), response=True)
        except Exception:
            pass                                                    # it may be gone before it answers


async def clocks(seconds, address=None, until=lambda found: False):
    """Listen: {address: [device, changed firmware?, signal]}"""
    found = {}

    def heard(device, adv):
        m = adv.service_data.get(MIBEACON, b"")
        if m[2:4] == b"\x5b\x04" and address in (None, device.address):
            changed = m[12:14] == b"\x0d\x10"                       # only the changed firmware sends both values together
            found[device.address] = [device, changed or device.address in found and found[device.address][1], adv.rssi]

    async with BleakScanner(heard):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not until(found):
            await asyncio.sleep(0.2)
    return found


async def main(argv):
    if len(argv) == 1:
        print("listening for one minute ...", flush=True)
        for a, (_, changed, signal) in (await clocks(60)).items():
            print(f"  {a}  {'changed' if changed else 'stock'} firmware, signal {signal} dBm")
        return
    remove = argv[1] == "remove"
    if argv[1] not in ("write", "remove") or len(argv) != (3 if remove else 4):
        raise SystemExit(__doc__)
    code, address, end, shown = bytes(SIZES[0]) if remove else open(argv[2], "rb").read(), argv[-1].upper(), time.monotonic() + 2700, [0]
    if len(code) not in SIZES and code[16:32] != STARTER:
        raise SystemExit("this is not an image made by patch.py")
    data = package(code)

    def progress(x):
        if x == 1 or time.monotonic() - shown[0] > 5:
            shown[0] = time.monotonic()
            print(time.strftime("%H:%M:%S"), f"{x:4.0%}", flush=True)

    print("looking for the clock, up to 45 minutes. Quickest after taking its batteries out for 10 seconds, or in the first minute\n"
          "of every half hour", flush=True)
    while True:
        found = await clocks(end - time.monotonic(), address, len)
        if not found:
            raise SystemExit("The clock has not been heard. Closer to it?")
        print(time.strftime("%H:%M:%S"), "connecting", flush=True)
        try:
            await talk(found[address][0], data, progress, remove)
            break
        except Refused as e:
            raise SystemExit(f"The clock refuses. {e}")
        except Exception as e:
            print(time.strftime("%H:%M:%S"), f"interrupted ({type(e).__name__}), once more", flush=True)
    print(time.strftime("%H:%M:%S"), "done, the clock restarts ...", flush=True)
    await asyncio.sleep(3)
    found = await clocks(80 if remove else 150, address, lambda f: any(x[1] for x in f.values()))
    if not found:
        raise SystemExit("It has not been heard since. Does its display show the right time?")
    if found[address][1] == remove:
        why = ""
        try:
            async with BleakClient(found[address][0], timeout=60) as c:
                why = said(bytes(await c.read_gatt_char(MAKER)))[2]
        except Exception as e:
            print(f"cannot ask the clock why ({type(e).__name__})")
        raise SystemExit(f"The {'changed' if remove else 'stock'} firmware is running, this did not work.{' The clock says: ' + why if why else HINT}")
    print(time.strftime("%H:%M:%S"), f"The {'stock' if remove else 'new'} firmware is running.")


if __name__ == "__main__":
    try:
        asyncio.run(main(sys.argv))
    except BleakError as e:
        raise SystemExit(f"Bluetooth: {e.args[0] if e.args else repr(e)}")
    except KeyboardInterrupt:
        raise SystemExit("stopped")
