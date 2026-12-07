"""Minimal OBJ reader/writer for mesh write-back.

Only what a static WLD mesh needs: positions, UVs and triangles. Material
names come from `usemtl` lines; normals and smoothing groups are ignored.
"""
import struct


def _index(value, length):
    value = int(value)
    return value - 1 if value > 0 else length + value


def parse_obj(text):
    if not isinstance(text, str):
        text = text.decode('latin-1', errors='replace')
    positions = []
    uvs = []
    faces = []
    material = ''
    for raw in text.replace('\r', '\n').split('\n'):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        kind = parts[0]
        if kind == 'v' and len(parts) >= 4:
            positions.append(tuple(float(v) for v in parts[1:4]))
        elif kind == 'vt' and len(parts) >= 3:
            uvs.append((float(parts[1]), float(parts[2])))
        elif kind == 'usemtl' and len(parts) >= 2:
            material = parts[1]
        elif kind == 'f':
            corners = []
            for token in parts[1:]:
                bits = token.split('/')
                vi = _index(bits[0], len(positions)) if bits[0] else -1
                ui = _index(bits[1], len(uvs)) if len(bits) > 1 and bits[1] else -1
                if 0 <= vi < len(positions):
                    corners.append((vi, ui))
            if len(corners) >= 3:
                # Fan-triangulate quads and longer polygons.
                for i in range(1, len(corners) - 1):
                    faces.append({'corners': (corners[0], corners[i], corners[i + 1]),
                                  'material': material})
    return {'positions': positions, 'uvs': uvs, 'faces': faces}


def write_obj(obj, material_names=None):
    """Write OBJ text; material_names maps face material indices to names."""
    lines = ['# NoesisEQ mesh export']
    for x, y, z in obj['positions']:
        lines.append('v %.6f %.6f %.6f' % (x, y, z))
    for u, v in obj['uvs']:
        lines.append('vt %.6f %.6f' % (u, v))
    current = None
    for face in obj['faces']:
        material = face.get('material', '')
        if material_names is not None:
            index = face.get('material_index', 0)
            material = material_names.get(index, str(index))
        if material != current:
            lines.append('usemtl %s' % material)
            current = material
        corners = []
        for vi, ui in face['corners']:
            corners.append('%d/%d' % (vi + 1, ui + 1) if ui >= 0 else '%d' % (vi + 1))
        lines.append('f ' + ' '.join(corners))
    return '\n'.join(lines) + '\n'


def obj_from_mesh(vertices, uvs, faces, face_materials, material_names=None,
                  flip_winding=True):
    """Build an OBJ structure from parsed WLD mesh arrays.

    The plugin reverses WLD winding at build time, so exporting to a normal
    (DCC-style) OBJ reverses it again unless flip_winding is False.
    """
    out = {'positions': list(vertices), 'uvs': list(uvs), 'faces': []}
    for i, face in enumerate(faces):
        flags, a, b, c = face
        corners = [(a, a), (b, b), (c, c)]
        if flip_winding:
            corners = [corners[0], corners[2], corners[1]]
        material = ''
        if material_names is not None:
            index = face_materials[i] if i < len(face_materials) else 0
            material = material_names.get(index, str(index))
        out['faces'].append({'corners': corners, 'material': material,
                             'material_index': face_materials[i]
                             if i < len(face_materials) else 0})
    return out
