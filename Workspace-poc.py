"""Unified split-workspace combining chat, live camera, and console."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk
from typing import Callable, Optional

from ui.Tokens import PALETTE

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
_cam_mod = _load_mod(
    "camera_worker_poc",
    ROOT_DIR / "opencv" / "CameraWorkerpoc.py",
)

LlamaChatPanel = _chat_mod.LlamaChatPanel
CameraControlConsole = _snap_mod.CameraControlConsole
VideoStagePanel = _cam_mod.VideoStagePanel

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
