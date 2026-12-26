"""Which clock do the tests simulate? One with the first build of Xiaomi's program (backup/) or one with the second build
(backup/second_clock/). The second one if an image for it is among the arguments, or with --second-clock. All addresses in
the tests are those of the first build, A() translates them."""
import os, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE.parent / "da14585"))
import patch

BK = HERE.parent / "backup"
SECOND = "--second-clock" in sys.argv or any(Path(a).is_file() and Path(a).stat().st_size == patch.SEPTEMBER.size for a in sys.argv[1:])
if "--second-clock" in sys.argv: sys.argv.remove("--second-clock")
SECOND = SECOND or "SECOND_CLOCK" in os.environ                   # for the processes that a test starts
if SECOND: os.environ["SECOND_CLOCK"] = "1"
OWN = BK / "second_clock" if SECOND else BK
BUILD = patch.SEPTEMBER if SECOND else patch.APRIL; A = BUILD.at
rom, ram, flash = (BK / "boot_rom.bin").read_bytes(), (OWN / "stock_ram_running.bin").read_bytes(), (OWN / "stock_flash_1.bin").read_bytes()
stock = patch.stock(OWN / "stock_flash_1.bin")
