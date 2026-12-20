import hashlib
import json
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


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot_id(spec, scenario):
    identity = [
        spec["template"],
        spec.get("rule"),
        scenario,
        adapter(spec["template"]).transform_source(),
    ]
    if "data_plan" in spec:
        from .data_plan import selected
        identity.append(selected(spec))
    return digest(json.dumps(identity, sort_keys=True).encode())[:24]


def adapter(name):
    from .practice import Practice

    if name not in ("renewal", "maintenance", "monthly"):
        raise ValueError("未対応の題材です。合意した仕様に対応する実装を用意してください")
    return Practice(name)
