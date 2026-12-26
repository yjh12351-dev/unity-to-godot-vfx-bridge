"""Unity UberFXSG property normalization for the Bridge IR.

The module keeps Unity property spelling at the import boundary.  Everything
past this point uses the same named uniforms as the Godot shader library.
"""
from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Mapping


# Unity Shader Graph properties observed in UberFXSG materials.  The values on
# the right are the stable names emitted into IR and ShaderMaterial resources.
PROPERTY_ALIASES: dict[str, tuple[str, ...]] = {
    "scroll_speed": (
        "p_MainTexturePanning", "p_MainTexPanning", "_MainTexturePanning",
        "_UVScroll", "_ScrollSpeed", "_MainTexSpeed", "_MainScroll", "_PanSpeed",
    ),
    "main_uv_tile": ("p_MainTex_STScale", "p_MainTexture_STScale", "_MainTex_STScale"),
    "main_uv_offset": ("p_MainTex_STOffset", "p_MainTexture_STOffset", "_MainTex_STOffset"),
    "detail_scroll_speed": (
        "p_DetailNoisePanning", "p_DetailPanning", "_DetailNoisePanning",
        "_NoiseScroll", "_NoiseSpeed", "_DetailScroll",
    ),
    "detail_uv_tile": ("p_DetailNoise_STScale", "p_Detail_STScale", "_DetailNoise_STScale"),
    "detail_uv_offset": ("p_DetailNoise_STOffset", "p_Detail_STOffset", "_DetailNoise_STOffset"),
    "alpha_override_scroll_speed": (
        "p_AlphaOverridePanning", "p_AlphaPanning", "_AlphaOverridePanning",
        "_MaskScroll", "_MaskSpeed",
    ),
    "alpha_override_uv_tile": ("p_AlphaOverride_STScale", "p_Alpha_STScale", "_AlphaOverride_STScale"),
    "alpha_override_uv_offset": ("p_AlphaOverride_STOffset", "p_Alpha_STOffset", "_AlphaOverride_STOffset"),
    "dissolve_fade_range": ("p_Disolve_Fade_Range", "p_Dissolve_Fade_Range", "_DissolveFadeRange"),
    "dissolve_amount": (
        "p_DisolveAmount", "p_DissolveAmount", "_Dissolve", "_DissolveAmount",
        "_DissolveProgress",
    ),
    "dissolve_softness": (
        "p_DisolveSoftness", "p_DissolveSoftness", "_DissolveSoftness",
        "_EdgeWidth", "_DissolveEdgeWidth",
    ),
    "dissolve_channel": ("p_DetailDisolveChannel", "p_DetailDissolveChannel", "_DissolveChannel"),
    "alpha_override_channel": ("p_AlphaOverrideChannel", "_AlphaOverrideChannel"),
    "distortion_strength": (
        "p_DistortionIntensity", "_DistortionIntensity",
        "_DistortionStrength", "_Distortion", "_DistortStrength", "_FlowStrength",
    ),
    "distortion_chromatic": ("p_DistortionChromatic", "_DistortionChromatic"),
    "billboard_radial_feather": ("p_BillboardRadialFeather", "_BillboardRadialFeather"),
    "straight_white_alpha": ("p_StraightWhiteAlpha", "p_UseLumaAlpha", "_StraightWhiteAlpha", "_UseLumaAlpha"),
    "fresnel_power": ("_FresnelPower", "_Fresnel", "_RimPower", "_EdgePower", "_FresnelExponent"),
    "fresnel_intensity": ("_FresnelIntensity", "_RimIntensity", "_RimStrength", "_FresnelScale"),
    "fresnel_invert": ("_FresnelInvert", "_InvertFresnel"),
    "intensity": (
        "_Emission", "_EmissionPower", "_EmissionGain", "_EmissionIntensity",
        "_Intensity", "_Brightness", "_Glow", "_GlowIntensity",
    ),
}

VECTOR2_UNIFORMS = {
    "scroll_speed",
    "main_uv_tile",
    "main_uv_offset",
    "detail_scroll_speed",
    "detail_uv_tile",
    "detail_uv_offset",
    "alpha_override_scroll_speed",
    "alpha_override_uv_tile",
    "alpha_override_uv_offset",
    "dissolve_fade_range",
}

TEXTURE_ALIASES: dict[str, tuple[str, ...]] = {
    "texture": (
        "_MainTex", "_BaseMap", "_BaseColorMap", "_BaseTex",
        "_MainTexture", "_Texture", "_Albedo", "_Diffuse",
    ),
    "detail_noise": (
        "_DetailNoise", "_Noise", "_NoiseTex", "_DissolveNoise",
        "_DissolveTex", "_TextureNoise", "_SecondTex", "_NoiseTexture", "_DissolveMap",
    ),
    "alpha_override": (
        "_AlphaOverride", "_Mask", "_MaskTex", "_AlphaTexture",
        "_OpacityMap", "_CutoutTex", "_MaskTexture", "_AlphaMap",
    ),
    "flow": (
        "_Flow", "_FlowMap", "_DistortionTexture", "_DistortionTex",
        "_DistortTex", "_BumpMap", "_NormalMap", "_NormalTex", "_DistortionMap",
    ),
}

DEFAULT_UNIFORMS: dict[str, Any] = {
    "scroll_speed": (0.0, 0.0),
    "main_uv_tile": (1.0, 1.0),
    "main_uv_offset": (0.0, 0.0),
    "detail_scroll_speed": (0.0, 0.0),
    "detail_uv_tile": (1.0, 1.0),
    "detail_uv_offset": (0.0, 0.0),
    "alpha_override_scroll_speed": (0.0, 0.0),
    "alpha_override_uv_tile": (1.0, 1.0),
    "alpha_override_uv_offset": (0.0, 0.0),
    "dissolve_fade_range": (0.0, 1.0),
    "dissolve_amount": 0.0,
    "dissolve_softness": 0.08,
    "dissolve_channel": 0.0,
    "alpha_override_channel": 3.0,
    "distortion_strength": 0.0,
    "distortion_chromatic": 0.22,
    "billboard_radial_feather": 0.0,
    "straight_white_alpha": 0.0,
    "fresnel_power": 0.0,
    "fresnel_intensity": 1.0,
    "fresnel_invert": 0.0,
    "intensity": 1.0,
}


def is_uberfxsg(material: Mapping[str, Any]) -> bool:
    pattern = str(material.get("pattern") or "").casefold()
    shader_name = str(material.get("shader_name") or material.get("shader") or "").casefold()
    return pattern in {"uberfxsg", "uber_fx_sg"} or "uberfxsg" in shader_name


def _finite_number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _vec2(value: Any, default: tuple[float, float]) -> tuple[float, float]:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return _finite_number(value[0], default[0]), _finite_number(value[1], default[1])
    if isinstance(value, Mapping):
        if "x" in value or "y" in value:
            return _finite_number(value.get("x"), default[0]), _finite_number(value.get("y"), default[1])
        if "r" in value or "g" in value:
            return _finite_number(value.get("r"), default[0]), _finite_number(value.get("g"), default[1])
    if value is not None:
        scalar = _finite_number(value, default[0])
        return scalar, scalar
    return default


def map_uberfx_properties(source: Mapping[str, Any] | None) -> dict[str, Any]:
    """Map Unity ``p_*`` fields to the stable Bridge uniform names.

    ``source`` may be a normalized material record, a Unity saved-property
    table, or a small test sidecar.  Unknown fields are intentionally ignored
    so a new Shader Graph property cannot silently become a shader input.
    """
    raw = dict(source or {})
    mapped: dict[str, Any] = {}
    for target, aliases in PROPERTY_ALIASES.items():
        value = next((raw[name] for name in aliases if name in raw), None)
        if value is None:
            continue
        if target in VECTOR2_UNIFORMS:
            mapped[target] = _vec2(value, DEFAULT_UNIFORMS[target])
        elif target in ("straight_white_alpha", "fresnel_invert"):
            mapped[target] = 1.0 if _finite_number(value) > 0.5 else 0.0
        else:
            mapped[target] = _finite_number(value, DEFAULT_UNIFORMS[target])
    # Common Unity vec4 speed packing: xy = main UV scroll, zw = noise UV scroll.
    packed_speed = raw.get("_SpeedMainTexUVNoiseZW")
    if isinstance(packed_speed, Mapping):
        if "scroll_speed" not in mapped and ("r" in packed_speed or "x" in packed_speed):
            mapped["scroll_speed"] = _vec2(packed_speed, (0.0, 0.0))
        if "detail_scroll_speed" not in mapped:
            if "z" in packed_speed or "w" in packed_speed:
                mapped["detail_scroll_speed"] = (
                    _finite_number(packed_speed.get("z"), 0.0),
                    _finite_number(packed_speed.get("w"), 0.0),
                )
            elif "b" in packed_speed or "a" in packed_speed:
                mapped["detail_scroll_speed"] = (
                    _finite_number(packed_speed.get("b"), 0.0),
                    _finite_number(packed_speed.get("a"), 0.0),
                )
    elif isinstance(packed_speed, (list, tuple)) and len(packed_speed) >= 4:
        if "scroll_speed" not in mapped:
            mapped["scroll_speed"] = (_finite_number(packed_speed[0]), _finite_number(packed_speed[1]))
        if "detail_scroll_speed" not in mapped:
            mapped["detail_scroll_speed"] = (_finite_number(packed_speed[2]), _finite_number(packed_speed[3]))
    return mapped


def normalize_uberfx_material(
    material: Mapping[str, Any],
    *,
    source_properties: Mapping[str, Any] | None = None,
    custom_data_dissolve: bool = False,
) -> dict[str, Any]:
    """Return an IR-safe material with human-readable UberFX uniforms."""
    result = deepcopy(dict(material))
    result["pattern"] = "uberfxsg"
    result["shader_name"] = "UberFXSG"
    params: dict[str, Any] = {}
    current = result.get("parameters")
    if isinstance(current, Mapping):
        params.update(current)
    params.update(map_uberfx_properties(source_properties))
    for name, default in DEFAULT_UNIFORMS.items():
        if name not in params:
            params[name] = default
    if custom_data_dissolve:
        params["dissolve_dynamic"] = 1.0
        params["custom_data_dissolve"] = 1.0
    else:
        params.setdefault("dissolve_dynamic", 0.0)
        params.setdefault("custom_data_dissolve", 0.0)
    # Unity Uber shaders often store max dissolve 1.0 for lifetime/custom-data ramp;
    # clamp initial static dissolve to 0.0 so the particle dissolves over life rather than vanishing at t=0.
    if _finite_number(params.get("dissolve_dynamic")) > 0.5 and _finite_number(params.get("dissolve_amount")) >= 0.99:
        params["dissolve_amount"] = 0.0
    if result.get("alpha_override"):
        params.setdefault("alpha_override_enabled", 1.0)
    else:
        params.setdefault("alpha_override_enabled", 0.0)
    if result.get("detail_noise"):
        params.setdefault("detail_noise_enabled", 1.0)
    else:
        params.setdefault("detail_noise_enabled", 0.0)
    params["distortion_enabled"] = 1.0 if params["distortion_strength"] > 1e-4 and result.get("flow") else 0.0
    # Keep IR parameters JSON-schema compliant (lists rather than Python tuples).
    for key, value in list(params.items()):
        if isinstance(value, tuple):
            params[key] = list(value)
    result["parameters"] = params
    result["straight_white_alpha"] = bool(params["straight_white_alpha"] > 0.5)
    return result


def texture_slot_from_name(name: str) -> str | None:
    folded = str(name).casefold()
    for slot, aliases in TEXTURE_ALIASES.items():
        if any(folded == alias.casefold() for alias in aliases):
            return slot
    return None


def texture_slots_from_saved_properties(texture_envs: Mapping[str, Any]) -> dict[str, Any]:
    """Translate Unity texture environment keys to Bridge slot names by canonical alias priority."""
    by_folded: dict[str, Mapping[str, Any]] = {}
    for name, env in texture_envs.items():
        if isinstance(env, Mapping) and env.get("m_Texture"):
            by_folded.setdefault(str(name).casefold(), env)
    slots: dict[str, Any] = {}
    for slot, aliases in TEXTURE_ALIASES.items():
        for alias in aliases:
            env = by_folded.get(alias.casefold())
            if env is not None:
                slots[slot] = env
                break
    return slots


def has_active_distortion(material: Mapping[str, Any]) -> bool:
    params = material.get("parameters") if isinstance(material.get("parameters"), Mapping) else {}
    return _finite_number(params.get("distortion_strength")) > 1e-4 and bool(material.get("flow"))


def authoritative_opacity(layer: Mapping[str, Any]) -> Any:
    """Return the Bridge opacity curve. Material fields never override it."""
    appearance = layer.get("appearance")
    if not isinstance(appearance, Mapping):
        raise ValueError("Layer has no appearance block")
    if "opacity" not in appearance:
        raise ValueError("Layer has no authoritative appearance.opacity curve")
    return appearance["opacity"]


__all__ = [
    "DEFAULT_UNIFORMS",
    "PROPERTY_ALIASES",
    "TEXTURE_ALIASES",
    "authoritative_opacity",
    "has_active_distortion",
    "is_uberfxsg",
    "map_uberfx_properties",
    "normalize_uberfx_material",
    "texture_slots_from_saved_properties",
]
