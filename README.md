# exstools4

Python code for reading, writing, and exporting Logic Pro **Sampler / EXS24** (`.exs`) instrument files.

## Modules

- `exsfile.py` — read/write `.exs` instruments (`read_exsfile`, `write_exsfile`). The writer can
  round-trip a parsed instrument byte-for-byte by passing the original block data through.
- `exsclasses.py` — the instrument / zone / group / sample dataclasses and their (de)serialization.
- `exsparams.py`, `sampler_param_table.py` — the Sampler parameter set: ids, names, ranges, defaults.
- `consolidate.py` — replicate Logic's **Save with Audio → Consolidated** (a single monolithic `.caf`
  holding every sample, with the instrument's zones re-pointed at frame offsets). LPCM, ALAC, or AAC.
- `set_polyphony.py` — set an instrument's polyphony (max voices), including values above the UI cap.
- `quicksampler.py` — convert Logic **Quick Sampler** presets (`.pst`) into Sampler instruments.
- `samplesearch.py`, `samplepackmenu.py`, `akais9xx.py` — sample relinking, packing, and Akai import helpers.

## Set polyphony (max voices)

Polyphony is parameter id 5, a plain per-instrument voice count. The Sampler UI only lets you *pick*
values up to its dropdown maximum (≈99), but a larger stored value is accepted as-is — this is how
Logic's Studio Piano instruments ship at 256. `set_polyphony.py` writes the value with a 2-byte
overlay, leaving the rest of the file byte-identical:

```bash
python3 set_polyphony.py "Grand Piano.exs" 256
# -> writes "Grand Piano (256 voices).exs" next to the source
```

The field is a 16-bit integer (max 32767); 256 matches Logic's own Studio Piano.

### Two separate limits

The instrument's polyphony value is only a *per-instrument* voice budget. Sampler also has an internal
voice pool that is the real ceiling on simultaneous voices, and by default it tracks the same ≈99–100.
So **raising an instrument's polyphony alone is not enough** — past ≈100 voices you also have to enlarge
the pool, which Logic governs with a hidden preference, `EXSVoiceLimit`:

```bash
# quit Logic first; the value is read once when the first Sampler loads in a session
defaults write com.apple.logic10 EXSVoiceLimit -int 999
```

`EXSVoiceLimit` ranges 16–999 (values outside that are clamped; absent ≈ 99). With it raised, a
patched high-polyphony instrument can play well past 100 voices; without it, you stay near ≈100
regardless of the value you patch in. Either way the practical limit is your CPU.

## Consolidate to a single .caf

```bash
python3 consolidate.py "Instrument.exs" ./out_dir --codec lpcm   # lpcm (default) | alac | aac
```

`lpcm` matches Logic's interactive "Save with Audio → Consolidated" byte layout; `alac` is
lossless (frame-exact, 0 priming); `aac` is lossy but stays frame-accurate because CoreAudio
trims the encoder priming via the CAF `pakt` chunk.

### AAC bitrate modes

```bash
# true VBR at quality 64 -- what Logic's "VBR 64" consolidation produces
python3 consolidate.py "Instrument.exs" ./out --codec aac --aac-mode vbr --aac-quality 64

# constant / average / constrained-variable, driven by a total bitrate
python3 consolidate.py "Instrument.exs" ./out --codec aac --aac-mode cbr --aac-bitrate 256000
python3 consolidate.py "Instrument.exs" ./out --codec aac --aac-mode abr --aac-bitrate 256000
python3 consolidate.py "Instrument.exs" ./out --codec aac --aac-mode vbr_constrained --aac-bitrate 256000
```

- `--aac-mode` — `cbr`, `abr`, `vbr_constrained`, or `vbr`. Omit it for afconvert's own
  default (ABR ≈128 kbit/s on stereo).
- `--aac-bitrate` — bits/sec **total across channels** (256000 ≈ 128k per channel on stereo).
  Used by `cbr` / `abr` / `vbr_constrained`.
- `--aac-quality` — 0–127, only for `--aac-mode vbr` (default 64).

**Safety:** at too low a bitrate or quality, CoreAudio silently resamples (e.g. 44100 → 32000 Hz),
which would invalidate every zone's frame offset. That is detected after encoding and refused
with an explanatory error rather than written out, so a consolidated instrument can never be
silently corrupted — raise the bitrate/quality, or use `alac`/`lpcm`.

## Convert Quick Sampler presets

```bash
# every factory preset, keeping the folder structure
python3 quicksampler.py "/Library/Application Support/Logic/Plug-In Settings/Quick Sampler" ./out

# a single preset (your own are in ~/Music/Audio Music Apps/Plug-In Settings/Quick Sampler)
python3 quicksampler.py "My Preset.pst" ./out
```

A Quick Sampler preset already holds a complete Sampler instrument (Quick Sampler is a front end
over the same engine), so nothing has to be translated. The converter keeps everything that can
sound exactly as stored, and drops what Quick Sampler stores but never plays:

- the modes you aren't using (every mode is stored side by side; only the selected one is un-muted),
- the History of previously loaded samples,
- disabled slices (velocity range 0–0).

The parameter block is copied byte-for-byte, so Quick Sampler's fixed modulation routings and its
polyphony carry over (many presets are deliberately mono). The instrument plays the same audio file
Quick Sampler uses; no audio is copied. Presets with no sample loaded are skipped, and
`--keep-all-modes` writes every mode and History sample as stored.

`tests/quicksampler_check.py` converts every preset it finds and checks each result against its source.
