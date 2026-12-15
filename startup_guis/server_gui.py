import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from startup_guis.script_gui import ScriptGui, open_window
from startup_scripts import run_servers


class ServerGui(ScriptGui):
    def __init__(self, config_path=None):
        super().__init__(run_servers, config_path)


if __name__ == "__main__":
    sys.exit(open_window(ServerGui))
