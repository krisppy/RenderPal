"""RenderPal Pro — AI 3D Scene Blockout Generator (Idea -> Editable Low-Poly 3D Scene)."""

from __future__ import annotations

import json
import math
import re

try:
    import bmesh
    import bpy
    from mathutils import Matrix, Vector
except ImportError:
    bmesh = None
    bpy = None
    Matrix = None
    Vector = None


COLLECTION_NAME = "RenderPal.Blockout"
CAMERA_NAME = "RenderPal_Blockout_Cam"

BLOCKOUT_STYLE_ITEMS = (
    ("DIORAMA", "Diorama (3/4 Plinth)", "Compact tabletop diorama on a bevelled base with elevated 3/4 camera"),
    ("ISOMETRIC_ROOM", "Cutaway Room (Isometric)", "2-wall cutaway interior room with true Orthographic Isometric camera"),
    ("INTERIOR_EYE", "Interior (Eye-Level)", "Inside an enclosed room, cafe, lobby, or corridor at human eye level"),
    ("WIDE", "Wide Landscape / Exterior", "Expansive establishing shot with ground plane and horizon"),
    ("STREET", "Street / Alley (Eye-Level)", "Narrow street, market lane, or canal with strong leading lines"),
    ("PRODUCT_STAGE", "Product / Hero Stage", "Studio podium/pedestal with clean architectural backdrop and framing props"),
    ("AERIAL_CITY", "Aerial / City Block", "Bird's-eye / drone view over streets, plazas, buildings, and rooftops"),
    ("CUSTOM", "Custom (Describe Layout)", "Use your own custom layout, cutaway, and camera instructions"),
)

VALID_TYPES = frozenset(
    {
        "diorama_base",
        "room_cutaway",
        "pedestal",
        "stairs",
        "box",
        "gable_house",
        "market_stall",
        "boat_hull",
        "tiered_spire",
        "tree_cluster",
        "cylinder",
        "cone",
        "sphere",
        "arch",
        "water_plane",
    }
)

_BLOCKOUT_SYSTEM_PROMPT = """You are a senior 3D Environment Concept Artist and Level Designer working in Blender.
Given a user's scene idea and layout style, design a clean, recognizable, color-coded low-poly 3D blockout using architectural and diorama primitives.

STRICT RULES:
- Return ONLY a valid JSON object (no markdown fences, no commentary outside JSON).
- Coordinate system: Blender Z-up, meters. Z = 0 is ground/floor level.
- Every object's `location.z` is the **bottom** of that object (except `diorama_base` and `room_cutaway`, whose **floor top** sits at Z = 0, so set their `location.z = 0`).
- Place **18 to 38** well-spaced, non-overlapping semantic objects that clearly tell the story of the scene.
- Supported `type` values ONLY:
  - `diorama_base` (tabletop plinth when layout is DIORAMA, `location: [0,0,0]`, `size: [14,14,0.8]`)
  - `room_cutaway` (L-shaped 2-wall cutaway room shell with floor slab at Z=0 and walls on -X and +Y sides; ideal for ISOMETRIC_ROOM at `location: [0,0,0]`, `size: [5.5, 5.5, 3.2]`)
  - `pedestal` (stepped display podium/plinth for PRODUCT_STAGE)
  - `stairs` (6-step staircase block)
  - `water_plane` (rivers, canals, ponds — flat surface at Z = 0.02)
  - `market_stall` (4 posts, counter, sloped awning roof)
  - `gable_house` (walled building with pitched gable roof)
  - `boat_hull` (curved wooden canoe/sampan/boat)
  - `tiered_spire` (multi-tiered temple chedi / stupa / pagoda spire)
  - `tree_cluster` (trunk + layered foliage canopy)
  - `arch` (gateway / bridge arch / torii / temple gate / window frame)
  - `box` (desks, shelves, beds, crates, docks, walls, counters, monitors, rugs)
  - `cylinder` (lamps, stools, pillars, barrels, pots, jars, towers)
  - `cone` (lamp shades, tents, thatched roofs, hills, rocks)
  - `sphere` (plants, cushions, bushes, boulders, domes, fruit piles)
- Assign meaningful linear RGB `color_rgb` (`[0.02..0.95]`) so the AI renderer immediately recognizes materials.
- Also write a vivid `render_prompt` (50-80 words) describing the finished scene for RenderPal's AI renderer.
- For `ISOMETRIC_ROOM`, set `"ortho": true` and `"ortho_scale": 8.5` (or fit the room size) on `camera`, and place camera at `[10.0, -10.0, 9.0]` looking at `[0.0, 0.0, 1.3]` so it looks cleanly into the open corner of `room_cutaway`.

JSON SCHEMA:
{
  "title": "Short Scene Title",
  "render_prompt": "Vivid description of the finished scene...",
  "camera": {"location": [15.0, -15.0, 11.5], "target": [0.0, 0.0, 1.2], "lens": 45.0, "ortho": false, "ortho_scale": 12.0},
  "objects": [
    {"name": "Diorama_Base", "type": "diorama_base", "location": [0, 0, 0], "size": [14, 14, 0.8], "rotation_z_deg": 0, "color_rgb": [0.28, 0.22, 0.16]}
  ]
}"""


def _clamp(val, lo: float, hi: float, default: float) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return default
    if v != v:
        return default
    return max(lo, min(hi, v))


def _vec3(val, lo: float, hi: float, default: list[float]) -> list[float]:
    if not isinstance(val, (list, tuple)) or len(val) < 3:
        return list(default)
    return [round(_clamp(val[i], lo, hi, default[i]), 3) for i in range(3)]


def build_blockout_user_prompt(idea: str, style: str = "DIORAMA", custom_layout: str = "") -> str:
    style_u = (style or "DIORAMA").upper()
    if style_u == "ISOMETRIC_ROOM":
        style_hint = (
            "Layout style: ISOMETRIC_ROOM — cozy 2-wall cutaway interior room resting on a `room_cutaway` shell "
            "(`location: [0,0,0]`, `size: [5.5, 5.5, 3.2]`, walls at -X and +Y). Place furniture, rugs, shelves, lamps, "
            "and plants flush against the two walls and floor (Z=0). Set camera `ortho: true`, `ortho_scale: 8.5`, "
            "`location: [10.0, -10.0, 9.0]`, `target: [0.0, 0.0, 1.3]`."
        )
    elif style_u == "INTERIOR_EYE":
        style_hint = (
            "Layout style: INTERIOR_EYE — immersive human eye-level shot inside an enclosed room/hall/corridor "
            "(camera Z around 1.5-1.8m, lens 28-35mm), with floor, walls, ceiling beams/arches, furniture, and foreground depth."
        )
    elif style_u == "STREET":
        style_hint = "Layout style: STREET — eye-level perspective inside the scene (camera Z around 1.6-2.2m looking down the street/canal), no diorama plinth needed."
    elif style_u == "WIDE":
        style_hint = "Layout style: WIDE — expansive establishing landscape/environment shot with ground plane and clear focal depth, no diorama plinth needed."
    elif style_u == "PRODUCT_STAGE":
        style_hint = (
            "Layout style: PRODUCT_STAGE — clean studio/architectural hero showcase using a central `pedestal` (`location: [0,0,0]`), "
            "sculpted backdrop elements/arches behind it, and a crisp 3/4 hero camera."
        )
    elif style_u == "AERIAL_CITY":
        style_hint = (
            "Layout style: AERIAL_CITY — elevated bird's-eye / drone perspective (camera Z around 18-32m) looking down at "
            "city blocks, plazas, roads, rooftops, and greenery."
        )
    elif style_u == "CUSTOM":
        c_txt = (custom_layout or "").strip() or "Balanced 3/4 composition with clear foreground, midground, and background."
        style_hint = f"Layout style: CUSTOM — follow these exact user layout & camera rules: {c_txt}"
    else:
        style_hint = "Layout style: DIORAMA — compact 14x14m tabletop diorama resting on a `diorama_base` plinth (`location: [0,0,0]`) with an elevated 3/4 camera."
    return f"Scene Idea: {idea.strip()}\n{style_hint}\nGenerate the JSON blockout now."


def parse_and_sanitize_blockout(raw_text: str) -> tuple[dict | None, str]:
    """Parse AI JSON blockout response and strictly clamp every coordinate, size, and color."""
    if not raw_text or not str(raw_text).strip():
        return None, "AI returned an empty blockout response."

    txt = str(raw_text).strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", txt, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        txt = fence.group(1)
    else:
        first = txt.find("{")
        last = txt.rfind("}")
        if first != -1 and last > first:
            txt = txt[first : last + 1]

    try:
        data = json.loads(txt)
    except Exception as exc:
        return None, f"Invalid blockout JSON: {exc}"

    if not isinstance(data, dict):
        return None, "Blockout JSON must be an object."

    raw_objs = data.get("objects")
    if not isinstance(raw_objs, list) or not raw_objs:
        return None, "Blockout JSON contained no objects."

    clean_objs = []
    for idx, item in enumerate(raw_objs[:60]):
        if not isinstance(item, dict):
            continue
        otype = str(item.get("type") or "box").strip().lower()
        if otype not in VALID_TYPES:
            otype = "box"
        name = str(item.get("name") or f"{otype}_{idx + 1}").strip()[:48]
        loc = _vec3(item.get("location"), -80.0, 80.0, [0.0, 0.0, 0.0])
        size = _vec3(item.get("size"), 0.08, 60.0, [1.5, 1.5, 1.5])
        rot_z = round(_clamp(item.get("rotation_z_deg"), -360.0, 360.0, 0.0), 2)
        col = _vec3(item.get("color_rgb"), 0.02, 0.95, [0.5, 0.5, 0.5])
        clean_objs.append(
            {
                "name": name,
                "type": otype,
                "location": loc,
                "size": size,
                "rotation_z_deg": rot_z,
                "color_rgb": col,
            }
        )

    if not clean_objs:
        return None, "No valid blockout objects found."

    cam_in = data.get("camera") if isinstance(data.get("camera"), dict) else {}
    cam_clean = {
        "location": _vec3(cam_in.get("location"), -120.0, 120.0, [14.0, -14.0, 11.0]),
        "target": _vec3(cam_in.get("target"), -60.0, 60.0, [0.0, 0.0, 1.2]),
        "lens": round(_clamp(cam_in.get("lens"), 18.0, 120.0, 45.0), 1),
        "ortho": bool(cam_in.get("ortho", False)),
        "ortho_scale": round(_clamp(cam_in.get("ortho_scale"), 3.0, 80.0, 12.0), 2),
    }

    return {
        "title": str(data.get("title") or "RenderPal Blockout").strip()[:64],
        "render_prompt": str(data.get("render_prompt") or "").strip(),
        "camera": cam_clean,
        "objects": clean_objs,
    }, ""


# =============================================================================
# PROCEDURAL BMESH PRIMITIVES (Bottom at Z=0, except diorama_base top at Z=0)
# =============================================================================


def _add_box_part(bm, cx: float, cy: float, z0: float, sx: float, sy: float, sz: float) -> None:
    mat = Matrix.Translation((cx, cy, z0 + sz * 0.5)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=mat)


def _build_mesh_for_type(obj_type: str, size: list[float], mesh_name: str):
    sx, sy, sz = max(0.08, size[0]), max(0.08, size[1]), max(0.05, size[2])
    bm = bmesh.new()
    try:
        if obj_type == "diorama_base":
            mat = Matrix.Translation((0.0, 0.0, -sz * 0.5)) @ Matrix.Diagonal((sx, sy, sz, 1.0))
            bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
        elif obj_type == "room_cutaway":
            slab_h = min(0.45, max(0.18, sz * 0.12))
            wall_t = min(0.32, max(0.14, min(sx, sy) * 0.045))
            # Thick floor slab with top at Z=0
            _add_box_part(bm, 0.0, 0.0, -slab_h, sx, sy, slab_h)
            # Back-left wall (-X) and back-right wall (+Y), open toward (+X, -Y)
            _add_box_part(bm, -sx * 0.5 + wall_t * 0.5, 0.0, 0.0, wall_t, sy, sz)
            _add_box_part(bm, 0.0, sy * 0.5 - wall_t * 0.5, 0.0, sx, wall_t, sz)
        elif obj_type == "pedestal":
            r1 = max(sx, sy) * 0.5
            h1 = sz * 0.35
            h2 = sz * 0.65
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=24,
                radius1=r1,
                radius2=r1 * 0.94,
                depth=h1,
                matrix=Matrix.Translation((0.0, 0.0, h1 * 0.5)),
            )
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=24,
                radius1=r1 * 0.78,
                radius2=r1 * 0.76,
                depth=h2,
                matrix=Matrix.Translation((0.0, 0.0, h1 + h2 * 0.5)),
            )
        elif obj_type == "stairs":
            steps = 6
            step_h = sz / steps
            step_d = sy / steps
            for i in range(steps):
                cur_h = step_h * (i + 1)
                cy = -sy * 0.5 + step_d * (i + 0.5)
                _add_box_part(bm, 0.0, cy, 0.0, sx, step_d * 1.02, cur_h)
        elif obj_type == "water_plane":
            _add_box_part(bm, 0.0, 0.0, 0.0, sx, sy, min(sz, 0.08))
        elif obj_type == "box":
            _add_box_part(bm, 0.0, 0.0, 0.0, sx, sy, sz)
        elif obj_type == "cylinder":
            r = max(sx, sy) * 0.5
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=12,
                radius1=r,
                radius2=r,
                depth=sz,
                matrix=Matrix.Translation((0.0, 0.0, sz * 0.5)),
            )
        elif obj_type == "cone":
            r = max(sx, sy) * 0.5
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=12,
                radius1=r,
                radius2=0.02,
                depth=sz,
                matrix=Matrix.Translation((0.0, 0.0, sz * 0.5)),
            )
        elif obj_type == "sphere":
            mat = Matrix.Translation((0.0, 0.0, sz * 0.5)) @ Matrix.Diagonal((sx * 0.5, sy * 0.5, sz * 0.5, 1.0))
            bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0, matrix=mat)
        elif obj_type == "gable_house":
            body_h = sz * 0.62
            roof_h = sz * 0.38
            _add_box_part(bm, 0.0, 0.0, 0.0, sx * 0.9, sy * 0.9, body_h)
            # Pitched gable roof prism along X
            hw, hd = sx * 0.52, sy * 0.52
            v0 = bm.verts.new((-hw, -hd, body_h))
            v1 = bm.verts.new((hw, -hd, body_h))
            v2 = bm.verts.new((hw, hd, body_h))
            v3 = bm.verts.new((-hw, hd, body_h))
            vr0 = bm.verts.new((-hw, 0.0, body_h + roof_h))
            vr1 = bm.verts.new((hw, 0.0, body_h + roof_h))
            bm.faces.new((v0, v1, v2, v3))
            bm.faces.new((v0, v1, vr1, vr0))
            bm.faces.new((v2, v3, vr0, vr1))
            bm.faces.new((v3, v0, vr0))
            bm.faces.new((v1, v2, vr1))
        elif obj_type == "market_stall":
            post_r = min(sx, sy) * 0.045
            post_h = sz * 0.78
            px, py = sx * 0.42, sy * 0.42
            for dx in (-px, px):
                for dy in (-py, py):
                    _add_box_part(bm, dx, dy, 0.0, post_r * 2.0, post_r * 2.0, post_h)
            # Counter table
            _add_box_part(bm, 0.0, -sy * 0.12, 0.0, sx * 0.88, sy * 0.42, sz * 0.36)
            # Sloped awning roof
            roof_mat = (
                Matrix.Translation((0.0, 0.0, sz * 0.86))
                @ Matrix.Rotation(math.radians(12.0), 4, "X")
                @ Matrix.Diagonal((sx * 1.06, sy * 1.08, sz * 0.10, 1.0))
            )
            bmesh.ops.create_cube(bm, size=1.0, matrix=roof_mat)
        elif obj_type == "boat_hull":
            # Elongated sampan/canoe along X with upturned bow/stern
            hl = sx * 0.5
            hw = sy * 0.5
            rings = []
            profile = (
                (-hl, 0.04, sz * 0.45, sz * 0.95),
                (-hl * 0.6, hw * 0.78, 0.02, sz * 0.68),
                (0.0, hw, 0.0, sz * 0.62),
                (hl * 0.6, hw * 0.78, 0.02, sz * 0.68),
                (hl, 0.04, sz * 0.45, sz * 0.95),
            )
            for x_pos, w_half, z_bot, z_top in profile:
                vb_l = bm.verts.new((x_pos, -w_half * 0.6, z_bot))
                vb_r = bm.verts.new((x_pos, w_half * 0.6, z_bot))
                vt_r = bm.verts.new((x_pos, w_half, z_top))
                vt_l = bm.verts.new((x_pos, -w_half, z_top))
                rings.append((vb_l, vb_r, vt_r, vt_l))
            for i in range(len(rings) - 1):
                r0, r1 = rings[i], rings[i + 1]
                for j in range(4):
                    jn = (j + 1) % 4
                    bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
            bm.faces.new(rings[0][::-1])
            bm.faces.new(rings[-1])
        elif obj_type == "tiered_spire":
            # 3 stepped octagonal bases + tall tapered spire (Thai chedi / pagoda)
            base_r = max(sx, sy) * 0.5
            tiers = (
                (0.0, sz * 0.16, base_r, base_r * 0.90),
                (sz * 0.16, sz * 0.18, base_r * 0.78, base_r * 0.66),
                (sz * 0.34, sz * 0.20, base_r * 0.56, base_r * 0.44),
                (sz * 0.54, sz * 0.46, base_r * 0.36, 0.03),
            )
            for z_start, h_seg, r1, r2 in tiers:
                bmesh.ops.create_cone(
                    bm,
                    cap_ends=True,
                    cap_tris=False,
                    segments=8,
                    radius1=r1,
                    radius2=r2,
                    depth=h_seg,
                    matrix=Matrix.Translation((0.0, 0.0, z_start + h_seg * 0.5)),
                )
        elif obj_type == "tree_cluster":
            trunk_h = sz * 0.46
            trunk_r = min(sx, sy) * 0.10
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=8,
                radius1=trunk_r,
                radius2=trunk_r * 0.65,
                depth=trunk_h,
                matrix=Matrix.Translation((0.0, 0.0, trunk_h * 0.5)),
            )
            canopy_blobs = (
                (0.0, 0.0, sz * 0.68, sx * 0.44, sy * 0.44, sz * 0.30),
                (-sx * 0.18, sy * 0.12, sz * 0.58, sx * 0.30, sy * 0.30, sz * 0.22),
                (sx * 0.18, -sy * 0.10, sz * 0.60, sx * 0.28, sy * 0.28, sz * 0.22),
            )
            for bx, by, bz, rx, ry, rz in canopy_blobs:
                m = Matrix.Translation((bx, by, bz)) @ Matrix.Diagonal((rx, ry, rz, 1.0))
                bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0, matrix=m)
        elif obj_type == "arch":
            pil_w = sx * 0.22
            pil_h = sz * 0.78
            _add_box_part(bm, -sx * 0.39, 0.0, 0.0, pil_w, sy * 0.85, pil_h)
            _add_box_part(bm, sx * 0.39, 0.0, 0.0, pil_w, sy * 0.85, pil_h)
            _add_box_part(bm, 0.0, 0.0, pil_h, sx * 1.05, sy, sz * 0.22)

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = bpy.data.meshes.new(mesh_name)
        bm.to_mesh(mesh)
        return mesh
    finally:
        bm.free()


def _get_or_create_material(color_rgb: list[float], mat_cache: dict):
    key = (round(color_rgb[0], 2), round(color_rgb[1], 2), round(color_rgb[2], 2))
    if key in mat_cache:
        return mat_cache[key]
    mname = f"RP_Blk_{int(key[0]*255):02x}{int(key[1]*255):02x}{int(key[2]*255):02x}"
    mat = bpy.data.materials.get(mname)
    if mat is None:
        mat = bpy.data.materials.new(mname)
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Base Color"].default_value = (key[0], key[1], key[2], 1.0)
            if "Roughness" in bsdf.inputs:
                bsdf.inputs["Roughness"].default_value = 0.78
    mat.diffuse_color = (key[0], key[1], key[2], 1.0)
    mat_cache[key] = mat
    return mat


def _get_or_create_collection(scene):
    col = bpy.data.collections.get(COLLECTION_NAME)
    if col is None:
        col = bpy.data.collections.new(COLLECTION_NAME)
        scene.collection.children.link(col)
    elif col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def build_blockout_in_blender(context, spec: dict) -> tuple[bool, str]:
    """Create the color-coded low-poly 3D blockout and framed camera inside RenderPal.Blockout."""
    if bpy is None or not isinstance(spec, dict):
        return False, "Invalid blockout spec."

    clear_blockout(context)
    scene = context.scene
    col = _get_or_create_collection(scene)
    mat_cache: dict = {}

    created = 0
    for idx, item in enumerate(spec.get("objects") or []):
        mesh = _build_mesh_for_type(item["type"], item["size"], f"RP_BlkMesh_{idx}_{item['name']}")
        obj = bpy.data.objects.new(item["name"], mesh)
        obj.location = tuple(item["location"])
        obj.rotation_euler = (0.0, 0.0, math.radians(item["rotation_z_deg"]))
        c = item["color_rgb"]
        obj.color = (c[0], c[1], c[2], 1.0)
        mat = _get_or_create_material(c, mat_cache)
        obj.data.materials.append(mat)
        col.objects.link(obj)
        created += 1

    # Create and aim camera
    cam_spec = spec.get("camera") or {}
    cam_data = bpy.data.cameras.new(CAMERA_NAME)
    cam_data.lens = float(cam_spec.get("lens", 45.0))
    if cam_spec.get("ortho"):
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = float(cam_spec.get("ortho_scale", 12.0))
    cam_obj = bpy.data.objects.new(CAMERA_NAME, cam_data)
    cam_loc = Vector(cam_spec.get("location") or (14.0, -14.0, 11.0))
    cam_tgt = Vector(cam_spec.get("target") or (0.0, 0.0, 1.2))
    cam_obj.location = cam_loc
    direction = cam_tgt - cam_loc
    if direction.length < 1e-4:
        direction = Vector((0.0, 1.0, -0.3))
    cam_obj.rotation_euler = direction.normalized().to_track_quat("-Z", "Y").to_euler()
    col.objects.link(cam_obj)
    scene.camera = cam_obj

    # Frame viewport to Camera and show semantic colors
    scr = getattr(context, "screen", None)
    if scr is not None:
        for area in scr.areas:
            if area.type == "VIEW_3D":
                space = getattr(area.spaces, "active", None)
                if space is not None:
                    if getattr(space, "region_3d", None) is not None:
                        space.region_3d.view_perspective = "CAMERA"
                    shading = getattr(space, "shading", None)
                    if shading is not None and shading.type == "SOLID" and hasattr(shading, "color_type"):
                        shading.color_type = "OBJECT"
                break

    return True, f"Built '{spec.get('title', 'Blockout')}' ({created} objects + camera)."


def clear_blockout(context) -> tuple[bool, str]:
    if bpy is None:
        return False, "Blender context unavailable."
    scene = context.scene
    col = bpy.data.collections.get(COLLECTION_NAME)
    if col is not None:
        for obj in list(col.objects):
            data = obj.data
            if scene.camera == obj:
                scene.camera = None
            bpy.data.objects.remove(obj, do_unlink=True)
            if data is not None and getattr(data, "users", 1) == 0:
                if isinstance(data, bpy.types.Mesh):
                    bpy.data.meshes.remove(data)
                elif isinstance(data, bpy.types.Camera):
                    bpy.data.cameras.remove(data)
        try:
            scene.collection.children.unlink(col)
        except Exception:
            pass
        if col.users == 0:
            bpy.data.collections.remove(col)
    return True, "Cleared RenderPal 3D blockout."


def has_active_blockout(context) -> bool:
    if bpy is None:
        return False
    return bpy.data.collections.get(COLLECTION_NAME) is not None
