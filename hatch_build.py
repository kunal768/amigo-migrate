"""Put the built web UI (frontend/dist) into the wheel as amigo/ui, so `pip install amigo-migrate`
serves the UI with no Node toolchain. Build the UI first (`make ui`). AMIGO_REQUIRE_UI=1 makes a
missing build an error instead of a wheel without the UI (CI and the Docker image set it)."""

import os
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        dist = Path(self.root) / "frontend" / "dist"
        if (dist / "index.html").is_file():
            build_data["force_include"][str(dist)] = "amigo/ui"
        elif os.environ.get("AMIGO_REQUIRE_UI") == "1":
            raise RuntimeError("frontend/dist/index.html is missing: build the UI first (make ui)")
