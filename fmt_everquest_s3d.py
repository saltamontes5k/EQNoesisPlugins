from inc_noesis import *
import os
import noesis
import rapi

from eqlib.eq_pfs import PfsArchive
from eqlib.eq_const import *

# Diagnostic log for real-host failures (Noesis swallows print output).
# Keep it in the OS temp dir - never a developer-specific absolute path.
_DEBUG_LOG = os.path.join(os.environ.get('TEMP') or os.environ.get('TMP') or '.',
                          'noeseq_debug.log')


def _dbg(message):
    try:
        handle = open(_DEBUG_LOG, 'a')
        handle.write(str(message) + '\n')
        handle.close()
    except Exception:
        pass


def registerNoesisTypes():
    handle = noesis.register("EverQuest S3D/EQG", ".s3d")
    noesis.setHandlerTypeCheck(handle, eqCheckType)
    noesis.setHandlerLoadModel(handle, eqLoadModel)

    handle2 = noesis.register("EverQuest S3D/EQG", ".eqg")
    noesis.setHandlerTypeCheck(handle2, eqCheckType)
    noesis.setHandlerLoadModel(handle2, eqLoadModel)

    # Tools > EverQuest Animation Cycler: Fast Back / Fast Forward clip
    # buttons plus the T-Pose jump.  The format loader feeds this module the
    # full clip catalog and pauses autoplay on every preview load.
    from eqlib.eq_animctl import register_cycler_tool
    register_cycler_tool()

    # No noesis.logPopup() here: it pops a modal Debug Log window on every
    # startup. Debugging trick that does work in the host: temporarily add
    # logPopup() above and redirect sys.stdout to a file at the top of
    # eqLoadModel - Noesis swallows printed output otherwise.
    print("[EQ] Plugin registered OK")
    return 1


def eqCheckType(data):
    try:
        if len(data) < 12:
            return 0
        bs = NoeBitStream(data)
        bs.readInt()
        magic = bs.readUInt()
        version = bs.readInt()
        if magic == 0x20534650 and (version == 0x00010000 or version == 0x00020000):
            return 1
    except:
        pass
    return 0


_CONTENT_ZONE = 0
_CONTENT_CHARACTER = 1
_CONTENT_EQUIPMENT = 2
_CONTENT_UNKNOWN = 3


def _detect_content_type(archive):
    file_names = [f.lower() for f in archive.get_file_names()]

    has_chr_name = any('_chr' in fn for fn in file_names) or any('chr2' in fn for fn in file_names)
    has_obj_name = any('_obj' in fn for fn in file_names)
    has_mod = any(fn.endswith('.mod') for fn in file_names)
    has_mds = any(fn.endswith('.mds') for fn in file_names)
    has_ani = any(fn.endswith(('.ani', '.anl')) for fn in file_names)
    has_wld = any(fn.endswith('.wld') for fn in file_names)
    has_pts = any(fn.endswith('.pts') for fn in file_names)
    has_prt = any(fn.endswith('.prt') for fn in file_names)
    has_eff = any(fn.endswith('.eff') for fn in file_names)
    has_zon = any(fn.endswith('.zon') for fn in file_names)
    has_lay = any(fn.endswith('.lay') for fn in file_names)
    has_ter = any(fn.endswith('.ter') for fn in file_names)

    # A modern zone archive has no .wld at all: the ground is a .ter and the
    # props are .mod files placed by a .zon. Check this before the .mod rules
    # below, or such archives land in the character/equipment paths.
    if has_ter or (has_zon and has_mod):
        return _CONTENT_ZONE

    if has_mod or has_mds:
        if has_ani or has_zon or has_lay:
            return _CONTENT_CHARACTER
        for fn in file_names:
            bn = fn.rsplit('.', 1)[0].lower()
            if bn.startswith('it') and len(bn) >= 4:
                return _CONTENT_EQUIPMENT
        if has_chr_name:
            return _CONTENT_CHARACTER
        return _CONTENT_EQUIPMENT

    if has_chr_name and not has_obj_name:
        return _CONTENT_CHARACTER

    if has_wld:
        if has_obj_name:
            return _CONTENT_ZONE
        if not has_chr_name:
            return _CONTENT_ZONE

    if has_zon or has_ter:
        return _CONTENT_ZONE

    # Geometry-free archives (armor .lay + textures, .pts/.prt/.eff effects)
    # have nothing to build. Route them through the character/equipment loader
    # so it can say what they are; the zone loader would just return 0 silently.
    if not has_wld and not has_mod and not has_mds and (has_lay or has_pts or has_prt or has_eff):
        return _CONTENT_CHARACTER

    return _CONTENT_ZONE


def eqLoadModel(data, mdlList):
    print("[EQ] LoadModel called, data size=%d" % len(data))
    _dbg("[EQ] load start size=%d" % len(data))

    try:
        archive = PfsArchive.from_bytes(data)
        print("[EQ] Archive has %d files" % len(archive.files))
    except Exception as e:
        print("[EQ] Archive parse failed: %s" % str(e))
        import traceback
        _dbg("[EQ] archive parse failed: %s\n%s" % (str(e), traceback.format_exc()))
        traceback.print_exc()
        return 0

    content_type = _detect_content_type(archive)
    type_names = {0:"ZONE", 1:"CHARACTER", 2:"EQUIPMENT"}
    print("[EQ] Content type: %s" % type_names.get(content_type, "?"))
    _dbg("[EQ] content type=%d" % content_type)

    result = 0
    try:
        if content_type == _CONTENT_ZONE:
            print("[EQ] Calling zone loader...")
            from eqlib.eq_zone import load_zone
            result = load_zone(archive, mdlList)
            print("[EQ] Zone result=%d, models=%d" % (result, len(mdlList)))
        elif content_type == _CONTENT_CHARACTER:
            print("[EQ] Calling character loader...")
            from eqlib.eq_character import load_character
            result = load_character(archive, mdlList)
            print("[EQ] Character result=%d, models=%d" % (result, len(mdlList)))
        else:
            print("[EQ] Calling equipment loader...")
            from eqlib.eq_equipment import load_equipment
            result = load_equipment(archive, mdlList)
            print("[EQ] Equipment result=%d, models=%d" % (result, len(mdlList)))
    except Exception as e:
        print("[EQ] Load failed: %s" % str(e))
        import traceback
        _dbg("[EQ] load failed: %s\n%s" % (str(e), traceback.format_exc()))
        traceback.print_exc()
        return 0
    _dbg("[EQ] loader returned %d, models=%d" % (result, len(mdlList)))

    # Diagnostic only: the checks come from Everquest_Model_Viewer's preflight()
    # and never affect what was loaded. Keep the log bounded on big archives.
    if result:
        try:
            from eqlib.eq_preflight import run_preflight
            arc_path = ''
            try:
                arc_path = rapi.getLastCheckedName()
            except Exception:
                pass
            findings = run_preflight(archive, mdlList, content_type, arc_path)
            problems = [f for f in findings if f[0] in ('bad', 'warn')]
            print("[EQ Preflight] %d error(s), %d warning(s)"
                  % (sum(1 for f in findings if f[0] == 'bad'),
                     sum(1 for f in findings if f[0] == 'warn')))
            for severity, message in problems[:20]:
                print("[EQ Preflight] %s: %s" % (severity.upper(), message))
            if len(problems) > 20:
                print("[EQ Preflight] ... and %d more" % (len(problems) - 20))
        except Exception as e:
            print("[EQ Preflight] checks failed: %s" % str(e))
            _dbg("[EQ] preflight failed: %s" % str(e))
    _dbg("[EQ] done result=%d models=%d" % (result, len(mdlList)))

    # Preview only: hold on the synthetic T-Pose clip and let the clip-cycler
    # tool window step through animations.  apply_preview_animations() no-ops
    # for exports and for archives without animations.
    if result:
        try:
            from eqlib.eq_animctl import apply_preview_animations
            try:
                _preview_path = rapi.getLastCheckedName() or ''
            except Exception:
                _preview_path = ''
            preview_state = apply_preview_animations(mdlList, _preview_path)
            _dbg("[EQ Anim] applied catalog=%d current=%d autoplay_off=%s" % (
                len(preview_state.get('catalog') or []), preview_state.get('current', 0),
                preview_state.get('autoplay_disabled')))
        except Exception as e:
            print("[EQ Anim] preview setup failed: %s" % str(e))
            _dbg("[EQ Anim] preview setup failed: %s" % str(e))
    return result
