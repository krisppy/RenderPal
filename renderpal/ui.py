"""3D Viewport N-panel UI for RenderPal."""

from __future__ import annotations

import os
import textwrap

import bpy

from . import blockout, edition, history, icons, operators, preferences, presets, scene_setup


def _wrap_prompt_lines(text: str, region_width: int) -> tuple[list[str], int]:
    """Word-wrap prompt text dynamically to fit the current N-panel width."""
    wrap_chars = max(20, int((max(180, region_width) - 48) / 7.6))
    raw = (text or "").strip()
    if not raw:
        return [], wrap_chars
    lines: list[str] = []
    for para in raw.splitlines():
        p = para.strip()
        if not p:
            continue
        lines.extend(
            textwrap.wrap(
                p,
                width=wrap_chars,
                break_long_words=True,
                break_on_hyphens=False,
            )
        )
    return lines, wrap_chars


def _draw_multiline_input(layout, data, prop_name: str, region_width: int) -> None:
    """Draw a native Blender 5.2+ multi-line word-wrapping textbox, with wrapped preview fallback for 4.2-5.1."""
    val = (getattr(data, prop_name, "") or "").strip()
    wrapped_lines, wrap_chars = _wrap_prompt_lines(val, region_width)
    if hasattr(layout, "textbox"):
        try:
            vis_lines = max(3, min(14, len(wrapped_lines) + (1 if len(wrapped_lines) >= 3 else 0)))
            layout.textbox(data, prop_name, text="", initial_visible_lines=vis_lines)
            return
        except TypeError:
            try:
                layout.textbox(data, prop_name, text="")
                return
            except Exception:
                pass
        except Exception:
            pass
    layout.prop(data, prop_name, text="")
    if wrapped_lines and (len(wrapped_lines) > 1 or len(val) > max(24, wrap_chars - 2)):
        p_box = layout.box()
        p_col = p_box.column(align=True)
        p_col.scale_y = 0.78
        for line in wrapped_lines:
            p_col.label(text=line)


class RENDERPAL_PT_main(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "RenderPal"
    bl_label = "RenderPal"

    def draw(self, context):
        layout = self.layout
        wm = context.window_manager
        rp = getattr(wm, "renderpal", None)
        if rp is None:
            layout.label(text="RenderPal state unavailable", icon="ERROR")
            return

        prefs = preferences.get_prefs(context)
        cfg = preferences.resolve_active_config(prefs)
        img_cfg = preferences.resolve_image_config(prefs)

        # 1. Header & Connection Status
        hdr = layout.row(align=True)
        kp_icon = icons.get_icon_id("kp_labs")
        if kp_icon:
            hdr.label(text=edition.display_name(), icon_value=kp_icon)
        else:
            hdr.label(text=edition.display_name(), icon="RENDER_STILL")
        sub_r = hdr.row()
        sub_r.alignment = "RIGHT"
        sub_r.label(text="By KP Labs")

        status_row = layout.split(factor=0.65, align=True)
        if not img_cfg["configured"]:
            status_row.label(text=img_cfg["status_hint"], icon="ERROR")
        elif not cfg["configured"]:
            status_row.label(text=cfg["status_hint"], icon="ERROR")
        elif rp.connection_state == "ERROR":
            status_row.label(text="Connection Error", icon="ERROR")
        else:
            short_map = {
                "GEMINI": "Gemini",
                "OPENROUTER": "OR",
                "OPENAI": "OpenAI",
                "ANTHROPIC": "Claude",
                "ANTIGRAVITY_CLI": "AGY",
                "CODEX_CLI": "Codex",
                "CLAUDE_CLI": "Claude",
            }
            p_lbl = short_map.get(cfg["provider"], cfg["provider"])
            i_lbl = short_map.get(img_cfg["provider"], img_cfg["provider"])
            if cfg["provider"] == img_cfg["provider"]:
                status_row.label(text=f"Connected ({p_lbl})", icon="CHECKMARK")
            else:
                status_row.label(text=f"{p_lbl} · Img: {i_lbl}", icon="CHECKMARK")
        status_row.operator("renderpal.open_settings", text="Settings", icon="PREFERENCES")

        # 2. Presets Row
        layout.label(text="Presets:")
        prow = layout.row(align=True)
        prow.prop(rp, "preset", text="")
        prow.operator("renderpal.save_preset", text="", icon="ADD")
        del_sub = prow.row(align=True)
        del_sub.enabled = presets.is_custom_preset(rp.preset)
        del_sub.operator("renderpal.delete_preset", text="", icon="TRASH")

        # 2b. Environment & Film Look Presets
        env_badge = presets.format_environment_badge(
            rp.env_time_of_day,
            rp.env_weather,
            rp.env_atmosphere,
            rp.env_film_look,
        )
        e_box = layout.box()
        e_hdr = e_box.row(align=True)
        e_hdr.prop(
            rp,
            "show_env_options",
            text=f"Environment & Look: {env_badge}",
            icon="TRIA_DOWN" if rp.show_env_options else "TRIA_RIGHT",
            emboss=False,
        )
        e_rst = e_hdr.row(align=True)
        e_rst.alignment = "RIGHT"
        e_rst.operator("renderpal.reset_environment", text="", icon="LOOP_BACK")
        if rp.show_env_options:
            ecol = e_box.column(align=True)
            ecol.prop(rp, "env_time_of_day")
            ecol.prop(rp, "env_weather")
            ecol.prop(rp, "env_atmosphere")
            ecol.prop(rp, "env_film_look")

        # 2c. 3D Scene Blockout (Pro)
        region_w = getattr(getattr(context, "region", None), "width", 260)
        b_box = layout.box()
        b_hdr = b_box.row(align=True)
        b_lbl = "3D Scene Blockout" if edition.is_pro() else "3D Blockout (Pro)"
        b_hdr.prop(
            rp,
            "show_blockout",
            text=b_lbl,
            icon="TRIA_DOWN" if rp.show_blockout else "TRIA_RIGHT",
            emboss=False,
        )
        if rp.show_blockout:
            b_idea_hdr = b_box.row(align=True)
            b_idea_hdr.label(text="Idea:")
            b_enh = b_idea_hdr.row(align=True)
            b_enh.alignment = "RIGHT"
            b_enh.enabled = not rp.is_busy
            b_enh.operator("renderpal.enhance_blockout_idea", text="Enhance", icon="SHADERFX")
            b_cpy = b_enh.row(align=True)
            b_cpy.enabled = bool(rp.blockout_idea.strip())
            b_cpy.operator("renderpal.copy_blockout_idea", text="", icon="COPYDOWN")
            b_clr = b_enh.row(align=True)
            b_clr.enabled = bool(rp.blockout_idea.strip()) and not rp.is_busy
            b_clr.operator("renderpal.clear_blockout_idea", text="", icon="TRASH")

            _draw_multiline_input(b_box, rp, "blockout_idea", region_w)
            b_box.prop(rp, "blockout_style")
            if rp.blockout_style == "CUSTOM":
                b_box.label(text="Custom Layout:")
                _draw_multiline_input(b_box, rp, "blockout_custom_layout", region_w)
            brow = b_box.row(align=True)
            brow.operator("renderpal.generate_blockout", text="Build 3D Blockout", icon="MESH_CUBE")
            if blockout.has_active_blockout(context):
                brow.operator("renderpal.clear_blockout", text="", icon="TRASH")

        # 2d. Reference Images (Hero Product / Character / Style) (Pro)
        r_box = layout.box()
        r_hdr = r_box.row(align=True)
        n_refs = len(rp.references)
        if edition.is_pro():
            r_lbl = f"Reference Images ({n_refs}/4)" if n_refs else "Reference Images"
        else:
            r_lbl = "Reference Images (Pro)"
        r_hdr.prop(
            rp,
            "show_references",
            text=r_lbl,
            icon="TRIA_DOWN" if rp.show_references else "TRIA_RIGHT",
            emboss=False,
        )
        if rp.show_references:
            add_row = r_box.row(align=True)
            add_row.enabled = n_refs < 4 and not rp.is_busy
            add_row.operator("renderpal.add_reference", text="Add Reference Image", icon="FILE_IMAGE")
            for idx, ref in enumerate(rp.references):
                slot = r_box.box()
                s_hdr = slot.row(align=True)
                fname = os.path.basename(ref.filepath) if ref.filepath else "(No file)"
                s_hdr.label(text=f"Img {idx + 2}: {fname}", icon="IMAGE_DATA")
                rm = s_hdr.operator("renderpal.remove_reference", text="", icon="X")
                rm.index = idx
                slot.prop(ref, "role", text="Role")
                if ref.role in ("HERO_PRODUCT", "HERO_CHARACTER"):
                    slot.prop(ref, "facing", text="Facing")
                    t_row = slot.row(align=True)
                    t_row.prop(ref, "hero_object", text="Target")
                    pick = t_row.operator("renderpal.pick_active_hero", text="", icon="EYEDROPPER")
                    pick.index = idx

        # 3. Scene Prompt Row (native multi-line word-wrapping textbox)
        p_hdr = layout.row(align=True)
        p_hdr.label(text="Prompt:")
        enh_sub = p_hdr.row(align=True)
        enh_sub.alignment = "RIGHT"
        enh_sub.enabled = not rp.is_busy
        enh_sub.operator("renderpal.enhance_prompt", text="Enhance", icon="SHADERFX")
        cpy_sub = enh_sub.row(align=True)
        cpy_sub.enabled = bool(rp.prompt.strip())
        cpy_sub.operator("renderpal.copy_prompt", text="", icon="COPYDOWN")
        clr_sub = enh_sub.row(align=True)
        clr_sub.enabled = bool(rp.prompt.strip()) and not rp.is_busy
        clr_sub.operator("renderpal.clear_prompt", text="", icon="TRASH")
        _draw_multiline_input(layout, rp, "prompt", region_w)

        # 4. Guide & Format (collapsible)
        g_box = layout.box()
        g_hdr = g_box.row(align=True)
        g_hdr.prop(
            rp,
            "show_guide_options",
            text=f"Guide: {rp.capture_source.title()} · {rp.guide_pass.title()} · {rp.image_size}",
            icon="TRIA_DOWN" if rp.show_guide_options else "TRIA_RIGHT",
            emboss=False,
        )
        if rp.show_guide_options:
            col = g_box.column(align=True)
            col.prop(rp, "capture_source")
            col.prop(rp, "guide_pass")
            col.prop(rp, "aspect_ratio")
            col.prop(rp, "image_size")
            col.prop(rp, "fidelity")
            prot_lbl = "Protect Hero Material" if edition.is_pro() else "Protect Hero Material (Pro)"
            col.prop(rp, "protect_hero_material", text=prot_lbl)
            hex_row = col.row(align=True)
            hex_row.prop(rp, "use_accent_hex", text="Hex Color")
            if rp.use_accent_hex:
                hex_row.prop(rp, "accent_color", text="")
                hex_row.label(text=presets.rgb_to_hex(rp.accent_color))

        # 5. Primary Render Button
        act_col = layout.column()
        act_col.scale_y = 1.45
        if rp.is_busy:
            elapsed_i = int(rp.last_elapsed)
            label = f"{rp.busy_label or 'Rendering...'} ({elapsed_i}s) — Cancel"
            act_col.operator("renderpal.cancel", text=label, icon="CANCEL")
        else:
            act_col.operator("renderpal.generate", text="Render with RenderPal", icon="RENDER_STILL")

        # 6. Cleanup History
        c_row = layout.row(align=True)
        c_row.label(text="Cleanup History:", icon="BRUSH_DATA")
        c_btns = layout.row(align=True)
        for mode, label in (("1H", "1h"), ("24H", "24h"), ("ALL", "All")):
            op = c_btns.operator("renderpal.cleanup_history", text=label)
            op.mode = mode

        # 7. Preview Gallery
        p_toggle = layout.row(align=True)
        p_toggle.prop(
            rp,
            "show_preview",
            text="Preview",
            icon="TRIA_DOWN" if rp.show_preview else "TRIA_RIGHT",
            emboss=False,
        )
        if rp.show_preview:
            out_dir = history.get_output_dir(prefs)
            renders = history.list_renders(out_dir)

            top_bar = layout.row(align=True)
            if renders:
                idx = max(0, min(len(renders) - 1, rp.history_index))
                nav_l = top_bar.row(align=True)
                nav_l.enabled = idx < len(renders) - 1
                op_prev = nav_l.operator("renderpal.history_nav", text="", icon="TRIA_LEFT")
                op_prev.delta = 1

                top_bar.label(text=f"{idx + 1} / {len(renders)}")

                nav_r = top_bar.row(align=True)
                nav_r.enabled = idx > 0
                op_next = nav_r.operator("renderpal.history_nav", text="", icon="TRIA_RIGHT")
                op_next.delta = -1
            else:
                idx = 0
                top_bar.label(text="No renders yet")

            top_bar.operator("renderpal.open_folder", text="Open Folder", icon="FILE_FOLDER")

            if renders:
                cur_path = renders[idx]
                icon_id = history.get_preview_icon_id(cur_path)
                thumb_box = layout.box()
                if icon_id:
                    t_row = thumb_box.row()
                    t_row.alignment = "CENTER"
                    t_row.template_icon(icon_value=icon_id, scale=8.5)
                else:
                    thumb_box.label(text="Preview unavailable", icon="IMAGE_DATA")

                layout.label(text=os.path.basename(cur_path), icon="IMAGE_DATA")

                btn_row = layout.row(align=True)
                btn_row.operator("renderpal.view_full_size", text="View Full Size", icon="FULLSCREEN_ENTER")
                cam_bg_on = operators.is_camera_bg_active(context, cur_path)
                btn_row.operator("renderpal.set_camera_bg", text="Cam BG", icon="CAMERA_DATA", depress=cam_bg_on)

                scene_row = layout.row(align=True)
                match_lbl = "Match Scene" if edition.is_pro() else "Match Scene (Pro)"
                scene_row.operator("renderpal.match_scene", text=match_lbl, icon="LIGHT_SUN")
                if scene_setup.has_active_setup(context):
                    scene_row.operator("renderpal.revert_scene", text="Revert", icon="LOOP_BACK")

                up_row = layout.row(align=True)
                up_target = rp.image_size if rp.image_size in ("2K", "4K", "8K") else "4K"
                up_lbl = f"Upscale ({up_target})" if edition.is_pro() else "Upscale (Pro)"
                up_row.operator("renderpal.refine_upscale", text=up_lbl, icon="IMAGE_RGB")
                split_lbl = "Split Hero & BG" if edition.is_pro() else "Split Hero (Pro)"
                up_row.operator("renderpal.split_hero_bg", text=split_lbl, icon="RENDERLAYERS")

                if rp.last_scene_summary:
                    s_box = layout.box()
                    s_box.label(text=rp.last_scene_summary, icon="CHECKMARK")

        # 8. Collapsible Log
        l_row = layout.row(align=True)
        l_row.prop(
            rp,
            "show_log",
            text=f"Log ({len(rp.logs)})",
            icon="TRIA_DOWN" if rp.show_log else "TRIA_RIGHT",
            emboss=False,
        )
        if rp.show_log:
            l_box = layout.box()
            if not rp.logs:
                l_box.label(text="No activity yet.")
            else:
                for item in reversed(list(rp.logs)[-10:]):
                    icon = "ERROR" if item.level == "ERROR" else ("INFO" if item.level == "INFO" else "ERROR")
                    l_box.label(text=f"[{item.timestamp}] {item.message}", icon=icon)
                l_box.operator("renderpal.clear_log", text="Clear Log", icon="TRASH")


def register() -> None:
    bpy.utils.register_class(RENDERPAL_PT_main)


def unregister() -> None:
    bpy.utils.unregister_class(RENDERPAL_PT_main)
