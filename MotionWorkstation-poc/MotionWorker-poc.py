"""Standalone Tkinter test harness combining CameraStreamer + MotionDetector + Video Clips."""

from datetime import datetime, timezone
import platform
import queue
from pathlib import Path
import sys
import tkinter as tk
from typing import Callable, Dict, List, Optional
import uuid

import cv2
from PIL import Image, ImageTk

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from opencv.CameraStreamer import CameraStreamer
from opencv.MotionDetector import MotionDetector
from Record_Bitrate import EventVideoPopup, MotionClipRecorder

# Swap between webcam (0) or your RTSP sub-stream
# CAMERA_SOURCE = 0
CAMERA_SOURCE = "rtsp://admin:123456@192.168.1.8:554/Streaming/Channels/102"
RECORDINGS_DIR = Path(__file__).resolve().parent / "recordings"

CARD_BORDER = "#D0D7DE"
TOOLBAR_BG = "#F3F4F6"
TOOLBAR_DIVIDER = "#D8DEE4"
GRID_BORDER = "#D8DEE4"
SURFACE_BG = "#FFFFFF"
ROW_HOVER_BG = "#F6F8FA"
TEXT_PRIMARY = "#1F2328"
TEXT_SOLID_BLACK = "#000000"
TEXT_MUTED = "#656D76"

IS_MAC = platform.system() == "Darwin"
UI_FONT = "SF Pro Text" if IS_MAC else "Segoe UI"
MONO_FONT = "SF Mono" if IS_MAC else "Consolas"


def utc_clock_now() -> str:
    """Return clean UTC timestamp (HH:MM:SS.mmmZ) that fits cleanly in table cells."""
    return datetime.now(timezone.utc).strftime("%H:%M:%S.%f")[:-3] + "Z"


class TableEventDetector(MotionDetector):
    """Thin subclass recording clips and pushing short-UUID start/end boundaries into a UI queue."""

    def __init__(
        self,
        event_queue: "queue.Queue[dict]",
        recorder: MotionClipRecorder,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.event_queue = event_queue
        self.recorder = recorder
        self._active_start_mono: Dict[int, float] = {}
        self._event_uuids: Dict[int, str] = {}

    def on_motion_start(self, event_id: int, timestamp: float, frame) -> None:
        short_id = uuid.uuid4().hex[:8]
        self._active_start_mono[event_id] = timestamp
        self._event_uuids[event_id] = short_id
        self.recorder.start_clip(short_id, frame)
        self.event_queue.put(
            {
                "kind": "start",
                "short_id": short_id,
                "start": utc_clock_now(),
            }
        )

    def on_motion_end(self, event_id: int, timestamp: float) -> None:
        start_mono = self._active_start_mono.pop(event_id, timestamp)
        short_id = self._event_uuids.pop(event_id, uuid.uuid4().hex[:8])
        self.recorder.stop_clip(short_id)
        duration = max(0.0, timestamp - start_mono)
        self.event_queue.put(
            {
                "kind": "end",
                "short_id": short_id,
                "end": utc_clock_now(),
                "duration": f"{duration:.2f}s",
            }
        )


class RoundedCardContainer(tk.Canvas):
    """Outer card container with subtle rounded top corners and crisp 1px border."""

    def __init__(self, parent: tk.Widget, radius: int = 8) -> None:
        super().__init__(parent, bg=SURFACE_BG, highlightthickness=0, bd=0)
        self.radius = radius

        self.inner = tk.Frame(self, bg=SURFACE_BG)
        self.inner.rowconfigure(2, weight=1)
        self.inner.columnconfigure(0, weight=1)

        # Toolbar strip (top rounded area)
        self.toolbar = tk.Frame(self.inner, bg=TOOLBAR_BG, padx=18, pady=12)
        self.toolbar.grid(row=0, column=0, sticky="ew")

        tk.Label(
            self.toolbar,
            text="permalink",
            font=(MONO_FONT, 15, "bold"),
            bg=TOOLBAR_BG,
            fg=TEXT_SOLID_BLACK,
        ).pack(side="left")

        tk.Label(
            self.toolbar,
            text="相机 / IP Camera (Channel 102)",
            font=(MONO_FONT, 15, "bold"),
            bg=TOOLBAR_BG,
            fg=TEXT_SOLID_BLACK,
        ).pack(side="left", padx=(24, 0))

        self.cam_status_lbl = tk.Label(
            self.toolbar,
            text="",
            font=(UI_FONT, 11),
            bg=TOOLBAR_BG,
            fg="#CF222E",
        )
        self.cam_status_lbl.pack(side="left", padx=(18, 0))

        # 1px divider separating toolbar from card body
        tk.Frame(self.inner, bg=TOOLBAR_DIVIDER, height=1).grid(row=1, column=0, sticky="ew")

        # Card body with generous white padding framing the table
        self.body = tk.Frame(self.inner, bg=SURFACE_BG, padx=26, pady=24)
        self.body.grid(row=2, column=0, sticky="nsew")
        self.body.rowconfigure(0, weight=1)
        self.body.columnconfigure(0, weight=1)

        self._win_id = self.create_window((1, 1), window=self.inner, anchor="nw")
        self.bind("<Configure>", self._redraw_frame)

    def _redraw_frame(self, event: tk.Event) -> None:
        w = max(20, event.width)
        h = max(20, event.height)
        r = self.radius

        self.itemconfig(self._win_id, width=w - 2, height=h - 2)
        self.delete("card_chrome")

        x0, y0, x1, y1 = 0, 0, w - 1, h - 1
        points = [
            x0, y1,
            x0, y0 + r,
            x0, y0,
            x0 + r, y0,
            x1 - r, y0,
            x1, y0,
            x1, y0 + r,
            x1, y1,
            x0, y1,
        ]
        self.create_line(
            points,
            smooth=True,
            splinesteps=16,
            fill=CARD_BORDER,
            width=1,
            tags="card_chrome",
        )
        self.tag_raise("card_chrome")


class HairlineTable(tk.Frame):
    """GitHub-style markdown table: left edge closed, right edge open, no row lines."""

    HEADERS = (
        "Event ID / 事件编号",
        "Status / 状态",
        "Start / 开始",
        "End / 结束",
        "Duration / 时长",
    )
    COL_WEIGHTS = (2, 2, 2, 2, 2)

    def __init__(
        self,
        parent: tk.Widget,
        on_row_click: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent, bg=SURFACE_BG)
        self.on_row_click = on_row_click
        self._rows: Dict[str, List[tk.Label]] = {}
        self._row_cells: Dict[str, List[tk.Frame]] = {}

        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(self, bg=SURFACE_BG, highlightthickness=0)
        self.scrollbar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar.grid(row=0, column=1, sticky="ns")

        self.grid_box = tk.Frame(self.canvas, bg=GRID_BORDER, bd=0)
        self._window_id = self.canvas.create_window((0, 0), window=self.grid_box, anchor="nw")

        for col_idx, weight in enumerate(self.COL_WEIGHTS):
            self.grid_box.columnconfigure(col_idx, weight=weight, uniform="table_cols")

        self.grid_box.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfig(self._window_id, width=e.width),
        )

        self._build_header()

    def _build_header(self) -> None:
        last_col = len(self.HEADERS) - 1
        for col_idx, title in enumerate(self.HEADERS):
            left_pad = 1 if col_idx == 0 else 0
            right_pad = 1 if col_idx < last_col else 0

            cell = tk.Frame(self.grid_box, bg=SURFACE_BG)
            cell.grid(
                row=0,
                column=col_idx,
                sticky="nsew",
                padx=(left_pad, right_pad),
                pady=(1, 1),
            )
            lbl = tk.Label(
                cell,
                text=title,
                font=(UI_FONT, 13, "bold"),
                bg=SURFACE_BG,
                fg=TEXT_SOLID_BLACK,
                pady=13,
                padx=12,
            )
            lbl.pack(fill="both", expand=True)

    def _bind_row_interactions(self, short_id: str) -> None:
        cells = self._row_cells.get(short_id, [])
        labels = self._rows.get(short_id, [])

        def on_enter(_e) -> None:
            for c, l in zip(cells, labels):
                c.configure(bg=ROW_HOVER_BG)
                l.configure(bg=ROW_HOVER_BG)

        def on_leave(_e) -> None:
            for c, l in zip(cells, labels):
                c.configure(bg=SURFACE_BG)
                l.configure(bg=SURFACE_BG)

        def on_click(_e) -> None:
            if self.on_row_click:
                self.on_row_click(short_id)

        for widget in (*cells, *labels):
            widget.bind("<Enter>", on_enter)
            widget.bind("<Leave>", on_leave)
            widget.bind("<Button-1>", on_click)

    def add_event(self, short_id: str, start_str: str) -> None:
        row_idx = len(self._rows) + 1
        last_col = len(self.HEADERS) - 1
        values = (short_id, "Active", start_str, "—", "—")
        labels: List[tk.Label] = []
        cells: List[tk.Frame] = []

        for col_idx, val in enumerate(values):
            left_pad = 1 if col_idx == 0 else 0
            right_pad = 1 if col_idx < last_col else 0

            cell = tk.Frame(self.grid_box, bg=SURFACE_BG, cursor="hand2")
            cell.grid(
                row=row_idx,
                column=col_idx,
                sticky="nsew",
                padx=(left_pad, right_pad),
                pady=0,
            )
            if col_idx == 0:
                font = (MONO_FONT, 12, "bold")
            elif col_idx in (2, 3):
                font = (MONO_FONT, 12)
            else:
                font = (UI_FONT, 13)

            fg = "#CF222E" if col_idx == 1 else TEXT_PRIMARY
            anchor = "w" if col_idx == 0 else "center"

            lbl = tk.Label(
                cell,
                text=val,
                font=font,
                bg=SURFACE_BG,
                fg=fg,
                pady=12,
                padx=14,
                anchor=anchor,
                cursor="hand2",
            )
            lbl.pack(fill="both", expand=True)
            cells.append(cell)
            labels.append(lbl)

        self._row_cells[short_id] = cells
        self._rows[short_id] = labels
        self._bind_row_interactions(short_id)
        self.update_idletasks()
        self.canvas.yview_moveto(1.0)

    def close_event(self, short_id: str, end_str: str, duration_str: str) -> None:
        labels = self._rows.get(short_id)
        if not labels:
            return
        labels[1].config(text="Closed", fg=TEXT_MUTED)
        labels[3].config(text=end_str)
        labels[4].config(text=duration_str)


class MotionSandboxApp(tk.Tk):
    """Standalone window pairing live camera feed with clickable recorded motion events."""

    def __init__(self, camera_source=CAMERA_SOURCE) -> None:
        super().__init__()
        self.title("Motion Detection Sandbox")
        self.geometry("1340x620")
        self.minsize(1080, 480)
        self.configure(bg=SURFACE_BG)

        self.cam_messages: "queue.Queue" = queue.Queue()
        self.motion_events: "queue.Queue[dict]" = queue.Queue()

        self.recorder = MotionClipRecorder(
            output_dir=RECORDINGS_DIR,
            fps=25.0,
            pre_roll_sec=1.5,
        )
        self.detector = TableEventDetector(
            self.motion_events,
            recorder=self.recorder,
            min_area=250,
            diff_thresh=25,
            cooldown_sec=1.5,
        )
        self.camera = CameraStreamer(
            camera_source,
            None,
            self.cam_messages,
            on_frame=self._on_camera_frame,
        )

        self._last_fid = 0
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._active_popup: Optional[EventVideoPopup] = None

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.camera.start()
        self.after(40, self._tick)

    def _on_camera_frame(self, _fid: int, ts: float, frame) -> None:
        self.recorder.push_frame(ts, frame)
        self.detector.update(frame, ts)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=5, minsize=520)
        self.columnconfigure(1, weight=6, minsize=680)
        self.rowconfigure(0, weight=1)

        # Left: live video canvas
        self.canvas = tk.Canvas(
            self,
            bg="#111827",
            highlightthickness=1,
            highlightbackground=CARD_BORDER,
        )
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(18, 10), pady=18)
        self.img_id = self.canvas.create_image(0, 0, anchor="nw")

        # Right: outer card container with subtle rounded top-left & top-right corners
        self.card = RoundedCardContainer(self, radius=8)
        self.card.grid(row=0, column=1, sticky="nsew", padx=(10, 18), pady=18)

        self.table = HairlineTable(self.card.body, on_row_click=self._open_event_video)
        self.table.grid(row=0, column=0, sticky="nsew")

    def _open_event_video(self, short_id: str) -> None:
        if self._active_popup is not None and self._active_popup.winfo_exists():
            self._active_popup._on_close()

        clip_path = self.recorder.get_clip_path(short_id)
        still_recording = self.recorder.is_recording(short_id)
        self._active_popup = EventVideoPopup(
            self,
            short_id=short_id,
            video_path=clip_path,
            is_still_recording=still_recording,
        )

    def _tick(self) -> None:
        if not self.winfo_exists():
            return

        # 1. Drain motion event transitions
        try:
            while True:
                ev = self.motion_events.get_nowait()
                sid = ev["short_id"]

                if ev["kind"] == "start":
                    self.table.add_event(sid, ev["start"])
                elif ev["kind"] == "end":
                    self.table.close_event(sid, ev["end"], ev["duration"])
        except queue.Empty:
            pass

        # 2. Drain camera status messages
        try:
            while True:
                kind, msg = self.cam_messages.get_nowait()
                if kind == "error":
                    self.card.cam_status_lbl.config(text=f"Camera: {msg}")
        except queue.Empty:
            pass

        # 3. Render latest unseen frame with live motion boxes
        fid, _ts, frame = self.camera.get_latest()
        if frame is not None and fid != self._last_fid:
            self._last_fid = fid
            cw = max(160, self.canvas.winfo_width())
            ch = max(120, self.canvas.winfo_height())

            display = frame.copy()
            for x, y, bw, bh in self.detector.boxes:
                cv2.rectangle(display, (x, y), (x + bw, y + bh), (34, 197, 94), 2)

            resized = cv2.resize(display, (cw, ch), interpolation=cv2.INTER_LINEAR)
            rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
            self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
            self.canvas.itemconfig(self.img_id, image=self._photo)

        self.after(40, self._tick)

    def _on_close(self) -> None:
        self.camera.stop()
        self.recorder.shutdown()
        self.destroy()


if __name__ == "__main__":
    app = MotionSandboxApp()
    app.mainloop()
