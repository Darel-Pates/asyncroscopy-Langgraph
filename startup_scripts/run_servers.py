import argparse
import re
import sys
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scopegraph.settings import is_loopback, name_rule
from startup_scripts.config_schema import Rows, configs, fill, key_column, project, read_yaml, site_values
from startup_scripts.process_manager import Program, launcher_main, say

TITLE = "Microscope servers"
LAUNCHER = "startup_scripts/run_servers.py"
DEFAULT_CONFIG = configs / "edmore_twin.yaml"
SETTINGS = []
STATUS_PATTERNS = [
    (re.compile(r"^All (\d+) servers ready"), "{0} running", False),
    (re.compile(r"^Starting (\S+)"), "starting {0}", False),
    (re.compile(r"^Failed: port \d+"), "port in use", True),
    (re.compile(r"^(Failed|Config error): "), "failed", True),
]
ROWS = Rows("Servers", (key_column("Port", "port", "int"), key_column("Starts after", "start_after", "yaml"), key_column("Time limit (s)", "timeout_s", "int"),
                        key_column("Folder", "cwd"), key_column("Command", "command", "yaml")),
            {"command": ["${SCOPEGRAPH_PYTHON}", "-m", "module"], "port": 8100})
server_keys = {"command", "cwd", "env", "port", "host", "extra_ports", "start_after", "ready_text", "timeout_s", "enabled"}


def is_config(raw):
    servers = raw.get("servers")
    return isinstance(servers, dict) and any(isinstance(entry, dict) and "command" in entry for entry in servers.values())


def is_port(value):
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def read_server(name, entry):
    extra = sorted(map(str, set(entry) - server_keys))
    command, env, ports, host = entry.get("command"), entry.get("env") or {}, entry.get("extra_ports") or [], entry.get("host") or "127.0.0.1"
    timeout, folder = entry.get("timeout_s", 60), project / str(entry.get("cwd") or "")
    checks = [(not extra, f"has unknown keys {', '.join(extra)}; it takes {', '.join(sorted(server_keys))}"),
              (isinstance(command, list) and command and all(isinstance(part, (str, int, float)) for part in command), "needs command, a list of words"),
              (is_port(entry.get("port")), "needs port, a number from 1 to 65535"),
              (isinstance(ports, list) and all(map(is_port, ports)), "extra_ports must be a list of port numbers"),
              (isinstance(env, dict), "env must be a mapping"),
              (is_loopback(host), f"host must be this computer, not {host}"),
              (isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0, "timeout_s must be a number above 0"),
              (folder.is_dir(), f"cwd {folder} is not a folder")]
    problems = [f"server {name} {text}" if text.startswith(("has", "needs")) else f"server {name}: {text}" for good, text in checks if not good]
    if problems:
        raise ValueError("; ".join(problems))
    return Program(name, [str(part) for part in command], entry["port"], host, str(folder),
                   {str(key): str(value) for key, value in env.items()}, tuple(ports), float(timeout), str(entry.get("ready_text") or ""))


def load_config(path):
    raw = read_yaml(path)
    given = raw.get("servers")
    if set(raw) - {"servers"}:
        raise ValueError(f"unknown keys {', '.join(sorted(map(str, set(raw) - {'servers'})))}; a config has servers")
    if not isinstance(given, dict) or not given:
        raise ValueError("servers must be a mapping of name to command and port")
    values, missing, problems, programs, order, used = site_values(), set(), [], {}, {}, {}
    for name, entry in given.items():
        if not name_rule.match(str(name)) or not isinstance(entry, dict):
            problems.append(f"server {name} must have a lowercase name, and a mapping with command and port")
            continue
        if not isinstance(entry.get("enabled", True), bool):
            problems.append(f"server {name}: enabled must be true or false")
        if entry.get("enabled") is False:
            continue
        unset = set()
        entry = fill(entry, values, unset)
        missing |= unset
        after = entry.get("start_after") or []
        order[name] = after if isinstance(after, list) else [after]
        for other in order[name]:
            if not isinstance(given.get(str(other)), dict) or given[other].get("enabled") is False:
                problems.append(f"server {name} starts after {other}, which is not one of the enabled servers")
        if unset:
            continue
        try:
            programs[name] = read_server(name, entry)
        except ValueError as problem:
            problems.append(str(problem))
            continue
        for port in (programs[name].port, *programs[name].extra_ports):
            if port in used:
                problems.append(f"servers {used[port]} and {name} both use port {port}")
            used[port] = name
    if missing:
        problems.append(f"set {', '.join(sorted(missing))} in configs/site.env or the environment; configs/site.env.example lists the names")
    if not order and not problems:
        problems.append("no server is enabled")
    if problems:
        raise ValueError("; ".join(problems))
    try:
        return [programs[name] for name in TopologicalSorter(order).static_order()]
    except CycleError as problem:
        raise ValueError(f"these servers wait for each other: {', '.join(problem.args[1])}") from problem


def describe(path, programs, show):
    if show:
        say(f"Config: {Path(path).resolve()}")
        say(f"Order: {', '.join(program.name for program in programs)}")
    return f"run_servers_{programs[0].port}", programs, f"All {len(programs)} servers ready"


def main(argv=None):
    return launcher_main(argparse.ArgumentParser(description="Start the simulators and instrument servers in a YAML config."), load_config, describe, argv)


if __name__ == "__main__":
    sys.exit(main())
