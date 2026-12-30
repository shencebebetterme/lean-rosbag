"""Exercise CLI trust boundaries, realistic tie schedules and independent records."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from model import canonical, issue, validate
from verify import replay

CASES = {"baseline": 0, "good": 0, "alternate": 0, "bad": 1, "drift": 1}


def check(test, detail="failed offline invariant"):
    if not test:
        raise AssertionError(detail)


def run(args, status=0, signal=None, stdin=None):
    p = subprocess.run(args, input=stdin, capture_output=True, cwd=ROOT, timeout=180)
    check(p.returncode == status and (not signal or signal in p.stderr),
          (args, status, p.returncode, p.stdout[-2000:], p.stderr[-2000:]))
    return p.stdout


def cli(path, *args, status=0, signal=None):
    return run([sys.executable, "-S", "scripts/verify.py", str(path), *map(str, args)], status, signal)


def examples(work):
    docs, proofs = {}, {}
    for name, status in CASES.items():
        doc = ROOT / "examples" / (name + ".json")
        proof = work / (name + ".lean")
        output = cli(doc, "--write", proof, status=status)
        check(cli(doc, "--verify", proof, status=status) == output)
        report = json.loads(output)
        check(report["accepted"] == (status == 0) and report["verified"])
        check(report["transport"] and report["timely"] and report["consumerMatches"])
        check(report["valuesMatch"] == (name != "drift"))
        if status:
            x, y = (12, 12) if name == "bad" else (11, 13)
            check(report["conflicts"] == [dict(point=6, expected=5, applied=1, sourceXYZ=[x, 3, 1],
                                               replayXYZ=[y, 3, 1])])
        else:
            check(report["conflicts"] == [])
        docs[name] = json.loads(doc.read_bytes())
        proofs[name] = issue(docs[name])[1]
        digest = sha256(doc.read_bytes()).hexdigest()
        check(proof.read_bytes() == (f"-- input-sha256 {digest}\n" + proofs[name]).encode())
    print("Issued and rechecked five recordings")

    path, proof = ROOT / "examples/good.json", work / "good.lean"
    cli(path, "--write", proof, status=2)
    cli(path, "--verify", work / "alternate.lean", status=2, signal=b"certificate mismatch")
    forged = work / "changed.lean"
    forged.write_bytes(proof.read_bytes() + b"#check unexpectedName\n")
    cli(path, "--verify", forged, status=2, signal=b"certificate mismatch")
    forged.write_bytes(proof.read_bytes().split(b"\n", 1)[0] + b"\n" + proofs["bad"].encode())
    cli(path, "--verify", forged, status=2, signal=b"certificate mismatch")
    other = work / "changed.json"
    other.write_text(json.dumps(docs["good"], sort_keys=True))
    cli(other, "--verify", proof, status=2, signal=b"certificate mismatch")
    cli(other, "--write", work / "other.lean")
    check((work / "other.lean").read_bytes().split(b"\n", 1)[1] == proofs["good"].encode())
    other.write_bytes(b'{"schema":"invalid",' + path.read_bytes()[1:])
    cli(other, status=2, signal=b"duplicate JSON key")
    return docs, proofs


def edit(doc, path, value):
    obj = result = deepcopy(doc)
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = deepcopy(value)
    return result


def malformed(good):
    for path, value in [
        (["source", 0, "stamp"], 2**31 * 10**9), (["replay", 1, "received"], 2**63),
        (["source", 1, "row"], 0), (["replay", 0, "row"], 2**32),
        (["source", 2, "sensor"], "x\n#eval 4"), (["replay", 1, "sensor"], "map"),
        (["source", 0, "sensor"], "x" * 33), (["replay", 0, "sensor"], "测距"),
        (["source", 2, "kind"], "future"), (["source", 0, "xyz"], [0, 0]),
        (["replay", 0, "topic"], "/tf"), (["source", 3, "xyz", 0], True),
        (["source", 2, "cdr"], "xx" * 50), (["replay", 3, "cdr"], "00" * 5),
        (["source", 1, "cdr"], "00" * 404), (["source", 0, "xyz", 2], 2**20 + 1),
        (["readings", 1, "xyz", 0], -2**21 - 1), (["readings", 0, "calibration"], None),
        (["source"], [good["source"][0]] * 33), (["readings", 3, "extra"], False),
    ]:
        try:
            validate(edit(good, path, value))
        except ValueError:
            continue
        raise AssertionError(path)
    for raw in [b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":4e8}', b'{} {}', b'[]', b'\xff']:
        try:
            replay(raw)
        except ValueError:
            continue
        raise AssertionError(raw)


def schedules(good):
    # All six schedules hold timestamps, CDR bytes and keyed positions fixed.
    for tie in permutations((5, 6, 7)):
        doc = deepcopy(good)
        legal = tie.index(5) < tie.index(6)
        doc["replay"][4:7] = [good["source"][row - 1] for row in tie]
        points = {r["point"]: r for r in doc["readings"]}
        points[6]["calibration"] = 5 if legal else 1
        doc["readings"] = [points[e["row"]] for e in doc["replay"] if e["kind"] == "point"]
        report, src = issue(doc)
        check(report["accepted"] == legal and report["consumerMatches"] and report["valuesMatch"])
        yield src


def attacks(good, bad):
    # Distinguish transfer failures, missing poses, bad output evidence and stale associations.
    src, replayed, seen = good["source"], good["replay"], good["readings"]
    for path, value in [
        (["source"], []), (["replay"], replayed[:-1]),
        (["replay"], replayed[:3] + [replayed[2]] + replayed[4:]),
        (["replay"], replayed[::-1]), (["source"], src[:4] + [src[5], src[4]] + src[6:]),
        (["replay", 0, "row"], 19), (["replay", 2, "received"], replayed[1]["received"]),
        (["readings"], seen[1:]), (["readings"], seen + seen[:1]), (["readings"], seen[::-1]),
        (["readings", 2, "xyz", 0], 13), (["readings", 0, "calibration"], 2),
    ]:
        yield edit(good, path, value)
    # A claimed correction to the consumer parent cannot change historical order.
    yield edit(bad, ["readings", 2, "calibration"], 5)
    for pos, key, value in [
        (0, "row", 2),
        (1, "xyz", [5, 2, 1]),
        (4, "kind", "shift"),
        (5, "sensor", "lidar_rear"),
        (6, "stamp", src[6]["stamp"] - 1),
        (3, "cdr", "ff" + src[3]["cdr"][2:]),
    ]:
        changed = edit(good, ["source", pos, key], value)
        changed["replay"] = deepcopy(changed["source"])
        yield changed
    future = deepcopy(good)
    for stream in ("source", "replay"):
        tf = future[stream][4]
        tf["stamp"] += 2
        tf["cdr"] = canonical(tf)
    check(issue(future)[0]["transport"] and not issue(future)[0]["timely"])
    yield future
    for remove in ((0,), (2, 3, 5, 6, 7)):
        rows = [e for i, e in enumerate(src) if i not in remove]
        yield dict(schema="rosbag-tf-v1", source=rows, replay=rows, readings=[])
    yield dict(schema="rosbag-tf-v1", source=[], replay=[], readings=[])


def boundary():
    # Independent frame names, all CDR string alignments and 32-bit sequence boundary.
    rows, observed = [], []
    for i in range(16):
        sensor = "C" * (17 + i)
        row = 2**32 - 32 + 2*i
        xyz = [(-1)**i * 2**20, -2**20, i]
        for j in (0, 1):
            packet = dict(row=row+j, received=2**63 - 1, stamp=2**31 * 10**9 - 1,
                          sensor=sensor, kind="point" if j else "shift", xyz=xyz)
            packet["cdr"] = canonical(packet)
            rows.append(packet)
        observed.append(dict(point=row + 1, calibration=row, xyz=[v*2 for v in xyz]))
    doc = dict(schema="rosbag-tf-v1", source=rows, replay=rows, readings=observed)
    report, src = issue(doc)
    check(report["accepted"] and report["valuesMatch"])
    return src


def kernel(proofs, observations=False):
    code = ["import ROSBag"]
    for name, src in proofs.items():
        body = src.split("import ROSBag\n", 1)[1]
        code.append(body.replace("namespace Replay", "namespace " + name).replace("end Replay", "end " + name))
    if observations:
        code.append((ROOT / "tests/observations.lean.in").read_text(encoding="utf-8"))
    log = run(["lake", "env", "lean", "--trust=0", "-DwarningAsError=true", "-s64000", "--stdin"],
              stdin="\n".join(code).encode("utf-8")).decode()
    if observations:
        axioms = re.findall(r"depends on axioms: \[(.*?)\]", log)
        check(len(axioms) == 15)
        for deps in axioms:
            check(set(deps.split(", ")) <= {"propext", "Quot.sound", "Classical.choice"})
        print(log, end="")


def main():
    with TemporaryDirectory() as temp:
        docs, proofs = examples(Path(temp))
    good, bad = docs["good"], docs["bad"]
    malformed(good)
    kernel({name.capitalize(): src for name, src in proofs.items()}, observations=True)
    controls = list(schedules(good))
    for doc in attacks(good, bad):
        report, src = issue(doc)
        check(not report["accepted"])
        controls.append(src)
    for start in range(0, len(controls), 5):
        kernel({f"Trial{i}": src for i, src in enumerate(controls[start:start + 5])})
    kernel({"Boundary": boundary()})
    print(f"Kernel checked six tied schedules, {len(controls)-6} invalid traces and a 32-packet boundary trace")


if __name__ == "__main__":
    main()
