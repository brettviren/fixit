# Root access

Some fixes need root, for example `trackpoint-sensitivity`, which writes to
`/sys`.  `fixit list fixes` marks them with `#`, and so do the status rows.

## How fixit gains root

- If fixit already runs as root, it uses root directly.
- Otherwise it runs a small privileged helper through `[root] command`
  (`sudo --` by default).  The helper is started **at most once per run**:
  only if a selected fix really needs a root action, and only after all checks
  are done.  So you get one password prompt, or none.
- The helper performs only primitive operations (read, write, remove, run a
  command) and never runs a shell.  Each fix declares the path prefixes
  (`root_paths`) and command names (`root_commands`) it uses, and the helper
  refuses everything else.  Paths are resolved first, so a symlink cannot
  escape an allowed prefix.
- Checks run without root.  A check that cannot read what it needs reports
  `unknown`.
- If elevation fails, root fixes are reported as `failed`, and the other fixes
  still run.

## Choosing what runs

```sh
fixit --no-root apply all        # skip everything needing root
fixit --root-only apply all      # only the root fixes
fixit apply all                  # mixed (the default)
```

## Notes

- If you run `sudo fixit ...` instead, discovery and state use root's home
  directory, so per-user targets such as browser profiles will be root's own.
  Prefer running fixit as yourself.
- Under a non-interactive session, sudo cannot prompt.  Use `--no-root`, or
  configure a `command` that works without a TTY.
