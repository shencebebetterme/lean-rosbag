"""Write/read a set of disposable ROS 2 bags, or audit one local DB3/MCAP pair."""
from __future__ import annotations

from argparse import ArgumentParser
from importlib.metadata import version
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import apsw
from mcap.reader import make_reader
from mcap.writer import CompressionType, Writer as McapWriter
from mcap_ros2.decoder import DecoderFactory
import numpy as np
from rosbags.rosbag2 import Reader, Writer
from rosbags.typesys import Stores, get_typestore

from model import validate
from verify import require

STORE = get_typestore(Stores.ROS2_JAZZY)
TYPES = STORE.types
POINT = "geometry_msgs/msg/PointStamped"
TF = "tf2_msgs/msg/TFMessage"
SECOND = 1_700_000_000
FRONT, REAR = "lidar_front", "lidar_rear"
# The experiment changes ONLY a timestamp index in the newly created fixtures.
CASES = {"baseline": "ASC", "good": None, "alternate": "DESC", "bad": "ASC", "drift": "ASC"}


def check_runtime():
    for line in Path(__file__).parents[1].joinpath("requirements.txt").read_text().splitlines():
        name, pinned = line.split("==")
        require(version(name) == pinned, f"expected {line}")


def make_event(index, sensor, kind, xyz):
    stamp = TYPES["builtin_interfaces/msg/Time"](SECOND, index)
    header = TYPES["std_msgs/msg/Header"]
    if kind == "point":
        point = TYPES["geometry_msgs/msg/Point"](*map(float, xyz))
        return TYPES[POINT](header(stamp, sensor), point)
    translation = TYPES["geometry_msgs/msg/Vector3"](*map(float, xyz))
    rotation = TYPES["geometry_msgs/msg/Quaternion"](0., 0., float(kind == "half"), float(kind == "shift"))
    transform = TYPES["geometry_msgs/msg/Transform"](translation, rotation)
    return TYPES[TF]([TYPES["geometry_msgs/msg/TransformStamped"](header(stamp, "map"), sensor, transform)])


def write_fixture(root, case):
    experiment = [
        (1, FRONT, "shift", (10, 0, 0)),
        (2, REAR, "shift", (-5, 2, 1)),
        (3, FRONT, "point", (9, 4, 7)),
        (4, REAR, "point", (1, 2, 3)),
        (5, FRONT, "half", (14, 6, 0)),
        (5, FRONT, "point", (3 if case == "drift" else 2, 3, 1)),
        (5, REAR, "point", (7, 8, 9)),
        (6, FRONT, "point", (7, -1, 2)),
    ]
    with Writer(root, version=9) as writer:
        points = {s: writer.add_connection(f"/{s}/points", POINT, typestore=STORE) for s in (FRONT, REAR)}
        transforms = writer.add_connection("/tf", TF, typestore=STORE)
        for index, (offset, sensor, kind, xyz) in enumerate(experiment, 1):
            item = make_event(index, sensor, kind, xyz)
            timestamp = SECOND * 10**9 + 100 + (index if case == "baseline" else offset)
            writer.write(points[sensor] if kind == "point" else transforms,
                         timestamp, STORE.serialize_cdr(item, item.__msgtype__))
    (database,) = root.glob("*.db3")
    direction = CASES[case]
    if direction is not None:
        with apsw.Connection(str(database)) as db:
            db.execute("DROP INDEX timestamp_idx")
            db.execute("CREATE INDEX timestamp_idx ON messages (timestamp, topic_id " + direction + ")")
    return database


def source_rows(database):
    """Independent source order, including an explicit row-id tie-break."""
    with apsw.Connection(str(database), flags=apsw.SQLITE_OPEN_READONLY) as db:
        rows = list(db.execute("""
            SELECT m.id, m.topic_id, t.name, t.type, m.timestamp, m.data, t.serialization_format
            FROM messages m LEFT JOIN topics t ON m.topic_id = t.id ORDER BY m.timestamp, m.id
        """))
        require(all(r[-1] == "cdr" for r in rows), "non-CDR or unresolved topic")
        return [r[:-1] for r in rows]


def bridge(database, candidate):
    """Copy the actual rosbags reader stream, carrying DB ids in MCAP sequence."""
    rows = source_rows(database)
    identity = {(topic, time, cdr): row for row, topic, _, _, time, cdr in rows}
    require(len(identity) == len(rows), "ambiguous DB source for bridge")
    with Reader(database.parent) as reader, candidate.open("xb") as out:
        writer = McapWriter(out, compression=CompressionType.NONE, enable_data_crcs=True)
        writer.start(profile="ros2")
        channels = {}
        for conn in reader.connections:
            definition = STORE.generate_msgdef(conn.msgtype, ros_version=2)[0].encode()
            schema = writer.register_schema(name=conn.msgtype, encoding="ros2msg", data=definition)
            channels[conn.id] = writer.register_channel(
                topic=conn.topic, message_encoding="cdr", schema_id=schema,
                metadata={"offered_qos_profiles": "[]", "type_description_hash": conn.digest})
        # No tie sorting here. Relying on this iteration order is the integration error.
        for conn, time, cdr in reader.messages():
            writer.add_message(channel_id=channels[conn.id], log_time=time, publish_time=time,
                               sequence=identity[conn.id, time, cdr], data=cdr)
        writer.finish()


def coords(point):
    xyz = [point.x, point.y, point.z]
    require(all(v.is_integer() for v in xyz), "non-integral coordinate")
    return list(map(int, xyz))


def packet(row, topic, schema, received, raw, decoded):
    if schema == POINT:
        stamp, sensor = decoded.header.stamp, decoded.header.frame_id
        require(topic == f"/{sensor}/points", "point topic/frame mismatch")
        kind, xyz = "point", coords(decoded.point)
    else:
        require(schema == TF and topic == "/tf" and len(decoded.transforms) == 1, "expected one TF")
        tf = decoded.transforms[0]
        require(tf.header.frame_id == "map", "expected transform into map")
        stamp, sensor = tf.header.stamp, tf.child_frame_id
        q = tf.transform.rotation
        kind = {(0, 0, 0, 1): "shift", (0, 0, 1, 0): "half"}.get((q.x, q.y, q.z, q.w))
        require(kind is not None, "unsupported rotation")
        xyz = coords(tf.transform.translation)
    require(0 <= stamp.nanosec < 10**9, "invalid nanoseconds")
    return dict(row=row, received=received, stamp=stamp.sec * 10**9 + stamp.nanosec,
                sensor=sensor, kind=kind, xyz=xyz, cdr=raw.hex())


class Consumer:
    """Small application using the last delivered pose for each sensor, no tf2 server."""
    def __init__(self):
        self.poses = {}
        self.readings = []

    def accept(self, row, decoded, schema):
        if schema == TF:
            tf = decoded.transforms[0]
            t = tf.transform.translation
            q = tf.transform.rotation
            # Unit quaternion rotation I + 2(w [q]x + [q]x²).
            cross = np.array([[0, -q.z, q.y], [q.z, 0, -q.x], [-q.y, q.x, 0]])
            rotation = np.eye(3) + 2 * (q.w * cross + cross @ cross)
            self.poses[tf.child_frame_id] = row, rotation, np.array([t.x, t.y, t.z])
        elif decoded.header.frame_id in self.poses:
            parent, rotation, translation = self.poses[decoded.header.frame_id]
            local = decoded.point
            world = rotation @ np.array([local.x, local.y, local.z]) + translation
            require(np.all(world == np.rint(world)), "non-integral world coordinates")
            self.readings.append(dict(point=row, calibration=parent, xyz=list(map(int, world))))


def observe(database, candidate):
    source = [packet(row, topic, schema, time, cdr, STORE.deserialize_cdr(cdr, schema))
              for row, _, topic, schema, time, cdr in source_rows(database)]
    replay, consumer = [], Consumer()
    with candidate.open("rb") as src:
        reader = make_reader(src, validate_crcs=True, decoder_factories=[DecoderFactory()])
        require(reader.get_header().profile == "ros2", "expected ROS 2 MCAP profile")
        for schema, channel, msg, decoded in reader.iter_decoded_messages(log_time_order=True):
            require("offered_qos_profiles" in channel.metadata, "missing ROS 2 QoS metadata")
            require(msg.publish_time == msg.log_time, "expected bridge timestamp convention")
            replay.append(packet(msg.sequence, channel.topic, schema.name, msg.log_time, msg.data, decoded))
            consumer.accept(msg.sequence, decoded, schema.name)
    doc = dict(schema="rosbag-tf-v1", source=source, replay=replay, readings=consumer.readings)
    validate(doc)
    return doc


def save(destination, doc):
    with destination.open("x", encoding="utf-8") as out:
        json.dump(doc, out, indent=2)
        out.write("\n")
    print(destination.name, [e["row"] for e in doc["replay"]],
          [(r["point"], r["calibration"]) for r in doc["readings"]])


def generate(output, bags):
    for case in CASES:
        database = write_fixture(bags / case, case)
        candidate = bags / (case + ".mcap")
        bridge(database, candidate)
        save(output / (case + ".json"), observe(database, candidate))


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path, help="new directory, or new JSON file with --pair")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--keep", action="store_true", help="also keep DB3 and MCAP files in output/bags")
    mode.add_argument("--pair", nargs=2, type=Path, metavar=("SOURCE.db3", "REPLAY.mcap"))
    args = parser.parse_args()
    try:
        check_runtime()
        if args.pair:
            save(args.output, observe(*args.pair))
        else:
            args.output.mkdir()
            if args.keep:
                bags = args.output / "bags"
                bags.mkdir()
                generate(args.output, bags)
            else:
                with TemporaryDirectory() as tmp:
                    generate(args.output, Path(tmp))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
