#!/usr/bin/env python3
"""Put a firmware image into slot 2 of the clock's flash. The stock image in slot 1 stays.

  install.py write IMAGE.bin   install (starts because its number 0 follows the stock 255)
  install.py remove            delete slot 2, the stock firmware starts again
"""
import struct, sys, time, zlib
import rig
from backup import BUF, CHUNK, Target

SLOT1, SLOT2, SLOT2_END, SECTOR = 0x4000, 0x1F000, 0x36000, 4096


def image(code):
    """64-byte header of the DA14585 loader: signature, valid flag, number, size, CRC-32."""
    head = struct.pack("<4BII16sI", 0x70, 0x51, 0xAA, 0, len(code), zlib.crc32(code), b"0097\0".ljust(16, b"\xff"), 0x606D5870)
    return head + b"\0" + b"\xff" * (63 - len(head)) + code


def job(t, cmd, addr, data=b"", length=None):
    if data:
        d = data.ljust((len(data) + 3) // 4 * 4, b"\xff")
        t.w.write(BUF, *struct.unpack(f"<{len(d) // 4}I", d))
    r = t.run(cmd, addr, length or len(data))
    if r:
        raise SystemExit(f"flash error {r:x} at {addr:05x}")


def read(t, addr, n):
    return b"".join(t.data(2, addr + o, min(CHUNK, n - o + -n % 4)) for o in range(0, n, CHUNK))[:n]


def main(argv):
    new = image(open(argv[2], "rb").read()) if argv[1] == "write" else b""
    if len(new) > SLOT2_END - SLOT2:
        raise SystemExit("image too large")
    with rig.Supply(None, rig.SWD_MV) as s:
        rig.restart(s); time.sleep(0.5)
        t = Target("reader")
        try:
            t.run(1)
            stock = read(t, SLOT1, 64)
            n = struct.unpack("<I", stock[4:8])[0]
            stock += read(t, SLOT1 + 64, n)
            if stock[:3] != b"\x70\x51\xaa" or zlib.crc32(stock[64:]) != struct.unpack("<I", stock[8:12])[0]:
                raise SystemExit("slot 1 has no intact stock image to fall back to: stopping")
            t.load("writer")
            size = max(SECTOR, (len(new) + SECTOR - 1) // SECTOR * SECTOR)
            job(t, 1, SLOT2, length=size)
            for o in range(256, len(new), CHUNK):
                job(t, 2, SLOT2 + o, new[o:o + CHUNK])
            if new:
                job(t, 2, SLOT2, new[:256])          # header last: valid only when complete
            t.load("reader")
            back = read(t, SLOT2, size)
            if back != new.ljust(size, b"\xff"):
                raise SystemExit("VERIFY FAILED: do not use; run 'remove'")
            print(f"slot 2: {'wrote and verified ' + str(len(new)) + ' bytes' if new else 'empty, stock starts again'}")
        finally:
            t.w.p.close()


if __name__ == "__main__":
    main(sys.argv)
