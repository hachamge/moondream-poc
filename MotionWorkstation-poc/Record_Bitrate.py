"""Standalone recording engine + minimal Play/Pause pop-up player for motion events."""

from collections import deque
from pathlib import Path
import platform
import sys
import threading
import time
import tkinter as tk
from typing import Callable, Deque, Dict, Optional, Tuple

import cv2
from PIL import Image, ImageTk

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ui.Tokens import PALETTE, stadium_poly_points

IS_MAC = platform.system() == "Darwin"
UI_FONT = "SF Pro Text" if IS_MAC else "Segoe UI"
MONO_FONT = "SF Mono" if IS_MAC else "Consolas"

BG_DARK = "#0E0E10"
BG_BAR = "#16161A"
TRACK_BG = "#27272A"
TRACK_BORDER = "#3F3F46"
ACCENT_GOLD = "#EAB308"
ACCENT_GOLD_HOVER = "#FACC15"
TEXT_LIGHT = "#F4F4F5"
TEXT_MUTED = "#A1A1AA"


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
        bg_surface: str = BG_BAR,
        border_color: str = "",
        disabled_fill: str = "#27272A",
        disabled_text: str = "#71717A",
        disabled_border: str = "#3F3F46",
        height: int = 34,
        pad_x: int = 20,
        min_width: int = 112,
        state: str = "normal",
    ) -> None:
        super().__init__(
            master,
            height=height,
            bg=bg_surface,
            highlightthickness=0,
            bd=0,
            cursor="hand2" if state == "normal" else "arrow",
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
        self._height = height
        self._pad_x = pad_x
        self._min_width = min_width
        self._state = state
        self._hovered = False

        self._text_id = self.create_text(
            0,
            height / 2.0,
            text=text,
            font=(UI_FONT, 12, "bold"),
            fill=text_color,
        )
        self._pill_id = self.create_polygon(
            [0, 0, 10, 0, 10, 10, 0, 10],
            fill=fill,
            outline=border_color or fill,
            width=1,
        )
        self.tag_raise(self._text_id)
        self._resize_to_text()

        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._on_click)
        self._paint()

    def _resize_to_text(self) -> None:
        bbox = self.bbox(self._text_id) or (0, 0, 80, 16)
        width = max(self._min_width, (bbox[2] - bbox[0]) + self._pad_x * 2)
        self.configure(width=width)
        pts = stadium_poly_points(1, 1, width - 1, self._height - 1)
        self.coords(self._pill_id, *pts)
        self.coords(self._text_id, width / 2.0, self._height / 2.0)

    def set_text(self, text: str) -> None:
        self.itemconfig(self._text_id, text=text)
        self._resize_to_text()

    def set_colors(
        self,
        fill: str,
        hover_fill: str,
        text_color: str,
        border_color: str = "",
    ) -> None:
        _, _, _, _, d_fill, d_fg, d_border = self._colors
        self._colors = (
            fill,
            hover_fill,
            text_color,
            border_color or fill,
            d_fill,
            d_fg,
            d_border,
        )
        self._paint()

    def _on_click(self, _event: tk.Event) -> None:
        if self._state == "normal":
            self._command()

    def set_state(self, state: str) -> None:
        self._state = state
        self.configure(cursor="hand2" if state == "normal" else "arrow")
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


class PillScrubBar(tk.Canvas):
    """Sleek interactive pill progress & scrub bar without elapsed time text."""

    def __init__(
        self,
        master: tk.Misc,
        on_seek: Callable[[float], None],
        height: int = 34,
    ) -> None:
        super().__init__(
            master,
            height=height,
            bg=BG_BAR,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._on_seek = on_seek
        self._ratio = 0.0
        self._hovered = False

        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._handle_pointer)
        self.bind("<B1-Motion>", self._handle_pointer)

    def _set_hover(self, val: bool) -> None:
        self._hovered = val
        self._redraw()

    def _handle_pointer(self, event: tk.Event) -> None:
        w = max(40, self.winfo_width())
        pad = 14.0
        usable = max(1.0, w - pad * 2)
        ratio = max(0.0, min(1.0, (event.x - pad) / usable))
        self._ratio = ratio
        self._redraw()
        self._on_seek(ratio)

    def update_progress(self, ratio: float) -> None:
        self._ratio = max(0.0, min(1.0, ratio))
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        w = max(80, self.winfo_width())
        h = max(24, self.winfo_height())
        cy = h / 2.0

        # Outer subtle pill capsule
        outer_pts = stadium_poly_points(1, 1, w - 1, h - 1)
        self.create_polygon(
            outer_pts,
            fill="#1C1C21",
            outline=TRACK_BORDER if self._hovered else "#27272A",
            width=1,
        )

        # Full-width progress track inside pill
        tx0 = 14.0
        tx1 = max(tx0 + 24.0, float(w) - 14.0)
        track_h = 6.0 if self._hovered else 4.0
        ty0 = cy - track_h / 2.0
        ty1 = cy + track_h / 2.0

        track_pts = stadium_poly_points(tx0, ty0, tx1, ty1)
        self.create_polygon(track_pts, fill=TRACK_BG, outline="")

        fill_x = tx0 + (tx1 - tx0) * self._ratio
        if fill_x > tx0 + 2.0:
            fill_pts = stadium_poly_points(tx0, ty0, fill_x, ty1)
            self.create_polygon(fill_pts, fill=ACCENT_GOLD, outline="")

        # Scrubber thumb dot
        r = 5.5 if self._hovered else 4.0
        self.create_oval(
            fill_x - r,
            cy - r,
            fill_x + r,
            cy + r,
            fill=ACCENT_GOLD_HOVER if self._hovered else ACCENT_GOLD,
            outline="#09090B",
            width=1.2,
        )


class MotionClipRecorder:
    """Thread-safe clip recorder with pre-roll buffer and real-time FPS tracking."""

    def __init__(
        self,
        output_dir: Path,
        fps: float = 25.0,
        pre_roll_sec: float = 1.5,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.default_fps = max(5.0, float(fps))

        self._lock = threading.Lock()
        self._preroll: Deque[Tuple[float, object]] = deque(
            maxlen=max(10, int(self.default_fps * pre_roll_sec))
        )
        self._active_writers: Dict[str, cv2.VideoWriter] = {}
        self._clip_paths: Dict[str, str] = {}

    def _estimate_stream_fps(self) -> float:
        if len(self._preroll) < 4:
            return self.default_fps
        dt = self._preroll[-1][0] - self._preroll[0][0]
        if dt <= 0.05:
            return self.default_fps
        measured = (len(self._preroll) - 1) / dt
        return max(8.0, min(60.0, measured))

    def push_frame(self, timestamp: float, bgr_frame) -> None:
        """Feed every incoming camera frame into pre-roll and active event writers."""
        if bgr_frame is None:
            return
        frame_copy = bgr_frame.copy()
        with self._lock:
            self._preroll.append((timestamp, frame_copy))
            for writer in list(self._active_writers.values()):
                writer.write(frame_copy)

    def start_clip(self, short_id: str, frame=None) -> str:
        """Open a new MP4 writer for short_id and flush buffered pre-roll frames."""
        with self._lock:
            if short_id in self._active_writers:
                return self._clip_paths[short_id]

            sample = frame
            if sample is None and self._preroll:
                sample = self._preroll[-1][1]
            if sample is None:
                return ""

            h, w = sample.shape[:2]
            out_path = str(self.output_dir / f"motion_{short_id}.mp4")
            write_fps = self._estimate_stream_fps()

            writer = self._open_writer(out_path, w, h, write_fps)
            if writer is None:
                return ""

            self._active_writers[short_id] = writer
            self._clip_paths[short_id] = out_path

            for _ts, buffered in self._preroll:
                writer.write(buffered)

            return out_path

    def stop_clip(self, short_id: str) -> Optional[str]:
        """Finalize and close the MP4 writer when motion ends."""
        with self._lock:
            writer = self._active_writers.pop(short_id, None)
            if writer is not None:
                writer.release()
            return self._clip_paths.get(short_id)

    def get_clip_path(self, short_id: str) -> Optional[str]:
        with self._lock:
            return self._clip_paths.get(short_id)

    def is_recording(self, short_id: str) -> bool:
        with self._lock:
            return short_id in self._active_writers

    def shutdown(self) -> None:
        """Release all open video writers cleanly on app exit."""
        with self._lock:
            for writer in self._active_writers.values():
                writer.release()
            self._active_writers.clear()

    def _open_writer(
        self, path: str, width: int, height: int, fps: float
    ) -> Optional[cv2.VideoWriter]:
        for fourcc_str in ("avc1", "mp4v"):
            fourcc = cv2.VideoWriter_fourcc(*fourcc_str)
            writer = cv2.VideoWriter(path, fourcc, fps, (width, height))
            if writer.isOpened():
                return writer
            writer.release()
        return None


class EventVideoPopup(tk.Toplevel):
    """Minimalist pop-up video player that plays once, pauses cleanly at end, and supports scrubbing."""

    def __init__(
        self,
        parent: tk.Misc,
        short_id: str,
        video_path: Optional[str],
        is_still_recording: bool = False,
    ) -> None:
        super().__init__(parent)
        self.video_path = video_path
        self.is_still_recording = is_still_recording

        self.title("Motion Playback / 移动侦测回放")
        self.geometry("840x540")
        self.minsize(560, 380)
        self.configure(bg=BG_DARK)

        self._cap: Optional[cv2.VideoCapture] = None
        self._playing = True
        self._fps = 25.0
        self._total_frames = 0
        self._current_idx = 0
        self._current_bgr = None
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._after_id: Optional[str] = None
        self._play_anchor_wall = 0.0
        self._play_anchor_frame = 0

        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<space>", lambda _e: self.toggle_play())
        self.bind("<Escape>", lambda _e: self._on_close())

        self._open_video()
        self.focus_set()

    def _build_ui(self) -> None:
        # Main video stage
        self.canvas = tk.Canvas(self, bg="#09090B", highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=14, pady=(14, 10))
        self.img_id = self.canvas.create_image(0, 0, anchor="center")
        self.status_id = self.canvas.create_text(
            400,
            220,
            text="",
            fill=TEXT_MUTED,
            font=(UI_FONT, 13, "bold"),
            justify="center",
        )
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<Button-1>", lambda _e: self.toggle_play())

        # Bottom transport bar: Pause/Play pill + full-width interactive scrub pill
        bar = tk.Frame(self, bg=BG_BAR, height=58, padx=16)
        bar.grid(row=1, column=0, sticky="ew")
        bar.grid_propagate(False)

        self.play_btn = CanvasPillButton(
            bar,
            text="Pause / 暂停",
            command=self.toggle_play,
            fill=ACCENT_GOLD,
            hover_fill=ACCENT_GOLD_HOVER,
            text_color="#09090B",
            bg_surface=BG_BAR,
            height=34,
            pad_x=22,
            min_width=136,
        )
        self.play_btn.pack(side="left", pady=12)

        self.scrub_bar = PillScrubBar(bar, on_seek=self._seek_to_ratio, height=34)
        self.scrub_bar.pack(side="left", fill="x", expand=True, padx=(12, 0), pady=12)

    def _open_video(self) -> None:
        if self.is_still_recording:
            self._set_message(
                "Event is currently recording.\nClick the row again once Status turns Closed."
            )
            self._set_button_paused()
            self.play_btn.set_state("disabled")
            self._playing = False
            return

        if not self.video_path or not Path(self.video_path).exists():
            self._set_message("No video clip found for this event.")
            self._set_button_paused()
            self.play_btn.set_state("disabled")
            self._playing = False
            return

        cap = cv2.VideoCapture(self.video_path)
        if not cap.isOpened():
            self._set_message("Unable to open video clip.")
            self._set_button_paused()
            self.play_btn.set_state("disabled")
            self._playing = False
            return

        self._cap = cap
        fps = cap.get(cv2.CAP_PROP_FPS)
        self._fps = fps if fps and 5.0 <= fps <= 120.0 else 25.0
        self._total_frames = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))

        self._reset_clock_anchor(0)
        self._step_frame()

    def _reset_clock_anchor(self, frame_idx: int) -> None:
        self._play_anchor_wall = time.monotonic()
        self._play_anchor_frame = frame_idx

    def _set_button_playing(self) -> None:
        self.play_btn.set_text("Pause / 暂停")
        self.play_btn.set_colors(
            fill=ACCENT_GOLD,
            hover_fill=ACCENT_GOLD_HOVER,
            text_color="#09090B",
        )

    def _set_button_paused(self) -> None:
        self.play_btn.set_text("Play / 播放")
        self.play_btn.set_colors(
            fill=PALETTE["card_white"],
            hover_fill="#E4E4E7",
            text_color="#09090B",
        )

    def _seek_to_ratio(self, ratio: float) -> None:
        if self._cap is None or self._total_frames <= 1:
            return
        target = int(round(ratio * (self._total_frames - 1)))
        target = max(0, min(self._total_frames - 1, target))

        self._cap.set(cv2.CAP_PROP_POS_FRAMES, target)
        ok, frame = self._cap.read()
        if ok:
            self._current_idx = target + 1
            self._current_bgr = frame
            self._render_frame(frame)
            self._update_scrub()
            self._reset_clock_anchor(self._current_idx)

    def _set_message(self, msg: str) -> None:
        cw = max(200, self.canvas.winfo_width())
        ch = max(150, self.canvas.winfo_height())
        self.canvas.coords(self.status_id, cw // 2, ch // 2)
        self.canvas.itemconfig(self.status_id, text=msg)

    def toggle_play(self) -> None:
        if self._cap is None:
            return
        if self._playing:
            self._playing = False
            self._set_button_paused()
            if self._after_id:
                self.after_cancel(self._after_id)
                self._after_id = None
        else:
            self._playing = True
            self._set_button_playing()
            if self._current_idx >= self._total_frames:
                self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                self._current_idx = 0
            self._reset_clock_anchor(self._current_idx)
            self._step_frame()

    def _finish_playback(self) -> None:
        """Stop cleanly on the final frame so the clip does not auto-restart."""
        self._playing = False
        self._current_idx = self._total_frames
        if self._after_id:
            self.after_cancel(self._after_id)
            self._after_id = None
        self.scrub_bar.update_progress(1.0)
        self._set_button_paused()

    def _step_frame(self) -> None:
        if not self.winfo_exists() or not self._playing or self._cap is None:
            return

        elapsed = time.monotonic() - self._play_anchor_wall
        target_idx = self._play_anchor_frame + int(elapsed * self._fps)

        if target_idx < self._current_idx:
            wait_ms = max(
                4,
                int(
                    ((self._current_idx - self._play_anchor_frame) / self._fps - elapsed)
                    * 1000
                ),
            )
            self._after_id = self.after(wait_ms, self._step_frame)
            return

        while self._current_idx < target_idx:
            if not self._cap.grab():
                self._finish_playback()
                return
            self._current_idx += 1

        ok, frame = self._cap.read()
        if not ok:
            self._finish_playback()
            return

        self._current_idx += 1
        self._current_bgr = frame
        self._render_frame(frame)
        self._update_scrub()

        if self._current_idx >= self._total_frames:
            self._finish_playback()
            return

        next_frame_time = self._play_anchor_wall + (
            (self._current_idx - self._play_anchor_frame) / self._fps
        )
        delay_ms = max(4, int((next_frame_time - time.monotonic()) * 1000))
        self._after_id = self.after(delay_ms, self._step_frame)

    def _render_frame(self, bgr_frame) -> None:
        cw = max(160, self.canvas.winfo_width())
        ch = max(120, self.canvas.winfo_height())
        fh, fw = bgr_frame.shape[:2]

        scale = min(cw / float(fw), ch / float(fh))
        nw = max(1, int(fw * scale))
        nh = max(1, int(fh * scale))

        resized = cv2.resize(bgr_frame, (nw, nh), interpolation=cv2.INTER_NEAREST)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.canvas.coords(self.img_id, cw // 2, ch // 2)
        self.canvas.itemconfig(self.img_id, image=self._photo)
        self.canvas.itemconfig(self.status_id, text="")

    def _on_resize(self, _event: tk.Event) -> None:
        if self._current_bgr is not None:
            self._render_frame(self._current_bgr)
        elif self.canvas.itemcget(self.status_id, "text"):
            self._set_message(self.canvas.itemcget(self.status_id, "text"))

    def _update_scrub(self) -> None:
        clamped = min(self._current_idx, self._total_frames)
        ratio = clamped / float(max(1, self._total_frames))
        self.scrub_bar.update_progress(ratio)

    def _on_close(self) -> None:
        self._playing = False
        if self._after_id:
            self.after_cancel(self._after_id)
            self._after_id = None
        if self._cap is not None:
            self._cap.release()
            self._cap = None
        self.destroy()
