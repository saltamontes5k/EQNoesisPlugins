# Animation preview — hold on T-Pose and cycle clips with Fast Back / Fast Forward

**Date:** 2026-12-19 · **Status:** implemented; offline validation 34/34, live host verification of paused T-Pose, a Fast Forward cycler round-trip and real-time 30 fps playback; Tools-menu / F8 click-through still open.

## Goal

Noesis 4.474 currently auto-plays the concatenated EverQuest clip list, so the synthetic `T-Pose`
at index 0 is over within 1/30 s. The preview should instead open held on `T-Pose`, and the user
should be able to reach the previous/next animation clip with fast-forward / back buttons. The
stock preview has no clip selector, so this needed more than an autoplay switch.

## What the references established

- **`T-Pose` is a synthetic bind-pose clip, not an EQ authored animation.** It is built from the
  skeleton's rest locals (`eqlib/eq_wldbuild.py:build_bind_pose_anim`): every bone, two keys at
  0 and 0.033 s, 30 fps, validated against the bind matrices. It is not the game's `STND` idle and
  there is no authored T-pose in EQ files. Keep the label as a pseudo-clip.
- **First-in-list is the only mechanism that opens a file at rest.** Noesis starts on animation 0;
  all three builders put `T-Pose` at index 0 (`eq_wldbuild.py:587-592`, `eq_character.py:574-579`,
  `:735-739`). Companion WLD clips are appended afterwards, so T-Pose stays first.
- **There is no source default, loop flag, or sequence metadata for characters.** WLD/ANI data
  has no clip loop field; `NoeKeyFramedAnim.flags` is always default 0. The only real default-anim
  records are `EQGANLDEF.DEFAULTANIMATION` in 9 equipment archives' `.anl` files, which NoesisEQ
  does not parse and which must not displace T-Pose on open. Quail's inferred WLD name table is a
  label hint only.
- **Blockeeeworldz is a format/semantics cross-check, not a preview authority.** Its rest pose is
  the same bind construction (`world(bones, parent)`), and its review scripts pick one preferred
  motion clip and sample an arbitrary frame ignoring ms/scale. No UI to copy.
- **The local quail Blender add-on has no live animation-preview/cycling UI.** Its `ani_import.py`
  early-returns; its `default_ani` logic is dead code and the live decoder's last-wins action
  assignment is not a model to copy. It confirms the import gap rather than supplying a control
  scheme. Earlier EverQuest tooling notes also found Python `?cmode` unreliable in agent sessions —
  validation here is the offline harness plus direct eqlib/state tests.

## What Noesis 4.474 actually supports (binary/SDK findings)

- **Auto-play is the default since 3.992** (`ReadMe.txt:1316`); the per-load switch is the
  one-shot `setAnimPlay` flag (`pluginshare.h:2850`, `__NPReadMe.txt:746`). The preview animation
  initialiser reads and clears it; `0` leaves the state not-started/paused at frame 0, `1` starts
  playback. Call `rapi.setPreviewOption("setAnimPlay", "0")` at the end of `eqLoadModel` on
  every successful preview load — never in `registerNoesisTypes` (the flag is consumed by the next
  preview init).`setAnimSpeed` / `setAngOfs` in the docs are stale and do not exist in 4.474.
- **`setAnimPlay 0` alone did not hold in the live 4.474 profile.** The first host capture after
  that call showed `Animating at 30.0 FPS` and `3.15 / 402`; `noesis.getDataViewerSetting("Disable anim
  auto-play")` was `'0'` (the 4.474 default auto-play is on) and overrides the loader request. Calling
  `noesis.setDataViewerSetting("Disable anim auto-play", "1")` during the load made the preview sit
  on the T-Pose with no Animating status (captured window identical again after 6 s). The implementation
  therefore sets **both**; this is a global, persistent Noesis preference and is documented in README.
- **The preview plays at its 30 fps preview rate, not at the declared per-clip `frameRate`.**
  Live ahf autoplay read `Animating at 30.0 FPS` and advanced 67.5 slider units in 2.0 s (30/s) with
  a total of 402 units for ~25.53 s of source clips (+ T-Pose) → ~1.9× too fast. `NoeKeyFramedAnim.frameRate`
  controls sampling density, so declaring `keys/duration` (EQG ~15.2–16.3/24.2–24.8 fps) or
  `1000/min_sleep` (WLD) shrank the sampled frames to the key count. All three builders now declare
  **30.0 fps** while keys stay in real seconds: after the fix ahf totals 759 units (≈25.53 s ×30,
  with integer per-clip rounding) and two captures 2.13 s apart advanced 63.68 units = 29.9/s;
  759/30 = 25.3 s ≈ source duration, with 30 samples/s instead of ~15.
- **The stock transport has three buttons: slow/speed pair (ids 0x76/0x78) and play/pause (0x77).**
  `Next frame` / `Last frame` only replace the speed tooltips in native *sequence mode* (an
  `aseq` list with `numSeq > 1`). Python cannot create sequences, so our NoeKeyFramedAnim models
  always get the speed pair. They are not clip buttons. `Cycle blend` is a material blend-mode
  toggle, not animation blending; `setframe` is an internal bonerizer console command.
- **No Python API exposes current frame/clip/time, sequence creation, or preview toolbar buttons.**
  `getInternalViewData` is an opaque camera/orientation blob and is only used here for
  view preservation, as in the shipped `tool_preserve_view.py`. The animation slider spans the
  whole concatenated timeline and is only created after playback first starts; after `setAnimPlay 0`
  the transport exists but the slider appears once the user presses F8.
- **`noesis.openFile(path)` from a tool method is the supported reload route** (shipped
  `tool_preserve_view.py`); a noewin window's button callbacks are not documented for file loads,
  so the cycler performs the reload from the tool-method context after its modal window returns.

## Chosen design

| Piece | Decision |
|---|---|
| Paused open | `eqLoadModel` calls `apply_preview_animations()` (new `eqlib/eq_animctl.py`) before returning. It calls `rapi.setPreviewOption("setAnimPlay", "0")` and `noesis.setDataViewerSetting("Disable anim auto-play", "1")` whenever the models have animations (the latter is required in 4.474; an `openDataViewer` round-trip is a fallback if the setting API is not yet available). `export` loads are ignored via `noesis.noesisIsExporting()`. T-Pose is defensively moved to index 0 if a future path hasn't done so. |
| Clip catalog | The full original clip list from the model with the most animations (the *primary* model). Keep `[T-Pose, ...source clips...]` in module state across our reloads. WLD order is sorted code order, EQG is archive order — unchanged. Duplicate names are kept (globalhuf has 14); the primary is selected by exact index, secondary models by name. |
| UI | `Tools → EverQuest Animation Cycler` opens a modal `noewin` window: `<< Fast Back`, `T-Pose (bind pose)`, `Fast Forward >>`, `Close`, plus `Clip i of N: name`. It wraps at both ends. |
| Click flow | A button only records the action and closes the modal window. The tool method then captures the view (`noesis.setPreviewModuleRAPI` + `rapi.getInternalViewData`), sets `_pending = {normalized path, index}`, calls `noesis.openFile(original path)`, restores the view and reopens the window on the new state. This mirrors `tool_preserve_view.py` and avoids calling `openFile` from a WndProc. |
| Loader on our reload | `apply_preview_animations` consumes pending once. If its path matches and a catalog exists, the primary model gets exactly `[catalog[index]]`; other models get that clip by name if they have it, otherwise their own T-Pose. Both autoplay controls are re-applied. So the preview holds at the chosen clip's first frame and F8 plays just that clip. Initial/manual loads keep all clips and start on T-Pose. |
| Stale state | Pending is popped on every load and ignored unless the path matches; a fresh/manual load of another archive rebuilds the catalog and resets current to 0. Exports do not touch state or set autoplay. No-animation archives do not call either autoplay control. |

### Why not other options

- **Only setAnimPlay 0**: didn't hold in the live 4.474 profile because the persistent auto-play
  preference overrides it, and gives no clip navigation. (Set both controls alone → held T-Pose,
  concatenated slider after F8, no clip navigation.)
- **F2 sub-model per clip** (`Cycle sub-models`): works without reload but is not the requested
  fast-back/forward control, duplicates N models (dkm 91, globalhuf 159), collides with archives
  that already have multiple real models (ahf = ahf + akf), and pollutes export/drawAllModels.
- **Native C++ sequencer**: could attach `noesisASeqList_t` and enable the stock sequence frame
  controls, but is out of scope for this Python plugin and still not next/previous-clip. Keep it as
  a future native option.
- **Win32 clicking of the stock buttons**: the controls are GL overlay, not child HWNDs.

## Validation

- Offline script `_audit/test_animctl.py` (ignored; 34/34 PASS) runs the real loaders and
  `eqLoadModel` through the `_eqtest` stubs with recorders for `setAnimPlay`,
  `setDataViewerSetting` and `openFile`. It covers: ahf.eqg initial 14-clip catalog / T-Pose[0] /
  both autoplay controls; every clip declaring 30 fps; Fast Forward reload to
  `[CRMP_BA_1]` (with T-Pose-only secondary `akf` held at T-Pose); wrap at both ends; T-Pose
  button; fresh gmf_chr.s3d load rebuilds catalog; export guard; pending mismatch; globalhuf's
  159 clips / 14 duplicate names with index 144 selecting the right `D03B`; no-animation load.
- Existing `_eqtest/test_plugin.py` still loads the sample archives (same geometry/tex/anims
  counts). A real Noesis launch with `D:\EverQuest\ahf.eqg` loads the plugin, reaches
  `loader returned 1, models=2`, and logs `applied catalog=14 current=0 autoplay_off=True`.
  Window-only `PrintWindow` captures before/after the persistent setting change showed auto-play
  (`3.15 / 402`, `Animating at 30.0 FPS`) vs T-Pose held with no animation status.
- **Blender MCP comparison:** launched Blender 5.3 with its MCP add-on (port 9876), imported
  `ae3.eqg` via the quail add-on over MCP (13 actions, scene 24 fps, `walk_ba_1_ae3` 33 keys/1.333 s)
  and captured viewport frames 1–31. Blender maps source ms to its 24 fps scene and uses BEZIER
  AUTO_CLAMPED curves. Its Bezier-vs-linear midpoint angle difference on ae3 is tiny for body
  motion (0.29° walk, 0.19° nrun, 0.17° idle; only finger/forearm bones reach 4° in flch/gcst/
  slpr, 8.2° one slpr finger), so the substantive fix was the timebase/30 Hz sampling above, not
  changing Noesis interpolation (still LINEAR).
- **Live cycler check (timer called `open_cycler_tool` directly, not the Tools menu):** the real
  `noewin` window opened with `Clip 1 of 14:  T-Pose (bind pose)` and all five controls; sending
  `BM_CLICK` to `Fast Forward >>` closed/reloaded/reopened it as `Clip 2 of 14:  CRMP_BA_1` (new
  HWND); the loader log showed `applied catalog=14 current=1 autoplay_off=True`; sending `BM_CLICK`
  to `Close` closed it and `open_cycler_tool` returned. Window captures after reload were identical
  to T-Pose (CRMP_BA_1 frame 0 is a rest-like pose), so play/pose change was not visually checked.
- **Still needs a real menu/F8 click-through** (CUA was unavailable): click Tools → EverQuest
  Animation Cycler, Fast Back / T-Pose / wrap, view-preserved reload, close + F8 plays the selected
  clip alone (then reopen the tool). Menu registration itself is unverified beyond startup.

## Known boundaries

- Each cycle click reloads the archive, so very large models take as long as a normal open. View
  data is preserved via the shipped mechanism; unrelated preview state may reset.
- The `Disable anim auto-play` Data Viewer preference is global and persisted across a graceful
  Noesis restart in our host test (`DV pre-load = '1'` after relaunch). The plugin turns it on for
  EQ previews because 4.474's default auto-play otherwise overrides `setAnimPlay 0`; turn it off in
  the Data Viewer if other formats should auto-play. (Original value in this session was `'0'`.)
- No loop/reverse flags (EQ source has none for characters) and no per-clip durations in the
  window yet; names/index are shown. No `EQGANLDEF` default animation handling.
- T-Pose-only models open paused on T-Pose; the cycler has one entry, buttons disabled. Static
  zones are unchanged. `ahf.eqg`'s secondary `akf` model is T-Pose-only and follows the primary
  catalog by name, falling back to its T-Pose.

## Source trail

`HANDOFF.md` §7 item 2 and §9; `README.md`; the local `_audit/` research notes from this pass
(ignored, not shipped); Blockeeeworldz `docs/notes.md` and `lib/{eqgbones,wld}.py`;
quail-addon `importer/ani_import.py.txt` and `view_panel/__init__.py.txt`; the Noesis SDK and
`ReadMe.txt` lines 1315-1320, 1741; the shipped `tool_preserve_view.py`.
