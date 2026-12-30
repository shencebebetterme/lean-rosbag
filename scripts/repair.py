"""Restore a message-only MCAP from a verified bridge pair, then prove the readback."""
from __future__ import annotations

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from mcap.reader import make_reader
from mcap.writer import CompressionType, Writer

from capture import check_runtime, observe
from verify import ROOT, replay, require


def rewrite(candidate, destination):
    # Copy the candidate's actual wire data. The database is not a payload source.
    with candidate.open("rb") as handle, destination.open("xb") as out:
        reader = make_reader(handle, validate_crcs=True)
        summary = reader.get_summary()
        require(summary and summary.statistics, "repair requires an indexed MCAP with statistics")
        stats = summary.statistics
        require(stats.attachment_count == stats.metadata_count == 0, "message-only recording required")
        writer = Writer(out, compression=CompressionType.NONE, enable_data_crcs=True)
        writer.start(profile="ros2")
        schemas = {k: writer.register_schema(s.name, s.encoding, s.data) for k, s in summary.schemas.items()}
        channels = {k: writer.register_channel(c.topic, c.message_encoding, schemas[c.schema_id], c.metadata)
                    for k, c in summary.channels.items()}
        messages = [m for _, _, m in reader.iter_messages(log_time_order=False)]
        require(len(messages) == stats.message_count, "incomplete summary")
        for m in sorted(messages, key=lambda m: (m.log_time, m.sequence)):
            writer.add_message(channel_id=channels[m.channel_id], log_time=m.log_time, data=m.data,
                               publish_time=m.publish_time, sequence=m.sequence)
        writer.finish()


def evidence(database, candidate, work, name):
    doc = observe(database, candidate)
    data = (json.dumps(doc, indent=2) + "\n").encode()
    report, proof = replay(data)
    (work / (name + ".json")).write_bytes(data)
    (work / (name + ".lean")).write_bytes(proof)
    return report, proof.decode()


def joined(original, restored):
    def scope(source, name):
        body = source.replace("import ROSBag\n", "")
        return body.replace("namespace Replay", "namespace " + name).replace("end Replay", "end " + name)

    return "import ROSBag\n\n" + scope(original, "Before") + scope(restored, "After") + """

namespace Repair

theorem sameSource : After.sample.source = Before.sample.source := by decide +kernel

theorem sorted : After.sample = Before.sample.restored After.sample.readings := by
  have tr : Before.sample.Transport := of_decide_eq_true Before.transport
  rw [ROSBag.Trace.restored, ROSBag.restore_source tr]
  decide +kernel

theorem certified : ROSBag.Valid After.sample := by
  have tr : Before.sample.Transport := of_decide_eq_true Before.transport
  have fresh : ROSBag.fresh Before.sample.source = true := by decide +kernel
  have rerun : (Before.sample.restored After.sample.readings).consumerMatches = true := by
    rw [← sorted]
    exact After.consumer
  exact Eq.mpr (congrArg ROSBag.Valid sorted) (ROSBag.restore_valid tr fresh rerun)

end Repair
"""


def restore(database, candidate, output):
    require(not output.exists(), "output must be a new directory")
    with TemporaryDirectory() as temp:
        work = Path(temp)
        before, first = evidence(database, candidate, work, "before")
        require(before["transport"], "packet mismatch or invalid transport, cannot repair by reordering")
        rewrite(candidate, work / "restored.mcap")
        after, second = evidence(database, work / "restored.mcap", work, "after")
        require(after["accepted"], "source order alone cannot repair this recording")
        proof = joined(first, second).encode()
        subprocess.run(["lake", "env", "lean", "--trust=0", "-s64000", "-DwarningAsError=true", "--stdin"],
                       input=proof, cwd=ROOT, timeout=180, check=True)
        (work / "repair.lean").write_bytes(proof)
        output.mkdir()
        for name in work.iterdir():
            with (output / name.name).open("xb") as target:
                target.write(name.read_bytes())
    print(json.dumps(dict(before=before, after=after, repairVerified=True), sort_keys=True))


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path, metavar="SOURCE.db3")
    parser.add_argument("candidate", type=Path, metavar="REPLAY.mcap")
    parser.add_argument("output", type=Path, metavar="NEW_DIRECTORY")
    args = parser.parse_args()
    check_runtime()
    try:
        restore(args.source, args.candidate, args.output)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
