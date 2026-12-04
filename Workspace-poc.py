"""Unified split-workspace combining LlamaChatPanel + Live CameraStreamer Stage + Snapshot Console Pop-up."""
import importlib.util
from pathlib import Path
import queue
import subprocess
import sys
import time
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

# Load SnapshotWorkstation-poc/snapshot-poc.py cleanly for CameraControlConsole
_snap_path = Path(__file__).resolve().parent / "SnapshotWorkstation-poc" / "snapshot-poc.py"
_snap_spec = importlib.util.spec_from_file_location("snapshot_poc", _snap_path)
_snap_mod = importlib.util.module_from_spec(_snap_spec)  # type: ignore
assert _snap_spec is not None and _snap_spec.loader is not None
_snap_spec.loader.exec_module(_snap_mod)

PALETTE = _chat_mod.PALETTE
LlamaChatPanel = _chat_mod.LlamaChatPanel
_rounded_poly_points = _chat_mod._rounded_poly_points
_stadium_poly_points = _chat_mod._stadium_poly_points
CameraControlConsole = _snap_mod.CameraControlConsole

# Use sub-stream 102 for low-latency live preview + motion (keep 101 for high-res event capture)
#CAMERA_SOURCE = "rtsp://admin:123456@192.168.1.8:554/Streaming/Channels/102"
CAMERA_SOURCE = "rtsp://admin:123456@192.168.1.8:554/Streaming/Channels/101"
#CAMERA_SOURCE = 0

IDLE_POLL_MS = 42       # ~24 FPS when watching
BUSY_POLL_MS = 100      # ~10 FPS while typing or streaming Llama tokens
TYPING_HOLD_SEC = 0.6   # Hold lower UI paint rate briefly after last keystroke


def _resolve_motion_poc_path() -> Optional[Path]:
    """Locate MotionWorker-poc / motion-poc script regardless of minor folder/file rename."""
    root = Path(__file__).resolve().parent
    candidates = [
        root / "MotionWorker-poc" / "MotionWorker-poc.py",
        root / "MotionWorker-poc" / "motion-poc.py",
        root / "MotionWorkstation-poc" / "MotionWorker-poc.py",
        root / "MotionWorkstation-poc" / "motion-poc.py",
        root / "MotionWorker-poc.py",
        root / "motion-poc.py",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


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
    """Decoupled right-hand video stage with adaptive frame pacing & zero duplicate work."""

    def __init__(
        self,
        master: tk.Misc,
        camera_source=CAMERA_SOURCE,
        stream_title: str = "Camera 1 / 实时画面",
        is_chat_active: Optional[Callable[[], bool]] = None,
        on_frame_rendered: Optional[Callable[[object], None]] = None,
        **kwargs,
    ) -> None:
        super().__init__(master, bg=PALETTE["bg_top"], **kwargs)
        self.camera_source = camera_source
        self.stream_title = stream_title
        self._is_chat_active = is_chat_active
        self._on_frame_rendered = on_frame_rendered

        self.messages: "queue.Queue" = queue.Queue()
        self.last_error: Optional[str] = None
        self._current_photo: Optional[ImageTk.PhotoImage] = None
        self._is_streaming = False
        self._pulse_phase = 0
        self._last_rendered_fid = 0
        self._stage_box = (20.0, 8.0, 420.0, 420.0)
        self._ema_render_ms = 0.0

        self.camera = CameraStreamer(
            self.camera_source,
            None,
            self.messages,
        )

        self._build_layout()
        self._bind_events()
        self.after(IDLE_POLL_MS, self._poll_frames)
        self.after(100, self._poll_messages)

    def _build_layout(self) -> None:
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)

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

        self.telemetry_lbl = tk.Label(
            header,
            text="",
            font=PALETTE["font_meta"],
            fg=PALETTE["text_muted"],
            bg=PALETTE["bg_top"],
        )
        self.telemetry_lbl.pack(side="left", padx=(12, 0))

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

    def _layout_stage_items(self) -> None:
        w = max(240, self.stage.winfo_width())
        h = max(240, self.stage.winfo_height())
        x0, y0, x1, y1 = 20.0, 8.0, float(w - 20), float(h - 22)
        self._stage_box = (x0, y0, x1, y1)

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
        self._last_rendered_fid = 0
        self._ema_render_ms = 0.0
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
        self.telemetry_lbl.config(text="")
        self.stage.itemconfig(self.video_img_id, image="")
        self.stage.itemconfig(self.status_text_id, text=message, state="normal")

    def _render_bgr_frame(self, frame, capture_ts: float) -> None:
        """Fast cover-fit crop + resize before BGR->RGB conversion."""
        x0, y0, x1, y1 = self._stage_box
        target_w = max(1, int((x1 - x0) - 8))
        target_h = max(1, int((y1 - y0) - 8))

        frame_h, frame_w = frame.shape[:2]

        target_aspect = target_w / float(target_h)
        src_aspect = frame_w / float(frame_h)

        if src_aspect > target_aspect:
            crop_h = frame_h
            crop_w = max(1, int(round(frame_h * target_aspect)))
            offset_x = (frame_w - crop_w) // 2
            cropped = frame[:, offset_x : offset_x + crop_w]
        else:
            crop_w = frame_w
            crop_h = max(1, int(round(frame_w / target_aspect)))
            offset_y = (frame_h - crop_h) // 2
            cropped = frame[offset_y : offset_y + crop_h, :]

        resized = cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        self._current_photo = ImageTk.PhotoImage(Image.fromarray(rgb))

        self.stage.itemconfig(self.status_text_id, state="hidden")
        self.stage.itemconfig(self.video_img_id, image=self._current_photo)
        self._is_streaming = True

        now = time.monotonic()
        total_ms = (now - capture_ts) * 1000.0
        self._ema_render_ms = (
            total_ms if self._ema_render_ms == 0.0 else (self._ema_render_ms * 0.8 + total_ms * 0.2)
        )
        if self._pulse_phase % 8 == 0:
            self.telemetry_lbl.config(
                text=f"{frame_w}×{frame_h} · {self._ema_render_ms:.1f} ms"
            )

    def _poll_frames(self) -> None:
        """Poll latest unseen frame with adaptive pacing based on chat activity."""
        if not self.winfo_exists():
            return

        fid, frame_ts, latest_frame = self.camera.get_latest()
        if latest_frame is not None and fid != self._last_rendered_fid:
            self._last_rendered_fid = fid
            self._render_bgr_frame(latest_frame, frame_ts)
            if self._on_frame_rendered is not None:
                self._on_frame_rendered(latest_frame)
            self._pulse_phase = (self._pulse_phase + 1) % 24
            dot_color = PALETTE["brand_orange"] if self._pulse_phase < 14 else "#FDBA74"
            self.dot_canvas.itemconfig(self.dot_id, fill=dot_color)

        chat_busy = self._is_chat_active() if self._is_chat_active is not None else False
        next_delay = BUSY_POLL_MS if chat_busy else IDLE_POLL_MS
        self.after(next_delay, self._poll_frames)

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


class SnapshotConsolePopup(tk.Toplevel):
    """Non-intrusive floating pop-up window hosting CameraControlConsole."""

    def __init__(
        self,
        parent: tk.Misc,
        on_action: Optional[Callable[[str, bool], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.title("Camera / 摄像头 — Snapshot Console")
        self.geometry("432x720")
        self.minsize(400, 660)
        self.configure(bg="#09090B")

        self.console = CameraControlConsole(
            self,
            title="Camera 1 / 摄像头",
            on_action=on_action,
        )
        self.console.pack(fill="both", expand=True, padx=14, pady=14)
        self.update_idletasks()


class UnifiedWorkspaceApp(tk.Tk):
    """Top-level window hosting LlamaChatPanel + Main Video Stage + Pop-Up Snapshot Console."""

    def __init__(self) -> None:
        super().__init__()
        self.title("Llama VLM / 相机 — Unified Workspace")
        self.geometry("1280x740")
        self.minsize(780, 520)
        self.configure(bg=PALETTE["divider"])
        self._last_typing_ts = 0.0
        self._console_popup: Optional[SnapshotConsolePopup] = None
        self._motion_proc: Optional[subprocess.Popen] = None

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

        # Left Pane: LlamaChatPanel from moondream-poc.py
        self.chat_panel = LlamaChatPanel(self.splitter)
        self.chat_panel.input_box.bind("<KeyPress>", self._on_chat_keypress, add="+")
        self._bind_popup_trigger()

        # Right Pane: Live CameraStreamer Stage with adaptive FPS pacing
        self.video_panel = VideoStagePanel(
            self.splitter,
            camera_source=CAMERA_SOURCE,
            is_chat_active=self._is_chat_active,
            on_frame_rendered=self._forward_frame_to_popup,
        )

        self.splitter.add(self.chat_panel, minsize=340, width=440)
        self.splitter.add(self.video_panel, minsize=400)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _bind_popup_trigger(self) -> None:
        """Bind the top-left '‹' arrow next to the Base44 orange icon to open the pop-up."""
        header = self.chat_panel.grid_slaves(row=0, column=0)[0]
        children = header.winfo_children()
        if children:
            arrow_lbl = children[0]
            arrow_lbl.configure(cursor="arrow")
            arrow_lbl.bind("<Button-1>", lambda _e: self.open_snapshot_popup())

    def open_snapshot_popup(self) -> None:
        """Open (or lift if already open) the standalone CameraControlConsole pop-up."""
        if self._console_popup is not None and self._console_popup.winfo_exists():
            self._console_popup.lift()
            self._console_popup.focus_set()
        else:
            self._console_popup = SnapshotConsolePopup(
                self,
                on_action=self._on_console_action,
            )
            px = self.winfo_rootx() + 24
            py = self.winfo_rooty() + 44
            self._console_popup.geometry(f"+{px}+{py}")

        # Sync Motion Detection tile state if MotionWorker-poc is already running
        motion_running = self._motion_proc is not None and self._motion_proc.poll() is None
        if "motion" in self._console_popup.console.tiles:
            self._console_popup.console.tiles["motion"].set_active(motion_running)

        # Ensure the shared CameraStreamer is running so live video appears immediately
        if not self.video_panel.camera.is_alive():
            self.video_panel.connect()
        else:
            _fid, _ts, frame = self.video_panel.camera.get_latest()
            if frame is not None:
                self._console_popup.console.update_frame(frame)

    def _forward_frame_to_popup(self, bgr_frame) -> None:
        """Mirror live camera frames into the pop-up console only while it is open."""
        if self._console_popup is not None and self._console_popup.winfo_exists():
            self._console_popup.console.update_frame(bgr_frame)

    def _on_console_action(self, action: str, state: bool) -> None:
        print(f"[SnapshotPopup] {action} -> {state}")
        if action == "motion":
            self._toggle_motion_worker(state)

    def _toggle_motion_worker(self, enable: bool) -> None:
        """Launch or stop MotionWorker-poc in its own isolated process."""
        if enable:
            if self._motion_proc is not None and self._motion_proc.poll() is None:
                return
            script_path = _resolve_motion_poc_path()
            if script_path is None:
                if self._console_popup is not None and self._console_popup.winfo_exists():
                    self._console_popup.console.show_toast("MOTION POC NOT FOUND")
                    self._console_popup.console.tiles["motion"].set_active(False)
                print("[Workspace] Could not find MotionWorker-poc / motion-poc script.")
                return
            self._motion_proc = subprocess.Popen(
                [sys.executable, str(script_path)],
                cwd=str(script_path.parent),
            )
            print(f"[Workspace] Launched {script_path.name} (PID {self._motion_proc.pid})")
        else:
            self._stop_motion_worker()

    def _stop_motion_worker(self) -> None:
        if self._motion_proc is not None and self._motion_proc.poll() is None:
            self._motion_proc.terminate()
            try:
                self._motion_proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._motion_proc.kill()
        self._motion_proc = None

    def _on_chat_keypress(self, _event: tk.Event) -> None:
        self._last_typing_ts = time.monotonic()

    def _is_chat_active(self) -> bool:
        return self.chat_panel._is_busy or (
            (time.monotonic() - self._last_typing_ts) < TYPING_HOLD_SEC
        )

    def _on_close(self) -> None:
        self._stop_motion_worker()
        if self._console_popup is not None and self._console_popup.winfo_exists():
            self._console_popup.destroy()
        self.video_panel.stop_camera()
        self.destroy()


if __name__ == "__main__":
    app = UnifiedWorkspaceApp()
    app.mainloop()
