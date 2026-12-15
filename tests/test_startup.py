import json
import os
import signal
import socket
import subprocess
import sys
import time

import psutil
import pytest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from startup_scripts import config_schema, run_mcp, run_servers
from startup_scripts.process_manager import answers, clean_up, identity, own_group, stop_tree


def web(port, **more):
    return {"command": [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], "port": port, "timeout_s": 20, **more}


def save(folder, raw):
    path = folder / "config.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return path


def launch(path, *extra):
    return subprocess.Popen([sys.executable, "-u", run_servers.__file__, "--yaml", str(path), *extra], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **own_group())


def read_until(process, start):
    lines = []
    for line in process.stdout:
        lines.append(line.strip())
        if line.startswith(start):
            return lines
    pytest.fail(f"{start!r} was never printed:\n" + "\n".join(lines))


def wait_closed(*ports):
    end = time.monotonic() + 20
    while any(answers("127.0.0.1", port) for port in ports):
        assert time.monotonic() < end, f"something still answers on {ports}"
        time.sleep(0.1)


@pytest.mark.parametrize("servers, message", [
    ({}, "servers must be a mapping"),
    ({"a": web(7631, enabled=False)}, "no server is enabled"),
    ({"a": {"port": 7631}}, "server a needs command"),
    ({"a": web(7631, speed=1)}, "unknown keys speed"),
    ({"a": web(True)}, "needs port"),
    ({"a": web(7631, host="10.0.0.5")}, "host must be this computer"),
    ({"a": web(7631, cwd="no/such/folder")}, "is not a folder"),
    ({"a": web(7631, start_after=["b"])}, "a starts after b"),
    ({"a": web(7631), "b": web(7631)}, "both use port 7631"),
    ({"a": web(7631, start_after=["b"]), "b": web(7632, start_after=["a"])}, "wait for each other"),
    ({"a": web(7631, cwd="${NOT_SET_ANYWHERE}")}, "set NOT_SET_ANYWHERE in configs/site.env")])
def test_config_errors(tmp_path, servers, message):
    with pytest.raises(ValueError, match=message):
        run_servers.load_config(save(tmp_path, {"servers": servers}))


def test_bad_config_exits_without_starting(tmp_path, capsys):
    assert run_servers.main(["--yaml", str(tmp_path / "missing.yaml")]) == 1
    assert "Config error: there is no config file" in capsys.readouterr().out
    assert run_mcp.main(["--yaml", str(save(tmp_path, {"mcp": {"http_host": "0.0.0.0"}}))]) == 1
    assert "no login" in capsys.readouterr().out


def test_values_come_from_the_site_file_and_the_environment(tmp_path, monkeypatch):
    site = tmp_path / "site.env"
    site.write_text(f"TWIN_DIR={tmp_path.as_posix()}\nTWIN_PORT_TEXT=file\n", encoding="utf-8")
    monkeypatch.setattr(config_schema, "site_file", site)
    monkeypatch.setenv("TWIN_PORT_TEXT", "environment")
    path = save(tmp_path, {"servers": {"a": web(7631, cwd="${TWIN_DIR}", env={"X": "${TWIN_PORT_TEXT}"}), "b": web(7632, cwd="${UNSET}", enabled=False)}})
    program, = run_servers.load_config(path)
    assert program.cwd == str(tmp_path) and program.env == {"X": "environment"}


def test_start_order_follows_start_after(tmp_path):
    path = save(tmp_path, {"servers": {"c": web(7633, start_after=["b"]), "b": web(7632, start_after=["a"]), "a": web(7631)}})
    assert [program.name for program in run_servers.load_config(path)] == ["a", "b", "c"]


def test_servers_start_in_order_and_stop_in_reverse(tmp_path):
    process = launch(save(tmp_path, {"servers": {"last": web(7636, start_after=["first"]), "first": web(7635)}}))
    started = read_until(process, "All 2 servers ready")
    assert started.index("Starting first") < started.index("Starting last")
    assert answers("127.0.0.1", 7635) and answers("127.0.0.1", 7636)
    os.kill(process.pid, signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
    lines = process.stdout.read().split("\n")
    assert [line for line in lines if line.startswith("Stopp")] == ["Stopping last", "Stopping first", "Stopped"]
    assert process.wait(20) == 0
    wait_closed(7635, 7636)
    assert not (config_schema.working / "run_servers_7635.json").exists()


def test_a_used_port_is_refused_and_its_owner_is_left_alone(tmp_path):
    with socket.create_server(("127.0.0.1", 7638)):
        process = launch(save(tmp_path, {"servers": {"first": web(7637), "second": web(7638)}}))
        text = process.communicate(timeout=30)[0]
        assert process.returncode == 1
        assert "port 7638, which second needs, is already in use" in text and "Starting" not in text
        assert answers("127.0.0.1", 7638)


def test_a_server_that_fails_is_named_with_its_output_and_the_rest_stop(tmp_path):
    broken = {"command": [sys.executable, "-c", "print('no licence'); raise SystemExit(3)"], "port": 7641, "start_after": ["good"]}
    process = launch(save(tmp_path, {"servers": {"good": web(7640), "broken": broken}}))
    text = process.communicate(timeout=40)[0]
    assert process.returncode == 1
    assert "Failed: broken stopped with exit code 3" in text and "no licence" in text and "Stopping good" in text
    wait_closed(7640)


def test_a_server_that_never_gets_ready_is_stopped(tmp_path):
    process = launch(save(tmp_path, {"servers": {"slow": web(7642, timeout_s=2, ready_text="never printed")}}))
    text = process.communicate(timeout=40)[0]
    assert process.returncode == 1 and "slow was not ready on port 7642 within 2 s" in text
    wait_closed(7642)


def test_a_server_that_dies_later_ends_the_launcher(tmp_path):
    short = {"command": [sys.executable, "-c", "import socket, time; s = socket.create_server(('127.0.0.1', 7643)); time.sleep(3); raise SystemExit(4)"], "port": 7643}
    process = launch(save(tmp_path, {"servers": {"short": short}}))
    read_until(process, "All 1 servers ready")
    assert "short stopped with exit code 4" in process.communicate(timeout=30)[0]
    assert process.returncode == 1


def test_a_vanished_parent_stops_the_servers(tmp_path):
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    process = launch(save(tmp_path, {"servers": {"only": web(7644)}}), "--parent-pid", str(parent.pid))
    read_until(process, "All 1 servers ready")
    for child in psutil.Process(parent.pid).children():
        child.kill()
    parent.kill()
    parent.wait()
    process.communicate(timeout=30)
    assert process.returncode == 0
    wait_closed(7644)


def test_cleanup_stops_only_what_a_crashed_launcher_recorded():
    config_schema.working.mkdir(parents=True, exist_ok=True)
    state = config_schema.working / "run_servers_7645.json"
    ours, other = (subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **own_group()) for _ in range(2))
    try:
        state.write_text(json.dumps({"launcher": identity(os.getpid()), "children": [identity(ours.pid)]}), encoding="utf-8")
        with pytest.raises(RuntimeError, match="already running"):
            clean_up("run_servers_7645")
        assert ours.poll() is None
        state.write_text(json.dumps({"launcher": [os.getpid(), 0], "children": [identity(ours.pid), [other.pid, 0]]}), encoding="utf-8")
        assert clean_up("run_servers_7645") >= 1
        assert ours.wait(10) is not None and other.poll() is None
    finally:
        state.unlink(missing_ok=True)
        stop_tree(ours, 2)
        stop_tree(other, 2)


@pytest.fixture
def qt():
    widgets = pytest.importorskip("PySide6.QtWidgets")
    return widgets.QApplication.instance() or widgets.QApplication([])


def pump(qt, done):
    end = time.monotonic() + 40
    while not done():
        assert time.monotonic() < end, "the window did not get there in time"
        qt.processEvents()
        time.sleep(0.02)


def test_server_window_keeps_unknown_keys_and_edits_rows(qt, tmp_path):
    from startup_guis.server_gui import ServerGui
    raw = {"note": {"kept": [1, 2]}, "servers": {"a": web(7646, colour="blue"), "b": web(7647)}}
    window = ServerGui(save(tmp_path, raw))
    window.save_to(tmp_path / "same.yaml")
    assert config_schema.read_yaml(tmp_path / "same.yaml") == raw
    assert "unknown keys note" in window.validity.text()
    window.table.item(1, 0).setCheckState(window.table.item(1, 0).checkState().Unchecked)
    window.table.item(0, 1).setText("7648")
    window.save_to(tmp_path / "edited.yaml")
    edited = config_schema.read_yaml(tmp_path / "edited.yaml")
    assert edited["note"] == raw["note"] and edited["servers"]["a"] == {**raw["servers"]["a"], "port": 7648}
    assert edited["servers"]["b"] == {**raw["servers"]["b"], "enabled": False}
    window.close()


def test_mcp_window_edits_the_connected_servers(qt):
    from startup_guis.mcp_gui import McpGui
    window = McpGui()
    assert window.validity.text() == "Config is valid"
    window.add_row("second_twin")
    row = next(row for row in range(window.table.rowCount()) if window.table.item(row, 0).text() == "second_twin")
    window.table.item(row, 1).setText("127.0.0.1:7649")
    assert window.raw["servers"]["second_twin"] == {"autoscript": "127.0.0.1:7649"}
    window.show_reply({"ok": True, "microscope": "edmore_twin", "servers": [
        {"name": "edmore_twin", "address": "x", "origin": "config", "state": "connected", "problem": "", "tools": 41, "roles": ["stage.move"]},
        {"name": "saved", "address": "y", "origin": "app", "state": "failed", "problem": "refused", "tools": 0, "roles": []}]})
    cells = {window.table.item(row, 0).text(): [window.table.item(row, column).text() for column in range(1, 5)] for row in range(window.table.rowCount())}
    assert cells["edmore_twin"][1:] == ["connected", "41", "stage.move"]
    assert cells["saved"] == ["y (app)", "failed: refused", "0", ""] and "saved" not in window.raw["servers"]
    window.table.setCurrentCell(row, 0)
    window.remove_row()
    assert "second_twin" not in window.raw["servers"]
    window.fields["mcp.http_port"][1].setText("banana")
    window.validate()
    assert window.validity.text().startswith("Config error: mcp.http_port")
    window.close()


def test_window_starts_the_servers_and_closing_it_stops_them(qt, tmp_path):
    from startup_guis.server_gui import ServerGui
    window = ServerGui(save(tmp_path, {"servers": {"only": web(7650)}}))
    window.start()
    pump(qt, lambda: window.badge.text() == "1 running")
    assert answers("127.0.0.1", 7650) and not window.start_button.isEnabled()
    window.close()
    wait_closed(7650)
    assert not window.start_file.exists()
