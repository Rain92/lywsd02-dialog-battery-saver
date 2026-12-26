# LYWSD02 battery saver

**Batteries that last about three times as long, for the older version of Xiaomi's e-ink clock LYWSD02: the one with the Dialog chip.**

You install it from your browser, over Bluetooth, in about two minutes. No wires, no opening the clock, no account. Xiaomi's software stays in the clock, and you can go back to it at any time.

### ➜ [Open the installation page](https://rain92.github.io/lywsd02-dialog-battery-saver/)

<a href="https://rain92.github.io/lywsd02-dialog-battery-saver/"><img src="docs/img/page.png" alt="The installation page: connect the clock, install, look at the clock, confirm" width="820"></a>

> [!IMPORTANT]
> **Only for the older clock with the Dialog DA14585 chip.** The newer LYWSD02MMC with a Telink chip looks the same, but is another device inside. The installation page checks which one you have and changes nothing if it does not fit.

## Does it fit your clock?

The label does not help: the clock this was made for says LYWSD02MMC and still has the Dialog chip. Look at the name in the Bluetooth list instead. The installation page shows it as soon as you press "Connect".

| | ✅ Older version, fits | ❌ Newer version, does not fit |
|---|---|---|
| Name in the Bluetooth list | `LYWSD02` | `LYWSD02MMC` |
| Xiaomi's software | `1.1.2_0097` | `2.0.1_…` |
| Chip | Dialog DA14585 | Telink TLSR825x |
| On sale | from 2019 | from 2022 |

Xiaomi has built in several displays that look the same. The software fits all types that Xiaomi's software 1.1.2_0097 can draw on: **LN**, **A1**, **WF**, **W2** and **W3**. The installation page tells you which one your clock has. LN and A1 run on real clocks and were measured there. **WF, W2 and W3 have only worked in a simulation so far.**

For the newer version there is [software by pvvx](https://pvvx.github.io/LYWSD02MMC/). More about the versions: [lywsd02-atlas](https://github.com/paznip/lywsd02-atlas), [pvvx about the older one](https://pvvx.github.io/LYWSD02/).

## What was changed, and what each change saves

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/savings-dark.svg">
  <img src="docs/img/savings.svg" alt="Chart of the average current in microamps. Xiaomi's software: 33.3. fewer transmissions: minus 12, one job per minute: minus 6.1, flash memory sleeps: minus 2.9, shorter display updates: minus 2.1, full refresh only once: minus 0.3. This software: 9.8." width="820">
</picture>

| | Change | Xiaomi's software | This software | Saves | |
|--:|---|---|---|--:|--:|
| 1 | **Fewer transmissions** | every second | every 10 seconds | **12&nbsp;µA** | 36&nbsp;% |
| 2 | **One job per minute** | wakes up every second, reads the sensor every 6 seconds | does everything once a minute | **6.1&nbsp;µA** | 18&nbsp;% |
| 3 | **The flash memory sleeps** | always in standby | asleep, awake for a moment every hour | **2.9&nbsp;µA** | 9&nbsp;% |
| 4 | **Shorter display updates** | fixed waiting time | off as soon as the picture is ready | **2.1&nbsp;µA** | 6&nbsp;% |
| 5 | **Full refresh only once** | 9 seconds every half hour | 3 seconds every half hour | **0.3&nbsp;µA** | 1&nbsp;% |
| | **Together** | **33.3&nbsp;µA** | **9.8&nbsp;µA** | **23.5&nbsp;µA** | **71&nbsp;%** |

Measured with a Nordic Power Profiler Kit II on one clock with the display LN, at 3 V and 25 °C: both programs, and test versions with single changes. The percentages refer to Xiaomi's software. The first two savings are good to about ±0.5 µA, the others to ±0.2, and all are rounded. [How it was measured](TECHNICAL.md#where-the-current-goes)

**What does that mean in months?** The clock this was made for ran for about 10 months on two CR2032. With 9.8 instead of 33.3 µA that becomes about 34 months. That is calculated, nobody has tried it for that long yet.

**With the display A1**, on a second clock: 32.9&nbsp;µA with Xiaomi's software and **8.3&nbsp;µA** with this one. That is about a quarter, or 39 months calculated in the same way.

**With the other displays** the first three changes are the same. The display itself goes on with Xiaomi's code for its type. With A1 the program no longer keeps asking whether the display is ready, two unnecessary waits are gone, and a full refresh takes two pictures instead of four. WF is switched off as soon as it says that it is ready: after about 1.2 seconds, as [hsw has measured on a real one](https://github.com/hsw/LYWSD02-open/blob/main/docs/eink-controller.md), instead of 2.5. With W2 and W3 change 4 is missing, because nobody has measured these two. With all three a full refresh takes three pictures instead of four. How much current they need is not known.

### The changes in detail

1. **Fewer transmissions.** Xiaomi's software transmits every second, one value at a time: temperature, humidity, battery. Now temperature and humidity go out together every 10 seconds, with the battery level in between. The format is the same, so Home Assistant, ESPHome and others read the clock as before. To keep connecting easy, the clock transmits every 2 seconds at the full and half hour for a minute, and for 10 minutes after the batteries were inserted or a phone was connected.
2. **One job per minute.** The display shows a new time once a minute, but the program woke up every second to look at the clock, and measured ten times per minute what the display shows once. Now it sleeps through, then measures, transmits and updates the display in one go. A bit more than half of this saving comes from the sensor. While a phone is connected everything runs at the old pace.
3. **The flash memory sleeps.** This chip holds the program and the hourly history. It is needed for a moment once an hour, but was always ready. Now it is sent to sleep after every use.
4. **Shorter display updates.** An e-ink display needs power only while the picture changes, for a small pump that makes the high voltage. The new software asks the display whether it is done instead of waiting for a fixed time. It leaves out the part of the process that the new digits do not need, for example when nothing has to turn white. And above 17 °C it is quicker, because the ink moves faster when it is warm.
5. **Full refresh only once.** Every half hour the display flickers once to get rid of ghosts of old digits. Xiaomi's software changes the time first, then refreshes, then draws the same picture again. Once is enough.

To make room for the new code, the messages for Xiaomi's developers were removed (no saving that could be measured).

### What else is better

- **Weak batteries** (display LN): Xiaomi's software lets the display stand still when the batteries are down to 2.3 V. The new one works down to 2.1 V, so the clock can use more of what is in them. This is not part of the calculation above. (A1 does not have this weakness: at 2.0 V it worked with both.)
- **Summer time** changes by itself, in time zones that change like Central European Time.
- **History:** after more than 10 days without batteries, Xiaomi's software erases the history, the settings and the pairing with the app. The new one keeps them.

### Switched off, for people who build their own version

| Option | Saves |
|---|--:|
| Between 1 and 6 o'clock the display changes only every 5 minutes | 0.7&nbsp;µA |
| Phones can connect only at the full and half hour | 0.2&nbsp;µA |
| Transmitting every 5 seconds instead of every 10, for weak reception | costs&nbsp;1.3&nbsp;µA |

## Installing

You need an **Android phone or a computer** with Bluetooth, and **Chrome or Edge**. iPhones and iPads do not work, because Apple's browsers cannot use Bluetooth. On Linux, Web Bluetooth has to be switched on first, the page tells you how.

1. Put the clock next to your phone or computer and open the [installation page](https://rain92.github.io/lywsd02-dialog-battery-saver/).
2. Press **Connect** and choose `LYWSD02`.
3. Press **Install** and wait until the clock restarts.
4. Look at the clock. Does it show the time properly? Press **Yes, keep it**. The page also sets the time.

Everything happens between your browser and the clock, the page sends nothing to anybody.

**If something goes wrong:** the new software is only on trial until you have confirmed that the clock works. If you do not, take the batteries out for 10 seconds, and Xiaomi's software is back. If the new software stops during the trial, the clock tries it once more in a careful variant and then goes back by itself. The page tells you what happened, with a log that you can send. Later you can go back with the button "Back to Xiaomi's software" on the same page.

**Changing the batteries:** leave them out for about 10 seconds. If the display stands still afterwards, take them out once more. That can happen with Xiaomi's software as well: it is a weakness of the chip.

## How well is it tested?

So far it runs on **two clocks** (displays LN and A1), installed from **one computer** (Linux). There it was installed, confirmed, removed, interrupted and made to hang on purpose, and the clock's whole memory was compared afterwards. Simulated clocks have run for many days, and the changes were tested against Xiaomi's original code in an emulator.

The two real clocks had versions up to 16. Version 17 changes only the waiting time of the display WF. With the other displays it behaves like version 16 in the emulator, wake-up for wake-up. It has not run on a real clock yet.

Xiaomi has built version 1.1.2_0097 more than once. The two builds that are known, from April and September 2021, both work, with A1 on a real clock. On an unknown one the new software does not start: the clock goes back to Xiaomi's software by itself, and the page says why.

**Not tried yet:** the displays WF, W2 and W3 on a real clock, LN with the build from September, Android, Windows, macOS, and Xiaomi's app after the installation. If you try one of them, please [write how it went](https://github.com/Rain92/lywsd02-dialog-battery-saver/issues), also when everything worked. You use it at your own risk.

## For the curious

- [**TECHNICAL.md**](TECHNICAL.md): how it works inside, where the remaining current goes, building your own version, measuring, what was tried and dropped.
- `da14585/` the changes (C) and the programs that build and install them, `docs/` the installation page, `rig/` measuring and emergency access with wires, `tests/` the tests.
- There is no Xiaomi code in this repository. The installation page sends only the changes; the clock applies them to the copy of Xiaomi's software that it already has.

## License

[MIT](LICENSE): use, change and share it as you like. That covers what is in this repository, not Xiaomi's software.

This is a private project and has nothing to do with Xiaomi.
