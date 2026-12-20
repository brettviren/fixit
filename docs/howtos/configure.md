# Configuring fixit

fixit reads `~/.config/fixit/config.toml` (override with `-c`).  If the file
is absent, a built-in default is used.  To start your own config:

```sh
fixit config init      # writes the default, which is well commented
fixit config path      # which file is in use
```

A user config replaces the default entirely; nothing is merged.

## Tags

```toml
[tags]
browser = ["firefox"]          # a tag of a tag
laptop  = ["thinkpad", "ff-urlbar-click"]
```

Fixes also tag themselves in code.  For example, every `ff-*` fix carries
`firefox`, and `trackpoint-sensitivity` carries `thinkpad`.  Tags may nest
to any depth; a cycle is an error.

## Fix parameters

```toml
[fixes.trackpoint-sensitivity]
value = 255
persist = true                  # also install a udev rule

[fixes.ff-addons]
addons = { "uBlock0@raymondhill.net" = "ublock-origin", "ghosttext@bfred.it" = "ghosttext" }

[fixes.ff-prefs]
prefs = { "browser.ctrlTab.sortByRecentlyUsed" = true }

[fixes.ff-addon-config.managed."uBlock0@raymondhill.net"]
userSettings = [["advancedUserEnabled", "true"]]
```

Values are layered.  From lowest to highest precedence: the fix's built-in
defaults, then `[fixes.<fix>]`, then matching `[[assign]]` params, then the
command line.

## Assigning fixes to targets

```toml
[[assign]]
targets = ["waterfox", "waterfox:*"]   # glob patterns over target names
fixes   = ["firefox"]                  # fixes and/or tags

[[assign]]
hosts   = ["hokum"]                    # only on this host (globs)
targets = ["trackpoint:*"]
fixes   = ["thinkpad"]
params.trackpoint-sensitivity = { value = 255, persist = true }
```

`exclude` removes targets that `targets` matched:

```toml
[[assign]]
targets = ["waterfox:*", "firefox:*"]
exclude = ["waterfox:fb", "firefox:fb"]
fixes   = ["ff-search-google"]

[[assign]]
targets = ["waterfox:fb", "firefox:fb"]
fixes   = ["ff-search-ddg"]
```

Some fixes are alternatives that share a *group*.  For example,
`ff-search-google` and `ff-search-ddg` are both in `search-default`, and a
target gets at most one fix from a group.  If a selection (such as `all` on a
named target) contains several, the one assigned to the target wins; if none
or several are assigned, fixit reports an error.  Applying a fix from a group
first reverts any other applied fix from that group.

## Declaring targets

Use this when discovery misses something:

```toml
[targets."trackpoint:hokum"]
kind   = "trackpoint"
hosts  = ["hokum"]
device = "/sys/devices/pci0000:00/0000:00:1f.4/i2c-0/0-002c/rmi4-00/rmi4-00.fn03/serio2"
```

## Discovery settings

```toml
[kinds.firefox-browser.browsers.mybrowser]
profiles = "~/.mybrowser"                     # directory with profiles.ini
managed_storage = "~/.mybrowser/managed-storage"
```

Built-in browsers are `firefox`, `waterfox`, `librewolf` and `floorp`.

## Root

```toml
[root]
command = ["sudo", "--"]       # or ["doas"], ["run0"], ["pkexec"]
```

See [root.md](root.md).

## Plugins

```toml
plugins = ["my_fixit_fixes"]   # importable modules that register fixes
```

See [extend.md](extend.md).
