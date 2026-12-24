# Using fixit

## Concepts

- **target**: something that can be fixed.  Targets are discovered for the
  current account and host, for example `account:bv` (the account itself),
  `waterfox` (the browser), `waterfox:bv` (a profile) or `trackpoint:serio2`
  (a device).  See them with
  `fixit list targets`.
- **fix**: a named, reversible change, such as `ff-urlbar-click`.  Some take
  parameters.  See them with `fixit list fixes -p`.  Fixes marked `#` need root.
- **tag**: a name for a group of fixes and/or other tags, such as `firefox`.
  See them with `fixit list tags`.
- The special fix name `all` means every fix, and the special target
  `everything` means every target.

The configuration assigns fixes to targets (see [configure.md](configure.md)).

## Looking

```sh
fixit check            # only problems; exits 1 if something needs fixing
fixit status           # every assigned fix on every target
fixit status 'waterfox:*'
```

Status values:

| status   | meaning                                         |
|----------|-------------------------------------------------|
| ok       | already as wanted, nothing to do                |
| needed   | the fix would change something                  |
| applied  | fixit applied it and it still holds             |
| drifted  | fixit applied it, but something has undone it   |
| unknown  | the check could not tell (for example, it needs root) |

## Applying

```sh
fixit apply <fix|tag|all> [target...] [key=value...]
fixit fix   <target> [fix|tag|all...] [key=value...]
```

- With no target (or `everything`), only fixes the config assigns to each
  target are used.
- With named targets (names or globs such as `'waterfox:*'`), any compatible
  fix may be applied, even one the config does not assign.
- `fixit fix <target>` with no fixes applies the fixes assigned to that target.
- Parameters: `key=value` sets `key` for every selected fix that has it, and
  `fix.key=value` sets it for one fix.  Values are read as TOML (`255`, `true`,
  `["a","b"]`), or otherwise as plain strings.
- `-n/--dry-run` shows what would happen.  `-f/--force` applies even when the
  check says it is not needed.

## Removing

```sh
fixit remove <fix|tag|all> [target...]
fixit unfix  <target> [fix...]
```

Only fixes that fixit recorded as applied are removed.  fixit saves what each
fix replaced in `~/.local/state/fixit/state.json` and restores it.

## Shell completion

```sh
fixit completions                  # print code for the current shell
fixit completions -s fish          # ... for a given shell (bash, zsh, fish, powershell)
fixit completions -i               # install it where the shell finds it
fixit completions -s zsh -o ~/.zfunc/_fixit
```

`-i/--install` writes `~/.local/share/bash-completion/completions/fixit`
(bash, needs the bash-completion package) or
`~/.config/fish/completions/fixit.fish` (fish) and prints the path.  zsh and
PowerShell have no single per-user location, so use `-o/--output`; for zsh,
put `fpath+=~/.zfunc` before `compinit` in `~/.zshrc`.  An existing file is
only overwritten with `-f/--force`.  The current shell is the parent process
if it is a known shell, otherwise `$SHELL`.

Besides commands and options, this completes targets, fixes, tags and the names
of fix parameters (`KEY=`, or `FIX.KEY=` once a dot is typed).  `apply` and `fix`
offer what suits the fix or target already given, `remove` and `unfix` only what
was applied.

## Browser notes

Pref fixes write marked blocks to the profile's `user.js`, which take effect
when the browser next starts.  Removing them also restores `prefs.js`, so
quit the browser first; fixit refuses to remove them while the profile is in
use.

Add-ons are downloaded into `<profile>/extensions/`.  The fix also sets
`extensions.startupScanScopes` (so the browser looks there at startup) and
`extensions.autoDisableScopes` (so new add-ons there start enabled).  If the
browser is closed, it also deletes `addonStartup.json.lz4`, a cache the
browser rebuilds, to force a rescan.  Restart the browser to install them.
`status` shows add-ons as `pending` until the browser has registered them.

Search engine fixes (`ff-search-add`, `ff-search-remove`, `ff-search-google`
and `ff-search-ddg`) edit `<profile>/search.json.mozlz4`, so the browser must
be closed and must have run at least once with that profile.  Removed
engines are hidden, just as the browser's own "Remove" button does.  Added
engines are ordinary user engines.  The default can only be a built-in
engine, such as Google or DuckDuckGo.  The first change saves a copy of the
original as `search.json.mozlz4.fixit-orig`.

Other browser fixes:

- `ff-no-contextmenu-hijack` sets `dom.event.contextmenu.enabled = false`,
  so sites cannot replace or block the right-click menu.
- `ff-bookmarks` adds bookmarks to the toolbar (default: the KS2 kill-sticky
  bookmarklet) by writing `places.sqlite`, so the browser must be closed.
  It skips bookmarks already in that folder with the same URL.
- `ff-pdf-external` makes PDFs open with `xdg-open`, which follows your
  desktop default (e.g. evince), and disables the built-in PDF viewer.  It
  edits `handlers.json`, so the browser must be closed.
- Some add-ons need a program installed too: browserpass needs
  `browserpass-native`, and recoll-we needs recoll set up to index what it
  saves (see recoll's web history documentation).

## TrackPoint notes

`trackpoint-drift` (tag `thinkpad`) is for a cursor that keeps creeping after
you let go of the stick.  The TrackPoint firmware corrects drift itself: once
the stick has been hands-off for `drift_time` x 107 ms (firmware default 5,
about half a second) it takes the current reading as the new zero.  The fix
sets `drift_time = 1` so this happens sooner, and `sensitivity = 128` (the
firmware default) because a higher sensitivity magnifies any zero offset into
visible drift.  For a faster pointer, raise the desktop's pointer speed
instead of `sensitivity`.

Linux offers `drift_time` only for IBM-variant TrackPoints.  Elan, ALPS and
NXP TrackPoints (common on newer ThinkPads) have just `sensitivity` and
`press_to_select`, and `status` then reports "drift_time not supported".  To
see which you have, look at `name` under the device's `input/input*/`, for
example "TPPS/2 Elan TrackPoint".

The values last until a reboot, and the driver restores them after a
suspend.  With `persist = true` (the default for this fix) a udev rule in
`/etc/udev/rules.d/` sets them again at boot.

`trackpoint-sensitivity` sets any one attribute (`attr`, `value`).  It is not
in the `thinkpad` tag, and it conflicts with `trackpoint-drift` when both set
`sensitivity`.

## Keyboard (X11) notes

`x11-ctrl-caps` and `x11-key-repeat` apply to the `account:<user>` target.
They change the running X session (when `DISPLAY` is set) and add an
idempotent snippet to `~/.xsessionrc`, which Debian's X session startup
sources, so the settings return after every X restart.  Disable that with
`persist = false`.

- `x11-ctrl-caps` sets an XKB option, `ctrl:swapcaps` by default (or
  `ctrl:nocaps`).  Running `setxkbmap -option ctrl:swapcaps` twice appends
  the option twice, which swaps the keys back; that is the toggling you may
  have seen.  This fix instead sets the whole option list, replacing any
  other `ctrl:*` option, so running it again changes nothing.
- `x11-key-repeat` runs `xset r rate 250 30`; change it with the `delay` and
  `rate` parameters.

X resets these for a keyboard plugged in later, and GNOME and KDE apply their
own keyboard settings over them.  In those cases run `fixit fix account:$USER`
again, or set them in the desktop's settings.
