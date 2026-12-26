"""Standalone Tkinter POC for CameraControlConsole with CameraStreamer + Snapshot Gallery."""
from collections import defaultdict
from datetime import datetime, timedelta
import math
import os
from pathlib import Path
import platform
import queue
import secrets
import subprocess
import sys
import tkinter as tk
from typing import Callable, Dict, List, Optional, Tuple

import cv2
from PIL import Image, ImageOps, ImageTk

# Allow importing shared modules (e.g., opencv/CameraStreamer.py) from parent sentinel/ folder
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from opencv.CameraStreamer import CameraStreamer

# Swap between webcam (0) or your RTSP sub-stream
CAMERA_SOURCE = 0
# CAMERA_SOURCE = "rtsp://admin:123456@192.168.1.8:554/Streaming/Channels/102"

SNAPSHOT_DIR = str(Path(__file__).resolve().parent / "snapshots")

BG_PRIMARY = "#0E0E10"
BG_ELEVATED = "#16161A"
TILE_HOVER = "#1C1C21"
TILE_ACTIVE = "#221F14"
HAIRLINE = "#262629"
ACCENT_GOLD = "#EAB308"
TEXT_PRIMARY = "#F4F4F5"
TEXT_MUTED = "#71717A"

IS_MAC = platform.system() == "Darwin"
UI_FONT = "SF Pro Text" if IS_MAC else "Segoe UI"
MONO_FONT = "SF Mono" if IS_MAC else "Consolas"


class SnapshotLightboxWindow(tk.Toplevel):
    """Streamlined large viewer window for inspecting a captured screenshot."""

    def __init__(self, parent: tk.Misc, image_path: str) -> None:
        super().__init__(parent)
        self.image_path = image_path
        filename = os.path.basename(image_path)

        self.title(f"Snapshot Viewer — {filename}")
        self.geometry("1040x680")
        self.minsize(640, 420)
        self.configure(bg=BG_PRIMARY)

        self._orig_pil = Image.open(image_path).convert("RGB")
        self._photo: Optional[ImageTk.PhotoImage] = None

        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)

        # Minimalist top bar
        hdr = tk.Frame(self, bg=BG_PRIMARY, height=48, padx=18)
        hdr.grid(row=0, column=0, sticky="ew")
        hdr.grid_propagate(False)

        w_px, h_px = self._orig_pil.size
        tk.Label(
            hdr,
            text=f"{filename}   ({w_px}×{h_px})",
            font=(MONO_FONT, 12, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_PRIMARY,
        ).pack(side="left", pady=12)

        close_lbl = tk.Label(
            hdr,
            text="Close / 关闭",
            font=(UI_FONT, 12, "bold"),
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            padx=12,
            pady=4,
            cursor="hand2",
        )
        close_lbl.pack(side="right", pady=10)
        close_lbl.bind("<Button-1>", lambda _e: self.destroy())

        tk.Frame(self, bg=HAIRLINE, height=1).grid(row=0, column=0, sticky="sew")

        self.canvas = tk.Canvas(self, bg="#09090B", highlightthickness=0, bd=0)
        self.canvas.grid(row=1, column=0, sticky="nsew", padx=18, pady=18)
        self.img_id = self.canvas.create_image(0, 0, anchor="center")

        self.canvas.bind("<Configure>", self._render_scaled)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.focus_set()

    def _render_scaled(self, event: tk.Event) -> None:
        cw = max(120, event.width - 16)
        ch = max(90, event.height - 16)
        ow, oh = self._orig_pil.size

        scale = min(cw / float(ow), ch / float(oh))
        nw = max(1, int(ow * scale))
        nh = max(1, int(oh * scale))

        resized = self._orig_pil.resize((nw, nh), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(resized)
        self.canvas.coords(self.img_id, event.width // 2, event.height // 2)
        self.canvas.itemconfig(self.img_id, image=self._photo)


class SnapshotsGalleryPopup(tk.Toplevel):
    """Date-grouped 3-column square photo grid matching clean dark gallery aesthetics."""

    COLS = 3
    GUTTER = 2  # Hairline 2px gap between square tiles

    def __init__(self, parent: tk.Misc, snapshot_dir: str = SNAPSHOT_DIR) -> None:
        super().__init__(parent)
        self.snapshot_dir = snapshot_dir
        self._thumb_refs: List[ImageTk.PhotoImage] = []
        self._cached_files: List[Tuple[str, float]] = []
        self._last_tile_size: int = 0
        self._resize_after_id: Optional[str] = None

        self.title("Snapshots / 截图记录")
        self.geometry("440x620")
        self.minsize(360, 460)
        self.configure(bg=BG_PRIMARY)

        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)

        # Minimal top bar
        hdr = tk.Frame(self, bg=BG_PRIMARY, height=48, padx=14)
        hdr.grid(row=0, column=0, sticky="ew")
        hdr.grid_propagate(False)

        tk.Label(
            hdr,
            text="Snapshots / 截图记录",
            font=(UI_FONT, 14, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_PRIMARY,
        ).pack(side="left", pady=11)

        self.count_lbl = tk.Label(
            hdr,
            text="",
            font=(MONO_FONT, 11, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_MUTED,
        )
        self.count_lbl.pack(side="right", pady=11)

        tk.Frame(self, bg=HAIRLINE, height=1).grid(row=0, column=0, sticky="sew")

        # Scrollable gallery canvas
        body_wrap = tk.Frame(self, bg=BG_PRIMARY)
        body_wrap.grid(row=1, column=0, sticky="nsew")
        body_wrap.rowconfigure(0, weight=1)
        body_wrap.columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(body_wrap, bg=BG_PRIMARY, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")

        self.list_frame = tk.Frame(self.canvas, bg=BG_PRIMARY)
        self._win_id = self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw")

        self.list_frame.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.bind("<MouseWheel>", self._on_mousewheel)
        self.bind("<Escape>", lambda _e: self.destroy())

        self.refresh()
        self.focus_set()

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfig(self._win_id, width=event.width)
        new_tile_size = self._compute_tile_size(event.width)
        if new_tile_size != self._last_tile_size and self._cached_files:
            if self._resize_after_id:
                self.after_cancel(self._resize_after_id)
            self._resize_after_id = self.after(90, self._render_groups)

    def _compute_tile_size(self, container_width: int) -> int:
        usable = max(240, container_width) - (self.GUTTER * (self.COLS - 1))
        return max(72, usable // self.COLS)

    def _on_mousewheel(self, event: tk.Event) -> None:
        if not event.delta:
            return
        units = -int(event.delta) if IS_MAC else (-1 if event.delta > 0 else 1)
        self.canvas.yview_scroll(units, "units")

    @staticmethod
    def _format_date_label(ts: float) -> str:
        dt = datetime.fromtimestamp(ts).astimezone()
        today = datetime.now().astimezone().date()
        d = dt.date()
        if d == today:
            return "Today"
        if d == (today - timedelta(days=1)):
            return "Yesterday"
        return f"{d.day} {dt.strftime('%B %Y')}"

    def refresh(self) -> None:
        os.makedirs(self.snapshot_dir, exist_ok=True)
        entries: List[Tuple[str, float]] = []
        for fname in os.listdir(self.snapshot_dir):
            if fname.lower().endswith((".png", ".jpg", ".jpeg")):
                full_path = os.path.join(self.snapshot_dir, fname)
                try:
                    entries.append((full_path, os.path.getmtime(full_path)))
                except OSError:
                    continue

        entries.sort(key=lambda item: item[1], reverse=True)
        self._cached_files = entries
        self._render_groups()

    def _render_groups(self) -> None:
        for child in self.list_frame.winfo_children():
            child.destroy()
        self._thumb_refs.clear()

        total = len(self._cached_files)
        self.count_lbl.config(text=f"{total} total" if total else "")

        if not self._cached_files:
            tk.Label(
                self.list_frame,
                text="No screenshots saved yet.\nClick Screenshot on the console to capture one.",
                font=(UI_FONT, 12, "bold"),
                bg=BG_PRIMARY,
                fg=TEXT_MUTED,
                pady=72,
                justify="center",
            ).pack(fill="x")
            return

        cw = self.canvas.winfo_width()
        if cw <= 1:
            cw = 440
        tile_size = self._compute_tile_size(cw)
        self._last_tile_size = tile_size

        # Group snapshots by date label while preserving newest-first order
        grouped: Dict[str, List[str]] = defaultdict(list)
        group_order: List[str] = []
        for path, mtime in self._cached_files:
            label = self._format_date_label(mtime)
            if label not in grouped:
                group_order.append(label)
            grouped[label].append(path)

        for g_idx, date_label in enumerate(group_order):
            paths = grouped[date_label]
            self._build_date_section(
                date_label=date_label,
                paths=paths,
                tile_size=tile_size,
                top_pad=10 if g_idx == 0 else 18,
            )

    def _build_date_section(
        self,
        date_label: str,
        paths: List[str],
        tile_size: int,
        top_pad: int,
    ) -> None:
        # Section header: "Today · 3 photos" on left, "•••" on right
        sec_hdr = tk.Frame(self.list_frame, bg=BG_PRIMARY, padx=10)
        sec_hdr.pack(fill="x", pady=(top_pad, 8))

        tk.Label(
            sec_hdr,
            text=f"{date_label}  ·  ",
            font=(UI_FONT, 12, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_MUTED,
        ).pack(side="left")

        count_word = "1 photo" if len(paths) == 1 else f"{len(paths)} photos"
        tk.Label(
            sec_hdr,
            text=count_word,
            font=(UI_FONT, 12, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_PRIMARY,
        ).pack(side="left")

        more_btn = tk.Label(
            sec_hdr,
            text="•••",
            font=(UI_FONT, 11, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_PRIMARY,
            padx=6,
            cursor="hand2",
        )
        more_btn.pack(side="right")
        more_btn.bind(
            "<Enter>",
            lambda _e, b=more_btn: b.configure(fg=ACCENT_GOLD),
        )
        more_btn.bind(
            "<Leave>",
            lambda _e, b=more_btn: b.configure(fg=TEXT_PRIMARY),
        )
        more_btn.bind(
            "<Button-1>",
            lambda e, p=paths, lbl=date_label: self._show_section_menu(e, lbl, p),
        )

        # Edge-to-edge 3-column square grid with 2px gutters
        grid_wrap = tk.Frame(self.list_frame, bg=BG_PRIMARY)
        grid_wrap.pack(fill="x")
        for c in range(self.COLS):
            grid_wrap.columnconfigure(c, weight=1, uniform="snap_cols")

        for idx, path in enumerate(paths):
            r, c = divmod(idx, self.COLS)
            pad_r = self.GUTTER if c < (self.COLS - 1) else 0
            pad_b = self.GUTTER

            cell = tk.Canvas(
                grid_wrap,
                width=tile_size,
                height=tile_size,
                bg=BG_ELEVATED,
                highlightthickness=0,
                bd=0,
                cursor="hand2",
            )
            cell.grid(row=r, column=c, sticky="nsew", padx=(0, pad_r), pady=(0, pad_b))

            try:
                with Image.open(path) as raw_img:
                    rgb = raw_img.convert("RGB")
                    square = ImageOps.fit(
                        rgb,
                        (tile_size, tile_size),
                        method=Image.Resampling.BILINEAR,
                    )
                photo = ImageTk.PhotoImage(square)
                self._thumb_refs.append(photo)
                cell.create_image(0, 0, image=photo, anchor="nw")
            except Exception:
                cell.create_text(
                    tile_size // 2,
                    tile_size // 2,
                    text="ERR",
                    fill=TEXT_MUTED,
                    font=(MONO_FONT, 10, "bold"),
                )

            # Subtle gold hover border overlay
            hover_rect = cell.create_rectangle(
                1,
                1,
                tile_size - 1,
                tile_size - 1,
                outline="",
                width=2,
            )

            cell.bind(
                "<Enter>",
                lambda _e, cv=cell, hr=hover_rect: cv.itemconfig(hr, outline=ACCENT_GOLD),
            )
            cell.bind(
                "<Leave>",
                lambda _e, cv=cell, hr=hover_rect: cv.itemconfig(hr, outline=""),
            )
            cell.bind(
                "<Button-1>",
                lambda _e, p=path: SnapshotLightboxWindow(self, p),
            )

    def _show_section_menu(
        self,
        event: tk.Event,
        date_label: str,
        paths: List[str],
    ) -> None:
        menu = tk.Menu(
            self,
            tearoff=0,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            activebackground=TILE_HOVER,
            activeforeground=ACCENT_GOLD,
            bd=0,
        )
        menu.add_command(
            label="Reveal in Finder / Open Folder",
            command=self._open_snapshot_folder,
        )
        menu.add_separator()
        menu.add_command(
            label=f"Delete {len(paths)} from {date_label}",
            command=lambda: self._delete_paths(paths),
        )
        menu.tk_popup(event.x_root, event.y_root)

    def _open_snapshot_folder(self) -> None:
        os.makedirs(self.snapshot_dir, exist_ok=True)
        if IS_MAC:
            subprocess.Popen(["open", self.snapshot_dir])
        elif platform.system() == "Windows":
            os.startfile(self.snapshot_dir)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", self.snapshot_dir])

    def _delete_paths(self, paths: List[str]) -> None:
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass
        self.refresh()


class ControlTile(tk.Canvas):
    """Wide hairline grid cell with crisp vector icon and bold centered label."""

    def __init__(
        self,
        parent: tk.Widget,
        key: str,
        label: str,
        icon_kind: str,
        mode: str = "toggle",  # "action" | "toggle" | "hold"
        on_trigger: Optional[Callable[[str, bool], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            bg=BG_PRIMARY,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.key = key
        self.label = label
        self.icon_kind = icon_kind
        self.mode = mode
        self.on_trigger = on_trigger

        self.active = False
        self._hovered = False

        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def set_active(self, state: bool) -> None:
        self.active = state
        self._redraw()

    def _on_enter(self, _e) -> None:
        self._hovered = True
        self._redraw()

    def _on_leave(self, _e) -> None:
        self._hovered = False
        if self.mode == "hold" and self.active:
            self.active = False
            if self.on_trigger:
                self.on_trigger(self.key, False)
        self._redraw()

    def _on_press(self, _e) -> None:
        if self.mode == "hold":
            self.active = True
            self._redraw()
            if self.on_trigger:
                self.on_trigger(self.key, True)
        elif self.mode == "action":
            self.active = True
            self._redraw()

    def _on_release(self, _e) -> None:
        if self.mode == "hold":
            self.active = False
            self._redraw()
            if self.on_trigger:
                self.on_trigger(self.key, False)
        elif self.mode == "toggle":
            self.active = not self.active
            self._redraw()
            if self.on_trigger:
                self.on_trigger(self.key, self.active)
        elif self.mode == "action":
            self.active = False
            self._redraw()
            if self.on_trigger:
                self.on_trigger(self.key, True)

    def _redraw(self) -> None:
        self.delete("all")
        w = max(40, self.winfo_width())
        h = max(40, self.winfo_height())

        bg = TILE_ACTIVE if self.active else (TILE_HOVER if self._hovered else BG_PRIMARY)
        self.configure(bg=bg)

        fg = ACCENT_GOLD if self.active else TEXT_PRIMARY
        icon_fg = ACCENT_GOLD if self.active else ("#52525B" if self.mode == "hold" else TEXT_PRIMARY)

        cx = w // 2
        cy = int(h * 0.39)
        self._draw_icon(cx, cy, icon_fg)

        self.create_text(
            cx,
            int(h * 0.69),
            text=self.label,
            fill=fg,
            font=(UI_FONT, 13, "bold"),
            anchor="center",
        )

    def _draw_icon(self, cx: int, cy: int, color: str) -> None:
        if self.icon_kind == "camera":
            self.create_rectangle(cx - 12, cy - 6, cx + 12, cy + 9, outline=color, width=1.8)
            self.create_polygon(
                cx - 5, cy - 6,
                cx - 3, cy - 11,
                cx + 3, cy - 11,
                cx + 5, cy - 6,
                outline=color,
                fill="",
                width=1.8,
            )
            self.create_oval(cx - 4, cy - 3, cx + 4, cy + 5, outline=color, width=1.8)

        elif self.icon_kind == "mic":
            self.create_oval(cx - 4, cy - 11, cx + 4, cy + 2, outline=color, width=1.8)
            self.create_arc(
                cx - 8, cy - 6, cx + 8, cy + 6,
                start=180, extent=180, style="arc", outline=color, width=1.8,
            )
            self.create_line(cx, cy + 6, cx, cy + 11, fill=color, width=1.8)
            self.create_line(cx - 5, cy + 11, cx + 5, cy + 11, fill=color, width=1.8)

        elif self.icon_kind == "video":
            self.create_rectangle(cx - 12, cy - 7, cx + 4, cy + 7, outline=color, width=1.8)
            self.create_polygon(
                cx + 4, cy - 2,
                cx + 12, cy - 7,
                cx + 12, cy + 7,
                cx + 4, cy + 2,
                outline=color,
                fill="",
                width=1.8,
            )

        elif self.icon_kind == "motion":
            b = 11
            t = 4
            self.create_line(cx - b, cy - b + t, cx - b, cy - b, cx - b + t, cy - b, fill=color, width=1.8)
            self.create_line(cx + b - t, cy - b, cx + b, cy - b, cx + b, cy - b + t, fill=color, width=1.8)
            self.create_line(cx - b, cy + b - t, cx - b, cy + b, cx - b + t, cy + b, fill=color, width=1.8)
            self.create_line(cx + b - t, cy + b, cx + b, cy + b, cx + b, cy + b - t, fill=color, width=1.8)
            self.create_oval(cx - 3, cy - 6, cx + 3, cy, outline=color, width=1.6)
            self.create_arc(
                cx - 6, cy, cx + 6, cy + 9,
                start=0, extent=180, style="arc", outline=color, width=1.6,
            )

        elif self.icon_kind == "overlay":
            self.create_rectangle(cx - 10, cy - 9, cx + 10, cy + 9, outline=color, width=1.8)
            self.create_line(cx - 13, cy, cx - 6, cy, fill=color, width=1.6)
            self.create_line(cx + 6, cy, cx + 13, cy, fill=color, width=1.6)
            self.create_oval(cx - 2, cy - 2, cx + 2, cy + 2, outline=color, width=1.6)

        elif self.icon_kind == "logs":
            self.create_rectangle(cx - 11, cy - 9, cx + 11, cy + 9, outline=color, width=1.8)
            self.create_line(cx - 6, cy - 3, cx + 6, cy - 3, fill=color, width=1.6)
            self.create_line(cx - 6, cy + 1, cx + 6, cy + 1, fill=color, width=1.6)
            self.create_line(cx - 6, cy + 5, cx + 3, cy + 5, fill=color, width=1.6)


class CameraControlConsole(tk.Frame):
    """Self-contained camera control console with dotted-timer icon & snapshot gallery pop-up."""

    def __init__(
        self,
        parent: tk.Widget,
        title: str = "Camera / 摄像头",
        on_open_gallery: Optional[Callable[[], None]] = None,
        on_action: Optional[Callable[[str, bool], None]] = None,
    ) -> None:
        super().__init__(parent, bg=BG_PRIMARY, width=400)
        self.pack_propagate(False)
        self.grid_propagate(False)

        self.camera_title = title
        self.on_open_gallery = on_open_gallery
        self.on_action = on_action

        self._active_tab = "live"
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._photo_size: Tuple[int, int] = (0, 0)
        self._latest_frame = None
        self._toast_after_id: Optional[str] = None
        self._gallery_win: Optional[SnapshotsGalleryPopup] = None
        self.tiles: Dict[str, ControlTile] = {}

        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)

        self._build_header()
        self._build_viewport()
        self._build_stream_bar()
        self._build_tabs()
        self._build_body_stack()

    def _build_header(self) -> None:
        hdr = tk.Frame(self, bg=BG_PRIMARY, height=50, padx=14)
        hdr.grid(row=0, column=0, sticky="ew")
        hdr.grid_propagate(False)
        hdr.columnconfigure(1, weight=1)

        # Left chevron -> opens Snapshots Gallery pop-up
        gallery_btn = tk.Label(
            hdr,
            text="‹",
            font=(UI_FONT, 24, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_PRIMARY,
            padx=6,
            cursor="hand2",
        )
        gallery_btn.grid(row=0, column=0, sticky="w")
        gallery_btn.bind("<Button-1>", lambda _e: self.open_snapshots_gallery())

        self.title_lbl = tk.Label(
            hdr,
            text=self.camera_title,
            font=(UI_FONT, 15, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_PRIMARY,
        )
        self.title_lbl.grid(row=0, column=1)

        # Right dotted-arc timer clock icon (reused from chat composer)
        self.timer_btn = tk.Canvas(
            hdr,
            width=30,
            height=30,
            bg=BG_PRIMARY,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.timer_btn.grid(row=0, column=2, sticky="e", padx=(0, 4))
        self._draw_timer_clock_icon(self.timer_btn, TEXT_PRIMARY)
        self.timer_btn.bind(
            "<Enter>",
            lambda _e: self._draw_timer_clock_icon(self.timer_btn, ACCENT_GOLD),
        )
        self.timer_btn.bind(
            "<Leave>",
            lambda _e: self._draw_timer_clock_icon(self.timer_btn, TEXT_PRIMARY),
        )
        self.timer_btn.bind("<Button-1>", lambda _e: self._emit("timer", True))

    def _draw_timer_clock_icon(self, canvas: tk.Canvas, color: str) -> None:
        """Draw the dotted-arc timer clock icon reused from the chat composer."""
        canvas.delete("all")
        cx, cy, r = 15.0, 15.0, 8.2
        canvas.create_arc(
            cx - r,
            cy - r,
            cx + r,
            cy + r,
            start=180,
            extent=-270,
            style="arc",
            outline=color,
            width=1.8,
        )
        for deg in (115, 140, 163):
            rad = math.radians(deg)
            dx = cx + r * math.cos(rad)
            dy = cy - r * math.sin(rad)
            canvas.create_oval(
                dx - 1.0, dy - 1.0, dx + 1.0, dy + 1.0, fill=color, outline=""
            )
        canvas.create_line(
            cx,
            cy - 4.8,
            cx,
            cy,
            cx + 3.6,
            cy + 2.4,
            fill=color,
            width=1.8,
            capstyle="round",
            joinstyle="round",
        )

    def open_snapshots_gallery(self) -> None:
        """Open (or focus & refresh) the date-grouped Snapshots Gallery pop-up."""
        if self.on_open_gallery:
            self.on_open_gallery()

        if self._gallery_win is not None and self._gallery_win.winfo_exists():
            self._gallery_win.refresh()
            self._gallery_win.lift()
            self._gallery_win.focus_set()
        else:
            self._gallery_win = SnapshotsGalleryPopup(self, snapshot_dir=SNAPSHOT_DIR)

    def _build_viewport(self) -> None:
        self.video_canvas = tk.Canvas(
            self,
            bg="#18181B",
            height=224,
            highlightthickness=0,
            bd=0,
        )
        self.video_canvas.grid(row=1, column=0, sticky="ew")
        self.img_id = self.video_canvas.create_image(0, 0, anchor="nw")

        self.placeholder_id = self.video_canvas.create_text(
            200,
            112,
            text="Connecting stream...",
            fill=TEXT_MUTED,
            font=(MONO_FONT, 12, "bold"),
        )

        self.toast_id = self.video_canvas.create_text(
            200,
            16,
            text="",
            fill=ACCENT_GOLD,
            font=(MONO_FONT, 11, "bold"),
            anchor="n",
        )

        self.video_canvas.bind("<Configure>", self._reposition_overlays)

    def _reposition_overlays(self, event: tk.Event) -> None:
        w, h = event.width, event.height
        self.video_canvas.coords(self.placeholder_id, w // 2, h // 2)
        self.video_canvas.coords(self.toast_id, w // 2, 14)

    def _build_stream_bar(self) -> None:
        bar = tk.Frame(self, bg=BG_PRIMARY, height=40, padx=18)
        bar.grid(row=2, column=0, sticky="ew")
        bar.grid_propagate(False)

        self.stream_status_lbl = tk.Label(
            bar,
            text="—",
            font=(MONO_FONT, 12, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_MUTED,
        )
        self.stream_status_lbl.pack(side="left", pady=8)

    def _build_tabs(self) -> None:
        tabs = tk.Frame(self, bg=BG_PRIMARY, height=44)
        tabs.grid(row=3, column=0, sticky="ew")
        tabs.grid_propagate(False)
        tabs.columnconfigure(0, weight=1)
        tabs.columnconfigure(1, weight=1)

        live_col = tk.Frame(tabs, bg=BG_PRIMARY)
        live_col.grid(row=0, column=0, sticky="nsew")
        self.live_lbl = tk.Label(
            live_col,
            text="Live / 实时",
            font=(UI_FONT, 13, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_PRIMARY,
        )
        self.live_lbl.pack(expand=True)
        self.live_bar = tk.Frame(live_col, bg=ACCENT_GOLD, height=2, width=42)
        self.live_bar.pack(pady=(0, 2))

        hist_col = tk.Frame(tabs, bg=BG_PRIMARY)
        hist_col.grid(row=0, column=1, sticky="nsew")
        self.hist_lbl = tk.Label(
            hist_col,
            text="History / 历史",
            font=(UI_FONT, 13, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_MUTED,
        )
        self.hist_lbl.pack(expand=True)
        self.hist_bar = tk.Frame(hist_col, bg=BG_PRIMARY, height=2, width=42)
        self.hist_bar.pack(pady=(0, 2))

        for w in (live_col, self.live_lbl):
            w.bind("<Button-1>", lambda _e: self._switch_tab("live"))
        for w in (hist_col, self.hist_lbl):
            w.bind("<Button-1>", lambda _e: self._switch_tab("history"))

    def _build_body_stack(self) -> None:
        self.stack = tk.Frame(self, bg=BG_PRIMARY)
        self.stack.grid(row=4, column=0, sticky="nsew", pady=(0, 12))
        self.stack.rowconfigure(0, weight=1)
        self.stack.columnconfigure(0, weight=1)

        self.live_grid = tk.Frame(self.stack, bg=HAIRLINE)
        self.live_grid.grid(row=0, column=0, sticky="nsew", pady=(1, 0))
        for r in range(2):
            self.live_grid.rowconfigure(r, weight=1, uniform="tile_rows")
        for c in range(3):
            self.live_grid.columnconfigure(c, weight=1, uniform="tile_cols")

        tile_specs = [
            ("screenshot", "Screenshot", "camera", "action"),
            ("talk", "Hold to talk", "mic", "hold"),
            ("record", "Record", "video", "toggle"),
            ("motion", "Motion Detection", "motion", "toggle"),
            ("overlay", "Object Overlay", "overlay", "toggle"),
            ("logs", "Permalink / 历史", "logs", "action"),
        ]

        for idx, (key, label, icon, mode) in enumerate(tile_specs):
            row, col = divmod(idx, 3)
            pad_r = 1 if col < 2 else 0
            pad_b = 1 if row == 0 else 0
            tile = ControlTile(
                self.live_grid,
                key=key,
                label=label,
                icon_kind=icon,
                mode=mode,
                on_trigger=self._handle_tile_trigger,
            )
            tile.grid(row=row, column=col, sticky="nsew", padx=(0, pad_r), pady=(1, pad_b))
            self.tiles[key] = tile

        self.history_view = tk.Frame(self.stack, bg=BG_PRIMARY, padx=20, pady=24)
        self.history_list_lbl = tk.Label(
            self.history_view,
            text="No local recordings or snapshots yet.\nClick Screenshot in Live / 实时 to capture a frame.",
            font=(UI_FONT, 12, "bold"),
            bg=BG_PRIMARY,
            fg=TEXT_MUTED,
            justify="center",
        )
        self.history_list_lbl.pack(expand=True)

    def _switch_tab(self, tab: str) -> None:
        self._active_tab = tab
        if tab == "live":
            self.live_lbl.config(fg=TEXT_PRIMARY)
            self.live_bar.config(bg=ACCENT_GOLD)
            self.hist_lbl.config(fg=TEXT_MUTED)
            self.hist_bar.config(bg=BG_PRIMARY)
            self.history_view.grid_forget()
            self.live_grid.grid(row=0, column=0, sticky="nsew", pady=(1, 0))
        else:
            self.hist_lbl.config(fg=TEXT_PRIMARY)
            self.hist_bar.config(bg=ACCENT_GOLD)
            self.live_lbl.config(fg=TEXT_MUTED)
            self.live_bar.config(bg=BG_PRIMARY)
            self.live_grid.grid_forget()
            self.history_view.grid(row=0, column=0, sticky="nsew")

    def _handle_tile_trigger(self, key: str, state: bool) -> None:
        if key == "screenshot" and state:
            self._save_snapshot()
        elif key == "record":
            self.stream_status_lbl.config(
                text="● REC" if state else "—",
                fg="#EF4444" if state else TEXT_MUTED,
            )
        elif key == "motion":
            self.stream_status_lbl.config(
                text="MOTION ARMED" if state else "—",
                fg=ACCENT_GOLD if state else TEXT_MUTED,
            )
        elif key == "talk":
            self.show_toast("MIC LIVE" if state else "MIC OFF")

        self._emit(key, state)

    def _save_snapshot(self) -> None:
        if self._latest_frame is None:
            self.show_toast("NO FRAME")
            return
        os.makedirs(SNAPSHOT_DIR, exist_ok=True)
        token = secrets.token_hex(3)  # 6 lowercase hex chars, e.g. "4cf667"
        path = os.path.join(SNAPSHOT_DIR, f"image_{token}.jpg")
        while os.path.exists(path):
            token = secrets.token_hex(3)
            path = os.path.join(SNAPSHOT_DIR, f"image_{token}.jpg")

        cv2.imwrite(path, self._latest_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
        self.show_toast(f"SAVED {os.path.basename(path)}")
        self.history_list_lbl.config(text=f"Latest snapshot:\n{path}")

        if self._gallery_win is not None and self._gallery_win.winfo_exists():
            self._gallery_win.refresh()

    def show_toast(self, message: str, duration_ms: int = 1800) -> None:
        self.video_canvas.itemconfig(self.toast_id, text=message)
        if self._toast_after_id is not None:
            try:
                self.after_cancel(self._toast_after_id)
            except tk.TclError:
                pass
        self._toast_after_id = self.after(
            duration_ms,
            lambda: self.video_canvas.itemconfig(self.toast_id, text=""),
        )

    def update_frame(self, frame) -> None:
        """Render the latest BGR frame into the compact preview viewport."""
        self._latest_frame = frame
        cw = self.video_canvas.winfo_width()
        ch = self.video_canvas.winfo_height()
        if cw <= 1 or ch <= 1:
            return

        fh, fw = frame.shape[:2]
        if fw / float(fh) > cw / float(ch):
            crop_w = max(1, int(round(fh * (cw / float(ch)))))
            offset = (fw - crop_w) // 2
            src = frame[:, offset : offset + crop_w]
        else:
            crop_h = max(1, int(round(fw / (cw / float(ch)))))
            offset = (fh - crop_h) // 2
            src = frame[offset : offset + crop_h, :]

        rgb = cv2.cvtColor(src, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb, (cw, ch), interpolation=cv2.INTER_LINEAR)
        pil_img = Image.fromarray(resized)

        if self._photo is None or self._photo_size != (cw, ch):
            self._photo = ImageTk.PhotoImage(pil_img)
            self._photo_size = (cw, ch)
            self.video_canvas.itemconfig(self.img_id, image=self._photo)
        else:
            self._photo.paste(pil_img)

        self.video_canvas.itemconfig(self.placeholder_id, state="hidden")
        self.video_canvas.tag_raise(self.toast_id)

    def _emit(self, action: str, state: bool) -> None:
        if self.on_action:
            self.on_action(action, state)


if __name__ == "__main__":
    root = tk.Tk()
    root.title("CameraControlConsole — Standalone POC")
    root.geometry("432x720")
    root.minsize(400, 660)
    root.configure(bg="#09090B")

    console = CameraControlConsole(root)
    console.pack(fill="both", expand=True, padx=14, pady=14)

    msg_queue: "queue.Queue" = queue.Queue()
    streamer = CameraStreamer(CAMERA_SOURCE, None, msg_queue)
    last_fid = 0

    def _poll() -> None:
        global last_fid
        fid, _ts, frame = streamer.get_latest()
        if frame is not None and fid != last_fid:
            last_fid = fid
            console.update_frame(frame)
        try:
            while True:
                kind, msg = msg_queue.get_nowait()
                if kind == "error":
                    console.show_toast(msg)
        except queue.Empty:
            pass
        if root.winfo_exists():
            root.after(100, _poll)

    def _on_close() -> None:
        streamer.stop()
        streamer.join(timeout=1.5)
        root.quit()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    streamer.start()
    root.after(100, _poll)
    root.mainloop()
