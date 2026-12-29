# Report JSON schema v1

Every tool writes the same machine-readable report shape. It is the single
source of truth for numbers; the text report and the Blender sidebar are only
views of it.

- Schema version: `1` (`schema_version` field, `mhw_ctc_core.REPORT_SCHEMA_VERSION`)
- Encoding: UTF-8 JSON, `\n` line endings, deterministic key order.
- File names: `<tag>_report.json` for `pp_sim.py --json`; any path for
  `pp_headless.py --json` / the add-on API.
- All lengths are centimetres (MHW space), angles degrees, times seconds.
- Not an in-game verdict: offline preview only, relative A/B comparisons.

## Top level

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | int | `1` |
| `tool` | object | `name` (`mhw-physics-preview`), `version` (string, `"2.0.0"`), `solver` (`mhw_ctc_core`), `solver_rev` (int), `mode` (`"cli"` or `"blender_addon"`) |
| `inputs` | object | see below |
| `counts` | object | `pieces`, `chains`, `colliders`, `frames`, `fps` (`fps` is always `60`) |
| `warnings` | array | `[{"code": "...", "message": "..."}]`, stable order |
| `errors` | array | same shape; empty on success |
| `pieces` | array | `[{"part": "body", "chains": 49, "colliders": 18, "verts": 12345, "skinned": true}]` (in the add-on `verts` is `null` and `skinned` is `false` — it has no mesh data) |
| `chains` | array | one entry per `.ctc` chain, see below |

### `inputs`

```json
{
  "source": "Red Rose (Oolong, baked)_test.zip",
  "source_sha256": "…64 hex or null",
  "slot": "f_equip/pl127_0000",
  "motion": {
    "source": "real",
    "file": "motions.json",
    "file_sha256": "…64 hex or null",
    "frames": 492,
    "fps": 60,
    "sequence": [[1, 60], [204, 52], [204, 52], [1, 50], [129, 55], [1, 40], [140, 53], [1, 130]]
  },
  "knobs": {"damp_scale": 0.25, "grav_scale": 1.0, "follow_scale": 1.0, "pull_scale": 1.0},
  "follow_fix": false,
  "use_ccl": true,
  "blender_version": null,
  "blender_api": null
}
```

- `source`: basename only (no machine paths). In the add-on: the `.blend` basename
  (or `"<unsaved>"`). `slot` is `null` in the add-on.
- `motion.source`: `"real"` (motions.json), `"routine"` (built-in) or `"scene"` (armature animation).
- `motion.sequence`: list of `[entry_id, frames]` for `"real"`, else `null`.
- `motion.frames`: **total simulated frames**; frame indices are `0 .. frames-1`
  (`counts.frames` repeats it). `pp_sim.py` real motions use the sequence sum
  (492 by default), routine uses 541; the add-on uses its Frames setting (492
  default, 492 for real motions).
- `inputs.follow_fix`: `false` in `pp_sim.py` unless `--follow-fix`; `true` by
  default in the add-on.
- `blender_version`: `"4.5.9"`-style string in the add-on, `null` in the CLI;
  `blender_api` is `"4.5"`-style or `null`.

### `chains[]`

```json
{
  "key": "body:ch0",
  "piece": "body",
  "chain": "ch0",
  "n": 6,
  "bones": [123, 124, 125, 126, 127, 128],
  "params": {
    "gravity": -30.0,
    "damping": 0.25,
    "follow": 0.2,
    "spring": 0.06,
    "max_bend_deg": 30.0
  },
  "metrics": {
    "swing_deg": 12.3,
    "moved_cm": 4.5,
    "inside_cm": 1.2,
    "inside_frame": 123,
    "behind_shoulder_frames": 0,
    "settle_s": 0.42,
    "face_frames": 0,
    "collision": {
      "contact_frames": 10,
      "max_push_cm": 1.5,
      "colliders": [{"index": 3, "frames": 10, "max_push_cm": 1.5}]
    }
  }
}
```

Metric definitions (same as the original `pp_sim.py` report columns):

| Metric | Meaning |
|---|---|
| `swing_deg` | peak angle between the rigid rest direction and the current root-to-tip vector |
| `moved_cm` | peak tip distance from its rigid rest target |
| `inside_cm` / `inside_frame` | peak extra depth of chain joints inside the body proxy capsules beyond the frame-0 value, and the frame it happened (frames inside the roll window are ignored when a roll window applies) |
| `behind_shoulder_frames` | frames where a front-starting tip swung behind the shoulder plane |
| `settle_s` | seconds after the settle start until tip speed stays < 5 cm/s for 0.3 s; `null` if it never settles or the metric is disabled (scene animation) |
| `face_frames` | `pp_sim.py` only: frames after frame 60 where > 8 chain-weighted vertices entered the front-of-face box while frame 60 had <= 3; computed on the full mesh every frame (independent of `--fast` / `--no-video`). `int` in the CLI (never `null`), `null` in the add-on (`FACE_METRIC_UNAVAILABLE`) |
| `collision.contact_frames` | frames with at least one collider push |
| `collision.max_push_cm` | deepest single push-out distance over the run |
| `collision.colliders[]` | per collider (index in the piece `.ccl`): contact frames and deepest push |

`params.max_bend_deg` is the largest per-node angle limit of the chain in
degrees. `face_frames` and `settle_s` may be `null`; all other numbers are
always present (never `null`).

### `warnings[]` codes

Stable codes (message text may improve):

| Code | Where | Meaning |
|---|---|---|
| `MOTIONS_FALLBACK` | `pp_sim.py`, add-on | real motions were requested but `motions.json` was missing / not set; the built-in routine was used |
| `ZIP_SLOT_PREFIX` | `pp_sim.py` | the zip had a wrapper folder before `nativePC/` (handled) |
| `NO_COLLIDERS_FOUND` | add-on | colliders are enabled but no collider was read for a piece |
| `COLLIDER_MESH_FALLBACK` | add-on | colliders came from the legacy `CCL_<piece>_<Capsule\|Sphere>_<n>_B<id>` mesh naming |
| `OVAL_RATIO_MISSING` | add-on | a CTC node had no `WidthRate`; oval ratio treated as 1.0 |
| `FACE_METRIC_UNAVAILABLE` | add-on | add-on report: `face_frames` is `null` (needs mesh weights) |
| `SCENE_ANIMATION_MODE` | add-on | scene mode used the armature's own animation; chain keys are written into a copy of the action |
| `COLLIDER_PIECE_UNKNOWN` | add-on | an armature object/data name had no known piece token (`helm`/`body`/`arm`/`wst`/`leg`); legacy mesh colliders skipped for it |

### `errors[]` codes

`pp_sim.py` never writes `errors[]` (fatal problems exit 1 with `ERROR:` on
stderr). Add-on errors (`bake_scene` / `verify_scene` / `pp_headless.py`):

| Code | Meaning |
|---|---|
| `NO_ARMATURES` | no armature object with `MhBone_###` bones in the scene |
| `NO_CHAINS` | no CTC chain object, or no chain with usable bones and a known root parent |
| `CTC_PROPERTIES_MISSING` | a `MHW_CTC_CHAIN`/`MHW_CTC_NODE` object lacks its `mhw_ctc_chain` / `mhw_ctc_node` property group |
| `MOTIONS_INVALID` | a `motions.json` file exists but could not be read (real motions) |
| `KNOBS_INVALID` | knobs file unreadable or scale not a number |
| `MOTION_INVALID` | unknown motion setting (not `REAL`, `ROUTINE` or `SCENE`) |
| `FRAMES_INVALID` | frames setting below 1 |
| `INTERNAL_ERROR` | `pp_headless.py` only: unexpected exception (exit 2) |

## Add-on verify extras

`verify_scene()` / `pp_headless.py --verify` returns the full schema-v1 report
above (its `chains` is the normal chain list) plus these extra top-level keys,
added after `chains`:

```json
{
  "ok": true,
  "blender_version": "5.3.1",
  "armatures": [{"name": "f_mesh Armature_body", "part": "body", "bones": 230, "chains": 49, "colliders": 18}],
  "colliders": {"body": 18, "arm": 19, "leg": 14},
  "chain_counts": {"body": 49, "arm": 29, "leg": 19},
  "motions": {"source": "routine", "requested": "real", "path": null, "exists": false, "frames": 492, "entries": []},
  "summary": "49 chains, 18 colliders, routine motion, 492 frames\nbody ch0: 12 deg, 10 contact frames\n..."
}
```

- `ok`: `true` when `errors` is empty. A missing `motions.json` in REAL mode is
  only a warning (`MOTIONS_FALLBACK`) and `ok` stays `true`.
- `armatures`: one entry per `MhBone_###` armature (`colliders` is 0 on the
  early-error path before pieces are built; `chains` is whatever was read so
  far).
- `colliders`: collider count per piece label (`{}` on the early-error path).
- `chain_counts`: only present on a successful verify (not on early errors).
- `motions`: resolved motion (`source`), the requested setting (`requested`),
  path / existence, total frames and clip entries.
- `summary`: plain-text summary shown in the Blender Report panel.

## Other JSON outputs

### `pp_orphans.py --json`

```json
{
  "schema_version": 1,
  "tool": {"name": "pp_orphans", "version": "2.0.0"},
  "ok": false,
  "results": [
    {"zip": "mod.zip", "ok": false, "issues": [
      {"piece": "body", "kind": "orphan_bones|missing_ctc", "message": "…",
       "bones": [{"bone_id": 300, "verts": 12, "max_weight": 0.85}]}
    ]}
  ]
}
```

A zip without a slot returns one issue `{"piece": null, "kind": "no_slot",
"message": "…"}`. `missing_ctc` is reported when a piece's `.mod3` carries
weighted physics bones (`id >= 300`) but the piece has no `.ctc`; blank
placeholder pieces with no such weights stay silent.

### `pp_check.py` (default stdout)

```json
{
  "schema_version": 1,
  "tool": {"name": "pp_check", "version": "2.0.0"},
  "ok": true,
  "orphans": {"zip": "mod.zip", "ok": true, "issues": []},
  "sim": {"exit_code": 0, "report": {"schema_version": 1, "…": "…"}},
  "summary": {"orphan_issues": 0, "chains": 49, "warnings": []}
}
```

`sim.report` is the `pp_sim.py` report (or `null` on failure, with
`sim.stderr_tail`), `ok` is `orphans.ok and sim ok`.

### `pp_sim.py --rest-check --json`

`<tag>_restcheck.json`: `{"schema_version": 1, "tool": {"name":
"mhw-physics-preview", "version": "2.0.0"}, "checks": [{"piece": "body",
"chain": "ch0", "hits": [[collider_index, node_index, penetration_cm,
distance_cm]]}]}`.

## Exit codes

| Tool | 0 | 1 | 2 |
|---|---|---|---|
| `pp_sim.py` | success (also warnings) | user-data problem: missing zip, ffmpeg missing, bad `--knobs` / `--motions` / `--seq` / `--pen`, bad zip/slot, no pieces | argparse bad command line |
| `pp_orphans.py` | check ran (findings allowed without `--strict`) | missing file, bad `--slot`, or any issue with `--strict` | argparse bad command line |
| `pp_diff.py` | diff written | unreadable file, invalid JSON, unsupported `schema_version`, bad `chains` (`ERROR:` on stderr) | argparse bad command line |
| `pp_check.py` | check ran (orphan findings allowed without `--strict`) | sim failed, missing zip / bad `--slot`, or any orphan issue with `--strict` | argparse bad command line |
| `pp_headless.py` | success | scene / user-data error (`errors` non-empty, or `ok` false in `--verify`/`--no-bake`) | bad command line (`--frames < 1`, bad knobs file) or internal error (`INTERNAL_ERROR` JSON) |

For `pp_sim.py` user-data errors, print `ERROR: <message>` on stderr and exit 1
(no traceback). `pp_diff.py` / `pp_check.py` use the same `ERROR:` prefix.

## Diff JSON (`pp_diff.py --json`)

```json
{
  "schema_version": 1,
  "old": "run_old_report.json",
  "new": "run_new_report.json",
  "summary": {"chains_old": 85, "chains_new": 85, "added": 0, "removed": 0, "changed": 12, "regressions": 1},
  "verdict": "regression | improved | neutral",
  "chains": [
    {"key": "body:ch3", "status": "changed|added|removed|same",
     "deltas": {"swing_deg": 3.2, "moved_cm": 0.4, "inside_cm": 0.0, "settle_s": 0.1, "contact_frames": 2, "max_push_cm": 0.3},
     "flags": ["more_swing", "new_collision"]}
  ],
  "regressions": ["body:ch3: new_collision (0 -> 2 contact frames)"]
}
```

Regression flags: `new_collision` (old 0 contact frames, new > 0), `more_pushes`
(contact frames +2 or more), `deeper_push` (max push +0.5 cm or more),
`more_swing` (+5 deg and +20 %), `more_inside` (+1 cm), `slower_settle`
(+0.3 s). Improved flags are the mirror: `no_collision`, `fewer_pushes`,
`less_swing`, `less_inside`, `faster_settle`. Deltas are `new - old` when both
sides are numeric, else `null`; added/removed chains have `null` deltas and no
flags.
