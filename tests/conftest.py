import json
import tomllib
from pathlib import Path

import pytest

from fixit import fixes  # noqa: F401  (register built-ins)
from fixit.config import Config
from fixit.core import Context
from fixit.engine import Engine
from fixit.root import RootAccess
from fixit.state import State

CONFIG = """
[tags]
browser = ["firefox"]
desktop = ["browser"]

[fixes.ff-addons]
addons = {}

[[assign]]
targets = ["testfox", "testfox:*"]
fixes = ["desktop"]

[kinds.firefox-browser]
browsers = {}

[kinds.trackpoint]
serio_dir = "@SERIO@"
"""


@pytest.fixture
def world(tmp_path: Path):
    """A fake browser profile tree and sysfs plus a config pointing at them."""
    root = tmp_path / "testfox"
    prof = root / "abc.default"
    prof.mkdir(parents=True)
    (root / "profiles.ini").write_text(
        "[Profile0]\nName=default\nIsRelative=1\nPath=abc.default\n")
    (prof / "prefs.js").write_text(
        'user_pref("browser.urlbar.clickSelectsAll", true);\nuser_pref("other", 1);\n')
    (prof / "extensions.json").write_text(json.dumps({"addons": []}))

    serio = tmp_path / "sys" / "serio"
    dev = tmp_path / "sys" / "devices" / "serio2"
    dev.mkdir(parents=True)
    (dev / "sensitivity").write_text("128\n")
    serio.mkdir(parents=True)
    (serio / "serio2").symlink_to(dev)

    data = tomllib.loads(CONFIG.replace("@SERIO@", str(serio)))
    data["kinds"]["firefox-browser"]["browsers"] = {
        "testfox": {"profiles": str(root), "managed_storage": str(tmp_path / "managed")}}
    # Keep only our fake browser: real ones are shadowed by pointing elsewhere.
    for b in ("firefox", "waterfox", "librewolf", "floorp"):
        data["kinds"]["firefox-browser"]["browsers"][b] = {
            "profiles": str(tmp_path / "none" / b), "managed_storage": str(tmp_path / "none")}
    config = Config(data)
    ctx = Context(config=config, root=RootAccess(["false"]), echo=lambda m: None)
    state = State(tmp_path / "state.json")
    return {"tmp": tmp_path, "profile": prof, "device": dev, "ctx": ctx, "state": state,
            "engine": Engine(ctx, state)}
