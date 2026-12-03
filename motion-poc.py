"""Standalone Tkinter test harness combining CameraStreamer + MotionDetector."""

import queue
import time
import tkinter as tk
from typing import Optional

import cv2
from PIL import Image, ImageTk

from opencv.CameraStreamer import CameraStreamer
from opencv.MotionDetector import MotionDetector

# Swap between webcam (0) or your RTSP sub-stream
#CAMERA_SOURCE = 0
CAMERA_SOURCE = "rtsp://admin:123456@192.168.1.8:554/Streaming/Channels/102"


class EventLogDetector(MotionDetector):
    """Thin subclass pushing start/end boundaries into a thread-safe UI queue."""

    def __init__(self, event_queue: "queue.Queue[tuple[str, int, str]]", **kwargs) -> None:
        super().__init__(**kwargs)
        self.event_queue = event_queue

    def on_motion_start(self, event_id: int, timestamp: float, frame) -> None:
        clock = time.strftime("%H:%M:%S")
        self.event_queue.put(("start", event_id, clock))

    def on_motion_end(self, event_id: int, timestamp: float) -> None:
        clock = time.strftime("%H:%M:%S")
        self.event_queue.put(("end", event_id, clock))


class MotionSandboxApp(tk.Tk):
    """Minimal standalone window to verify MotionDetector + CameraStreamer."""

    def __init__(self, camera_source=CAMERA_SOURCE) -> None:
        super().__init__()
        self.title("Motion Detection Sandbox")
        self.geometry("920x560")
        self.minsize(720, 440)

        self.cam_messages: "queue.Queue" = queue.Queue()
        self.motion_events: "queue.Queue[tuple[str, int, str]]" = queue.Queue()

        self.detector = EventLogDetector(
            self.motion_events,
            min_area=600,
            diff_thresh=25,
            cooldown_sec=1.5,
        )
        self.camera = CameraStreamer(
            camera_source,
            None,
            self.cam_messages,
            on_frame=lambda _fid, ts, frame: self.detector.update(frame, ts),
        )

        self._last_fid = 0
        self._photo: Optional[ImageTk.PhotoImage] = None

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.camera.start()
        self.after(40, self._tick)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=2)
        self.rowconfigure(1, weight=1)

        # Top status bar
        top = tk.Frame(self, padx=12, pady=8)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")

        self.state_lbl = tk.Label(
            top, text="IDLE — Waiting for motion", font=("Helvetica", 13, "bold"), fg="#374151"
        )
        self.state_lbl.pack(side="left")

        tk.Button(top, text="Clear Log", command=self._clear_log).pack(side="right")

        # Left: live video canvas
        self.canvas = tk.Canvas(self, bg="#111827", highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew", padx=(12, 6), pady=(0, 12))
        self.img_id = self.canvas.create_image(0, 0, anchor="nw")

        # Right: clean event log
        log_frame = tk.Frame(self)
        log_frame.grid(row=1, column=1, sticky="nsew", padx=(6, 12), pady=(0, 12))
        log_frame.rowconfigure(1, weight=1)
        log_frame.columnconfigure(0, weight=1)

        tk.Label(
            log_frame, text="Detected Events", font=("Helvetica", 12, "bold"), anchor="w"
        ).grid(row=0, column=0, sticky="ew", pady=(0, 4))

        self.log_box = tk.Text(
            log_frame,
            font=("Menlo", 11),
            state="disabled",
            wrap="word",
            bg="#F9FAFB",
            relief="solid",
            bd=1,
        )
        self.log_box.grid(row=1, column=0, sticky="nsew")

    def _append_log(self, line: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_log(self) -> None:
        self.detector.reset()
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.state_lbl.config(text="IDLE — Waiting for motion", fg="#374151")

    def _tick(self) -> None:
        if not self.winfo_exists():
            return

        # 1. Drain motion event boundary transitions
        try:
            while True:
                kind, event_id, clock = self.motion_events.get_nowait()
                if kind == "start":
                    self.state_lbl.config(
                        text=f"MOTION ACTIVE — Event #{event_id}", fg="#DC2626"
                    )
                    self._append_log(f"[{clock}] Event #{event_id} started")
                elif kind == "end":
                    self.state_lbl.config(
                        text="IDLE — Waiting for motion", fg="#374151"
                    )
                    self._append_log(f"[{clock}] Event #{event_id} ended")
        except queue.Empty:
            pass

        # 2. Drain camera status messages
        try:
            while True:
                kind, msg = self.cam_messages.get_nowait()
                if kind == "error":
                    self._append_log(f"[Camera Error] {msg}")
        except queue.Empty:
            pass

        # 3. Render latest unseen frame with live motion boxes
        fid, _ts, frame = self.camera.get_latest()
        if frame is not None and fid != self._last_fid:
            self._last_fid = fid
            cw = max(160, self.canvas.winfo_width())
            ch = max(120, self.canvas.winfo_height())
            fh, fw = frame.shape[:2]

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
        self.destroy()


if __name__ == "__main__":
    app = MotionSandboxApp()
    app.mainloop()
