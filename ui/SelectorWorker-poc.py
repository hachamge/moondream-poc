import tkinter as tk

class CleanDropdown(tk.Canvas):
    def __init__(
        self,
        master,
        options=None,
        selected_id=None,
        width=280,
        on_change=None,
        **kw,
    ):
        super().__init__(
            master,
            width=width,
            height=40,
            bg="#FFFFFF",
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            **kw,
        )
        self.on_change = on_change
        self.items = []
        self.selected = None
        self.popup = None
        self._bind_id = None
        self.w = width
        self.h = 40

        r = 8
        pts = [
            r, 1, width - r, 1, width - 1, 1, width - 1, r,
            width - 1, 39 - r, width - 1, 39, width - r, 39, r, 39,
            1, 39, 1, 39 - r, 1, r, 1, 1,
        ]
        self.pill = self.create_polygon(
            pts, smooth=True, fill="#FFFFFF", outline="#D1D5DB", width=1
        )
        self.title_id = self.create_text(
            14,
            20,
            text="Select...",
            font=("Helvetica", 12, "bold"),
            fill="#111827",
            anchor="w",
        )
        self.icon_id = self.create_text(
            width - 16,
            20,
            text="+",
            font=("Helvetica", 15, "bold"),
            fill="#6B7280",
        )

        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", lambda _e: self._tint_pill("#F9FAFB"))
        self.bind("<Leave>", lambda _e: self._tint_pill("#FFFFFF"))

        if options:
            self.set_options(options, selected_id=selected_id, silent=True)

    def _tint_pill(self, color):
        self.itemconfig(self.pill, fill=color)

    def _toggle(self, _event=None):
        if self.popup:
            self._close()
        else:
            self._open()

    def set_options(self, options, selected_id=None, silent=False):
        self.items = list(options)
        if not self.items:
            return
        match = next(
            (o for o in self.items if o["id"] == selected_id),
            self.items[0],
        )
        self._pick(match, silent=silent)

    def _pick(self, item, silent=False):
        self.selected = item
        self.itemconfig(self.title_id, text=item["label"])
        self._close()
        if not silent and self.on_change:
            self.on_change(item)

    def _open(self):
        if not self.items:
            return
        self.itemconfig(self.pill, outline="#111827")
        self.itemconfig(self.icon_id, text="−")

        self.popup = tk.Toplevel(self)
        self.popup.withdraw()
        self.popup.overrideredirect(True)

        box = tk.Frame(
            self.popup,
            bg="#FFFFFF",
            highlightbackground="#D1D5DB",
            highlightthickness=1,
            padx=6,
            pady=6,
        )
        box.pack(fill="both", expand=True)

        for idx, opt in enumerate(self.items):
            active = self.selected and opt["id"] == self.selected["id"]
            bg = "#F3F4F6" if active else "#FFFFFF"

            row = tk.Frame(box, bg=bg, padx=12, pady=10)
            row.pack(fill="x", pady=(0 if idx == 0 else 2, 0))

            lbl = tk.Label(
                row,
                text=opt["label"],
                font=("Helvetica", 12, "bold"),
                fg="#111827",
                bg=bg,
                anchor="w",
            )
            lbl.pack(fill="x")

            for widget in (row, lbl):
                widget.bind("<Button-1>", lambda _e, o=opt: self._pick(o))
                if not active:
                    widget.bind(
                        "<Enter>",
                        lambda _e, r=row, l=lbl: self._tint_row(
                            r, l, "#F9FAFB"
                        ),
                    )
                    widget.bind(
                        "<Leave>",
                        lambda _e, r=row, l=lbl: self._tint_row(
                            r, l, "#FFFFFF"
                        ),
                    )

        self.popup.update_idletasks()
        menu_w = max(self.w, self.popup.winfo_reqwidth())
        menu_h = self.popup.winfo_reqheight()
        pos_x = self.winfo_rootx()
        pos_y = self.winfo_rooty() + self.h + 4

        self.popup.geometry(f"{menu_w}x{menu_h}+{pos_x}+{pos_y}")
        self.popup.deiconify()
        self._bind_id = self.winfo_toplevel().bind(
            "<Button-1>", self._outside_click, add="+"
        )

    @staticmethod
    def _tint_row(row, label, color):
        row.configure(bg=color)
        label.configure(bg=color)

    def _outside_click(self, event):
        if not self.popup:
            return
        target = str(event.widget)
        if not target.startswith((str(self), str(self.popup))):
            self._close()

    def _close(self):
        if self._bind_id:
            self.winfo_toplevel().unbind("<Button-1>", self._bind_id)
            self._bind_id = None
        if self.popup:
            self.popup.destroy()
            self.popup = None
        self.itemconfig(self.pill, outline="#D1D5DB")
        self.itemconfig(self.icon_id, text="+")


if __name__ == "__main__":
    root = tk.Tk()
    root.geometry("420x240")
    root.configure(bg="#FFFFFF")

    wrap = tk.Frame(root, bg="#FFFFFF")
    wrap.pack(padx=30, pady=32, anchor="w")

    header = tk.Label(
        wrap,
        text="Camera Source / 摄像头选择",
        font=("Helvetica", 15, "bold"),
        fg="#111827",
        bg="#FFFFFF",
    )
    header.pack(anchor="w", pady=(0, 10))

    cams = [
        {"id": "cam_01", "label": "相机 / IP Camera (Channel 101)"},
        {"id": "cam_02", "label": "相机 / IP Camera (Channel 102)"},
    ]
    dropdown = CleanDropdown(
        wrap,
        options=cams,
        selected_id="cam_01",
        on_change=lambda c: print("Selected:", c["id"]),
    )
    dropdown.pack(anchor="w")
    root.mainloop()
