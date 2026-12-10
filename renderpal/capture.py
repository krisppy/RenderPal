"""Model-guided Camera and Viewport multi-pass capture for RenderPal."""

from __future__ import annotations

import os
import tempfile

try:
    import bpy
except ImportError:
    bpy = None


_STANDARD_RATIOS = (
    ("1:1", 1.0),
    ("4:3", 4.0 / 3.0),
    ("3:2", 3.0 / 2.0),
    ("16:9", 16.0 / 9.0),
    ("21:9", 21.0 / 9.0),
    ("4:5", 4.0 / 5.0),
    ("3:4", 3.0 / 4.0),
    ("2:3", 2.0 / 3.0),
    ("9:16", 9.0 / 16.0),
)


def describe_object_in_frame(context, obj) -> str:
    """Return a concise 2D camera-frame location & size hint for a 3D placeholder object."""
    if bpy is None or context is None or obj is None:
        return ""
    try:
        from bpy_extras.object_utils import world_to_camera_view
        from mathutils import Vector

        scene = getattr(context, "scene", None)
        cam = getattr(scene, "camera", None) if scene else None
        if scene is None or cam is None:
            loc = obj.matrix_world.translation
            return f"world position ({loc.x:.1f}, {loc.y:.1f}, {loc.z:.1f})"

        corners = getattr(obj, "bound_box", None)
        if corners:
            pts = [world_to_camera_view(scene, cam, obj.matrix_world @ Vector(c)) for c in corners]
        else:
            pts = [world_to_camera_view(scene, cam, obj.matrix_world.translation)]

        xs = [p.x for p in pts]
        ys = [p.y for p in pts]
        cx = max(0.0, min(1.0, (min(xs) + max(xs)) * 0.5))
        cy = max(0.0, min(1.0, (min(ys) + max(ys)) * 0.5))
        h_frac = max(0.05, min(1.0, max(ys) - min(ys)))

        horiz = "left" if cx < 0.37 else ("right" if cx > 0.63 else "center")
        vert = "lower" if cy < 0.37 else ("upper" if cy > 0.63 else "middle")
        pos_str = "center" if (horiz == "center" and vert == "middle") else f"{vert}-{horiz}"
        return f"{pos_str} of frame (x={int(round(cx * 100))}%, y={int(round(cy * 100))}%, ~{int(round(h_frac * 100))}% frame height)"
    except Exception:
        return ""


def detect_aspect_ratio(width: int, height: int) -> str:
    """Map pixel dimensions to the closest standard AI image aspect ratio."""
    if width <= 0 or height <= 0:
        return "1:1"
    ratio = float(width) / float(height)
    best_label = "1:1"
    best_diff = 1e9
    for label, target in _STANDARD_RATIOS:
        diff = abs(ratio - target)
        if diff < best_diff:
            best_diff = diff
            best_label = label
    return best_label


def _crop_area_screenshot_to_canvas(filepath: str, view3d_area) -> None:
    """Crop a screen.screenshot_area PNG to the pure 3D viewport canvas (excluding N/T panels and headers)."""
    if bpy is None:
        return
    try:
        import numpy as np

        img = bpy.data.images.load(filepath, check_existing=False)
        try:
            iw, ih = int(img.size[0]), int(img.size[1])
            aw, ah = int(view3d_area.width), int(view3d_area.height)
            if iw < 16 or ih < 16 or aw < 16 or ah < 16:
                return
            sx = iw / float(aw)
            sy = ih / float(ah)
            x0, x1, y0, y1 = 0, iw, 0, ih
            ax, ay = int(view3d_area.x), int(view3d_area.y)
            for reg in view3d_area.regions:
                rw, rh = int(reg.width), int(reg.height)
                if rw <= 1 or rh <= 1:
                    continue
                rx = int(reg.x) - ax
                ry = int(reg.y) - ay
                if reg.type == "UI":
                    if rx > aw * 0.4:
                        x1 = min(x1, int(round(rx * sx)))
                    else:
                        x0 = max(x0, int(round((rx + rw) * sx)))
                elif reg.type == "TOOLS":
                    if rx < aw * 0.4:
                        x0 = max(x0, int(round((rx + rw) * sx)))
                    else:
                        x1 = min(x1, int(round(rx * sx)))
                elif reg.type in ("HEADER", "TOOL_HEADER"):
                    if ry > ah * 0.5:
                        y1 = min(y1, int(round(ry * sy)))
                    else:
                        y0 = max(y0, int(round((ry + rh) * sy)))
            cw, ch = x1 - x0, y1 - y0
            if cw < 64 or ch < 64 or (cw >= iw - 2 and ch >= ih - 2):
                return
            buf = np.empty(iw * ih * 4, dtype=np.float32)
            img.pixels.foreach_get(buf)
            cropped = np.ascontiguousarray(buf.reshape((ih, iw, 4))[y0:y1, x0:x1, :])
            out_img = bpy.data.images.new(name="_rp_crop_tmp", width=cw, height=ch, alpha=True)
            try:
                out_img.pixels.foreach_set(cropped.ravel())
                out_img.filepath_raw = filepath
                out_img.file_format = "PNG"
                out_img.save()
            finally:
                bpy.data.images.remove(out_img)
        finally:
            bpy.data.images.remove(img)
    except Exception:
        pass


def _downscale_png_in_place(filepath: str, max_dim: int) -> tuple[int, int]:
    """Ensure captured PNG fits within max_dim and return final (width, height)."""
    if bpy is None:
        return 0, 0
    tmp_img = bpy.data.images.load(filepath, check_existing=False)
    try:
        w, h = int(tmp_img.size[0]), int(tmp_img.size[1])
        if max_dim > 0 and max(w, h) > max_dim and w > 0 and h > 0:
            scale = float(max_dim) / float(max(w, h))
            nw = max(1, int(round(w * scale)))
            nh = max(1, int(round(h * scale)))
            tmp_img.scale(nw, nh)
            tmp_img.filepath_raw = filepath
            tmp_img.file_format = "PNG"
            tmp_img.save()
            w, h = nw, nh
        return w, h
    finally:
        try:
            bpy.data.images.remove(tmp_img)
        except Exception:
            pass


def capture_guide_image(
    context,
    source_mode: str = "CAMERA",
    pass_mode: str = "CURRENT",
    max_dim: int = 1280,
    hide_overlays: bool = True,
) -> tuple[str, int, int, str, str]:
    """Capture a temporary PNG guide image of the 3D model from Camera or Viewport.

    Returns (filepath, width, height, aspect_ratio_str, error_message).
    Caller is responsible for deleting filepath when done.
    """
    if bpy is None or context is None or getattr(context, "screen", None) is None:
        return "", 0, 0, "1:1", "No active Blender screen context."

    view3d_area = None
    view3d_region = None
    if getattr(context, "area", None) and context.area.type == "VIEW_3D":
        view3d_area = context.area
    else:
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                view3d_area = area
                break

    if not view3d_area:
        return "", 0, 0, "1:1", "No 3D Viewport found in current workspace."

    for reg in view3d_area.regions:
        if reg.type == "WINDOW":
            view3d_region = reg
            break

    fd, tmp_path = tempfile.mkstemp(prefix="renderpal_guide_", suffix=".png")
    os.close(fd)

    scene = context.scene
    render = scene.render
    orig_filepath = render.filepath
    orig_format = render.image_settings.file_format

    space = getattr(view3d_area.spaces, "active", None)
    region_3d = getattr(space, "region_3d", None) if space else None
    shading = getattr(space, "shading", None) if space else None

    orig_overlays = None
    orig_gizmo = None
    orig_view_persp = None
    orig_shading_type = None
    orig_shading_light = None
    orig_color_type = None
    orig_single_color = None
    orig_show_cavity = None
    orig_cam_bg = None
    cam_data = getattr(getattr(scene, "camera", None), "data", None)

    try:
        render.filepath = tmp_path
        render.image_settings.file_format = "PNG"

        if cam_data is not None and getattr(cam_data, "show_background_images", False):
            orig_cam_bg = True
            cam_data.show_background_images = False

        if space and getattr(space, "type", "") == "VIEW_3D":
            if hide_overlays:
                if hasattr(space, "overlay") and hasattr(space.overlay, "show_overlays"):
                    orig_overlays = space.overlay.show_overlays
                    space.overlay.show_overlays = False
                if hasattr(space, "show_gizmo"):
                    orig_gizmo = space.show_gizmo
                    space.show_gizmo = False

            if source_mode == "CAMERA" and region_3d is not None and getattr(scene, "camera", None) is not None:
                orig_view_persp = region_3d.view_perspective
                region_3d.view_perspective = "CAMERA"

            if shading is not None and pass_mode != "CURRENT":
                orig_shading_type = shading.type
                orig_shading_light = getattr(shading, "light", None)
                orig_color_type = getattr(shading, "color_type", None)
                if hasattr(shading, "single_color"):
                    orig_single_color = tuple(shading.single_color)
                orig_show_cavity = getattr(shading, "show_cavity", None)

                if pass_mode == "CLAY":
                    shading.type = "SOLID"
                    if hasattr(shading, "light"):
                        shading.light = "STUDIO"
                    if hasattr(shading, "color_type"):
                        shading.color_type = "SINGLE"
                    if hasattr(shading, "single_color"):
                        shading.single_color = (0.78, 0.78, 0.78)
                    if hasattr(shading, "show_cavity"):
                        shading.show_cavity = True
                elif pass_mode in ("SOLID", "MATERIAL", "RENDERED"):
                    shading.type = pass_mode

        effective_shading = getattr(shading, "type", "") if shading else ""
        is_rendered = effective_shading == "RENDERED"

        override = {
            "window": context.window,
            "screen": context.screen,
            "area": view3d_area,
        }
        if view3d_region is not None:
            override["region"] = view3d_region

        if is_rendered:
            try:
                bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
            except Exception:
                pass
            with context.temp_override(**override):
                bpy.ops.screen.screenshot_area(filepath=tmp_path)
            _crop_area_screenshot_to_canvas(tmp_path, view3d_area)
        else:
            if pass_mode != "CURRENT" or source_mode == "CAMERA":
                try:
                    bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
                except Exception:
                    pass
            with context.temp_override(**override):
                try:
                    bpy.ops.render.opengl(write_still=True)
                except Exception:
                    bpy.ops.screen.screenshot_area(filepath=tmp_path)
                    _crop_area_screenshot_to_canvas(tmp_path, view3d_area)

        if not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) == 0:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            return "", 0, 0, "1:1", "Guide capture produced an empty image."

        w, h = _downscale_png_in_place(tmp_path, max_dim=max_dim)
        aspect = detect_aspect_ratio(w, h)
        return tmp_path, w, h, aspect, ""
    except Exception as exc:
        if os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return "", 0, 0, "1:1", f"Guide capture failed: {exc}"
    finally:
        if shading is not None:
            if orig_shading_type is not None:
                try:
                    shading.type = orig_shading_type
                except Exception:
                    pass
            if orig_shading_light is not None:
                try:
                    shading.light = orig_shading_light
                except Exception:
                    pass
            if orig_color_type is not None:
                try:
                    shading.color_type = orig_color_type
                except Exception:
                    pass
            if orig_single_color is not None:
                try:
                    shading.single_color = orig_single_color
                except Exception:
                    pass
            if orig_show_cavity is not None:
                try:
                    shading.show_cavity = orig_show_cavity
                except Exception:
                    pass
        if region_3d is not None and orig_view_persp is not None:
            try:
                region_3d.view_perspective = orig_view_persp
            except Exception:
                pass
        if space and getattr(space, "type", "") == "VIEW_3D":
            if orig_overlays is not None and hasattr(space, "overlay"):
                try:
                    space.overlay.show_overlays = orig_overlays
                except Exception:
                    pass
            if orig_gizmo is not None and hasattr(space, "show_gizmo"):
                try:
                    space.show_gizmo = orig_gizmo
                except Exception:
                    pass
        if cam_data is not None and orig_cam_bg is not None:
            try:
                cam_data.show_background_images = orig_cam_bg
            except Exception:
                pass
        render.filepath = orig_filepath
        render.image_settings.file_format = orig_format
