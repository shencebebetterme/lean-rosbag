# lean-rosbag

[简体中文](README.zh-CN.md) · [Record format](FORMAT.md) · [LeanFactory](https://github.com/shencebebetterme/LeanFactory/blob/main/PROJECTS.md#lean-rosbag)

**Can a ROS 2 bag migration preserve every message and every world point while silently changing a transform?** Yes. In [one recorded replay](examples/bad.json), a point from the front sensor used transform **1** instead of **5**. Both placed it at **(12, 3, 1)**. Moving the input point one unit in x exposed a two-unit discrepancy. Lean identifies the incorrect dependency in both cases.

This project checks short windows from SQLite-backed rosbag2 recordings and ROS 2 MCAP files. It includes a reproducible experiment, a local pair exporter and a repair tool that writes a fresh MCAP and proves a relation between the original and restored recordings. All recordings use synthetic data. Nothing in this project sends commands to a robot.

## Run the five cases

Use the pinned Lean 4.35 toolchain and Python 3.10+ with the standard library. Lake has no third-party dependencies.

```sh
lake build
python3 -S scripts/verify.py examples/baseline.json
python3 -S scripts/verify.py examples/good.json
python3 -S scripts/verify.py examples/alternate.json

# Each of these returns 1 with a kernel-checked rejection
python3 -S scripts/verify.py examples/bad.json
python3 -S scripts/verify.py examples/drift.json
```

| Case | SQLite index after timestamp | Delivery of rows 5–7 | Parent of 6 | Expected / observed x | Exit |
|---|---|---|---:|---:|---:|
| [No ties](examples/baseline.json) | Topic ascending | 5, 6, 7 | 5 | 12 / 12 | 0 |
| [Original index](examples/good.json) | No extra column | 5, 6, 7 | 5 | 12 / 12 | 0 |
| [Independent swap](examples/alternate.json) | Topic descending | 5, 7, 6 | 5 | 12 / 12 | 0 |
| [Hidden stale transform](examples/bad.json) | Topic ascending | 6, 7, 5 | 1 | 12 / 12 | 1 |
| [Probe with x increased by one](examples/drift.json) | Topic ascending | 6, 7, 5 | 1 | 11 / 13 | 1 |

The three central trials share exactly the same eight source packets, including 560 CDR bytes. In all three, the five reconstructed point coordinates match by point id. In the hidden failure, even the **ordered** point readings, receive times, complete transform substream and complete point substream match the accepted original. [The kernel proof](tests/observations.lean.in) rules out any classifier using only those observations and the source.

## What went wrong

The application uses each sensor's most recently delivered transform into `map`. Source order is SQLite `(messages.timestamp, messages.id)`. A bridge carries the source row id in the [MCAP sequence field](https://mcap.dev/spec#message-op0x05). This tie-break and global id convention are explicit requirements of this application.

At receive time **1700000000000000105 ns**, the source records these events in order.

| Row | Topic | Meaning |
|---:|---|---|
| 5 | `/tf` | Replace the front sensor's translation (10, 0, 0) with translation (14, 6, 0) and a half turn around Z. |
| 6 | `/lidar_front/points` | Transform point (2, 3, 1) using row 5. |
| 7 | `/lidar_rear/points` | Transform a rear point using row 2. |

The [pinned rosbags query](https://gitlab.com/ternaris/rosbags/-/blob/v0.11.11/src/rosbags/rosbag2/storage_sqlite3.py#L365-395) orders by timestamp. [SQLite leaves exact ties unspecified](https://sqlite.org/lang_select.html#orderby). The experiment changes an index only on newly generated, disposable databases. The bridge copies the actual iterator order to MCAP. A topic-id tie-break can deliver row 6 before 5. This exposes an assumption in the bridge. The experiment is separate from the [equal-timestamp playback report in rosbag2](https://github.com/ros2/rosbag2/issues/2173).

For row 6 the old transformation gives (10 + 2, 3, 1) and the new one gives (14 − 2, 6 − 3, 1). Both are correct arithmetic. Only the second uses the intended transform. Row 7 can move across the front events freely.

## Certificates and diagnostics

```sh
work=$(mktemp -d)
python3 -S scripts/verify.py examples/good.json --write "$work/Good.lean"
python3 -S scripts/verify.py examples/good.json --verify "$work/Good.lean"
# Rejection certificates retain exit 1
python3 -S scripts/verify.py examples/bad.json --write "$work/Bad.lean"
python3 -S scripts/verify.py examples/bad.json --verify "$work/Bad.lean"
```

Exit 0 denotes acceptance, 1 a proved violation and 2 an input, tool or certificate error. `verified=true` confirms kernel replay for either 0 or 1. The [CLI](scripts/verify.py) binds the exact input bytes with SHA-256, regenerates the typed proof from local code and compares a supplied certificate byte for byte. It only executes the regenerated Lean source with `--trust=0`. The digest gives no evidence of producer identity.

For the hidden failure, `transport`, `timely`, `consumerMatches` and `valuesMatch` all pass. The sole conflict reports `point=6`, `expected=5`, `applied=1`, with both world positions. A failed transport check suppresses downstream diagnostics. [The format guide](FORMAT.md) defines each field and the bounded profile.

## Reproduce the storage experiment

The [recorder](scripts/capture.py) uses [rosbags 0.11.11](https://pypi.org/project/rosbags/0.11.11/) and ROS 2 Jazzy types. It reads source rows directly with APSW and decodes them with rosbags. A separate path feeds the real rosbag2 reader into [MCAP 1.7.0](https://pypi.org/project/mcap/1.7.0/). The [MCAP ROS 2 decoder](https://pypi.org/project/mcap-ros2-support/0.7.0/) reads that file. A local NumPy consumer applies quaternion rotation matrices in delivery order. The synthetic test has no ROS installation or network dependency after setup.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
work=$(mktemp -d)
.venv/bin/python scripts/capture.py "$work/fresh"
for name in baseline good alternate bad drift; do
  cmp "examples/$name.json" "$work/fresh/$name.json"
done
.venv/bin/python scripts/capture.py --keep "$work/run"
```

Tested with CPython 3.13.2 and APSW's SQLite 3.55.0 on Linux x86-64. A different query plan can change an unspecified tie order. The byte comparisons are intentional regression checks. [The live suite](tests/live.py) also reads the MCAP files with the independent rosbags backend.

## Audit and repair a pair

Use trusted local files matching the [bridge convention](FORMAT.md). The following commands run on the retained examples.

```sh
bags="$work/run/bags"
.venv/bin/python scripts/capture.py --pair "$bags"/bad/*.db3 "$bags/bad.mcap" "$work/pair.json"
python3 -S scripts/verify.py "$work/pair.json"  # expected exit 1
.venv/bin/python scripts/repair.py "$bags"/bad/*.db3 "$bags/bad.mcap" "$work/fixed"
cmp examples/good.json "$work/fixed/after.json"
python3 -S scripts/verify.py "$work/fixed/after.json" --verify "$work/fixed/after.lean"
```

[Repair](scripts/repair.py) requires intact transport evidence, an indexed message-only MCAP and a fresh destination. It copies actual candidate messages, sorting by log time and source id without changing timestamps or payloads. It reads the new file through the consumer, verifies both records and checks a joint [sorting and readback proof](ROSBag/Repair.lean) before exporting `restored.mcap`, before/after JSON, individual certificates and `repair.lean`. It leaves both inputs intact. In the visible probe, the resulting x returns to 11. Arbitrary sequence counters, missing transforms and mismatched payloads require investigation outside this procedure.

## What Lean proves

For every typed record, [`sound` and `complete`](ROSBag/Policy.lean) establish equivalence between the executable verdict and `Valid`. Every source point must have the same last preceding transform in both histories, with a header time no later than the point's. Its recorded output must equal the geometric action of that transform. Every recorded reading is explained by a unique source point and pose. Source row ids are unique, the entire packet multiset is preserved and replay receive times are nondecreasing.

| File | Additional results |
|---|---|
| [Wire](ROSBag/Wire.lean) | Re-encode each supported CDR message. `bits_exact` proves exact recovery of integer coordinates from the modeled binary64 bits. |
| [Association](ROSBag/Association.lean) | Reverse lookup equals an explicit interval witness with no intervening transform for that sensor. `world_collision` characterizes all points hiding this pose change. |
| [Audit](ROSBag/Audit.lean) | `diagnostic_iff` characterizes the verdict, `conservation` preserves outputs with parent ids and `swap_independent` permits tied events on distinct sensors to commute. |
| [Repair](ROSBag/Repair.lean) | Sorting an intact delivery by receive time and source id restores the source. If source poses exist and are timely, a matching rerun is valid. |

Run `scripts/check.sh` offline, or `PYTHON=.venv/bin/python scripts/check.sh --framework` for the full suite. Tests cover all six permutations of the tied events, 23 other invalid traces, the packet-count and numeric boundaries, proof tampering, axiom inspection and two end-to-end repairs.

**Scope.** Lean checks the supplied trace. File extraction, topic validation, completeness of evidence and faithfulness of the local consumer remain trusted. The proof covers direct single-transform messages, integral coordinates and two exact orientations. Interpolating tf2 trees, DDS scheduling, sensor accuracy, general CDR layouts, whole-file equivalence and physical safety are outside the claim.
