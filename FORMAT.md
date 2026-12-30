# rosbag-tf-v1 record format

The JSON input describes a closed replay window. A window starts with empty consumer state. Include the preceding transform for each sensor that contributes a point. A valid record contains at least one point. All times are integers in nanoseconds. The JSON decoder accepts UTF-8, requires exactly the named fields and rejects duplicate object keys, floats, nonfinite numbers and booleans in integer positions. File size is bounded at 4 MiB.

## Three observations

The root has four fields. `schema` must be `"rosbag-tf-v1"`. Each remaining field is an array of up to 32 entries.

| Field | Source |
|---|---|
| `source` | SQLite messages joined to topics, read directly with APSW in ascending `(messages.timestamp, messages.id)` order. The sampler decodes CDR using the rosbags Jazzy typestore. |
| `replay` | ROS 2 MCAP messages in `mcap.reader` log-time delivery order. The MCAP ROS 2 decoder uses embedded message definitions. |
| `readings` | Results from the local consumer in actual delivery order. For a point with no prior transform the consumer emits no result, making the trace invalid. |

Both streams have the same packet schema. The [exporter](scripts/capture.py) checks topic and frame naming before producing the following data.

| Key | JSON value |
|---|---|
| `row` | Integer 1 through 2³² − 1, unique source id. The bridge writes this id into the MCAP sequence field. |
| `received` | Integer 0 through 2⁶³ − 1. The bridge uses the SQLite timestamp as both MCAP log time and publish time. |
| `stamp` | Nonnegative ROS header time below 2³¹ × 10⁹. Seconds and nanoseconds are recovered by Euclidean division by 10⁹. |
| `sensor` | ASCII identifier matching `[a-zA-Z][a-zA-Z0-9_]{0,31}`, excluding `map`. |
| `kind` | One of `point`, `shift`, `half`. |
| `xyz` | Array of three integer coordinates in [−2²⁰, 2²⁰]. A point carries local coordinates. A transform carries its translation. |
| `cdr` | Complete serialized payload, lowercase hex, 4 to 200 bytes and a whole number of 32-bit words. |

A reading contains the two positive 32-bit ids `point` and `calibration`, plus a three-element integer `xyz` array in [−2²¹, 2²¹]. For example, the following actual reading from [the hidden failure](examples/bad.json) names an outdated transform despite recording the intended world coordinates.

```json
{"point": 6, "calibration": 1, "xyz": [12, 3, 1]}
```

## Supported messages and bridge

* A point comes from the topic `/<sensor>/points` with schema `geometry_msgs/msg/PointStamped`. Its `header.frame_id` is the sensor name.
* A transform comes from `/tf` with schema `tf2_msgs/msg/TFMessage`. It holds exactly one `TransformStamped` with parent `map` and child `sensor`. Quaternion order is (x, y, z, w). A shift uses (0, 0, 0, 1) and a half turn uses (0, 0, 1, 0).
* Fixtures use a single version-9 SQLite bag and an [MCAP ROS 2 profile](https://mcap.dev/spec/registry#ros2) with `ros2msg` schemas, `cdr` encoding, type hashes and empty offered QoS profiles. The export path requires the QoS metadata key and equal log and publish times. It does not certify metadata, type hashes or transport QoS. The fixture bridge recovers a row id by matching a unique (topic id, timestamp, raw CDR) tuple. The real-file pair path reads the MCAP sequence directly.
* The MCAP [sequence number](https://mcap.dev/spec#message-op0x05) convention matters. If the recorder assigns independent per-channel counters, first establish an external mapping to original source identities. The checker assumes these identities are supplied faithfully.

## Wire binding

Lean receives the sensor as an ASCII byte list and the complete CDR payload as little-endian 32-bit words. [The model](ROSBag/Wire.lean) reconstructs the canonical bytes from each source packet's fields. The [independent Python implementation](scripts/model.py) uses `struct.pack` for its preflight check.

1. The little-endian CDR encapsulation is `00 01 00 00`. Alignment starts immediately after it.
2. A TF payload starts with a 32-bit sequence length of one. The header contains signed seconds and unsigned nanoseconds in 32-bit fields. Strings have a 32-bit byte count including the trailing NUL, followed by the bytes and NUL. A transform includes the parent name before the child name.
3. Use zero padding to each alignment boundary, including the 8-byte boundary before the xyz doubles. Each coordinate and quaternion component occupies one little-endian IEEE binary64 field. Zero must be positive zero. Noncanonical padding, negative zero or a different encapsulation can therefore fail even if an upstream decoder accepts them.
4. The executable transport check requires a permutation of whole packets, including the CDR words. This extends canonicality to every replay packet. The proof operates on the supplied words and the modeled layout. It does not establish that any upstream parser conforms to the complete CDR standard.

## Decision

The [semantic specification](ROSBag/Policy.lean) relates two histories. For every source point p there must exist a common transform q. In each history the order is an arbitrary prefix, q, an interval containing no transform of p's sensor, p, and an arbitrary suffix. The transform's header stamp must be at most the point's header stamp. For translation d and local point (x, y, z), the world value is d + (x, y, z) for a shift or d + (−x, −y, z) for a half turn. A matching reading must identify both p and q. Reading ids must match the replay's point ids in order.

The CLI emits `transport` for every well-formed record. This checks source ordering, unique ids, canonical packets, nonempty point coverage, multiset equality and nondecreasing receive times in the replay. If this passes, it also reports the following kernel-checked facts.

| Field | Meaning |
|---|---|
| `timely` | Each point has a preceding transform in both histories with an allowed header time. |
| `consumerMatches` | The entire ordered result stream, including point and transform ids, agrees with replay computation. |
| `valuesMatch` | The multiset of (point id, world coordinates) equals the source predictions. This discards pose identity. |
| `conflicts` | In source point order, each differing pair of present parent ids and their two predicted world coordinates. Missing parents fail `timely`. |

[`diagnostic_iff`](ROSBag/Audit.lean) proves that transport, timely poses, a matching consumer and an empty conflict list are jointly necessary and sufficient. `valuesMatch` is a consequence of acceptance. Even a true value cannot rule out the hidden failure.

## Repair boundary

Use the [repair tool](scripts/repair.py) only with a trusted local pair in this profile and an indexed, message-only MCAP with statistics. It rejects reported attachments and file metadata records. It rewrites channel and schema registrations, message order, compression and indexes in a new file. For the supported data it preserves message payloads, timestamps, channel metadata and ids carried in the sequence fields. Chunk boundaries and container-level byte identity are outside the proof.

The tool reproduces the consumer on the new file and requires a verified acceptance. The joint proof binds the new source to the original source, identifies the new replay with Lean's sorted original replay and derives validity from the original transport proof, source pose availability and the observed rerun. File IO, producer authenticity, the Python exporter's interpretation of the two files and complete capture remain trust assumptions. The 32-entry bound applies to the JSON verifier. It does not limit the resources used by upstream file readers on arbitrary input.
