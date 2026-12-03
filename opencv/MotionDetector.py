import time
from typing import List, Tuple
import cv2


class MotionDetector:
    """Self-contained frame-differencing motion detector with event boundary hooks."""

    def __init__(
        self,
        min_area: int = 600,
        diff_thresh: int = 25,
        cooldown_sec: float = 1.5,
        process_width: int = 320,
    ) -> None:
        self.min_area = min_area
        self.diff_thresh = diff_thresh
        self.cooldown_sec = cooldown_sec
        self.process_width = process_width

        self._prev_gray = None
        self._last_motion_ts = 0.0

        self.is_active = False
        self.event_count = 0
        self.boxes: List[Tuple[int, int, int, int]] = []
        self.motion_area = 0

    def reset(self) -> None:
        """Reset detector state without losing configuration."""
        self._prev_gray = None
        self._last_motion_ts = 0.0
        self.is_active = False
        self.event_count = 0
        self.boxes = []
        self.motion_area = 0

    def update(self, frame, timestamp: float | None = None) -> bool:
        """Process a single BGR frame and return True while a motion event is active."""
        now = time.monotonic() if timestamp is None else timestamp
        h, w = frame.shape[:2]
        scale_w = self.process_width
        scale_h = max(1, int(h * (scale_w / w)))

        small = cv2.resize(frame, (scale_w, scale_h), interpolation=cv2.INTER_LINEAR)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (21, 21), 0)

        if self._prev_gray is None:
            self._prev_gray = gray
            return False

        delta = cv2.absdiff(self._prev_gray, gray)
        self._prev_gray = gray

        _, thresh = cv2.threshold(delta, self.diff_thresh, 255, cv2.THRESH_BINARY)
        thresh = cv2.dilate(thresh, None, iterations=2)

        contours, _ = cv2.findContours(
            thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )

        sx, sy = w / scale_w, h / scale_h
        boxes: List[Tuple[int, int, int, int]] = []
        total_area = 0

        for c in contours:
            area = cv2.contourArea(c)
            if area >= self.min_area:
                total_area += int(area)
                x, y, bw, bh = cv2.boundingRect(c)
                boxes.append((int(x * sx), int(y * sy), int(bw * sx), int(bh * sy)))

        self.boxes = boxes
        self.motion_area = total_area
        frame_has_motion = len(boxes) > 0

        if frame_has_motion:
            self._last_motion_ts = now
            if not self.is_active:
                self.is_active = True
                self.event_count += 1
                self.on_motion_start(self.event_count, now, frame)
        elif self.is_active and (now - self._last_motion_ts) >= self.cooldown_sec:
            self.is_active = False
            self.on_motion_end(self.event_count, now)

        return self.is_active

    def on_motion_start(self, event_id: int, timestamp: float, frame) -> None:
        """Override in subclasses (e.g., MotionEventRecorder) when an event begins."""

    def on_motion_end(self, event_id: int, timestamp: float) -> None:
        """Override in subclasses when an event finishes after cooldown."""
