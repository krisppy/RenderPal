"""Blender operators for RenderPal."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import bpy
from bpy.props import EnumProperty, IntProperty, StringProperty

from . import api_client, blockout, capture, edition, history, preferences, presets, scene_setup, state, updater


def _elapsed_ticker():
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None or not hasattr(wm, "renderpal"):
        return None
    rp = wm.renderpal
    if not rp.is_busy:
        return None
    rp.last_elapsed = max(0.0, time.time() - state.runtime.start_time)
    state.tag_redraw_view3d()
    return 0.5


def _open_in_os(folder_path: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(folder_path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", folder_path])
    else:
        subprocess.Popen(["xdg-open", folder_path])


def open_image_in_viewer(filepath: str, mode: str = "AUTO_OPEN"):
    """Load an image into bpy.data.images and optionally display it in a Blender Image Editor."""
    if mode == "OFF" or not filepath or not os.path.isfile(filepath):
        return None
    img = bpy.data.images.load(filepath, check_existing=True)
    img.reload()
    if mode == "IMPORT_ONLY":
        return img

    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return img

    for win in wm.windows:
        scr = getattr(win, "screen", None)
        if scr is None:
            continue
        for area in scr.areas:
            if area.type == "IMAGE_EDITOR":
                area.spaces.active.image = img
                area.tag_redraw()
                return img

    if mode == "AUTO_OPEN" and not bpy.app.background and wm.windows:
        win0 = wm.windows[0]
        try:
            with bpy.context.temp_override(window=win0, screen=win0.screen):
                bpy.ops.wm.window_new()
            new_win = wm.windows[-1]
            if new_win and new_win.screen and new_win.screen.areas:
                area = new_win.screen.areas[0]
                area.type = "IMAGE_EDITOR"
                area.spaces.active.image = img
                area.tag_redraw()
        except Exception:
            pass
    return img


class RENDERPAL_OT_generate(bpy.types.Operator):
    bl_idname = "renderpal.generate"
    bl_label = "Render with RenderPal"
    bl_description = "Capture your 3D model as a guide and generate an AI scene render from your prompt"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and not rp.is_busy)

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        cfg = preferences.resolve_image_config(prefs)
        if not cfg["configured"]:
            self.report({"ERROR"}, f"Image Generator not configured: {cfg['status_hint']}. Open Settings.")
            return {"CANCELLED"}

        wm = context.window_manager
        rp = wm.renderpal

        max_dim = getattr(prefs, "max_capture_dim", 1280) if prefs else 1280
        guide_path, w, h, detected_ar, err = capture.capture_guide_image(
            context,
            source_mode=rp.capture_source,
            pass_mode=rp.guide_pass,
            max_dim=max_dim,
            hide_overlays=True,
        )
        if err or not guide_path:
            state.append_log(wm, "ERROR", err or "Guide capture failed.")
            self.report({"ERROR"}, err or "Guide capture failed.")
            return {"CANCELLED"}

        target_ar = detected_ar if rp.aspect_ratio == "AUTO" else rp.aspect_ratio
        target_size = rp.image_size
        if not edition.is_pro() and target_size != "1K":
            self.report({"INFO"}, "2K, 4K, and 8K output require RenderPal Pro. Rendering at 1K.")
            target_size = "1K"

        accent_hex = presets.rgb_to_hex(rp.accent_color) if rp.use_accent_hex else ""

        reference_paths: list[str] = []
        reference_specs: list[dict] = []
        if edition.is_pro() and len(rp.references) > 0:
            for ref in list(rp.references)[:4]:
                raw_fp = (ref.filepath or "").strip()
                if not raw_fp:
                    continue
                abs_fp = bpy.path.abspath(raw_fp)
                if not os.path.isfile(abs_fp):
                    continue
                img_idx = len(reference_paths) + 2
                reference_paths.append(abs_fp)
                obj = ref.hero_object
                obj_name = obj.name if obj else ""
                frame_hint = capture.describe_object_in_frame(context, obj) if obj else ""
                reference_specs.append(
                    {
                        "index": img_idx,
                        "role": ref.role,
                        "facing": ref.facing,
                        "obj_name": obj_name,
                        "frame_hint": frame_hint,
                    }
                )

        full_prompt = presets.build_guided_prompt(
            user_prompt=rp.prompt,
            preset_id=rp.preset,
            guide_pass=rp.guide_pass,
            fidelity=rp.fidelity,
            time_of_day=rp.env_time_of_day,
            weather=rp.env_weather,
            atmosphere=rp.env_atmosphere,
            film_look=rp.env_film_look,
            protect_hero_material=(rp.protect_hero_material and edition.is_pro()),
            accent_hex=accent_hex,
            reference_specs=reference_specs,
        )

        output_dir = history.get_output_dir(prefs)
        save_guide_copy = bool(getattr(prefs, "save_guide_copy", False)) if prefs else False
        prompt_hint = rp.prompt
        cancel_ev = state.runtime.reset_cancel()
        req_timeout = 240 if target_size in ("4K", "8K") else 180

        rp.is_busy = True
        rp.busy_label = "Rendering..."
        rp.last_elapsed = 0.0
        state.runtime.start_time = time.time()
        ref_log = f", +{len(reference_paths)} ref" if reference_paths else ""
        state.append_log(wm, "INFO", f"Captured {w}x{h} ({rp.guide_pass}, {target_size}{ref_log}) -> {cfg['provider']} ({cfg['image_model']})")
        bpy.app.timers.register(_elapsed_ticker, first_interval=0.5)
        state.tag_redraw_view3d()

        def _worker():
            raw_bytes = None
            out_ext = "png"
            err_msg = ""
            try:
                raw_bytes, out_ext = api_client.edit_image(
                    provider=cfg["provider"],
                    base_url=cfg["base_url"],
                    api_key=cfg["api_key"],
                    model=cfg["image_model"],
                    prompt=full_prompt,
                    image_path=guide_path,
                    aspect_ratio=target_ar,
                    image_size=target_size,
                    timeout=req_timeout,
                    cancel_event=cancel_ev,
                    reference_paths=reference_paths,
                )
            except Exception as exc:
                err_msg = str(exc)

            def _finish():
                try:
                    wm_cur = getattr(bpy.context, "window_manager", None)
                    rp_cur = getattr(wm_cur, "renderpal", None) if wm_cur else None
                    elapsed = max(0.0, time.time() - state.runtime.start_time)

                    if err_msg:
                        if rp_cur:
                            rp_cur.is_busy = False
                            rp_cur.busy_label = ""
                            rp_cur.last_elapsed = elapsed
                        state.append_log(wm_cur, "ERROR", err_msg)
                        state.tag_redraw_view3d()
                        return

                    if raw_bytes:
                        saved_path = history.save_render_bytes(
                            raw_bytes=raw_bytes,
                            ext=out_ext,
                            output_dir=output_dir,
                            prompt_hint=prompt_hint,
                            guide_src_path=guide_path,
                            save_guide_copy=save_guide_copy,
                        )
                        history.clear_preview_cache()
                        history.get_preview_icon_id(saved_path)
                        prefs_cur = preferences.get_prefs(bpy.context)
                        viewer_mode = getattr(prefs_cur, "auto_image_viewer", "AUTO_OPEN") if prefs_cur else "AUTO_OPEN"
                        open_image_in_viewer(saved_path, mode=viewer_mode)
                        if rp_cur:
                            rp_cur.history_index = 0
                            rp_cur.show_preview = True
                            rp_cur.connection_state = "CONNECTED"
                            rp_cur.connection_message = f"Connected ({cfg['provider']})"
                        state.append_log(
                            wm_cur,
                            "INFO",
                            f"Saved {os.path.basename(saved_path)} in {elapsed:.1f}s",
                        )

                    if rp_cur:
                        rp_cur.is_busy = False
                        rp_cur.busy_label = ""
                        rp_cur.last_elapsed = elapsed
                    state.tag_redraw_view3d()
                finally:
                    if guide_path and os.path.isfile(guide_path):
                        try:
                            os.remove(guide_path)
                        except OSError:
                            pass

            state.runtime.enqueue_main_thread(_finish)

        t = threading.Thread(target=_worker, daemon=True)
        state.runtime.worker_thread = t
        t.start()
        return {"FINISHED"}


class RENDERPAL_OT_cancel(bpy.types.Operator):
    bl_idname = "renderpal.cancel"
    bl_label = "Cancel Render"
    bl_description = "Cancel the active AI render request"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and rp.is_busy)

    def execute(self, context):
        state.runtime.cancel_event.set()
        rp = context.window_manager.renderpal
        rp.busy_label = "Cancelling..."
        state.append_log(context.window_manager, "WARN", "Cancellation requested.")
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_enhance_prompt(bpy.types.Operator):
    bl_idname = "renderpal.enhance_prompt"
    bl_label = "Enhance Prompt"
    bl_description = "Use AI to expand your short scene description into a detailed photography prompt"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and not rp.is_busy)

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        cfg = preferences.resolve_active_config(prefs)
        if not cfg["configured"]:
            self.report({"ERROR"}, f"RenderPal not configured: {cfg['status_hint']}.")
            return {"CANCELLED"}

        wm = context.window_manager
        rp = wm.renderpal

        guide_path, _, _, _, _ = capture.capture_guide_image(
            context,
            source_mode=rp.capture_source,
            pass_mode=rp.guide_pass,
            max_dim=768,
            hide_overlays=True,
        )
        preset_obj = presets.get_preset_by_id(rp.preset)
        preset_name = preset_obj["name"] if preset_obj and preset_obj["id"] != "none" else ""
        env_summary = presets.build_environment_summary(
            time_of_day=rp.env_time_of_day,
            weather=rp.env_weather,
            atmosphere=rp.env_atmosphere,
        )
        film_look_text = presets.get_film_look_text(rp.env_film_look)
        user_prompt = rp.prompt
        guide_pass = rp.guide_pass
        cancel_ev = state.runtime.reset_cancel()

        rp.is_busy = True
        rp.busy_label = "Enhancing..."
        rp.last_elapsed = 0.0
        state.runtime.start_time = time.time()
        bpy.app.timers.register(_elapsed_ticker, first_interval=0.5)
        state.tag_redraw_view3d()

        def _worker():
            enhanced = ""
            err_msg = ""
            try:
                enhanced = api_client.enhance_prompt(
                    provider=cfg["provider"],
                    base_url=cfg["base_url"],
                    api_key=cfg["api_key"],
                    model=cfg["enhancer_model"],
                    user_prompt=user_prompt,
                    preset_name=preset_name,
                    guide_pass=guide_pass,
                    image_path=guide_path,
                    env_summary=env_summary,
                    film_look_text=film_look_text,
                    protect_hero_material=(rp.protect_hero_material and edition.is_pro()),
                    timeout=60,
                    cancel_event=cancel_ev,
                )
            except Exception as exc:
                err_msg = str(exc)

            def _finish():
                try:
                    wm_cur = getattr(bpy.context, "window_manager", None)
                    rp_cur = getattr(wm_cur, "renderpal", None) if wm_cur else None
                    if rp_cur:
                        rp_cur.is_busy = False
                        rp_cur.busy_label = ""
                        if enhanced and not err_msg:
                            rp_cur.prompt = enhanced
                            state.append_log(wm_cur, "INFO", "Prompt enhanced.")
                        elif err_msg:
                            state.append_log(wm_cur, "ERROR", f"Enhance failed: {err_msg}")
                    state.tag_redraw_view3d()
                finally:
                    if guide_path and os.path.isfile(guide_path):
                        try:
                            os.remove(guide_path)
                        except OSError:
                            pass

            state.runtime.enqueue_main_thread(_finish)

        threading.Thread(target=_worker, daemon=True).start()
        return {"FINISHED"}


class RENDERPAL_OT_open_settings(bpy.types.Operator):
    bl_idname = "renderpal.open_settings"
    bl_label = "RenderPal Settings"
    bl_description = "Open RenderPal Add-on Preferences"

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        if prefs and (len(prefs.available_image_models) == 0 or len(prefs.available_enhancer_models) == 0):
            preferences.populate_model_lists(prefs)
        bpy.ops.preferences.addon_show(module=__package__)
        return {"FINISHED"}


def _run_fetch_models_async(context) -> None:
    prefs = preferences.get_prefs(context)
    cfg = preferences.resolve_active_config(prefs)
    img_cfg = preferences.resolve_image_config(prefs)
    wm = context.window_manager
    rp = wm.renderpal
    rp.connection_message = "Fetching models..."

    def _worker():
        ok, msg, cats = api_client.fetch_models(cfg["provider"], cfg["base_url"], cfg["api_key"], timeout=20)
        img_cats = None
        if img_cfg["provider"] != cfg["provider"] and img_cfg["configured"]:
            i_ok, _i_msg, i_cats = api_client.fetch_models(
                img_cfg["provider"], img_cfg["base_url"], img_cfg["api_key"], timeout=20
            )
            if i_ok:
                img_cats = i_cats

        def _finish():
            wm_cur = getattr(bpy.context, "window_manager", None)
            rp_cur = getattr(wm_cur, "renderpal", None) if wm_cur else None
            prefs_cur = preferences.get_prefs(bpy.context)
            if ok and prefs_cur:
                preferences.populate_model_lists(prefs_cur, cats, image_categorized=img_cats)
            elif prefs_cur and len(prefs_cur.available_image_models) == 0:
                preferences.populate_model_lists(prefs_cur)
            if rp_cur:
                rp_cur.connection_state = "CONNECTED" if ok else "ERROR"
                rp_cur.connection_message = msg
            state.append_log(wm_cur, "INFO" if ok else "ERROR", msg)
            state.tag_redraw_view3d()

        state.runtime.enqueue_main_thread(_finish)

    threading.Thread(target=_worker, daemon=True).start()


def _run_fetch_image_models_async(context) -> None:
    prefs = preferences.get_prefs(context)
    img_cfg = preferences.resolve_image_config(prefs)
    wm = context.window_manager

    def _worker():
        ok, msg, cats = api_client.fetch_models(
            img_cfg["provider"], img_cfg["base_url"], img_cfg["api_key"], timeout=20
        )

        def _finish():
            wm_cur = getattr(bpy.context, "window_manager", None)
            prefs_cur = preferences.get_prefs(bpy.context)
            if ok and prefs_cur:
                preferences.populate_model_lists(prefs_cur, image_categorized=cats)
            elif prefs_cur:
                preferences.populate_model_lists(prefs_cur)
            state.append_log(wm_cur, "INFO" if ok else "ERROR", f"Image Models: {msg}")
            state.tag_redraw_view3d()

        state.runtime.enqueue_main_thread(_finish)

    threading.Thread(target=_worker, daemon=True).start()


class RENDERPAL_OT_fetch_models(bpy.types.Operator):
    bl_idname = "renderpal.fetch_models"
    bl_label = "Refresh Models"
    bl_description = "Fetch live Enhancer and Vision models from the active AI Provider"

    def execute(self, context):
        _run_fetch_models_async(context)
        return {"FINISHED"}


class RENDERPAL_OT_fetch_image_models(bpy.types.Operator):
    bl_idname = "renderpal.fetch_image_models"
    bl_label = "Refresh Image Models"
    bl_description = "Fetch live Image models from the active Image Generator provider"

    def execute(self, context):
        _run_fetch_image_models_async(context)
        return {"FINISHED"}


class RENDERPAL_OT_test_connection(bpy.types.Operator):
    bl_idname = "renderpal.test_connection"
    bl_label = "Test Connection"
    bl_description = "Test connectivity and load available models from the configured AI provider"

    def execute(self, context):
        _run_fetch_models_async(context)
        return {"FINISHED"}


class RENDERPAL_OT_import_blendpal_prefs(bpy.types.Operator):
    bl_idname = "renderpal.import_blendpal_prefs"
    bl_label = "Import Keys from BlendPal"
    bl_description = "Copy API keys and CLI paths from an installed BlendPal add-on"

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        if not prefs:
            return {"CANCELLED"}

        bp_prefs = None
        for mod_name, addon in context.preferences.addons.items():
            if "blendpal" in mod_name.lower() and hasattr(addon, "preferences"):
                bp_prefs = addon.preferences
                break

        if bp_prefs is None:
            self.report({"WARNING"}, "BlendPal add-on not found or not enabled.")
            return {"CANCELLED"}

        copied = []
        for attr in (
            "api_key_gemini",
            "api_key_openrouter",
            "api_key_openai",
            "api_key_anthropic",
            "cli_path_antigravity",
            "cli_path_codex",
            "cli_path_claude",
        ):
            val = (getattr(bp_prefs, attr, "") or "").strip()
            if val and hasattr(prefs, attr):
                setattr(prefs, attr, val)
                copied.append(attr)

        bp_vis = (getattr(bp_prefs, "vision_model", "") or "").strip()
        if bp_vis:
            prefs.vision_model = bp_vis
            copied.append("vision_model")

        bp_prov = (getattr(bp_prefs, "provider", "") or "").upper()
        if bp_prov in ("GEMINI", "OPENROUTER", "OPENAI", "ANTHROPIC", "ANTIGRAVITY_CLI", "CODEX_CLI", "CLAUDE_CLI"):
            prefs.provider = bp_prov

        fb_prov = (getattr(bp_prefs, "image_gen_provider", "") or "").upper()
        if fb_prov in ("GEMINI", "OPENROUTER", "OPENAI", "ANTIGRAVITY_CLI", "CODEX_CLI"):
            prefs.image_provider = fb_prov
            copied.append("image_provider")

        fb_img_model = (getattr(bp_prefs, "image_gen_model", "") or "").strip()
        if fb_img_model:
            prefs.image_model = fb_img_model
            copied.append("image_model")

        preferences._on_provider_change(prefs, context)
        preferences._on_image_provider_change(prefs, context)
        if not copied:
            self.report({"INFO"}, "BlendPal found, but no saved keys or CLI paths were set.")
        else:
            self.report({"INFO"}, f"Imported {len(copied)} setting(s) from BlendPal.")
        return {"FINISHED"}


class RENDERPAL_OT_set_model(bpy.types.Operator):
    bl_idname = "renderpal.set_model"
    bl_label = "Select Model"
    bl_description = "Set the active image model ID"

    model_id: StringProperty(default="")

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        if prefs and self.model_id:
            prefs.image_model = self.model_id
        return {"FINISHED"}


class RENDERPAL_OT_save_preset(bpy.types.Operator):
    bl_idname = "renderpal.save_preset"
    bl_label = "Save Style Preset"
    bl_description = "Save a custom style preset"

    preset_name: StringProperty(name="Name", default="My Custom Style")
    style_prompt: StringProperty(
        name="Style Prompt",
        description="Visual style directives appended to your scene description",
        default="",
    )

    def invoke(self, context, event):
        rp = context.window_manager.renderpal
        cur = presets.get_preset_by_id(rp.preset)
        if cur and cur.get("style_prompt"):
            self.style_prompt = cur["style_prompt"]
        elif rp.prompt.strip():
            self.style_prompt = rp.prompt.strip()
        return context.window_manager.invoke_props_dialog(self, width=360)

    def execute(self, context):
        try:
            entry = presets.save_custom_preset(self.preset_name, self.style_prompt)
            context.window_manager.renderpal.preset = entry["id"]
            self.report({"INFO"}, f"Saved preset '{entry['name']}'.")
            state.tag_redraw_view3d()
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class RENDERPAL_OT_delete_preset(bpy.types.Operator):
    bl_idname = "renderpal.delete_preset"
    bl_label = "Delete Custom Preset"
    bl_description = "Delete the currently selected custom preset"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and presets.is_custom_preset(rp.preset))

    def execute(self, context):
        rp = context.window_manager.renderpal
        if presets.delete_custom_preset(rp.preset):
            rp.preset = presets.BUILTIN_PRESETS[0]["id"]
            self.report({"INFO"}, "Deleted custom preset.")
            state.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class RENDERPAL_OT_cleanup_history(bpy.types.Operator):
    bl_idname = "renderpal.cleanup_history"
    bl_label = "Cleanup History"
    bl_description = "Delete saved RenderPal images matching the selected timeframe"

    mode: EnumProperty(
        items=(
            ("1H", "1h", "Delete renders older than 1 hour"),
            ("24H", "24h", "Delete renders older than 24 hours"),
            ("ALL", "All", "Delete all renders"),
        ),
        default="ALL",
    )

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        out_dir = history.get_output_dir(prefs)
        deleted = history.cleanup_renders(out_dir, self.mode)
        rp = context.window_manager.renderpal
        rp.history_index = 0
        state.append_log(context.window_manager, "INFO", f"Cleaned {deleted} render(s) ({self.mode}).")
        self.report({"INFO"}, f"Removed {deleted} render(s).")
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_open_folder(bpy.types.Operator):
    bl_idname = "renderpal.open_folder"
    bl_label = "Open Folder"
    bl_description = "Open the RenderPal output folder in your file manager"

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        out_dir = history.get_output_dir(prefs)
        try:
            _open_in_os(out_dir)
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Could not open folder: {exc}")
            return {"CANCELLED"}


class RENDERPAL_OT_history_nav(bpy.types.Operator):
    bl_idname = "renderpal.history_nav"
    bl_label = "Browse Renders"
    bl_description = "Navigate between previously generated renders"

    delta: IntProperty(default=1)

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        renders = history.list_renders(history.get_output_dir(prefs))
        if not renders:
            return {"CANCELLED"}
        rp = context.window_manager.renderpal
        rp.history_index = max(0, min(len(renders) - 1, rp.history_index + self.delta))
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_view_full_size(bpy.types.Operator):
    bl_idname = "renderpal.view_full_size"
    bl_label = "View Full Size"
    bl_description = "Open the current preview render in Blender's Image Editor"

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        renders = history.list_renders(history.get_output_dir(prefs))
        if not renders:
            self.report({"WARNING"}, "No renders available.")
            return {"CANCELLED"}
        rp = context.window_manager.renderpal
        idx = max(0, min(len(renders) - 1, rp.history_index))
        filepath = renders[idx]
        if not os.path.isfile(filepath):
            self.report({"WARNING"}, "Render file no longer exists.")
            return {"CANCELLED"}

        open_image_in_viewer(filepath, mode="AUTO_OPEN")
        return {"FINISHED"}


def is_camera_bg_active(context, filepath: str = "") -> bool:
    """Return True if the active scene camera is currently displaying the given (or any) background image."""
    scene = getattr(context, "scene", None)
    cam = getattr(scene, "camera", None) if scene else None
    cam_data = getattr(cam, "data", None) if cam else None
    if cam_data is None or not getattr(cam_data, "show_background_images", False):
        return False
    bgs = getattr(cam_data, "background_images", ())
    target_norm = os.path.normcase(os.path.abspath(filepath)) if filepath else ""
    for bg in bgs:
        if not getattr(bg, "show_background_image", True):
            continue
        img = getattr(bg, "image", None)
        if img is None:
            continue
        if not target_norm:
            return True
        img_fp = getattr(img, "filepath", "") or ""
        if img_fp:
            try:
                abs_fp = bpy.path.abspath(img_fp)
            except Exception:
                abs_fp = img_fp
            if os.path.normcase(os.path.abspath(abs_fp)) == target_norm:
                return True
    return False


class RENDERPAL_OT_set_camera_bg(bpy.types.Operator):
    bl_idname = "renderpal.set_camera_bg"
    bl_label = "Cam BG"
    bl_description = "Toggle the current AI render as the active Camera's background image"

    @classmethod
    def poll(cls, context):
        return bool(getattr(context.scene, "camera", None) and context.scene.camera.data)

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        renders = history.list_renders(history.get_output_dir(prefs))
        cam_data = context.scene.camera.data

        if not renders:
            if getattr(cam_data, "show_background_images", False):
                cam_data.show_background_images = False
                state.tag_redraw_view3d()
                self.report({"INFO"}, "Camera background disabled.")
                return {"FINISHED"}
            self.report({"WARNING"}, "No renders available.")
            return {"CANCELLED"}

        rp = context.window_manager.renderpal
        idx = max(0, min(len(renders) - 1, rp.history_index))
        filepath = renders[idx]

        if is_camera_bg_active(context, filepath):
            cam_data.show_background_images = False
            state.tag_redraw_view3d()
            self.report({"INFO"}, "Camera background disabled.")
            return {"FINISHED"}

        if not os.path.isfile(filepath):
            return {"CANCELLED"}

        cam_data.show_background_images = True
        img = bpy.data.images.load(filepath, check_existing=True)
        img.reload()
        bg = cam_data.background_images[0] if cam_data.background_images else cam_data.background_images.new()
        bg.image = img
        bg.show_background_image = True
        bg.alpha = 0.85
        state.tag_redraw_view3d()
        self.report({"INFO"}, f"Camera background enabled: {os.path.basename(filepath)}.")
        return {"FINISHED"}


class RENDERPAL_OT_reset_environment(bpy.types.Operator):
    bl_idname = "renderpal.reset_environment"
    bl_label = "Reset Environment"
    bl_description = "Reset Time of Day, Weather, and Atmosphere back to Auto"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(
            rp
            and (
                rp.env_time_of_day != "AUTO"
                or rp.env_weather != "AUTO"
                or rp.env_atmosphere != "AUTO"
                or rp.env_film_look != "AUTO"
            )
        )

    def execute(self, context):
        rp = context.window_manager.renderpal
        rp.env_time_of_day = "AUTO"
        rp.env_weather = "AUTO"
        rp.env_atmosphere = "AUTO"
        rp.env_film_look = "AUTO"
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_match_scene(bpy.types.Operator):
    bl_idname = "renderpal.match_scene"
    bl_label = "Match Scene to Render"
    bl_description = "Analyze the generated AI render with Vision AI and build matching Blender Lights, World, Camera DoF, and AgX Look (Pro)"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and not rp.is_busy)

    def execute(self, context):
        if not edition.is_pro():
            self.report({"WARNING"}, f"Match Scene to Render is a RenderPal Pro feature ({edition.PRO_STORE_URL}).")
            return {"CANCELLED"}

        prefs = preferences.get_prefs(context)
        cfg = preferences.resolve_active_config(prefs)
        if not cfg["configured"]:
            self.report({"ERROR"}, f"RenderPal not configured: {cfg['status_hint']}. Open Settings.")
            return {"CANCELLED"}

        renders = history.list_renders(history.get_output_dir(prefs))
        if not renders:
            self.report({"WARNING"}, "Generate an AI render first before matching the scene.")
            return {"CANCELLED"}

        wm = context.window_manager
        rp = wm.renderpal
        idx = max(0, min(len(renders) - 1, rp.history_index))
        render_path = renders[idx]
        if not os.path.isfile(render_path):
            self.report({"WARNING"}, "Selected render file does not exist.")
            return {"CANCELLED"}

        bounds = scene_setup.collect_hero_bounds(context)
        user_prompt = (
            f"Live Blender Hero Bounds & Camera JSON:\n{json.dumps(bounds)}\n\n"
            "Analyze the attached AI render and output the exact JSON Scene Setup Plan."
        )
        cancel_ev = state.runtime.reset_cancel()

        rp.is_busy = True
        rp.busy_label = "Matching Scene..."
        rp.last_elapsed = 0.0
        state.runtime.start_time = time.time()
        state.append_log(wm, "INFO", f"Analyzing {os.path.basename(render_path)} with {cfg['vision_model']}...")
        bpy.app.timers.register(_elapsed_ticker, first_interval=0.5)
        state.tag_redraw_view3d()

        def _worker():
            plan = None
            err_msg = ""
            try:
                raw_txt = api_client.vision_json_completion(
                    provider=cfg["provider"],
                    base_url=cfg["base_url"],
                    api_key=cfg["api_key"],
                    model=cfg["vision_model"],
                    system_prompt=scene_setup._SCENE_SETUP_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    image_path=render_path,
                    timeout=90,
                    cancel_event=cancel_ev,
                )
                plan, err_msg = scene_setup.parse_and_sanitize_scene_plan(raw_txt)
            except Exception as exc:
                err_msg = str(exc)

            def _finish():
                wm_cur = getattr(bpy.context, "window_manager", None)
                rp_cur = getattr(wm_cur, "renderpal", None) if wm_cur else None
                elapsed = max(0.0, time.time() - state.runtime.start_time)
                if err_msg or not plan:
                    if rp_cur:
                        rp_cur.is_busy = False
                        rp_cur.busy_label = ""
                        rp_cur.last_elapsed = elapsed
                    state.append_log(wm_cur, "ERROR", err_msg or "Failed to parse scene plan.")
                    state.tag_redraw_view3d()
                    return

                ok, msg = scene_setup.apply_scene_plan(bpy.context, plan)
                if rp_cur:
                    rp_cur.is_busy = False
                    rp_cur.busy_label = ""
                    rp_cur.last_elapsed = elapsed
                    if ok:
                        summary = " · ".join(plan.get("summary") or ())
                        rp_cur.last_scene_summary = summary or msg
                state.append_log(wm_cur, "INFO" if ok else "ERROR", msg)
                state.tag_redraw_view3d()

            state.runtime.enqueue_main_thread(_finish)

        threading.Thread(target=_worker, daemon=True).start()
        return {"FINISHED"}


class RENDERPAL_OT_revert_scene(bpy.types.Operator):
    bl_idname = "renderpal.revert_scene"
    bl_label = "Revert Scene"
    bl_description = "Remove RenderPal.Scene lights/world and restore your previous lighting and exposure"

    @classmethod
    def poll(cls, context):
        return scene_setup.has_active_setup(context)

    def execute(self, context):
        ok, msg = scene_setup.revert_scene_setup(context)
        rp = context.window_manager.renderpal
        rp.last_scene_summary = ""
        state.append_log(context.window_manager, "INFO" if ok else "ERROR", msg)
        self.report({"INFO"}, msg)
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_generate_blockout(bpy.types.Operator):
    bl_idname = "renderpal.generate_blockout"
    bl_label = "Build 3D Blockout"
    bl_description = "Generate an editable, color-coded low-poly 3D blockout from your scene idea (Pro)"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and not rp.is_busy)

    def execute(self, context):
        if not edition.is_pro():
            self.report({"WARNING"}, f"AI 3D Scene Blockout is a RenderPal Pro feature ({edition.PRO_STORE_URL}).")
            return {"CANCELLED"}

        prefs = preferences.get_prefs(context)
        cfg = preferences.resolve_active_config(prefs)
        if not cfg["configured"]:
            self.report({"ERROR"}, f"RenderPal not configured: {cfg['status_hint']}. Open Settings.")
            return {"CANCELLED"}

        wm = context.window_manager
        rp = wm.renderpal
        idea = (rp.blockout_idea or "").strip() or (rp.prompt or "").strip()
        if not idea:
            self.report({"WARNING"}, "Describe your scene idea first (e.g. Ayutthaya Thai riverside market diorama).")
            return {"CANCELLED"}

        style = rp.blockout_style
        custom_layout = rp.blockout_custom_layout
        user_prompt = blockout.build_blockout_user_prompt(idea, style=style, custom_layout=custom_layout)
        cancel_ev = state.runtime.reset_cancel()

        rp.is_busy = True
        rp.busy_label = "Building 3D Blockout..."
        rp.last_elapsed = 0.0
        state.runtime.start_time = time.time()
        state.append_log(wm, "INFO", f"Generating {style} 3D blockout via {cfg['enhancer_model']}...")
        bpy.app.timers.register(_elapsed_ticker, first_interval=0.5)
        state.tag_redraw_view3d()

        def _worker():
            spec = None
            err_msg = ""
            try:
                raw_txt = api_client.text_json_completion(
                    provider=cfg["provider"],
                    base_url=cfg["base_url"],
                    api_key=cfg["api_key"],
                    model=cfg["enhancer_model"],
                    system_prompt=blockout._BLOCKOUT_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    timeout=90,
                    cancel_event=cancel_ev,
                )
                spec, err_msg = blockout.parse_and_sanitize_blockout(raw_txt)
            except Exception as exc:
                err_msg = str(exc)

            def _finish():
                wm_cur = getattr(bpy.context, "window_manager", None)
                rp_cur = getattr(wm_cur, "renderpal", None) if wm_cur else None
                elapsed = max(0.0, time.time() - state.runtime.start_time)
                if err_msg or not spec:
                    if rp_cur:
                        rp_cur.is_busy = False
                        rp_cur.busy_label = ""
                        rp_cur.last_elapsed = elapsed
                    state.append_log(wm_cur, "ERROR", err_msg or "Failed to parse 3D blockout.")
                    state.tag_redraw_view3d()
                    return

                ok, msg = blockout.build_blockout_in_blender(bpy.context, spec)
                if rp_cur:
                    rp_cur.is_busy = False
                    rp_cur.busy_label = ""
                    rp_cur.last_elapsed = elapsed
                    if ok and spec.get("render_prompt") and not (rp_cur.prompt or "").strip():
                        rp_cur.prompt = spec["render_prompt"]
                state.append_log(wm_cur, "INFO" if ok else "ERROR", msg)
                state.tag_redraw_view3d()

            state.runtime.enqueue_main_thread(_finish)

        threading.Thread(target=_worker, daemon=True).start()
        return {"FINISHED"}


class RENDERPAL_OT_clear_blockout(bpy.types.Operator):
    bl_idname = "renderpal.clear_blockout"
    bl_label = "Clear Blockout"
    bl_description = "Remove all objects and camera in RenderPal.Blockout"

    @classmethod
    def poll(cls, context):
        return blockout.has_active_blockout(context)

    def execute(self, context):
        ok, msg = blockout.clear_blockout(context)
        state.append_log(context.window_manager, "INFO" if ok else "ERROR", msg)
        self.report({"INFO"}, msg)
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_check_updates(bpy.types.Operator):
    bl_idname = "renderpal.check_updates"
    bl_label = "Check for Updates"
    bl_description = "Check GitHub Releases for a newer version of RenderPal"

    def execute(self, context):
        updater.check_for_updates_async(force=True)
        return {"FINISHED"}


class RENDERPAL_OT_copy_prompt(bpy.types.Operator):
    bl_idname = "renderpal.copy_prompt"
    bl_label = "Copy Prompt"
    bl_description = "Copy the scene prompt text to your clipboard"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and rp.prompt.strip())

    def execute(self, context):
        context.window_manager.clipboard = context.window_manager.renderpal.prompt
        self.report({"INFO"}, "Prompt copied to clipboard.")
        return {"FINISHED"}


class RENDERPAL_OT_clear_prompt(bpy.types.Operator):
    bl_idname = "renderpal.clear_prompt"
    bl_label = "Clear Prompt"
    bl_description = "Clear the scene prompt text"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and rp.prompt.strip() and not rp.is_busy)

    def execute(self, context):
        context.window_manager.renderpal.prompt = ""
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_enhance_blockout_idea(bpy.types.Operator):
    bl_idname = "renderpal.enhance_blockout_idea"
    bl_label = "Enhance 3D Idea"
    bl_description = "Expand your short 3D scene idea into a detailed spatial layout for 3D Blockout"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and not rp.is_busy)

    def execute(self, context):
        prefs = preferences.get_prefs(context)
        cfg = preferences.resolve_active_config(prefs)
        if not cfg["configured"]:
            self.report({"ERROR"}, f"RenderPal not configured: {cfg['status_hint']}. Open Settings.")
            return {"CANCELLED"}

        wm = context.window_manager
        rp = wm.renderpal
        brief = (rp.blockout_idea or "").strip() or (rp.prompt or "").strip() or "a cozy riverside market diorama"
        style = rp.blockout_style
        custom_layout = (rp.blockout_custom_layout or "").strip()
        cancel_ev = state.runtime.reset_cancel()

        sys_prompt = (
            "You are a 3D Environment Concept Artist and Level Designer. "
            "Rewrite the user's short 3D scene idea into one concise, concrete spatial layout description (45-80 words) "
            "for a low-poly 3D blockout generator. Specify foreground, midground, and background landmarks, "
            "paths or waterways, key structures, vehicles/boats, and foliage suited to the requested layout style. "
            "Return ONLY the rewritten description text with no quotes, markdown, or commentary."
        )
        custom_note = f"\nCustom layout rules: {custom_layout}" if (style == "CUSTOM" and custom_layout) else ""
        user_prompt = f"Layout style: {style}{custom_note}\nShort idea: {brief}"

        rp.is_busy = True
        rp.busy_label = "Enhancing 3D Idea..."
        rp.last_elapsed = 0.0
        state.runtime.start_time = time.time()
        bpy.app.timers.register(_elapsed_ticker, first_interval=0.5)
        state.tag_redraw_view3d()

        def _worker():
            enhanced = ""
            err_msg = ""
            try:
                enhanced = api_client.text_json_completion(
                    provider=cfg["provider"],
                    base_url=cfg["base_url"],
                    api_key=cfg["api_key"],
                    model=cfg["enhancer_model"],
                    system_prompt=sys_prompt,
                    user_prompt=user_prompt,
                    timeout=60,
                    cancel_event=cancel_ev,
                ).strip().strip('"')
            except Exception as exc:
                err_msg = str(exc)

            def _finish():
                wm_cur = getattr(bpy.context, "window_manager", None)
                rp_cur = getattr(wm_cur, "renderpal", None) if wm_cur else None
                if rp_cur:
                    rp_cur.is_busy = False
                    rp_cur.busy_label = ""
                    if enhanced and not err_msg:
                        rp_cur.blockout_idea = enhanced
                        state.append_log(wm_cur, "INFO", "3D Blockout idea enhanced.")
                    elif err_msg:
                        state.append_log(wm_cur, "ERROR", f"Enhance 3D Idea failed: {err_msg}")
                state.tag_redraw_view3d()

            state.runtime.enqueue_main_thread(_finish)

        threading.Thread(target=_worker, daemon=True).start()
        return {"FINISHED"}


class RENDERPAL_OT_copy_blockout_idea(bpy.types.Operator):
    bl_idname = "renderpal.copy_blockout_idea"
    bl_label = "Copy 3D Idea"
    bl_description = "Copy the 3D Scene Blockout idea text to your clipboard"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and rp.blockout_idea.strip())

    def execute(self, context):
        context.window_manager.clipboard = context.window_manager.renderpal.blockout_idea
        self.report({"INFO"}, "3D Blockout idea copied to clipboard.")
        return {"FINISHED"}


class RENDERPAL_OT_clear_blockout_idea(bpy.types.Operator):
    bl_idname = "renderpal.clear_blockout_idea"
    bl_label = "Clear 3D Idea"
    bl_description = "Clear the 3D Scene Blockout idea text"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and rp.blockout_idea.strip() and not rp.is_busy)

    def execute(self, context):
        context.window_manager.renderpal.blockout_idea = ""
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_add_reference(bpy.types.Operator):
    bl_idname = "renderpal.add_reference"
    bl_label = "Add Reference Image"
    bl_description = "Add a reference image (Hero Product, Character, Style, or Material) for multi-image rendering (Pro)"

    filepath: StringProperty(subtype="FILE_PATH", default="")
    filter_image: bpy.props.BoolProperty(default=True, options={"HIDDEN"})

    def invoke(self, context, event):
        if not edition.is_pro():
            self.report({"WARNING"}, f"Multi-Reference Images require RenderPal Pro ({edition.PRO_STORE_URL}).")
            return {"CANCELLED"}
        rp = context.window_manager.renderpal
        if len(rp.references) >= 4:
            self.report({"WARNING"}, "Maximum of 4 reference images reached.")
            return {"CANCELLED"}
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not edition.is_pro():
            self.report({"WARNING"}, f"Multi-Reference Images require RenderPal Pro ({edition.PRO_STORE_URL}).")
            return {"CANCELLED"}
        rp = context.window_manager.renderpal
        if len(rp.references) >= 4:
            self.report({"WARNING"}, "Maximum of 4 reference images reached.")
            return {"CANCELLED"}
        fp = (self.filepath or "").strip()
        if not fp:
            return {"CANCELLED"}
        item = rp.references.add()
        item.filepath = fp
        item.role = "HERO_PRODUCT"
        active_obj = getattr(context, "active_object", None)
        if active_obj and getattr(active_obj, "type", "") == "MESH":
            item.hero_object = active_obj
        rp.show_references = True
        state.tag_redraw_view3d()
        return {"FINISHED"}


class RENDERPAL_OT_remove_reference(bpy.types.Operator):
    bl_idname = "renderpal.remove_reference"
    bl_label = "Remove Reference"
    bl_description = "Remove this reference image slot"

    index: IntProperty(default=0, min=0)

    def execute(self, context):
        rp = context.window_manager.renderpal
        if 0 <= self.index < len(rp.references):
            rp.references.remove(self.index)
            state.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class RENDERPAL_OT_pick_active_hero(bpy.types.Operator):
    bl_idname = "renderpal.pick_active_hero"
    bl_label = "Use Active Object"
    bl_description = "Assign the currently active Blender object as the 3D blockout target for this reference"

    index: IntProperty(default=0, min=0)

    def execute(self, context):
        rp = context.window_manager.renderpal
        obj = getattr(context, "active_object", None)
        if obj is None:
            self.report({"WARNING"}, "Select a 3D placeholder object in the viewport first.")
            return {"CANCELLED"}
        if 0 <= self.index < len(rp.references):
            rp.references[self.index].hero_object = obj
            self.report({"INFO"}, f"Linked hero target: {obj.name}")
            state.tag_redraw_view3d()
            return {"FINISHED"}
        return {"CANCELLED"}


class RENDERPAL_OT_refine_upscale(bpy.types.Operator):
    bl_idname = "renderpal.refine_upscale"
    bl_label = "Refine / Upscale"
    bl_description = "Refine and upscale the selected gallery render to high resolution (2K/4K/8K) without re-capturing (Pro)"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and not rp.is_busy)

    def execute(self, context):
        if not edition.is_pro():
            self.report({"WARNING"}, f"Refine / Upscale is a RenderPal Pro feature ({edition.PRO_STORE_URL}).")
            return {"CANCELLED"}

        prefs = preferences.get_prefs(context)
        cfg = preferences.resolve_image_config(prefs)
        if not cfg["configured"]:
            self.report({"ERROR"}, f"Image Generator not configured: {cfg['status_hint']}. Open Settings.")
            return {"CANCELLED"}

        renders = history.list_renders(history.get_output_dir(prefs))
        if not renders:
            self.report({"WARNING"}, "Generate a render first before refining or upscaling.")
            return {"CANCELLED"}

        wm = context.window_manager
        rp = wm.renderpal
        idx = max(0, min(len(renders) - 1, rp.history_index))
        src_path = renders[idx]
        if not os.path.isfile(src_path):
            self.report({"WARNING"}, "Selected render file does not exist.")
            return {"CANCELLED"}

        target_size = rp.image_size if rp.image_size in ("2K", "4K", "8K") else "4K"
        target_ar = "AUTO" if rp.aspect_ratio == "AUTO" else rp.aspect_ratio
        user_notes = (rp.prompt or "").strip()
        refine_prompt = (
            f"ULTRA-HIGH-DEFINITION REFINE & UPSCALE ({target_size}): Enhance and upscale the attached rendered image "
            "with razor-sharp micro-textures, crisp edges, realistic surface micro-detail, clean anti-aliased highlights, "
            "and accurate global illumination. Strictly preserve the exact composition, camera framing, subjects, colors, "
            "and lighting of the input image without inventing new objects or shifting geometry."
        )
        if user_notes:
            refine_prompt += f" Refinement notes: {user_notes}."

        output_dir = history.get_output_dir(prefs)
        cancel_ev = state.runtime.reset_cancel()
        req_timeout = 240 if target_size in ("4K", "8K") else 180

        rp.is_busy = True
        rp.busy_label = f"Upscaling ({target_size})..."
        rp.last_elapsed = 0.0
        state.runtime.start_time = time.time()
        state.append_log(wm, "INFO", f"Refining {os.path.basename(src_path)} -> {target_size} via {cfg['image_model']}")
        bpy.app.timers.register(_elapsed_ticker, first_interval=0.5)
        state.tag_redraw_view3d()

        def _worker():
            raw_bytes = None
            out_ext = "png"
            err_msg = ""
            try:
                raw_bytes, out_ext = api_client.edit_image(
                    provider=cfg["provider"],
                    base_url=cfg["base_url"],
                    api_key=cfg["api_key"],
                    model=cfg["image_model"],
                    prompt=refine_prompt,
                    image_path=src_path,
                    aspect_ratio=target_ar,
                    image_size=target_size,
                    timeout=req_timeout,
                    cancel_event=cancel_ev,
                )
            except Exception as exc:
                err_msg = str(exc)

            def _finish():
                wm_cur = getattr(bpy.context, "window_manager", None)
                rp_cur = getattr(wm_cur, "renderpal", None) if wm_cur else None
                elapsed = max(0.0, time.time() - state.runtime.start_time)
                if err_msg:
                    if rp_cur:
                        rp_cur.is_busy = False
                        rp_cur.busy_label = ""
                        rp_cur.last_elapsed = elapsed
                    state.append_log(wm_cur, "ERROR", err_msg)
                    state.tag_redraw_view3d()
                    return

                if raw_bytes:
                    saved_path = history.save_render_bytes(
                        raw_bytes=raw_bytes,
                        ext=out_ext,
                        output_dir=output_dir,
                        prompt_hint=f"upscale_{target_size.lower()}",
                    )
                    history.clear_preview_cache()
                    history.get_preview_icon_id(saved_path)
                    prefs_cur = preferences.get_prefs(bpy.context)
                    viewer_mode = getattr(prefs_cur, "auto_image_viewer", "AUTO_OPEN") if prefs_cur else "AUTO_OPEN"
                    open_image_in_viewer(saved_path, mode=viewer_mode)
                    if rp_cur:
                        rp_cur.history_index = 0
                        rp_cur.show_preview = True
                    state.append_log(wm_cur, "INFO", f"Upscaled {os.path.basename(saved_path)} ({target_size}) in {elapsed:.1f}s")

                if rp_cur:
                    rp_cur.is_busy = False
                    rp_cur.busy_label = ""
                    rp_cur.last_elapsed = elapsed
                state.tag_redraw_view3d()

            state.runtime.enqueue_main_thread(_finish)

        threading.Thread(target=_worker, daemon=True).start()
        return {"FINISHED"}


class RENDERPAL_OT_split_hero_bg(bpy.types.Operator):
    bl_idname = "renderpal.split_hero_bg"
    bl_label = "Split Hero & BG"
    bl_description = "Retoucher die-cut: split the selected gallery render into 2 layers — Hero (RGBA alpha) + Clean Background Plate (Pro)"

    @classmethod
    def poll(cls, context):
        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        return bool(rp and not rp.is_busy)

    def execute(self, context):
        if not edition.is_pro():
            self.report({"WARNING"}, f"Split Hero & BG is a RenderPal Pro feature ({edition.PRO_STORE_URL}).")
            return {"CANCELLED"}

        prefs = preferences.get_prefs(context)
        cfg = preferences.resolve_image_config(prefs)
        if not cfg["configured"]:
            self.report({"ERROR"}, f"Image Generator not configured: {cfg['status_hint']}. Open Settings.")
            return {"CANCELLED"}

        renders = history.list_renders(history.get_output_dir(prefs))
        if not renders:
            self.report({"WARNING"}, "Generate a full-scene render first before splitting Hero & BG.")
            return {"CANCELLED"}

        wm = context.window_manager
        rp = wm.renderpal
        idx = max(0, min(len(renders) - 1, rp.history_index))
        src_path = renders[idx]
        if not os.path.isfile(src_path):
            self.report({"WARNING"}, "Selected render file does not exist.")
            return {"CANCELLED"}

        target_size = rp.image_size if rp.image_size in ("1K", "2K", "4K", "8K") else "2K"
        target_ar = "AUTO" if rp.aspect_ratio == "AUTO" else rp.aspect_ratio
        output_dir = history.get_output_dir(prefs)
        cancel_ev = state.runtime.reset_cancel()
        req_timeout = 240 if target_size in ("4K", "8K") else 180

        hero_prompt = (
            "COMMERCIAL RETOUCHER DIE-CUT (TRANSPARENT RGBA PNG): Strictly isolate and extract ONLY the primary hero "
            "subject from this rendered image onto a 100% transparent RGBA alpha background. Preserve EVERY pixel, "
            "camera angle, silhouette, environment reflection, paint highlight, glass reflection, and lighting on the "
            "hero subject 100% identically. Remove the entire background, sky, road/ground, and cast shadows cleanly "
            "with razor-sharp anti-aliased cutout edges. Output a transparent PNG."
        )
        bg_prompt = (
            "COMMERCIAL RETOUCHER CLEAN PLATE: Completely remove the primary hero subject and its cast shadow from "
            "this rendered image. Seamlessly inpaint the occluded road, ground, walls, foliage, and background behind "
            "where the hero was so the result is a clean, empty background plate matching the exact camera framing, "
            "perspective, lighting, colors, and atmosphere of the original image."
        )

        rp.is_busy = True
        rp.busy_label = "Split 1/2: Hero (RGBA)..."
        rp.last_elapsed = 0.0
        state.runtime.start_time = time.time()
        state.append_log(wm, "INFO", f"Splitting {os.path.basename(src_path)} ({target_size}) into Hero RGBA + Clean BG...")
        bpy.app.timers.register(_elapsed_ticker, first_interval=0.5)
        state.tag_redraw_view3d()

        def _set_busy_label(lbl: str):
            def _u():
                wm_c = getattr(bpy.context, "window_manager", None)
                rp_c = getattr(wm_c, "renderpal", None) if wm_c else None
                if rp_c and rp_c.is_busy:
                    rp_c.busy_label = lbl
                    state.tag_redraw_view3d()
            state.runtime.enqueue_main_thread(_u)

        def _worker():
            hero_bytes, hero_ext = None, "png"
            bg_bytes, bg_ext = None, "png"
            err_msg = ""
            try:
                hero_bytes, hero_ext = api_client.edit_image(
                    provider=cfg["provider"],
                    base_url=cfg["base_url"],
                    api_key=cfg["api_key"],
                    model=cfg["image_model"],
                    prompt=hero_prompt,
                    image_path=src_path,
                    aspect_ratio=target_ar,
                    image_size=target_size,
                    timeout=req_timeout,
                    cancel_event=cancel_ev,
                    transparent_bg=True,
                )
                if cancel_ev.is_set():
                    raise RuntimeError("Split cancelled.")
                _set_busy_label("Split 2/2: Clean BG...")
                bg_bytes, bg_ext = api_client.edit_image(
                    provider=cfg["provider"],
                    base_url=cfg["base_url"],
                    api_key=cfg["api_key"],
                    model=cfg["image_model"],
                    prompt=bg_prompt,
                    image_path=src_path,
                    aspect_ratio=target_ar,
                    image_size=target_size,
                    timeout=req_timeout,
                    cancel_event=cancel_ev,
                    transparent_bg=False,
                )
            except Exception as exc:
                err_msg = str(exc)

            def _finish():
                wm_cur = getattr(bpy.context, "window_manager", None)
                rp_cur = getattr(wm_cur, "renderpal", None) if wm_cur else None
                elapsed = max(0.0, time.time() - state.runtime.start_time)
                saved = []
                if bg_bytes:
                    saved.append(
                        history.save_render_bytes(
                            raw_bytes=bg_bytes,
                            ext=bg_ext,
                            output_dir=output_dir,
                            prompt_hint="bg_clean",
                        )
                    )
                if hero_bytes:
                    saved.append(
                        history.save_render_bytes(
                            raw_bytes=hero_bytes,
                            ext=hero_ext,
                            output_dir=output_dir,
                            prompt_hint="hero_rgba",
                        )
                    )
                if saved:
                    history.clear_preview_cache()
                    for sp in saved:
                        history.get_preview_icon_id(sp)
                    prefs_cur = preferences.get_prefs(bpy.context)
                    viewer_mode = getattr(prefs_cur, "auto_image_viewer", "AUTO_OPEN") if prefs_cur else "AUTO_OPEN"
                    open_image_in_viewer(saved[-1], mode=viewer_mode)
                    if rp_cur:
                        rp_cur.history_index = 0
                        rp_cur.show_preview = True

                if rp_cur:
                    rp_cur.is_busy = False
                    rp_cur.busy_label = ""
                    rp_cur.last_elapsed = elapsed

                if err_msg:
                    state.append_log(wm_cur, "ERROR", err_msg)
                else:
                    names = ", ".join(os.path.basename(p) for p in saved)
                    state.append_log(wm_cur, "INFO", f"Saved {len(saved)} split layers ({names}) in {elapsed:.1f}s")
                state.tag_redraw_view3d()

            state.runtime.enqueue_main_thread(_finish)

        threading.Thread(target=_worker, daemon=True).start()
        return {"FINISHED"}


class RENDERPAL_OT_clear_log(bpy.types.Operator):
    bl_idname = "renderpal.clear_log"
    bl_label = "Clear Log"
    bl_description = "Clear RenderPal activity log"

    def execute(self, context):
        context.window_manager.renderpal.logs.clear()
        return {"FINISHED"}


_CLASSES = (
    RENDERPAL_OT_generate,
    RENDERPAL_OT_cancel,
    RENDERPAL_OT_enhance_prompt,
    RENDERPAL_OT_open_settings,
    RENDERPAL_OT_fetch_models,
    RENDERPAL_OT_fetch_image_models,
    RENDERPAL_OT_test_connection,
    RENDERPAL_OT_import_blendpal_prefs,
    RENDERPAL_OT_set_model,
    RENDERPAL_OT_save_preset,
    RENDERPAL_OT_delete_preset,
    RENDERPAL_OT_cleanup_history,
    RENDERPAL_OT_open_folder,
    RENDERPAL_OT_history_nav,
    RENDERPAL_OT_view_full_size,
    RENDERPAL_OT_set_camera_bg,
    RENDERPAL_OT_match_scene,
    RENDERPAL_OT_revert_scene,
    RENDERPAL_OT_generate_blockout,
    RENDERPAL_OT_clear_blockout,
    RENDERPAL_OT_enhance_blockout_idea,
    RENDERPAL_OT_copy_blockout_idea,
    RENDERPAL_OT_clear_blockout_idea,
    RENDERPAL_OT_reset_environment,
    RENDERPAL_OT_check_updates,
    RENDERPAL_OT_copy_prompt,
    RENDERPAL_OT_clear_prompt,
    RENDERPAL_OT_add_reference,
    RENDERPAL_OT_remove_reference,
    RENDERPAL_OT_pick_active_hero,
    RENDERPAL_OT_refine_upscale,
    RENDERPAL_OT_split_hero_bg,
    RENDERPAL_OT_clear_log,
)


def register() -> None:
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
