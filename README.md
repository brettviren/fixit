# fixit

Apply, check and revert personal fixes to accounts, computers and
applications.  A configuration assigns *fixes* to *targets* (browser
profiles, devices, ...); every fix can be removed again.

## Install

```sh
uv tool install git+https://github.com/brettviren/fixit
```

or, from a clone, `uv tool install .` (or `uv run fixit ...` without
installing).

## Taste

```sh
fixit check                      # what needs fixing here?
fixit list targets               # what was found on this account/host
fixit apply firefox              # all fixes tagged "firefox", all targets
fixit fix waterfox:bv ff-urlbar-click
fixit fix waterfox:fb ff-search-ddg ff-search-remove   # with the browser closed
fixit apply trackpoint-sensitivity value=200   # asks for sudo once
fixit apply keyboard             # X11: Caps Lock as Ctrl, faster key repeat
fixit status
fixit unfix waterfox:bv          # revert what fixit did there
fixit completions -i             # install shell completion (bash, fish)
```

See [docs/howtos](docs/howtos/) for more: [usage](docs/howtos/usage.md),
[configuration](docs/howtos/configure.md), [root access](docs/howtos/root.md)
and [extending fixit](docs/howtos/extend.md).

## License

GPL-3.0-or-later.  See [LICENSE](LICENSE).
