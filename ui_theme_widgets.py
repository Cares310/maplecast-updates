"""
Soni3Laws - Paletas Obsidian Gold / Porcelain Gold, tabla moderna de mapas y asistente inicial.
"""

import tkinter as tk
from tkinter import ttk


def _lerp_hex(c1, c2, t):
    try:
        t = max(0.0, min(1.0, float(t)))
        s1 = str(c1).lstrip("#")
        s2 = str(c2).lstrip("#")
        if len(s1) != 6 or len(s2) != 6:
            return c2
        r1, g1, b1 = int(s1[0:2], 16), int(s1[2:4], 16), int(s1[4:6], 16)
        r2, g2, b2 = int(s2[0:2], 16), int(s2[2:4], 16), int(s2[4:6], 16)
        r = int(round(r1 + (r2 - r1) * t))
        g = int(round(g1 + (g2 - g1) * t))
        b = int(round(b1 + (b2 - b1) * t))
        return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:
        return c2


UI_THEMES = {
    "dark": {
        "BG": "#0B0E14",
        "CARD": "#121620",
        "CARD_ALT": "#181E2B",
        "TAB_BG": "#0F131C",
        "TAB_ACTIVE_BG": "#1B2130",
        "BORDER": "#222B3B",
        "BORDER_HI": "#313E54",
        "DIVIDER": "#1B2230",
        "INPUT_BG": "#0E121A",
        "INPUT_BD": "#293447",
        "TEXT": "#F1F5F9",
        "SEC": "#9AA6B8",
        "MUTED": "#64748B",
        "BRAND": "#E8C476",
        "ACCENT": "#E8C476",
        "SELECT_BG": "#192A42",
        "SELECT_FG": "#FFFFFF",
        "HEADING_BG": "#151B27",
        "HEADING_HOVER": "#1E2636",
        "CHART_BG": "#0D1119",
        "TRACK_BG": "#1A2232",
        "AXIS_COL": "#283447",
        "SCROLL_BG": "#253042",
        "SCROLL_HOVER": "#374762",
        "BTN_BG": "#19202D",
        "BTN_FG": "#E2E8F0",
        "BTN_HOVER": "#232D3F",
        "BTN_BD": "#2B364A",
        "BLUE_BG": "#1D4ED8",
        "BLUE_FG": "#FFFFFF",
        "BLUE_HOVER": "#2563EB",
        "BLUE_BD": "#3B82F6",
        "VIOLET_BG": "#261838",
        "VIOLET_FG": "#E879F9",
        "VIOLET_HOVER": "#35214E",
        "VIOLET_BD": "#743DA8",
        "EMERALD_BG": "#0D2920",
        "EMERALD_FG": "#34D399",
        "EMERALD_BD": "#1D664B",
        "AMBER_BG": "#291F0D",
        "AMBER_FG": "#E8C476",
        "AMBER_BD": "#665021",
        "BLUE_PILL_BG": "#102138",
        "BLUE_PILL_FG": "#60A5FA",
        "BLUE_PILL_BD": "#234673",
        "RED_BTN_BG": "#2B1418",
        "RED_BTN_FG": "#FCA5A5",
        "RED_BTN_HOVER": "#3C1B22",
        "RED_BTN_BD": "#5C262F",
        "TEAL_BTN_BG": "#0D241F",
        "TEAL_BTN_FG": "#2DD4BF",
        "TEAL_BTN_HOVER": "#13352E",
        "TEAL_BTN_BD": "#1E4F44",
        "INDIGO_BTN_BG": "#19203D",
        "INDIGO_BTN_FG": "#A5B4FC",
        "INDIGO_BTN_HOVER": "#232D54",
        "INDIGO_BTN_BD": "#39437A",
        "CTA_IDLE_BG": "#16A368",
        "CTA_IDLE_FG": "#FFFFFF",
        "CTA_IDLE_HOVER": "#1DB878",
        "CTA_IDLE_BD": "#22C57E",
        "CTA_RUN_BG": "#DC2626",
        "CTA_RUN_FG": "#FFFFFF",
        "CTA_RUN_HOVER": "#EF4444",
        "CTA_RUN_BD": "#F87171",
        "IDLE_PILL_BG": "#181E2B",
        "IDLE_PILL_FG": "#94A3B8",
        "IDLE_PILL_BD": "#2B364A",
        "CHECK_SELECT": "#141B27",
        "STATUS_FG": "#8896AA",
        "INFO_FG": "#60A5FA",
        "OK_FG": "#34D399",
        "WARN_FG": "#E8C476",
        "ERR_FG": "#F87171",
        "FSR_FG": "#FB923C",
        "DWM_DARK": 1,
        "DWM_CAPTION": 0x00140E0B,
        "TAGS": {
            "pendiente": ("#121620", "#CBD5E1"),
            "proximo": ("#102036", "#60A5FA"),
            "en_curso": ("#2E2311", "#E8C476"),
            "casteado": ("#0D2920", "#34D399"),
            "fsr": ("#301B10", "#FB923C"),
            "alerta": ("#33141B", "#FDA4AF"),
            "error": ("#321418", "#F87171"),
            "expirado": ("#2E1C0F", "#FB923C"),
        },
        "TABLE_ROW_STYLES": {
            # (row_bg, row_fg, divider_col, pill_bg, pill_bd, pill_fg)
            "casteado":  ("#122D28", "#5CE1A8", "#1C4039", "#194238", "#2D6E5C", "#6EE7B7"),
            "en_curso":  ("#362A16", "#E5BE73", "#4F3D1E", "#4A391C", "#8C6B2C", "#F6D58E"),
            "error":     ("#381E24", "#F29B9B", "#542B34", "#4F262E", "#8A3B48", "#FCA5A5"),
            "alerta":    ("#381E24", "#FDA4AF", "#542B34", "#4F262E", "#8A3B48", "#FDA4AF"),
            "fsr":       ("#362014", "#FB923C", "#52301D", "#4D2B17", "#9A4E22", "#FDBA74"),
            "proximo":   ("#102138", "#60A5FA", "#1B3554", "#163052", "#2D5A8E", "#93C5FD"),
            "expirado":  ("#301D10", "#FB923C", "#4A2C18", "#472915", "#8A4D22", "#FDBA74"),
            "pendiente": ("#121620", "#CBD5E1", "#1E2636", "#1C2333", "#2F3B52", "#94A3B8"),
        },
        "METRIC_WARN_BG": "#30151B",
        "METRIC_WARN_FG": "#FDA4AF",
        "KPI_ACCENTS": {
            "rounds": "#E8C476", "channels": "#34D399", "maps": "#2DD4BF", "speed": "#38BDF8",
            "fsr": "#FB923C", "ocr": "#A78BFA", "incidents": "#E8C476", "session": "#38BDF8",
        },
    },
    "light": {
        "BG": "#F5F6FA",
        "CARD": "#FFFFFF",
        "CARD_ALT": "#F8F9FC",
        "TAB_BG": "#EAECEF",
        "TAB_ACTIVE_BG": "#FFFFFF",
        "BORDER": "#DFE4EE",
        "BORDER_HI": "#C4CDD9",
        "DIVIDER": "#ECEFF5",
        "INPUT_BG": "#FFFFFF",
        "INPUT_BD": "#D5DCE8",
        "TEXT": "#0F172A",
        "SEC": "#475569",
        "MUTED": "#64748B",
        "BRAND": "#9A6B16",
        "ACCENT": "#B88322",
        "SELECT_BG": "#DBEAFE",
        "SELECT_FG": "#0F172A",
        "HEADING_BG": "#F3F5F9",
        "HEADING_HOVER": "#E6EBF3",
        "CHART_BG": "#F8F9FC",
        "TRACK_BG": "#E4E8F0",
        "AXIS_COL": "#CBD5E1",
        "SCROLL_BG": "#CBD5E1",
        "SCROLL_HOVER": "#94A3B8",
        "BTN_BG": "#F3F5F9",
        "BTN_FG": "#1E293B",
        "BTN_HOVER": "#E5E9F1",
        "BTN_BD": "#D5DCE8",
        "BLUE_BG": "#2563EB",
        "BLUE_FG": "#FFFFFF",
        "BLUE_HOVER": "#1D4ED8",
        "BLUE_BD": "#1D4ED8",
        "VIOLET_BG": "#F3E8FF",
        "VIOLET_FG": "#7E22CE",
        "VIOLET_HOVER": "#E9D5FF",
        "VIOLET_BD": "#C084FC",
        "EMERALD_BG": "#DCFCE7",
        "EMERALD_FG": "#15803D",
        "EMERALD_BD": "#86EFAC",
        "AMBER_BG": "#FBF3E0",
        "AMBER_FG": "#9A6B16",
        "AMBER_BD": "#E5CE95",
        "BLUE_PILL_BG": "#DBEAFE",
        "BLUE_PILL_FG": "#1D4ED8",
        "BLUE_PILL_BD": "#93C5FD",
        "RED_BTN_BG": "#FEE2E2",
        "RED_BTN_FG": "#B91C1C",
        "RED_BTN_HOVER": "#FECACA",
        "RED_BTN_BD": "#FCA5A5",
        "TEAL_BTN_BG": "#CCFBF1",
        "TEAL_BTN_FG": "#0F766E",
        "TEAL_BTN_HOVER": "#99F6E4",
        "TEAL_BTN_BD": "#5EEAD4",
        "INDIGO_BTN_BG": "#E0E7FF",
        "INDIGO_BTN_FG": "#3730A3",
        "INDIGO_BTN_HOVER": "#C7D2FE",
        "INDIGO_BTN_BD": "#A5B4FC",
        "CTA_IDLE_BG": "#159962",
        "CTA_IDLE_FG": "#FFFFFF",
        "CTA_IDLE_HOVER": "#108050",
        "CTA_IDLE_BD": "#108050",
        "CTA_RUN_BG": "#DC2626",
        "CTA_RUN_FG": "#FFFFFF",
        "CTA_RUN_HOVER": "#B91C1C",
        "CTA_RUN_BD": "#B91C1C",
        "IDLE_PILL_BG": "#EAECEF",
        "IDLE_PILL_FG": "#475569",
        "IDLE_PILL_BD": "#D5DCE8",
        "CHECK_SELECT": "#FFFFFF",
        "STATUS_FG": "#475569",
        "INFO_FG": "#1D4ED8",
        "OK_FG": "#15803D",
        "WARN_FG": "#9A6B16",
        "ERR_FG": "#DC2626",
        "FSR_FG": "#C2410C",
        "DWM_DARK": 0,
        "DWM_CAPTION": 0x00FAF6F5,
        "TAGS": {
            "pendiente": ("#FFFFFF", "#1E293B"),
            "proximo": ("#EFF6FF", "#1D4ED8"),
            "en_curso": ("#FEF3C7", "#92400E"),
            "casteado": ("#DCFCE7", "#166534"),
            "fsr": ("#FFEDD5", "#9A3412"),
            "alerta": ("#FFE4E6", "#9F1239"),
            "error": ("#FEE2E2", "#991B1B"),
            "expirado": ("#FFEDD5", "#C2410C"),
        },
        "TABLE_ROW_STYLES": {
            # (row_bg, row_fg, divider_col, pill_bg, pill_bd, pill_fg)
            "casteado":  ("#ECFDF5", "#047857", "#D1FAE5", "#D1FAE5", "#6EE7B7", "#065F46"),
            "en_curso":  ("#FFFBEB", "#B45309", "#FDE68A", "#FEF3C7", "#FCD34D", "#92400E"),
            "error":     ("#FEF2F2", "#B91C1C", "#FECACA", "#FEE2E2", "#FCA5A5", "#991B1B"),
            "alerta":    ("#FFF1F2", "#BE123C", "#FECDD3", "#FFE4E6", "#FDA4AF", "#9F1239"),
            "fsr":       ("#FFF7ED", "#C2410C", "#FED7AA", "#FFEDD5", "#FDBA74", "#9A3412"),
            "proximo":   ("#EFF6FF", "#1D4ED8", "#DBEAFE", "#DBEAFE", "#93C5FD", "#1E40AF"),
            "expirado":  ("#FFF7ED", "#C2410C", "#FED7AA", "#FFEDD5", "#FDBA74", "#9A3412"),
            "pendiente": ("#FFFFFF", "#1E293B", "#E8EDF5", "#F1F5F9", "#CBD5E1", "#475569"),
        },
        "METRIC_WARN_BG": "#FEE2E2",
        "METRIC_WARN_FG": "#991B1B",
        "KPI_ACCENTS": {
            "rounds": "#2563EB", "channels": "#059669", "maps": "#0D9488", "speed": "#0284C7",
            "fsr": "#EA580C", "ocr": "#7C3AED", "incidents": "#D97706", "session": "#C026D3",
        },
    },
}


class LiveMapTableCanvas(tk.Frame):
    """Tabla moderna con filas tintadas, divisores 1px y pills redondeados para Estado (Dark y Light)."""

    ROW_H = 34
    HDR_H = 30

    def __init__(self, parent, theme=None):
        T = theme or UI_THEMES["dark"]
        super().__init__(parent, bg=T["CARD"], bd=0, highlightthickness=0)
        self._theme = T
        self._items = []
        self._items_by_iid = {}
        self._timer_text_ids = {}
        self._selected_iid = None
        self._hover_iid = None
        self._img_refs = {}
        self._row_redraw_pending = False
        self._last_width = 0

        self._hdr_canvas = tk.Canvas(
            self, height=self.HDR_H, bg=T["HEADING_BG"],
            highlightthickness=0, bd=0,
        )
        self._hdr_canvas.pack(fill="x", side="top")

        body_wrap = tk.Frame(self, bg=T["CARD"], bd=0, highlightthickness=0)
        body_wrap.pack(fill="both", expand=True)

        self._body_canvas = tk.Canvas(
            body_wrap, bg=T["CARD"], highlightthickness=0, bd=0,
        )
        self._sb = ttk.Scrollbar(
            body_wrap, orient="vertical", command=self._body_canvas.yview,
            style="Live.Vertical.TScrollbar",
        )
        self._body_canvas.configure(yscrollcommand=self._sb.set)
        self._body_canvas.pack(side="left", fill="both", expand=True)
        self._sb.pack(side="right", fill="y")

        try:
            import tkinter.font as tkfont
            self._font_hdr = tkfont.Font(family="Segoe UI", size=8, weight="bold")
            self._font_row = tkfont.Font(family="Segoe UI", size=9)
            self._font_pill = tkfont.Font(family="Segoe UI", size=8, weight="bold")
        except Exception:
            self._font_hdr = ("Segoe UI", 8, "bold")
            self._font_row = ("Segoe UI", 9)
            self._font_pill = ("Segoe UI", 8, "bold")

        self._hdr_canvas.bind("<Configure>", lambda _e: self._draw_header())
        self._body_canvas.bind("<Configure>", self._on_body_configure)
        self._body_canvas.bind("<Button-1>", self._on_click)
        self._body_canvas.bind("<Motion>", self._on_motion)
        self._body_canvas.bind("<Leave>", self._on_leave)
        self._body_canvas.bind("<MouseWheel>", self._on_mousewheel)

    def _col_layout(self, width):
        w = max(460, int(width or 610))
        c_num = 36
        c_timer = 86
        c_status = 180
        c_ch = 112
        c_map = max(120, w - (c_num + c_ch + c_status + c_timer))
        x_num = 0
        x_map = x_num + c_num
        x_ch = x_map + c_map
        x_status = x_ch + c_ch
        x_timer = x_status + c_status
        return {
            "w": w,
            "num": (x_num, c_num),
            "map": (x_map, c_map),
            "ch": (x_ch, c_ch),
            "status": (x_status, c_status),
            "timer": (x_timer, c_timer),
        }

    def _draw_header(self):
        T = self._theme
        c = self._hdr_canvas
        c.delete("all")
        w = max(460, int(c.winfo_width() or self._last_width or 610))
        lay = self._col_layout(w)
        cy = self.HDR_H // 2
        c.create_rectangle(0, 0, w, self.HDR_H, fill=T["HEADING_BG"], outline="")
        c.create_text(lay["num"][0] + lay["num"][1] / 2.0, cy, text="#", fill=T["SEC"], font=self._font_hdr)
        c.create_text(lay["map"][0] + 10, cy, text="Mapa", fill=T["SEC"], anchor="w", font=self._font_hdr)
        c.create_text(lay["ch"][0] + lay["ch"][1] / 2.0, cy, text="Canales", fill=T["SEC"], font=self._font_hdr)
        c.create_text(lay["status"][0] + lay["status"][1] / 2.0, cy, text="Estado", fill=T["SEC"], font=self._font_hdr)
        c.create_text(lay["timer"][0] + lay["timer"][1] / 2.0, cy, text="Totem (10m)", fill=T["SEC"], font=self._font_hdr)
        c.create_line(0, self.HDR_H - 1, w, self.HDR_H - 1, fill=T["BORDER"], width=1)

    @staticmethod
    def _draw_capsule(cvs, cx, cy, pw, ph, fill, outline):
        r = int(round(ph / 2.0))
        ph_i = r * 2
        x0 = int(round(cx - pw / 2.0))
        x1 = int(round(cx + pw / 2.0))
        y0 = int(round(cy - r))
        y1 = y0 + ph_i
        cvs.create_oval(x0, y0, x0 + ph_i, y1, fill=fill, outline=fill, width=1)
        cvs.create_oval(x1 - ph_i, y0, x1, y1, fill=fill, outline=fill, width=1)
        cvs.create_rectangle(x0 + r, y0, x1 - r, y1, fill=fill, outline=fill, width=0)
        cvs.create_arc(x0, y0, x0 + ph_i, y1, start=90, extent=180, style="arc", outline=outline, width=1)
        cvs.create_arc(x1 - ph_i, y0, x1, y1, start=270, extent=180, style="arc", outline=outline, width=1)
        cvs.create_line(x0 + r, y0, x1 - r, y0, fill=outline, width=1)
        cvs.create_line(x0 + r, y1, x1 - r, y1, fill=outline, width=1)

    def _measure_text(self, font_obj, text):
        try:
            if hasattr(font_obj, "measure"):
                return int(font_obj.measure(str(text or "")))
        except Exception:
            pass
        return int(len(str(text or "")) * 6.5)

    def _truncate_text(self, font_obj, text, max_px):
        s = str(text or "")
        if max_px <= 18 or self._measure_text(font_obj, s) <= max_px:
            return s
        while len(s) > 1 and self._measure_text(font_obj, s + "…") > max_px:
            s = s[:-1]
        return s.rstrip() + "…"

    def _style_for_tag(self, tag):
        styles = self._theme.get("TABLE_ROW_STYLES") or {}
        if tag in styles:
            return styles[tag]
        return styles.get("pendiente", ("#121620", "#CBD5E1", "#1E2636", "#1C2333", "#2F3B52", "#94A3B8"))

    def _schedule_redraw(self):
        if self._row_redraw_pending:
            return
        self._row_redraw_pending = True
        try:
            self.after_idle(self._redraw_rows)
        except Exception:
            self._row_redraw_pending = False

    def _redraw_rows(self):
        self._row_redraw_pending = False
        T = self._theme
        c = self._body_canvas
        try:
            if not c.winfo_exists():
                return
            c.delete("all")
            self._timer_text_ids.clear()
            w = max(460, int(c.winfo_width() or self._last_width or 610))
            lay = self._col_layout(w)
            n = len(self._items)
            total_h = max(int(c.winfo_height() or 0), n * self.ROW_H)
            c.create_rectangle(0, 0, w, total_h, fill=T["CARD"], outline="")

            for idx, item in enumerate(self._items):
                iid = item["iid"]
                y0 = idx * self.ROW_H
                y1 = y0 + self.ROW_H
                cy = y0 + self.ROW_H / 2.0
                vals = item["values"]
                tag = item["tags"][0] if item["tags"] else "pendiente"
                row_bg, row_fg, div_col, pill_bg, pill_bd, pill_fg = self._style_for_tag(tag)
                is_sel = (iid == self._selected_iid)
                is_hov = (iid == self._hover_iid and not is_sel)

                fill_bg = row_bg
                if is_hov:
                    fill_bg = _lerp_hex(row_bg, "#FFFFFF" if T.get("DWM_DARK") else "#0F172A", 0.05)
                c.create_rectangle(0, y0, w, y1, fill=fill_bg, outline="")
                if is_sel:
                    c.create_rectangle(0, y0, 3, y1, fill=T["ACCENT"], outline="")
                c.create_line(0, y1 - 1, w, y1 - 1, fill=div_col, width=1)

                num_s = str(vals[0]) if len(vals) > 0 else str(idx + 1)
                map_s = str(vals[1]) if len(vals) > 1 else ""
                ch_s = str(vals[2]) if len(vals) > 2 else ""
                st_s = str(vals[3]) if len(vals) > 3 else ""
                tm_s = str(vals[4]) if len(vals) > 4 else "--:--"

                c.create_text(lay["num"][0] + lay["num"][1] / 2.0, cy, text=num_s, fill=row_fg, font=self._font_row)

                mx = lay["map"][0] + 10
                max_map_px = lay["map"][1] - 18
                img = item.get("image")
                if img is not None:
                    self._img_refs[iid] = img
                    c.create_image(mx + 9, cy, image=img, anchor="center")
                    mx += 24
                    max_map_px -= 24
                map_disp = self._truncate_text(self._font_row, map_s, max_map_px)
                c.create_text(mx, cy, text=map_disp, fill=row_fg, anchor="w", font=self._font_row)

                ch_disp = self._truncate_text(self._font_row, ch_s, lay["ch"][1] - 10)
                c.create_text(lay["ch"][0] + lay["ch"][1] / 2.0, cy, text=ch_disp, fill=row_fg, font=self._font_row)

                if st_s:
                    st_disp = self._truncate_text(self._font_pill, st_s, lay["status"][1] - 26)
                    tw = self._measure_text(self._font_pill, st_disp)
                    pw = max(78, min(lay["status"][1] - 12, tw + 22))
                    ph = 22
                    pcx = lay["status"][0] + lay["status"][1] / 2.0
                    self._draw_capsule(c, pcx, cy, pw, ph, pill_bg, pill_bd)
                    c.create_text(pcx, cy, text=st_disp, fill=pill_fg, font=self._font_pill)

                tid = c.create_text(lay["timer"][0] + lay["timer"][1] / 2.0, cy, text=tm_s, fill=row_fg, font=self._font_row)
                self._timer_text_ids[iid] = tid

            c.configure(scrollregion=(0, 0, w, max(1, n * self.ROW_H)))
        except (RuntimeError, tk.TclError):
            pass

    def _on_body_configure(self, event):
        if abs(int(event.width) - self._last_width) >= 2:
            self._last_width = int(event.width)
            self._draw_header()
            self._schedule_redraw()

    def _row_iid_at_y(self, y_canvas):
        idx = int(y_canvas // self.ROW_H)
        if 0 <= idx < len(self._items):
            return self._items[idx]["iid"]
        return None

    def _on_click(self, event):
        yc = self._body_canvas.canvasy(event.y)
        iid = self._row_iid_at_y(yc)
        if iid != self._selected_iid:
            self._selected_iid = iid
            self._schedule_redraw()

    def _on_motion(self, event):
        yc = self._body_canvas.canvasy(event.y)
        iid = self._row_iid_at_y(yc)
        if iid != self._hover_iid:
            self._hover_iid = iid
            self._schedule_redraw()

    def _on_leave(self, _event):
        if self._hover_iid is not None:
            self._hover_iid = None
            self._schedule_redraw()

    def _on_mousewheel(self, event):
        try:
            self._body_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except Exception:
            pass

    def get_children(self):
        return tuple(it["iid"] for it in self._items)

    def delete(self, *iids):
        if not iids:
            return
        rm = set(str(x) for x in iids)
        self._items = [it for it in self._items if it["iid"] not in rm]
        for x in rm:
            self._items_by_iid.pop(x, None)
            self._img_refs.pop(x, None)
            self._timer_text_ids.pop(x, None)
        if self._selected_iid in rm:
            self._selected_iid = None
        if self._hover_iid in rm:
            self._hover_iid = None
        self._schedule_redraw()

    def insert(self, _parent, index, iid=None, text="", image=None, values=(), tags=()):
        rid = str(iid) if iid is not None else str(len(self._items))
        item = {
            "iid": rid,
            "text": str(text or ""),
            "image": image,
            "values": list(values or ()),
            "tags": tuple(tags or ()),
        }
        if rid in self._items_by_iid:
            self.delete(rid)
        if index == "end" or not isinstance(index, int):
            self._items.append(item)
        else:
            self._items.insert(max(0, index), item)
        self._items_by_iid[rid] = item
        self._schedule_redraw()
        return rid

    def set(self, iid, column, value):
        item = self._items_by_iid.get(str(iid))
        if item is None:
            return
        col_map = {"step": 0, "map": 1, "channels": 2, "status": 3, "timer": 4}
        ci = col_map.get(column)
        if ci is None:
            return
        while len(item["values"]) <= ci:
            item["values"].append("")
        new_val = str(value)
        if item["values"][ci] == new_val:
            return
        item["values"][ci] = new_val
        if column == "timer" and str(iid) in self._timer_text_ids:
            try:
                self._body_canvas.itemconfigure(self._timer_text_ids[str(iid)], text=new_val)
                return
            except Exception:
                pass
        self._schedule_redraw()

    def item(self, iid, tags=None):
        it = self._items_by_iid.get(str(iid))
        if it is None:
            return {}
        if tags is not None:
            new_tags = tuple(tags)
            if it["tags"] != new_tags:
                it["tags"] = new_tags
                self._schedule_redraw()
        return dict(it)

    def see(self, iid):
        it = self._items_by_iid.get(str(iid))
        if it is None:
            return
        try:
            idx = self._items.index(it)
            total_h = max(1, len(self._items) * self.ROW_H)
            view_h = max(1, int(self._body_canvas.winfo_height() or self.ROW_H * 6))
            if total_h <= view_h:
                return
            y0 = idx * self.ROW_H
            y1 = y0 + self.ROW_H
            top_f, bot_f = self._body_canvas.yview()
            top_y = top_f * total_h
            bot_y = bot_f * total_h
            if y0 < top_y:
                self._body_canvas.yview_moveto(max(0.0, y0 / float(total_h)))
            elif y1 > bot_y:
                self._body_canvas.yview_moveto(max(0.0, (y1 - view_h) / float(total_h)))
        except Exception:
            pass

    def selection(self):
        if self._selected_iid is not None and self._selected_iid in self._items_by_iid:
            return (self._selected_iid,)
        return ()

    def yview(self, *args):
        return self._body_canvas.yview(*args)

    def configure(self, cnf=None, **kw):
        if "yscrollcommand" in kw:
            self._body_canvas.configure(yscrollcommand=kw.pop("yscrollcommand"))
        return super().configure(cnf, **kw)


def _draw_maxiv_badge(parent, theme_name="dark"):
    """Renderiza el sello oficial 'Desarrollado por MaxiV Studio' con texto real y logo vector."""
    is_dark = (str(theme_name or "dark").lower() == "dark")
    bg = "#161B26" if is_dark else "#FFFFFF"
    bd = "#2D3748" if is_dark else "#E2E8F0"
    muted = "#94A3B8" if is_dark else "#64748B"
    brand_fg = "#FFFFFF" if is_dark else "#1D1D1F"
    parent_bg = parent.cget("bg")

    pill = tk.Frame(parent, bg=bg, highlightbackground=bd, highlightthickness=1, padx=10, pady=3)
    tk.Label(pill, text="Desarrollado por", font=("Segoe UI", 7), fg=muted, bg=bg).pack(side="left", padx=(0, 6))
    cv = tk.Canvas(pill, width=16, height=16, bg=bg, highlightthickness=0, bd=0)
    cv.pack(side="left", padx=(0, 5))
    cv.create_rectangle(1, 1, 15, 15, fill="#161618", outline="#44444A", width=1)
    cv.create_line(3.5, 11.5, 3.5, 4.5, 8, 7.8, 12.5, 4.5, 12.5, 11.5, fill="#F5F5F7", width=1.6, capstyle="round", joinstyle="round")
    cv.create_line(5.6, 8.0, 8, 11.5, 10.4, 8.0, fill="#2997FF", width=1.6, capstyle="round", joinstyle="round")
    tk.Label(pill, text="Maxi", font=("Segoe UI", 7, "bold"), fg=brand_fg, bg=bg).pack(side="left")
    tk.Label(pill, text="V", font=("Segoe UI", 7, "bold"), fg="#0071E3", bg=bg).pack(side="left")
    tk.Label(pill, text=" Studio", font=("Segoe UI", 7, "bold"), fg=brand_fg, bg=bg).pack(side="left")
    _ = parent_bg
    return pill


class OnboardingWizardDialog:
    """Asistente de bienvenida en 3 pasos para clientes nuevos (Tampermonkey → Teclas → Auto-Detectar)."""

    STEP_TITLES = (
        "1 · Conectar Tampermonkey",
        "2 · Teclas del juego",
        "3 · Calibrar y comprobar",
    )

    def __init__(self, app, parent=None):
        self.app = app
        self.root = parent or app.root
        self.theme_name = app._get_theme_name() if hasattr(app, "_get_theme_name") else "dark"
        self.T = UI_THEMES.get(self.theme_name, UI_THEMES["dark"])
        self.current_step = 0
        self.completed = False

        T = self.T
        self.win = tk.Toplevel(self.root)
        self.win.title("Asistente inicial — Soni3Laws")
        self.win.configure(bg=T["BG"])
        self.win.geometry("560x430")
        self.win.resizable(False, False)
        self.win.transient(self.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        # Cabecera + barra de progreso de 3 pasos
        hdr = tk.Frame(self.win, bg=T["BG"], padx=20, pady=14)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Bienvenido a Soni3Laws", font=("Segoe UI", 13, "bold"), fg=T["BRAND"], bg=T["BG"], anchor="w").pack(fill="x")
        tk.Label(hdr, text="Configuración rápida en 3 pasos para empezar sin complicaciones.", font=("Segoe UI", 8), fg=T["SEC"], bg=T["BG"], anchor="w").pack(fill="x", pady=(2, 10))

        self._step_pills = []
        p_row = tk.Frame(hdr, bg=T["BG"])
        p_row.pack(fill="x")
        for idx, st_txt in enumerate(self.STEP_TITLES):
            lbl = tk.Label(
                p_row, text=st_txt, font=("Segoe UI", 7, "bold"),
                padx=8, pady=4, bd=0, highlightthickness=1,
            )
            lbl.pack(side="left", expand=True, fill="x", padx=(0 if idx == 0 else 6, 0))
            self._step_pills.append(lbl)

        self._body = tk.Frame(self.win, bg=T["CARD"], highlightbackground=T["BORDER"], highlightthickness=1, padx=20, pady=16)
        self._body.pack(fill="both", expand=True, padx=20, pady=(0, 12))

        # Pie con navegación + sello MaxiV Studio
        foot = tk.Frame(self.win, bg=T["BG"], padx=20, pady=10)
        foot.pack(fill="x")

        badge = _draw_maxiv_badge(foot, theme_name=self.theme_name)
        badge.pack(side="left")

        btn_box = tk.Frame(foot, bg=T["BG"])
        btn_box.pack(side="right")

        self._btn_back = tk.Button(
            btn_box, text="Atrás", command=self.prev_step,
            font=("Segoe UI", 8, "bold"), bg=T["BTN_BG"], fg=T["BTN_FG"],
            activebackground=T["BTN_HOVER"], activeforeground=T["BTN_FG"],
            relief="flat", bd=0, padx=14, pady=6, cursor="hand2",
            highlightbackground=T["BTN_BD"], highlightthickness=1,
        )
        self._btn_back.pack(side="left", padx=(0, 8))

        self._btn_next = tk.Button(
            btn_box, text="Siguiente →", command=self.next_step,
            font=("Segoe UI", 8, "bold"), bg=T["BLUE_BG"], fg=T["BLUE_FG"],
            activebackground=T["BLUE_HOVER"], activeforeground=T["BLUE_FG"],
            relief="flat", bd=0, padx=16, pady=6, cursor="hand2",
            highlightbackground=T["BLUE_BD"], highlightthickness=1,
        )
        self._btn_next.pack(side="left")

        self.show_step(0)

    def _clear_body(self):
        for w in self._body.winfo_children():
            w.destroy()

    def _update_step_pills(self):
        T = self.T
        for idx, lbl in enumerate(self._step_pills):
            if idx == self.current_step:
                lbl.config(bg=T["AMBER_BG"], fg=T["ACCENT"], highlightbackground=T["AMBER_BD"])
            elif idx < self.current_step:
                lbl.config(bg=T["EMERALD_BG"], fg=T["OK_FG"], highlightbackground=T["EMERALD_BD"])
            else:
                lbl.config(bg=T["CARD"], fg=T["MUTED"], highlightbackground=T["BORDER"])

    def show_step(self, idx):
        self.current_step = max(0, min(2, int(idx)))
        self._update_step_pills()
        self._clear_body()
        T = self.T

        if self.current_step == 0:
            tk.Label(self._body, text="Conecta inaribot.io con Tampermonkey", font=("Segoe UI", 10, "bold"), fg=T["TEXT"], bg=T["CARD"], anchor="w").pack(fill="x", pady=(0, 8))
            steps = (
                "1. Instala la extensión Tampermonkey en Chrome, Edge o Brave.",
                "2. Pulsa 'Copiar Script (v5.7)' abajo.",
                "3. En Tampermonkey → Crear nuevo script → pega todo → Ctrl+S.",
                "4. Abre o recarga inaribot.io/worker (desde v5.7 se auto-actualiza solo).",
            )
            for ln in steps:
                tk.Label(self._body, text=ln, font=("Segoe UI", 8), fg=T["SEC"], bg=T["CARD"], anchor="w", justify="left").pack(fill="x", pady=2)

            act = tk.Frame(self._body, bg=T["CARD"])
            act.pack(fill="x", pady=(16, 10))
            tk.Button(
                act, text="📋 Copiar Script (v5.7)",
                command=lambda: getattr(self.app, "copy_userscript_to_clipboard", lambda: None)(),
                font=("Segoe UI", 9, "bold"), bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"],
                activebackground=T["INDIGO_BTN_HOVER"], activeforeground=T["INDIGO_BTN_FG"],
                relief="flat", bd=0, padx=14, pady=8, cursor="hand2",
                highlightbackground=T["INDIGO_BTN_BD"], highlightthickness=1,
            ).pack(side="left")

            b_ok = float(getattr(self.app, "_bridge_ts", 0.0) or 0.0) > 0
            st_txt = f"● Web Bridge conectado ({getattr(self.app, '_bridge_worker', '') or 'Auto'})" if b_ok else "○ Esperando señal de inaribot.io..."
            st_fg = T["OK_FG"] if b_ok else T["MUTED"]
            tk.Label(self._body, text=st_txt, font=("Segoe UI", 8, "bold"), fg=st_fg, bg=T["CARD"], anchor="w").pack(fill="x", pady=(6, 0))

        elif self.current_step == 1:
            tk.Label(self._body, text="Verifica tus teclas dentro de MapleStory", font=("Segoe UI", 10, "bold"), fg=T["TEXT"], bg=T["CARD"], anchor="w").pack(fill="x", pady=(0, 6))
            tk.Label(self._body, text="Si usas las teclas estándar, déjalas tal cual. Puedes cambiarlas después en Ajustes.", font=("Segoe UI", 8), fg=T["SEC"], bg=T["CARD"], anchor="w").pack(fill="x", pady=(0, 12))

            grid = tk.Frame(self._body, bg=T["CARD"])
            grid.pack(fill="x")
            grid.columnconfigure(1, weight=1)
            grid.columnconfigure(3, weight=1)

            key_specs = (
                ("Frenzy:", "frenzy_key_var"),
                ("FSR:", "fsr_key_var"),
                ("Cambio CH:", "channel_key_var"),
                ("Town (Ciudad):", "town_key_var"),
                ("World Map:", "world_map_key_var"),
                ("Familiares (F7):", "familiar_key_var"),
                ("Buff Ciudad:", "town_buff_f6_key_var"),
                ("Skill Pasiva:", "passive_skill_key_var"),
            )
            for i, (lbl_txt, var_attr) in enumerate(key_specs):
                var = getattr(self.app, var_attr, None)
                if var is None:
                    continue
                r, c_pair = divmod(i, 2)
                tk.Label(grid, text=lbl_txt, font=("Segoe UI", 8), fg=T["SEC"], bg=T["CARD"], anchor="w").grid(row=r, column=c_pair * 2, sticky="w", padx=(0, 6), pady=5)
                tk.Entry(
                    grid, textvariable=var, width=10,
                    font=("Segoe UI", 8, "bold"), bg=T["INPUT_BG"], fg=T["TEXT"],
                    insertbackground=T["TEXT"], bd=0, relief="flat", justify="center",
                    highlightbackground=T["INPUT_BD"], highlightcolor=T["ACCENT"], highlightthickness=1,
                ).grid(row=r, column=c_pair * 2 + 1, sticky="ew", padx=(0, 18 if c_pair == 0 else 0), pady=5, ipady=3)

        else:
            tk.Label(self._body, text="Auto-detectar juego y hacer chequeo rápido", font=("Segoe UI", 10, "bold"), fg=T["TEXT"], bg=T["CARD"], anchor="w").pack(fill="x", pady=(0, 6))
            tk.Label(self._body, text="Deja la ventana de MapleStory visible en pantalla (sin otras ventanas encima) y pulsa Auto-Detectar.", font=("Segoe UI", 8), fg=T["SEC"], bg=T["CARD"], anchor="w", wraplength=480, justify="left").pack(fill="x", pady=(0, 14))

            act = tk.Frame(self._body, bg=T["CARD"])
            act.pack(fill="x", pady=(0, 12))
            tk.Button(
                act, text="🎯 Auto-Detectar ahora",
                command=lambda: getattr(self.app, "auto_calibrate_game_and_channels", lambda: None)(),
                font=("Segoe UI", 9, "bold"), bg=T["BLUE_BG"], fg=T["BLUE_FG"],
                activebackground=T["BLUE_HOVER"], activeforeground=T["BLUE_FG"],
                relief="flat", bd=0, padx=14, pady=8, cursor="hand2",
                highlightbackground=T["BLUE_BD"], highlightthickness=1,
            ).pack(side="left")
            tk.Button(
                act, text="🩺 Chequeo rápido",
                command=lambda: getattr(self.app, "show_preflight_diagnostic_modal", lambda: None)(),
                font=("Segoe UI", 9, "bold"), bg=T["EMERALD_BG"], fg=T["OK_FG"],
                activebackground=T["TEAL_BTN_HOVER"], activeforeground=T["OK_FG"],
                relief="flat", bd=0, padx=14, pady=8, cursor="hand2",
                highlightbackground=T["EMERALD_BD"], highlightthickness=1,
            ).pack(side="left", padx=(10, 0))

            cal_txt = "Calibración pendiente."
            if hasattr(self.app, "get_calibration_summary"):
                ok_c, lbl_c, miss_c = self.app.get_calibration_summary()
                cal_txt = f"Estado actual: {lbl_c}" if ok_c else f"Estado actual: {lbl_c} ({', '.join(miss_c)})"
            tk.Label(self._body, text=cal_txt, font=("Segoe UI", 8), fg=T["SEC"], bg=T["CARD"], anchor="w", wraplength=480, justify="left").pack(fill="x", pady=(6, 0))
            tk.Label(self._body, text="Al pulsar Finalizar se guardarán tus ajustes y podrás abrir este asistente de nuevo en Ajustes.", font=("Segoe UI", 7), fg=T["MUTED"], bg=T["CARD"], anchor="w", wraplength=480, justify="left").pack(fill="x", pady=(10, 0))

        # Botones de navegación
        if self.current_step == 0:
            self._btn_back.config(state="disabled")
        else:
            self._btn_back.config(state="normal")
        if self.current_step == 2:
            self._btn_next.config(
                text="Finalizar ✓", bg=T["CTA_IDLE_BG"], fg=T["CTA_IDLE_FG"],
                activebackground=T["CTA_IDLE_HOVER"], highlightbackground=T["CTA_IDLE_BD"],
                command=self.finish,
            )
        else:
            self._btn_next.config(
                text="Siguiente →", bg=T["BLUE_BG"], fg=T["BLUE_FG"],
                activebackground=T["BLUE_HOVER"], highlightbackground=T["BLUE_BD"],
                command=self.next_step,
            )

    def prev_step(self):
        if self.current_step > 0:
            self.show_step(self.current_step - 1)

    def next_step(self):
        if self.current_step < 2:
            self.show_step(self.current_step + 1)

    def finish(self):
        self.completed = True
        try:
            if hasattr(self.app, "save_config"):
                self.app.save_config({"onboarding_completed": True})
            elif hasattr(self.app, "cfg"):
                self.app.cfg["onboarding_completed"] = True
            if hasattr(self.app, "set_status"):
                self.app.set_status("✅ Asistente inicial completado. ¡Listo para iniciar!", self.T["OK_FG"])
        except Exception:
            pass
        self.close()

    def close(self):
        try:
            if self.win.winfo_exists():
                self.win.destroy()
        except Exception:
            pass
