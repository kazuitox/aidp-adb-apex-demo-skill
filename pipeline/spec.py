import hashlib
import json
import re
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def specification(path):
    spec = read(path)

    for key in ("audience", "observation", "decision", "showcase"):
        if not isinstance(spec[key], str) or not spec[key].strip():
            raise ValueError(key)
    if not spec["assumptions"] or not all(isinstance(x, str) for x in spec["assumptions"]):
        raise ValueError("assumptions")
    adapter(spec["template"]).validate(spec)
    return spec


def datasets(spec, scenario):
    return adapter(spec["template"]).datasets(spec, scenario)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(spec, scenario):
    objects = datasets(spec, scenario)
    identity = [
        spec["template"],
        spec.get("rule"),
        [digest(b) for b in objects.values()],
        adapter(spec["template"]).transform_source(),
    ]
    return digest(json.dumps(identity, sort_keys=True).encode())[:24], objects


def adapter(name):
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[a-z][a-z0-9_]*", name)
        or not (ROOT / "scenarios" / (name + ".py")).is_file()
    ):
        raise ValueError("合意済みの題材に対応する実装を scenarios/ に用意してください")
    return import_module("scenarios." + name)
