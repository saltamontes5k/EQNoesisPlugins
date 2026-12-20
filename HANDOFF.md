# HANDOFF — EverQuest Noesis Plugin (NoesisEQ)

**Status: working.** Bone poses are EQMV-verified to machine precision — the plugin's posed worlds match `dump_pose.js` exactly (bee 105/105 bones and parrot 159/159 bones, mean/median/max deviation 0.0000 at idle t=0.5 s). Geometry counts, textures and materials are verified with the offline harness in §5. Written for whoever (human or LLM) picks this up next. Everything below reflects the code as of 2026-11-14, including the fixes in §4 items 16-20.

---

## 1. What this is

A Noesis model plugin (`fmt_everquest_s3d.py` + `eqlib/`) that previews and exports EverQuest assets:

- `.s3d` archives (PFS containers with WLD scene files): zones, zone objects, character races, equipment catalogs
- `.eqg` archives (PFS containers with EQGM `.mod` / EQGS `.mds` models + EQGA `.ani` animations): Luclin-era+ creatures, race bodies with outfit parts, Hero's-Forge-style items

Content type is auto-detected per archive (zone / character / equipment). Character `.s3d` archives also pull **animations from sibling archives** in the same folder (`<race>_chr2.s3d`, `global3_chr.s3d`) via `rapi.getLastCheckedName()` / `rapi.loadIntoByteArray()` — so open files from the real EverQuest directory for full animation sets.

**Installed at:** `C:\Noesis\plugins\python\` (copy `fmt_everquest_s3d.py` + `eqlib/`). Working repo: this checkout (git; branch `dev`). Test data: a local EverQuest install (1141 `.s3d`, 2667 `.eqg`).

---

## 2. Architecture

| File | Role |
|---|---|
| `fmt_everquest_s3d.py` | Entry point. Type check (PFS magic + version), content detection, dispatch to loaders |
| `eqlib/eq_pfs.py` | PFS container: zlib block chains, name table (crc `0x61580AC9`), names pair with data entries **in data-offset order** |
| `eqlib/eq_const.py` | WLD fragment type codes, WLD/PFS magic + version constants, particle spawn types. Star-imported by almost every module |
| `eqlib/eq_wld.py` | WLD fragments: 0x36/0x2C meshes, 0x2D mesh instances, 0x10 skeletons (DAGs), 0x11 skeleton instances, 0x12/0x13 tracks, 0x14 actors, 0x30/0x31 materials/palettes, 0x03 bitmap lists, 0x34 particle clouds. Name refs are **negative** string-hash offsets |
| `eqlib/eq_wldbuild.py` | Shared WLD model builder: actor-driven models (`build_actor_models`), all-meshes fallback (`build_all_meshes_model`), skeleton composition (`compute_skeleton`), WLD keyframed anims (`build_wld_anims_multi`), material bank with render-method kinds + cutout masking + `_layer` compositing |
| `eqlib/eq_mod.py` | EQGM `.mod` (vsize 32/44 verified against file length) and EQGS `.mds` (always 32-byte verts, per-piece weights). `build_bone_tree` walks **firstChild + sibling chains** (see §4) |
| `eqlib/eq_ani.py` | EQGA `.ani`: 44-byte keys, **absolute ms timestamps**. WLD track frame decode (old: always 8×i16, new: floats; last i16 = bone scale /256) |
| `eqlib/eq_character.py` | EQG model builder: bones (world bind matrices), model-space verts + weights, outfit-part bone remapping, MDS body+head, `.ani` → NoeKeyFramedAnim, companion WLD anims |
| `eqlib/eq_material.py` | Textures: DXT1/3/5 passthrough, uncompressed DDS (bitmask), BMP (8-pal/24/32, client row order, cutout masking), TGA, Luclin `_layer` alpha compositing |
| `eqlib/eq_zone.py` | Zone dispatch: named actors → per-actor models; else all 0x36/0x2C meshes as one model; **modern zones** → `.ter` ground + `.zon` placed `.mod` props as one scene |
| `eqlib/eq_ter.py` | EQG terrain `.ter` (`EQGT`): materials, version-dependent vertex stride (32/44), faces; the ground of every Luclin+ zone |
| `eqlib/eq_zon.py` | Zone definition `.zon`: `EQGZ` binary (model list, per-instance translation/rotation/scale + per-vertex LIT colours, area volumes, point lights) and the classic `EQTZ` text form |
| `eqlib/eq_equipment.py` | Equipment dispatch (EQG → same builder; WLD → character path + cloud markers) |
| `eqlib/eq_particle.py` | `.pts` (EQPT: count@4, 164-byte records) and `.prt` (PTCL: count@4, 104/108-byte records) — fixed layouts; particles render as small placeholder markers |
| `eqlib/eq_mat43.py` | Row-major 3x4 math: quat→matrix, T·R·S compose, inverse, axis maps (see §3) |

---

## 3. The coordinate / skinning conventions (get these right or everything scrambles)

### Axis maps (Vemdas dual-path, per content type)
**EverQuest is +Z up** (verified: the head bone of `auk_chr` and `zof_chr` sits at `(0, 0, +2.2)` in raw fragment space) and **Noesis previews +Z up** (verified the other way round: the EQG map keeps Z and `ahf` stands upright). So no path may swap Y and Z.
- **WLD zones:** `(x,y,z) → (-x, -y, z)`
- **WLD non-zone (character `.s3d`):** identity
- **Exception — WLD item catalogs use the zone map.** `gequip.s3d` (and other actor catalogs) is detected as a *zone*, so `eq_zone` builds its actors with `axis='zone'` i.e. `(-x, -y, z)`. The 195 named item models in §6 are produced that way; `eq_equipment`'s WLD branch is effectively dead code.
- **EQG (.mod/.mds/.ani):** `(x,y,z) → (-x, -y, z)`
- Quats follow their positions' map (conjugation by the corresponding frame rotation).

- **V depends on the texture format, not the content type.** EQG pages are DDS, so they use `1 - v`. WLD pages: **BMP** (rows kept in file order, i.e. bottom-up) → `-v`; **DDS** (rows top-down) → the stored `v`. Luclin-era `.s3d` bodies are DDS, and applying the BMP rule there turned every Akhevan head upside down.

### EQG rotations are stored CONJUGATED
`.mod`/`.mds` bone quats and `.ani` key quats are transposed. `eqg_quat` returns `(qx, qy, -qz, qw)` — the axis-map image of the conjugate. **Do not "simplify" this back to the raw form**: verified numerically, raw scatters 100+ of 121 bones off the mesh. (Note: a naive "conjugation is absorbed by sign-flip maps" proof is wrong — the W sign survives.)

### Noesis skinning convention (GLTF-style, probed in-host)
- A `NoeBone`'s matrix = the **WORLD bind transform**, passed to the constructor. Noesis stores it privately: read it back with `getMatrix()` (it lives in `_matrix`). There is **no** `.mat` attribute — assuming one broke the build of every skinned archive with `'NoeBone' object has no attribute 'mat'`. Construction validates the matrix: passing `None` throws "Invalid type provided for bone matrix".
- Mesh vertices stay in **model space** (EQG stores bind-pose model-space verts; WLD bone-space verts get pre-posed by the bone's bind world, exact since one bone per vertex).
- Noesis composes keyframed **LOCAL** transforms through the bone hierarchy and renders `Σ w · posed · bindInv · v`. Same convention as Noesis's shipped skinning loaders (`rapi.multiplyBones` + model-space verts).
- `NoeMat43`'s three vec3s act as matrix **rows** under `transformPoint` (probed via a throwaway plugin + cmode log). Row-packing in `mat43_to_noemat43` is correct — don't "fix" it to columns.
- `NOEKF_SCALE_SCALAR_1` keyframes carry a **plain float**, not a `NoeVec3` (a vector hangs the exporter indefinitely).

### Keyframes must be COMPLETE
Always set rotation + translation + scale for every keyed bone:
- EQG `.ani` keys carry the **full local translation** (110/118 of ae3's idle tracks equal the rest pivot per frame — they are not deltas).
- WLD track frames carry full shift + scale.
- Leaving components unset makes Noesis evaluate them as zero/identity → skeleton collapse (the "melted blob").
- Guard scale keys: some tracks contain garbage (ae3's `gcst` spikes to **−404** on a lip bone) — the builders skip scale keys outside `[0.001, 16]`.

---

## 4. Bugs found & fixed (the journey — each was a distinct symptom)

1. **BMP textures never loaded** → classic content textureless. Added 8-pal/24/32 BMP (rows in **file order** — that's how the client maps WLD UVs; index 0 masks for cutout materials), TGA, uncompressed DDS.
2. **WLD fragment names all empty** → name refs are negative string-hash offsets; lookup never negated them.
3. **`.mds` parsed garbage** → MDS verts are always 32 bytes (not v3=44); weights use the per-model count field.
4. **`.mod` material desync** → a conditional field read (skip shader offset when name empty) desynced the stream. Always read all fields.
5. **`.ani` timestamps treated as deltas** → they are absolute ms.
6. **WLD tracks** → old format is always 8×i16 regardless of flags; new format uses floats; the 8th i16 is a **bone scale** (seats Luclin eyes: 244; human seat bone: 6; gnome R_POINT: 163 → 0.64× weapons).
7. **WLD 0x36 center offset** → vertices are stored relative to the mesh center; baked in at parse now (was collapsing zones to a pile at the origin).
8. **WLD winding** → faces wind opposite to expected; swapped at build (EQMV-verified).
9. **`min(..., default=)`** → Noesis embeds old Python (3.2-era, writes `cpython-32.pyc`); no `default=` kwarg, and per-pixel Python loops are ~50× slower. Also: no f-strings anywhere.
10. **`NoeBone` matrix validated at construction** → passing `None` then assigning throws (silently swallowed by loader try/excepts; found via file logging in `?cmode`).
11. **EQG conjugated quats** (see §3) → raw form scattered the mesh.
12. **Incomplete keyframes** (see §3) → skeleton collapse during playback ("melted blob").
13. **`build_bone_tree` consecutive-children assumption** → children are NOT always consecutive in the bone table; `ahf.mds` scatters them. Must walk `child_index` then each child's `next_index` (sibling) chain. The old assumption orphaned 30 bones of the Akhevan female (detached legs/spine, starburst skeleton). **ae3 happened to be consecutive, which masked the bug during validation.**
14. **PTS/PRT layouts** → count at +4, fixed-size records (the old length-prefixed parsing was wrong).
15. **Mesh name uniqueness** → Noesis warns and renames on duplicates; all builders now uniquify.
16. **24/32-bit BMP decode raised** → the per-row channel slice used the whole-image length as its stop, so every image taller than one row threw `attempt to assign bytes of size N to extended slice of size M`; `load_texture_from_archive` swallowed it in a bare `except`, so those pages silently rendered untextured. 8-bit palettised was fine, which is why it went unnoticed (851 of gequip's 853 BMPs are 8-bit; the other two, `blade.bmp` and `it153skull1.bmp`, now decode). 
17. **Outfit-part weights were inverted** → `_vertex_weights(v, None)` (the path every `_NN_NN_*` part takes) kept the slots whose weight was **below** the threshold and dropped the real ones, so parts came back rigidly bound to the first empty slot's bone: dkm's leg pieces were 114/116 vertices on bone 0. Parts now use their real bones and several part bones landing on one body bone are merged.
18. **`eq_equipment` NameError** → `WldParticleCloudDef` was used but never imported, so any WLD reaching the equipment path with 0x34 clouds died. Latent only because item catalogs are detected as zones.
19. **Geometry-free archives failed silently** → a `.lay`+texture armor archive was detected as a *zone*, so `load_zone` returned 0 and the "this is a layout, the geometry lives in the race archive" message (in the character loader) was unreachable. Those archives now route to the character loader and log.
20. **`noesis.logPopup()` in `registerNoesisTypes`** → popped the Debug Log window on every startup. Removed; the `print`s still go to Noesis's log.
21. **EQG V was never flipped** → skinned EQG kept "V as stored", which is the D3D convention while Noesis samples V=0 at the bottom. Symptom: the skirt stripes land on the legs, the hair mask on the face, and a body page reads as blotches. Found by re-rendering the textured mesh both ways and comparing with EQMV's `_eqtest/eqmv_shot/ahf_bind.png` — the flipped version is a pixel-level match. All EQG paths (body, head, outfit parts, both skinned and static) now emit `1 - v`.
22. **`Chroma_*` shaders ignored** → chroma is EQ's cut-out shader; without an alpha test the hair, cloth fringes and straps draw as solid quads that swallow what is behind them. EQG materials now call `setAlphaTest(0.5)` when the shader name starts with "chroma" (Everquest_Model_Viewer does the same).
23. **WLD cut-out materials had no alpha test** → 8-bit BMP palette index 0 was already turned into alpha for cut-out materials, but nothing tested it, so foliage/fences/cloth drew solid. `WldMaterialBank` now sets alpha test 0.5 for `cutout` render methods, like EQMV.
24. **Every WLD model was lying on its back** → the Vemdas maps swapped Y and Z (a glTF Y-up convention), but both EQ and Noesis preview are Z-up, so all `.s3d` content came in rotated 90° about X. It reads exactly like broken weight painting: the armature is rotated out of the mesh, a winged creature splays into a "spider", and only the skeleton still looks plausible. Fixed by dropping the swap (`wld_nonzone_*` is now identity, `wld_zone_*` is `(-x,-y,z)` — the same dual-path normalisation, re-targeted at Z-up, so zone and character data still agree with each other). Verified by re-rendering `auk_chr.s3d`: it is a robed, horned figure with two wings, hanging skull-chains and a mace, standing upright, with its head bone at `(0,0,+2.17)`.
25. **Unkeyed bones blew up during playback/blends** → clips key only the bones they animate (bee and ahf clips are ~3 short; the parrot/bee drop real bones, not just helpers), and Noesis poses an unkeyed bone at its bind WORLD matrix, so that bone and its vertices shoot away as soon as a parent is keyed. Both anim builders now pin every unkeyed bone to its rest LOCAL with keys at 0 and the clip end. Verified 0 unkeyed bones across bee (12 clips), ahf (13), auk (10) and dkm (90).
26. **Host API assumed from the harness stub** → `rest_local_matrices` read `bone.mat`, which exists only in the offline stub; the real `NoeBone` keeps the matrix in `_matrix` behind `getMatrix()`. Symptom: every skinned `.eqg`/`.s3d` (creatures included) returned 0 models and Noesis said "This file type cannot be previewed". Fixed with `bone_matrix(b)` (getMatrix → mat → _matrix), and the stub now mirrors `inc_noesis.NoeBone` exactly so a stub-only attribute can never hide this again.
27. **WLD DDS pages were V-negated** → `akm_chr.s3d` (and every Luclin-era `.s3d` body) ships DDS pages, which are top-down; the negated V that is right for classic BMP pages put the face upside down. The builder now picks the V rule per material from the page's actual magic (BMP → `-v`, DDS → stored `v`).
28. **Quaternion extraction had its vector terms inverted** → `mat43_to_quat` used `R12-R21` instead of `R21-R12` (and likewise for the other two), producing the CONJUGATE rotation. Nothing used it until the rest-pose keys did (unkeyed bones, T-pose), which is why models like `ank.eqg` came out crumpled while the bind pose looked fine. Fixed; the T-pose clip now reproduces the bind matrices to 1e-6 on ank/akm/ahf/bee.
29. **Non-uniform scale keys were averaged** → `.ani` scale is per-axis, and model-specific bones carry strongly non-uniform values (`apx`'s `CHEST_CLAV_PADL01` is `(0.273, 0.254, 0.589)`); the loader collapsed every key to one scalar, which skews every vertex those bones own - the "crumbly" look on `apx`/Aphexus while `bee`/`ahf` (which have zero non-uniform frames) stay flawless. Uniform clips still use `NOEKF_SCALE_SCALAR_1` (the proven path); only non-uniform clips switch to `NOEKF_SCALE_VECTOR_3` with a `NoeVec3`, so the blast radius stays on the models that were broken.
30. **WLD track-to-bone matching could pick an arbitrary bone** -> the suffix fallback iterated a dict and took whatever matched first, and the actor-level fragments (AUK_TRACK, ZOF_TRACK) leave an EMPTY suffix after the 3-character animation code, so endswith of an empty string matched every bone and the track could land on a random one. Empty suffixes are now skipped and ambiguous suffix matches take the longest (most specific) candidate in sorted order.
31. **Tracks inside one clip run at different frame rates** -> frame_ms is per track and genuinely differs inside one animation (woe_v2_chr C05: 16 tracks at 100 ms, 51 at 66 ms; 18 of its 19 clips are mixed). Feeding each bone its own timestamps while Noesis plays the clip at one frameRate makes the bones drift apart - the janky playback on woe, while auk_chr (all 33 ms) and zof_chr (nearly all 100 ms) are uniform and look smooth. build_wld_anims_multi now resamples every track of a clip onto the finest rate present, so all keyed bones share identical timestamps (verified: 66/66 keyed bones in woe C05, 16 keys, 0.000-0.990 s).
32. **Zones with no placement data** -> atiiki.eqg ships .zon in the CLASSIC TEXT form (terrain parameters only) plus 156 local-space .mod props, so there is no placement to apply and every prop landed at the origin. Those archives now lay the props out on a square grid (_grid_layout) so each one can be inspected, with a log line saying so. A zone rebuilt this way is a prop sheet, not the zone.
33. **Bone scale must be a RATIO against the bind, not the raw value** -> EQG bind matrices now carry rotation+translation only, each bone remembers its stored scale (NoeBone._eq_rest_scale), and every scale key is anim_scale / rest_scale. A bone whose scale never changes keys a flat 1.0 and cancels, which is exactly what EQMV gets by composing the same scale into pose and rest. This matters enormously for apx, whose 9 CHEST_CLAV_PAD bones store scales like (0.17, 0.32, 0.52): with the raw values keyed, those bones squash the whole chest - the "wonky torso". After the change apx keys 26,018 of 26,018 scales at 1.0 and needs no scale keys at all. The remaining anisotropy across every character archive is at most 1.111, so scalar averaging wins over NOEKF_SCALE_VECTOR_3 (untested in any shipped plugin); EQG_VECTOR_SCALE in eq_character.py flips that if ever needed.
34. **Translucent WLD materials were drawn opaque** -> the render method low byte is the draw mode (0x05/0x0A/0x0B = 50/25/75% see-through, 0x13 = cut-out, 0/0x09/0x12/0x17/0x19/0x31 = invisible/glow). ael_chr (air elemental) is almost all 0x05, so its smoke skirt rendered as solid grey cards - the spider-ish look. Translucent kinds now get NMATFLAG_BASICBLEND and a diffuse alpha of 0.5/0.25/0.75, matching Everquest_Model_Viewer; every other kind gets alpha 1.0 because EQ leaves pen alpha at 0.

---

## 5. Validation methodology (reuse this!)

**Ground truth = Zero-Hex's Everquest_Model_Viewer** (MIT; local copy at `_ref_eqmv/Everquest_Model_Viewer-main/`). Its `eqg_viewer.html` is the most reliable EQ format documentation that exists — client-verified by its author. Cross-check every parser against it before shipping.

Tooling built for this (a local `_eqtest/` folder beside this checkout; not tracked):

- **`test_plugin.py`** — offline harness: stubs `inc_noesis`/`noesis`/`rapi`, runs the full load pipeline over any list of archives, prints meshes/tris/bones/anims/textures, **summed over every model the archive builds** (so a two-model archive like `ahf.eqg` reports double). Runs on a normal CPython (3.15 here) even though Noesis itself is 3.2. Use: `python test_plugin.py D:\EverQuest\file.eqg ...`
- **`eqmv_shot/`** — EQMV headless renderer. Chromium **is** installed locally for Playwright; an agent sandbox that blocks process spawn reports `spawn EPERM` — that is the sandbox, not a missing browser, and it works with full filesystem access. Set `NODE_PATH` to `eqmv_shot/node_modules` and run: `node headless_shot.js <index.html> <archive> <out.png>` (`npm install playwright` + `npx playwright install chromium` if it is ever wiped), then
  `node headless_shot.js <index.html> <archive> <out.png> [anim] [seconds]`
  (built `index.html` via `build.py`; launches Chromium with `--use-gl=swiftshader`; feeds the archive via `page.setInputFiles('#file', arc)`).
- **`eqmv_shot/dump_pose.js`** — extracts EQMV's **posed bone world matrices** for an archive+anim+time via `page.evaluate` (its `readANI/sampleTrack/trs/conjTrs/worldMatrices` are page globals). This is the ground truth for animation math.
- **`test_conj.py` / `test_rest.py`** — the discriminators that found the conjugation bug (animated bone pivots inside mesh bbox; rest pivots vs their weighted verts).
- Noesis-side end-to-end: `Noesis64.exe ?cmode "D:/EverQuest/x.eqg" "out.obj"` (use forward slashes; backslash-quoting in bash returns exit=1 instantly). Verified working by the original pass; on this sandbox it exits 0 without writing anything (the exe starts a GUI fine, so treat a silent `?cmode` as an environment quirk and fall back to the harness).
- **To see why a real-Noesis load failed:** Noesis swallows `print` output, and `?cmode` may not run at all in a sandboxed session. What works: temporarily call `noesis.logPopup()` in `registerNoesisTypes` **and** redirect `sys.stdout` to a file at the top of `eqLoadModel` (restore it in a `finally`). The per-file `except` blocks print the real reason ("MDS build error x.mds: ...") but only the redirect makes it readable. Note that launching Noesis while an instance is already running just hands off to it — kill it first, or the new build never loads and nothing is logged.

**Validation results (posed bone worlds vs EQMV, same anim + timestamp, mapped by the axis convention):**
- `ae3.eqg` idle t=0: mean **0.20** units / 121 bones (residuals = unkeyed helper bones: camera rig, torch mount, name plates)
- `ae3.eqg` crmp t=0.5s: mean **0.21**
- `ahf.eqg` idle t=0.5s: mean **0.0012** / 115 bones, zero mismatches (that is one model — `ahf.eqg` ships `ahf.mds` *and* `akf.mds`, so the archive builds two models / 230 bones)
- Geometry counts match EQMV exactly, per model (ahf.mds body `AHF00` 3,397 tris / 2,446 verts / 115 bones; ae3 1,904 / 1,170 / 121). `test_plugin.py` prints *sums across the whole archive*, so ahf shows 6,794 / 4,892 / 230 there — double-counting is expected, not a regression.
- The skinning math was also re-checked offline (no Noesis host this pass): deforming the model-space verts with `posed · bindInv` from the plugin's own locals/bind matrices reconstructs EQMV's `ahf_bind.png` silhouette, and the idle pose at t=1.5 s is a natural standing pose. The old consecutive-children walk gives 31 roots / 30 detached bones on `ahf.mds`, which is the starburst in earlier screenshots.
- EQMV renders for reference: `_eqtest/eqmv_shot/*.png` (ahf = four-armed Akhevan female; ae3 = white hunched ghost; CRMP mid-frames show the arms legitimately flailing/crossing)

**Known EQMV limitation:** it times out headlessly on `zof_chr.s3d` (and warns it can't read DX10 DDS textures) — no ground truth exists there; zof was validated numerically instead (sane skeleton, mesh lands on it, 4.8×6.4-unit zombie).

---

## 6. Current state — what works

- Zones: textured, correct winding, material render-method kinds (cutout/translucent/glow), 0x2C + 0x36 meshes
- Equipment catalogs (`gequip.s3d`): 195 individually named item models
- Characters `.s3d` (classic + Luclin): skinned models with world-bind rigs, per-vertex weights, per-palette materials, animations from companions (`global_chr` → 31 models / 721 bones / 377 anims; `globalhuf_chr` → 158 anims / 110 bones)
- Creatures/characters `.eqg`: `.mds` (body + HE?? head) and `.mod` (body + `_NN_NN_*` outfit parts remapped onto the body skeleton + `_*_hair_00.mod`/`_tattoo_00.mod`), rigged, with `.ani` animations (dkm: 90 anims)
- Items and creatures: every EQG mesh flips V (`1 - v`) and `Chroma_*` shaders get a 0.5 alpha test (§4 items 21-22); WLD cut-out materials get the same test (§4 item 23)
- Modern zones (Luclin+): one scene of the `.ter` terrain plus every `.mod` the `.zon` places (arena 128 instances / 43 meshes; ashengate 799 / 246k verts; akhevatwo 476 / 488k), with a 1.5M-vertex budget
- Every skinned model also gets a **`T-Pose`** clip (its bind pose): EQ clips never include one and Noesis runs all clips on one timeline, so this is the only way to see the model as authored
- Command-line export works: `Noesis64.exe ?cmode "in" "out.obj"`

## 7. Shortcomings / open items (for the next pass)

1. **Unkeyed-bone playback semantics — FIXED (§4 item 25).** Noesis poses unkeyed bones at their bind WORLD matrix; every clip here leaves ~3 bones unkeyed (bee/ahf: camera rigs, torch mounts, name plates; the parrot/bee crops also drop real bones). Both animation builders now emit rest-LOCAL keys for every bone a clip does not key.
2. **Noesis timeline oddity — explained.** The slider spans **all clips of the model at once**: the total equals the sum of every clip's key count (ahf 406 ≈ the 401 shown, bee 621 ≈ 618, auk 1176 ≈ 1186). So "329.64 / 618" is a position inside the concatenation (or a cycle-blend between two clips), not a frame of the clip you think you selected. Judge a pose by picking one clip and turning cycle blend (F11) off.
3. **DX10 DDS textures** (fourcc `DX10`, extended header) are unsupported — **EQMV can't read them either** (it prints the same warning). A few ahf/akf body pages fall back to untextured. Fix = BC7/DX10 block decode if you want those pages.
4. **Animated WLD textures** (bitmap lists with frame sleep) render first frame only.
5. **Particles are placeholder markers** — `.pts`/`.prt` parse correctly now, but emitter sprites live in the client's `*Effects` folders and `actoremittersnew.edd` (EQMV documents the EDD layout: 416-byte records, name[64], texture[32], 80 fields; field numbers per EQEmuParticleEditor's data.h). Not integrated.
6. **Classic race animation borrowing** is naive: tracks match by bone-name suffix only. EQMV additionally fits borrowed tracks to the body's bone lengths (pose fitting) and picks the best lender race; not implemented.
7. **Armor `.lay` archives** (`<item>.eqg` with only a `.lay` + textures, e.g. `anasti_sul_cloth.eqg`) hold no geometry — the layout assigns textures to a model living in the race archive. They now reach the character loader and log that explanation (§4 item 19); Noesis then shows its standard "cannot preview" dialog. Could parse EQGL layouts to name the referenced model in the log.
8. **EQG part-bone remap fallback**: parts now use their real weights (§4 item 17), but the *walk-up* fallback for a part bone whose name has no match at all (`ROOT_BONE`, EQMV's loadParts approach) is still unverified on real outfit sets.
9. **Multi-weight vertices** are exact (model-space + `posed·bindInv`); no approximation needed — but `NoeVertWeight` weights are renormalized, which drops zero-weight slots. Fine in practice.
10. **WLD legacy fallback** (archives without actors) pre-poses verts statically with skeleton[0]; no weights/animation. Only hit on odd archives.
11. **Python 3.2 constraints** — no f-strings, no `min/max(default=)`, keep per-pixel loops out of loaders (uncompressed-DDS decode is already the slowest path).
12. **Git history now exists** (`dev` branch; old upstream lives at `_ref_oldplugin/EQNoesisPlugins` for diffing).

## 7b. Modern zones — how the two new formats work

Both formats are documented by **quail** (`github.com/dariusuknuis/quail`: `raw/zon_read.go`, `raw/ter_read.go`, `wce/def/*.yaml`), which is the reader EQMV and the Blender add-on both descend from. Neither EQMV nor the old plugin reads them, so validation is structural rather than pixel-diff: both parsers consume their files exactly (no trailing bytes), and the `.zon` per-vertex LIT counts match the `.ter` vertex counts exactly for every zone tried (arena 6862, ashengate 88776, arginhiz 492298, akhevatwo 221113) — two independent files agreeing is the strongest check available.

- `.zon` instance records: `modelID i32` (**index into the model list**, not a string offset), `instanceID i32` (name offset), translation 3f, rotation 3f, scale f, then `litCount u32` + `litCount` × 4 bytes RGBA when version > 1. Rotations are **RZ, RY, RX** (yaw, pitch, roll) - the composite is `T · Rz(rot0) · Ry(-rot1) · Rx(rot2) · S`.
- `.ter` vertices: v≤2 = pos3 nrm3 uv2 (32 bytes) with a second uv2 array after the faces; v≥3 = pos3 nrm3 tint4 uv2 uv2 (44 bytes). Faces are `{3×u32, material i32, flags u32}`, material index −1 = "FailsafeShader".
- The zone axis map is `(-x,-y,z)`, identical to the EQG map, so `.mod` geometry, `.ter` geometry and `.zon` placements compose without a second change of basis.

Rendered from the .zon so far: **area volumes** as wireframe boxes (`AREA` centre/orientation/extents, same Rz·Ry·Rx order) and **point lights** as small octahedra tinted by `LIGHTCOLOR`; both get their own flat materials. **Baked vertex colours** come from the per-instance `LIT` arrays and the `.ter` tint, with alpha forced to 1.0 because EQ usually stores 0 there. A zone can ship several `.ter` files (`arxmentis` has `ter_am_main` + `ter_arxmentis`) - all are loaded.

Known rough edges: EQ's untextured "Failsafe" blocker planes (arena has 960 such faces) draw flat grey over the floor; the 1.5M-vertex scene budget cuts `arxmentis` off after ~2100 of its 4228 instances (load takes ~10 s there); archives with props but no `.ter`/binary `.zon` (e.g. `nektulos.eqg`) fall back to listing each `.mod`.

## 8. Debugging tips

- Harness first (fast, no GUI), then EQMV headless ground truth, then `?cmode` export, and only then ask the user for viewport screenshots (pause the animation, note which anim is selected).
- `NoeBone` construction errors and loader exceptions are swallowed — add a file-logging wrapper in `eqLoadModel`'s except blocks when chasing a real-host failure.
- Delete `__pycache__` after every deploy; a stale cache once made a fresh deploy silently export nothing.
- The Noesis title bar shows the *sub-model* name (F2 cycles sub-models) — `ahf.eqg` displays as "akf…" when viewing model 2, which once sent me hunting for a nonexistent archive.

---

*Primary sources: Everquest_Model_Viewer (`eqg_viewer.html` — readPFS/readMOD/readMDS/readANI/wldMesh/wldMesh2C/wldSkeleton/decodeTrack/wldMaterial/readPTS/readPRT), the shipped Noesis character loaders for the skinning convention, and numerical diffs against EQMV's posed output on real game data.*

---

## 9. 2026-12-06 — audit against Blockeeeworldz (mukluk4/Blockeeeworldz)

The toy-brick project contains independent readers for the same formats plus notes on what the client
demanded. Every format claim was mapped onto the parsers here and checked against the whole client
(3,807 archives; 100,904 `.mod`, 490 `.mds`, 7,605 `.ani`, 1,141 WLDs). Full write-up:
`AUDIT_BLOCKEEEWORLDZ.md` in the working repo.

**Confirmed (no change):** PFS layout/CRC names, WLD fragment/name encoding, 0x36 counts including the
vertex-texture runs, 0x10/0x12/0x13 layouts (738,421 tracks, all 16-byte frames), shift `/256` and the
8th value as bone scale, bone-space vs model-space vertex conventions, winding, the
`0x30 -> 0x05 -> 0x04 -> 0x03` texture chain, the bitmap list's count field being N-1 (6,981 layered
pages), firstChild+sibling bone trees, conjugated EQG quats, absolute `.ani` timestamps, and the
magic-first texture V rule (21,339 `.bmp`-named files are DDS).

**Fixed in this pass:**

1. Boneless `.mod` models raised `IndexError` on `rest_scales[i]` and were dropped — 55,590 of
   100,889 `.mod` have zero bones, and 895 archives consist entirely of them (all item archives,
   anniversary shields, …). One `rest_scales.append` in the empty-skeleton branch.
2. `.mds` files that declare weight records but store none (`frostfellelfhat.eqg`) unpacked past EOF
   and lost the model; weight records are now read as 36-byte slices and stop at the end.
3. `.ter` read a second UV array unconditionally; 17 terrains do not have one and lost their ground.
   Read it only when the bytes are there.
4. WLD skinned characters had the axis frame applied **twice** to every vertex (`D·W·D⁻¹` on the bone
   matrix and `D` again on the result): grimlings stretched, teeth floated outside the head. The
   bone-space vertex now carries `D` into the matrix. Verified against Everquest_Model_Viewer's rest
   geometry: auk_chr, gmn_chr and globalhuf_chr match to 0.0000 (max 0.000); before, 1.11 units median.
5. Zero pen colour (EQ's "no tint", e.g. every material in `acrylia.s3d`) became a black diffuse and
   painted whole zones black; a zero pen is now white.
6. `T-Pose` is now the **first** clip on every skinned model, so a file opens in its bind pose instead
   of mid-animation.
7. 8-bit BMP palettes are read at their real size (`biClrUsed`), not 256 entries.
8. TGA pages take the DDS V rule (they are decoded top-down); 12 `sky.s3d` pages were double-flipped.
9. PFS names resolve through the entry CRC first, falling back to data-offset order.
10. Outfit/hair/tattoo parts merge through `NoeModel.modelMats`/`texList`/`matList` (the repository
    tree still read `.mats`, which the host does not have).
11. `<model>_default.ani` prop animations attach to `<model>.mod`.

**Still open:** `.dds_layer` compositing needs a DXT decoder (all layer pages are DXT); new-format WLD
(0x1000C800) tracks are unexercised (6 archives, none with a track); `.mds` vertex stride is 32 for
every shipped file but version 3 would need 44; LOD models are listed as separate models; `.lay`
variant tables are ignored.

---

## 10. 2026-12-19 — Hold on T-Pose + Fast Back / Fast Forward clip cycler

Implemented from `ANIMATION_PREVIEW_PLAN.md` (the plan file cites the Blockeeeworldz,
quail-addon and Noesis binary/SDK evidence). New file: `eqlib/eq_animctl.py`; `eqLoadModel` calls
it at the end of the loader and `registerNoesisTypes` registers its Tools entry.

- **Why the old T-Pose-first trick wasn't enough:** Noesis 4.474 auto-plays by default since 3.992
  (`ReadMe.txt:1316`), so the two-key T-Pose is over in 1/30 s. `rapi.setPreviewOption("setAnimPlay", "0")`
  is a one-shot flag read+cleared by the preview animation initialiser (`0x100f9a90` 32-bit /
  `0x180113680` 64-bit); call it on every preview load, never in `registerNoesisTypes`. **But a
  live host capture showed that 0 alone did not hold:** it still read `Animating at 30.0 FPS` /
  `3.15 / 402`, while `noesis.getDataViewerSetting("Disable anim auto-play")` was `'0'` (4.474
  auto-play default on). Setting `noesis.setDataViewerSetting("Disable anim auto-play", "1")`
  during the load made the preview sit on T-Pose with no Animating status (same window capture
  after 6 s). `_disable_autoplay` therefore sets **both**, and both are re-applied on a cycler
  reload. This Data Viewer preference is global and persisted across a graceful restart in our
  test; README documents it (turn it off if other formats should auto-play). Export loads are
  ignored. `setAnimSpeed`/`setAngOfs` in the old docs are stale (not in 4.474); do not use them.
- **No stock clip control exists.** The transport is three buttons — play/pause (0x77), slow speed
  (0x76) and fast speed (0x78) — and a concatenated slider. `Next frame` / `Last frame` are
  alternate tooltips for 0x78/0x76 only in native sequence mode (`aseq->numSeq > 1`), which Python
  cannot create. `Cycle blend` is a material blend-mode toggle, not animation. No API gives the
  current clip/frame/time or lets a Python plugin add preview buttons; `getInternalViewData` is an
  opaque camera blob (used only for view preservation here).
- **Cycler (modal tool; safe reload context):** Tools → *EverQuest Animation Cycler* opens a
  `noewin` window (`<< Fast Back`, `T-Pose (bind pose)`, `Fast Forward >>`, `Close`, and
  `Clip i of N: name`). A button only records the action and closes the modal window; the tool
  method then captures the view (`noesis.setPreviewModuleRAPI` + `rapi.getInternalViewData`), sets
  `_pending = {normalized path, index}`, calls `noesis.openFile(original path)`, restores the view,
  and reopens the window. This follows shipped `tool_preserve_view.py` (openFile from tool-method
  context, not from inside a WndProc). The loader consumes pending only when path+state match;
  it attaches `[chosen clip]` to the primary model and, by name, to other models (missing clip →
  their T-Pose), then re-applies both autoplay controls. So the preview holds at the chosen clip's
  first frame; close the window and press F8 there to play just that clip. A fresh/manual load
  rebuilds the full catalog and resets to T-Pose; a mismatched pending is ignored; no-animation
  loads never call either control.
- **Catalog/state:** full original clip list from the model with the most animations (primary),
  `T-Pose` index 0, EQ order preserved. Selection is by exact index on the primary (handles
  `globalhuf_chr.s3d`'s 14 duplicate names), by clip name on other models. `ahf.eqg` secondary
  `akf` is T-Pose-only and stays at T-Pose. Static zones/T-Pose-only model cycler buttons are disabled.
- **Tests (offline, 34/34):** `_audit/test_animctl.py` runs the real loaders and `eqLoadModel`
  through the `_eqtest` stubs with recorders for `setAnimPlay` / `setDataViewerSetting` / `openFile`:
  ahf initial catalog, T-Pose[0], both autoplay controls; Fast Forward → `[CRMP_BA_1]` + akf
  fallback; wraps both ways; T-Pose button; fresh `gmf_chr.s3d` rebuild; export guard; pending
  mismatch; `globalhuf` 159/14 dup + exact index 144 → `D03B`; no-animation load. Existing
  `_eqtest/test_plugin.py` loaders unchanged.
- **Live host validation:** a real Noesis launch with `ahf.eqg` reaches `loader returned 1, models=2`
  and logs `applied catalog=14 current=0 autoplay_off=True`. Window-only PrintWindow captures (not
  desktop) showed auto-play (`3.15 / 402`, `Animating at 30.0 FPS`) with the old settings and held
  T-Pose with no animation status after the persistent setting was turned on. A temporary Win32
  timer called `open_cycler_tool` directly after the load (not via the Tools menu): the real noewin
  window showed `Clip 1 of 14: T-Pose (bind pose)` and all controls; BM_CLICK on `Fast Forward >>`
  reopened it as `Clip 2 of 14: CRMP_BA_1` (new HWND) with `applied catalog=14 current=1
  autoplay_off=True` in the loader log; BM_CLICK on `Close` ended the tool. Reload captures matched
  T-Pose (CRMP_BA_1 frame 0 is rest-like), so pose change was not visually judged. **Still to check
  by real menu/F8**: actual Tools item click, Fast Back/T-Pose/wrap, view preserved, close + F8
  playback of the selected clip, reopening. The temporary timer plugin is not part of the repo.

Known boundaries: each cycler click reloads the archive (view data is preserved, not all preview
state); no loop/reverse flags exist for EQ characters; `EQGANLDEF` defaults remain unread;
`T-Pose` is bind/rest pose, not `STND`. Also note pre-existing: `eq_zone.load_zone:44` requests
`with_anims=False` yet `build_actor_models:587-592` still adds a lone T-Pose to named WLD zone actors
(T-Pose-only).

---

## 11. 2026-12-19 — Real-time playback after a Blender MCP comparison (30 fps preview override)

After the cycler landed, a Blender 5.3 + MCP for Blender check (`ae3.eqg` imported via the quail
add-on, scene 24 fps, `walk_ba_1_ae3` = 33 keys over 1333 ms, viewport captures at frames 1–31)
showed the EQ actions are smooth there: quail maps source absolute ms onto the scene's 24 fps
timeline, and Blender's default keyframe interpolation is BEZIER/AUTO_CLAMPED. In Noesis the
remaining defect was **playback speed/timing**, not interpolation.

**Measured in the live host (before the fix):** with `ahf.eqg` autoplaying, the status read
`Animating at 30.0 FPS`, and two window captures ~2.0 s apart read `27.41 / 402` -> `94.91 / 402`
(67.5 units / 2.0 s = 30 units/s). The 402 total is ~sum of per-clip sampled key frames, while the
source clips sum to 25.53 s (+ T-Pose), so the run lasted ~13.4 s — about **1.9× too fast** (ahf clips were
declared 15.2–16.3 fps). **Root cause:** `NoeKeyFramedAnim.frameRate` controls how many frames
the host samples; preview playback runs the concatenated timeline at the **preview rate override
(30 fps when Data Viewer → Other → `Always use anim framerate` is off)**, not the declared
per-clip rate. Declaring `keys / duration` (EQG) or `1000/min_sleep` (WLD) shrank the sampled frame
count without changing the seconds timeline, so playback sped up.

**Fix:** every `NoeKeyFramedAnim` now declares **30.0 fps**: `eq_character._build_ani_from_eqga`
(was first-track-count/max_time), `eq_wldbuild.build_wld_anims_multi` (was 1000/min_sleep) and
`build_bind_pose_anim` (already 30). Key times remain the real source seconds, so the sample count
is duration×30 and playback at 30 fps is real time. **After:** the same ahf load shows 759 total
units; two captures 2.13 s apart read `21.65 / 759` -> `85.33 / 759` = 63.68 units / 2.13 s =
29.9 units/s; `759/30 = 25.3 s` ≈ source 25.53 s + integer per-clip rounding. Samples go from
~15 to 30 per second, matching the smoothness of Blender's 24 fps timeline.

**Interpolation left alone (LINEAR).** Measured on the imported ae3 actions: the max Bezier-vs-
linear difference at subkey midpoints is tiny for body motion (walk 0.29°, nrun 0.19°, idle 0.17°,
stun 0.17°, turn 0.03°); only small bones reach 1.5–4° in crmp/flch/gcst/jmp, and one slpr pinky
8.2°. Bezier curvature does not explain the visible difference; the timebase/30 Hz sampling did.
If a future clip needs easing, consider `NOEKF_INTERPOLATE_CATMULLROM`/Hermite only after a visual
test — do not swap blindly.

Validation: 34/34 offline (added: every loaded ahf anim declares 30 fps); live Noesis timing above;
Blender MCP was driven via its localhost:9876 JSON socket (quail import, frame set, viewport shots).
The UI click-through checks from §10 are still open.
