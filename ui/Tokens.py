"""Shared design tokens, color math, and Canvas polygon helpers for ui/."""

import math
import tkinter as tk
from typing import List, Tuple

PALETTE = {
    "bg_top": "#FFFFFF",
    "bg_bottom": "#C9E2EE",
    "card_white": "#FFFFFF",
    "card_border": "#DCE4EE",
    "pill_border": "#D8E2EC",
    "user_fill": "#F3F4F6",
    "user_border": "#E5E7EB",
    "brand_orange": "#FF5722",
    "text_primary": "#111827",
    "text_sub": "#4B5563",
    "text_time": "#6B7280",
    "text_muted": "#9CA3AF",
    "divider": "#D1D5DB",
    "btn_dark": "#18181B",
    "btn_hover": "#323238",
    "font_brand": ("Helvetica", 15, "bold"),
    "font_msg": ("Helvetica", 13),
    "font_input": ("Helvetica", 12),
    "font_meta": ("Helvetica", 9),
    "font_signoff": ("Helvetica", 8),
}

def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    """Convert a '#RRGGBB' string into an (R, G, B) integer tuple."""
    cleaned = hex_color.lstrip("#")
    return tuple(  # type: ignore
        int(cleaned[i : i + 2], 16) for i in (0, 2, 4)
    )

def blend_rgb(
    c1: Tuple[int, int, int], c2: Tuple[int, int, int], alpha: float
) -> str:
    """Linearly interpolate between two RGB tuples and return '#rrggbb'."""
    r = int(c1[0] * (1.0 - alpha) + c2[0] * alpha)
    g = int(c1[1] * (1.0 - alpha) + c2[1] * alpha)
    b = int(c1[2] * (1.0 - alpha) + c2[2] * alpha)
    return f"#{r:02x}{g:02x}{b:02x}"


def lerp_hex(c1: str, c2: str, t: float) -> str:
    """Linearly interpolate between two '#RRGGBB' hex strings."""
    return blend_rgb(hex_to_rgb(c1), hex_to_rgb(c2), t)


def rounded_poly_points(
    x0: float, y0: float, x1: float, y1: float, radius: float
) -> List[float]:
    """Return smooth polygon coordinates for a rounded rectangle."""
    r = min(radius, (x1 - x0) / 2.0, (y1 - y0) / 2.0)
    return [
        x0 + r, y0,
        x1 - r, y0,
        x1, y0,
        x1, y0 + r,
        x1, y1 - r,
        x1, y1,
        x1 - r, y1,
        x0 + r, y1,
        x0, y1,
        x0, y1 - r,
        x0, y0 + r,
        x0, y0,
    ]


def stadium_poly_points(
    x0: float, y0: float, x1: float, y1: float, arc_steps: int = 16
) -> List[float]:
    """Generate semicircular pill coordinates for stadium-shaped widgets."""
    h = y1 - y0
    r = h / 2.0
    if (x1 - x0) <= h:
        r = (x1 - x0) / 2.0

    cy = (y0 + y1) / 2.0
    left_cx = x0 + r
    right_cx = x1 - r
    pts: List[float] = []

    for i in range(arc_steps + 1):
        theta = -math.pi / 2 + (math.pi * i / arc_steps)
        pts.extend(
            [right_cx + r * math.cos(theta), cy + r * math.sin(theta)]
        )

    for i in range(arc_steps + 1):
        theta = math.pi / 2 + (math.pi * i / arc_steps)
        pts.extend(
            [left_cx + r * math.cos(theta), cy + r * math.sin(theta)]
        )

    return pts

def paint_vertical_gradient(
    canvas: tk.Canvas,
    width: int,
    height: int,
    tag: str = "grad",
    steps: int = 64,
    start_ratio: float = 0.0,
) -> None:
    """Paint a quantized vertical bg_top -> bg_bottom gradient on canvas."""
    canvas.delete(tag)
    band_h = max(1, height / steps)
    top_y = canvas.canvasy(0)
    c_top = hex_to_rgb(PALETTE["bg_top"])
    c_bot = hex_to_rgb(PALETTE["bg_bottom"])

    for i in range(steps):
        norm = i / steps
        if start_ratio > 0.0:
            t = max(0.0, min(1.0, (norm - start_ratio) / (1.0 - start_ratio)))
        else:
            t = i / max(1, steps - 1)
        color = blend_rgb(c_top, c_bot, t)
        canvas.create_rectangle(
            0,
            top_y + int(i * band_h),
            width,
            top_y + int((i + 1) * band_h) + 1,
            fill=color,
            outline="",
            tags=tag,
        )
    canvas.tag_lower(tag)
