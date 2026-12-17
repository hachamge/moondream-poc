"""100% optimized, fast Tkinter chat UI for Llama VLM / 相机."""

import math
import platform
import queue
import threading
import tkinter as tk
from typing import Callable, Dict, List, Optional, Tuple

from Llama_client import LlamaClient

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

ICON_SIZE = 32
STREAM_MAX_WIDTH = 760
COMPOSER_MAX_WIDTH = 760
COMPOSER_HEIGHT = 48
MESSAGE_GAP = 22
MAX_CONTEXT_MESSAGES = 6
SPINNER_INTERVAL_MS = 28  # ~35 FPS smooth rotation
SPINNER_STEP_DEG = 16     # degrees rotated per frame


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    cleaned = hex_color.lstrip("#")
    return tuple(int(cleaned[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore


def _blend(c1: Tuple[int, int, int], c2: Tuple[int, int, int], alpha: float) -> str:
    r = int(c1[0] * (1.0 - alpha) + c2[0] * alpha)
    g = int(c1[1] * (1.0 - alpha) + c2[1] * alpha)
    b = int(c1[2] * (1.0 - alpha) + c2[2] * alpha)
    return f"#{r:02x}{g:02x}{b:02x}"


def _rounded_poly_points(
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


def _stadium_poly_points(
    x0: float, y0: float, x1: float, y1: float, arc_steps: int = 16
) -> List[float]:
    """Generate true semicircular pill coordinates for the floating input bar."""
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
        pts.extend([right_cx + r * math.cos(theta), cy + r * math.sin(theta)])

    for i in range(arc_steps + 1):
        theta = math.pi / 2 + (math.pi * i / arc_steps)
        pts.extend([left_cx + r * math.cos(theta), cy + r * math.sin(theta)])

    return pts


def _create_brand_icon(size: int = ICON_SIZE, bg_hex: str = "#FFFFFF") -> tk.PhotoImage:
    """Render the anti-aliased orange striped horizon emblem blended against bg_hex."""
    img = tk.PhotoImage(width=size, height=size)
    bg_rgb = _hex_to_rgb(bg_hex)
    fg_rgb = _hex_to_rgb(PALETTE["brand_orange"])
    center = (size - 1) / 2.0
    radius = size / 2.0 - 0.8

    rows: List[str] = []
    for y in range(size):
        rel_y = y / size
        is_stripe = (
            (0.56 <= rel_y <= 0.61)
            or (0.68 <= rel_y <= 0.73)
            or (0.80 <= rel_y <= 0.85)
        )
        cols: List[str] = []
        for x in range(size):
            dist = math.hypot(x - center, y - center)
            if dist > radius + 0.5 or is_stripe:
                cols.append(bg_hex)
            elif dist > radius - 0.5:
                alpha = max(0.0, min(1.0, (radius + 0.5) - dist))
                cols.append(_blend(bg_rgb, fg_rgb, alpha))
            else:
                cols.append(PALETTE["brand_orange"])
        rows.append("{" + " ".join(cols) + "}")
    img.put(" ".join(rows))
    return img


class CanvasMessage:
    """Clean pure-white message card with O(1) incremental streaming updates."""

    SIGNOFF_TEXT = "再次感谢 / Llama3"

    def __init__(
        self,
        canvas: tk.Canvas,
        role: str,
        text: str,
        tag_id: str,
        icon_provider: Callable[[str], tk.PhotoImage],
    ) -> None:
        self.canvas = canvas
        self.is_user = role == "user"
        self.text = text
        self.tag = tag_id
        self._get_icon = icon_provider

        self.height = 0
        self.y_top = 0
        self.x_left = 0
        self.col_width = 500
        self._current_bg = ""
        self._last_layout_key: Optional[Tuple[int, int, int]] = None
        self._last_card_geom: Optional[Tuple[int, int, int, int]] = None

        self.box_id: Optional[int] = None
        self.text_id: Optional[int] = None
        self.icon_id: Optional[int] = None
        self.signoff_id: Optional[int] = None
        self.slot_win_id: Optional[int] = None
        self.spinner_ids: List[int] = []
        self._spinner_angle = 0.0

        # Modular container inside assistant card for future surveillance widgets
        self.module_slot: Optional[tk.Frame] = None
        if not self.is_user:
            self.module_slot = tk.Frame(canvas, bg=PALETTE["card_white"])

    def build(self, x_left: int, y_top: int, col_width: int, local_bg: str = "#FFFFFF") -> int:
        """Create or reposition canvas primitives cleanly."""
        self.x_left = x_left
        self.y_top = y_top
        self.col_width = col_width

        if self.box_id is None:
            fill = PALETTE["user_fill"] if self.is_user else PALETTE["card_white"]
            outline = PALETTE["user_border"] if self.is_user else PALETTE["card_border"]
            self.box_id = self.canvas.create_polygon(
                [0, 0, 10, 0, 10, 10, 0, 10],
                smooth=True,
                fill=fill,
                outline=outline,
                width=1,
                tags=self.tag,
            )
            self.text_id = self.canvas.create_text(
                0,
                0,
                text=self.text or " ",
                font=PALETTE["font_msg"],
                fill=PALETTE["text_primary"],
                anchor="nw",
                tags=self.tag,
            )
            if not self.is_user:
                self._current_bg = local_bg
                self.icon_id = self.canvas.create_image(
                    x_left,
                    y_top + 2,
                    image=self._get_icon(local_bg),
                    anchor="nw",
                    tags=self.tag,
                )
                self.signoff_id = self.canvas.create_text(
                    0,
                    0,
                    text=self.SIGNOFF_TEXT,
                    font=PALETTE["font_signoff"],
                    fill=PALETTE["text_time"],
                    anchor="se",
                    tags=self.tag,
                )
                # Minimalist 2-segment fading arc spinner (modern AI-app loader)
                self.spinner_ids = [
                    self.canvas.create_arc(
                        0,
                        0,
                        18,
                        18,
                        start=0,
                        extent=220,
                        style="arc",
                        outline=PALETTE["text_muted"],
                        width=2.2,
                        state="hidden",
                        tags=self.tag,
                    ),
                    self.canvas.create_arc(
                        0,
                        0,
                        18,
                        18,
                        start=200,
                        extent=110,
                        style="arc",
                        outline=PALETTE["brand_orange"],
                        width=2.2,
                        state="hidden",
                        tags=self.tag,
                    ),
                ]

            if self.module_slot is not None:
                self.slot_win_id = self.canvas.create_window(
                    0, 0, window=self.module_slot, anchor="nw", tags=self.tag
                )

        return self.refresh_geometry(local_bg)

    def set_spinner(self, visible: bool, angle: float = 0.0) -> None:
        """Show/hide and rotate the minimalist arc spinner inside the card."""
        if not self.spinner_ids:
            return
        if not visible:
            for sid in self.spinner_ids:
                self.canvas.itemconfig(sid, state="hidden")
            return

        card_x = self.x_left + ICON_SIZE + 12
        sx, sy, size = card_x + 22, self.y_top + 18, 18
        self._spinner_angle = angle % 360.0

        self.canvas.coords(self.spinner_ids[0], sx, sy, sx + size, sy + size)
        self.canvas.coords(self.spinner_ids[1], sx, sy, sx + size, sy + size)
        self.canvas.itemconfig(
            self.spinner_ids[0], start=self._spinner_angle, state="normal"
        )
        self.canvas.itemconfig(
            self.spinner_ids[1],
            start=(self._spinner_angle + 190) % 360.0,
            state="normal",
        )
        for sid in self.spinner_ids:
            self.canvas.tag_raise(sid)

    def sync_icon_bg(self, local_bg: str) -> None:
        """Keep the 32px emblem seamlessly blended with the gradient behind it."""
        if not self.is_user and self.icon_id is not None and local_bg != self._current_bg:
            self._current_bg = local_bg
            self.canvas.itemconfig(self.icon_id, image=self._get_icon(local_bg))

    def refresh_geometry(self, local_bg: Optional[str] = None) -> int:
        """Update text, card size, and sign-off while skipping redundant spline redraws."""
        assert self.box_id is not None and self.text_id is not None
        display_text = self.text if self.text else " "
        layout_key = (self.x_left, self.y_top, self.col_width)
        anchor_moved = layout_key != self._last_layout_key
        self._last_layout_key = layout_key

        if self.is_user:
            max_w = max(180, int(self.col_width * 0.72))
            pad_x, pad_y = 18, 12
            if anchor_moved:
                self.canvas.itemconfig(
                    self.text_id, text=display_text, width=max_w - pad_x * 2
                )
            else:
                self.canvas.itemconfig(self.text_id, text=display_text)

            bbox = self.canvas.bbox(self.text_id) or (0, 0, 40, 24)
            card_w = int(max(60, (bbox[2] - bbox[0]) + pad_x * 2))
            card_h = int((bbox[3] - bbox[1]) + pad_y * 2)
            card_x = int(self.x_left + self.col_width - card_w)

            card_geom = (card_x, self.y_top, card_w, card_h)
            if card_geom != self._last_card_geom:
                self._last_card_geom = card_geom
                self.canvas.coords(
                    self.box_id,
                    *_rounded_poly_points(
                        card_x, self.y_top, card_x + card_w, self.y_top + card_h, 13
                    ),
                )
                self.canvas.coords(self.text_id, card_x + pad_x, self.y_top + pad_y)

            self.height = card_h
            return self.height

        # Assistant pure-white card with matched 32px emblem + sign-off
        icon_gap = 12
        card_x = int(self.x_left + ICON_SIZE + icon_gap)
        card_w = int(max(240, self.col_width - ICON_SIZE - icon_gap))
        pad_x, pad_top, pad_bottom = 22, 16, 28

        if anchor_moved:
            if self.icon_id is not None:
                self.canvas.coords(self.icon_id, self.x_left, self.y_top + 2)
            self.canvas.itemconfig(
                self.text_id, text=display_text, width=card_w - pad_x * 2
            )
            self.canvas.coords(self.text_id, card_x + pad_x, self.y_top + pad_top)
        else:
            self.canvas.itemconfig(self.text_id, text=display_text)

        if local_bg is not None:
            self.sync_icon_bg(local_bg)

        bbox = self.canvas.bbox(self.text_id) or (0, 0, 60, 24)
        text_h = bbox[3] - bbox[1]

        slot_h = 0
        if self.module_slot is not None and self.module_slot.winfo_children():
            self.module_slot.update_idletasks()
            slot_h = self.module_slot.winfo_reqheight() + 10

        card_h = int(max(62, text_h + slot_h + pad_top + pad_bottom))
        card_geom = (card_x, self.y_top, card_w, card_h)

        # Only re-tessellate spline box and reposition sign-off when height/width changes
        if card_geom != self._last_card_geom:
            self._last_card_geom = card_geom
            self.canvas.coords(
                self.box_id,
                *_rounded_poly_points(
                    card_x, self.y_top, card_x + card_w, self.y_top + card_h, 14
                ),
            )

            if self.signoff_id is not None:
                self.canvas.coords(
                    self.signoff_id, card_x + card_w - 16, self.y_top + card_h - 9
                )

            if self.slot_win_id is not None:
                if slot_h > 0:
                    self.canvas.coords(
                        self.slot_win_id, card_x + pad_x, self.y_top + pad_top + text_h + 10
                    )
                    self.canvas.itemconfig(
                        self.slot_win_id, width=card_w - pad_x * 2, state="normal"
                    )
                else:
                    self.canvas.itemconfig(self.slot_win_id, state="hidden")

        self.height = card_h
        return self.height


class LlamaChatPanel(tk.Frame):
    """Fast, self-contained chat widget for LlamaClient."""

    PLACEHOLDER = "Hello / 成功"

    def __init__(
        self,
        master: tk.Misc,
        client: Optional[LlamaClient] = None,
        title: str = "Llama VLM / 相机",
        system_prompt: Optional[str] = None,
        on_response_complete: Optional[Callable[[str], None]] = None,
        **kwargs,
    ) -> None:
        super().__init__(master, bg=PALETTE["bg_top"], **kwargs)
        self.client = client or LlamaClient()
        self.title_text = title
        self.on_response_complete = on_response_complete
        self.history: List[Dict[str, str]] = []
        self._messages: List[CanvasMessage] = []
        self._active_reply: Optional[CanvasMessage] = None
        self._is_busy = False
        self._awaiting_first_token = False
        self._typing_step = 0
        self._typing_job: Optional[str] = None
        self._has_placeholder = True
        self._pointer_inside = False
        self._last_composer_geom: Optional[Tuple[int, int, int]] = None
        self._events: "queue.Queue[Tuple[str, str]]" = queue.Queue()
        self._icon_cache: Dict[str, tk.PhotoImage] = {}

        if system_prompt:
            self.history.append({"role": "system", "content": system_prompt})

        self._header_icon = self._get_cached_icon(PALETTE["bg_top"])

        self._build_layout()
        self._bind_events()
        self.after(40, self._drain_events)

    def _get_cached_icon(self, bg_hex: str) -> tk.PhotoImage:
        """Return a cached 32px brand emblem blended against bg_hex."""
        icon = self._icon_cache.get(bg_hex)
        if icon is None:
            icon = _create_brand_icon(ICON_SIZE, bg_hex)
            self._icon_cache[bg_hex] = icon
        return icon

    def _build_layout(self) -> None:
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)

        # --- Minimalist Top Header ---
        header = tk.Frame(self, bg=PALETTE["bg_top"], height=58, padx=22)
        header.grid(row=0, column=0, sticky="ew")
        header.pack_propagate(False)

        back_lbl = tk.Label(
            header,
            text="‹",
            font=("Helvetica", 20),
            fg=PALETTE["text_sub"],
            bg=PALETTE["bg_top"],
            cursor="hand2",
        )
        back_lbl.pack(side="left", padx=(0, 12))
        back_lbl.bind("<Button-1>", lambda _: self.clear_chat())

        tk.Label(
            header, image=self._header_icon, bg=PALETTE["bg_top"]
        ).pack(side="left", padx=(0, 10))

        tk.Label(
            header,
            text=self.title_text,
            font=PALETTE["font_brand"],
            fg=PALETTE["text_primary"],
            bg=PALETTE["bg_top"],
        ).pack(side="left")

        self.status_lbl = tk.Label(
            header,
            text="",
            font=PALETTE["font_meta"],
            fg=PALETTE["text_muted"],
            bg=PALETTE["bg_top"],
        )
        self.status_lbl.pack(side="right")

        # --- Main Gradient Canvas ---
        self.viewport = tk.Canvas(
            self,
            bg=PALETTE["bg_top"],
            highlightthickness=0,
            bd=0,
            yscrollincrement=24,
        )
        self.viewport.grid(row=1, column=0, sticky="nsew")

        # Sleek Single-Line Stadium Pill Composer
        self.composer_bg_id = self.viewport.create_polygon(
            [0, 0, 10, 0, 10, 10, 0, 10],
            fill=PALETTE["card_white"],
            outline=PALETTE["pill_border"],
            width=1,
        )
        self.composer_box = tk.Frame(
            self.viewport, bg=PALETTE["card_white"], bd=0, highlightthickness=0
        )
        self.composer_win = self.viewport.create_window(
            (0, 0), window=self.composer_box, anchor="nw"
        )

        # Clean Geometric 4-Point Sparkle Icon + Vertical Hairline Divider
        left_icon = tk.Canvas(
            self.composer_box,
            width=26,
            height=30,
            bg=PALETTE["card_white"],
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        left_icon.pack(side="left", padx=(4, 4))
        left_icon.create_polygon(
            13, 6,
            15.2, 12.8,
            22, 15,
            15.2, 17.2,
            13, 24,
            10.8, 17.2,
            4, 15,
            10.8, 12.8,
            fill=PALETTE["text_sub"],
            outline="",
        )
        left_icon.bind("<Button-1>", lambda _: self.clear_chat())

        tk.Frame(
            self.composer_box, bg=PALETTE["divider"], width=1, height=18
        ).pack(side="left", padx=(2, 10))

        # Single-line clean entry inside the stadium pill
        self.input_box = tk.Entry(
            self.composer_box,
            bg=PALETTE["card_white"],
            fg=PALETTE["text_muted"],
            insertbackground=PALETTE["text_primary"],
            font=PALETTE["font_input"],
            relief="flat",
            bd=0,
            highlightthickness=0,
        )
        self.input_box.insert(0, self.PLACEHOLDER)
        self.input_box.pack(side="left", fill="both", expand=True, ipady=4)

        # Circular Dark Send Button with Dotted Timer Clock Icon
        self.send_canvas = tk.Canvas(
            self.composer_box,
            width=34,
            height=34,
            bg=PALETTE["card_white"],
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.send_canvas.pack(side="right", padx=(8, 0))
        self.send_bg_id = self.send_canvas.create_oval(
            1, 1, 33, 33, fill=PALETTE["btn_dark"], outline=""
        )
        self._draw_timer_clock_icon()

    def _draw_timer_clock_icon(self) -> None:
        """Draw the white dotted-arc timer clock icon centered inside send_canvas."""
        cx, cy, r = 17.0, 17.0, 7.6
        self.send_canvas.create_arc(
            cx - r,
            cy - r,
            cx + r,
            cy + r,
            start=180,
            extent=-270,
            style="arc",
            outline="#FFFFFF",
            width=1.7,
        )
        for deg in (115, 140, 163):
            rad = math.radians(deg)
            dx = cx + r * math.cos(rad)
            dy = cy - r * math.sin(rad)
            self.send_canvas.create_oval(
                dx - 0.9, dy - 0.9, dx + 0.9, dy + 0.9, fill="#FFFFFF", outline=""
            )
        self.send_canvas.create_line(
            cx, cy - 4.5, cx, cy, cx + 3.4, cy + 2.2,
            fill="#FFFFFF",
            width=1.7,
            capstyle="round",
            joinstyle="round",
        )

    def _bind_events(self) -> None:
        self.viewport.bind("<Configure>", self._on_resize)

        # Track whether pointer is inside this chat panel so scrolling elsewhere is ignored
        self.bind("<Enter>", lambda _: setattr(self, "_pointer_inside", True))
        self.bind("<Leave>", lambda _: setattr(self, "_pointer_inside", False))
        self.bind_all("<MouseWheel>", self._on_mousewheel)
        self.bind_all("<Button-4>", lambda _: self._pointer_inside and self._scroll_units(-2))
        self.bind_all("<Button-5>", lambda _: self._pointer_inside and self._scroll_units(2))

        self.input_box.bind("<FocusIn>", self._on_focus_in)
        self.input_box.bind("<FocusOut>", self._on_focus_out)
        self.input_box.bind("<Return>", self._on_enter)

        self.send_canvas.bind("<Button-1>", lambda _: self._submit())
        self.send_canvas.bind(
            "<Enter>",
            lambda _: self.send_canvas.itemconfig(
                self.send_bg_id, fill=PALETTE["btn_hover"]
            ),
        )
        self.send_canvas.bind(
            "<Leave>",
            lambda _: self.send_canvas.itemconfig(
                self.send_bg_id, fill=PALETTE["btn_dark"]
            ),
        )

    def _gradient_at(self, screen_y_ratio: float) -> str:
        """Compute quantized sky-blue gradient color at normalized screen Y."""
        step = max(0, min(63, int(screen_y_ratio * 64)))
        t = max(0.0, min(1.0, ((step / 64.0) - 0.30) / 0.70))
        return _blend(
            _hex_to_rgb(PALETTE["bg_top"]),
            _hex_to_rgb(PALETTE["bg_bottom"]),
            t,
        )

    def _on_resize(self, _event: Optional[tk.Event] = None) -> None:
        """Paint gradient and reflow messages when window size changes."""
        w = max(320, self.viewport.winfo_width())
        h = max(360, self.viewport.winfo_height())

        self.viewport.delete("grad")
        steps = 64
        band_h = max(1, h / steps)
        top_y = self.viewport.canvasy(0)

        for i in range(steps):
            color = self._gradient_at(i / steps)
            self.viewport.create_rectangle(
                0,
                top_y + int(i * band_h),
                w,
                top_y + int((i + 1) * band_h) + 1,
                fill=color,
                outline="",
                tags="grad",
            )
        self.viewport.tag_lower("grad")

        self._last_composer_geom = None
        self._reflow_messages()
        self._pin_composer()

    def _reflow_messages(self) -> None:
        """Reposition all pure-white message cards cleanly."""
        w = max(320, self.viewport.winfo_width())
        h = max(360, self.viewport.winfo_height())
        top_y = self.viewport.canvasy(0)
        col_w = max(280, min(w - 40, STREAM_MAX_WIDTH))
        x_left = (w - col_w) // 2
        cursor_y = 18

        for msg in self._messages:
            local_bg = self._gradient_at((cursor_y + 18 - top_y) / h)
            msg_h = msg.build(x_left, cursor_y, col_w, local_bg)
            cursor_y += msg_h + MESSAGE_GAP

        total_height = max(h, cursor_y + COMPOSER_HEIGHT + 44)
        self.viewport.configure(scrollregion=(0, 0, w, total_height))

    def _update_streaming_layout(self) -> None:
        """Resize only the active final reply in O(1) during token streaming."""
        if self._active_reply is None:
            return

        prev_h = self._active_reply.height
        new_h = self._active_reply.refresh_geometry()

        # Only update scrollregion & scroll position when card height actually grows
        if new_h != prev_h:
            w = max(320, self.viewport.winfo_width())
            h = max(360, self.viewport.winfo_height())
            bottom = self._active_reply.y_top + new_h + MESSAGE_GAP
            total_height = max(h, bottom + COMPOSER_HEIGHT + 44)
            self.viewport.configure(scrollregion=(0, 0, w, total_height))
            self.viewport.yview_moveto(1.0)
            self._pin_composer(sync_icons=False)

    def _pin_composer(self, sync_icons: bool = True) -> None:
        """Keep gradient aligned to visible viewport and pin stadium-pill composer."""
        w = max(320, self.viewport.winfo_width())
        h = max(360, self.viewport.winfo_height())
        comp_w = int(max(290, min(w - 36, COMPOSER_MAX_WIDTH)))
        top_y = int(self.viewport.canvasy(0))
        comp_x = int((w - comp_w) // 2)
        comp_y = int(top_y + h - COMPOSER_HEIGHT - 22)

        geom = (comp_x, comp_y, comp_w)
        if geom == self._last_composer_geom and not sync_icons:
            return

        grad_items = self.viewport.find_withtag("grad")
        if grad_items:
            first_coords = self.viewport.coords(grad_items[0])
            if first_coords:
                delta_y = top_y - first_coords[1]
                if delta_y != 0:
                    self.viewport.move("grad", 0, delta_y)

        # Viewport-culled O(1) icon color sync (only visible cards are updated)
        if sync_icons:
            view_top = top_y - 60
            view_bot = top_y + h + 60
            for msg in self._messages:
                if not msg.is_user and view_top <= msg.y_top <= view_bot:
                    local_bg = self._gradient_at((msg.y_top + 18 - top_y) / h)
                    msg.sync_icon_bg(local_bg)

        if geom != self._last_composer_geom:
            self._last_composer_geom = geom
            self.viewport.coords(
                self.composer_bg_id,
                *_stadium_poly_points(
                    comp_x, comp_y, comp_x + comp_w, comp_y + COMPOSER_HEIGHT
                ),
            )
            inset_x = COMPOSER_HEIGHT // 2 - 4
            self.viewport.coords(self.composer_win, comp_x + inset_x, comp_y + 7)
            self.viewport.itemconfig(
                self.composer_win,
                width=comp_w - (inset_x * 2) + 8,
                height=COMPOSER_HEIGHT - 14,
            )
            self.viewport.tag_raise(self.composer_bg_id)
            self.viewport.tag_raise(self.composer_win)

    def _on_mousewheel(self, event: tk.Event) -> None:
        if not self._pointer_inside or not event.delta:
            return
        if platform.system() == "Darwin":
            units = -int(event.delta)
        elif abs(event.delta) >= 120:
            units = -int(event.delta / 60)
        else:
            units = -1 if event.delta > 0 else 1
        self._scroll_units(units)

    def _scroll_units(self, units: int) -> None:
        self.viewport.yview_scroll(units, "units")
        self._pin_composer()

    def _on_focus_in(self, _event: tk.Event) -> None:
        if self._has_placeholder:
            self.input_box.delete(0, "end")
            self.input_box.config(fg=PALETTE["text_primary"])
            self._has_placeholder = False

    def _on_focus_out(self, _event: tk.Event) -> None:
        if not self.input_box.get().strip():
            self.input_box.insert(0, self.PLACEHOLDER)
            self.input_box.config(fg=PALETTE["text_muted"])
            self._has_placeholder = True

    def _on_enter(self, _event: tk.Event) -> str:
        self._submit()
        return "break"

    def _start_typing_animation(self) -> None:
        """Start the smooth rotating arc spinner while awaiting the first token."""
        self._stop_typing_animation()
        self._awaiting_first_token = True
        self._typing_step = 0
        self._tick_spinner()

    def _stop_typing_animation(self) -> None:
        """Hide the spinner and cancel any scheduled animation frame."""
        self._awaiting_first_token = False
        if self._active_reply is not None:
            self._active_reply.set_spinner(False)
        if self._typing_job is not None:
            try:
                self.after_cancel(self._typing_job)
            except tk.TclError:
                pass
            self._typing_job = None

    def _tick_spinner(self) -> None:
        """Advance the rotating arc spinner frame."""
        if (
            not self._awaiting_first_token
            or self._active_reply is None
            or not self.winfo_exists()
        ):
            self._typing_job = None
            return

        angle = (self._typing_step * SPINNER_STEP_DEG) % 360
        self._active_reply.set_spinner(True, angle=angle)
        self._typing_step += 1
        self._typing_job = self.after(SPINNER_INTERVAL_MS, self._tick_spinner)

    def clear_chat(self) -> None:
        if self._is_busy:
            return
        self._stop_typing_animation()
        self.history = [m for m in self.history if m["role"] == "system"]
        for msg in self._messages:
            self.viewport.delete(msg.tag)
            if msg.module_slot is not None:
                msg.module_slot.destroy()
        self._messages.clear()
        self._active_reply = None
        self._last_composer_geom = None
        self.viewport.yview_moveto(0.0)
        self._reflow_messages()
        self._pin_composer()

    def _build_sliding_context(self) -> List[Dict[str, str]]:
        """Keep full UI history intact while sending only the system prompt + recent turns."""
        sys_msgs = [m for m in self.history if m["role"] == "system"]
        recent_msgs = [m for m in self.history if m["role"] != "system"][-MAX_CONTEXT_MESSAGES:]
        return sys_msgs + recent_msgs

    def _submit(self) -> None:
        if self._has_placeholder or self._is_busy:
            return
        prompt = self.input_box.get().strip()
        if not prompt:
            return

        self.input_box.delete(0, "end")
        self.history.append({"role": "user", "content": prompt})
        self._add_message("user", prompt)

        self._active_reply = self._add_message("assistant", "")
        self._is_busy = True
        self.status_lbl.config(text="Generating...")
        self._start_typing_animation()

        threading.Thread(
            target=self._stream_worker,
            args=(self._build_sliding_context(),),
            daemon=True,
        ).start()

    def _stream_worker(self, messages_snapshot: List[Dict[str, str]]) -> None:
        """Stream tokens into a thread-safe queue without touching UI directly."""
        try:
            for token in self.client.generate(messages_snapshot):
                self._events.put(("token", token))
            self._events.put(("done", ""))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self._events.put(("error", str(exc)))

    def _drain_events(self) -> None:
        """Batch-process incoming tokens at 25 FPS (40ms) for zero UI lag."""
        chunk_buffer: List[str] = []
        finished = False
        error_msg: Optional[str] = None

        try:
            while True:
                kind, payload = self._events.get_nowait()
                if kind == "token":
                    chunk_buffer.append(payload)
                elif kind == "done":
                    finished = True
                elif kind == "error":
                    error_msg = payload
        except queue.Empty:
            pass

        if chunk_buffer and self._active_reply is not None:
            if self._awaiting_first_token:
                self._stop_typing_animation()
                self._active_reply.text = ""
            self._active_reply.text += "".join(chunk_buffer)
            self._update_streaming_layout()

        if error_msg is not None and self._active_reply is not None:
            if self._awaiting_first_token:
                self._stop_typing_animation()
                self._active_reply.text = ""
            self._active_reply.text += f"\n[Connection Error: {error_msg}]"
            self._update_streaming_layout()
            finished = True

        if finished:
            self._stop_typing_animation()
            self._pin_composer(sync_icons=True)
            full_reply = self._active_reply.text if self._active_reply else ""
            if full_reply and error_msg is None:
                self.history.append({"role": "assistant", "content": full_reply})
            self._is_busy = False
            self._active_reply = None
            self.status_lbl.config(text="")
            if self.on_response_complete and full_reply and error_msg is None:
                self.on_response_complete(full_reply)

        if self.winfo_exists():
            self.after(40, self._drain_events)

    def _add_message(self, role: str, text: str) -> CanvasMessage:
        msg = CanvasMessage(
            canvas=self.viewport,
            role=role,
            text=text,
            tag_id=f"msg_{len(self._messages)}",
            icon_provider=self._get_cached_icon,
        )
        self._messages.append(msg)
        self._reflow_messages()
        self.viewport.yview_moveto(1.0)
        self._pin_composer()
        return msg


if __name__ == "__main__":
    root = tk.Tk()
    root.title("Llama VLM / 相机")
    root.geometry("880x680")
    root.minsize(360, 460)

    panel = LlamaChatPanel(root)
    panel.pack(fill="both", expand=True)
    root.mainloop()
