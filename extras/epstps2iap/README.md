# Patched `epstps2iap`

A copy of Elan's TrackPoint firmware tool,
<https://github.com/jinglewu/epstps2iap> (commit 81bf1c3, Apache License 2.0,
see `LICENSE`), changed to reach a stick that sits behind a Synaptics touchpad.
Background: `docs/reports/elan-trackpoint.md`.

**Only for a stick with module ID 7, rank B, IC body 2 and bootloader 7**, as
shown by `extras/tpcmd/tpctl ident`.  It refuses to write to any other.

## Use

    make
    sudo ./tpfw               # read-only check
    sudo ./tpfw --flash       # check, then write firmware 0x12
    sudo ./tpfw --flash-old   # check, then go back to firmware 0x11

`tpfw` moves the touchpad from SMBus to PS/2, runs the version and module ID
queries, resets the stick once (an ordinary PS/2 reset), and puts everything
back. The touchpad and TrackPoint are dead for about 20 seconds. Do not use
`epstps2_updater -C`: it makes the port's `drvctl` file world-writable.

Flashing takes a minute or two.  It needs the charger, asks before it starts,
and writes a log `flash-*.log` here.  If it ends with FLASH FAILED, do not power
off, and run the same command again: it resumes from the stick's bootloader.

The images are not in git, because they are Lenovo's.  They come from the
packages `n20g907w` (0x12) and `n20g906w` (0x11):

| File | SHA-256 |
|---|---|
| `firmware/rankB-0x12.bin` | `a1d59a33ff3048499eb221f0122d478cf9f5fda7393cfd8d840420630573aea9` |
| `firmware/rankB-0x11.bin` | `b6f7031b09bbbf8576d32b7caf1f88abebca7a09875af746d175aeb35cc34574` |

## Changes from upstream

Marked `fixit:` in the source.

- Enter the touchpad's transparent mode before talking to the stick and leave
  it when closing the device (`E7 E7 E6`, then `FF`).  New option `-L` only
  leaves it.
- Reset the stick with `E7 FF` in place of `FF`.  New option `-t` tries that and
  reads the version again.
- Wait for the reset answer byte by byte, and for seconds, not minutes.
- Accept `3c 03 00` as well as `3c 03 01` as an Elan stick.
- `-u` checks the stick and the image first, resumes a stick that is in its
  bootloader, tries up to 4 times, and verifies the new version.  Its exit code
  is 0 for done, 1 for nothing written, 2 for incomplete.
- `-u` ignores Ctrl-C and similar signals.
- Options `-a` and `-c` (images for other ranks) are gone.
- New error codes: -25 transparent mode rejected, -26 stick is in its
  bootloader, -27 wrong stick, -28 wrong image.
- `tpfw` is new.
