# Elan TrackPoint "stick then drift" on hokum

Status: open.  Last updated 2026-12-22.

Best lead: the stick runs firmware 0x11.  Lenovo's last release, 0x12, lists
one fix: "Fixed long drift issue of ELAN TrackPoint".  It has not been
installed.  See [Firmware update](#firmware-update-011-to-012).

## Symptom

While steady pressure is applied to the TrackPoint the cursor slows to a
stop ("sticks").  When the stick is released the cursor drifts in the
opposite direction for a few seconds, then stops once the stick has been left
alone.  The stick behaves as if its firmware is recalibrating its zero point
while it is in use.

The goal is to turn off this automatic calibration and calibrate by hand,
when the stick is not being touched.

## Hardware and driver path

| Item | Value |
|---|---|
| Host | hokum, Linux 6.12.118 (Debian 13) |
| Device | "TPPS/2 Elan TrackPoint", `psmouse` protocol `TPPS/2` |
| Secondary ID (`E1`) | `03 11`: variant 3 (Elan), firmware 0x11 |
| Port | `serio2`, type 0x05 (`SERIO_PS_PSTHRU`) |
| Path | `.../i2c-0/0-002c/rmi4-00/rmi4-00.fn03/serio2` |

The port number is not stable.  Later on 2026-12-22 the RMI4 device had been
re-created and the stick was at `rmi4-02.fn03/serio4`.  `tpctl` finds the port
by itself, but the `rebind` and `reconnect` one-liners name `serio2`.

The stick is not on the i8042 AUX port.  It sits behind the Synaptics
touchpad, which talks RMI4 over SMBus (`serio1`, protocol `SynSMBus`).  RMI4
function F03 provides a PS/2 pass-through port for the stick.

## What the kernel allows

`drivers/input/mouse/trackpoint.c` exposes 14 sysfs tunables for the IBM
variant.  For every other variant (Elan, ALPS, NXP, Synaptics) it shows only
`sensitivity` and `press_to_select`.  So on this stick the earlier fixit fixes
could do very little:

- `trackpoint-drift` sets `sensitivity=128`, which was already the default.
  Its `drift_time=1` is skipped as unsupported.  This changed nothing.
- `trackpoint-sensitivity` raises `sensitivity`, which can only magnify drift.

The IBM protocol defines a drift-correction on/off flag (RAM 0x23, bit 0x80,
toggled with `E2 47 23 80`) and a recalibrate command (`E2 51`).  The kernel
defines both constants but never sends either command.

`serio_raw` can not be used to send them: it binds only to `SERIO_8042` and
`SERIO_8042_XL` ports, not to pass-through ports.

## Tooling: `extras/tpcmd/`

- `tpcmd.c` is a small out-of-tree serio driver.  It is bound by hand to the
  stick's port in place of `psmouse`, sends `F5` (disable) on connect, and
  offers `/sys/bus/serio/devices/serio2/tpcmd/command`.  Write the hex bytes
  of a command (with `rN` for N response bytes) to that file, then read the
  result back.  It uses only exported `libps2` calls, so it does not depend on
  `psmouse` internals.  It builds against the installed headers.  Secure Boot
  is off and lockdown is `none`.
- `tpctl` loads the module, saves `sensitivity`, moves the port to `tpcmd`,
  runs the commands, then rebinds `psmouse` and restores `sensitivity`.
  Subcommands: `status`, `off`, `on`, `recal`, `raw`, `flags`, `probe`,
  `scan`, `watch`.  Each run unbinds and rebinds `psmouse`, which creates a new
  input device (input103, input104, ...) and leaves the pointer dead for about
  a second.
- `tpctl ident` sends Elan's own read-only queries and compares the answers with
  what the 0x12 firmware image expects.
- `tpctl` works only while the touchpad is on SMBus.  On PS/2 the kernel's
  touchpad driver assumes `psmouse` owns the stick's port, so `tpctl` refuses.

`extras/epstps2iap/` is a patched copy of Elan's firmware tool, with a wrapper
`tpfw` that checks the stick or updates its firmware.  See its `README.md`.

## Findings

### Commands the Elan accepts

`tpctl probe` sent the following.  An error of -71 (`EPROTO`) means the
device rejected the command.

| Command | Result |
|---|---|
| `E1` (secondary ID) | `03 11` |
| `E2 80 4A` (read sensitivity) | `80` |
| `E2 80 2C`, `E2 2C` (press-to-select flags) | `20` |
| `E2 4A`, `E2 5F`, `E2 80 5F` (drift_time) | rejected |
| `E2 23`, `E2 80 23` (drift-correction flags) | rejected |
| `E2 2D`, `E2 80 2D`, `E2 21`, `E2 25` (POST results), `E2 80 80` | rejected |
| `E2 51` (recalibrate) | accepted (ACK, no data) |

`tpctl scan` read every RAM address with `E2 80 LOC`.  These answered:

```
28=20 2c=20
30=00 31=76 32=3f 33=59  34=00 35=82 36=3e 37=f7  38=00 39=0c 3a=3e 3b=2c
3c..3f=00 41=e7 42=00 43=00 4a=80 51..54=00 58=ff 5a=ff 5e=06 7f=00
82=01 83=00 84=00 85=7d 86=0d
```

The 0x30–0x3B block looks like three 4-byte X/Y/Z records whose last two bytes
are near mid-scale (0x3f59, 0x3ef7, 0x3e2c).  These could be sensor
baselines.  However, `tpctl watch` polled 0x28, 0x2C, 0x30–0x3B, 0x41 and 0x5E
for 30 s, with the stick both disabled and re-enabled between reads, through
a hands-off period, a steady 10 s push and a release.  No value changed.
Either the block is static configuration or calibration data, or the live
calibration state is kept somewhere these reads do not reach.

The IBM drift-correction flag (0x23) can not be read or toggled.  No software
switch for auto-calibration has been found.

### Toggle experiments

`E2 47 28 20` and `E2 47 2C 20` (bit 0x20 of each readable flag byte, which
has no IBM meaning) were each sent twice, so each bit should have been
restored.  After the first 0x28 toggle the cursor seemed faster, but a
stick-then-drift could still be produced.  After the second it could not.
The 0x2C toggles were followed by no stick-then-drift either way.  It is not
clear whether the toggles caused these changes or just coincided with them.

### Two modes

The stick has two clearly different behaviours:

- **Slow:** a stick-then-drift is easy to produce.  Pushing against a screen
  edge with steady pressure holds the cursor still, and releasing causes the
  reverse drift.
- **Fast:** a stick-then-drift can not be produced.  Pushing against a screen
  edge, the cursor keeps creeping along the edge however hard you try to hold
  it still.  It also feels more twitchy.

Fast mode was seen after the `tpctl` experiments.  The stick returned to slow
mode later, while it was mostly not being touched.  Since then nothing has
restored fast mode: not any `tpctl` run, not `drvctl` `reconnect`, and not a
full `psmouse` rebind.

These are not host-side pointer settings.  There is no X or libinput
configuration for the stick, and libinput Accel Speed is at its default of
0.0, so a new input device loses nothing.

**Possible confusion:** `sensitivity` was changed during these experiments.  Two
fixit udev rules set it: `trackpoint-drift` to 128 (installed 15:33 on
2026-12-22) and `trackpoint-sensitivity` to 255 (18:45).  The second runs later
and wins, so the stick has been at 255 since.  That alone makes it faster and
magnifies drift.  Note the value (`cat /sys/bus/serio/devices/*/sensitivity`)
whenever the modes are compared.

## Interpretation (hypothesis)

The slow/fast difference matches the firmware's adaptive zero (drift
correction) being active or inactive:

- **Slow = auto-zero active.**  A steady force is mistaken for rest and pulled
  into the zero point, so the output fades: the stick.  On release, the zero
  is offset by the absorbed force and reads as a push the other way: the
  reverse drift.  That lasts until a hands-off period re-zeroes it.  A dead
  band around zero would also explain the slower feel.
- **Fast = auto-zero inactive or much weaker.**  Nothing absorbs a steady push.
  The off-axis part of the push, plus any zero error, passes straight through
  as the creep along the edge.  With no dead band, small forces show up too,
  which feels faster and twitchier.

So fast mode would be the "calibration off" behaviour wanted.  If it can be
entered on demand, manual `E2 51` recalibration and a lower pointer speed
might make it usable.

Observations so far:

- **Not set by reinitialisation.**  Leaving fast mode happened without user
  action, and `psmouse` rebind and reconnect (which send `F6`, rate,
  resolution, scaling and `F4`, and write `sensitivity`) do not bring fast mode
  back.  So the mode is not simply the state left by the driver's init
  sequence.
- **Possibly linked to the 0x28 toggle.**  Fast mode first appeared in the
  `E2 47 28 20` experiments, so a link to bit 0x20 of 0x28 is possible but
  unproven.
- **May not be a host-commanded state.**  It may be internal firmware state,
  for example an adaptive phase or a thermal or mechanical condition, that no
  host command reaches.

## Firmware update: 0x11 to 0x12

### What Lenovo released

The "TrackPoint Firmware Update Utility" supports this machine (type 20QV, in
the list as "X1 Extreme 2nd").  The packages were unpacked, not run, and the
version was read from each image the way Lenovo's updater reads it.

| Package | Issued | Elan firmware |
|---|---|---|
| `n20g903w` to `n20g906w` | 2019-10 to 2020-02 | 0x11 (this stick) |
| `n20g907w` | 2020-07-20 | **0x12** |

- Release notes: <https://download.lenovo.com/pccbbs/mobiles/n20g907w.txt>.
  The only problem fix listed for `n20g907w` is "Fixed long drift issue of
  ELAN TrackPoint".  0x11 was itself released with a fix of the same name.
- The updater takes the version from the second byte of `E1`, so `03 11` above
  does mean firmware 0x11.
- About 18% of the image differs between 0x11 and 0x12.  The parameter table is
  the same apart from the version, so the change is in the code.
- No later package was found: `n20g908w` to `n20g912w` are not on the server.

It is not proven that 0x12 cures this symptom: Lenovo does not describe the
bug further.  One T14-class owner (<https://github.com/twelho/trackpoint>)
reports that the update "didn't really change anything", but the complaint
there was stutter.

### Images

There is one image per sensor "rank" (A, B, C), 24 KiB each.  The files in
`bin/` of <https://github.com/twelho/trackpoint> are byte-identical to those in
`n20g907w.exe`, so Windows is not needed to get them.

```
2218018b8f6c1c8300d3bcb7e887b9763a66f35f794cbc66a86533d255d17951  PSTBIN_RANKA_.bin
a1d59a33ff3048499eb221f0122d478cf9f5fda7393cfd8d840420630573aea9  PSTBIN_RANKB_.bin
aba7fafdc58dabeecc730526e2c861dae5bbd3a5e1edcecbf21dffbaf957388a  PSTBIN_RANKC_.bin
```

All three expect module ID 0x07, IAP (bootloader) version 0x07 and IC body 2.

### Elan's vendor queries

These are read-only and were not covered by the `E2 80` scans.  `tpctl ident`
sends them.  Each ends with `E9`, which returns 3 bytes.

| Query | Meaning of the response |
|---|---|
| `E6 E6 E6 E9` | `3c 03 01` (or `3c 03 00`) identifies an Elan stick |
| `E6 E8 00 E8 00 E8 00 E8 01 E9` | byte 3: firmware version |
| `E6 E8 00 E8 00 E8 00 E8 03 E9` | byte 2: module ID |
| `E6 E8 00 E8 00 E8 01 E8 02 E9` | byte 1: rank (high nibble: 1=A, 2=B, 3=C) and IC body (low nibble); byte 3: IAP version |

Result for this stick (2026-12-22, the same in two runs): **the 0x12 image
matches, and the stick is rank B**, so its image is `PSTBIN_RANKB_.bin`.

```
id=[3c 03 01] e1=[03 11] fw=[00 00 11] module=[01 07 00] iap=[22 01 07]
```

### Can `epstps2iap` flash it from Linux?

<https://github.com/jinglewu/epstps2iap> (commit 81bf1c3) is Elan's Linux
flasher.  Its code was compared with a disassembly of Lenovo's updater.
**As shipped it can not reach this stick, but it needs only small changes.**

What matches Lenovo's updater: entering the bootloader (`EA EA EA`, password
`1EA5`), 64-byte pages for IC body 2, page checksums with up to two retries,
the status bits, and the final checksum.  It writes only from byte 0xB00 up and
leaves the bootloader area below that alone.

What is missing:

1. **It talks to the touchpad, not the stick.**  `-C` binds `serio_raw` to the
   i8042 AUX port (`serio1`), which is the Synaptics touchpad.  Lenovo's updater
   first puts the touchpad in transparent mode with
   `E8 03 E8 02 E8 00 E8 01 F3 14` and leaves it with `E7 E7 E6` and then a
   plain `FF`.  The flasher does neither.
2. **Its reset is wrong for this path.**  In transparent mode behind a
   Synaptics touchpad, Lenovo's updater resets the stick with `E7 FF`.  The
   flasher sends a bare `FF`, which ends transparent mode (see below).
3. **It skips Lenovo's safety checks.**  It never compares the module ID or IAP
   version with the image, and checks only the size of the image file.
4. **It may not recover a half-written stick.**  It requires the `3c 03 01`
   answer before anything else.  Whether the bootloader gives that answer is
   not known.

Lenovo's updater refuses to run with touchpad firmware 2696789 or 2695319.
This touchpad has 2956703, so that is not an obstacle.

The flasher was run with the real rank A image against a simulated touchpad
and stick.  The simulation is built from the same two programs, so it tests
the flasher's logic, not the hardware.

| Case | Result |
|---|---|
| As shipped, `-g` or `-u` | stops with error -20, nothing written |
| Transparent mode added, bare `FF` ends it | stops with error -42, nothing written |
| Transparent mode added, bare `FF` does not end it | all 340 pages written, image identical |
| Transparent mode and `E7 FF` added | all 340 pages written, image identical |
| Same, one page rejected once | retried, image identical |
| Same, one page always rejected | stops part way; a second run fails with -20 if the bootloader does not answer the ID query |

The two changes used in the last three cases, both in `main.c`:

```c
/* initilize(), before disable_pst(): enter transparent mode */
unsigned char tm[10] = {0xE8,0x03,0xE8,0x02,0xE8,0x00,0xE8,0x01,0xF3,0x14};
if (ps2_rawctrl_command_only(tm, (int)sizeof(tm)) < 0)
    return -1;

/* reset_pst(): was { 0xFF } */
unsigned char Commands[2] = { 0xE7, 0xFF };
```

`extras/epstps2iap/` has both changes, and those listed under "What `tpfw
--flash` does" below.

No kernel module should be needed.  `psmouse.synaptics_intertouch=0` (writable
at run time) keeps the touchpad on PS/2, and the stock `serio_raw` can bind to
`serio1`.  Avoid `-C`, which also makes `drvctl` world-writable.

**Seen on this machine (2026-12-22): the stick answers through the touchpad.**
In transparent mode `tpfw` read ID `3c 03 01`, firmware 11 and module ID 7.  The
run still ended in FAIL because of bugs in the script, since fixed.  It showed:

- `E7 E7 E6` alone does not end transparent mode; the plain `FF` after it is
  needed.
- A plain `FF` byte ends transparent mode even as a parameter.  Restoring
  `sensitivity` 255 (`E2 81 4A FF`) failed with "Protocol error", and after that
  the touchpad answered, not the stick.  Flash data is sent as bytes 00 to 0F,
  so it can not cause this.

The next run ended in **PASS**: ID, firmware 11 and module 7 again, and the
stick came back with firmware 11 after a reset with `E7 FF`.  Everything up to
the bootloader is now proven on this machine.  The bootloader itself is not.

Two kernel details matter when switching the touchpad:

- The `protocol` attribute appears after `rescan`, not after writing `psmouse`
  to `drvctl`.
- A `rescan` straight from SMBus lands on PS/2, because the old SMBus device is
  still being removed.  Write `none` and wait first.

### What `tpfw --flash` does

It runs the read-only check first and stops unless that passes.  It then goes
through the same steps as Lenovo's updater, read from its disassembly:

- It checks the SHA-256 of the image, and that the stick is rank B, IC body 2,
  bootloader 7, module 7.
- It sends the password right after `EA EA EA`, as Lenovo does.  Every second
  try waits 3 s first, as Elan's Linux code does.
- After the last page it waits for `AA 00`, then compares the stick's checksum.
- It tries the whole image up to 4 times: twice in wrap mode, where the stick
  echoes each byte, then twice with the slower `E8` encoding.
- It recognises a stick that is in its bootloader (`E9` answers `FF ..`, as in
  Lenovo's updater) and resumes there.
- It resets the stick and reads the new version.

It blocks sleep and ignores Ctrl-C and a closed terminal while writing.
`tpfw --flash-old` writes 0x11 back in the same way.

Tested end to end on a simulated touchpad and stick, 18 cases.  Among them:
wrong image, wrong rank, a corrupted byte, a lost reply, transparent mode lost
half way, a wrong checksum, no wrap mode, a slow bootloader, Ctrl-C, a closed
terminal, and a failed flash resumed by a second run.  All ended with a complete
image or with nothing written.  How the simulated bootloader behaves is taken
from the two programs, not from hardware.

### Risk

A failed flash could leave the stick dead.  Search results mention owners
reporting this with Lenovo's own updater, but those threads could not be
opened.  No report of a flash with `epstps2iap`, good or bad, was found.  The
bootloader is not overwritten, and it contains the values of the signature
(`aa 55 cc 33`) that ends each image, which suggests it checks for a complete
image.  Lenovo's updater also has a path for a stick without valid firmware.
That makes a retry likely to work, not certain.

## Open questions and next steps

The firmware update comes first.  Each step is a gate for the next:

- **Identify**: done, PASS, rank B.
- **Prove the path** (read-only, `sudo extras/epstps2iap/tpfw`): done, PASS.
- **Prepare for failure**: done, see "What `tpfw --flash` does".
- **Flash**: `sudo extras/epstps2iap/tpfw --flash`, on AC power, with a USB mouse
  at hand.  It must end with FINISHED.  `tpctl ident` should then show firmware
  12.  If it ends with FLASH FAILED, do not power off, and run it again.
- **Judge it**: use the stick for some days, and record here whether the drift
  and the fast/slow mode flips are gone.

The earlier ideas remain if that fails or does not help:

1. **True resets in slow mode.**  `F6` is not a full reset.  Try `tpctl raw ff
   r2` (PS/2 reset, expect `aa 00`) and `tpctl raw e2 7f r2` (TrackPoint
   power-on reset, which Elan may refuse).  Record whether either brings back
   fast mode.  Also try a full power-off, not just a reboot.
2. **Correlate the mode with the flag bytes.**  Run `tpctl flags` in each mode.
   A differing bit in 0x28 or 0x2C would be the switch.
3. **Confirm `E2 51` does something.**  In a mode with visible hands-off drift,
   check whether `tpctl recal` stops it at once.
4. **Catch a mode flip in logs:**
   - Byte trace of the pass-through:
     `echo 4 > /sys/module/rmi_core/parameters/debug_flags`
     (RMI function debug), captured with `dmesg -w`.
   - Pointer events: `evtest /dev/input/eventN` (the event node changes after
     every `tpctl` run).
   - A reset (`aa 00`), a stray command or an RMI re-init at the moment of a
     flip would point to an outside trigger.  Nothing unusual would mean the
     firmware switches modes on its own.
   - Comparing event magnitudes for the same push in each mode would show what
     the firmware changes.
5. **Fallbacks if no switch is found:**
   - A userspace evdev/uinput filter that detects push, fade, release and
     reverse creep, and suppresses the reverse creep.  It is a heuristic and
     can eat real small motions.
   - Hardware: Elan TrackPoints of this generation are known for this
     behaviour, and a replacement keyboard or TrackPoint is the definitive
     fix.  A replacement may also carry firmware 0x11, so check with `E1`.

## Integration with fixit

Nothing is integrated yet.  A firmware update would be a one-time step and
needs no fix here.  If instead a reliable switch or recovery is found:

- a fix that applies it at boot and resume (a udev rule or system-sleep hook);
- a `recal` action for manual calibration;
- an optional pointer speed (libinput Accel Speed) to tame fast mode.

If the switch turns out to be a plain `psmouse` rebind, no module is needed.
Otherwise the `tpcmd` module would have to be built and loaded (for example
with DKMS).
