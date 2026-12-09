"""Logic Quick Sampler preset (.pst) -> Logic Sampler instrument (.exs).

A Quick Sampler preset is a Logic plug-in settings file wrapping a complete
Sampler-engine instrument: Quick Sampler is a front end over the same engine.

  0x00  u32   total file size
  0x04  u16   version major (2), u16 version minor (1)
  0x08  u32   flat-parameter count N
  0x0c  4cc   'MELC'    0x10  'PMAS'    0x14  'TRRP'
  0x18        zero padding up to 0x58
  0x58  body: N == 0 -> a complete EXS instrument (zones, groups, sample, params)
              N  > 0 -> N x (u32 EXS param id, i32 value): no sample is loaded

Quick Sampler keeps every mode in the instrument at once, as groups (Classic,
OneShot, Slicer, History, ...). The active mode is the one group left un-muted;
'History' holds previously loaded samples. A "Disabled Slice" -- and the Slicer's
parent zone -- has velocity range 0-0, which can never trigger. So the conversion
keeps only REACHABLE zones (un-muted group, velocity ceiling >= 1) and drops the
groups and samples that leaves unused. Everything kept is written unchanged: the
parameters ARE Sampler-engine parameters, including Quick Sampler's fixed
modulation layout (slot 1 Env 2 -> Filter Cutoff, slot 2 Env 3 -> Pitch, LFO 1
in slot 3, LFO 2 in slot 5, user slots from 7) and its polyphony -- many presets
are deliberately mono (polyphony 1), so it is not altered.

The converted instrument plays the same audio file Quick Sampler uses; no audio
is copied.

Usage:
    python3 quicksampler.py <preset.pst | folder> <output_folder> [--keep-all-modes]
"""
import argparse
import contextlib
import io
import os
import struct
import sys
import tempfile

import exsfile

HEADER_SIZE = 0x58
MAGIC = (b"MELC", b"PMAS", b"TRRP")

# Where Logic keeps Quick Sampler presets.
FACTORY_PRESETS = "/Library/Application Support/Logic/Plug-In Settings/Quick Sampler"
USER_PRESETS = os.path.expanduser("~/Music/Audio Music Apps/Plug-In Settings/Quick Sampler")


class NoSampleError(ValueError):
    """The preset stores parameters only -- no sample was loaded in Quick Sampler."""


def read_header(data):
    if len(data) < HEADER_SIZE or tuple(data[12 + 4 * i:16 + 4 * i] for i in range(3)) != MAGIC:
        raise ValueError("not a Quick Sampler preset (missing MELC/PMAS/TRRP)")
    total, vmaj, vmin, nflat = struct.unpack_from("<IHHI", data, 0)
    return {"size": total, "version": (vmaj, vmin), "flat_params": nflat}


def read_pst(path):
    """Return (header, EXSInstrument). Raises NoSampleError for parameter-only presets."""
    data = open(path, "rb").read()
    hdr = read_header(data)
    if hdr["flat_params"]:
        raise NoSampleError(f"{os.path.basename(path)}: no sample loaded "
                            f"({hdr['flat_params']} parameters only)")
    fd, tmp = tempfile.mkstemp(suffix=".exs")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data[HEADER_SIZE:])
        with contextlib.redirect_stdout(io.StringIO()):
            inst = exsfile.read_exsfile(tmp)
    finally:
        os.unlink(tmp)
    return hdr, inst


def _reachable(inst, z):
    g = inst.groups[z.Group] if 0 <= z.Group < len(inst.groups) else None
    if g is not None and g.mute:
        return False                       # an inactive mode, or History
    return z.HighestVelocity >= 1          # 0-0 = Disabled Slice / Slicer parent zone


def active_mode(inst):
    names = {inst.groups[z.Group].Name for z in inst.zones
             if _reachable(inst, z) and 0 <= z.Group < len(inst.groups)}
    return ", ".join(sorted(names)) or "?"


def clean(inst):
    """Keep only reachable zones, then drop the groups and samples left unused."""
    zones = [z for z in inst.zones if _reachable(inst, z)]
    gkeep = sorted({z.Group for z in zones if z.Group >= 0})
    skeep = sorted({z.FileName for z in zones})
    gmap = {old: new for new, old in enumerate(gkeep)}
    smap = {old: new for new, old in enumerate(skeep)}
    groups = [inst.groups[i] for i in gkeep]
    for g in groups:                       # round-robin chains point at group indices
        c = getattr(g, "SelByGroupCycle", -1)
        if c is not None and c >= 0:
            g.SelByGroupCycle = gmap.get(c, -1)
    for n, z in enumerate(zones):
        z.Group = gmap.get(z.Group, -1)
        z.FileName = smap[z.FileName]
        z.id = n
    removed = (len(inst.zones) - len(zones), len(inst.groups) - len(groups),
               len(inst.samples) - len(skeep))
    inst.zones, inst.groups = zones, groups
    inst.samples = [inst.samples[i] for i in skeep]
    # (the writer keeps the instrument chunk's zone/group/sample counts in step)
    return removed


def convert(pst_path, out_dir, name=None, keep_all_modes=False):
    """Convert one preset. Returns (exs_path, info dict)."""
    _, inst = read_pst(pst_path)
    info = {"mode": active_mode(inst), "removed": (0, 0, 0)}
    if not keep_all_modes:
        info["removed"] = clean(inst)
    name = name or os.path.splitext(os.path.basename(pst_path))[0]
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, name + ".exs")
    inst.name = name
    inst.pathname = out
    with contextlib.redirect_stdout(io.StringIO()):
        # zones/groups go through the field overlay so the re-indexed group and
        # sample numbers are written; the parameter block is kept byte-identical.
        exsfile.write_exsfile(inst, out, original_param_data=True)
    missing = [s.filename for s in inst.samples
               if not os.path.exists(os.path.join(s.folder or "", s.filename or ""))]
    info.update(zones=len(inst.zones), groups=len(inst.groups),
                samples=len(inst.samples), missing_samples=missing)
    return out, info


def convert_tree(src, out_root, **kw):
    """Convert a preset or a folder of presets, mirroring subfolders under out_root."""
    paths = [src] if src.lower().endswith(".pst") else [
        os.path.join(dp, f) for dp, _, fs in os.walk(src) for f in sorted(fs)
        if f.lower().endswith(".pst")]
    base = src if os.path.isdir(src) else os.path.dirname(src)
    results = []
    for p in paths:
        rel = os.path.relpath(os.path.dirname(p), base)
        out_dir = out_root if rel == "." else os.path.join(out_root, rel)
        try:
            results.append((p, *convert(p, out_dir, **kw), None))
        except NoSampleError as e:
            results.append((p, None, None, f"skipped: {e}"))
        except Exception as e:
            results.append((p, None, None, f"FAILED: {type(e).__name__}: {e}"))
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Convert Logic Quick Sampler presets (.pst) to Sampler instruments (.exs).")
    ap.add_argument("source", help="a .pst preset, or a folder searched recursively for them")
    ap.add_argument("output", help="output folder (a source folder's subfolders are mirrored)")
    ap.add_argument("--keep-all-modes", action="store_true",
                    help="write every mode group and the History samples as stored, instead "
                         "of only the zones that can sound")
    args = ap.parse_args(argv)
    if not os.path.exists(args.source):
        ap.error(f"no such preset or folder: {args.source}")

    res = convert_tree(args.source, args.output, keep_all_modes=args.keep_all_modes)
    ok = [r for r in res if r[1]]
    for p, out, info, err in res:
        if err:
            print(f"   {os.path.basename(p)}: {err}")
        else:
            z, g, s = info["removed"]
            print(f"   {os.path.basename(out):40} mode={info['mode']:8} "
                  f"zones={info['zones']:3} groups={info['groups']} "
                  f"(removed {z} zones / {g} groups / {s} samples)"
                  + (f"  MISSING {info['missing_samples']}" if info["missing_samples"] else ""))
    print(f"\n{len(ok)}/{len(res)} converted")
    return 1 if any(err and err.startswith("FAILED") for _, _, _, err in res) else 0


if __name__ == "__main__":
    sys.exit(main())
