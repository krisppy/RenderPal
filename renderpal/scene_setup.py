"""RenderPal Pro — 1-Click Vision-Guided Blender Scene Setup (Lights, World, Camera, AgX, Shadow Catcher)."""

from __future__ import annotations

import json
import math
import re

try:
    import bpy
    from mathutils import Vector
except ImportError:
    bpy = None
    Vector = None


COLLECTION_NAME = "RenderPal.Scene"
WORLD_NAME = "RenderPal_World"
SHADOW_CATCHER_NAME = "RenderPal_ShadowCatcher"

_LAST_SNAPSHOT: dict | None = None

_SCENE_SETUP_SYSTEM_PROMPT = """You are a senior Lighting Supervisor and Cinematographer working in Blender 4.2-5.3+ (AgX color management).
You are given:
1. A finished AI-generated concept render image.
2. Live JSON bounds of the 3D hero object(s) and active camera in Blender.

Your job is to inspect the lighting, sky/environment, shadows, color temperature, and depth of field in the AI render and return a SURGICAL, SAFE JSON Scene Setup Plan so Blender's real 3D lights, World sky, Camera DoF, and AgX color management match the generated image.

STRICT RULES:
- Return ONLY a valid JSON object (no markdown fences, no commentary outside JSON).
- Coordinates for lights use spherical angles relative to the camera-to-hero direction:
  - `azimuth_deg`: 0 = directly behind camera (front-lit), -90 = camera left, +90 = camera right, +-180 = backlight/rim.
  - `elevation_deg`: 5..85 degrees above the horizon.
  - `distance_mult`: 1.5..6.0 (multiplied by hero bounding radius).
- `color_rgb` values are linear RGB in [0.01, 1.0].
- Keep `lights` to 1-4 well-motivated lights (e.g. Key_Sun or Key_Area, Sky_Fill, Rim_Light).
- Keep `summary` to 2-3 concise bullets (max 12 words each).

JSON SCHEMA:
{
  "summary": ["Warm low sunrise key from back-left", "Cool misty sky fill"],
  "world": {
    "mode": "SKY",
    "strength": 1.0,
    "color_rgb": [0.18, 0.25, 0.38],
    "sun_elevation_deg": 18.0,
    "sun_rotation_deg": 45.0,
    "air_density": 1.2,
    "dust_density": 1.5
  },
  "lights": [
    {
      "name": "Key_Sun",
      "type": "SUN",
      "azimuth_deg": -35.0,
      "elevation_deg": 25.0,
      "distance_mult": 3.0,
      "energy": 4.0,
      "color_rgb": [1.0, 0.85, 0.68],
      "size": 1.5,
      "angle_deg": 2.5
    }
  ],
  "camera": {
    "use_dof": true,
    "fstop": 2.8
  },
  "color_management": {
    "exposure": 0.1,
    "look": "AgX - Medium High Contrast"
  },
  "shadow_catcher": true
}"""


def _clamp(val, lo: float, hi: float, default=None):
    try:
        v = float(val)
    except (TypeError, ValueError):
        return default
    if v != v:
        return default
    return max(lo, min(hi, v))


def _sanitize_rgb(rgb, lo: float = 0.01, hi: float = 1.0, default=None):
    if not isinstance(rgb, (list, tuple)) or len(rgb) < 3:
        return default
    out = []
    for c in rgb[:3]:
        v = _clamp(c, lo, hi)
        if v is None:
            return default
        out.append(round(v, 4))
    return out


def parse_and_sanitize_scene_plan(raw_text: str) -> tuple[dict | None, str]:
    """Parse Vision AI JSON response and strictly clamp every parameter for safe Blender execution."""
    if not raw_text or not str(raw_text).strip():
        return None, "Vision model returned an empty scene setup response."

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
        return None, f"Invalid JSON from Vision model: {exc}"

    if not isinstance(data, dict):
        return None, "Vision response must be a JSON object."

    summary = [str(s).strip()[:100] for s in (data.get("summary") or []) if str(s).strip()][:4]

    w_in = data.get("world") if isinstance(data.get("world"), dict) else {}
    w_mode = str(w_in.get("mode") or "SKY").upper()
    if w_mode not in ("SKY", "COLOR"):
        w_mode = "SKY"
    world_clean = {
        "mode": w_mode,
        "strength": round(_clamp(w_in.get("strength"), 0.05, 5.0, 1.0), 3),
        "color_rgb": _sanitize_rgb(w_in.get("color_rgb"), 0.01, 1.0, [0.18, 0.26, 0.40]),
        "sun_elevation_deg": round(_clamp(w_in.get("sun_elevation_deg"), -5.0, 88.0, 20.0), 2),
        "sun_rotation_deg": round(_clamp(w_in.get("sun_rotation_deg"), -360.0, 360.0, 45.0), 2),
        "air_density": round(_clamp(w_in.get("air_density"), 0.0, 5.0, 1.0), 2),
        "dust_density": round(_clamp(w_in.get("dust_density"), 0.0, 5.0, 1.0), 2),
    }

    lights_clean = []
    for idx, item in enumerate((data.get("lights") or [])[:5]):
        if not isinstance(item, dict):
            continue
        ltype = str(item.get("type") or "AREA").upper()
        if ltype not in ("SUN", "AREA", "POINT", "SPOT"):
            ltype = "AREA"
        max_energy = 15.0 if ltype == "SUN" else 5000.0
        default_energy = 3.5 if ltype == "SUN" else 150.0
        lights_clean.append(
            {
                "name": str(item.get("name") or f"RP_Light_{idx + 1}").strip()[:40],
                "type": ltype,
                "azimuth_deg": round(_clamp(item.get("azimuth_deg"), -180.0, 180.0, -35.0), 2),
                "elevation_deg": round(_clamp(item.get("elevation_deg"), 3.0, 88.0, 30.0), 2),
                "distance_mult": round(_clamp(item.get("distance_mult"), 1.2, 8.0, 2.5), 2),
                "energy": round(_clamp(item.get("energy"), 0.05, max_energy, default_energy), 2),
                "color_rgb": _sanitize_rgb(item.get("color_rgb"), 0.02, 1.0, [1.0, 0.95, 0.9]),
                "size": round(_clamp(item.get("size"), 0.1, 20.0, 1.5), 2),
                "angle_deg": round(_clamp(item.get("angle_deg"), 0.2, 45.0, 2.5), 2),
            }
        )

    c_in = data.get("camera") if isinstance(data.get("camera"), dict) else {}
    camera_clean = {
        "use_dof": bool(c_in.get("use_dof", False)),
        "fstop": round(_clamp(c_in.get("fstop"), 0.7, 22.0, 4.0), 2),
    }

    cm_in = data.get("color_management") if isinstance(data.get("color_management"), dict) else {}
    cm_clean = {
        "exposure": round(_clamp(cm_in.get("exposure"), -2.5, 2.5, 0.0), 3),
        "look": str(cm_in.get("look") or "AgX - Medium High Contrast").strip()[:64],
    }

    shadow_catcher = bool(data.get("shadow_catcher", True))

    return {
        "summary": summary,
        "world": world_clean,
        "lights": lights_clean,
        "camera": camera_clean,
        "color_management": cm_clean,
        "shadow_catcher": shadow_catcher,
    }, ""


def collect_hero_bounds(context) -> dict:
    """Compute world-space bounds of the hero mesh(es) and active camera orientation."""
    if bpy is None:
        return {
            "center": [0.0, 0.0, 0.0],
            "radius": 1.5,
            "min_z": 0.0,
            "cam_location": [0.0, -5.0, 2.0],
            "cam_forward": [0.0, 1.0, -0.3],
            "cam_lens": 50.0,
        }

    scene = context.scene
    rp_col = bpy.data.collections.get(COLLECTION_NAME)
    rp_objs = set(rp_col.objects) if rp_col else set()

    meshes = [
        obj
        for obj in (getattr(context, "selected_objects", ()) or ())
        if obj.type == "MESH" and obj not in rp_objs and obj.visible_get()
    ]
    if not meshes:
        meshes = [
            obj
            for obj in scene.objects
            if obj.type == "MESH" and obj not in rp_objs and obj.visible_get()
        ]

    pts = []
    for obj in meshes:
        for corner in obj.bound_box:
            pts.append(obj.matrix_world @ Vector(corner))

    if pts:
        min_v = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        max_v = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        center = (min_v + max_v) * 0.5
        radius = max(0.5, (max_v - min_v).length * 0.5)
        min_z = float(min_v.z)
    else:
        center = Vector((0.0, 0.0, 0.0))
        radius = 1.5
        min_z = 0.0

    cam = getattr(scene, "camera", None)
    if cam is not None:
        cam_loc = cam.matrix_world.translation.copy()
        cam_fwd = (cam.matrix_world.to_quaternion() @ Vector((0.0, 0.0, -1.0))).normalized()
        cam_lens = float(getattr(cam.data, "lens", 50.0)) if cam.data else 50.0
    else:
        cam_loc = center + Vector((0.0, -radius * 3.0, radius * 0.8))
        cam_fwd = (center - cam_loc).normalized()
        cam_lens = 50.0

    return {
        "center": [round(center.x, 3), round(center.y, 3), round(center.z, 3)],
        "radius": round(radius, 3),
        "min_z": round(min_z, 3),
        "cam_location": [round(cam_loc.x, 3), round(cam_loc.y, 3), round(cam_loc.z, 3)],
        "cam_forward": [round(cam_fwd.x, 3), round(cam_fwd.y, 3), round(cam_fwd.z, 3)],
        "cam_lens": round(cam_lens, 1),
    }


def _get_or_create_collection(scene):
    col = bpy.data.collections.get(COLLECTION_NAME)
    if col is None:
        col = bpy.data.collections.new(COLLECTION_NAME)
        scene.collection.children.link(col)
    elif col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def _clear_collection_objects(col) -> None:
    for obj in list(col.objects):
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and getattr(data, "users", 1) == 0:
            if isinstance(data, bpy.types.Light):
                bpy.data.lights.remove(data)
            elif isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)


def _capture_snapshot(context) -> None:
    global _LAST_SNAPSHOT
    if _LAST_SNAPSHOT is not None:
        return
    scene = context.scene
    rp_col = bpy.data.collections.get(COLLECTION_NAME)
    rp_objs = set(rp_col.objects) if rp_col else set()

    hidden_lights = []
    for obj in scene.objects:
        if obj.type == "LIGHT" and obj not in rp_objs:
            hidden_lights.append((obj.name, bool(obj.hide_viewport), bool(obj.hide_render)))

    cam_snap = None
    cam = getattr(scene, "camera", None)
    if cam is not None and cam.data is not None and hasattr(cam.data, "dof"):
        dof = cam.data.dof
        cam_snap = {
            "name": cam.name,
            "use_dof": bool(dof.use_dof),
            "focus_distance": float(dof.focus_distance),
            "aperture_fstop": float(dof.aperture_fstop),
        }

    vs = scene.view_settings
    _LAST_SNAPSHOT = {
        "lights": hidden_lights,
        "world_name": scene.world.name if scene.world else "",
        "camera": cam_snap,
        "view_settings": {
            "view_transform": str(vs.view_transform),
            "look": str(vs.look),
            "exposure": float(vs.exposure),
        },
    }


def _build_world(scene, wplan: dict) -> None:
    old = bpy.data.worlds.get(WORLD_NAME)
    if old is not None:
        if scene.world == old:
            scene.world = None
        bpy.data.worlds.remove(old, do_unlink=True)

    world = bpy.data.worlds.new(WORLD_NAME)
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")
    out.location = (300, 0)
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.location = (60, 0)
    bg.inputs["Strength"].default_value = wplan["strength"]
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    if wplan["mode"] == "SKY":
        sky = nt.nodes.new("ShaderNodeTexSky")
        sky.location = (-240, 0)
        if hasattr(sky, "sky_type"):
            avail = {it.identifier for it in sky.bl_rna.properties["sky_type"].enum_items}
            for cand in ("MULTIPLE_SCATTERING", "NISHITA", "SINGLE_SCATTERING", "HOSEK_WILKIE"):
                if cand in avail:
                    sky.sky_type = cand
                    break
        if hasattr(sky, "sun_elevation"):
            sky.sun_elevation = math.radians(wplan["sun_elevation_deg"])
        if hasattr(sky, "sun_rotation"):
            sky.sun_rotation = math.radians(wplan["sun_rotation_deg"])
        if hasattr(sky, "air_density"):
            sky.air_density = wplan["air_density"]
        if hasattr(sky, "dust_density"):
            sky.dust_density = wplan["dust_density"]
        if hasattr(sky, "sun_intensity"):
            sky.sun_intensity = 0.6
        nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
    else:
        r, g, b = wplan["color_rgb"]
        bg.inputs["Color"].default_value = (r, g, b, 1.0)

    scene.world = world


def apply_scene_plan(context, plan: dict) -> tuple[bool, str]:
    """Apply a sanitized Vision Scene Plan to Blender (Lights, World, Camera DoF, AgX, Shadow Catcher)."""
    if bpy is None or not isinstance(plan, dict):
        return False, "Invalid scene plan."

    scene = context.scene
    _capture_snapshot(context)

    col = _get_or_create_collection(scene)
    _clear_collection_objects(col)

    # Hide existing scene lights so the new rig isn't double-lit
    rp_objs = set(col.objects)
    for obj in scene.objects:
        if obj.type == "LIGHT" and obj not in rp_objs:
            obj.hide_viewport = True
            obj.hide_render = True

    bounds = collect_hero_bounds(context)
    center = Vector(bounds["center"])
    radius = float(bounds["radius"])
    min_z = float(bounds["min_z"])

    # Horizontal forward vector from hero toward camera (azimuth 0 = behind camera)
    cam_loc = Vector(bounds["cam_location"])
    to_cam = cam_loc - center
    to_cam.z = 0.0
    if to_cam.length < 1e-4:
        to_cam = Vector((0.0, -1.0, 0.0))
    to_cam.normalize()
    base_az = math.atan2(to_cam.y, to_cam.x)

    # 1. Build Lights
    for lspec in plan.get("lights") or []:
        ldata = bpy.data.lights.new(name=lspec["name"], type=lspec["type"])
        ldata.energy = lspec["energy"]
        ldata.color = tuple(lspec["color_rgb"])
        if lspec["type"] == "SUN" and hasattr(ldata, "angle"):
            ldata.angle = math.radians(lspec["angle_deg"])
        elif lspec["type"] == "AREA" and hasattr(ldata, "size"):
            ldata.size = lspec["size"] * max(0.5, radius * 0.5)
        elif lspec["type"] in ("POINT", "SPOT") and hasattr(ldata, "shadow_soft_size"):
            ldata.shadow_soft_size = lspec["size"] * 0.25

        lobj = bpy.data.objects.new(name=lspec["name"], object_data=ldata)
        col.objects.link(lobj)

        az = base_az + math.radians(lspec["azimuth_deg"])
        el = math.radians(lspec["elevation_deg"])
        dist = radius * lspec["distance_mult"]
        offset = Vector(
            (
                dist * math.cos(el) * math.cos(az),
                dist * math.cos(el) * math.sin(az),
                dist * math.sin(el),
            )
        )
        lobj.location = center + offset
        aim = (center - lobj.location).normalized()
        lobj.rotation_euler = aim.to_track_quat("-Z", "Y").to_euler()

    # 2. Build World
    if plan.get("world"):
        _build_world(scene, plan["world"])

    # 3. Camera DoF
    cam = getattr(scene, "camera", None)
    cplan = plan.get("camera") or {}
    if cam is not None and cam.data is not None and hasattr(cam.data, "dof"):
        dof = cam.data.dof
        dof.use_dof = bool(cplan.get("use_dof", False))
        dof.focus_distance = max(0.1, (center - cam.matrix_world.translation).length)
        dof.aperture_fstop = float(cplan.get("fstop", 4.0))

    # 4. Color Management (AgX)
    cmplan = plan.get("color_management") or {}
    vs = scene.view_settings
    try:
        vs.view_transform = "AgX"
    except Exception:
        pass
    if cmplan.get("look"):
        try:
            vs.look = cmplan["look"]
        except Exception:
            pass
    vs.exposure = float(cmplan.get("exposure", 0.0))

    # 5. Shadow Catcher Ground Plane
    if plan.get("shadow_catcher", True):
        bpy.ops.mesh.primitive_plane_add(size=max(8.0, radius * 10.0), location=(center.x, center.y, min_z))
        plane = context.active_object
        if plane is not None:
            plane.name = SHADOW_CATCHER_NAME
            for c in list(plane.users_collection):
                c.objects.unlink(plane)
            col.objects.link(plane)
            if hasattr(plane, "is_shadow_catcher"):
                plane.is_shadow_catcher = True

    return True, f"Applied {len(plan.get('lights') or [])} light(s), World, and Camera setup."


def revert_scene_setup(context) -> tuple[bool, str]:
    """Remove RenderPal.Scene objects/world and restore pre-setup lights, world, camera, and exposure."""
    global _LAST_SNAPSHOT
    if bpy is None:
        return False, "Blender context unavailable."

    scene = context.scene
    col = bpy.data.collections.get(COLLECTION_NAME)
    if col is not None:
        _clear_collection_objects(col)
        try:
            scene.collection.children.unlink(col)
        except Exception:
            pass
        if col.users == 0:
            bpy.data.collections.remove(col)

    old_world = bpy.data.worlds.get(WORLD_NAME)
    if old_world is not None:
        if scene.world == old_world:
            scene.world = None
        bpy.data.worlds.remove(old_world, do_unlink=True)

    snap = _LAST_SNAPSHOT
    _LAST_SNAPSHOT = None
    if snap:
        for lname, hv, hr in snap.get("lights") or ():
            obj = bpy.data.objects.get(lname)
            if obj is not None:
                obj.hide_viewport = hv
                obj.hide_render = hr
        wname = snap.get("world_name") or ""
        if wname and bpy.data.worlds.get(wname):
            scene.world = bpy.data.worlds.get(wname)
        csnap = snap.get("camera")
        if csnap and bpy.data.objects.get(csnap["name"]):
            cam = bpy.data.objects.get(csnap["name"])
            if cam.data and hasattr(cam.data, "dof"):
                cam.data.dof.use_dof = csnap["use_dof"]
                cam.data.dof.focus_distance = csnap["focus_distance"]
                cam.data.dof.aperture_fstop = csnap["aperture_fstop"]
        vsnap = snap.get("view_settings") or {}
        vs = scene.view_settings
        try:
            if vsnap.get("view_transform"):
                vs.view_transform = vsnap["view_transform"]
        except Exception:
            pass
        try:
            if vsnap.get("look"):
                vs.look = vsnap["look"]
        except Exception:
            pass
        if "exposure" in vsnap:
            vs.exposure = vsnap["exposure"]

    return True, "Reverted RenderPal scene setup."


def has_active_setup(context) -> bool:
    if bpy is None:
        return False
    return bool(bpy.data.collections.get(COLLECTION_NAME) is not None or _LAST_SNAPSHOT is not None)
