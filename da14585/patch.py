#!/usr/bin/env python3
"""Stock image (from the owner's own backup) -> power-saving image.

  patch.py BACKUP.bin OUT.bin [--starter] [--adv 10] [--night 5] [--rare-connect] [--ppm -11.0] [--summer-time] [--short-waveform]

With --starter only the changes and a small program that applies them at every start (starter.c), without Xiaomi's code.
"""
import argparse, hashlib, struct, subprocess, tempfile, zlib
from pathlib import Path

HERE, BASE = Path(__file__).resolve().parent, 0x07FC0000
SIZE = 70556
# Where the hooks go: texts that only the debug output used, and the display routine they replace
AREAS = {"a": (0x07FCE720, 0x07FCE92C), "b": (0x07FCD930, 0x07FCDAD4), "c": (0x07FCD4D4, 0x07FCD5C4),
         "d": (0x07FCE998, 0x07FCEA70), "e": (0x07FCE2C0, 0x07FCE390), "f": (0x07FD0800, 0x07FD0BB8),
         "epd": (0x07FCB16C, 0x07FCB1D2)}
DEBUG_TEXT = b"\x1b["                      # each text area starts like this
SLOT_AT = 0x07FC4614                       # the slot that a wireless update replaces
TRIAL_AT = AREAS["f"][0]                   # variable "trial" in hooks.c
VERSION_AT, VERSION = 0x07FC3F68, b"LL0015" # start of the manufacturer name (characteristic 2A29): which firmware is running
NOTE_AT, NOTE = 0x07FCC704, 0x50415453          # a debug text of the stock firmware, there on_crash() leaves its note for starter.c


def bl(at, to):
    d = to - (at + 4)
    assert -(1 << 24) <= d < 1 << 24 and not d & 1
    s, i1, i2 = d >> 24 & 1, d >> 23 & 1, d >> 22 & 1
    return struct.pack("<HH", 0xF000 | s << 10 | d >> 12 & 0x3FF, 0xD000 | (1 ^ i1 ^ s) << 13 | (1 ^ i2 ^ s) << 11 | d >> 1 & 0x7FF)


def hooks(slots, night, short, rare, ppm, summer):
    """Compile hooks.c for its areas -> {address: code}, symbols"""
    with tempfile.TemporaryDirectory() as t:
        ld, elf, out = f"{t}/h.ld", f"{t}/h.elf", f"{t}/h.bin"
        sections = {k: f"*(.text.{k} .text.{k}.*)" for k in AREAS}
        sections["a"] += " *(.text .rodata .rodata.*)"
        sections["f"] = "*(.text.f.trial) " + sections["f"]
        Path(ld).write_text("SECTIONS {\n" + "\n".join(f".{k} {lo:#x} : {{ {sections[k]} }}" for k, (lo, _) in AREAS.items())
                            + "\n/DISCARD/ : { *(.comment) *(.ARM.*) } }")
        subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m0", "-mthumb", "-Os", "-Wall", "-Wextra", "-Werror", "-ffreestanding",
                        "-nostdlib", "-fno-jump-tables", f"-DADV_SLOTS={slots}", f"-DNIGHT_STEP_MIN={night}", f"-DRARE_CONNECT={int(rare)}", f"-DRTC_PPM_X10={round(ppm * 10)}", f"-DSUMMER_TIME={int(summer)}", f"-DNOTE_AT={NOTE_AT:#x}", f"-DNOTE={NOTE:#x}", *(["-DWHITE_FRAMES=40", "-DWHITE_WARM=40", "-DBLACK_FRAMES=40"] if short else []), "-Wa,--no-warn", "-Wl,-e,heartbeat",
                        "-Wl,--no-warn-rwx-segments", "-T", ld, "-o", elf, HERE / "hooks.c"], check=True)
        code = {}
        for k, (lo, hi) in AREAS.items():
            Path(out).write_bytes(b"")
            subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", "-j", f".{k}", elf, out], check=True)
            code[k] = Path(out).read_bytes()
            assert len(code[k]) <= hi - lo, f"area {k} too large: {len(code[k])} of {hi - lo}"
        sym = subprocess.run(["arm-none-eabi-nm", elf], check=True, capture_output=True, text=True).stdout
        sym = {l.split()[2]: int(l.split()[0], 16) for l in sym.splitlines()}
        assert sym["trial"] == TRIAL_AT
        return code, sym


def careful(app, sym):
    """What starter.c does after a crash on trial: the pins as slowly as in the stock firmware, the flash memory stays awake"""
    return [(at, bytes(app[at - BASE:at - BASE + 4])) for at in (0x07FC4C20, 0x07FC1C58)] + [(sym["flash_awake"], b"\0"), (VERSION_AT + 7, b"careful")]


def starter(app, changes, sym, more=0):
    """Compile starter.c with the changes -> program for the free slot"""
    array = lambda name, what: f"static const uint8_t {name}[] = {{{','.join(map(str, b''.join(struct.pack('<I', at - BASE | len(new) << 18) + new for at, new in what) + bytes(4)))}}};\n"
    with tempfile.TemporaryDirectory() as t:
        Path(f"{t}/patches.h").write_text(f"#define STOCK_SIZE {len(app)}u\n#define STOCK_CRC {zlib.crc32(app):#x}u\n#define SLOT_AT {SLOT_AT:#x}\n#define TRIAL_AT {TRIAL_AT:#x}\n#define NAME_AT {VERSION_AT:#x}\n"
                                          f"#define NOTE_AT {NOTE_AT:#x}\n#define NOTE {NOTE:#x}u\n#define NOTE_BEFORE {struct.unpack_from('<I', app, NOTE_AT - BASE)[0]:#x}u\n#define VERSION \"{VERSION.decode()}\"\n"
                                          + f"static const uint8_t parts[] = {{{','.join(str(zlib.crc32(app[i:i + 4096]) & 255) for i in range(0, len(app), 4096))}}};\n"
                                          + array("patches", changes) + array("careful", careful(app, sym)))
        Path(f"{t}/s.ld").write_text(f"SECTIONS {{ .boot {BASE:#x} : {{ KEEP(*(.vectors)) *(.boot) . = ALIGN(4); MAIN_LOAD = .; }}\n"
                                     ".main 0x07FD6000 : AT(MAIN_LOAD) { MAIN_START = .; *(.main) *(.text .text.* .rodata .rodata.* .data .bss) . = ALIGN(4); " f". += {more}; MAIN_END = .; }}\n"
                                     f"IMAGE_SIZE = MAIN_LOAD + SIZEOF(.main) - {BASE:#x};\n/DISCARD/ : {{ *(.comment) *(.ARM.*) }} }}")
        subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m0", "-mthumb", "-Os", "-Wall", "-Wextra", "-Werror", "-ffreestanding", "-nostdlib", "-fno-jump-tables", "-fno-tree-loop-distribute-patterns",
                        f"-I{t}", "-Wl,-e,reset", "-Wl,--no-warn-rwx-segments", "-T", f"{t}/s.ld", "-o", f"{t}/s.elf", HERE / "starter.c", "-lgcc"], check=True)
        subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", f"{t}/s.elf", f"{t}/s.bin"], check=True)
        nm = subprocess.run(["arm-none-eabi-nm", f"{t}/s.elf"], check=True, capture_output=True, text=True).stdout
        code = Path(f"{t}/s.bin").read_bytes()
    symbols = {l.split()[2]: int(l.split()[0], 16) for l in nm.splitlines()}
    assert struct.unpack_from("<2I", code) == (0x07FD7B00, symbols["reset"] | 1), "the boot loader needs stack and entry point first"
    if not 0 < (64 + len(code)) % 4096 <= 4096 - 16:     # the marks need the last 16 bytes of the last sector
        assert not more; return starter(app, changes, sym, 32)
    return code, symbols


def build(app, adv=10.0, night=0, short=False, rare=False, ppm=0.0, summer=False):
    """-> changed image, [(address, new bytes)], symbols"""
    app, changes = bytearray(app), []

    def put(at, old, new):
        o = at - BASE
        assert app[o:o + len(old)] == old, f"unexpected bytes at {at:08x}: {app[o:o + len(old)].hex()}"
        app[o:o + len(new)] = new
        if new: changes.append((at, bytes(new)))

    def call(at, old, new):
        put(at, bl(at, old), bl(at, sym[new]))

    n = round(adv / 0.000625 / 64)                       # Bluetooth transmissions: stock 1600 x 0.625 ms = 1 s
    assert 16 <= n <= 255, "--adv: 0.7 to 10.2 seconds"
    code, sym = hooks(n * 64, night, short, rare, ppm, summer)
    for k, c in code.items():
        put(AREAS[k][0], b"" if k == "epd" else DEBUG_TEXT, c)

    # debug output: return 1 at once (movs r0,#1; bx lr). Its texts are gone.
    put(0x07FC091E, bytes.fromhex("0fb4f0b5"), bytes.fromhex("01207047"))

    put(0x07FC3694, bytes.fromhex("19208001"), bytes([n, 0x20, 0x80, 0x01]))      # movs r0,#n; lsls r0,r0,#6
    put(0x07FD00C6, struct.pack("<HH", 1600, 1600), struct.pack("<HH", n << 6, n << 6))
    put(0x07FC81C0, bl(0x07FC81C0, 0x07FC7246), bytes.fromhex("00bf00bf"))        # on_values() does this
    call(0x07FC9510, 0x07FC8270, "on_values")

    # At the start the stock firmware erases history, settings and the pairing with the Xiaomi app when the last
    # hourly record is more than 10 days old, for example after a long time without batteries: never do that
    put(0x07FC84AC, bytes.fromhex("26d1"), bytes.fromhex("26e0"))                  # bne -> b, to "return 0"

    # Wireless update (update.py): always into slot 2. The stock receiver takes the older slot, here the stock firmware
    # in slot 1, but refuses an image with the version and time stamp of the one that is in the slot already
    put(SLOT_AT, bytes.fromhex("687c"), bytes.fromhex("0220"))                     # ldrb r0,[r5,#17] -> movs r0,#2
    put(0x07FC4500, bytes.fromhex("09d0"), bytes.fromhex("00bf"))                  # beq -> nop: no refusal in slot 2
    put(0x07FC44DC, bytes.fromhex("22d0"), bytes.fromhex("00bf"))                  # the same in slot 1, when starter.c is there
    put(VERSION_AT, b"miaomiaoce.com", VERSION + b" changed")

    # one job per minute
    put(0x07FC916C, struct.pack("<I", 0x07FC9087), struct.pack("<I", sym["heartbeat"] | 1))
    call(0x07FC82E4, 0x07FC091E, "on_connect")
    call(0x07FC7970, 0x07FC091E, "on_time_set")
    call(0x07FC1C58, 0x07FC1C22, "on_flash_wake")
    call(0x07FC4C20, 0x07FCA488, "pads")
    put(0x07FC0604, struct.pack("<I", 0x07FC0585), struct.pack("<I", sym["on_crash"] | 1))      # the watchdog
    put(0x07FC0608, struct.pack("<I", 0x07FC056D), struct.pack("<I", sym["on_crash"] | 1))      # the program failed

    call(0x07FC8216, 0x07FCADD6, "display_gate")

    # Display A1: wait until it is ready, but not without end
    put(0x07FCC44A, bytes.fromhex("07210020") + bl(0x07FCC44E, 0x07FC144E), bl(0x07FCC44A, sym["a1_ready"]) + bytes.fromhex("10bd00bf"))

    # Display LN. All these places are only for this kind, the others go on with the code of the stock firmware
    call(0x07FCA8D6, 0x07FCB8C4, "display_on")                                    # before a normal update
    put(0x07FCB1D2, bytes.fromhex("70b5"), struct.pack("<H", 0xE000 | (sym["epd_send"] - 0x07FCB1D6) >> 1 & 0x7FF))
    call(0x07FCA6E2, 0x07FC3DC0, "display_wait")                                  # after a normal refresh
    call(0x07FCA642, 0x07FC3DC0, "display_wait")                                  # after clearing at power-up
    call(0x07FCA7A4, 0x07FC3DC0, "display_wait")                                  # after a full refresh
    call(0x07FCA4EE, 0x07FC3DC0, "display_done")
    # A full refresh is complete: switch the display off. Stock repeats the picture first and
    # sends "off" 0.1 s later, which the busy display ignores until the next update.
    put(0x07FCA57A, bytes.fromhex("02d0"), bytes.fromhex("f5d0"))                  # beq to "send the picture" -> to "switch off"
    put(0x07FCB940, bytes.fromhex("01490120"), bytes.fromhex("01490020"))
    # Send waveform and picture: the new picture is on the stack: add r0,sp,#16; bl send_waveform; nop x 3
    put(0x07FCB708, bl(0x07FCB708, 0x07FCB226) + bytes.fromhex("18210020") + bl(0x07FCB710, 0x07FCB1D2),
        bytes.fromhex("04a8") + bl(0x07FCB70A, sym["send_waveform"]) + bytes.fromhex("00bf00bf00bf"))
    for k, c in code.items():
        if c: print(f"area {k}: {len(c)} of {AREAS[k][1] - AREAS[k][0]} bytes")
    print(f"transmission every {n * 64 * 0.625 / 1000:.2f} s")
    return bytes(app), changes, sym


def arguments():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("backup"); ap.add_argument("out")
    ap.add_argument("--starter", action="store_true", help="write only the changes with the program that applies them at every start: about 3 kB without Xiaomi's code, for the free slot of any clock with this firmware")
    ap.add_argument("--adv", type=float, default=10, metavar="S", help="seconds between Bluetooth transmissions (stock 1, default 10 = longest); 2 in the minutes 0 and 30 and for 10 minutes after power-up and after a connection")
    ap.add_argument("--night", type=int, default=0, metavar="MIN", help="01:00-06:00: update the display only every MIN minutes")
    ap.add_argument("--rare-connect", action="store_true", help="accept connections only when transmitting every 2 s: minutes 0 and 30, 10 minutes after power-up and after a connection")
    ap.add_argument("--ppm", type=float, default=0, metavar="X", help="error of the time chip, negative = slow (rig/rtc.py measures it); corrected once it has added up to a second")
    ap.add_argument("--summer-time", action="store_true", help="switch between summer and winter time by itself (Central European Time)")
    ap.add_argument("--short-waveform", action="store_true", help="faster display updates, weaker contrast")
    return ap


def stock(backup):
    """The program of the stock firmware 1.1.2_0097 from a flash backup"""
    app = Path(backup).read_bytes()[0x4040:0x4040 + SIZE]
    assert hashlib.sha256(app).hexdigest() == (HERE / "stock_app.sha256").read_text().split()[0], "not firmware 1.1.2_0097"
    return app


def settings(o):
    return dict(adv=o.adv, night=o.night, short=o.short_waveform, rare=o.rare_connect, ppm=o.ppm, summer=o.summer_time)


if __name__ == "__main__":
    o = arguments().parse_args()
    app = stock(o.backup)
    image, changes, sym = build(app, **settings(o))
    if o.starter:
        image, _ = starter(app, changes, sym)
        print(f"starter: {len(image)} bytes, {sum(len(n) for _, n in changes)} of them changes in {len(changes)} places")
    Path(o.out).parent.mkdir(parents=True, exist_ok=True)
    Path(o.out).write_bytes(image)
