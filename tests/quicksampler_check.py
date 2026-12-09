"""Regression check for quicksampler.py (Quick Sampler preset -> Sampler instrument).

Usage:
    python3 tests/quicksampler_check.py [preset.pst | preset folder ...]

With no arguments it checks Logic's factory and user Quick Sampler preset folders.
Every preset is converted into a temporary folder and the result is compared with
its source preset:
  - the parameter block is byte-identical;
  - the instrument holds exactly the source's playable zones (un-muted group,
    velocity ceiling >= 1), in order, every field identical apart from the
    re-numbered zone / group / sample indices;
  - each zone keeps its group (by name) and its audio file (same folder and name);
  - each kept group is field-identical (apart from re-numbered round-robin links);
  - the instrument chunk's zone / group / sample / parameter-block counts are right.
Presets with no sample loaded (parameters only) are counted as skipped, not failed.
Exit status is 1 if any preset fails.
"""
import contextlib
import io
import os
import struct
import sys
import tempfile

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG)

import exsfile        # noqa: E402
import quicksampler   # noqa: E402

# Indices the conversion re-numbers; everything else must survive unchanged.
REINDEXED = {"Group", "FileName", "id", "SelByGroupCycle"}


def _fields(obj):
    return {k: v for k, v in vars(obj).items()
            if k not in REINDEXED and not isinstance(v, (bytes, bytearray))}


def _playable(inst, z):
    """Independent statement of which zones Quick Sampler can sound."""
    group = inst.groups[z.Group] if 0 <= z.Group < len(inst.groups) else None
    return not (group is not None and group.mute) and z.HighestVelocity >= 1


def _group_name(inst, index):
    return inst.groups[index].Name if 0 <= index < len(inst.groups) else None


def check_one(pst_path, exs_path):
    """Return a list of problems with one conversion (empty list = pass)."""
    _, src = quicksampler.read_pst(pst_path)
    with contextlib.redirect_stdout(io.StringIO()):
        out = exsfile.read_exsfile(exs_path)
    problems = []

    if out.param_data != src.param_data:
        problems.append("parameter block differs from the preset")

    keep = [z for z in src.zones if _playable(src, z)]
    if len(out.zones) != len(keep):
        problems.append(f"{len(out.zones)} zones, expected {len(keep)}")
    for a, b in zip(out.zones, keep):
        fa, fb = _fields(a), _fields(b)
        diff = sorted(k for k in fb if fa.get(k) != fb[k])
        if diff:
            problems.append(f"zone '{b.Name}': fields differ {diff[:5]}")
        if _group_name(out, a.Group) != _group_name(src, b.Group):
            problems.append(f"zone '{b.Name}': moved to another group")
        sa, sb = out.samples[a.FileName], src.samples[b.FileName]
        if (sa.folder, sa.filename) != (sb.folder, sb.filename):
            problems.append(f"zone '{b.Name}': points at another audio file")

    used = sorted({z.Group for z in keep if z.Group >= 0})
    if len(out.groups) != len(used):
        problems.append(f"{len(out.groups)} groups, expected {len(used)}")
    for ga, index in zip(out.groups, used):
        fa, fb = _fields(ga), _fields(src.groups[index])
        diff = sorted(k for k in fb if fa.get(k) != fb[k])
        if diff:
            problems.append(f"group '{src.groups[index].Name}': fields differ {diff[:5]}")

    with open(exs_path, "rb") as fh:
        raw = fh.read(exsfile._COUNTS_OFFSET + 16)
    counts = struct.unpack_from("<IIII", raw, exsfile._COUNTS_OFFSET)
    expected = (len(out.zones), len(out.groups), len(out.samples),
                1 if out.param_data else 0)
    if counts != expected:
        problems.append(f"instrument chunk counts {counts}, expected {expected}")
    return problems


def main(paths):
    if not paths:
        paths = [p for p in (quicksampler.FACTORY_PRESETS, quicksampler.USER_PRESETS)
                 if os.path.isdir(p)]
    if not paths:
        print("No Quick Sampler presets found; nothing to check.")
        return 0

    passed = failed = skipped = 0
    missing = []
    with tempfile.TemporaryDirectory() as tmp:
        for n, src in enumerate(paths):
            for pst, exs, info, err in quicksampler.convert_tree(src, os.path.join(tmp, str(n))):
                if err and err.startswith("skipped"):
                    skipped += 1
                    continue
                if err:
                    failed += 1
                    print(f"FAIL  {pst}\n      {err}")
                    continue
                problems = check_one(pst, exs)
                if problems:
                    failed += 1
                    print(f"FAIL  {pst}")
                    for p in problems:
                        print(f"      {p}")
                else:
                    passed += 1
                missing += info["missing_samples"]

    print(f"{passed} passed, {failed} failed, {skipped} skipped (no sample loaded)")
    if missing:
        print(f"note: {len(missing)} referenced audio file(s) are not on this machine")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
