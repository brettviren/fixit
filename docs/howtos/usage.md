# Using fixit

## Concepts

- **target**: something that can be fixed.  Targets are discovered for the
  current account and host, for example `waterfox` (the browser),
  `waterfox:bv` (a profile) or `trackpoint:serio2` (a device).  See them with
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
