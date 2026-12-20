"""Portable workflow metadata for *.flow.md documents."""

import re

import yaml


def parse_flow(path: str, text: str) -> dict[str, str] | None:
    if not path.lower().endswith(".flow.md"):
        return None
    header = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not header:
        raise ValueError(f"{path}: missing flow header")
    try:
        data = yaml.safe_load(header[1])
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: invalid flow YAML") from exc
    fields = ("flow_id", "entry", "condition", "event", "symbols", "verified_commit")
    if not isinstance(data, dict):
        raise ValueError(f"{path}: invalid flow header")
    result = {}
    for key in fields:
        value = data.get(key, "unknown" if key == "verified_commit" else None)
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            raise ValueError(f"{path}: expected a short string for {key}")
        result[key] = value.strip()
    return result
