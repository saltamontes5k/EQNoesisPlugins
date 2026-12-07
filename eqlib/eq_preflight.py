"""Client-side pre-flight checks for EverQuest archives.

Port of the practical checks in Everquest_Model_Viewer's preflight(): rules that
were found by loading custom items in the RoF2 client, not guesses. Everything
here is diagnostic - it never changes the model being loaded.

A material with more than 2400 triangles is skipped *silently* by the client,
so it is the one check that means "this part will not exist in game".
"""
import os
import struct

from eqlib.eq_mat43 import model_material_lists

MAT_TRI_LIMIT = 2400


def _names(archive):
    return set(name.lower() for name in archive.get_file_names())


def _has_texture(names, name):
    low = (name or '').lower()
    if not low:
        return False
    if low in names:
        return True
    stem = low.rsplit('.', 1)[0]
    for ext in ('.dds', '.bmp', '.tga'):
        if stem + ext in names:
            return True
    return False


def check_material_triangles(mdl_list):
    """EQG only: the client drops any material above MAT_TRI_LIMIT triangles.

    Counts are per built model, NOT summed across models: an equipment archive
    builds hundreds of models that all reuse names like 'Material#1'.
    """
    out = []
    for mdl in mdl_list:
        counts = {}
        for mesh in mdl.meshes:
            name = getattr(mesh, 'matName', '') or ''
            counts[name] = counts.get(name, 0) + len(getattr(mesh, 'indices', [])) // 3
        for name, count in counts.items():
            if count > MAT_TRI_LIMIT:
                label = getattr(mdl, 'name', '') or 'model'
                out.append(('bad', '%s: material %s has %d triangles; the client '
                                   'skips it above %d (no error is shown)'
                                   % (label, name or '(unnamed)', count, MAT_TRI_LIMIT)))
    return out


def check_missing_textures(archive, mdl_list):
    """Every material texture should be in this archive (or another loaded one)."""
    names = _names(archive)
    missing = {}
    for mdl in mdl_list:
        for mat in model_material_lists(mdl)[1]:
            tex = getattr(mat, 'texName', '') or ''
            if not tex or _has_texture(names, tex):
                continue
            users = missing.setdefault(tex.lower(), set())
            users.add(getattr(mdl, 'name', '') or getattr(mat, 'name', '') or 'model')
    out = []
    for tex, users in missing.items():
        out.append(('warn', 'texture %s is not in this archive (used by %s); it '
                            'only appears if another loaded archive has it'
                            % (tex, ', '.join(sorted(users)[:4]))))
    return out


def check_animation_sidecars(archive):
    """Each frame named by an animated-texture .txt must exist in the archive."""
    names = _names(archive)
    out = []
    for fn in archive.get_file_names():
        if not fn.lower().endswith('.txt'):
            continue
        data = archive.get_file(fn)
        if not data:
            continue
        try:
            lines = [line.strip() for line in
                     data.decode('latin-1', errors='replace').replace('\r', '\n').split('\n')
                     if line.strip()]
            count = int(lines[0])
            frames = lines[2:2 + count]
        except (IndexError, ValueError, AttributeError):
            continue  # not an animation sidecar
        for frame in frames:
            frame = frame if frame.lower().endswith('.dds') else frame + '.dds'
            if frame.lower() not in names:
                out.append(('bad', '%s: animation frame %s is not in the archive'
                                   % (fn, frame)))
    return out


def check_dds_headers(archive):
    """Cheap DDS header checks: power-of-two size and stored mip levels.

    Brightness/alpha of individual stored mips is deliberately NOT checked: it
    needs a full DXT decode per level, which is far too slow for Python 3.2 in
    the Noesis loader. The offline scanner reports the levels instead.
    """
    out = []
    mipped = []
    for fn in archive.get_file_names():
        if not fn.lower().endswith('.dds'):
            continue
        data = archive.get_file(fn)
        if not data or len(data) < 128 or data[:4] != b'DDS ':
            continue
        flags = struct.unpack_from('<I', data, 8)[0]
        height = struct.unpack_from('<I', data, 12)[0]
        width = struct.unpack_from('<I', data, 16)[0]
        mip_count = struct.unpack_from('<I', data, 28)[0] if flags & 0x20000 else 0
        if width <= 0 or height <= 0:
            continue
        if (width & (width - 1)) or (height & (height - 1)):
            out.append(('warn', '%s: %dx%d is not a power of two; stock textures '
                                'always are' % (fn, width, height)))
        if mip_count <= 1:
            continue
        mipped.append(fn)
        pixel_flags = struct.unpack_from('<I', data, 80)[0]
        fourcc = struct.unpack_from('<I', data, 84)[0]
        bpp = struct.unpack_from('<I', data, 88)[0]
        w0, h0 = width, height
        if pixel_flags & 0x4:
            block = 8 if fourcc == 0x31545844 else 16
            need = ((w0 + 3) // 4) * ((h0 + 3) // 4) * block
        else:
            need = w0 * h0 * (bpp // 8 if bpp else 4)
        if len(data) - 128 < need:
            out.append(('bad', '%s: DDS header is shorter than its first mip level'
                               % fn))
        elif len(data) - 128 < need + max(1, (w0 // 2 + 3) // 4) * \
                max(1, (h0 // 2 + 3) // 4) * (8 if fourcc == 0x31545844 else 16):
            # Only meaningful for compressed data; the uncompressed case is
            # approximate, so report it as a warning rather than an error.
            if pixel_flags & 0x4:
                out.append(('bad', '%s: header promises %d mips but the file holds '
                                   'fewer' % (fn, mip_count)))
    if mipped:
        out.append(('info', '%d textures store mip levels (%s); stock textures '
                            'store none and a dark mip goes black at a distance'
                            % (len(mipped), ', '.join(mipped[:4]))))
    return out


def parse_registry(data):
    """OnDemandResources.txt: archive^FILE^NAME^KIND per line."""
    text = data.decode('latin-1', errors='replace') if isinstance(data, bytes) else str(data)
    lines = text.split('\n')
    crlf = sum(1 for line in lines if line.endswith('\r'))
    rows = []
    for i, line in enumerate(lines):
        line = line[:-1] if line.endswith('\r') else line
        if not line.strip():
            continue
        parts = line.split('^')
        rows.append({
            'arc': parts[0] or '',
            'file': (parts[1] if len(parts) > 1 else '').strip(),
            'name': (parts[2] if len(parts) > 2 else '').strip(),
            'kind': (parts[3] if len(parts) > 3 else '').strip(),
            'line': i + 1,
        })
    return {'rows': rows, 'crlf': crlf, 'lf': len(lines) - 1 - crlf}


def check_registry(archive, archive_name, registry, registry_name):
    """Registry rows for this archive: presence, kind, name, case and ID clashes."""
    if not registry:
        return []
    out = []
    arc_low = (archive_name or '').lower()
    by_file = {}
    by_arc = {}
    for row in registry['rows']:
        by_file.setdefault(row['file'].lower(), []).append(row)
        by_arc.setdefault(row['arc'].lower(), []).append(row)

    ids = []
    for fn in archive.get_file_names():
        low = fn.lower()
        if low.startswith('col_'):
            continue
        if low.endswith('.mod'):
            kind = 'EQGM'
        elif low.endswith('.ani'):
            kind = 'EQGA'
        elif low.endswith('.anl'):
            kind = 'EQAL'
        else:
            continue
        if kind == 'EQGM':
            ids.append(fn[:-4].upper())
        rows = by_file.get(low, [])
        expected = fn.rsplit('.', 1)[0].upper() + ('_ACTORDEF' if kind == 'EQGM' else '')
        if not rows:
            out.append(('bad' if kind == 'EQGM' else 'warn',
                        '%s: no line in %s (expected %s^%s^%s^%s)'
                        % (fn, registry_name, archive_name, fn.upper(), expected, kind)))
            continue
        here = [row for row in rows if row['arc'].lower() == arc_low]
        if not here:
            out.append(('bad', '%s: %s points it at %s, not %s'
                               % (fn, registry_name,
                                  ', '.join(row['arc'] for row in rows), archive_name)))
            continue
        if len(here) < len(rows):
            out.append(('warn', '%s: also listed for %s; only one archive should '
                                'claim it' % (fn, ', '.join(row['arc'] for row in rows
                                                            if row not in here))))
        for row in here:
            if row['kind'] != kind:
                out.append(('warn', '%s: line %d says %s, expected %s'
                                   % (fn, row['line'], row['kind'] or '(none)', kind)))
            if kind == 'EQGM' and row['name'].upper() != expected:
                out.append(('warn', '%s: line %d names %s, expected %s'
                                   % (fn, row['line'], row['name'], expected)))
            if row['name'] != row['name'].upper() or row['file'] != row['file'].upper():
                out.append(('warn', '%s: line %d is not upper case'
                                   % (fn, row['line'])))

    names = _names(archive)
    for row in by_arc.get(arc_low, []):
        if row['file'].lower() not in names:
            out.append(('bad', '%s line %d lists %s, which is not in %s'
                               % (registry_name, row['line'], row['file'], archive_name)))

    all_ids = set(row['file'][:-4].upper() for row in registry['rows']
                  if row['kind'] == 'EQGM' and row['file'].lower().endswith('.mod'))
    clashes = []
    seen = set()
    for ident in sorted(set(ids)):
        for other in sorted(all_ids):
            if other == ident or not (other.startswith(ident) or ident.startswith(other)):
                continue
            pair = tuple(sorted((ident, other)))
            if pair in seen:
                continue
            seen.add(pair)
            clashes.append(pair)
    for first, second in clashes[:10]:
        out.append(('warn', '%s and %s: one ID is a prefix of the other; the '
                            'client can load the wrong model' % (first, second)))
    if len(clashes) > 10:
        out.append(('info', '%d more ID prefix clashes in %s (not listed)'
                            % (len(clashes) - 10, registry_name)))
    if registry['lf'] and registry['crlf']:
        out.append(('warn', '%s: mixes LF and CRLF line endings' % registry_name))
    return out


def check_armor_tags(registry, tag_data, tag_name='NewArmorTagData.txt',
                     archive_ids=None):
    """Tag rows reference IT IDs; every one needs a registry line.

    When archive_ids is given, only IDs this archive actually holds are
    reported - the client-wide tag file has thousands of rows and most are
    unrelated to the archive being opened.
    """
    if not registry or not tag_data:
        return []
    registered = set(row['file'][:-4].upper() for row in registry['rows']
                     if row['kind'] == 'EQGM' and row['file'].lower().endswith('.mod'))
    text = tag_data.decode('latin-1', errors='replace') if isinstance(tag_data, bytes) else str(tag_data)
    bad = {}
    for i, line in enumerate(text.split('\n')):
        line = line.rstrip('\r')
        if not line.strip() or line.startswith('#'):
            continue
        fields = line.split('\t')
        for k in (2, 3):
            value = (fields[k] if len(fields) > k else '').strip()
            if not value.isdigit() or value == '0':
                continue
            ident = 'IT' + value
            if ident in registered:
                continue
            if archive_ids is not None and ident not in archive_ids:
                continue
            if ident not in bad:
                bad[ident] = i + 1
    out = []
    for ident, line in sorted(bad.items())[:10]:
        out.append(('warn', '%s line %d uses %s, which has no registry line'
                           % (tag_name, line, ident)))
    if len(bad) > 10:
        out.append(('info', '%d more unregistered armor-tag IDs (not listed)'
                            % (len(bad) - 10)))
    return out


def read_client_text(filename):
    """Read a text sidecar from the client's Resources folder via rapi."""
    try:
        import rapi
        path = rapi.getLastCheckedName()
        full = os.path.join(os.path.dirname(path), 'Resources', filename)
        data = rapi.loadIntoByteArray(full)
        if data:
            return bytes(data), full
    except Exception:
        pass
    return None, None


def run_preflight(archive, mdl_list, content_type, archive_path=None,
                  registry_data=None, registry_name=None, tag_data=None):
    """All cheap checks, as (severity, message) pairs. Never raises.

    The registry and armor tags are optional overrides for the offline scanner;
    in Noesis they are read from the client's Resources folder automatically.
    """
    out = []
    try:
        has_wld = archive.has_file_containing('.wld')
        # content_type 2 == equipment: the 2400-triangle cap is for EQG item
        # materials. Terrain and zone props are not skipped by the client.
        is_item = (content_type == 2)
        if is_item and not has_wld and mdl_list:
            out.extend(check_material_triangles(mdl_list))
        out.extend(check_missing_textures(archive, mdl_list))
        out.extend(check_animation_sidecars(archive))
        out.extend(check_dds_headers(archive))

        reg_data, reg_name = registry_data, registry_name
        if reg_data is None and archive_path:
            try:
                full = os.path.join(os.path.dirname(archive_path), 'Resources',
                                    'OnDemandResources.txt')
                if os.path.isfile(full):
                    reg_data = open(full, 'rb').read()
                    reg_name = full
            except Exception:
                pass
        if reg_data is None:
            reg_data, reg_name = read_client_text('OnDemandResources.txt')
        registry = parse_registry(reg_data) if reg_data else None
        arc_name = os.path.basename(archive_path) if archive_path else 'archive'
        if is_item:
            out.extend(check_registry(archive, arc_name, registry, reg_name or 'registry'))

        if is_item and registry:
            tags = tag_data
            tag_name = 'NewArmorTagData.txt'
            if tags is None:
                tags, found = read_client_text('NewArmorTagData.txt')
                if found:
                    tag_name = found
            it_ids = set(fn[:-4].upper() for fn in archive.get_file_names()
                         if fn.lower().startswith('it') and fn.lower().endswith('.mod'))
            out.extend(check_armor_tags(registry, tags, os.path.basename(tag_name), it_ids))
    except Exception as e:
        out.append(('info', 'pre-flight skipped part of its checks: %s' % str(e)))
    return out
