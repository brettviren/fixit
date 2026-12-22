import json
import os
import subprocess
import sys

import pytest

from fixit import mozilla
from fixit._privhelper import Executor
from fixit.config import Config
from fixit.core import FixError
from fixit.engine import Engine, parse_cli_params, split_args


def test_tags_nest_and_detect_cycles(world):
    cfg = world["ctx"].config
    assert "ff-urlbar-click" in cfg.expand("desktop")
    assert "trackpoint-sensitivity" not in cfg.expand("desktop")
    bad = Config({"tags": {"a": ["b"], "b": ["a"]}})
    with pytest.raises(FixError, match="cycle"):
        bad.expand("a")
    with pytest.raises(FixError):
        cfg.expand("no-such-thing")


def test_cli_params():
    assert parse_cli_params(["value=200", "x.y=true", "s=hello"]) == {
        "value": 200, "x.y": True, "s": "hello"}
    assert split_args(["waterfox:bv", "value=1"]) == (["waterfox:bv"], {"value": 1})


def test_discovery_and_assignment(world):
    eng = world["engine"]
    names = set(eng.targets())
    assert {"testfox", "testfox:default", "trackpoint:serio2"} <= names
    tp = eng.targets()["trackpoint:serio2"]
    assert eng.assigned(tp) == []  # not assigned in test config
    assert "trackpoint-sensitivity" in eng.compatible(tp)
    # everything => only assigned fixes
    pairs = eng.pairs(["all"], ["everything"])
    assert {p.target.name for p in pairs} == {"testfox", "testfox:default"}
    # explicit target => compatible fixes
    pairs = eng.pairs(["thinkpad"], ["trackpoint:*"])
    assert [p.fix.name for p in pairs] == ["trackpoint-drift"]


def test_prefs_apply_status_remove(world):
    eng, prof = world["engine"], world["profile"]
    pairs = eng.pairs(["ff-urlbar-click", "ff-external-bg-tab"], ["testfox:default"])
    rows = eng.status(pairs)
    assert [r.status for r in rows] == ["needed", "needed"]
    rows = eng.apply(pairs)
    assert [r.status for r in rows] == ["applied", "applied"]
    block = mozilla.get_block(prof / "user.js", "ff-urlbar-click")
    assert block == ['user_pref("browser.urlbar.clickSelectsAll", false);']
    assert [r.status for r in eng.status(eng.pairs(["ff-urlbar-click"], ["testfox:*"]))] \
        == ["applied"]
    # Simulate the browser having copied user.js into prefs.js.
    mozilla.set_prefsjs(prof, {"browser.urlbar.clickSelectsAll": False,
                               "browser.link.open_newwindow": 3})
    rows = eng.remove(eng.pairs(["all"], ["testfox:default"], removing=True))
    assert {r.status for r in rows} == {"removed"}
    assert not (prof / "user.js").exists()
    prefs = mozilla.read_prefs(prof / "prefs.js")
    assert prefs["browser.urlbar.clickSelectsAll"] is True
    assert "browser.link.open_newwindow" not in prefs
    assert prefs["other"] == 1


def test_remove_refused_while_running(world):
    eng, prof = world["engine"], world["profile"]
    eng.apply(eng.pairs(["ff-urlbar-click"], ["testfox:default"]))
    os.symlink(f"127.0.0.1:+{os.getpid()}", prof / "lock")
    rows = eng.remove(eng.pairs(["ff-urlbar-click"], ["testfox:default"], removing=True))
    assert rows[0].status == "failed"
    assert world["state"].get("testfox:default", "ff-urlbar-click")


def test_addon_config_roundtrip(world):
    eng, tmp = world["engine"], world["tmp"]
    params = {"managed": {"x@y": {"a": 1}}}
    pairs = eng.pairs(["ff-addon-config"], ["testfox"], params)
    assert eng.apply(pairs)[0].status == "applied"
    data = json.loads((tmp / "managed" / "x@y.json").read_text())
    assert data["name"] == "x@y" and data["data"] == {"a": 1}
    eng.remove(eng.pairs(["ff-addon-config"], ["testfox"], removing=True))
    assert not (tmp / "managed" / "x@y.json").exists()


def test_root_policy_and_failed_elevation(world):
    ctx, state = world["ctx"], world["state"]
    none = Engine(ctx, state, "none")
    assert none.pairs(["all"], ["trackpoint:serio2"]) == []
    only = Engine(ctx, state, "only")
    assert sorted(p.fix.name for p in only.pairs(["all"], ["*"])) \
        == ["trackpoint-drift", "trackpoint-sensitivity"]
    # The root command "false" can not elevate: the root fix fails cleanly,
    # non-root fixes still run.
    eng = world["engine"]
    pairs = eng.pairs(["trackpoint-sensitivity", "ff-urlbar-click"], ["*"])
    rows = {r.fix: r.status for r in eng.apply(pairs)}
    assert rows == {"trackpoint-sensitivity": "failed", "ff-urlbar-click": "applied"}


def test_trackpoint_params_and_check(world):
    eng = world["engine"]
    pairs = eng.pairs(["trackpoint-sensitivity"], ["trackpoint:serio2"], {"value": "200"})
    assert pairs[0].params["value"] == 200
    assert eng.status(pairs)[0].status == "needed"
    with pytest.raises(FixError):
        eng.pairs(["trackpoint-sensitivity"], ["trackpoint:serio2"], {"nope": 1})


def test_trackpoint_apply_remove_with_local_executor(world, monkeypatch):
    """Exercise apply/remove through the executor as if already root."""
    eng, dev = world["engine"], world["device"]
    root = world["ctx"].root
    monkeypatch.setattr(type(root), "is_root", property(lambda self: True))
    root.allow([str(dev)])
    pairs = eng.pairs(["trackpoint-sensitivity"], ["trackpoint:serio2"])
    assert eng.apply(pairs)[0].status == "applied"
    assert (dev / "sensitivity").read_text() == "255"
    eng.remove(eng.pairs(["all"], ["trackpoint:serio2"], removing=True))
    assert (dev / "sensitivity").read_text() == "128"


def test_executor_restrictions(tmp_path):
    ex = Executor([str(tmp_path / "ok")], ["true"])
    (tmp_path / "ok").mkdir()
    assert ex.safe_handle({"op": "write", "path": str(tmp_path / "ok" / "f"), "data": "x"})["ok"]
    assert not ex.safe_handle({"op": "write", "path": str(tmp_path / "f"), "data": "x"})["ok"]
    assert not ex.safe_handle({"op": "read", "path": "relative"})["ok"]
    (tmp_path / "ok" / "esc").symlink_to(tmp_path)
    assert not ex.safe_handle({"op": "write", "path": str(tmp_path / "ok" / "esc" / "f"),
                               "data": "x"})["ok"]
    assert ex.safe_handle({"op": "run", "argv": ["true"]})["rc"] == 0
    assert not ex.safe_handle({"op": "run", "argv": ["/bin/true"]})["ok"]
    assert not ex.safe_handle({"op": "run", "argv": ["sh", "-c", "id"]})["ok"]
    assert not ex.safe_handle({"op": "eval"})["ok"]


def test_helper_protocol(tmp_path):
    from fixit.root import HELPER
    proc = subprocess.run(
        [sys.executable, "-I", str(HELPER), "--allow-path", str(tmp_path)],
        input=json.dumps({"op": "write", "path": str(tmp_path / "a"), "data": "hi"}) + "\n"
        + json.dumps({"op": "read", "path": str(tmp_path / "a")}) + "\n",
        capture_output=True, text=True, check=True)
    lines = [json.loads(x) for x in proc.stdout.splitlines()]
    assert lines[0]["ready"] and lines[1]["ok"] and lines[2]["data"] == "hi"


def _search_world(world):
    from fixit import mozlz4
    data = {"version": 14, "metaData": {"defaultEngineId": "google",
                                        "defaultEngineIdHash": "x"},
            "engines": [{"id": i, "_name": n, "_isConfigEngine": True, "_metaData": {}}
                        for i, n in [("google", "Google"), ("ddg", "DuckDuckGo"),
                                     ("bing", "Bing"), ("qwant", "Qwant")]]}
    path = world["profile"] / "search.json.mozlz4"
    mozlz4.write_json(path, data)
    return path


def test_mozlz4_roundtrip(tmp_path):
    from fixit import mozlz4
    for n in (0, 5, 15, 300, 70000):
        data = bytes(i % 251 for i in range(n))
        mozlz4.write(tmp_path / "f", data)
        assert mozlz4.read(tmp_path / "f") == data
    # a block with a back-reference match: "abcabcabc..."
    block = bytes([0x35]) + b"abc" + bytes([3, 0])  # 3 literals, offset 3, match 5+4
    assert mozlz4.lz4_block_decompress(block + bytes([0x00]), 12) == b"abcabcabcabc"


def test_search_fixes_roundtrip(world):
    from fixit import mozlz4
    path = _search_world(world)
    orig = mozlz4.read_json(path)
    eng = world["engine"]
    rows = eng.apply(eng.pairs(["ff-search-remove", "ff-search-add"], ["testfox:default"],
                               {"ff-search-remove.engines": ["Bing", "Qwant", "Nope"]}))
    assert [r.status for r in rows] == ["applied", "applied"]
    data = mozlz4.read_json(path)
    names = {e["_name"]: e for e in data["engines"]}
    assert names["Bing"]["_metaData"]["hidden"] is True
    assert names["Kagi"]["_loadPath"] == "[user]"
    # switch default ddg, then google replaces it, then revert all
    eng.apply(eng.pairs(["ff-search-ddg"], ["testfox:default"]))
    assert mozlz4.read_json(path)["metaData"]["defaultEngineId"] == "ddg"
    eng.apply(eng.pairs(["ff-search-google"], ["testfox:default"]), force=True)
    assert set(world["state"].applied("testfox:default")) == {
        "ff-search-remove", "ff-search-add", "ff-search-google"}
    eng.remove(eng.pairs(["all"], ["testfox:default"], removing=True))
    assert mozlz4.read_json(path) == orig
    assert (path.parent / "search.json.mozlz4.fixit-orig").exists()


def test_search_groups_and_exclude(world):
    _search_world(world)
    eng = world["engine"]
    with pytest.raises(FixError, match="choose one"):
        eng.pairs(["search-default"], ["testfox:default"])
    cfg = world["ctx"].config
    cfg.assignments.append(type(cfg.assignments[0])(
        targets=["testfox:*"], fixes=["ff-search-ddg"], exclude=["testfox:default"]))
    assert "ff-search-ddg" not in eng.assigned(eng.targets()["testfox:default"])
    cfg.assignments[-1].exclude = []
    pairs = eng.pairs(["search-default"], ["testfox:default"])
    assert [p.fix.name for p in pairs] == ["ff-search-ddg"]


def test_addons_pending_detection(world):
    import time
    eng, prof = world["engine"], world["profile"]
    (prof / "extensions").mkdir()
    xpi = prof / "extensions" / "a@b.xpi"
    xpi.write_bytes(b"x")
    cache = prof / "addonStartup.json.lz4"
    cache.write_bytes(b"c")
    t = time.time()
    os.utime(xpi, (t - 100, t - 100))
    params = {"addons": {"a@b": "ab"}}
    pairs = eng.pairs(["ff-addons"], ["testfox:default"], params)
    chk = eng.do_check(pairs[0])
    assert chk.needed and "pending" in chk.detail
    assert eng.apply(pairs)[0].status == "applied"
    assert not cache.exists()
    block = mozilla.get_block(prof / "user.js", "ff-addons")
    assert 'user_pref("extensions.startupScanScopes", 1);' in block
    # Now prefs are set and the browser has not started since: just pending.
    chk = eng.do_check(eng.pairs(["ff-addons"], ["testfox:default"], params)[0])
    assert chk.needed is False and "restart" in chk.detail
    # Registered by the browser.
    (prof / "extensions.json").write_text(json.dumps({"addons": [{"id": "a@b"}]}))
    chk = eng.do_check(eng.pairs(["ff-addons"], ["testfox:default"], params)[0])
    assert chk.needed is False and "installed" in chk.detail


FAKE_SETXKBMAP = r'''#!/bin/sh
f="$FAKE_STATE/xkb"
o=$(cat "$f" 2>/dev/null)
if [ "$1" = "-query" ]; then
  echo "rules:      evdev"; echo "layout:     us"
  [ -n "$o" ] && echo "options:    $o"
  exit 0
fi
while [ $# -gt 0 ]; do
  case "$1" in -option) shift; if [ -z "$1" ]; then o=""; else o="${o:+$o,}$1"; fi;; esac
  shift
done
printf '%s' "$o" > "$f"
'''

FAKE_XSET = r'''#!/bin/sh
f="$FAKE_STATE/xset"
[ -f "$f" ] || echo "660 25" > "$f"
if [ "$1" = "q" ]; then
  read d r < "$f"
  echo "  auto repeat delay:  $d    repeat rate:  $r"
elif [ "$1" = "r" ] && [ "$2" = "rate" ]; then
  echo "$3 $4" > "$f"
fi
'''


@pytest.fixture
def fake_x11(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, text in [("setxkbmap", FAKE_SETXKBMAP), ("xset", FAKE_XSET)]:
        (bindir / name).write_text(text)
        (bindir / name).chmod(0o755)
    state = tmp_path / "xstate"
    state.mkdir()
    (state / "xkb").write_text("terminate:ctrl_alt_bksp,ctrl:nocaps")
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_STATE", str(state))
    monkeypatch.setenv("DISPLAY", ":99")
    return state


def test_x11_keyboard_fixes(world, fake_x11):
    eng, tmp = world["engine"], world["tmp"]
    rc = tmp / "xsessionrc"
    params = {"session_file": str(rc)}
    pairs = eng.pairs(["x11-ctrl-caps", "x11-key-repeat"], ["account:*"], params)
    assert [r.status for r in eng.status(pairs)] == ["needed", "needed"]
    assert [r.status for r in eng.apply(pairs)] == ["applied", "applied"]
    assert (fake_x11 / "xkb").read_text() == "terminate:ctrl_alt_bksp,ctrl:swapcaps"
    assert (fake_x11 / "xset").read_text().split() == ["250", "30"]
    # idempotent: nothing more to do
    pairs = eng.pairs(["x11-ctrl-caps", "x11-key-repeat"], ["account:*"], params)
    assert [r.status for r in eng.apply(pairs)] == ["ok", "ok"]
    # The persisted shell snippet is idempotent too, even if run repeatedly
    # in a session that starts with other ctrl options.
    (fake_x11 / "xkb").write_text("ctrl:nocaps")
    for _ in range(3):
        subprocess.run(["sh", str(rc)], check=True)
    assert (fake_x11 / "xkb").read_text() == "ctrl:swapcaps"
    assert (fake_x11 / "xset").read_text().split() == ["250", "30"]
    # revert
    (fake_x11 / "xkb").write_text("terminate:ctrl_alt_bksp,ctrl:swapcaps")
    eng.remove(eng.pairs(["all"], ["account:*"], removing=True))
    assert (fake_x11 / "xkb").read_text() == "terminate:ctrl_alt_bksp,ctrl:nocaps"
    assert (fake_x11 / "xset").read_text().split() == ["660", "25"]
    assert not rc.exists()


def test_bookmarks_roundtrip(world):
    import sqlite3

    from fixit.fixes import places
    prof = world["profile"]
    db = sqlite3.connect(prof / "places.sqlite")
    db.executescript("""
    CREATE TABLE moz_origins (id INTEGER PRIMARY KEY, prefix TEXT NOT NULL, host TEXT NOT NULL,
      frecency INTEGER NOT NULL, recalc_frecency INTEGER NOT NULL DEFAULT 0, alt_frecency INTEGER,
      recalc_alt_frecency INTEGER NOT NULL DEFAULT 0, UNIQUE (prefix, host));
    CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url LONGVARCHAR, title LONGVARCHAR,
      rev_host LONGVARCHAR, visit_count INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0 NOT NULL,
      typed INTEGER DEFAULT 0 NOT NULL, frecency INTEGER DEFAULT -1 NOT NULL,
      last_visit_date INTEGER, guid TEXT, foreign_count INTEGER DEFAULT 0 NOT NULL,
      url_hash INTEGER DEFAULT 0 NOT NULL, description TEXT, preview_image_url TEXT,
      site_name TEXT, origin_id INTEGER, recalc_frecency INTEGER NOT NULL DEFAULT 0,
      alt_frecency INTEGER, recalc_alt_frecency INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER DEFAULT NULL,
      parent INTEGER, position INTEGER, title LONGVARCHAR, keyword_id INTEGER,
      folder_type TEXT, dateAdded INTEGER, lastModified INTEGER, guid TEXT,
      syncStatus INTEGER NOT NULL DEFAULT 0, syncChangeCounter INTEGER NOT NULL DEFAULT 1);
    INSERT INTO moz_bookmarks (id, type, parent, position, title, guid)
      VALUES (1, 2, 0, 0, '', 'root________'), (3, 2, 1, 1, 'toolbar', 'toolbar_____');
    """)
    db.commit()
    db.close()
    # KS2's url_hash as written by Waterfox itself in a real places.sqlite.
    assert places.url_hash(places.KS2) == 61195954166978
    eng = world["engine"]
    pairs = eng.pairs(["ff-bookmarks"], ["testfox:default"])
    assert eng.status(pairs)[0].status == "needed"
    assert eng.apply(pairs)[0].status == "applied"
    assert eng.status(eng.pairs(["ff-bookmarks"], ["testfox:default"]))[0].status == "applied"
    db = sqlite3.connect(prof / "places.sqlite")
    (title, pos, fc), = db.execute(
        "SELECT b.title, b.position, p.foreign_count FROM moz_bookmarks b "
        "JOIN moz_places p ON p.id = b.fk").fetchall()
    assert (title, pos, fc) == ("KS2", 0, 1)
    db.close()
    eng.remove(eng.pairs(["all"], ["testfox:default"], removing=True))
    db = sqlite3.connect(prof / "places.sqlite")
    assert db.execute("SELECT count(*) FROM moz_places").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM moz_bookmarks").fetchone() == (2,)


def test_completions_command(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from fixit.cli import cli

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "conf"))
    # A broken config must not stop completions from being generated.
    bad = tmp_path / "bad.toml"
    bad.write_text("not [valid toml")
    run = CliRunner().invoke

    res = run(cli, ["-c", str(bad), "completions", "-s", "bash"])
    assert res.exit_code == 0, res.output
    assert "_FIXIT_COMPLETE=bash_complete" in res.output

    out = tmp_path / "x" / "_fixit"
    assert run(cli, ["completions", "-s", "zsh", "-o", str(out)]).exit_code == 0
    assert out.read_text().startswith("#compdef fixit")
    res = run(cli, ["completions", "-s", "zsh", "-o", str(out)])
    assert res.exit_code != 0 and "--force" in res.output
    assert run(cli, ["completions", "-s", "zsh", "-o", str(out), "-f"]).exit_code == 0

    res = run(cli, ["completions", "-s", "fish", "-i"])
    path = tmp_path / "conf" / "fish" / "completions" / "fixit.fish"
    assert res.exit_code == 0 and res.output.strip() == str(path)
    assert "fish_complete" in path.read_text()
    assert run(cli, ["completions", "-s", "fish", "-i"]).exit_code != 0

    res = run(cli, ["completions", "-s", "bash", "-i"])
    assert res.output.strip() == str(tmp_path / "data" / "bash-completion" / "completions" / "fixit")
    assert run(cli, ["completions", "-s", "zsh", "-i"]).exit_code != 0
    assert run(cli, ["completions", "-s", "bash", "-i", "-o", str(out)]).exit_code != 0


def test_trackpoint_drift(world, monkeypatch):
    eng, dev = world["engine"], world["device"]
    root = world["ctx"].root
    monkeypatch.setattr(type(root), "is_root", property(lambda self: True))
    root.allow([str(dev)])
    (dev / "sensitivity").write_text("255\n")
    pairs = eng.pairs(["trackpoint-drift"], ["trackpoint:serio2"], {"persist": False})
    # An Elan-like TrackPoint without drift_time: only sensitivity is set.
    row = eng.status(pairs)[0]
    assert row.status == "needed" and "drift_time not supported" in row.detail
    assert eng.apply(pairs)[0].status == "applied"
    assert (dev / "sensitivity").read_text() == "128"
    assert not (dev / "drift_time").exists()
    eng.remove(eng.pairs(["all"], ["trackpoint:serio2"], removing=True))
    assert (dev / "sensitivity").read_text() == "255"
    # An IBM-variant TrackPoint has drift_time.
    (dev / "drift_time").write_text("5\n")
    assert eng.apply(pairs)[0].status == "applied"
    assert (dev / "drift_time").read_text() == "1"
    eng.remove(eng.pairs(["all"], ["trackpoint:serio2"], removing=True))
    assert (dev / "drift_time").read_text() == "5"


def test_trackpoint_udev_rule():
    from fixit.fixes.thinkpad import _udev_rule

    rule = _udev_rule("trackpoint-drift", {"drift_time": 1, "sensitivity": 128})
    assert ('ACTION=="add", SUBSYSTEM=="input", ATTR{device/drift_time}=="?*", '
            'ATTR{device/drift_time}="1"') in rule
    assert rule.count("ACTION==") == 2
