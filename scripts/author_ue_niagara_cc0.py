"""Author deterministic CC0 UE5 Niagara synthetic VFX-IR v1.1 test cases.

All PNG textures and OBJ geometry are procedurally generated from math primitives
with zero external or commercial assets.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from math import atan2, cos, exp, pi, sin, sqrt
from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.godot4.native_emitter import emit_native
from core.adapter_base import save_json
from core.transforms import (
    ue_cm_to_ir_m,
    ue_dir_to_ir,
    ue_mesh_triangle_winding,
    ue_quat_to_ir,
    ue_uv_to_ir,
)
from core.validation import validate


UE_CASES = ("ShockRefract_UE_CC0", "SparkBounce_UE_CC0", "FullSpectrum_UE_CC0")
SEED = 7301


def _png(width: int, height: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    """Encode an RGBA image into strict IHDR + IDAT + IEND PNG bytes."""
    if len(pixels) != width * height:
        raise ValueError("pixel count does not match image size")
    rows = []
    for y in range(height):
        row = bytearray([0])
        row.extend(bytes(channel for pixel in pixels[y * width:(y + 1) * width] for channel in pixel))
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    raw = b"".join(rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _clamp_byte(value: float) -> int:
    return max(0, min(255, int(round(value * 255.0))))


def _arc_slash_png() -> bytes:
    width = height = 64
    pixels = []
    for y in range(height):
        v = (y + 0.5) / height
        for x in range(width):
            u = (x + 0.5) / width
            band = exp(-((v - 0.5) / 0.22) ** 2)
            taper = sin(pi * u) ** 1.4
            core = exp(-((v - 0.46) / 0.09) ** 2) * taper
            alpha = min(1.0, band * taper)
            r = min(1.0, 0.35 + 0.65 * core)
            g = min(1.0, 0.72 + 0.28 * core)
            b = 1.0
            pixels.append((_clamp_byte(r), _clamp_byte(g), _clamp_byte(b), _clamp_byte(alpha)))
    return _png(width, height, pixels)


def _refract_ring_png() -> bytes:
    width = height = 64
    pixels = []
    for y in range(height):
        ny = (y + 0.5) / height * 2.0 - 1.0
        for x in range(width):
            nx = (x + 0.5) / width * 2.0 - 1.0
            radius = sqrt(nx * nx + ny * ny)
            ring = exp(-((radius - 0.58) / 0.16) ** 2)
            edge_fade = max(0.0, 1.0 - max(0.0, (radius - 0.75) / 0.25))
            alpha = min(1.0, ring * edge_fade)
            pixels.append((220, 240, 255, _clamp_byte(alpha)))
    return _png(width, height, pixels)


def _flow_noise_png() -> bytes:
    width = height = 64
    pixels = []
    for y in range(height):
        v = (y + 0.5) / height
        for x in range(width):
            u = (x + 0.5) / width
            ang = 2.0 * pi * (u + v)
            fx = 0.5 + 0.35 * sin(2.0 * pi * u + 0.5 * cos(ang))
            fy = 0.5 + 0.35 * cos(2.0 * pi * v - 0.5 * sin(ang))
            pixels.append((_clamp_byte(fx), _clamp_byte(fy), 128, 255))
    return _png(width, height, pixels)


def _glow_core_png() -> bytes:
    width = height = 64
    pixels = []
    for y in range(height):
        ny = (y + 0.5) / height * 2.0 - 1.0
        for x in range(width):
            nx = (x + 0.5) / width * 2.0 - 1.0
            radius = sqrt(nx * nx + ny * ny)
            glow = exp(-(radius / 0.38) ** 2) * max(0.0, 1.0 - radius)
            pixels.append((255, 225, 165, _clamp_byte(min(1.0, glow))))
    return _png(width, height, pixels)


def _spark_dot_png() -> bytes:
    width = height = 32
    pixels = []
    for y in range(height):
        ny = (y + 0.5) / height * 2.0 - 1.0
        for x in range(width):
            nx = (x + 0.5) / width * 2.0 - 1.0
            radius = sqrt(nx * nx + ny * ny)
            alpha = max(0.0, 1.0 - radius) ** 2
            angle = atan2(ny, nx)
            tint = 0.88 + 0.12 * cos(angle * 2.0)
            pixels.append((255, _clamp_byte(0.82 * tint), _clamp_byte(0.35 * tint), _clamp_byte(alpha)))
    return _png(width, height, pixels)


def _ground_crack_rgb_png() -> bytes:
    """Procedural 3-channel packed ground crack PNG: R=fine cracks, G=deep trench glow, B=dark cavity."""
    width = height = 64
    pixels = []
    for y in range(height):
        ny = (y + 0.5) / height * 2.0 - 1.0
        for x in range(width):
            nx = (x + 0.5) / width * 2.0 - 1.0
            radius = sqrt(nx * nx + ny * ny)
            angle = atan2(ny, nx)
            radial_fade = max(0.0, 1.0 - radius)
            spokes = abs(sin(angle * 5.0 + 0.6 * sin(radius * 9.0)))
            fine_crack = exp(-((spokes / 0.14) ** 2)) * radial_fade
            trench_glow = exp(-((spokes / 0.08) ** 2)) * max(0.0, 1.0 - radius * 1.15)
            cavity = exp(-((spokes / 0.24) ** 2)) * radial_fade
            alpha = min(1.0, max(fine_crack, cavity, trench_glow) * (1.0 - max(0.0, (radius - 0.82) / 0.18)))
            pixels.append((_clamp_byte(fine_crack), _clamp_byte(trench_glow), _clamp_byte(cavity), _clamp_byte(alpha)))
    return _png(width, height, pixels)


def _blade_arc_obj() -> bytes:
    """Build a crescent ribbon mesh authored in UE5 cm Z-up and converted via BASIS_UE5."""
    segments = 16
    inner_cm = 65.0
    outer_cm = 115.0
    span_rad = pi * 0.85
    start_rad = -span_rad * 0.5

    verts_ir = []
    uvs_ir = []
    normals_ir = []
    ue_tris = []

    for i in range(segments + 1):
        u = i / segments
        theta = start_rad + span_rad * u
        c, s = cos(theta), sin(theta)
        z_lift = 12.0 * sin(pi * u)
        p_in_ue = [c * inner_cm, s * inner_cm, z_lift]
        p_out_ue = [c * outer_cm, s * outer_cm, z_lift + 4.0]
        n_ue = [0.0, 0.0, 1.0]

        verts_ir.append(ue_cm_to_ir_m(p_in_ue))
        verts_ir.append(ue_cm_to_ir_m(p_out_ue))
        uvs_ir.append(ue_uv_to_ir(u, 0.0))
        uvs_ir.append(ue_uv_to_ir(u, 1.0))
        n_ir = ue_dir_to_ir(n_ue)
        normals_ir.append(n_ir)
        normals_ir.append(n_ir)

        if i < segments:
            b = i * 2
            ue_tris.append((b, b + 1, b + 3))
            ue_tris.append((b, b + 3, b + 2))

    ir_tris = ue_mesh_triangle_winding(ue_tris)
    lines = []
    for vx, vy, vz in verts_ir:
        lines.append(f"v {vx:.6f} {vy:.6f} {vz:.6f}")
    for tu, tv in uvs_ir:
        lines.append(f"vt {tu:.6f} {tv:.6f}")
    for nx, ny, nz in normals_ir:
        lines.append(f"vn {nx:.6f} {ny:.6f} {nz:.6f}")
    for a, b, c in ir_tris:
        ia, ib, ic = a + 1, b + 1, c + 1
        lines.append(f"f {ia}/{ia}/{ia} {ib}/{ib}/{ib} {ic}/{ic}/{ic}")
    return ("\n".join(lines) + "\n").encode("ascii")


def _stage_asset(target: Path, payload: bytes, ext: str, kind: str, encoding: str) -> dict:
    digest = sha256(payload).hexdigest()
    uri = f"assets/{digest}.{ext}"
    dest = target / uri
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)
    return {
        "id": f"asset_{digest}",
        "kind": kind,
        "uri": uri,
        "sha256": digest,
        "encoding": encoding,
    }


def _camera() -> dict:
    return {
        "position_m": [0.0, 1.2, 4.2],
        "target_m": [0.0, 0.8, 0.0],
        "up": [0.0, 1.0, 0.0],
        "ortho_height_m": 3.5,
        "pixels": 512,
    }


def build_shock_refract_ir(target: Path) -> dict:
    """Build ShockRefract_UE_CC0: BASIS_UE5 blade arc + refraction ring + additive glow core."""
    arc_tex = _stage_asset(target, _arc_slash_png(), "png", "texture", "srgb")
    ring_tex = _stage_asset(target, _refract_ring_png(), "png", "texture", "srgb")
    flow_tex = _stage_asset(target, _flow_noise_png(), "png", "texture", "data")
    glow_tex = _stage_asset(target, _glow_core_png(), "png", "texture", "srgb")
    arc_mesh = _stage_asset(target, _blade_arc_obj(), "obj", "mesh", "data")

    # Author UE5 transforms in cm / UE quaternion space and convert via core.transforms.
    arc_origin = [round(float(v), 6) for v in ue_cm_to_ir_m([0.0, 0.0, 95.0])]
    arc_quat = [round(float(v), 6) for v in ue_quat_to_ir([0.0, 0.0, 0.0, 1.0])]
    ring_origin = [round(float(v), 6) for v in ue_cm_to_ir_m([0.0, 0.0, 95.0])]

    return {
        "version": 1,
        "id": "ShockRefract_UE_CC0",
        "space": "RH_Y_UP_METRES_LINEAR",
        "seed": SEED,
        "window_s": 1.6,
        "camera": _camera(),
        "resources": [arc_tex, ring_tex, flow_tex, glow_tex, arc_mesh],
        "source": {
            "profile": "ue5_niagara",
            "source_engine_version": "5.4-cc0-synthetic",
            "prefab_sha256": sha256(b"ShockRefract_UE_CC0:v1.1").hexdigest(),
            "mapped_modules": {
                "BladeArc": ["NiagaraMeshRenderer", "InitializeParticle", "ScaleColor"],
                "RefractRing": ["NiagaraSpriteRenderer", "ScreenSpaceRefraction", "ScaleSpriteSize"],
                "GlowCore": ["NiagaraSpriteRenderer", "AdditiveGlow", "ScaleColor"],
            },
            "approximations": [],
        },
        "runtime_contracts": [],
        "layers": [
            {
                "id": "BladeArc",
                "origin_m": arc_origin,
                "rotation_xyzw": arc_quat,
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "motion": {"angular_rad_s": [0.0, 4.2, 0.0]},
                "shape": {
                    "kind": "point",
                    "radius_m": 0.0,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": False,
                    "arc_deg": 360.0,
                    "angle_deg": 0.0,
                },
                "emission": {
                    "start_s": 0.0,
                    "span_s": 0.0,
                    "count": 1,
                    "lifetime_s": 0.45,
                    "speed_mps": 0.0,
                    "duration_s": 0.6,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [1.4, 2.2, 3.6],
                    "opacity": [[0.0, 0.0], [0.15, 1.0], [1.0, 0.0]],
                    "size": [[0.0, 0.85], [0.4, 1.15], [1.0, 1.0]],
                    "size_m": [1.0, 1.0],
                    "material": {
                        "blend": "add",
                        "pattern": "arc_slash",
                        "texture": arc_tex["id"],
                        "uv_scroll": [1.5, 0.0],
                    },
                },
                "renderer": {
                    "kind": "mesh",
                    "mesh": arc_mesh["id"],
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 0,
                    "sort_bias_m": 0.0,
                    "depth_write": False,
                },
                "sub_emitters": [],
            },
            {
                "id": "RefractRing",
                "origin_m": ring_origin,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "shape": {
                    "kind": "point",
                    "radius_m": 0.0,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": False,
                    "arc_deg": 360.0,
                    "angle_deg": 0.0,
                },
                "emission": {
                    "start_s": 0.02,
                    "span_s": 0.0,
                    "count": 1,
                    "lifetime_s": 0.55,
                    "speed_mps": 0.0,
                    "duration_s": 0.7,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [0.85, 0.95, 1.15],
                    "opacity": [[0.0, 0.0], [0.2, 0.9], [1.0, 0.0]],
                    "size": [[0.0, 0.35], [0.5, 1.2], [1.0, 1.8]],
                    "size_m": [1.8, 1.8],
                    "material": {
                        "blend": "alpha",
                        "pattern": "refract_ring",
                        "texture": ring_tex["id"],
                        "flow": flow_tex["id"],
                        "parameters": {"distortion_strength": 0.03, "billboard_radial_feather": 0.25},
                        "refraction": {
                            "mode": "radial",
                            "strength": 0.06,
                            "chromatic_aberration": 0.4,
                            "rim_energy": 0.35,
                            "depth_reject": True,
                        },
                    },
                },
                "renderer": {
                    "kind": "billboard",
                    "alignment": "view",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 2,
                    "sort_bias_m": 0.0,
                    "depth_write": False,
                },
                "sub_emitters": [],
            },
            {
                "id": "GlowCore",
                "origin_m": ring_origin,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "shape": {
                    "kind": "point",
                    "radius_m": 0.0,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": False,
                    "arc_deg": 360.0,
                    "angle_deg": 0.0,
                },
                "emission": {
                    "start_s": 0.0,
                    "span_s": 0.0,
                    "count": 1,
                    "lifetime_s": 0.4,
                    "speed_mps": 0.0,
                    "duration_s": 0.5,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [3.0, 2.2, 1.2],
                    "opacity": [[0.0, 1.0], [0.4, 0.85], [1.0, 0.0]],
                    "size": [[0.0, 0.6], [0.3, 1.0], [1.0, 0.2]],
                    "size_m": [1.1, 1.1],
                    "material": {
                        "blend": "add",
                        "pattern": "glow_core",
                        "texture": glow_tex["id"],
                    },
                },
                "renderer": {
                    "kind": "billboard",
                    "alignment": "view",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 1,
                    "sort_bias_m": 0.05,
                    "depth_write": False,
                },
                "sub_emitters": [],
            },
        ],
    }


def build_spark_bounce_ir(target: Path) -> dict:
    """Build SparkBounce_UE_CC0: rigid collision + preview_only collider contract + companion_events."""
    spark_tex = _stage_asset(target, _spark_dot_png(), "png", "texture", "srgb")
    origin_ir = [round(float(v), 6) for v in ue_cm_to_ir_m([0.0, 0.0, 80.0])]
    vel_ir = [round(float(v), 6) for v in ue_cm_to_ir_m([120.0, 0.0, 240.0])]

    return {
        "version": 1,
        "id": "SparkBounce_UE_CC0",
        "space": "RH_Y_UP_METRES_LINEAR",
        "seed": SEED + 1,
        "window_s": 2.0,
        "camera": _camera(),
        "resources": [spark_tex],
        "source": {
            "profile": "ue5_niagara",
            "source_engine_version": "5.4-cc0-synthetic",
            "prefab_sha256": sha256(b"SparkBounce_UE_CC0:v1.1").hexdigest(),
            "mapped_modules": {
                "BounceSparks": ["NiagaraSpriteRenderer", "GravityForce", "Collision", "ScaleColor"],
            },
            "approximations": [],
        },
        "runtime_contracts": [
            {
                "id": "host_floor_collider",
                "layer": "BounceSparks",
                "kind": "collider",
                "status": "unverified",
                "on_missing": "preview_only",
                "detail": "Optional host GPUParticlesCollision3D floor required for physical bounce response.",
            }
        ],
        "companion_events": [
            {
                "id": "impact_chroma_pulse",
                "kind": "camera_chromatic_impulse",
                "time_s": 0.1,
                "duration_s": 0.35,
                "envelope": [[0.0, 0.0], [0.25, 1.0], [1.0, 0.0]],
                "params": {
                    "strength": 0.35,
                    "falloff": "smooth",
                    "channels": [1.0, 0.45, 0.15],
                    "affects_ui": False,
                },
            }
        ],
        "layers": [
            {
                "id": "BounceSparks",
                "origin_m": origin_ir,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "motion": {
                    "linear_mps": vel_ir,
                    "velocity_space": "world",
                    "gravity_modifier": 1.0,
                    "drag": 0.15,
                },
                "collision": {
                    "mode": "rigid",
                    "bounce": 0.55,
                    "friction": 0.25,
                    "use_scale": True,
                    "base_size_m": 0.05,
                    "spawn_clearance_m": 0.06,
                },
                "shape": {
                    "kind": "cone",
                    "radius_m": 0.15,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": True,
                    "arc_deg": 360.0,
                    "angle_deg": 32.0,
                },
                "emission": {
                    "start_s": 0.0,
                    "span_s": 0.15,
                    "count": 32,
                    "lifetime_s": 1.4,
                    "lifetime_min_s": 0.9,
                    "speed_mps": 3.5,
                    "speed_min_mps": 2.0,
                    "duration_s": 0.5,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [3.4, 2.1, 0.7],
                    "opacity": [[0.0, 1.0], [0.75, 0.9], [1.0, 0.0]],
                    "size": [[0.0, 1.0], [0.6, 0.8], [1.0, 0.1]],
                    "size_m": [0.09, 0.22],
                    "material": {
                        "blend": "add",
                        "pattern": "spark_dot",
                        "texture": spark_tex["id"],
                    },
                },
                "renderer": {
                    "kind": "stretched",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 0,
                    "sort_bias_m": 0.0,
                    "depth_write": False,
                    "length_scale": 1.2,
                    "velocity_scale_s": 0.06,
                },
                "sub_emitters": [],
            }
        ],
    }


def build_full_spectrum_ir(target: Path) -> dict:
    """Build FullSpectrum_UE_CC0: parallax ground crack + refraction + ribbon/tube trails + collision + cues."""
    crack_tex = _stage_asset(target, _ground_crack_rgb_png(), "png", "texture", "srgb")
    ring_tex = _stage_asset(target, _refract_ring_png(), "png", "texture", "srgb")
    flow_tex = _stage_asset(target, _flow_noise_png(), "png", "texture", "data")
    glow_tex = _stage_asset(target, _glow_core_png(), "png", "texture", "srgb")
    spark_tex = _stage_asset(target, _spark_dot_png(), "png", "texture", "srgb")
    arc_tex = _stage_asset(target, _arc_slash_png(), "png", "texture", "srgb")

    ground_origin = [round(float(v), 6) for v in ue_cm_to_ir_m([0.0, 0.0, 0.0])]
    burst_origin = [round(float(v), 6) for v in ue_cm_to_ir_m([0.0, 0.0, 80.0])]
    vel_ir = [round(float(v), 6) for v in ue_cm_to_ir_m([90.0, 0.0, 220.0])]

    return {
        "version": 1,
        "id": "FullSpectrum_UE_CC0",
        "space": "RH_Y_UP_METRES_LINEAR",
        "seed": SEED + 2,
        "window_s": 2.0,
        "camera": _camera(),
        "resources": [crack_tex, ring_tex, flow_tex, glow_tex, spark_tex, arc_tex],
        "source": {
            "profile": "ue5_niagara",
            "source_engine_version": "5.4-cc0-synthetic",
            "prefab_sha256": sha256(b"FullSpectrum_UE_CC0:v1.1").hexdigest(),
            "mapped_modules": {
                "GroundCrack": ["NiagaraSpriteRenderer", "ParallaxGroundDecal", "ScaleColor"],
                "RefractRing": ["NiagaraSpriteRenderer", "ScreenSpaceRefraction"],
                "ArcRibbon": ["NiagaraRibbonRenderer", "OrbitVelocity", "ScaleColor"],
                "TubeSparkTrail": ["NiagaraRibbonRenderer", "TubeTrail", "GravityForce"],
                "BounceSparks": ["NiagaraSpriteRenderer", "GravityForce", "Collision"],
                "GlowCore": ["NiagaraSpriteRenderer", "AdditiveGlow"],
            },
            "approximations": [],
        },
        "runtime_contracts": [
            {
                "id": "host_arena_floor",
                "layer": "BounceSparks",
                "kind": "collider",
                "status": "unverified",
                "on_missing": "preview_only",
                "detail": "Optional host GPUParticlesCollision3D floor for rigid spark rebound.",
            }
        ],
        "companion_events": [
            {
                "id": "impact_chroma_pulse",
                "kind": "camera_chromatic_impulse",
                "time_s": 0.1,
                "duration_s": 0.35,
                "envelope": [[0.0, 0.0], [0.25, 1.0], [1.0, 0.0]],
                "params": {"strength": 0.4, "falloff": "smooth"},
            },
            {
                "id": "impact_shake",
                "kind": "camera_shake",
                "time_s": 0.05,
                "duration_s": 0.25,
                "envelope": [[0.0, 1.0], [1.0, 0.0]],
                "params": {"amplitude_m": 0.15, "radius_m": 10.0},
            },
        ],
        "layers": [
            {
                "id": "GroundCrack",
                "origin_m": ground_origin,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "shape": {
                    "kind": "point",
                    "radius_m": 0.0,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": False,
                    "arc_deg": 360.0,
                    "angle_deg": 0.0,
                },
                "emission": {
                    "start_s": 0.0,
                    "span_s": 0.0,
                    "count": 1,
                    "lifetime_s": 1.6,
                    "speed_mps": 0.0,
                    "duration_s": 1.6,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [2.8, 1.1, 0.3],
                    "opacity": [[0.0, 0.0], [0.08, 1.0], [0.8, 0.9], [1.0, 0.0]],
                    "size": [[0.0, 0.9], [0.15, 1.0], [1.0, 1.0]],
                    "size_m": [2.6, 2.6],
                    "material": {
                        "blend": "alpha",
                        "pattern": "ground_crack",
                        "texture": crack_tex["id"],
                        "parallax_decal": {
                            "parallax_depth": 0.08,
                            "view_push_m": 0.018,
                            "soft_depth_range_m": 0.04,
                            "trench_glow_intensity": 2.5,
                            "cavity_darken": 0.65,
                            "channel_packed_rgb": True,
                        },
                    },
                },
                "renderer": {
                    "kind": "billboard",
                    "alignment": "horizontal",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 3,
                    "sort_bias_m": 0.0,
                    "depth_write": False,
                },
                "sub_emitters": [],
            },
            {
                "id": "RefractRing",
                "origin_m": burst_origin,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "shape": {
                    "kind": "point",
                    "radius_m": 0.0,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": False,
                    "arc_deg": 360.0,
                    "angle_deg": 0.0,
                },
                "emission": {
                    "start_s": 0.02,
                    "span_s": 0.0,
                    "count": 1,
                    "lifetime_s": 0.55,
                    "speed_mps": 0.0,
                    "duration_s": 0.6,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [0.85, 0.95, 1.15],
                    "opacity": [[0.0, 0.0], [0.2, 0.9], [1.0, 0.0]],
                    "size": [[0.0, 0.4], [1.0, 1.8]],
                    "size_m": [1.8, 1.8],
                    "material": {
                        "blend": "alpha",
                        "pattern": "refract_ring",
                        "texture": ring_tex["id"],
                        "flow": flow_tex["id"],
                        "refraction": {
                            "mode": "radial",
                            "strength": 0.06,
                            "chromatic_aberration": 0.4,
                            "rim_energy": 0.3,
                            "depth_reject": True,
                        },
                    },
                },
                "renderer": {
                    "kind": "billboard",
                    "alignment": "view",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 2,
                    "sort_bias_m": 0.0,
                    "depth_write": False,
                },
                "sub_emitters": [],
            },
            {
                "id": "ArcRibbon",
                "origin_m": burst_origin,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "motion": {"orbital_rad_s": [0.0, 5.0, 0.0], "velocity_space": "local"},
                "shape": {
                    "kind": "circle",
                    "radius_m": 0.75,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": False,
                    "arc_deg": 360.0,
                    "angle_deg": 0.0,
                },
                "emission": {
                    "start_s": 0.0,
                    "span_s": 0.1,
                    "count": 8,
                    "lifetime_s": 0.9,
                    "speed_mps": 1.2,
                    "duration_s": 0.5,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [1.2, 2.4, 3.8],
                    "opacity": [[0.0, 0.0], [0.2, 1.0], [1.0, 0.0]],
                    "size": [[0.0, 1.0], [1.0, 0.2]],
                    "size_m": [0.24, 0.24],
                    "material": {
                        "blend": "add",
                        "pattern": "arc_ribbon",
                        "texture": arc_tex["id"],
                    },
                },
                "renderer": {
                    "kind": "ribbon",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 0,
                    "sort_bias_m": 0.0,
                    "depth_write": False,
                    "trail": {
                        "lifetime_s": 0.35,
                        "sections": 10,
                        "section_length_m": 0.18,
                        "width_m": 0.24,
                        "shape": "ribbon",
                    },
                },
                "sub_emitters": [],
            },
            {
                "id": "TubeSparkTrail",
                "origin_m": burst_origin,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "motion": {"gravity_modifier": 0.6},
                "shape": {
                    "kind": "sphere",
                    "radius_m": 0.2,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": False,
                    "arc_deg": 360.0,
                    "angle_deg": 0.0,
                },
                "emission": {
                    "start_s": 0.0,
                    "span_s": 0.05,
                    "count": 6,
                    "lifetime_s": 0.8,
                    "speed_mps": 2.6,
                    "duration_s": 0.4,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [3.0, 1.8, 0.6],
                    "opacity": [[0.0, 1.0], [1.0, 0.0]],
                    "size": [[0.0, 1.0], [1.0, 0.15]],
                    "size_m": [0.12, 0.12],
                    "material": {
                        "blend": "add",
                        "pattern": "tube_trail",
                        "texture": spark_tex["id"],
                    },
                },
                "renderer": {
                    "kind": "ribbon",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 0,
                    "sort_bias_m": 0.0,
                    "depth_write": False,
                    "trail": {
                        "lifetime_s": 0.25,
                        "sections": 6,
                        "section_length_m": 0.15,
                        "width_m": 0.12,
                        "shape": "tube",
                    },
                },
                "sub_emitters": [],
            },
            {
                "id": "BounceSparks",
                "origin_m": burst_origin,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "motion": {"linear_mps": vel_ir, "velocity_space": "world", "gravity_modifier": 1.0},
                "collision": {
                    "mode": "rigid",
                    "bounce": 0.55,
                    "friction": 0.25,
                    "use_scale": True,
                    "base_size_m": 0.05,
                    "spawn_clearance_m": 0.06,
                },
                "shape": {
                    "kind": "cone",
                    "radius_m": 0.15,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": True,
                    "arc_deg": 360.0,
                    "angle_deg": 30.0,
                },
                "emission": {
                    "start_s": 0.0,
                    "span_s": 0.1,
                    "count": 20,
                    "lifetime_s": 1.3,
                    "speed_mps": 3.0,
                    "duration_s": 0.4,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [3.2, 2.0, 0.7],
                    "opacity": [[0.0, 1.0], [1.0, 0.0]],
                    "size": [[0.0, 1.0], [1.0, 0.2]],
                    "size_m": [0.08, 0.2],
                    "material": {
                        "blend": "add",
                        "pattern": "spark_dot",
                        "texture": spark_tex["id"],
                    },
                },
                "renderer": {
                    "kind": "stretched",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 0,
                    "sort_bias_m": 0.0,
                    "depth_write": False,
                    "length_scale": 1.2,
                    "velocity_scale_s": 0.05,
                },
                "sub_emitters": [],
            },
            {
                "id": "GlowCore",
                "origin_m": burst_origin,
                "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
                "initial_euler_deg": [0.0, 0.0, 0.0],
                "shape": {
                    "kind": "point",
                    "radius_m": 0.0,
                    "mode": "random",
                    "cycles_per_s": 0.0,
                    "spread": 0.0,
                    "align_to_direction": False,
                    "arc_deg": 360.0,
                    "angle_deg": 0.0,
                },
                "emission": {
                    "start_s": 0.0,
                    "span_s": 0.0,
                    "count": 1,
                    "lifetime_s": 0.4,
                    "speed_mps": 0.0,
                    "duration_s": 0.5,
                    "loop": False,
                },
                "appearance": {
                    "color_linear": [3.0, 2.2, 1.2],
                    "opacity": [[0.0, 1.0], [1.0, 0.0]],
                    "size": [[0.0, 0.6], [1.0, 0.2]],
                    "size_m": [1.0, 1.0],
                    "material": {
                        "blend": "add",
                        "pattern": "glow_core",
                        "texture": glow_tex["id"],
                    },
                },
                "renderer": {
                    "kind": "billboard",
                    "alignment": "view",
                    "pivot": [0.0, 0.0, 0.0],
                    "priority": 1,
                    "sort_bias_m": 0.05,
                    "depth_write": False,
                },
                "sub_emitters": [],
            },
        ],
    }


def build_ue_case(
    name: str,
    target: Path,
    *,
    scene_rel_path: str = "effect.tscn",
    resource_prefix: str = "",
    shader_dir: str = "",
) -> dict:
    """Stage assets, validate VFX-IR v1.1, and emit the Godot 4 scene."""
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    builders = {
        "ShockRefract_UE_CC0": build_shock_refract_ir,
        "SparkBounce_UE_CC0": build_spark_bounce_ir,
        "FullSpectrum_UE_CC0": build_full_spectrum_ir,
    }
    if name not in builders:
        raise ValueError(f"Unknown UE CC0 case: {name}")
    ir = builders[name](target)
    validate(ir, target)
    rendered = emit_native(
        ir,
        target,
        scene_rel_path=scene_rel_path,
        resource_prefix=resource_prefix,
        shader_dir=shader_dir,
    )
    if not resource_prefix and scene_rel_path == "effect.tscn":
        save_json(target / "ir.json", ir)
    return {"ir": ir, "rendered": rendered, "scene_path": target / scene_rel_path}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Output directory for generated UE5 CC0 scenes")
    parser.add_argument("--shared", action="store_true", help="Emit into a shared res:// Godot project layout")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name in UE_CASES:
        if args.shared:
            info = build_ue_case(
                name,
                out,
                scene_rel_path=f"effects/UE_CC0/{name}.tscn",
                resource_prefix="res://",
                shader_dir="shaders",
            )
        else:
            info = build_ue_case(name, out / name)
        summary[name] = {
            "scene": str(info["scene_path"].relative_to(out).as_posix()),
            "layers": len(info["ir"]["layers"]),
            "contracts": len(info["ir"]["runtime_contracts"]),
            "companion_events": len(info["ir"].get("companion_events", [])),
        }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
