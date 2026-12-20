"""Preview animation controls for NoesisEQ.

Noesis 4.474 has no clip-level animation control.  Its preview toolbar has only
play/pause plus speed up/down (and, for native animation-sequence data,
next/last frame); a flat list of NoeKeyFramedAnim clips is concatenated onto one
slider.  This module therefore does two small things:

* stops Noesis auto-playing our animations at load, so frame 0 -- the synthetic
  "T-Pose" bind-pose clip -- is held.  It clears the per-load setAnimPlay
  request and enables Noesis's persistent Data Viewer "Disable anim auto-play"
  preference; 4.474's default auto-play overrides the loader request alone;
* adds a Tools window whose Fast Back / Fast Forward buttons select the previous/
  next clip and reload the preview with that one clip at index 0.  The window
  also has a T-Pose button.  Initial loads keep the complete clip list and
  T-Pose first; the reload only hands Noesis the selected clip, so F8 plays just
  that clip and the stock frame slider covers it alone.

The reload goes through the ordinary noesis.openFile path, so it works for every
archive type our format loader handles.  Per-clip state is module-global: the
loader calls apply_preview_animations() on every preview load.  It is deliberately
ignored for exports (noesis.noesisIsExporting()).

Python 3.2 compatible: no f-strings, no keyword-only syntax.
"""

import os

import noesis
import rapi


_TPOSE = "T-Pose"
_TPOSE_LABEL = "T-Pose (bind pose)"

# Persistent state for the currently loaded archive.  "catalog" is the complete
# original clip list: [T-Pose, ...source clips...].  It survives clip reloads so
# Fast Forward/Back can keep walking the full list while the preview model only
# carries the selected clip.
_state = {
    "path": "",
    "open_path": "",
    "catalog": [],
    "current": 0,
    "primary_index": -1,
}

# Set by the cycler immediately before noesis.openFile.  The loader consumes it.
_pending = None

_window = None
_window_controls = {}
_noewin = None
_ui_action = None


def _normalize_path(path):
    """Comparison key for archive paths (Windows case/backslash insensitive)."""
    try:
        if not path:
            return ""
        return os.path.normcase(os.path.abspath(path))
    except Exception:
        return path or ""


def _anims(mdl):
    try:
        return getattr(mdl, "anims", None) or []
    except Exception:
        return []


def _is_exporting():
    try:
        fn = getattr(noesis, "noesisIsExporting", None)
        if fn is not None:
            return bool(fn())
    except Exception:
        pass
    try:
        fn = getattr(rapi, "noesisIsExporting", None)
        if fn is not None:
            return bool(fn())
    except Exception:
        pass
    return False


def _disable_autoplay(mdl_list):
    """Hold the first clip at frame 0 instead of Noesis auto-playing it.

    Noesis 4.474 has TWO layers: the loader request (one-shot setAnimPlay) and
    the persistent Data Viewer option "Disable anim auto-play", whose default 0
    (auto-play on) overrides our loader request.  Both are set, otherwise the
    preview keeps animating past T-Pose even though setAnimPlay accepted 0.
    """
    if not any(_anims(m) for m in mdl_list):
        return False
    ok_play = False
    try:
        rapi.setPreviewOption("setAnimPlay", "0")
        ok_play = True
    except Exception as e:
        print("[EQ] setAnimPlay 0 failed: %s" % str(e))
    ok_pref = _set_disable_auto_play()
    return ok_play and ok_pref


def _set_disable_auto_play():
    """Turn on the persistent Data Viewer 'Disable anim auto-play' option.

    The default in 4.474 is auto-play on.  The setting is global/persistent;
    without it, setAnimPlay 0 is overridden and the preview still plays past
    T-Pose.  The openDataViewer fallback covers a session where the Data Viewer
    has never been created yet (the getter/setter APIs need it open).
    """
    try:
        noesis.setDataViewerSetting("Disable anim auto-play", "1")
        return True
    except Exception:
        pass
    try:
        opened = noesis.openDataViewer()
    except Exception:
        return False
    if not opened:
        return False
    try:
        try:
            noesis.setDataViewerSetting("Disable anim auto-play", "1")
            return True
        except Exception:
            return False
    finally:
        try:
            noesis.closeDataViewer()
        except Exception:
            pass


def _put_tpose_first(mdl_list):
    """Defensive: make the synthetic T-Pose clip index 0 on a fresh load."""
    for mdl in mdl_list:
        anims = list(_anims(mdl))
        if not anims:
            continue
        idx = -1
        for i in range(len(anims)):
            if getattr(anims[i], "name", None) == _TPOSE:
                idx = i
                break
        if idx > 0:
            tpose = anims.pop(idx)
            anims.insert(0, tpose)
            try:
                mdl.anims = anims
            except Exception:
                pass


def _catalog_from_models(mdl_list):
    """Complete clip catalog from the model with the most animations.

    Returns (names, primary_index).  names[0] is T-Pose whenever a T-Pose clip
    is present.  The model with the most clips is the primary: it drives the
    index-exact selection so duplicate clip names (globalhuf has 14) stay
    unambiguous.  Other models in the archive are matched by clip name.
    """
    best_i = -1
    best_n = 0
    for i in range(len(mdl_list)):
        n = len(_anims(mdl_list[i]))
        if n > best_n:
            best_n = n
            best_i = i
    if best_i < 0:
        return [], -1
    names = []
    for anim in _anims(mdl_list[best_i]):
        name = getattr(anim, "name", None)
        if not name:
            name = "clip_%d" % len(names)
        names.append(str(name))
    return names, best_i


def _apply_selection(mdl_list, catalog, sel, primary_index):
    """Leave each model carrying just the selected clip (index 0)."""
    want = catalog[sel] if 0 <= sel < len(catalog) else None
    for mi in range(len(mdl_list)):
        mdl = mdl_list[mi]
        anims = list(_anims(mdl))
        if not anims:
            continue
        chosen = None
        if mi == primary_index and 0 <= sel < len(anims):
            chosen = anims[sel]
        elif want is not None:
            for a in anims:
                if getattr(a, "name", None) == want:
                    chosen = a
                    break
        if chosen is None:
            # The model lacks the selected clip (e.g. ahf.eqg's T-Pose-only
            # secondary model): hold it in its own bind pose.
            for a in anims:
                if getattr(a, "name", None) == _TPOSE:
                    chosen = a
                    break
        if chosen is None:
            chosen = anims[0]
        try:
            mdl.anims = [chosen]
        except Exception:
            pass


def apply_preview_animations(mdl_list, path=""):
    """Apply paused T-Pose/autoplay policy and clip-cycler state to a preview load.

    Called at the end of eqLoadModel on successful preview loads.  Returns the
    state dict (useful for tests).  No-ops when loading for an exporter.
    """
    global _pending
    if _is_exporting():
        return _state

    if not path:
        try:
            path = noesis.getOpenPreviewFile() or ""
        except Exception:
            path = ""
    key = _normalize_path(path)
    pend = _pending
    _pending = None

    # A reload requested by one of our cycler buttons carries a complete catalog
    # in _state.  Any other load (new archive, manual reload) rebuilds it fresh.
    from_cycler = (pend is not None and
                   key == pend.get("path") and
                   len(_state.get("catalog") or []) > 0)
    if from_cycler:
        catalog = list(_state.get("catalog") or [])
        sel = pend.get("index", 0)
        try:
            sel = int(sel)
        except Exception:
            sel = 0
        if sel < 0 or sel >= len(catalog):
            sel = 0
        primary_index = _state.get("primary_index", -1)
        _apply_selection(mdl_list, catalog, sel, primary_index)
        current = sel
    else:
        _put_tpose_first(mdl_list)
        catalog, primary_index = _catalog_from_models(mdl_list)
        current = 0

    _state["path"] = key
    _state["open_path"] = path or ""
    _state["catalog"] = catalog
    _state["current"] = current
    _state["primary_index"] = primary_index

    _state["autoplay_disabled"] = _disable_autoplay(mdl_list)
    _update_window_state()
    return _state


def _clip_title(index):
    cat = _state.get("catalog") or []
    if index < 0 or index >= len(cat):
        return ""
    name = cat[index]
    if name == _TPOSE:
        return _TPOSE_LABEL
    return name


def _window_text():
    cat = _state.get("catalog") or []
    if not cat:
        return "No animation clips in the current archive."
    cur = _state.get("current", 0)
    if cur < 0 or cur >= len(cat):
        cur = 0
    return "Clip %d of %d:  %s" % (cur + 1, len(cat), _clip_title(cur))


def _update_window_state():
    w = _window
    if w is None or not getattr(w, "hWnd", None) or _noewin is None:
        return
    try:
        label_ctl = w.getControlByIndex(_window_controls.get("label", -1))
        if label_ctl is not None and label_ctl.hWnd:
            _noewin.user32.SetWindowTextW(label_ctl.hWnd, _window_text())
    except Exception:
        pass
    enabled = len(_state.get("catalog") or []) > 1
    for key in ("back", "tpose", "forward"):
        idx = _window_controls.get(key, -1)
        if idx >= 0:
            try:
                w.enableControlByIndex(idx, enabled)
            except Exception:
                pass


def _capture_view():
    try:
        if noesis.isPreviewModuleRAPIValid():
            noesis.setPreviewModuleRAPI()
            return rapi.getInternalViewData()
    except Exception:
        pass
    return None


def _restore_view(view_data):
    if view_data is None:
        return
    try:
        if noesis.isPreviewModuleRAPIValid():
            noesis.setPreviewModuleRAPI()
            rapi.setInternalViewData(view_data)
    except Exception:
        pass


def _select_index(index):
    """Reload the preview with catalog[index] as the single active clip."""
    global _pending
    cat = _state.get("catalog") or []
    if not cat:
        return 0
    if index < 0 or index >= len(cat):
        return 0
    path = _state.get("open_path") or ""
    if not path:
        try:
            path = noesis.getOpenPreviewFile() or ""
        except Exception:
            path = ""
    if not path:
        return 0
    view_data = _capture_view()
    _pending = {"path": _normalize_path(path), "index": int(index)}
    try:
        noesis.openFile(path)
    except Exception as e:
        _pending = None
        print("[EQ Anim] clip reload failed: %s" % str(e))
        return 0
    _restore_view(view_data)
    _update_window_state()
    return 1


def _step(delta):
    cat = _state.get("catalog") or []
    if len(cat) <= 1:
        return 0
    cur = _state.get("current", 0)
    if cur < 0 or cur >= len(cat):
        cur = 0
    return _select_index((cur + delta) % len(cat))


def _request_ui_action(action, noeWnd):
    """Record a button action, then leave the modal loop so the tool method can
    do the view-preserving reload (noesis.openFile has shipped precedent only
    from a tool-method context, not from inside a noewin WndProc callback)."""
    global _ui_action
    _ui_action = action
    try:
        noeWnd.closeWindow()
    except Exception:
        pass
    return True


def _on_back(noeWnd, controlId, wParam, lParam):
    return _request_ui_action("back", noeWnd)


def _on_forward(noeWnd, controlId, wParam, lParam):
    return _request_ui_action("forward", noeWnd)


def _on_tpose(noeWnd, controlId, wParam, lParam):
    return _request_ui_action("tpose", noeWnd)


def _ensure_window():
    """Create (or return) the clip-cycler dialog window."""
    global _window, _window_controls, _noewin
    w = _window
    if w is not None and getattr(w, "hWnd", None):
        return w
    try:
        import noewin
        _noewin = noewin
        w = noewin.NoeUserWindow("EverQuest Animation Cycler", "EQAnimCyclerWindow", 600, 166)
        rect = noewin.getNoesisWindowRect()
        if rect:
            # rect is (left, top, right, bottom)
            w.x = rect[0] + max(0, ((rect[2] - rect[0]) - 600) // 2)
            w.y = rect[1] + 72
        if not noesis.getWindowHandle():
            w.becomeStandaloneWindow()
        if not w.createWindow():
            _window = None
            return None
        w.setFont("Arial", 14)
        label_i = w.createStatic("No animation clips in the current archive.", 16, 12, 572, 24)
        hint_i = w.createStatic("Fast Back / Fast Forward show the previous/next clip at its first frame. Close this window, then press F8 in the Noesis preview to play/pause.", 16, 40, 572, 38)
        back_i = w.createButton("<< Fast Back", 16, 88, 150, 32, _on_back)
        tpose_i = w.createButton("T-Pose (bind pose)", 176, 88, 170, 32, _on_tpose)
        fwd_i = w.createButton("Fast Forward >>", 356, 88, 150, 32, _on_forward)
        close_i = w.createButton("Close", 514, 88, 72, 32, _on_close)
        _window = w
        _window_controls = {"label": label_i, "back": back_i, "tpose": tpose_i,
                            "forward": fwd_i, "close": close_i, "hint": hint_i}
        _update_window_state()
        return w
    except Exception as e:
        import traceback
        print("[EQ Anim] cycler window failed: %s" % str(e))
        traceback.print_exc()
        _window = None
        _window_controls = {}
        return None


def _on_close(noeWnd, controlId, wParam, lParam):
    try:
        noeWnd.closeWindow()
    except Exception:
        pass
    return True


def _run_ui_action(action):
    if action == "back":
        return _step(-1)
    if action == "forward":
        return _step(1)
    if action == "tpose":
        return _select_index(0)
    return 0


def open_cycler_tool(toolIndex=0):
    """Tools menu entry: run the modal clip-cycler window.

    Noesis's shipped tool_preserve_view.py demonstrates noesis.openFile() from
    a tool method; it does not demonstrate a file load from inside a noewin
    WndProc callback.  So the buttons only close the modal window; after
    doModal() returns we reload (preserving view) from this tool-method
    context, then reopen the window with the new clip state.
    """
    global _ui_action
    while True:
        w = _ensure_window()
        if w is None:
            return 0
        _ui_action = None
        w.doModal()
        action = _ui_action
        _ui_action = None
        if not action:
            break
        _run_ui_action(action)
    return 0


def register_cycler_tool():
    """Register the Tools > EverQuest Animation Cycler entry (idempotent)."""
    try:
        return noesis.registerTool(
            "EverQuest Animation Cycler", open_cycler_tool,
            "Cycle EverQuest animation clips with Fast Back / Fast Forward buttons."
        )
    except Exception as e:
        print("[EQ Anim] registerTool failed: %s" % str(e))
        return 0


def _reset_for_tests():
    """Clear module state (tests only)."""
    global _pending, _window, _window_controls, _noewin, _ui_action
    _state["path"] = ""
    _state["open_path"] = ""
    _state["catalog"] = []
    _state["current"] = 0
    _state["primary_index"] = -1
    _state["autoplay_disabled"] = False
    _pending = None
    _window = None
    _window_controls = {}
    _noewin = None
    _ui_action = None
