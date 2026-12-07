"""RenderPal — AI model-guided scene renderer for Blender 4.2 - 5.3+."""

from __future__ import annotations

import importlib

import bpy

from . import api_client, blockout, capture, edition, history, icons, operators, preferences, presets, scene_setup, state, ui, updater

_SUBMODULES = (
    edition,
    icons,
    updater,
    api_client,
    presets,
    capture,
    history,
    blockout,
    scene_setup,
    preferences,
    state,
    operators,
    ui,
)


def _reload_submodules() -> None:
    for mod in _SUBMODULES:
        importlib.reload(mod)


def _seed_initial_models():
    try:
        prefs = preferences.get_prefs()
        if prefs:
            preferences.sync_provider_model_defaults(prefs)
            if (
                len(prefs.available_image_models) == 0
                or len(prefs.available_enhancer_models) == 0
                or len(prefs.available_vision_models) == 0
            ):
                preferences.populate_model_lists(prefs)
    except Exception:
        pass
    return None


def register() -> None:
    if getattr(register, "_was_registered", False):
        _reload_submodules()
    icons.register()
    history.register()
    bpy.utils.register_class(preferences.RenderPalModelItem)
    bpy.utils.register_class(preferences.RenderPalPreferences)
    state.register()
    operators.register()
    ui.register()
    bpy.app.timers.register(_seed_initial_models, first_interval=0.05)
    register._was_registered = True  # type: ignore[attr-defined]


def unregister() -> None:
    ui.unregister()
    operators.unregister()
    state.unregister()
    bpy.utils.unregister_class(preferences.RenderPalPreferences)
    bpy.utils.unregister_class(preferences.RenderPalModelItem)
    history.unregister()
    icons.unregister()
