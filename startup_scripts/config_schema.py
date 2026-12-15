import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

project = Path(__file__).resolve().parents[1]
configs = project / "configs"
working = project / "outputs" / "startup"
site_file = configs / "site.env"
placeholder = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class Setting:
    path: str
    kind: str = "str"
    label: str = ""
    help: str = ""


@dataclass(frozen=True)
class Column:
    title: str
    read: Callable
    write: Callable | None = None


@dataclass(frozen=True)
class Rows:
    label: str
    columns: tuple
    new: dict
    path: str = "servers"


def read_yaml(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"there is no config file {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, UnicodeDecodeError) as problem:
        raise ValueError(f"{path.name} is not valid YAML: {problem}") from problem
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name} must be a YAML mapping")
    return raw


def yaml_text(raw):
    return yaml.safe_dump(raw, sort_keys=False, allow_unicode=True)


def write_yaml(path, raw):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.part")
    part.write_text(yaml_text(raw), encoding="utf-8")
    os.replace(part, path)


def site_values():
    values = {"SCOPEGRAPH_DIR": project.as_posix(), "SCOPEGRAPH_PYTHON": Path(sys.executable).as_posix()}
    lines = site_file.read_text(encoding="utf-8").splitlines() if site_file.exists() else []
    for number, line in enumerate(lines, start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, equals, value = line.partition("=")
        if not equals:
            raise ValueError(f"{site_file.name} line {number} must be NAME=value")
        if value.strip():
            values[name.strip()] = value.strip().strip("\"'")
    return {**values, **os.environ}


def fill(value, values, missing):
    if isinstance(value, dict):
        return {key: fill(item, values, missing) for key, item in value.items()}
    if isinstance(value, list):
        return [fill(item, values, missing) for item in value]
    if not isinstance(value, str):
        return value
    missing.update(set(placeholder.findall(value)) - set(values))
    return placeholder.sub(lambda match: values.get(match.group(1), match.group(0)), value)


def get_path(raw, path):
    for part in path.split("."):
        raw = raw.get(part) if isinstance(raw, dict) else None
    return raw


def set_path(raw, path, value):
    *parents, last = path.split(".")
    for part in parents:
        if not isinstance(raw.get(part), dict):
            if value is None:
                return
            raw[part] = {}
        raw = raw[part]
    if value is None:
        raw.pop(last, None)
    else:
        raw[last] = value


def to_text(kind, value):
    if value is None:
        return ""
    return yaml.safe_dump(value, default_flow_style=True, width=10**6).strip() if kind == "yaml" else str(value)


def from_text(kind, text):
    text = text.strip()
    if not text:
        return None
    if kind == "str":
        return text
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return text


def key_column(title, key, kind="str"):
    return Column(title, lambda entry: to_text(kind, entry.get(key)), lambda entry, text: set_path(entry, key, from_text(kind, text)))
