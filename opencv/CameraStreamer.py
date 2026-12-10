import os
import queue
import threading
import time
import cv2

'''
darkdetect==0.8.0
numpy==1.26.4
opencv-python==4.5.5.64
packaging==26.3
pillow==12.3.0
'''

# Limit OpenCV CPU threading
cv2.setNumThreads(1)


class CameraStreamer:
    def __init__(
        self,
        camera_source,
        frames,
        messages,
        on_frame=None,
        target_fps: float = 5.0,
    ):
        self.camera_source = camera_source
        self.frames = frames
        self.messages = messages
        self.on_frame = on_frame
        self.target_fps = target_fps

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
            name=f"CameraStreamer-{self.camera_source}",
            daemon=True,
        )
        self.worker.start()

    def stop(self):
        self.stop_event.set()

    def join(self, timeout: float = 1.5):
        if self.worker is not None and self.worker.is_alive():
            self.worker.join(timeout=timeout)

    def get_latest(self):
        """Return (frame_id, timestamp, frame) without consuming or blocking."""
        with self._lock:
            return self._frame_id, self._frame_ts, self._latest_frame

    def _open_capture(self):
        if isinstance(self.camera_source, int):
            cap = cv2.VideoCapture(
                self.camera_source,
                cv2.CAP_AVFOUNDATION,
            )

            if cap is not None and cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

        else:
            os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
                "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay"
            )

            cap = cv2.VideoCapture(
                self.camera_source,
                cv2.CAP_FFMPEG,
            )

        if cap is not None and cap.isOpened():
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

            width = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
            height = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)

            print(f"Camera resolution: {width}x{height}")
            print(f"Camera target FPS: {self.target_fps}")

        return cap

    def read(self):
        camera = None
        consecutive_failures = 0

        min_interval = (
            1.0 / self.target_fps
            if self.target_fps > 0
            else 0.0
        )

        last_retrieve_ts = 0.0

        try:
            camera = self._open_capture()

            if camera is None or not camera.isOpened():
                if self.messages is not None:
                    self.messages.put((
                        "error",
                        "Could not connect to camera.",
                    ))
                return

            while not self.stop_event.is_set():

                # Wait until the next capture interval.
                if min_interval > 0.0 and last_retrieve_ts > 0:
                    elapsed = time.monotonic() - last_retrieve_ts
                    remaining = min_interval - elapsed

                    if remaining > 0:
                        self.stop_event.wait(remaining)
                        continue

                # Grab frame
                grabbed = camera.grab()

                if not grabbed:
                    consecutive_failures += 1

                    if consecutive_failures >= 30:
                        if self.messages is not None:
                            self.messages.put((
                                "error",
                                "Camera stopped sending frames.",
                            ))
                        break

                    self.stop_event.wait(0.1)
                    continue

                consecutive_failures = 0

                now = time.monotonic()

                # Decode only the frames we intend to process.
                success, frame = camera.retrieve()

                if not success or frame is None:
                    continue

                last_retrieve_ts = now

                # Update latest frame.
                with self._lock:
                    self._frame_id += 1
                    self._frame_ts = now
                    self._latest_frame = frame
                    fid = self._frame_id

                # Motion Event Engine callback.
                if self.on_frame is not None:
                    self.on_frame(fid, now, frame)

                # Backward-compatible single-slot queue.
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
            if self.messages is not None:
                self.messages.put(("error", str(error)))

        finally:
            if camera is not None:
                camera.release()

            if self.messages is not None:
                self.messages.put(("stopped", None))

