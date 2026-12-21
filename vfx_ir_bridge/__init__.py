"""One-way Unity Force Text to native Godot particles."""

from .uberfx import (
    DEFAULT_UNIFORMS,
    authoritative_opacity,
    has_active_distortion,
    is_uberfxsg,
    map_uberfx_properties,
    normalize_uberfx_material,
)

__version__ = '0.4.0'

__all__ = [
    'DEFAULT_UNIFORMS', 'authoritative_opacity', 'has_active_distortion',
    'is_uberfxsg', 'map_uberfx_properties', 'normalize_uberfx_material',
]
