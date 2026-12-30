"""Re-capture, independently inspect both storage files and certify a fresh repair."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from mcap.reader import make_reader
from rosbags.rosbag2 import Reader

ROOT = Path(__file__).resolve().parents[1]


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def command(script, *args, status=0):
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / script), *map(str, args)],
                          cwd=ROOT, capture_output=True, timeout=180)
    check(proc.returncode == status, proc.stdout[-1000:] + proc.stderr[-1000:])
    return proc.stdout, proc.stderr


def independent_reader(mcap, expected):
    rows = []
    with Reader(mcap) as reader:
        for conn, t, raw in reader.messages():
            rows.append((conn.topic, t, raw.hex()))
    check(rows == [("/tf" if e["kind"] != "point" else f'/{e["sensor"]}/points',
                    e["received"], e["cdr"]) for e in expected], "rosbags MCAP order")
    with mcap.open("rb") as f:
        reader = make_reader(f, validate_crcs=True)
        for _, c, _ in reader.iter_messages():
            check(c.metadata["offered_qos_profiles"] == "[]", "synthetic QoS metadata")
            check(c.metadata["type_description_hash"].startswith("RIHS01_"), "ROS 2 type hash")


def suite(root):
    dest = root / "recordings"
    print(command("capture.py", "--keep", dest)[0].decode(), end="")
    files = {}
    for name in ("baseline", "good", "alternate", "bad", "drift"):
        (database,) = (dest / "bags" / name).glob("*.db3")
        mcap = dest / "bags" / (name + ".mcap")
        files[name] = database, mcap
        expected = (ROOT / "examples" / (name + ".json")).read_bytes()
        check((dest / (name + ".json")).read_bytes() == expected, "recapture changed " + name)
        independent_reader(mcap, json.loads(expected)["replay"])
    print("All five captures match, including an independent rosbags read of MCAP")

    def digests():
        return [sha256(f.read_bytes()).digest() for pair in files.values() for f in pair]

    original = digests()
    # A different candidate CDR never qualifies as a tie-only repair.
    mismatched = root / "mismatch"
    _, err = command("repair.py", files["drift"][0], files["bad"][1], mismatched, status=2)
    check(b"packet mismatch" in err and not mismatched.exists(), "mismatched-source guard")
    for case in ("bad", "drift"):
        target = root / case
        stdout, _ = command("repair.py", *files[case], target)
        report = json.loads(stdout)
        check(report["repairVerified"] and report["after"]["accepted"]
              and not report["before"]["accepted"], "repair verdict")
        current = (target / "before.json").read_bytes()
        check(current == (ROOT / "examples" / (case + ".json")).read_bytes(), "repair input")
        restored = (target / "after.json").read_bytes()
        restored_doc, original_doc = json.loads(restored), json.loads(current)
        check(restored_doc["replay"] == original_doc["source"], "repair lost a packet")
        if case == "bad":
            check(restored == (ROOT / "examples/good.json").read_bytes(), "hidden case readback")
        else:
            check(restored_doc["readings"][2]["xyz"] == [11, 3, 1], "drift coordinate readback")
        independent_reader(target / "restored.mcap", restored_doc["replay"])
        separate = target / "separate.json"
        command("capture.py", "--pair", files[case][0], target / "restored.mcap", separate)
        check(separate.read_bytes() == restored, "independent pair export")
    check(digests() == original, "source or candidate modified")
    print("Repaired two MCAP files in new directories, rejected a payload mismatch")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        suite(Path(temp))
