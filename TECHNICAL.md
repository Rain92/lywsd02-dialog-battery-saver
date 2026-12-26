# Technical notes

For the LYWSD02 with the **Dialog DA14585** (circuit board `BJMMCBSLP24PCB 2018.12`, Xiaomi's firmware 1.1.2_0097, display type `LN`, `A1`, `WF`, `W2` or `W3`). Not for the newer version with a Telink chip.
What was changed and what each change saves is in the [README](README.md). This page is for people who want to know more, build their own version or measure for themselves.

- [How it works](#how-it-works) · [Where the current goes](#where-the-current-goes) · [Displays](#displays) · [Receivers](#receivers) · [Connecting](#connecting) · [Time](#time)
- [Build your own version](#build-your-own-version) · [Installation page and trial](#installation-page-and-trial) · [Wireless update](#wireless-update) · [With wires](#with-wires) · [Tests](#tests)
- [Good to know](#good-to-know) · [Tried and dropped](#tried-and-dropped)

## How it works
Xiaomi's firmware has two places for its program in the flash memory (slots). From the factory one of them is free. The boot loader starts the program with the higher number if its checksum is right, otherwise the other one.

This project is not a new firmware but a set of small changes to Xiaomi's, about 2.7 kB. They are written in C (`da14585/hooks.c`), compiled into the space of the debug texts, and `da14585/patch.py` leads the original there in about 35 places. It checks every original byte before it replaces it.
Xiaomi's program in slot 1 is never touched and starts again when slot 2 is removed or damaged. The radio settings, the one-time memory and the Bluetooth address stay as they are.

**Xiaomi has built version 1.1.2_0097 at least twice.** Both builds give the same version number and do the same, but the code is in other places, so changes for one do not fit the other:

| Build | Size | CRC-32 of the program | Differences that were found |
|---|--:|---|---|
| April 2021 | 70556 bytes | `0aa68ec9` | |
| September 2021 | 70472 bytes | `f58e48ae` | the driver for the display A1 works in steps with a timer; `0098` in the characters 5 to 8 of the serial number (characteristic 0x2A25); the characteristic for erasing the history (EBE0CCD4) takes up to 5 bytes instead of 1 |

All addresses in the source code are those of the first build. `patch.py` has a table that translates them, and `tests/test_builds.py` compares the code of both builds at every address that is used. The installation page contains the changes for both, and `starter.c` recognises the build in the clock by its size and checksum.

| | Xiaomi's firmware | changed |
|---|---|---|
| Bluetooth transmission | every 1 s; temperature, humidity and battery in turn | every 10 s, temperature and humidity together, battery 4 minutes per hour; every 2 s when somebody may want to connect, see [Connecting](#connecting) |
| program wakes up | every 1 s | every 60 s (1 s while a phone is connected) |
| sensor | every 6 s | every 60 s, right before the display update |
| display update (LN) | every minute, fixed waiting times | every minute, switched off as soon as it is ready; parts of the waveform that no segment needs are left out; shorter above 17 °C, because the ink moves faster then |
| full display refresh (LN) | every 30 min: normal update, refresh, the same picture again, 9 s | every 30 min: refresh, 3 s |
| weak batteries (LN) | the display stands still at 2.3 V, see [Good to know](#good-to-know) | works down to 2.1 V |
| flash memory chip | standby | asleep |
| debug output | on | off |
| wireless update | replaces the older of the two programs | never replaces Xiaomi's program |
| after more than 10 days without batteries | erases history, settings and pairing | keeps them |
| time | as wrong as the crystal of the time chip, no summer time | summer and winter time change by themselves, error can be corrected, see [Time](#time) |

## Where the current goes
Average in µA at 3.0 V (at the batteries) and 25 °C, measured with a Nordic Power Profiler Kit II on one clock with the display LN:

| | Xiaomi's firmware | changed | saves |
|---|--:|--:|--:|
| transmissions | 13.4 | 1.5 | 11.9 |
| program and sensor | 6.4 | 0.4 | 6.1 |
| asleep | 6.6 | 3.6 | 2.9 |
| display, every minute | 6.2 | 4.1 | 2.1 |
| full refresh, every half hour | 0.7 | 0.3 | 0.3 |
| **sum of the parts** | **33.3** | **10.0** | **23.4** |
| **measured directly** | **33.3** | **9.8** | **23.5** |

How the parts were separated:

- **Asleep:** the current between the wake-ups, good to 0.01 µA. The only change that acts there is the sleeping flash memory.
- **Transmissions:** Xiaomi's firmware with nothing changed but the interval (5 bytes) needed 12.1 ± 0.5 µA less. That makes 13.5 µC for one transmission. The changed firmware with one every second gave 12.7, with six per second 13.4.
- **Program and sensor:** what is left of the short wake-ups after that, ± 0.4 µA. In the changed firmware one measurement with its wake-up takes 22 µC, a wake-up without a measurement 2.6 µC. So a bit more than half of the saving comes from the sensor.
- **Display:** the charge of an update above everything else, 374 ± 6 µC with Xiaomi's firmware and about 250 with the changed one. At the full and half hour 1578 µC (update, refresh, the same picture again) and 869 µC (refresh only).
- **Total:** Xiaomi's firmware 22 minutes in four recordings (one of them with only the debug output switched off, that made no difference); changed 9.75 ± 0.12 µA in 46 minutes, 9.83 and 9.85 in half an hour each, all with the full refresh in the right proportion.

**The second clock, with the display A1** and Xiaomi's second build, measured in the same way, each time with one full refresh:

| | Xiaomi's firmware | changed | saves |
|---|--:|--:|--:|
| asleep | 7.4 | 4.4 | 3.0 |
| transmissions, program and most measurements | 21.1 | 1.3 | 19.8 |
| display, every minute, with the measurement right before it | 4.0 | 2.4 | 1.6 |
| full refresh, every half hour | 0.5 | 0.2 | 0.3 |
| **measured directly** | **32.9** | **8.3** | **24.5** |

35 minutes with Xiaomi's firmware and 30 with the changed one. An update of A1 with a measurement needs 142 ± 12 µC, with Xiaomi's firmware 237 ± 11.

It needs 0.8 µA more than the first clock while it sleeps, with both programs. The levels on the lines of the display are not the reason, see [Tried and dropped](#tried-and-dropped).

The remaining current of the clock with LN:

- **Asleep, 3.6 µA:** 2.2 keep the contents of the memory (0.36 per 16 kB, at the lowest voltage the data sheet allows), 1.3 are everything else: chip, crystal, sensor, flash memory and display at rest. Three of the four memory
  blocks hold code that runs every minute, the fourth the data; freeing one would mean rebuilding the whole program for 3 %.
- **Display, 4.4 µA:** 80 of about 250 µC per update start the charge pump, 1.7 µC are needed per frame of the waveform. With fewer frames to white an erased digit leaves a ghost until the next full refresh. Measured with a camera at 25 °C, in
  % of the contrast: 92 frames −0.6, 76 +0.4, 62 +1.4 (not to be seen), 50 +2.6 (faint), 40 +4.2. Therefore 92 frames up to 17 °C, evenly fewer up to 25 °C, 62 above. In a cooler room the display therefore needs up to 0.4 µA more (calculated for 20 °C).
- **Transmissions, 1.5 µA:** about 13 µC for each of the 408 per hour. When a receiver scans actively, the clock answers its requests, 2.2 µC each; passive scanning avoids that.

While a phone is connected the clock needs about 180 µA.

## Displays
Clocks were built with several displays that look the same. The type is in the upper half of the byte at 0x38401 of the flash memory and at the end of the hardware name (characteristic 0x2A27, for example `F2_LN`). Xiaomi's program knows eleven, but draws on five of them:

| Type | Number | Pins and commands | Segments | In the original | Fits |
|---|---|---|---|---|---|
| LN | 1 | its own | its own | 1.5 s per picture | yes |
| A1 | 6 | its own | its own | first build: 1.5 s per picture; second build: looks every 30 ms whether it is ready | yes |
| WF, W2, W3 | 0, 2, 3 | as LN | the same for these three, not as LN | 2.5 s per picture; a full refresh shows the picture inverted first and takes 8.5 s. The three differ only in the voltage tables for the ink: 50 frames for a picture with WF, 102 with W2, 58 with W3 | in the simulation |
| W4, W5, A2, A3, A4, W6 | 4, 5, 7, 8, 9, 10 | – | – | only the names are there, nothing is ever sent to the display. A clock with one of these must have another version of Xiaomi's firmware | no |

Found by running the original with each type in the emulator. What the letters stand for is not known.

Xiaomi's version 1.1.2_0087 from December 2020 had one program for LN and another one for WF. W2, W3 and A1 came with 1.1.2_0097 ("Increase screen compatibility"). The newer clocks with a Telink chip have the display A1: both of Xiaomi's programs for them, 2.0.1_0060 and 2.0.1_0021, contain the name `F3_A1` and the same table of segments.

| | LN | WF, W2, W3 | A1 |
|---|---|---|---|
| P1_0 | select | select | data |
| P1_1 | not used | not used | clock |
| P2_2 | reset | reset | select |
| P2_3 | data | data | not used |
| P2_4 | clock | clock | reset |
| P0_7 | ready | ready | ready |
| driver in the original (first build) | from 0x07FCB144 | from 0x07FCB950 | from 0x07FCC318 |
| full refresh, original | update, refresh, the picture twice again | update, refresh, the picture again | update, refresh, the picture twice again |
| full refresh, changed | refresh with the new picture | update, refresh | refresh with the last picture, the new one |
| pump on per minute, original and changed | 1.9 and 1.4 s | WF: 3.1 and 1.5 s; W2, W3: 3.1 and 2.9 s | 1.9 (first build) or 1.0 (second build) and 0.9 s |

The last line comes from a simulation of two hours with values as in a room. A picture takes 1.2 s there with LN and WF, with A1 0.69 s and a full refresh 1.73 s, as measured on a real one at 26 °C.

- **LN** has the most changes, see [How it works](#how-it-works).
- **The others** keep Xiaomi's drivers, the changed program only calls them once a minute, with fresh values. Transmissions, sensor, time chip and flash memory are the same as with LN. `tests/test_days.py` lets Xiaomi's drivers and the changes run for hours in the emulator, with a model of each display at the pins above, and compares the
  picture of every minute. **WF, W2 and W3 have not run on a real clock yet.**
- **Waiting for WF:** version 1.1.2_0087 waited 2 s after a picture, and 2.5 and 2 s in a full refresh. 1.1.2_0097 waits 2.5 s and twice 4 s with the same waveform, probably because of W2: its 102 frames take about 2.4 s (calculated). [hsw](https://github.com/hsw/LYWSD02-open/blob/main/docs/eink-controller.md) has measured a real WF. It was ready after 1.2 s, in a full refresh after 2.45 and 1.5 s, and says so
  at P0_7 like LN. Now the program switches it off then, at the latest when 1.1.2_0097 would. When P0_7 does not say "busy" right after the start of a picture, the program does not trust it and waits as long as 1.1.2_0087 did, 2 s. Switching off that early has been done on real clocks with LN and A1, but not yet with WF. W2 and W3 keep Xiaomi's waiting times.
- **Waiting for A1:** an update takes 0.7 s, in the cold longer. Xiaomi's second build wakes the chip up every 30 ms to look whether the display is ready. All these looks together need more current than the display. Now the program waits as long as the last time before it looks.
  And at the beginning of each update Xiaomi's firmware waits twice for 10 ms, awake. That is needed when the batteries were just inserted. Later the display says at once that it is ready, and the program goes on.
- **Two gaps in Xiaomi's drivers for A1** are closed. First build: if the display is not ready 1.5 s after a picture, the charge pump runs until the next update; now the program looks again. It also waits for the display without end before a picture, so until the watchdog restarts the clock; now it gives up after about 3 s.
  Second build: a picture that comes while the display is still busy with the last one is lost; now it waits. This happens now and then while a phone is connected.
- **Both builds** have run on the real clock with A1, filmed, with every minute and full refresh right: the second one for hours, the first one, put there with wires, for 14 minutes.
- **The first attempt with a real A1**, with version 13, failed because that clock had Xiaomi's second build, which was not known here yet: `starter.c` found another program than expected and handed over to Xiaomi's firmware, as it should. It did not say why at that time.
- **The full refresh** of these drivers repeats the last picture. A1 gets the new one 2 s later. WF, W2 and W3 would show the old time for a whole minute that way, so they get the new picture first, like in the original.
- **After every wake-up** the program has to set the pins again. The pin that is the reset of A1 is the clock of the others and has to stay low there. A program made only for LN would hold A1 in reset for good, so the type is checked twice: by the page before it writes anything, and by `starter.c` at every start.
- **The remaining six** are refused by the page, and `starter.c` starts Xiaomi's firmware on them.

## Receivers
The packets are the same unencrypted MiBeacon format as before, with the combined object 0x100D that Home Assistant, ESPHome and others know. Every transmission has a new counter, so that receivers do not drop it as a repetition.

How many of the packets a receiver gets does not depend on the interval. A computer that hardly listens got 17 % of them at one every second (another, unchanged clock), 20 % at one every 5 s and 18 % at one every 10 s, and so had a new value in 100, 98 and 73 % of the minutes. Home Assistant shows the clock as unavailable when it has heard nothing
for 195 s through an ESPHome proxy, or for 30 s through an adapter of its own (according to its source code and the default of BlueZ), so after about 19 or 3 missed transmissions in a row. If that happens now and then: `--adv 5` transmits every 5 s.

## Connecting
Whoever wants to connect has to receive two transmissions: one to find the clock, one to connect. With weak reception that can take minutes at one every 10 s. Therefore the clock transmits every 2 s

- in the first minute of every half hour (14:00 and 14:30 on its display),
- for 10 minutes after the batteries were inserted,
- for 10 minutes after a connection.

Connecting works at any other time as well, it only takes longer. Measured with a computer that receives only one in five to six transmissions: at 2 s 5 of 5 connections worked, after 15 to 57 s; at 10 s 1 of 4 within two to three minutes, and a fifth attempt needed almost four. With normal reception both are faster. The frequent transmissions cost about 0.2 µA (calculated).

## Time
The clock reads its time chip twice an hour, so the crystal of that chip alone decides how wrong it gets. It is not adjusted and different in every clock; ±20 ppm (a minute per month) is a normal tolerance. The clock this was developed on is 12 ppm slow = 32 s per month.

- **Correction** (own version only): `patch.py --ppm -12.5` adds up this error and moves the time chip by one second whenever a second is reached. It costs nothing measurable. What remains is the influence of the temperature, 1 to 3 s per month in a living room.
  `python3 rig/rtc.py measure`, an hour or more later once more, prints the ppm of your clock.
- **Summer time:** the clock goes from 01:59 to 03:00 on the last Sunday in March and from 02:59 back to 02:00 on the last Sunday in October (Central European Time; for other rules change `hour_shift()` in `da14585/hooks.c`). It moves the time chip half a minute earlier; whoever reads the time over Bluetooth in these 30 s gets the new one already.
  If the batteries are out during that night, the clock is one hour wrong until somebody sets it.
- **Setting the time:** with the installation page, over Bluetooth at any time as before, or with `python3 rig/rtc.py set` (exact to a few milliseconds). For Home Assistant there is the custom integration [ashald/home-assistant-lywsd02](https://github.com/ashald/home-assistant-lywsd02) (not tested here; according to its code it writes what this clock expects: local time,
  time zone 0). One connection costs as much as about ten minutes of normal operation, including the frequent transmissions after it. Once a month is enough, best in a minute with frequent transmissions:

      triggers:
        - trigger: time
          at: "03:30:15"
      conditions:
        - "{{ now().day == 1 }}"
      actions:
        - action: lywsd02.set_time
          data: { mac: "the clock's address", timeout: 120 }

- **Without a connection** the clock cannot be set: it only transmits and never listens to other devices' broadcasts.
- **The third battery** (12 mm coin cell in its own holder, CR12xx) feeds only the time chip, so that the time survives a change of the two CR2032. Leave it in. An empty one does not disturb the clock, it only forgets the time during a battery change.

## Build your own version
Needed: `arm-none-eabi-gcc`, Python 3 (for the installation page also `pip install bleak`), and a copy of your own clock's flash memory, see [With wires](#with-wires). The changed program contains Xiaomi's code, therefore none is offered here.

    # complete program
    python3 da14585/patch.py backup/stock_flash_1.bin build/clock.bin --summer-time

    # only the changes, on trial at first
    python3 da14585/patch.py backup/stock_flash_1.bin build/small.bin --summer-time --starter

    # the installation page, with the changes for one or both of Xiaomi's builds
    python3 da14585/installer.py backup/stock_flash_1.bin backup/second_clock/stock_flash_1.bin docs/index.html

| Option | |
|---|---|
| `--adv S` | seconds between transmissions, default 10 = the longest possible; 5 costs about 1.3 µA more |
| `--night MIN` | updates the display only every MIN minutes from 01:00 to 06:00; 5 saves about 0.7 µA |
| `--rare-connect` | phones can connect only while the clock transmits every 2 s; saves about 0.2 µA. Receivers are not affected: tested, the packets arrive as before |
| `--ppm X` | error of the time chip, see [Time](#time) |
| `--summer-time` | see [Time](#time) |
| `--short-waveform` | faster display updates like Xiaomi's firmware with a phone connected (weaker contrast possible) |

## Installation page and trial
`docs/index.html` is a single file that loads nothing from elsewhere. It uses Web Bluetooth: Chrome or Edge on Android, Windows, macOS, ChromeOS; Linux needs `chrome://flags/#enable-experimental-web-platform-features`. On a computer it also works when you save the file and open it from the disk.

- **Which clocks:** the page looks at the name, the update service, the firmware version and the display type before it writes anything. In December 2026 Xiaomi's server offered 1.1.2_0097 (the build from April 2021) in the region China, 1.1.2_0087 in Singapore and Taiwan, and nothing in the other regions. It fits all types that this firmware can draw on, see [Displays](#displays).
- **Without Xiaomi's code:** the page contains only the changes and a small program that applies them (`patch.py --starter`, `da14585/starter.c`), about 8 kB for both builds. That goes into the free slot instead of a complete program. At every start it reads Xiaomi's program from the other slot into RAM, checks it, changes it there and starts it like the boot loader does.
  The transfer takes about 10 seconds; a start takes as long as with a complete program (measured: 1.2 s until the firmware runs).
- **On trial:** the first start leaves a note in the flash memory. The installation stays only when a phone has set the time after that, as the page does when somebody has confirmed that the clock works. If the clock starts again without it because its batteries were out, the program makes itself invalid and Xiaomi's firmware starts.
  The same happens when display or program are not as expected. If the flash memory cannot be written, it starts Xiaomi's firmware from RAM.
- **When the program stops on trial**, because it hangs, fails or is restarted in another way, it starts once more in a careful variant. That sets the pins after every wake-up as slowly as Xiaomi's firmware (2 ms longer) and never sends the flash memory to sleep. It needs about 3.5 µA more (calculated): about 2 years with a set of batteries.
  If a phone confirms this variant, the clock keeps it. If it stops as well, Xiaomi's firmware starts. When a confirmed program hangs or fails some day, the clock runs in the careful variant until its next start.
- **The reason** stands in the manufacturer name in place of `changed`, until the next start: a letter and two numbers of 21 bits, 6 bits in each character. The page and `update.py` translate it. The place of a crash comes from a note in the RAM. It survives the restart: the chip's ROM and the boot loader do not write there (`tests/test_update.py` runs both).

  | | what happened | numbers |
  |---|---|---|
  | `C` | the program hung (watchdog) or failed | address, called from, and when: the clock's seconds modulo 256 |
  | `S` | it was restarted without going through the two | the last second that it counted |
  | `P` | the power was gone | |
  | `F` | the other slot has another program, for example a build that is not known here | its size, and the lower 21 bits of its CRC-32 |
  | `D` | unknown display | type |
  | `W` | the flash memory cannot be written | |
- **Disturbed readings**, for example with weak batteries: the program repeats them, and writes only when it is certain which slot it is in. The tests falsify each of its short readings, one after the other, and start twice each time: Xiaomi's firmware is never touched, and a confirmed installation stays.
- **Which firmware is running:** the manufacturer name (characteristic 0x2A29) is `LL0017 changed` or `LL0017 careful`, with `Lt` on trial. It is `miaomiaoce.com` with Xiaomi's firmware, or `Lx0017` with a reason when that has just taken over.
- **Done with two real clocks** (displays LN and A1, first and second build; up to version 16, version 17 changes only WF), in Chromium on Linux: installed (16 to 57 s from the click to the question whether the display is right, one to two minutes until everything is done), confirmed, power off during the trial, whole flash memory compared. With LN also back to Xiaomi's firmware and both versions (with and without summer time).
  With A1 a program that hangs on purpose: the watchdog restarted the clock, it hung again in the careful variant, and 45 s after the installation the clock was back with Xiaomi's firmware, with the right place in the log.

## Wireless update
Xiaomi's firmware contains a complete update service (Dialog SUOTA). `da14585/update.py` uses it from a computer with Bluetooth and `pip install bleak`:

    # lists the clocks in reach with their addresses
    python3 da14585/update.py

    # install in the free slot
    python3 da14585/update.py write build/clock.bin ADDRESS

    # back to Xiaomi's firmware
    python3 da14585/update.py remove ADDRESS

It connects quickly when the batteries have just been out for 10 seconds. Otherwise it keeps trying for up to 45 minutes; the best chance is the first minute of every half hour. A complete program takes about 2 minutes (4 if only small packets are possible) and as much energy as 2 hours of normal operation. The highest current is 9 mA, less than when the batteries are inserted
(11 to 12 mA): batteries that can start the clock are good enough for an update. Time, settings and history stay.

- **When it breaks off:** the clock runs from its memory and simply goes on; the program connects again and starts over. If the clock restarts before the update is complete, Xiaomi's firmware starts, and the update works from there as well. Done with a real clock: update, back to Xiaomi's firmware, connection cut at 40 %, restart, update from Xiaomi's
  firmware; the whole flash memory was read and compared four times in between and at the end. In the emulator, with the original machine code of receiver and boot loader: power failure after each kind of change to the flash memory, wrong bits, small packets.
- **What still needs the wires:** a complete program with a mistake that stops Bluetooth. The boot loader recognizes damaged programs, not bad ones. So run the tests after every change, and use `--starter` for a safety net: such a version stays only if the time is set over Bluetooth after the first start.
- **No protection:** the update service asks for no password, with Xiaomi's firmware as well as with this one, and neither does the time. Whoever is within reach of Bluetooth could change both.

## With wires
For the copy of the flash memory, for measurements and for emergencies. Parts: a Raspberry Pi Pico with [debugprobe](https://github.com/raspberrypi/debugprobe) (`debugprobe_on_pico.uf2`) and a Nordic Power Profiler Kit II. The PPK2 is the only power supply: both CR2032 out, no 3.3 V or 5 V wire from the Pico.

| | |
|---|---|
| PPK2 VOUT, GND | battery holder of a CR2032, + (clip) and − (centre contact) |
| Pico GP3 (SWDIO), GP2 (SWCLK) | the two copper pads marked P2 on the back, upper and lower one |
| Pico GND | − of the battery holder |

`pip install numpy pyserial git+https://github.com/IRNAS/ppk2-api-python` (the release 0.9.2 on PyPI is too old) and libusb, then

    # read-only copy of flash and OTP; contains the keys and the address of your clock, keep it to yourself
    python3 rig/backup.py backup

    # install in slot 2, verified
    python3 rig/install.py write build/clock.bin

    # back to Xiaomi's firmware
    python3 rig/install.py remove

    # power, wait 5 min, record, analyse
    python3 rig/rig.py measure 1800 captures/NAME.ppk2

    # error of the time chip; "set" sets it
    python3 rig/rtc.py measure

- The PPK2 loses whole blocks of samples on some USB ports (only 31 of 100 kS/s arrived on the computer used here). Averages are right, but short recordings scatter: 10 minutes are good to about 1 µA. The samples also arrive 1.33 s late, which matters when the supply is switched during a recording.
- Asleep the clock lives on its capacitors for 2 to 3 seconds. `rig.restart()` takes care of that before SWD access.
- As long as the debug port of the chip is switched on, Xiaomi's program does not sleep deeply and stops the watchdog. For measurements and for tests with a hanging program interrupt the power after using SWD.
- When the time chip is interrupted in the middle of a transfer, it holds the data line, and the clock then needs two or three starts (about 8 s, by itself). `rig/rtc.py` therefore ends its transfers properly.
- OpenOCD does not work on this wiring, see the comment in `rig/swd.py`.

## Tests
    # simulated days: clock, sensor, display, phone
    gcc -O2 -Itests -DSUMMER_TIME=1 -o /tmp/th tests/test_hooks.c
    /tmp/th

    # original against patched machine code
    python3 tests/test_emulated.py build/clock.bin --summer-time

    # all displays for simulated hours: is every picture right, every minute?
    python3 tests/test_days.py build/clock.bin

    # do the addresses fit both of Xiaomi's builds? Needs a copy of both
    python3 tests/test_builds.py

    # update.py and starter.c with the original receiver and boot loader
    python3 tests/test_update.py --summer-time

    # installation page in Chromium, with the same emulated clock, in two time zones
    python3 tests/test_installer.py

    # the rig without hardware
    python3 tests/test_rig.py

The five in the middle need `pip install unicorn xiaomi-ble bleak` and copies of a clock's memories in `backup/`: `stock_flash_1.bin`, `stock_ram_running.bin` and `boot_rom.bin`. A clock with Xiaomi's second build goes into `backup/second_clock/`. The tests take that one when the image was made for it, or with `--second-clock`. They have to know the options of the program they test: here `--summer-time`. Other random numbers for the first one: `-DSEED=4`. For other options add `-DRTC_PPM_X10=-125` (`--ppm -12.5`), `-DNIGHT_STEP_MIN=5`, `-DRARE_CONNECT=1`, `-DADV_SLOTS=8000` (5 s) or `-DWHITE_FRAMES=40 -DWHITE_WARM=40 -DBLACK_FRAMES=40` to the first command,
`--ppm -12.5`, `--rare-connect`, `--adv 8000` or `--short-waveform` to the second. `test_days.py` needs no options, but does not fit images with `--night`.

## Good to know
- **Battery percentage:** a diode at the batteries takes 0.22 V, and the scale of Xiaomi's firmware is steep (at the chip 3.00 V = 99 %, 2.80 V = 32 %, 2.75 V = 25 %, 2.57 V = low-battery symbol). So 27 % means 3.0 V at the batteries, which is normal for most of their life.
- **Changing the batteries:** leave them out for about 10 seconds. After an interruption of one to three seconds the chip sometimes locks up (display stands still, no transmissions, 100 to 140 µA) until the batteries are taken out once more: seen 3 times in about 120 short interruptions with this firmware and 1 time in 44 with Xiaomi's. Renesas describes it for all
  DA1458x chips ("locked state caused by a bouncing supply voltage", no software workaround, in "DA1458x hardware known limitations").
- **The chip of the display LN** compares every new picture with the last one and drives only what differs. It has two weak spots, with Xiaomi's firmware as well:
  - It gets stuck when its supply is weak. Xiaomi's untouched firmware at 2.3 V: one more update, then the time stood still for the rest of the four minutes and also for the two minutes after the voltage was back at 3 V. Only the next full refresh resets this chip.
  - It can forget the last picture in a gap of the supply that the clock sleeps through (seen once). Then it believes that everything is black, and nothing turns black until the next full refresh: old digits disappear, new ones do not show up.

  The changed firmware therefore resets this chip before every update and tells it the picture that it shows. All updates were right at 2.3, 2.2 and 2.1 V; at 2.0 V one of four stopped halfway and left pale segments until the next full refresh; at 1.9 V the clock restarts.
- **The display A1** does not get stuck: three minutes each at 2.4, 2.3, 2.2, 2.1 and 2.0 V, and every picture was right, with Xiaomi's firmware and with the changed one.
- **After a dip of the supply** to about 1.5 to 1.6 V the temperature sensor is awake and takes 45 µA more, until the next measurement puts it to sleep again, a minute at most.
- **Settings** (°C or °F, time zone): at every start Xiaomi's program reads them, erases them and writes them back, and the changed firmware still does. When the supply is bad at that moment they can get lost. Seen once, in tests with starts at 1.5 to 1.6 V: afterwards they were °C and time zone 0. Then set them again. History and pairing are not written at the start.
- **More than 10 days without batteries:** when Xiaomi's firmware starts and its last hourly record is more than 10 days old, it erases the history, its settings and the pairing with the Xiaomi app, and shows Chinese time until the time is set over Bluetooth. The changed firmware does not do that. After going back to Xiaomi's firmware the original does it again,
  also when the time chip was set to a date that far ahead for a test. So never start it with a date in the future.

## Tried and dropped
- Other levels on the lines of the display A1 while the clock sleeps: eight combinations, all 4.45 µA as before. A pull-down on its ready line costs 89 µA. Holding it in reset costs 49 µA, and the next picture comes out wrong.
- Never listening for connections: the time could no longer be set. `--rare-connect` is the compromise.
- Shorter packets without the address: saves 1 %, but ESPHome and others expect it.
- Shorter pauses between the three radio channels: writing the radio register stops the transmissions.
- Seven other ways of switching the display off, so that its pump would not have to start from zero: the charge is gone within 2.5 s in any case.
- Slower frame rate of the display: costs more, the pump runs longer.
- Fewer frames to black: 24 instead of 30 look the same at 25 °C, but save only 0.1 µA.
- Transmitting every 10 s all the time: saves another 0.2 µA, but connecting took minutes or failed when reception was weak.
- Display deep sleep, other regulator settings, sleeping during the sensor's 15 ms, waking up later before a transmission: nothing or below 1 %.
