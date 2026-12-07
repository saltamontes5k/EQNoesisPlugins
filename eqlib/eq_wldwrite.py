"""Write 0x36 WLD mesh bodies in the form the RoF2 client needs.

Client constraints (in-game crash tests, mukluk4/Blockeeeworldz):
  * emit polygon-texture runs AND vertex-texture runs;
  * vertices are in their bone's rest-pose space, R^T (p - T);
  * triangles wind opposite to glTF;
  * every texture name must remain; atlas content must be DXT1.

The builder here keeps the fragment header fields and emits both run arrays.
It is deliberately small: geometry comes from the caller, already in the
winding and space the client expects.
"""
import math
import struct

from eqlib.eq_wld import WldDmSpriteDef2


def make_runs(values):
    """Aggregate per-item material indices into (count, material) runs."""
    runs = []
    current = None
    count = 0
    for value in values:
        value = int(value) & 0xFFFF
        if current is None or value != current:
            if current is not None:
                runs.append((count, current))
            current = value
            count = 1
        else:
            count += 1
    if current is not None:
        runs.append((count, current))
    return runs


def expand_runs(runs, length):
    """Inverse of make_runs: one material index per item."""
    out = []
    for count, material in runs:
        out.extend([material] * count)
    return out[:length]


def bone_space_to_world(position, mat):
    """Client's R * v + T, with mat in this module's row form."""
    return (mat[0] * position[0] + mat[1] * position[1] + mat[2] * position[2] + mat[3],
            mat[4] * position[0] + mat[5] * position[1] + mat[6] * position[2] + mat[7],
            mat[8] * position[0] + mat[9] * position[1] + mat[10] * position[2] + mat[11])


def world_to_bone_space(position, mat):
    """Inverse of the client's R * v + T, with mat in this module's row form."""
    dx = position[0] - mat[3]
    dy = position[1] - mat[7]
    dz = position[2] - mat[11]
    return (mat[0] * dx + mat[4] * dy + mat[8] * dz,
            mat[1] * dx + mat[5] * dy + mat[9] * dz,
            mat[2] * dx + mat[6] * dy + mat[10] * dz)


def build_mesh_body(frag, vertices, uvs, faces, face_materials, vertex_materials,
                    normals=None, colors=None, skin_groups=None):
    """Build a 0x36 fragment body.

    vertices/uvs are one entry per vertex; faces are (flags, a, b, c) tuples;
    face_materials and vertex_materials are one material index per face and
    per vertex respectively. Both run arrays are emitted.
    """
    if not isinstance(frag, WldDmSpriteDef2):
        raise ValueError('not a 0x36 mesh fragment')
    nv = len(vertices)
    if len(uvs) != nv or len(vertex_materials) != nv:
        raise ValueError('vertex/uv/vertex-material counts differ')
    if len(faces) != len(face_materials):
        raise ValueError('face/face-material counts differ')

    # The client culls with the header bounds and stores the centre separately.
    # A centre of zero with world-space rest bounds is the safe combination.
    center = (0.0, 0.0, 0.0)
    if vertices:
        bounds_min = tuple(min(v[i] for v in vertices) for i in range(3))
        bounds_max = tuple(max(v[i] for v in vertices) for i in range(3))
        radius = max(math.sqrt(sum((v[i] - center[i]) ** 2 for i in range(3)))
                     for v in vertices)
    else:
        bounds_min = bounds_max = center
        radius = 0.0

    scale = int(getattr(frag, 'scale', 0) or 0)
    factor = float(1 << scale)
    while scale < 16 and any(abs(component * factor) > 32767.0
                             for v in vertices for component in v):
        scale += 1
        factor = float(1 << scale)

    def quantize(value):
        return max(-32768, min(32767, int(round(value * factor))))

    poly_runs = make_runs(face_materials)
    vert_runs = make_runs(vertex_materials)
    # Mesh ops are not interpreted by the plugin's readers. A rebuilt body
    # omits them; callers that need them must merge the original raw block.
    mesh_op_count = 0

    body = bytearray()
    name_ref = int(getattr(frag, 'name_ref', -1))
    body.extend(struct.pack('<6i', name_ref, int(frag.flags),
                            int(frag.material_palette_ref),
                            int(frag.dm_track_ref), int(frag.fragment3_ref),
                            int(frag.fragment4_ref)))
    params2 = getattr(frag, 'params2', (0.0, 0.0, 0.0))
    body.extend(struct.pack('<13f', center[0], center[1], center[2],
                            params2[0], params2[1], params2[2], radius,
                            bounds_min[0], bounds_min[1], bounds_min[2],
                            bounds_max[0], bounds_max[1], bounds_max[2]))
    body.extend(struct.pack('<10H', nv, len(uvs),
                            len(normals) if normals is not None else 0,
                            len(colors) if colors is not None else 0,
                            len(faces), len(skin_groups) if skin_groups is not None else 0,
                            len(poly_runs), len(vert_runs), 0, scale))

    for vertex in vertices:
        body.extend(struct.pack('<3h', quantize(vertex[0] - center[0]),
                                quantize(vertex[1] - center[1]),
                                quantize(vertex[2] - center[2])))
    for u, v in uvs:
        if getattr(frag, 'is_new_world', False):
            body.extend(struct.pack('<2f', u, v))
        else:
            body.extend(struct.pack('<2h', max(-32768, min(32767, int(round(u * 256.0)))),
                                    max(-32768, min(32767, int(round(v * 256.0))))))
    for normal in (normals or []):
        body.extend(struct.pack('<3b', *(max(-127, min(127, int(round(n * 127))))
                                         for n in normal)))
    for color in (colors or []):
        body.extend(struct.pack('<4B', *(max(0, min(255, int(c))) for c in color)))
    for face in faces:
        flags, a, b, c = face
        body.extend(struct.pack('<4H', int(flags) & 0xFFFF,
                                int(a) & 0xFFFF, int(b) & 0xFFFF, int(c) & 0xFFFF))
    for group in (skin_groups or []):
        body.extend(struct.pack('<2h', int(group[0]), int(group[1])))
    for run in poly_runs:
        body.extend(struct.pack('<2H', run[0], run[1]))
    for run in vert_runs:
        body.extend(struct.pack('<2H', run[0], run[1]))
    return bytes(body)


def mesh_material_names(wld, frag):
    """Palette slot -> material name, for OBJ usemtl round-trips."""
    names = {}
    palette = wld.get_fragment_by_ref(frag.material_palette_ref) \
        if getattr(frag, 'material_palette_ref', 0) > 0 else None
    refs = getattr(palette, 'material_refs', []) if palette is not None else []
    for i, ref in enumerate(refs):
        mat = wld.get_fragment_by_ref(ref) if ref > 0 else None
        names[i] = (getattr(mat, 'name', '') or 'mat_%d' % i) if mat else 'mat_%d' % i
    return names


def mesh_bone_worlds(wld, frag, axis='nonzone'):
    """Bind world matrices of the skeleton that owns this mesh, if any."""
    from eqlib import eq_wldbuild as wb
    # Skinned meshes hang off a skeleton's dags (or its 0x200 dm_sprite list),
    # which is not always reachable through the actor reference list.
    for skel in wld.get_fragments_of_type(wb.FRAG_HIERARCHICAL_SPRITE_DEF):
        refs = [dag.get('mesh_ref', 0) for dag in skel.dags]
        refs.extend(getattr(skel, 'dm_sprites', []))
        for ref in refs:
            try:
                if wb.resolve_mesh_frag(wld, ref) is frag:
                    return wb.compute_skeleton(wld, skel, axis)[3]
            except Exception:
                continue
    return None


def import_obj_mesh(wld, frag, obj, material_index=0, material_map=None,
                    flip_winding=True, bone_space=False, bone_mats=None):
    """Replace a 0x36 mesh with OBJ geometry.

    OBJ faces are fan-triangulated and vertices are split by (position, UV,
    material). Standard OBJ winding is reversed by default because WLD winds
    opposite to glTF/DCC convention. With bone_space, all imported vertices
    are converted into the first original bone's rest space and that bone
    assignment is written into the skin groups.
    """
    positions = list(obj.get('positions', []))
    uvs = list(obj.get('uvs', []))
    bone_index = 0
    if bone_space and bone_mats:
        per_vertex = []
        for count, bone in frag.skin_assignment_groups:
            per_vertex.extend([bone] * count)
        if per_vertex:
            bone_index = per_vertex[0]
        if 0 <= bone_index < len(bone_mats):
            positions = [world_to_bone_space(p, bone_mats[bone_index])
                         for p in positions]

    vertices = []
    out_uvs = []
    face_list = []
    face_materials = []
    vertex_materials = []
    lookup = {}
    for face in obj.get('faces', []):
        name = (face.get('material', '') or '').lower()
        slot = material_map.get(name, material_index) if material_map else material_index
        corners = list(face.get('corners', []))
        if flip_winding and len(corners) == 3:
            corners = [corners[0], corners[2], corners[1]]
        indices = []
        for vi, ui in corners:
            if not (0 <= vi < len(positions)):
                continue
            key = (vi, ui, slot)
            if key not in lookup:
                lookup[key] = len(vertices)
                vertices.append(positions[vi])
                out_uvs.append(uvs[ui] if 0 <= ui < len(uvs) else (0.0, 0.0))
                vertex_materials.append(slot)
            indices.append(lookup[key])
        if len(indices) == 3:
            face_list.append((0, indices[0], indices[1], indices[2]))
            face_materials.append(slot)

    skin_groups = make_runs([bone_index] * len(vertices)) if bone_space else None
    body = build_mesh_body(frag, vertices, out_uvs, face_list,
                           face_materials, vertex_materials,
                           skin_groups=skin_groups)
    return wld.write({frag.frag_index: body})


def atlas_changes(archive, dds_bytes, names=None):
    """PFS changes that put one DXT1 atlas under every diffuse page name.

    Blockeeeworldz found that replacing all names with one uncompressed page
    crashes eqgame in EQGraphicsDX9.dll; keeping every original name and using
    DXT1 content does not. Normal/bump/emissive helper maps are left alone.
    """
    if len(dds_bytes) < 128 or dds_bytes[:4] != b'DDS ' or \
            struct.unpack_from('<I', dds_bytes, 84)[0] != 0x31545844:
        raise ValueError('atlas content must be a DXT1 DDS')
    helpers = ('_n.dds', '_nm.dds', '_b.dds', '_e.dds', '_s.dds')
    if names is None:
        names = [f.name for f in archive.files
                 if f.name.lower().endswith('.dds')
                 and not f.name.lower().endswith(helpers)]
    return dict((name.lower(), dds_bytes) for name in names)


def rebuild_mesh(wld, frag, vertices=None, uvs=None, faces=None,
                 face_materials=None, vertex_materials=None):
    """Replace one 0x36 fragment with a body built from its parsed geometry.

    With no overrides this re-encodes the existing mesh, which is a useful
    round-trip test of the writer (including both texture-run arrays).
    """
    vertices = list(vertices) if vertices is not None else list(frag.vertices)
    uvs = list(uvs) if uvs is not None else list(frag.uvs)
    if faces is None:
        faces = [(f.get('flags', 0), f['indices'][0], f['indices'][1], f['indices'][2])
                 for f in frag.faces]
    if face_materials is None:
        face_materials = []
        face_i = 0
        for count, material in frag.face_material_groups or [(len(frag.faces), 0)]:
            face_materials.extend([material] * count)
            face_i += count
        face_materials = face_materials[:len(faces)]
    if vertex_materials is None:
        vertex_materials = expand_runs(frag.vertex_material_groups, len(vertices))
        vertex_materials.extend([0] * (len(vertices) - len(vertex_materials)))
    body = build_mesh_body(
        frag, vertices, uvs, faces, face_materials, vertex_materials,
        normals=list(frag.normals) or None,
        colors=list(frag.colors) or None,
        skin_groups=list(frag.skin_assignment_groups) or None,
    )
    return wld.write({frag.frag_index: body})
