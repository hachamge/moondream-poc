"""Unified split-workspace combining chat, live camera, and console."""
import importlib.util
import json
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
from ui.Tokens import (
    PALETTE,
    paint_vertical_gradient,
    rounded_poly_points,
    stadium_poly_points,
)

ROOT_DIR = Path(__file__).resolve().parent


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


_chat_mod = _load_mod("moondream_poc", ROOT_DIR / "moondream-poc.py")
_snap_mod = _load_mod(
    "snapshot_poc",
    ROOT_DIR / "SnapshotWorkstation-poc" / "snapshot-poc.py",
)
_selector_mod = _load_mod(
    "selector_poc", ROOT_DIR / "ui" / "SelectorWorker-poc.py"
)
CleanDropdown = _selector_mod.CleanDropdown

LlamaChatPanel = _chat_mod.LlamaChatPanel
CameraControlConsole = _snap_mod.CameraControlConsole

IDLE_POLL_MS = 42
BUSY_POLL_MS = 100
TYPING_HOLD_SEC = 0.6


def _load_cameras() -> list[dict]:
    path = ROOT_DIR / "cameras.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    return cfg["cameras"]


def _resolve_motion_poc_path() -> Optional[Path]:
    candidates = (
        "MotionWorker-poc/MotionWorker-poc.py",
        "MotionWorker-poc/motion-poc.py",
        "MotionWorkstation-poc/MotionWorker-poc.py",
        "MotionWorkstation-poc/motion-poc.py",
        "MotionWorker-poc.py",
        "motion-poc.py",
    )
    for rel in candidates:
        path = ROOT_DIR / rel
        if path.is_file():
            return path
    return None


class CanvasPillButton(tk.Canvas):
    """macOS-proof stadium-pill button drawn directly on Canvas."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command: Callable[[], None],
        fill: str,
        hover_fill: str,
        text_color: str,
        border_color: str = "",
        disabled_fill: str = PALETTE["user_fill"],
        disabled_text: str = PALETTE["text_muted"],
        disabled_border: str = PALETTE["user_border"],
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
            cursor="hand2",
        )
        self._command = command
        self._colors = (
            fill,
            hover_fill,
            text_color,
            border_color or fill,
            disabled_fill,
            disabled_text,
            disabled_border,
        )
        self._state = state
        self._hovered = False

        self._text_id = self.create_text(
            0,
            height / 2.0,
            text=text,
            font=("Helvetica", 12, "bold"),
            fill=text_color,
        )
        bbox = self.bbox(self._text_id) or (0, 0, 80, 16)
        width = max(88, (bbox[2] - bbox[0]) + pad_x * 2)
        self.configure(width=width)

        pts = stadium_poly_points(1, 1, width - 1, height - 1)
        self._pill_id = self.create_polygon(
            pts, fill=fill, outline=border_color or fill, width=1
        )
        self.coords(self._text_id, width / 2.0, height / 2.0)
        self.tag_raise(self._text_id)

        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._on_click)
        self._paint()

    def _on_click(self, _event: tk.Event) -> None:
        if self._state == "normal":
            self._command()

    def set_state(self, state: str) -> None:
        self._state = state
        if state != "normal":
            self._hovered = False
        self._paint()

    def _set_hover(self, val: bool) -> None:
        if self._state == "normal":
            self._hovered = val
            self._paint()

    def _paint(self) -> None:
        fill, hover, fg, border, d_fill, d_fg, d_border = self._colors
        if self._state == "normal":
            bg = hover if self._hovered else fill
            edge = hover if self._hovered else border
            self.itemconfig(self._pill_id, fill=bg, outline=edge)
            self.itemconfig(self._text_id, fill=fg)
        else:
            self.itemconfig(self._pill_id, fill=d_fill, outline=d_border)
            self.itemconfig(self._text_id, fill=d_fg)


class VideoStagePanel(tk.Frame):
    """Right-hand live video stage with CleanDropdown camera switcher."""

    def __init__(
        self,
        master: tk.Misc,
        camera_options: list[dict],
        is_chat_active: Optional[Callable[[], bool]] = None,
        on_frame_rendered: Optional[Callable[[object], None]] = None,
        on_camera_changed: Optional[Callable[[dict], None]] = None,
        **kwargs,
    ) -> None:
        super().__init__(master, bg=PALETTE["bg_top"], **kwargs)
        self.selected_camera = camera_options[0]
        self.camera_source = self.selected_camera["source"]
        self._is_chat_active = is_chat_active
        self._on_frame_rendered = on_frame_rendered
        self._on_camera_changed = on_camera_changed

        self.messages: "queue.Queue" = queue.Queue()
        self.last_error: Optional[str] = None
        self._current_photo: Optional[ImageTk.PhotoImage] = None
        self._is_streaming = False
        self._closing = False
        self._pulse_phase = 0
        self._last_rendered_fid = 0
        self._stage_box = (20.0, 8.0, 420.0, 420.0)
        self._ema_render_ms = 0.0
        self._frame_poll_id: Optional[str] = None
        self._msg_poll_id: Optional[str] = None
        self.camera = CameraStreamer(self.camera_source, None, self.messages)

        self._build_layout(camera_options)
        self.stage.bind("<Configure>", self._on_resize)
        self._frame_poll_id = self.after(IDLE_POLL_MS, self._poll_frames)
        self._msg_poll_id = self.after(100, self._poll_messages)

    def _build_layout(self, camera_options: list[dict]) -> None:
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)

        header = tk.Frame(
            self, bg=PALETTE["bg_top"], height=64, padx=22, pady=12
        )
        header.grid(row=0, column=0, sticky="ew")
        header.pack_propagate(False)

        self.dot_canvas = tk.Canvas(
            header,
            width=14,
            height=14,
            bg=PALETTE["bg_top"],
            highlightthickness=0,
            bd=0,
        )
        self.dot_canvas.pack(side="left", padx=(0, 10))
        self.dot_id = self.dot_canvas.create_oval(
            2, 2, 12, 12, fill=PALETTE["text_muted"], outline=""
        )

        self.camera_selector = CleanDropdown(
            header,
            options=camera_options,
            selected_id=self.selected_camera["id"],
            width=270,
            on_change=self._handle_camera_selected,
        )
        self.camera_selector.pack(side="left")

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
            fill=PALETTE["card_white"],
            hover_fill="#FEE2E2",
            text_color="#DC2626",
            border_color="#FECACA",
            state="disabled",
        )
        self.disconnect_btn.pack(side="right")

        self.connect_btn = CanvasPillButton(
            header,
            text="Connect / 连接",
            command=self.connect,
            fill=PALETTE["btn_dark"],
            hover_fill=PALETTE["btn_hover"],
            text_color=PALETTE["card_white"],
            disabled_fill=PALETTE["user_border"],
            disabled_text=PALETTE["text_time"],
            disabled_border=PALETTE["divider"],
        )
        self.connect_btn.pack(side="right", padx=(0, 10))

        self.stage = tk.Canvas(
            self, bg=PALETTE["bg_top"], highlightthickness=0, bd=0
        )
        self.stage.grid(row=1, column=0, sticky="nsew")

        self.frame_bg_id = self.stage.create_polygon(
            [0, 0, 10, 0, 10, 10, 0, 10],
            smooth=True,
            fill=PALETTE["text_primary"],
            outline=PALETTE["card_border"],
            width=1,
        )
        self.video_img_id = self.stage.create_image(0, 0, anchor="center")
        self.status_text_id = self.stage.create_text(
            0,
            0,
            text="Click Connect / 连接 to start camera feed",
            font=PALETTE["font_input"],
            fill=PALETTE["text_muted"],
        )

    def _handle_camera_selected(self, item: dict) -> None:
        if item["id"] == self.selected_camera["id"]:
            return
        was_running = self.camera.is_alive() or self._is_streaming
        self.selected_camera = item
        self.camera_source = item["source"]

        if self.camera.is_alive():
            self.camera.stop()
            self._join_camera_thread()

        self._is_streaming = False
        self.last_error = None
        self._last_rendered_fid = 0
        self._ema_render_ms = 0.0
        self.dot_canvas.itemconfig(self.dot_id, fill=PALETTE["text_muted"])
        self.camera = CameraStreamer(self.camera_source, None, self.messages)

        if was_running:
            self.connect()
        else:
            self.connect_btn.set_state("normal")
            self.disconnect_btn.set_state("disabled")
            self._show_status(
                f"Ready: {item['label']}\n\nClick Connect / 连接 to start."
            )

        if self._on_camera_changed:
            self._on_camera_changed(item)

    def _join_camera_thread(self, timeout: float = 1.5) -> None:
        worker = getattr(self.camera, "_thread", None) or getattr(
            self.camera, "thread", None
        )
        if worker is not None and worker.is_alive():
            worker.join(timeout=timeout)

    def _on_resize(self, _event: Optional[tk.Event] = None) -> None:
        w = max(240, self.stage.winfo_width())
        h = max(240, self.stage.winfo_height())
        paint_vertical_gradient(self.stage, w, h, tag="stage_bg")

        x0, y0, x1, y1 = 20.0, 8.0, float(w - 20), float(h - 22)
        self._stage_box = (x0, y0, x1, y1)
        pts = rounded_poly_points(x0, y0, x1, y1, 16)
        self.stage.coords(self.frame_bg_id, *pts)

        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        self.stage.coords(self.video_img_id, cx, cy)
        self.stage.coords(self.status_text_id, cx, cy)

    def connect(self) -> None:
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
        self.disconnect_btn.set_state("disabled")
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
        self._join_camera_thread(timeout=1.5)
        self.stage.itemconfig(self.video_img_id, image="")
        self._current_photo = None

    def _show_status(self, message: str) -> None:
        self._current_photo = None
        self.telemetry_lbl.config(text="")
        self.stage.itemconfig(self.video_img_id, image="")
        self.stage.itemconfig(
            self.status_text_id, text=message, state="normal"
        )

    def _render_bgr_frame(self, frame, capture_ts: float) -> None:
        x0, y0, x1, y1 = self._stage_box
        tw = max(1, int((x1 - x0) - 8))
        th = max(1, int((y1 - y0) - 8))
        fh, fw = frame.shape[:2]

        if fw / float(fh) > tw / float(th):
            cw = max(1, int(round(fh * (tw / float(th)))))
            offset = (fw - cw) // 2
            cropped = frame[:, offset : offset + cw]
        else:
            ch = max(1, int(round(fw / (tw / float(th)))))
            offset = (fh - ch) // 2
            cropped = frame[offset : offset + ch, :]

        resized = cv2.resize(
            cropped, (tw, th), interpolation=cv2.INTER_LINEAR
        )
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        self._current_photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.stage.itemconfig(self.status_text_id, state="hidden")
        self.stage.itemconfig(self.video_img_id, image=self._current_photo)
        self._is_streaming = True

        ms = (time.monotonic() - capture_ts) * 1000.0
        if self._ema_render_ms == 0.0:
            self._ema_render_ms = ms
        else:
            self._ema_render_ms = self._ema_render_ms * 0.8 + ms * 0.2

        if self._pulse_phase % 8 == 0:
            self.telemetry_lbl.config(
                text=f"{fw}×{fh} · {self._ema_render_ms:.1f} ms"
            )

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
            dot_color = (
                PALETTE["brand_orange"] if self._pulse_phase < 14 else "#FDBA74"
            )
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
                    self.dot_canvas.itemconfig(
                        self.dot_id, fill=PALETTE["text_muted"]
                    )
                    self._show_status(msg)
                elif kind == "stopped":
                    self._is_streaming = False
                    self.connect_btn.set_state("normal")
                    self.disconnect_btn.set_state("disabled")
                    self.dot_canvas.itemconfig(
                        self.dot_id, fill=PALETTE["text_muted"]
                    )
                    if self.last_error is None:
                        self._show_status(
                            "Disconnected / 已断开\n\n"
                            "Click Connect / 连接 to start."
                        )
        except queue.Empty:
            pass
        self._msg_poll_id = self.after(100, self._poll_messages)


class SnapshotConsolePopup(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        camera_title: str,
        on_action: Optional[Callable[[str, bool], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.title(f"{camera_title} — Snapshot Console")
        self.geometry("432x720")
        self.minsize(400, 660)
        self.configure(bg="#09090B")
        self.console = CameraControlConsole(
            self, title=camera_title, on_action=on_action
        )
        self.console.pack(fill="both", expand=True, padx=14, pady=14)


class UnifiedWorkspaceApp(tk.Tk):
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

        self.chat_panel = LlamaChatPanel(self.splitter)
        self.chat_panel.input_box.bind(
            "<KeyPress>", self._on_chat_keypress, add="+"
        )
        self._bind_popup_trigger()

        self.video_panel = VideoStagePanel(
            self.splitter,
            camera_options=_load_cameras(),
            is_chat_active=self._is_chat_active,
            on_frame_rendered=self._forward_frame_to_popup,
            on_camera_changed=self._on_camera_changed,
        )

        self.splitter.add(self.chat_panel, minsize=340, width=440)
        self.splitter.add(self.video_panel, minsize=400)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _bind_popup_trigger(self) -> None:
        header = self.chat_panel.grid_slaves(row=0, column=0)[0]
        children = header.winfo_children()
        if children:
            children[0].bind("<Button-1>", lambda _e: self.open_snapshot_popup())

    def _on_chat_keypress(self, _event: tk.Event) -> None:
        self._last_typing_ts = time.monotonic()

    def _is_chat_active(self) -> bool:
        typing = (time.monotonic() - self._last_typing_ts) < TYPING_HOLD_SEC
        return self.chat_panel._is_busy or typing

    def _forward_frame_to_popup(self, frame) -> None:
        if self._console_popup and self._console_popup.winfo_exists():
            self._console_popup.console.update_frame(frame)

    def _on_camera_changed(self, item: dict) -> None:
        if self._console_popup and self._console_popup.winfo_exists():
            self._console_popup.title(f"{item['label']} — Snapshot Console")

    def open_snapshot_popup(self) -> None:
        if self._console_popup and self._console_popup.winfo_exists():
            self._console_popup.lift()
            self._console_popup.focus_set()
        else:
            cam_label = self.video_panel.selected_camera["label"]
            self._console_popup = SnapshotConsolePopup(
                self, cam_label, self._on_console_action
            )
            px = self.winfo_rootx() + 24
            py = self.winfo_rooty() + 44
            self._console_popup.geometry(f"+{px}+{py}")

        running = (
            self._motion_proc is not None and self._motion_proc.poll() is None
        )
        tiles = self._console_popup.console.tiles
        if "motion" in tiles:
            tiles["motion"].set_active(running)

        if not self.video_panel.camera.is_alive():
            self.video_panel.connect()
        else:
            _, _, frame = self.video_panel.camera.get_latest()
            if frame is not None:
                self._console_popup.console.update_frame(frame)

    def _on_console_action(self, action: str, state: bool) -> None:
        if action != "motion":
            return
        if state:
            if self._motion_proc and self._motion_proc.poll() is None:
                return
            script = _resolve_motion_poc_path()
            if script is None:
                if self._console_popup and self._console_popup.winfo_exists():
                    self._console_popup.console.show_toast(
                        "MOTION POC NOT FOUND"
                    )
                    self._console_popup.console.tiles["motion"].set_active(
                        False
                    )
                return
            self._motion_proc = subprocess.Popen(
                [sys.executable, str(script)], cwd=str(script.parent)
            )
        else:
            self._stop_motion_worker()

    def _stop_motion_worker(self) -> None:
        if self._motion_proc and self._motion_proc.poll() is None:
            self._motion_proc.terminate()
            try:
                self._motion_proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._motion_proc.kill()
        self._motion_proc = None

    def _on_close(self) -> None:
        self._stop_motion_worker()
        if self._console_popup and self._console_popup.winfo_exists():
            self._console_popup.destroy()
            self._console_popup = None
        self.video_panel.stop_camera()
        self.update_idletasks()
        self.quit()
        self.destroy()


if __name__ == "__main__":
    UnifiedWorkspaceApp().mainloop()
