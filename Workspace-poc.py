"""Unified split-workspace combining LlamaChatPanel + Live CameraStreamer Stage."""

import importlib.util
from pathlib import Path
import queue
import tkinter as tk
from typing import Callable, Optional

import cv2
from PIL import Image, ImageTk

from opencv.CameraStreamer import CameraStreamer

# Load moondream-poc.py cleanly without needing to rename the file
_spec = importlib.util.spec_from_file_location(
    "moondream_poc", Path(__file__).with_name("moondream-poc.py")
)
_chat_mod = importlib.util.module_from_spec(_spec)  # type: ignore
assert _spec is not None and _spec.loader is not None
_spec.loader.exec_module(_chat_mod)

PALETTE = _chat_mod.PALETTE
LlamaChatPanel = _chat_mod.LlamaChatPanel
_rounded_poly_points = _chat_mod._rounded_poly_points
_stadium_poly_points = _chat_mod._stadium_poly_points

# Default to local webcam (0), or swap in your RTSP URL later
#CAMERA_SOURCE = "rtsp://admin:123456@192.168.12.115:554/Streaming/Channels/101"
CAMERA_SOURCE = 0



def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


class CanvasPillButton(tk.Canvas):
    """macOS-proof stadium-pill button drawn directly on Canvas (no native tk.Button)."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command: Callable[[], None],
        fill: str,
        hover_fill: str,
        text_color: str,
        border_color: str = "",
        disabled_fill: str = "#F3F4F6",
        disabled_text: str = "#9CA3AF",
        disabled_border: str = "#E5E7EB",
        height: int = 34,
        pad_x: int = 18,
        state: str = "normal",
    ) -> None:
        super().__init__(
            master,
            height=height,
            bg=PALETTE["bg_top"],
            highlightthickness=0,
            bd=0,
            cursor="arrow",
        )
        self._text = text
        self._command = command
        self._fill = fill
        self._hover_fill = hover_fill
        self._text_color = text_color
        self._border_color = border_color or fill
        self._disabled_fill = disabled_fill
        self._disabled_text = disabled_text
        self._disabled_border = disabled_border
        self._height = height
        self._pad_x = pad_x
        self._state = state
        self._hovered = False

        self._text_id = self.create_text(
            0,
            height / 2.0,
            text=text,
            font=("Helvetica", 12, "bold"),
            fill=text_color,
            anchor="center",
        )
        bbox = self.bbox(self._text_id) or (0, 0, 80, 16)
        self._width = max(88, (bbox[2] - bbox[0]) + pad_x * 2)
        self.configure(width=self._width)

        self._pill_id = self.create_polygon(
            _stadium_poly_points(1, 1, self._width - 1, height - 1),
            fill=fill,
            outline=self._border_color,
            width=1,
        )
        self.coords(self._text_id, self._width / 2.0, height / 2.0)
        self.tag_raise(self._text_id)

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

        self._apply_visual_state()

    def set_state(self, state: str) -> None:
        self._state = state
        if state != "normal":
            self._hovered = False
        self._apply_visual_state()

    def _apply_visual_state(self) -> None:
        if self._state == "normal":
            bg = self._hover_fill if self._hovered else self._fill
            fg = self._text_color
            outline = self._hover_fill if self._hovered else self._border_color
        else:
            bg = self._disabled_fill
            fg = self._disabled_text
            outline = self._disabled_border

        self.itemconfig(self._pill_id, fill=bg, outline=outline)
        self.itemconfig(self._text_id, fill=fg)
        self.configure(cursor="arrow")

    def _on_enter(self, _event: tk.Event) -> None:
        if self._state == "normal":
            self._hovered = True
            self._apply_visual_state()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        self._apply_visual_state()

    def _on_click(self, _event: tk.Event) -> None:
        if self._state == "normal":
            self._command()


class VideoStagePanel(tk.Frame):
    """Decoupled right-hand video stage styled to match LlamaChatPanel."""

    def __init__(
        self,
        master: tk.Misc,
        camera_source=CAMERA_SOURCE,
        stream_title: str = "Camera 1 / 实时画面",
        **kwargs,
    ) -> None:
        super().__init__(master, bg=PALETTE["bg_top"], **kwargs)
        self.camera_source = camera_source
        self.stream_title = stream_title

        self.frames: "queue.Queue" = queue.Queue(maxsize=1)
        self.messages: "queue.Queue" = queue.Queue()
        self.last_error: Optional[str] = None
        self._current_photo: Optional[ImageTk.PhotoImage] = None
        self._is_streaming = False
        self._pulse_phase = 0

        self.camera = CameraStreamer(
            self.camera_source,
            self.frames,
            self.messages,
        )

        self._build_layout()
        self._bind_events()
        self.after(30, self._poll_frames)
        self.after(100, self._poll_messages)

    def _build_layout(self) -> None:
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)

        # --- Matching Top Header with balanced vertical breathing room ---
        header = tk.Frame(self, bg=PALETTE["bg_top"], height=64, padx=22, pady=12)
        header.grid(row=0, column=0, sticky="ew")
        header.pack_propagate(False)

        self.dot_canvas = tk.Canvas(
            header, width=14, height=14, bg=PALETTE["bg_top"], highlightthickness=0, bd=0
        )
        self.dot_canvas.pack(side="left", padx=(0, 8))
        self.dot_id = self.dot_canvas.create_oval(
            2, 2, 12, 12, fill=PALETTE["text_muted"], outline=""
        )

        tk.Label(
            header,
            text=self.stream_title,
            font=PALETTE["font_brand"],
            fg=PALETTE["text_primary"],
            bg=PALETTE["bg_top"],
        ).pack(side="left")

        self.disconnect_btn = CanvasPillButton(
            header,
            text="Stop / 停止",
            command=self.disconnect,
            fill="#FFFFFF",
            hover_fill="#FEE2E2",
            text_color="#DC2626",
            border_color="#FECACA",
            disabled_fill="#F9FAFB",
            disabled_text="#9CA3AF",
            disabled_border="#E5E7EB",
            state="disabled",
        )
        self.disconnect_btn.pack(side="right")

        self.connect_btn = CanvasPillButton(
            header,
            text="Connect / 连接",
            command=self.connect,
            fill=PALETTE["btn_dark"],
            hover_fill=PALETTE["btn_hover"],
            text_color="#FFFFFF",
            border_color=PALETTE["btn_dark"],
            disabled_fill="#E5E7EB",
            disabled_text="#6B7280",
            disabled_border="#D1D5DB",
            state="normal",
        )
        self.connect_btn.pack(side="right", padx=(0, 10))

        # --- Main Video Viewport Canvas ---
        self.stage = tk.Canvas(
            self, bg=PALETTE["bg_top"], highlightthickness=0, bd=0
        )
        self.stage.grid(row=1, column=0, sticky="nsew")

        self.frame_bg_id = self.stage.create_polygon(
            [0, 0, 10, 0, 10, 10, 0, 10],
            smooth=True,
            fill="#111827",
            outline=PALETTE["card_border"],
            width=1,
        )
        self.video_img_id = self.stage.create_image(0, 0, anchor="center")
        self.status_text_id = self.stage.create_text(
            0,
            0,
            text="Click Connect / 连接 to start camera feed",
            font=PALETTE["font_input"],
            fill="#9CA3AF",
            anchor="center",
        )

    def _bind_events(self) -> None:
        self.stage.bind("<Configure>", self._on_resize)

    def _compute_stage_box(self) -> tuple[float, float, float, float]:
        """Full-stage bounding box filling the right pane cleanly."""
        w = max(240, self.stage.winfo_width())
        h = max(240, self.stage.winfo_height())
        return (20.0, 8.0, float(w - 20), float(h - 22))

    def _layout_stage_items(self) -> None:
        x0, y0, x1, y1 = self._compute_stage_box()
        self.stage.coords(
            self.frame_bg_id,
            *_rounded_poly_points(x0, y0, x1, y1, 16),
        )
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        self.stage.coords(self.video_img_id, cx, cy)
        self.stage.coords(self.status_text_id, cx, cy)

    def _on_resize(self, _event: Optional[tk.Event] = None) -> None:
        w = max(240, self.stage.winfo_width())
        h = max(240, self.stage.winfo_height())

        # Smooth vertical gradient matching LlamaChatPanel's exact top-to-bottom blend
        self.stage.delete("stage_bg")
        steps = 64
        for i in range(steps):
            y_top = int(h * i / steps)
            y_bot = int(h * (i + 1) / steps) + 1
            t = i / max(1, steps - 1)
            band_color = _lerp_hex(PALETTE["bg_top"], PALETTE["bg_bottom"], t)
            self.stage.create_rectangle(
                0, y_top, w, y_bot, fill=band_color, outline="", tags="stage_bg"
            )
        self.stage.tag_lower("stage_bg")
        self._layout_stage_items()

    def connect(self) -> None:
        """Start CameraStreamer on its background thread."""
        if self.camera.is_alive():
            return

        self.last_error = None
        self._clear_frame_queue()
        self.connect_btn.set_state("disabled")
        self.disconnect_btn.set_state("normal")
        self._show_status("Connecting / 正在连接...")
        self.camera.start()

    def disconnect(self) -> None:
        """Stop CameraStreamer cleanly."""
        self.disconnect_btn.set_state("disabled")
        self._show_status("Disconnecting / 正在断开...")
        self.camera.stop()

    def stop_camera(self) -> None:
        """Ensure camera thread stops cleanly on window close."""
        self.camera.stop()

    def _show_status(self, message: str) -> None:
        self._current_photo = None
        self.stage.itemconfig(self.video_img_id, image="")
        self.stage.itemconfig(self.status_text_id, text=message, state="normal")

    def _render_bgr_frame(self, frame) -> None:
        """Edge-to-edge center-crop (cover fit) filling 100% of the dark stage."""
        x0, y0, x1, y1 = self._compute_stage_box()
        target_w = max(1, int((x1 - x0) - 8))
        target_h = max(1, int((y1 - y0) - 8))

        frame_h, frame_w = frame.shape[:2]

        # Cover scale: fill both target_w and target_h completely, then center-crop overflow
        scale = max(target_w / float(frame_w), target_h / float(frame_h))
        scaled_w = max(target_w, int(round(frame_w * scale)))
        scaled_h = max(target_h, int(round(frame_h * scale)))

        resized = cv2.resize(frame, (scaled_w, scaled_h), interpolation=cv2.INTER_AREA)

        crop_x = max(0, (scaled_w - target_w) // 2)
        crop_y = max(0, (scaled_h - target_h) // 2)
        cropped = resized[crop_y : crop_y + target_h, crop_x : crop_x + target_w]

        rgb = cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB)
        self._current_photo = ImageTk.PhotoImage(Image.fromarray(rgb))

        self.stage.itemconfig(self.status_text_id, state="hidden")
        self.stage.itemconfig(self.video_img_id, image=self._current_photo)
        self._is_streaming = True

    def _poll_frames(self) -> None:
        """Drain latest frame from CameraStreamer queue at ~33 FPS."""
        if not self.winfo_exists():
            return

        latest_frame = None
        try:
            while True:
                latest_frame = self.frames.get_nowait()
        except queue.Empty:
            pass

        if latest_frame is not None:
            self._render_bgr_frame(latest_frame)
            self._pulse_phase = (self._pulse_phase + 1) % 24
            dot_color = PALETTE["brand_orange"] if self._pulse_phase < 14 else "#FDBA74"
            self.dot_canvas.itemconfig(self.dot_id, fill=dot_color)

        self.after(30, self._poll_frames)

    def _poll_messages(self) -> None:
        """Handle CameraStreamer status/error messages."""
        if not self.winfo_exists():
            return

        try:
            while True:
                kind, message = self.messages.get_nowait()
                if kind == "error":
                    self.last_error = message
                    self._is_streaming = False
                    self.dot_canvas.itemconfig(self.dot_id, fill=PALETTE["text_muted"])
                    self._show_status(message)

                elif kind == "stopped":
                    self._is_streaming = False
                    self.connect_btn.set_state("normal")
                    self.disconnect_btn.set_state("disabled")
                    self.dot_canvas.itemconfig(self.dot_id, fill=PALETTE["text_muted"])
                    if self.last_error is None:
                        self._show_status(
                            "Disconnected / 已断开\n\nClick Connect / 连接 to start."
                        )
        except queue.Empty:
            pass

        self.after(100, self._poll_messages)

    def _clear_frame_queue(self) -> None:
        while True:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                break


class UnifiedWorkspaceApp(tk.Tk):
    """Top-level window hosting the decoupled Chat Sidebar + Main Video Stage."""

    def __init__(self) -> None:
        super().__init__()
        self.title("Llama VLM / 相机 — Unified Workspace")
        self.geometry("1280x740")
        self.minsize(780, 520)
        self.configure(bg=PALETTE["divider"])

        self.splitter = tk.PanedWindow(
            self,
            orient="horizontal",
            bg=PALETTE["divider"],
            sashwidth=1,
            sashpad=0,
            bd=0,
            relief="flat",
        )
        self.splitter.pack(fill="both", expand=True)

        # Left Side: Unmodified LlamaChatPanel from moondream-poc.py
        self.chat_panel = LlamaChatPanel(self.splitter)

        # Right Side: Live CameraStreamer Stage
        self.video_panel = VideoStagePanel(self.splitter, camera_source=CAMERA_SOURCE)

        self.splitter.add(self.chat_panel, minsize=340, width=440)
        self.splitter.add(self.video_panel, minsize=400)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self) -> None:
        self.video_panel.stop_camera()
        self.destroy()


if __name__ == "__main__":
    app = UnifiedWorkspaceApp()
    app.mainloop()
