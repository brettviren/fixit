import json

import pytest
from click.shell_completion import ShellComplete

from fixit.cli import cli
from fixit.core import Fix

CONFIG = """
[tags]
mine = ["trackpoint-drift"]

[[assign]]
targets = ["trackpoint:*"]
fixes = ["trackpoint-sensitivity"]

[targets."account:my laptop"]
kind = "account"

[kinds.trackpoint]
serio_dir = "@SERIO@"
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    def refuse(*args, **kwds):
        raise AssertionError("ran something")

    for name in ("check", "apply", "remove"):
        monkeypatch.setattr(Fix, name, refuse)
    monkeypatch.setattr("subprocess.Popen", refuse)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USER", "me")
    monkeypatch.setenv("LOGNAME", "me")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "conf"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return tmp_path


@pytest.fixture
def config(home):
    serio = home / "serio"
    (serio / "serio2").mkdir(parents=True)
    (serio / "serio2" / "sensitivity").write_text("128\n")
    path = home / "conf" / "fixit" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(CONFIG.replace("@SERIO@", str(serio)))
    state = home / "state" / "fixit" / "state.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"version": 1, "applied": {
        "account:me": {"x11-key-repeat": {}}, "trackpoint:old": {"trackpoint-drift": {}}}}))
    return path


def items(*args, incomplete=""):
    return ShellComplete(cli, {}, "fixit", "").get_completions(list(args), incomplete)


def values(*args, incomplete=""):
    return [i.value for i in items(*args, incomplete=incomplete)]


def test_targets(config):
    for cmd in ("check", "status", "fix"):
        assert values(cmd) == ["account:me", "trackpoint:serio2", "everything"], cmd
    assert values("check", "account:me", incomplete="a") == []
    assert values("check", incomplete="t") == ["trackpoint:serio2"]


def test_apply(config):
    assert {"ff-addons", "x11-key-repeat", "firefox", "mine", "all"} <= set(values("apply"))
    assert values("apply", incomplete="trackpoint-drift,mi") == ["trackpoint-drift,mine"]
    assert values("apply", incomplete="mine,mi") == []
    assert values("apply", "x11-key-repeat") == [
        "account:me", "everything", "delay=", "rate=", "persist=", "session_file="]
    assert values("apply", "mine", "drift_time=2", "trackpoint:serio2") == [
        "everything", "sensitivity=", "persist="]
    assert values("apply", "mine", incomplete="trackpoint-drift.d") == ["trackpoint-drift.drift_time="]
    assert values("apply", "no-such-fix") == []


def test_fix(config):
    assert values("fix", "trackpoint:serio2") == [
        "trackpoint-drift", "trackpoint-sensitivity", "thinkpad", "mine", "all",
        "value=", "attr=", "persist="]
    assert values("fix", "trackpoint:*", "mine", incomplete="d") == ["drift_time="]
    assert values("fix", "everything", incomplete="trackpoint") == ["trackpoint-sensitivity"]


def test_remove(config):
    assert set(values("remove")) == {"x11-key-repeat", "trackpoint-drift", "thinkpad", "keyboard", "mine", "all"}
    assert values("remove", "mine") == ["trackpoint:old", "everything"]
    assert values("unfix") == ["account:me", "trackpoint:old", "everything"]
    assert values("unfix", "account:me") == ["x11-key-repeat", "keyboard", "all"]
    assert values("unfix", "account:me", "keyboard", incomplete="k") == []


def test_given_paths(config, home):
    other = home / "other.json"
    other.write_text('{"applied": {"account:x": {"x11-key-repeat": {}}}}')
    assert values("--state", "~/other.json", "unfix", incomplete="a") == ["account:x"]
    empty = home / "empty.toml"
    empty.write_text("")
    assert "mine" not in values("-c", "~/empty.toml", "apply")


def test_missing_or_broken_config(home, capfd):
    assert "account:me" in values("check")  # by the built-in default config
    assert values("remove") == values("unfix") == []
    assert values("-c", str(home / "none.toml"), "check") == []
    assert list(home.iterdir()) == []
    bad = home / "bad.toml"
    bad.write_text("not [valid toml")
    for cmd in ("check", "apply", "fix", "remove", "unfix"):
        assert values("-c", str(bad), cmd) == []
    assert capfd.readouterr() == ("", "")


def test_noisy_plugin(home, monkeypatch, capfd):
    (home / "noisy_plugin.py").write_text("print('noise')\n")
    monkeypatch.syspath_prepend(home)
    conf = home / "conf.toml"
    conf.write_text('plugins = ["noisy_plugin"]\n')
    assert "all" in values("-c", str(conf), "apply")
    assert capfd.readouterr() == ("", "")
