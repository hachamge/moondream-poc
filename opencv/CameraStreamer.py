import queue
import threading
import cv2

class CameraStreamer:
    def __init__(self, camera_source, frames, messages):
        self.camera_source = camera_source
        self.frames = frames
        self.messages = messages

        self.stop_event = threading.Event()
        self.worker = None

    def is_alive(self):
        return (
            self.worker is not None
            and self.worker.is_alive()
        )

    def start(self):
        if self.is_alive():
            return

        self.stop_event = threading.Event()

        self.worker = threading.Thread(
            target=self.read,
            daemon=True
        )

        self.worker.start()

    def stop(self):
        self.stop_event.set()

    def read(self):
        camera = None

        try:
            if isinstance(self.camera_source, int):
                camera = cv2.VideoCapture(
                    self.camera_source,
                    cv2.CAP_AVFOUNDATION
                )
            else:
                camera = cv2.VideoCapture(self.camera_source)

            if not camera.isOpened():
                self.messages.put((
                    "error",
                    "Could not connect to camera."
                ))
                return

            while not self.stop_event.is_set():
                success, frame = camera.read()

                if not success:
                    self.messages.put((
                        "error",
                        "Camera stopped sending frames."
                    ))
                    break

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
