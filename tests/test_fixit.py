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
    assert [p.fix.name for p in pairs] == ["trackpoint-sensitivity"]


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
    assert [p.fix.name for p in only.pairs(["all"], ["*"])] == ["trackpoint-sensitivity"]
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
