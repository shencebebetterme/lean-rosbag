"""Strict record decoding, an independent streaming audit and closed Lean literals."""
from __future__ import annotations

import re
import struct

from verify import array, fields, integer, require

ID = 2**32 - 1
COORD = 2**20
LIMIT = 32
KINDS = ("point", "shift", "half")


def vector(items, bound):
    for x in array(items, 3, 3):
        integer(x, -bound, bound)


def validate(doc):
    fields(doc, "schema", "source", "replay", "readings")
    require(doc["schema"] == "rosbag-tf-v1", "expected rosbag-tf-v1")
    for stream in ("source", "replay"):
        for item in array(doc[stream], 0, LIMIT):
            fields(item, "row", "received", "stamp", "sensor", "kind", "xyz", "cdr")
            integer(item["row"], 1, ID)
            integer(item["received"])
            integer(item["stamp"], 0, (2**31) * 10**9 - 1)
            frame, raw = item["sensor"], item["cdr"]
            require(type(frame) is str and frame != "map" and re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,31}", frame),
                    "invalid sensor frame")
            require(item["kind"] in KINDS, "invalid event kind")
            vector(item["xyz"], COORD)
            require(type(raw) is str and 8 <= len(raw) <= 400 and len(raw) % 8 == 0
                    and re.fullmatch("[0-9a-f]+", raw), "expected whole CDR words in lowercase hex")
    for r in array(doc["readings"], 0, LIMIT):
        fields(r, "point", "calibration", "xyz")
        integer(r["point"], 1, ID)
        integer(r["calibration"], 1, ID)
        vector(r["xyz"], 2 * COORD)


def canonical(item):
    """Reference bytes via Python's standard C layouts and binary64 conversion."""
    body = bytearray()

    def text(s):
        body.extend(struct.pack("<I", len(s) + 1))
        body.extend(s.encode("ascii") + b"\0")

    point = item["kind"] == "point"
    if not point:
        body.extend(struct.pack("<I", 1))
    body.extend(struct.pack("<iI", *divmod(item["stamp"], 10**9)))
    if not point:
        text("map")
    text(item["sensor"])
    body.extend(bytes(-len(body) % 8))
    body.extend(struct.pack("<3d", *item["xyz"]))
    if not point:
        body.extend(struct.pack("<4d", 0, 0, item["kind"] == "half", item["kind"] == "shift"))
    return (b"\0\1\0\0" + body).hex()


def transport(doc):
    source, replay = doc["source"], doc["replay"]
    return (len(set(e["row"] for e in source)) == len(source)
            and sorted(replay, key=lambda e: (e["received"], e["row"])) == source
            and all(e["cdr"] == canonical(e) for e in source)
            and replay == sorted(replay, key=lambda e: e["received"])
            and any(e["kind"] == "point" for e in source))


def stream(events):
    poses = {}
    for e in events:
        frame = e["sensor"]
        if e["kind"] != "point":
            poses[frame] = e
        elif frame not in poses:
            yield e["row"], None, False
        else:
            pose = poses[frame]
            sign = -1 if pose["kind"] == "half" else 1
            x, y, z = e["xyz"]
            dx, dy, dz = pose["xyz"]
            output = dict(point=e["row"], calibration=pose["row"], xyz=[dx + sign*x, dy + sign*y, dz + z])
            yield e["row"], output, pose["stamp"] <= e["stamp"]


def audit(doc):
    ok = transport(doc)
    report = dict(accepted=False, transport=ok)
    if not ok:
        return report
    expected = list(stream(doc["source"]))
    actual = list(stream(doc["replay"]))
    readings = doc["readings"]
    replay = {i: r for i, r, _ in actual}
    conflicts = []
    for i, source, _ in expected:
        delivered = replay[i]
        if source and delivered and source["calibration"] != delivered["calibration"]:
            conflicts.append(dict(point=i, expected=source["calibration"], applied=delivered["calibration"],
                                  sourceXYZ=source["xyz"], replayXYZ=delivered["xyz"]))

    def positions(rows):
        return sorted((r["point"], r["xyz"]) for r in rows)

    values_match = (all(r for _, r, _ in expected)
                    and positions(r for _, r, _ in expected) == positions(readings))
    consumer_matches = [r for _, r, _ in actual] == readings
    timely = all(ok for _, _, ok in expected + actual)
    report.update(accepted=timely and not conflicts and consumer_matches,
                  valuesMatch=values_match, consumerMatches=consumer_matches,
                  timely=timely, conflicts=conflicts)
    return report


def record(*parts):
    return "⟨" + ", ".join(map(str, parts)) + "⟩"


def sequence(items):
    return "[" + ",\n    ".join(items) + "]"


def packet(e):
    raw = bytes.fromhex(e["cdr"])
    words = list(struct.unpack(f"<{len(raw)//4}I", raw))
    return record(e["row"], e["received"], e["stamp"], list(e["sensor"].encode("ascii")),
                  "." + KINDS[KINDS.index(e["kind"])], record(*e["xyz"]), words)


def issue(data):
    validate(data)
    report = audit(data)
    readings = sequence(record(r["point"], r["calibration"], record(*r["xyz"])) for r in data["readings"])
    body = f"""import ROSBag

set_option maxRecDepth 65536
set_option maxHeartbeats 20000000

namespace Replay

def sample : ROSBag.Trace where
  source := {sequence(map(packet, data["source"]))}
  replay := {sequence(map(packet, data["replay"]))}
  readings := {readings}

theorem transport : sample.transport = {str(report["transport"]).lower()} := by decide +kernel
"""
    if report["transport"]:
        conflicts = sequence(record(c["point"], c["expected"], c["applied"], record(*c["sourceXYZ"]),
                                    record(*c["replayXYZ"])) for c in report["conflicts"])
        body += f"""
theorem timely : sample.timely = {str(report["timely"]).lower()} := by decide +kernel

theorem consumer : sample.consumerMatches = {str(report["consumerMatches"]).lower()} := by decide +kernel

theorem positions : sample.valuesMatch = {str(report["valuesMatch"]).lower()} := by decide +kernel

theorem disputed : sample.conflicts = {conflicts} := by decide +kernel
"""
        if report["conflicts"]:
            body += """
theorem violation : ¬ ROSBag.Valid sample := by
  intro safe
  have impossible := safe.no_conflicts
  rw [disputed] at impossible
  contradiction
"""
    if report["accepted"]:
        body += """
theorem checked : ROSBag.check sample = true := by decide +kernel

theorem result : ROSBag.Valid sample := ROSBag.sound checked
"""
    else:
        body += """
theorem rejected : ROSBag.check sample = false := by decide +kernel

theorem refuted : ¬ ROSBag.Valid sample := ROSBag.refute rejected
"""
    return report, body + "\nend Replay\n"
