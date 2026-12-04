import os
import queue
import threading
import time
import cv2

'''
darkdetect==0.8.0 / numpy==1.26.4 / opencv-python==4.5.5.64 / packaging==26.3 / pillow==12.3.0
'''
class CameraStreamer:
    def __init__(self, camera_source, frames, messages, on_frame=None):
        self.camera_source = camera_source
        self.frames = frames
        self.messages = messages
        self.on_frame = on_frame

        self.stop_event = threading.Event()
        self.worker = None

        self._lock = threading.Lock()
        self._latest_frame = None
        self._frame_id = 0
        self._frame_ts = 0.0

    def is_alive(self):
        return (
            self.worker is not None
            and self.worker.is_alive()
        )

    def start(self):
        if self.is_alive():
            return

        self.stop_event = threading.Event()
        with self._lock:
            self._latest_frame = None
            self._frame_id = 0
            self._frame_ts = 0.0

        self.worker = threading.Thread(
            target=self.read,
            daemon=True
        )
        self.worker.start()

    def stop(self):
        self.stop_event.set()

    def get_latest(self):
        """Return (frame_id, timestamp, frame) without consuming or blocking."""
        with self._lock:
            return self._frame_id, self._frame_ts, self._latest_frame

    def _open_capture(self):
        if isinstance(self.camera_source, int):
            cap = cv2.VideoCapture(
                self.camera_source,
                cv2.CAP_AVFOUNDATION
            )
        else:
            # Force low-latency TCP RTSP with zero FFmpeg frame buffering
            os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
                "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay"
            )
            cap = cv2.VideoCapture(self.camera_source, cv2.CAP_FFMPEG)

        if cap is not None and cap.isOpened():
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        return cap

    def read(self):
        camera = None
        consecutive_failures = 0

        try:
            camera = self._open_capture()

            if camera is None or not camera.isOpened():
                self.messages.put((
                    "error",
                    "Could not connect to camera."
                ))
                return

            while not self.stop_event.is_set():
                success, frame = camera.read()

                if not success or frame is None:
                    consecutive_failures += 1
                    if consecutive_failures >= 15:
                        self.messages.put((
                            "error",
                            "Camera stopped sending frames."
                        ))
                        break
                    time.sleep(0.01)
                    continue

                consecutive_failures = 0
                now = time.monotonic()

                # 1. Atomic latest-frame slot for multi-consumer reads (UI + telemetry)
                with self._lock:
                    self._frame_id += 1
                    self._frame_ts = now
                    self._latest_frame = frame
                    fid = self._frame_id

                # 2. Direct hook for low-latency Motion Event Engine (runs in <1ms)
                if self.on_frame is not None:
                    self.on_frame(fid, now, frame)

                # 3. Backward-compatible single-slot queue for Workspace-poc
                if self.frames is not None:
                    if self.frames.full():
                        try:
                            self.frames.get_nowait()
                        except queue.Empty:
                            pass
                    try:
                        self.frames.put_nowait(frame)
                    except queue.Full:
                        pass

        except Exception as error:
            self.messages.put(("error", str(error)))

        finally:
            if camera is not None:
                camera.release()

            self.messages.put(("stopped", None))
