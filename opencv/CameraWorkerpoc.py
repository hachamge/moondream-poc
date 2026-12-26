"""Standalone Tkinter live video stage modeled after the PowerOutage map card."""

import json
from pathlib import Path
import queue
import sys
import time
import tkinter as tk
from typing import Callable, Optional, Tuple

import cv2
from PIL import Image, ImageTk

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from opencv.CameraStreamer import CameraStreamer
from ui.Tokens import (
    PALETTE,
    rounded_poly_points,
    stadium_poly_points,
)

IDLE_POLL_MS = 100
BUSY_POLL_MS = 150

CARD_BG = "#FFFFFF"
CARD_BORDER = "#D0D7DE"
HEADER_DIVIDER = "#E5E7EB"
MUTED_BG = "#F3F4F6"
TEXT_DARK = "#111827"
TEXT_MUTED = "#6B7280"
TEXT_SUB = "#4B5563"
ACCENT_NAVY = "#1E3A5F"
ACCENT_BLUE = "#3B5BFD"
TOGGLE_OFF = "#CBD5E1"

# Rainbow stops for the Intensity / dBZ bar
INTENSITY_STOPS = [
    (0.00, (120, 230, 130)),  # light green
    (0.18, (34, 197, 94)),    # green
    (0.36, (250, 204, 21)),   # yellow
    (0.54, (249, 115, 22)),   # orange
    (0.72, (239, 68, 68)),    # red
    (0.86, (168, 85, 247)),   # purple
    (1.00, (232, 121, 249)),  # magenta
]


def _interp_rgb(t: float) -> str:
    t = max(0.0, min(1.0, t))
    for i in range(len(INTENSITY_STOPS) - 1):
        t0, c0 = INTENSITY_STOPS[i]
        t1, c1 = INTENSITY_STOPS[i + 1]
        if t0 <= t <= t1:
            local = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            r = int(c0[0] + (c1[0] - c0[0]) * local)
            g = int(c0[1] + (c1[1] - c0[1]) * local)
            b = int(c0[2] + (c1[2] - c0[2]) * local)
            return f"#{r:02x}{g:02x}{b:02x}"
    return "#e879f9"


def load_cameras() -> list[dict]:
    path = ROOT_DIR / "cameras.json"
    if path.is_file():
        cfg = json.loads(path.read_text(encoding="utf-8"))
        return cfg["cameras"]
    return [{"id": "mac-cam", "label": "Mac Built-in Camera", "source": 0}]


class CanvasPillButton(tk.Canvas):
    """macOS-proof stadium-pill / rounded button matching Workspace-poc design."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command: Callable[[], None],
        fill: str,
        hover_fill: str,
        text_color: str,
        border_color: str = "",
        height: int = 30,
        pad_x: int = 14,
        radius: Optional[float] = None,
        state: str = "normal",
    ) -> None:
        super().__init__(
            master,
            height=height,
            bg=CARD_BG,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._command = command
        self._colors = (fill, hover_fill, text_color, border_color or fill)
        self._state = state
        self._hovered = False

        self._text_id = self.create_text(
            0, height / 2.0, text=text, font=("Helvetica", 11, "bold"), fill=text_color
        )
        bbox = self.bbox(self._text_id) or (0, 0, 60, 14)
        width = max(68, (bbox[2] - bbox[0]) + pad_x * 2)
        self.configure(width=width)

        if radius is not None:
            pts = rounded_poly_points(1, 1, width - 1, height - 1, radius)
        else:
            pts = stadium_poly_points(1, 1, width - 1, height - 1)
        self._pill_id = self.create_polygon(
            pts, fill=fill, outline=border_color or fill, width=1, smooth=radius is not None
        )
        self.coords(self._text_id, width / 2.0, height / 2.0)
        self.tag_raise(self._text_id)

        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._on_click)
        self._paint()

    def _on_click(self, _e: tk.Event) -> None:
        if self._state == "normal":
            self._command()

    def _set_hover(self, val: bool) -> None:
        if self._state == "normal":
            self._hovered = val
            self._paint()

    def _paint(self) -> None:
        fill, hover, fg, border = self._colors
        bg = hover if self._hovered else fill
        edge = hover if self._hovered else border
        self.itemconfig(self._pill_id, fill=bg, outline=edge)
        self.itemconfig(self._text_id, fill=fg)


class MiniToggleSwitch(tk.Canvas):
    """Crisp pill toggle switch matching the reference panel's switches."""

    def __init__(
        self,
        master: tk.Misc,
        initial: bool = True,
        on_toggle: Optional[Callable[[bool], None]] = None,
        bg: str = CARD_BG,
    ) -> None:
        super().__init__(
            master, width=38, height=22, bg=bg, highlightthickness=0, bd=0, cursor="hand2"
        )
        self.value = initial
        self._on_toggle = on_toggle

        self._track = self.create_polygon(
            stadium_poly_points(1, 2, 37, 20),
            fill=ACCENT_NAVY if initial else TOGGLE_OFF,
            outline="",
        )
        kx = 28 if initial else 10
        self._knob = self.create_oval(
            kx - 7, 4, kx + 7, 18, fill="#FFFFFF", outline=""
        )
        self.bind("<Button-1>", self._click)

    def _click(self, _e: tk.Event) -> None:
        self.set_value(not self.value, notify=True)

    def set_value(self, val: bool, notify: bool = False) -> None:
        self.value = val
        self.itemconfig(self._track, fill=ACCENT_NAVY if val else TOGGLE_OFF)
        kx = 28 if val else 10
        self.coords(self._knob, kx - 7, 4, kx + 7, 18)
        if notify and self._on_toggle:
            self._on_toggle(val)


class IntensityBar(tk.Frame):
    """Static Intensity / dBZ color legend bar (zero per-frame CPU overhead)."""

    def __init__(self, master: tk.Misc, bg: str = CARD_BG) -> None:
        super().__init__(master, bg=bg)
        hdr = tk.Frame(self, bg=bg)
        hdr.pack(fill="x", pady=(0, 3))
        tk.Label(
            hdr, text="Intensity", font=("Helvetica", 10), bg=bg, fg=TEXT_MUTED
        ).pack(side="left")
        tk.Label(
            hdr, text="dBZ", font=("Helvetica", 10), bg=bg, fg=TEXT_MUTED
        ).pack(side="right")

        self.bar = tk.Canvas(self, height=10, bg=bg, highlightthickness=0, bd=0)
        self.bar.pack(fill="x")
        self.bar.bind("<Configure>", self._paint_bar)

        ticks = tk.Frame(self, bg=bg)
        ticks.pack(fill="x", pady=(2, 0))
        labels = ("5", "15", "25", "35", "45", "55", "65", "75+")
        for i, txt in enumerate(labels):
            ticks.columnconfigure(i, weight=1)
            tk.Label(
                ticks, text=txt, font=("Helvetica", 8), bg=bg, fg=TEXT_MUTED
            ).grid(row=0, column=i, sticky="w" if i == 0 else ("e" if i == len(labels) - 1 else ""))

    def _paint_bar(self, event: tk.Event) -> None:
        w = max(40, event.width)
        self.bar.delete("all")
        steps = 64
        band = w / steps
        for i in range(steps):
            self.bar.create_rectangle(
                i * band, 0, (i + 1) * band + 1, 10,
                fill=_interp_rgb(i / (steps - 1)), outline="",
            )


class CameraBanner(tk.Frame):
    """Top banner displaying Title-Cased camera name + Chinese 相机 + Learn More."""

    def __init__(
        self,
        master: tk.Misc,
        camera_name: str,
        on_learn_more: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(
            master,
            bg=CARD_BG,
            highlightthickness=1,
            highlightbackground=CARD_BORDER,
            height=64,
        )
        self.pack_propagate(False)

        inner = tk.Frame(self, bg=CARD_BG, padx=22)
        inner.pack(fill="both", expand=True)

        self.brand_lbl = tk.Label(
            inner,
            text=self._format_brand(camera_name),
            font=("Helvetica", 15, "bold"),
            bg=CARD_BG,
            fg=TEXT_DARK,
            anchor="w",
        )
        self.brand_lbl.pack(side="left", pady=16)

        self.learn_btn = CanvasPillButton(
            inner,
            text="Learn More",
            command=on_learn_more or (lambda: None),
            fill="#18181B",
            hover_fill="#323238",
            text_color="#FFFFFF",
            height=34,
            pad_x=20,
            radius=8,
        )
        self.learn_btn.pack(side="right", pady=15)

    @staticmethod
    def _format_brand(name: str) -> str:
        return f"{name.strip().title()} · 相机"

    def set_camera_name(self, name: str) -> None:
        self.brand_lbl.config(text=self._format_brand(name))


class FloatingLayerCard(tk.Frame):
    """Floating top-right overlay card (replaces 'Map layers', no opacity slider)."""

    def __init__(
        self,
        master: tk.Misc,
        camera_name: str,
        on_toggle_feed: Callable[[bool], None],
        on_mode_change: Callable[[str], None],
        on_toggle_telemetry: Callable[[bool], None],
        on_toggle_autofit: Callable[[bool], None],
        on_connect_toggle: Callable[[], None],
    ) -> None:
        super().__init__(
            master,
            bg=CARD_BG,
            highlightthickness=1,
            highlightbackground=CARD_BORDER,
        )
        self._collapsed = False
        self._active_tab = "live"
        self._on_mode_change = on_mode_change

        # Header row: Layers icon + Active Camera Name + Collapse chevron
        hdr = tk.Frame(self, bg=CARD_BG, padx=14, pady=10)
        hdr.pack(fill="x")

        icon_c = tk.Canvas(hdr, width=16, height=16, bg=CARD_BG, highlightthickness=0)
        icon_c.pack(side="left", padx=(0, 8))
        icon_c.create_polygon(8, 2, 15, 6, 8, 10, 1, 6, outline=TEXT_DARK, fill="", width=1.4)
        icon_c.create_line(1, 9.5, 8, 13.5, 15, 9.5, fill=TEXT_DARK, width=1.4)

        self.title_lbl = tk.Label(
            hdr,
            text=camera_name,
            font=("Helvetica", 12, "bold"),
            bg=CARD_BG,
            fg=TEXT_DARK,
        )
        self.title_lbl.pack(side="left")

        self.chev_btn = tk.Label(
            hdr,
            text="⌃",
            font=("Helvetica", 13, "bold"),
            bg=CARD_BG,
            fg=TEXT_MUTED,
            cursor="hand2",
            padx=4,
        )
        self.chev_btn.pack(side="right")
        self.chev_btn.bind("<Button-1>", lambda _e: self.toggle_collapse())

        self.body = tk.Frame(self, bg=CARD_BG)
        self.body.pack(fill="x")

        tk.Frame(self.body, bg=HEADER_DIVIDER, height=1).pack(fill="x")

        # Primary toggle row (replaces Weather)
        row1 = tk.Frame(self.body, bg=CARD_BG, padx=14, pady=9)
        row1.pack(fill="x")
        tk.Label(
            row1, text="Stream Active", font=("Helvetica", 12, "bold"), bg=CARD_BG, fg=TEXT_DARK
        ).pack(side="left")
        self.feed_switch = MiniToggleSwitch(row1, initial=True, on_toggle=on_toggle_feed)
        self.feed_switch.pack(side="right")

        # Two-tab switcher (replaces Radar | Wind Gusts)
        tabs = tk.Frame(self.body, bg=MUTED_BG, padx=2, pady=2)
        tabs.pack(fill="x", padx=14, pady=(0, 8))
        tabs.columnconfigure(0, weight=1, uniform="tabs")
        tabs.columnconfigure(1, weight=1, uniform="tabs")

        self.tab_live = tk.Label(
            tabs,
            text="Live",
            font=("Helvetica", 10, "bold"),
            bg=CARD_BG,
            fg=ACCENT_BLUE,
            pady=5,
            cursor="hand2",
        )
        self.tab_live.grid(row=0, column=0, sticky="nsew")
        self.tab_live.bind("<Button-1>", lambda _e: self._set_tab("live"))

        self.tab_paused = tk.Label(
            tabs,
            text="Snapshot",
            font=("Helvetica", 10, "bold"),
            bg=MUTED_BG,
            fg=TEXT_MUTED,
            pady=5,
            cursor="hand2",
        )
        self.tab_paused.grid(row=0, column=1, sticky="nsew")
        self.tab_paused.bind("<Button-1>", lambda _e: self._set_tab("snapshot"))

        self.desc_lbl = tk.Label(
            self.body,
            text="Real-time feed throttled to 5 Frames Per Second for Low-CPU buffer reuse.",
            font=("Helvetica", 10),
            bg=CARD_BG,
            fg=TEXT_SUB,
            wraplength=232,
            justify="left",
            padx=14,
        )
        self.desc_lbl.pack(fill="x", anchor="w", pady=(0, 8))

        # Intensity / dBZ color bar (no opacity slider)
        self.intensity_bar = IntensityBar(self.body, bg=CARD_BG)
        self.intensity_bar.pack(fill="x", padx=14, pady=(0, 8))

        # Gray source note verbatim
        tk.Label(
            self.body,
            text="Source: NOAA MRMS radar masaic (composite reflectivity). Lower 48 frames, updated every 5 minutes",
            font=("Helvetica", 9),
            bg=CARD_BG,
            fg=TEXT_MUTED,
            wraplength=232,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=14, pady=(0, 10))

        tk.Frame(self.body, bg=HEADER_DIVIDER, height=1).pack(fill="x", padx=14)

        # Secondary toggle row 2 (replaces Hurricanes)
        row2 = tk.Frame(self.body, bg=CARD_BG, padx=14, pady=9)
        row2.pack(fill="x")
        info2 = tk.Frame(row2, bg=CARD_BG)
        info2.pack(side="left", fill="x", expand=True)
        tk.Label(
            info2, text="Hurricane", font=("Helvetica", 12, "bold"), bg=CARD_BG, fg=TEXT_DARK
        ).pack(anchor="w")
        tk.Label(
            info2,
            text="NHC position, track and forecast",
            font=("Helvetica", 10),
            bg=CARD_BG,
            fg=TEXT_MUTED,
        ).pack(anchor="w")
        self.telemetry_switch = MiniToggleSwitch(
            row2, initial=True, on_toggle=on_toggle_telemetry
        )
        self.telemetry_switch.pack(side="right")

        # Secondary toggle row 3 (replaces Wildfires)
        row3 = tk.Frame(self.body, bg=CARD_BG, padx=14)
        row3.pack(fill="x", pady=(2, 10))
        info3 = tk.Frame(row3, bg=CARD_BG)
        info3.pack(side="left", fill="x", expand=True)
        tk.Label(
            info3, text="Wildfires", font=("Helvetica", 12, "bold"), bg=CARD_BG, fg=TEXT_DARK
        ).pack(anchor="w")
        tk.Label(
            info3,
            text="Fire perimeters, and satelite hotspots",
            font=("Helvetica", 10),
            bg=CARD_BG,
            fg=TEXT_MUTED,
        ).pack(anchor="w")
        self.autofit_switch = MiniToggleSwitch(
            row3, initial=True, on_toggle=on_toggle_autofit
        )
        self.autofit_switch.pack(side="right")

        tk.Frame(self.body, bg=HEADER_DIVIDER, height=1).pack(fill="x", padx=14)

        # Bottom Connect / Stop pill inside the panel
        btn_row = tk.Frame(self.body, bg=CARD_BG, padx=14, pady=10)
        btn_row.pack(fill="x")
        self.conn_btn = CanvasPillButton(
            btn_row,
            text="Connect",
            command=on_connect_toggle,
            fill=PALETTE["btn_dark"],
            hover_fill=PALETTE["btn_hover"],
            text_color="#FFFFFF",
            height=28,
            pad_x=16,
        )
        self.conn_btn.pack(fill="x")

    def set_camera_name(self, name: str) -> None:
        self.title_lbl.config(text=name)

    def set_connected_ui(self, connected: bool) -> None:
        self.conn_btn.itemconfig(
            self.conn_btn._text_id, text="Stop" if connected else "Connect"
        )
        fill = "#DC2626" if connected else PALETTE["btn_dark"]
        hover = "#B91C1C" if connected else PALETTE["btn_hover"]
        self.conn_btn._colors = (fill, hover, "#FFFFFF", fill)
        self.conn_btn._paint()

    def _set_tab(self, tab: str) -> None:
        self._active_tab = tab
        if tab == "live":
            self.tab_live.config(bg=CARD_BG, fg=ACCENT_BLUE)
            self.tab_paused.config(bg=MUTED_BG, fg=TEXT_MUTED)
            self.desc_lbl.config(
                text="Where rain, snow and hail are falling right now, and how heavy."
            )
        else:
            self.tab_paused.config(bg=CARD_BG, fg=ACCENT_BLUE)
            self.tab_live.config(bg=MUTED_BG, fg=TEXT_MUTED)
            self.desc_lbl.config(
                text="Frame held steady for inspection with zero background redraws."
            )
        self._on_mode_change(tab)

    def toggle_collapse(self, force: Optional[bool] = None) -> None:
        self._collapsed = (not self._collapsed) if force is None else force
        if self._collapsed:
            self.body.pack_forget()
            self.chev_btn.config(text="⌄")
        else:
            self.body.pack(fill="x")
            self.chev_btn.config(text="⌃")


class VideoStagePanel(tk.Frame):
    """Decoupled live video card matching the uploaded PowerOutage map layout."""

    def __init__(
        self,
        master: tk.Misc,
        camera_options: Optional[list[dict]] = None,
        is_chat_active: Optional[Callable[[], bool]] = None,
        on_frame_rendered: Optional[Callable[[object], None]] = None,
        on_camera_changed: Optional[Callable[[dict], None]] = None,
        **kwargs,
    ) -> None:
        super().__init__(master, bg=PALETTE["bg_top"], **kwargs)
        self.camera_options = camera_options or load_cameras()
        self.selected_camera = self.camera_options[0]
        self.camera_source = self.selected_camera["source"]
        self._is_chat_active = is_chat_active
        self._on_frame_rendered = on_frame_rendered
        self._on_camera_changed = on_camera_changed

        self.messages: "queue.Queue" = queue.Queue()
        self.last_error: Optional[str] = None
        self._current_photo: Optional[ImageTk.PhotoImage] = None
        self._photo_size: Tuple[int, int] = (0, 0)
        self._is_streaming = False
        self._stream_paused = False
        self._show_telemetry = True
        self._crop_fill = True
        self._interactive_mode = True
        self._closing = False
        self._pulse_phase = 0
        self._last_rendered_fid = 0
        self._ema_render_ms = 0.0
        self._frame_poll_id: Optional[str] = None
        self._msg_poll_id: Optional[str] = None
        self.camera = CameraStreamer(self.camera_source, None, self.messages)

        self._build_layout()
        self._frame_poll_id = self.after(IDLE_POLL_MS, self._poll_frames)
        self._msg_poll_id = self.after(100, self._poll_messages)

    def _build_layout(self) -> None:
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        # Shared gradient canvas matching moondream-poc.py's sky-blue fade
        self._bg_canvas = tk.Canvas(
            self, bg=PALETTE["bg_top"], highlightthickness=0, bd=0
        )
        self._bg_canvas.grid(row=0, column=0, sticky="nsew")
        self._bg_canvas.bind("<Configure>", self._on_bg_resize)

        # 0. Top Camera Banner (placed directly on gradient canvas)
        self.banner = CameraBanner(
            self._bg_canvas,
            camera_name=self.selected_camera["label"],
            on_learn_more=lambda: None,
        )
        self._banner_win_id = self._bg_canvas.create_window(
            12, 12, window=self.banner, anchor="nw"
        )

        # Outer card frame (placed directly on gradient canvas)
        outer = tk.Frame(
            self._bg_canvas,
            bg=CARD_BG,
            highlightthickness=1,
            highlightbackground=CARD_BORDER,
        )
        outer.rowconfigure(2, weight=1)
        outer.columnconfigure(0, weight=1)
        self._outer_win_id = self._bg_canvas.create_window(
            12, 86, window=outer, anchor="nw"
        )

        # 1. Top Header Bar (replaces "Outage Map" + Basic | Interactive)
        header = tk.Frame(outer, bg=CARD_BG, height=56, padx=18)
        header.grid(row=0, column=0, sticky="ew")
        header.pack_propagate(False)

        self.dot_canvas = tk.Canvas(
            header, width=12, height=12, bg=CARD_BG, highlightthickness=0, bd=0
        )
        self.dot_canvas.pack(side="left", padx=(0, 8))
        self.dot_id = self.dot_canvas.create_oval(
            1, 1, 11, 11, fill=PALETTE["text_muted"], outline=""
        )

        self.header_title_lbl = tk.Label(
            header,
            text=self.selected_camera["label"],
            font=("Helvetica", 15, "bold"),
            bg=CARD_BG,
            fg=TEXT_DARK,
        )
        self.header_title_lbl.pack(side="left")

        # Basic | Interactive segmented toggle
        seg = tk.Frame(
            header,
            bg=MUTED_BG,
            highlightthickness=1,
            highlightbackground=CARD_BORDER,
            padx=2,
            pady=2,
        )
        seg.pack(side="right")

        self.basic_lbl = tk.Label(
            seg,
            text="Basic",
            font=("Helvetica", 11, "bold"),
            bg=MUTED_BG,
            fg=TEXT_MUTED,
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.basic_lbl.pack(side="left")
        self.basic_lbl.bind("<Button-1>", lambda _e: self._set_view_mode(False))

        self.interactive_lbl = tk.Label(
            seg,
            text="Interactive",
            font=("Helvetica", 11, "bold"),
            bg=CARD_BG,
            fg=TEXT_DARK,
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.interactive_lbl.pack(side="left")
        self.interactive_lbl.bind("<Button-1>", lambda _e: self._set_view_mode(True))

        tk.Frame(outer, bg=HEADER_DIVIDER, height=1).grid(
            row=1, column=0, sticky="ew"
        )

        # 2. Main Full-Bleed Video Viewport (replaces Map)
        self.stage = tk.Canvas(
            outer, bg="#111827", highlightthickness=0, bd=0
        )
        self.stage.grid(row=2, column=0, sticky="nsew")

        self.video_img_id = self.stage.create_image(0, 0, anchor="center")
        self.status_text_id = self.stage.create_text(
            0,
            0,
            text=f"{self.selected_camera['label']}\n\nClick Connect in the overlay panel to start",
            font=PALETTE["font_input"],
            fill=PALETTE["text_muted"],
            justify="center",
        )

        # Top-left subtle badge (replaces "PowerOutage.com")
        self.badge_bg_id = self.stage.create_polygon(
            [0, 0, 10, 0, 10, 10, 0, 10],
            fill="#FFFFFF",
            outline=CARD_BORDER,
            width=1,
            state="hidden",
        )
        self.badge_text_id = self.stage.create_text(
            24,
            22,
            text="",
            font=("Helvetica", 10, "bold"),
            fill=TEXT_DARK,
            anchor="w",
        )

        # Floating top-right overlay card (replaces "Map layers")
        self.layer_card = FloatingLayerCard(
            self.stage,
            camera_name=self.selected_camera["label"],
            on_toggle_feed=lambda on: setattr(self, "_stream_paused", not on),
            on_mode_change=lambda tab: setattr(self, "_stream_paused", tab == "snapshot"),
            on_toggle_telemetry=self._on_toggle_telemetry,
            on_toggle_autofit=lambda on: setattr(self, "_crop_fill", on),
            on_connect_toggle=self._toggle_connect,
        )
        self.layer_win_id = self.stage.create_window(
            0, 14, window=self.layer_card, anchor="ne", width=268
        )

        # Bottom-right clickable camera switcher pill (replaces "MapLibre ⓘ")
        self.cam_pill_bg_id = self.stage.create_polygon(
            [0, 0, 10, 0, 10, 10, 0, 10],
            fill="#FFFFFF",
            outline=CARD_BORDER,
            width=1,
            tags=("cam_pill",),
        )
        self.cam_pill_text_id = self.stage.create_text(
            0,
            0,
            text=f"{self.selected_camera['label']}  ⓘ",
            font=("Helvetica", 10, "bold"),
            fill=TEXT_DARK,
            anchor="center",
            tags=("cam_pill",),
        )
        self.stage.tag_bind("cam_pill", "<Button-1>", self._open_camera_menu)
        self.stage.tag_bind(
            "cam_pill", "<Enter>", lambda _e: self.stage.configure(cursor="hand2")
        )
        self.stage.tag_bind(
            "cam_pill", "<Leave>", lambda _e: self.stage.configure(cursor="")
        )

        self.stage.bind("<Configure>", self._on_resize)

    def _on_bg_resize(self, event: tk.Event) -> None:
        w = max(200, event.width)
        h = max(200, event.height)

        # Paint the exact same 64-step sky-blue gradient used in moondream-poc.py
        self._bg_canvas.delete("theme_grad")
        top_rgb = tuple(int(PALETTE["bg_top"].lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))
        bot_rgb = tuple(int(PALETTE["bg_bottom"].lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))

        steps = 64
        band_h = max(1, h / steps)
        for i in range(steps):
            t = max(0.0, min(1.0, ((i / 64.0) - 0.30) / 0.70))
            r = int(top_rgb[0] * (1.0 - t) + bot_rgb[0] * t)
            g = int(top_rgb[1] * (1.0 - t) + bot_rgb[1] * t)
            b = int(top_rgb[2] * (1.0 - t) + bot_rgb[2] * t)
            color = f"#{r:02x}{g:02x}{b:02x}"
            self._bg_canvas.create_rectangle(
                0,
                int(i * band_h),
                w,
                int((i + 1) * band_h) + 1,
                fill=color,
                outline="",
                tags="theme_grad",
            )
        self._bg_canvas.tag_lower("theme_grad")

        # Position banner and video card floating cleanly over the gradient margins
        pad_x, pad_top, gap, pad_bot = 12, 12, 10, 12
        banner_h = 64
        inner_w = max(180, w - pad_x * 2)
        outer_y = pad_top + banner_h + gap
        outer_h = max(180, h - outer_y - pad_bot)

        self._bg_canvas.coords(self._banner_win_id, pad_x, pad_top)
        self._bg_canvas.itemconfig(self._banner_win_id, width=inner_w, height=banner_h)
        self._bg_canvas.coords(self._outer_win_id, pad_x, outer_y)
        self._bg_canvas.itemconfig(self._outer_win_id, width=inner_w, height=outer_h)

    def _set_view_mode(self, interactive: bool) -> None:
        self._interactive_mode = interactive
        if interactive:
            self.interactive_lbl.config(bg=CARD_BG, fg=TEXT_DARK)
            self.basic_lbl.config(bg=MUTED_BG, fg=TEXT_MUTED)
            self.stage.itemconfig(self.layer_win_id, state="normal")
        else:
            self.basic_lbl.config(bg=CARD_BG, fg=TEXT_DARK)
            self.interactive_lbl.config(bg=MUTED_BG, fg=TEXT_MUTED)
            self.stage.itemconfig(self.layer_win_id, state="hidden")

    def _on_toggle_telemetry(self, show: bool) -> None:
        self._show_telemetry = show
        if not show:
            self.stage.itemconfig(self.badge_bg_id, state="hidden")
            self.stage.itemconfig(self.badge_text_id, text="")

    def _open_camera_menu(self, event: tk.Event) -> None:
        menu = tk.Menu(self, tearoff=0)
        for cam in self.camera_options:
            label = cam["label"]
            is_active = cam["id"] == self.selected_camera["id"]
            display = f"✓ {label}" if is_active else f"   {label}"
            menu.add_command(
                label=display,
                command=lambda c=cam: self._handle_camera_selected(c),
            )
        menu.tk_popup(event.x_root, event.y_root)

    def _handle_camera_selected(self, item: dict) -> None:
        if item["id"] == self.selected_camera["id"]:
            return
        was_running = self.camera.is_alive() or self._is_streaming
        self.selected_camera = item
        self.camera_source = item["source"]

        if self.camera.is_alive():
            self.camera.stop()
            self.camera.join(timeout=1.5)

        self._is_streaming = False
        self.last_error = None
        self._last_rendered_fid = 0
        self._ema_render_ms = 0.0
        self.dot_canvas.itemconfig(self.dot_id, fill=PALETTE["text_muted"])

        # Update every title/banner/pill location with active camera name
        self.banner.set_camera_name(item["label"])
        self.header_title_lbl.config(text=item["label"])
        self.layer_card.set_camera_name(item["label"])
        self._reposition_cam_pill()

        self.camera = CameraStreamer(self.camera_source, None, self.messages)

        if was_running:
            self.connect()
        else:
            self.layer_card.set_connected_ui(False)
            self._show_status(f"Ready: {item['label']}\n\nClick Connect to start.")

        if self._on_camera_changed:
            self._on_camera_changed(item)

    def _reposition_cam_pill(self) -> None:
        w = max(240, self.stage.winfo_width())
        h = max(240, self.stage.winfo_height())
        label = f"{self.selected_camera['label']}  ⓘ"
        self.stage.itemconfig(self.cam_pill_text_id, text=label)
        bbox = self.stage.bbox(self.cam_pill_text_id) or (0, 0, 120, 16)
        pw = max(110, (bbox[2] - bbox[0]) + 22)
        ph = 26
        x1, y1 = w - 14, h - 14
        x0, y0 = x1 - pw, y1 - ph
        self.stage.coords(self.cam_pill_bg_id, *stadium_poly_points(x0, y0, x1, y1))
        self.stage.coords(self.cam_pill_text_id, (x0 + x1) / 2.0, (y0 + y1) / 2.0)
        self.stage.tag_raise("cam_pill")

    def _on_resize(self, _event: Optional[tk.Event] = None) -> None:
        w = max(240, self.stage.winfo_width())
        h = max(240, self.stage.winfo_height())
        cx, cy = w / 2.0, h / 2.0
        self.stage.coords(self.video_img_id, cx, cy)
        self.stage.coords(self.status_text_id, cx, cy)
        self.stage.coords(self.layer_win_id, w - 14, 14)
        self._reposition_cam_pill()

    def _toggle_connect(self) -> None:
        if self.camera.is_alive() or self._is_streaming:
            self.disconnect()
        else:
            self.connect()

    def connect(self) -> None:
        if self.camera.is_alive():
            return
        self.last_error = None
        self._stream_paused = False
        self._last_rendered_fid = 0
        self._ema_render_ms = 0.0
        self.layer_card.set_connected_ui(True)
        self.layer_card.feed_switch.set_value(True, notify=False)
        self._show_status("Connecting / 正在连接...")
        self.camera.start()

    def disconnect(self) -> None:
        self.layer_card.set_connected_ui(False)
        self._show_status("Disconnecting / 正在断开...")
        self.camera.stop()

    def stop_camera(self) -> None:
        self._closing = True
        if self._frame_poll_id is not None:
            self.after_cancel(self._frame_poll_id)
            self._frame_poll_id = None
        if self._msg_poll_id is not None:
            self.after_cancel(self._msg_poll_id)
            self._msg_poll_id = None
        self.camera.stop()
        self.camera.join(timeout=1.5)
        self.stage.itemconfig(self.video_img_id, image="")
        self._current_photo = None
        self._photo_size = (0, 0)

    def _show_status(self, message: str) -> None:
        self._current_photo = None
        self._photo_size = (0, 0)
        self.stage.itemconfig(self.badge_bg_id, state="hidden")
        self.stage.itemconfig(self.badge_text_id, text="")
        self.stage.itemconfig(self.video_img_id, image="")
        self.stage.itemconfig(self.status_text_id, text=message, state="normal")
        self.stage.tag_raise("cam_pill")

    def _render_bgr_frame(self, frame, capture_ts: float) -> None:
        if self._stream_paused:
            return

        tw = max(1, self.stage.winfo_width())
        th = max(1, self.stage.winfo_height())
        fh, fw = frame.shape[:2]

        if self._crop_fill:
            if fw / float(fh) > tw / float(th):
                cw = max(1, int(round(fh * (tw / float(th)))))
                offset = (fw - cw) // 2
                src = frame[:, offset : offset + cw]
            else:
                ch = max(1, int(round(fw / (tw / float(th)))))
                offset = (fh - ch) // 2
                src = frame[offset : offset + ch, :]
            out_w, out_h = tw, th
        else:
            scale = min(tw / float(fw), th / float(fh))
            out_w = max(1, int(fw * scale))
            out_h = max(1, int(fh * scale))
            src = frame

        # Pre-resize cvtColor on smaller source frame + PhotoImage.paste() reuse
        rgb_small = cv2.cvtColor(src, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb_small, (out_w, out_h), interpolation=cv2.INTER_LINEAR)
        pil_img = Image.fromarray(resized)

        if self._current_photo is None or self._photo_size != (out_w, out_h):
            self._current_photo = ImageTk.PhotoImage(pil_img)
            self._photo_size = (out_w, out_h)
            self.stage.itemconfig(self.video_img_id, image=self._current_photo)
        else:
            self._current_photo.paste(pil_img)

        self.stage.itemconfig(self.status_text_id, state="hidden")
        self._is_streaming = True

        ms = (time.monotonic() - capture_ts) * 1000.0
        self._ema_render_ms = (
            ms if self._ema_render_ms == 0.0 else (self._ema_render_ms * 0.8 + ms * 0.2)
        )

        if self._show_telemetry and self._pulse_phase % 6 == 0:
            text = f"{fw}×{fh} · {self._ema_render_ms:.1f} ms"
            self.stage.itemconfig(self.badge_text_id, text=text)
            bbox = self.stage.bbox(self.badge_text_id)
            if bbox:
                self.stage.coords(
                    self.badge_bg_id,
                    *stadium_poly_points(bbox[0] - 10, bbox[1] - 4, bbox[2] + 10, bbox[3] + 4),
                )
                self.stage.itemconfig(self.badge_bg_id, state="normal")
                self.stage.tag_raise(self.badge_bg_id)
                self.stage.tag_raise(self.badge_text_id)

        self.stage.tag_raise("cam_pill")

    def _poll_frames(self) -> None:
        if self._closing or not self.winfo_exists():
            return
        fid, frame_ts, frame = self.camera.get_latest()
        if frame is not None and fid != self._last_rendered_fid:
            self._last_rendered_fid = fid
            self._render_bgr_frame(frame, frame_ts)
            if self._on_frame_rendered:
                self._on_frame_rendered(frame)
            self._pulse_phase = (self._pulse_phase + 1) % 24
            dot_color = PALETTE["brand_orange"] if self._pulse_phase < 14 else "#FDBA74"
            self.dot_canvas.itemconfig(self.dot_id, fill=dot_color)

        busy = self._is_chat_active() if self._is_chat_active else False
        self._frame_poll_id = self.after(
            BUSY_POLL_MS if busy else IDLE_POLL_MS, self._poll_frames
        )

    def _poll_messages(self) -> None:
        if self._closing or not self.winfo_exists():
            return
        try:
            while True:
                kind, msg = self.messages.get_nowait()
                if kind == "error":
                    self.last_error = msg
                    self._is_streaming = False
                    self.layer_card.set_connected_ui(False)
                    self.dot_canvas.itemconfig(self.dot_id, fill=PALETTE["text_muted"])
                    self._show_status(msg)
                elif kind == "stopped":
                    self._is_streaming = False
                    self.layer_card.set_connected_ui(False)
                    self.dot_canvas.itemconfig(self.dot_id, fill=PALETTE["text_muted"])
                    if self.last_error is None:
                        self._show_status("Disconnected / 已断开\n\nClick Connect to start.")
        except queue.Empty:
            pass
        self._msg_poll_id = self.after(100, self._poll_messages)


if __name__ == "__main__":
    root = tk.Tk()
    root.title("Camera Stage POC — Standalone")
    root.geometry("980x740")
    root.minsize(640, 540)
    root.configure(bg=PALETTE["bg_top"])

    panel = VideoStagePanel(root)
    panel.pack(fill="both", expand=True)

    def _on_close() -> None:
        panel.stop_camera()
        root.quit()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    root.mainloop()
