"""
MapleCast Live Board - Motor de Visión OpenCV (vision_cv.py)
Detección vectorizada rápida de estados de pantalla, botones y popups bloqueantes,
más diagnósticos visuales anotados en debug_cv/ cuando ocurre un fallo real.
"""

import base64
import datetime
import os
import re
import time

try:
    import cv2
    import numpy as np
    CV_AVAILABLE = True
except Exception:
    cv2 = None
    np = None
    CV_AVAILABLE = False


def to_bgr(img):
    """Convierte PIL.Image (RGB) o np.ndarray a matriz BGR uint8 de OpenCV."""
    if not CV_AVAILABLE or img is None:
        return None
    if isinstance(img, np.ndarray):
        if img.ndim == 2:
            return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        if img.shape[2] == 4:
            return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        return img
    arr = np.asarray(img.convert("RGB"))
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def _mask_excluded_rects(bgr, exclude_rect=None):
    """Devuelve una copia BGR con una o varias regiones (x0, y0, x1, y1) puestas en negro."""
    if not exclude_rect:
        return bgr
    out = bgr.copy()
    h, w = out.shape[:2]
    rects = (
        [exclude_rect]
        if (len(exclude_rect) == 4 and isinstance(exclude_rect[0], (int, float)))
        else list(exclude_rect)
    )
    for rect in rects:
        if not rect or len(rect) != 4:
            continue
        ex0 = max(0, min(w, int(rect[0])))
        ey0 = max(0, min(h, int(rect[1])))
        ex1 = max(0, min(w, int(rect[2])))
        ey1 = max(0, min(h, int(rect[3])))
        if ex1 > ex0 and ey1 > ey0:
            out[ey0:ey1, ex0:ex1] = 0
    return out


def detect_game_viewport_cv(img, exclude_rect=None):
    """
    Detecta visualmente el viewport de MapleStory (incluso dentro de Chrome Remote Desktop
    o cualquier resolución) anclado en el par barra HP roja + barra MP azul del HUD.
    Devuelve {"rect": (x, y, w, h), "focus": (fx, fy), "hp_bar": (x0, y0, bw, bh)} o None.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        if exclude_rect:
            bgr = _mask_excluded_rects(bgr, exclude_rect)
        hh, ww = bgr.shape[:2]
        if ww < 400 or hh < 300:
            return None

        b, g, r = cv2.split(bgr)
        bi, gi, ri = b.astype(np.int16), g.astype(np.int16), r.astype(np.int16)
        hp = ((ri > 142) & ((ri - gi) > 42) & ((ri - bi) > 28)).astype(np.uint8) * 255
        hp_c = cv2.morphologyEx(hp, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (19, 3)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(hp_c, connectivity=8)

        best = None
        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (14 <= bw <= 280 and 4 <= bh <= 24 and area >= 45):
                continue
            if y0 < int(hh * 0.25):
                continue
            by0, by1 = min(hh - 1, y0 + bh), min(hh, y0 + bh + 22)
            if (by1 - by0) < 4:
                continue
            sub_b = bi[by0:by1, x0:x0 + bw]
            sub_r = ri[by0:by1, x0:x0 + bw]
            mp_r = float(((sub_b > 118) & ((sub_b - sub_r) > 35)).mean())
            if mp_r < 0.20:
                continue

            # Medir ancho completo de la barra azul MP para no encoger el viewport si la vida está baja
            mx0 = max(0, int(x0) - 40)
            mx1 = min(ww, int(x0 + bw) + 110)
            mp_band = (bi[by0:by1, mx0:mx1] > 118) & ((bi[by0:by1, mx0:mx1] - ri[by0:by1, mx0:mx1]) > 35)
            mp_cols = np.where(mp_band.mean(axis=0) >= 0.20)[0]
            mp_bw = int(mp_cols[-1] - mp_cols[0] + 1) if len(mp_cols) >= 10 else int(bw)

            lx0, lx1 = max(0, int(x0) - 45), max(1, int(x0) - 4)
            hud_dark = (
                float(((ri[y0:by1, lx0:lx1] < 95) & (gi[y0:by1, lx0:lx1] < 95) & (bi[y0:by1, lx0:lx1] < 105)).mean())
                if (lx1 > lx0) else 0.0
            )
            if hud_dark < 0.35:
                continue
            score = mp_r * (1.0 + hud_dark) * min(2.0, max(bw, mp_bw) / 80.0)
            if best is None or score > best[0]:
                best = (score, int(x0), int(y0), int(bw), int(bh), mp_bw)

        tb = detect_maple_titlebar_cv(bgr)
        titlebar_focus = (
            (int(tb[0] + tb[2] * 0.35), max(4, int(tb[1] - 11)))
            if tb is not None else None
        )

        if best is None:
            if tb is not None:
                cx, cy, cw = tb
                est_h = min(hh - cy, int(round(cw * 0.62)))
                eh = max(240, int(est_h))
                s_mm = max(0.75, min(1.8, cw / 705.0))
                minimap_focus = (
                    int(min(ww - 10, cx + round(52 * s_mm))),
                    int(min(hh - 10, cy + round(58 * s_mm))),
                )
                center_right_focus = (
                    int(min(ww - 20, cx + round(cw * 0.57))),
                    int(min(hh - 20, cy + round(eh * 0.50))),
                )
                return {
                    "rect": (int(cx), int(cy), int(cw), int(eh)),
                    "focus": (int(cx + cw * 0.45), int(cy + max(120, eh * 0.48))),
                    "titlebar_focus": titlebar_focus,
                    "hud_focus": None,
                    "minimap_focus": minimap_focus,
                    "center_right_focus": center_right_focus,
                    "hp_bar": None,
                }
            return None
        _, x0, y0, bw, bh, mp_bw = best
        bar_w = max(bw, mp_bw, 125)
        scale = max(0.85, min(1.8, bar_w / 132.0))
        est_w = min(ww, int(round(880 * scale)))
        est_h = min(hh, int(round(560 * scale)))
        cx = x0 + max(bw, mp_bw) // 2
        left = max(0, cx - int(est_w * 0.45))
        right = min(ww, left + est_w)
        bottom = min(hh, y0 + bh + int(round(55 * scale)))
        top = max(0, bottom - est_h)
        focus = (
            int(max(left + 80, min(right - 220, cx - 20))),
            int(max(top + 90, bottom - int((bottom - top) * 0.44))),
        )
        hud_focus = (int(x0 + max(8, bw // 2)), int(y0 + max(2, bh // 2)))
        if tb is not None:
            mm_cx, mm_cy = int(tb[0]), int(tb[1])
            mm_w = min(int(tb[2]), right - left)
        else:
            mm_cx, mm_cy = int(left), int(top)
            mm_w = int(right - left)
        s_mm = max(0.75, min(1.8, mm_w / 705.0))
        minimap_focus = (
            int(max(0, min(ww - 10, mm_cx + round(52 * s_mm)))),
            int(max(0, min(hh - 10, mm_cy + round(58 * s_mm)))),
        )
        vw, vh = int(right - left), int(bottom - top)
        center_right_focus = (
            int(min(ww - 20, left + round(vw * 0.57))),
            int(min(hh - 20, top + round(vh * 0.50))),
        )
        return {
            "rect": (int(left), int(top), vw, vh),
            "focus": focus,
            "titlebar_focus": titlebar_focus,
            "hud_focus": hud_focus,
            "minimap_focus": minimap_focus,
            "center_right_focus": center_right_focus,
            "hp_bar": (int(x0), int(y0), int(bw), int(bh)),
        }
    except Exception:
        return None


def detect_channel_dialog_cv(img, region=None):
    """
    Detecta la ventana CHANNEL CHANGE (5x7, CH.1..CH.31), el canal cian activo
    (resiliente a compresión de Chrome Remote Desktop, midiendo exactamente las 7 bandas
    horizontales de botones) y la posición del botón azul [Change Channel].
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        rx0, ry0, rx1, ry1 = region if region else (0, 0, w, h)
        rx0, ry0 = max(0, int(rx0)), max(0, int(ry0))
        rx1, ry1 = min(w, int(rx1)), min(h, int(ry1))
        roi = bgr[ry0:ry1, rx0:rx1]
        rh, rw = roi.shape[:2]
        if rw < 150 or rh < 80:
            return None

        b, g, r = cv2.split(roi)
        bi, ri = b.astype(np.int16), r.astype(np.int16)
        cyan = ((b > 148) & (g > 122) & (r < 115) & ((bi - ri) > 52)).astype(np.uint8) * 255
        closed = cv2.morphologyEx(cyan, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 5)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(closed, connectivity=8)

        mn = np.minimum(np.minimum(r, g), b)
        mx = np.maximum(np.maximum(r, g), b)
        dark_slate = (r < 110) & (g < 120) & (b < 130) & (np.abs(ri - bi) < 35)
        panel_mask = ((b > 145) & (g > 118) & (r < 118) & ((bi - ri) > 45)) | ((mn > 175) & ((mx - mn) < 35))
        btn_interior_mask = ((mn > 218) & ((mx - mn) < 28)) | (cyan > 0)

        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (28 <= bw <= 165 and 8 <= bh <= 52 and 1.4 <= (bw / max(1, bh)) <= 7.2 and area >= 220):
                continue
            cx, cy = x0 + bw // 2, y0 + bh // 2
            ya, yb = max(0, cy - 30), min(rh, cy + 30)
            col_ratios = panel_mask[ya:yb, :].mean(axis=0)
            pl = cx
            while pl > 0 and col_ratios[pl - 1] >= 0.45:
                pl -= 1
            pr = cx
            while pr < rw - 1 and col_ratios[pr + 1] >= 0.45:
                pr += 1
            pw = pr - pl + 1
            if pw < 155 or pw > 640:
                continue

            row_ratios = panel_mask[:, pl:pr + 1].mean(axis=1)
            pt = cy
            while pt > 0 and row_ratios[pt - 1] >= 0.55:
                pt -= 1
            pb = cy
            while pb < rh - 1 and row_ratios[pb + 1] >= 0.55:
                pb += 1
            ph = pb - pt + 1
            if ph < 85 or ph > 420:
                continue

            has_hdr_space = (pt >= 10)
            hdr_ds = float(dark_slate[max(0, pt - 24):max(1, pt - 2), pl:pr + 1].mean()) if has_hdr_space else None
            has_ftr_space = (pb + 10 <= rh)
            ftr_ds = float(dark_slate[min(rh - 1, pb + 2):min(rh, pb + 26), pl:pr + 1].mean()) if has_ftr_space else None
            hdr_ok = (hdr_ds is not None and hdr_ds >= 0.35)
            ftr_ok = (ftr_ds is not None and ftr_ds >= 0.30)

            col_f = (cx - pl) / max(1.0, pw)
            col = max(0, min(4, int(col_f * 5)))

            # Medir exactamente las 7 bandas horizontales de botones (excluyendo header 'Scania')
            ix0 = min(pr, pl + 6)
            ix1 = max(ix0 + 1, pr - 6)
            btn_row_frac = btn_interior_mask[pt:pb + 1, ix0:ix1].mean(axis=1)
            raw_bands = []
            in_band = False
            b_start = 0
            for off, frac in enumerate(btn_row_frac):
                if frac >= 0.45:
                    if not in_band:
                        b_start = pt + off
                        in_band = True
                elif in_band:
                    if (pt + off - b_start) >= 5:
                        raw_bands.append((b_start, pt + off - 1))
                    in_band = False
            if in_band and (pb + 1 - b_start) >= 5:
                raw_bands.append((b_start, pb))

            if len(raw_bands) >= 7:
                if (has_hdr_space or has_ftr_space) and not (hdr_ok or ftr_ok):
                    continue
                btn_bands = raw_bands[-7:]
                row_centers = [(b0 + b1) / 2.0 for b0, b1 in btn_bands]
                row = min(range(7), key=lambda r_idx: abs(row_centers[r_idx] - cy))
                ch1_y = int(round(ry0 + row_centers[0]))
                ch30_y = int(round(ry0 + row_centers[5]))
            else:
                if has_hdr_space and has_ftr_space and not (hdr_ok and ftr_ok):
                    continue
                if has_hdr_space and not has_ftr_space and not hdr_ok:
                    continue
                if has_ftr_space and not has_hdr_space and not ftr_ok:
                    continue
                if (has_hdr_space or has_ftr_space) and not (hdr_ok or ftr_ok):
                    continue
                # Guardia anti-falso-positivo (ej. páginas web claras detrás de MapleCast):
                # exigir al menos 4 bandas de botones O divisores verticales oscuros reales en 5 columnas
                ratio_wh = pw / max(1.0, ph)
                if not (1.4 <= ratio_wh <= 3.8):
                    continue
                found_div_top = False
                found_div_bot = False
                if (ph / max(1.0, pw)) > 0.52:
                    divs = [pl + int(pw * f) for f in (0.20, 0.40, 0.60, 0.80)]
                    centers = [pl + int(pw * f) for f in (0.10, 0.30, 0.50, 0.70, 0.90)]
                    grid_top = pt
                    for yy in range(pt, min(pb - 70, pt + int(ph * 0.35))):
                        c_bright = sum(1 for xx in centers if mn[yy, xx] > 205 or cyan[yy, xx] > 0)
                        if c_bright >= 4:
                            d_hits = sum(1 for dx in divs if mn[yy, max(pl, dx - 4):min(pr + 1, dx + 5)].min() < 200)
                            if d_hits >= 3:
                                grid_top = yy
                                found_div_top = True
                                break
                    grid_bot = pb
                    for yy in range(pb, max(grid_top + 65, pb - int(ph * 0.20)), -1):
                        if sum(1 for xx in centers if mn[yy, xx] > 205 or cyan[yy, xx] > 0) >= 4:
                            grid_bot = yy
                            found_div_bot = True
                            break
                else:
                    grid_top, grid_bot = pt, pb
                if len(raw_bands) < 4 and not (found_div_top and found_div_bot):
                    continue
                gh = max(1.0, grid_bot - grid_top)
                row_f = (cy - grid_top) / gh
                row = max(0, min(6, int(row_f * 7)))
                ch1_y = int(round(ry0 + grid_top + gh * (0.5 / 7.0)))
                ch30_y = int(round(ry0 + grid_top + gh * (5.5 / 7.0)))

            # Medir exactamente las 5 columnas de botones (evita desfase en CH. 1/6/11/16/21/26/31)
            ry_a = pt + int(ph * 0.22)
            ry_b = min(pb + 1, pt + int(ph * 0.84))
            raw_cols = []
            if ry_b > ry_a + 10:
                col_frac = btn_interior_mask[ry_a:ry_b, pl:pr + 1].mean(axis=0)
                in_col = False
                c_start = 0
                for off, frac in enumerate(col_frac):
                    if frac >= 0.35:
                        if not in_col:
                            c_start = pl + off
                            in_col = True
                    elif in_col:
                        if (pl + off - c_start) >= 18:
                            raw_cols.append((c_start, pl + off - 1))
                        in_col = False
                if in_col and (pr + 1 - c_start) >= 18:
                    raw_cols.append((c_start, pr))

            if len(raw_cols) == 5:
                col_centers = [(c0 + c1) / 2.0 for c0, c1 in raw_cols]
                col = min(range(5), key=lambda c_idx: abs(col_centers[c_idx] - cx))
                ch1_x = int(round(rx0 + col_centers[0]))
                ch30_x = int(round(rx0 + col_centers[4]))
            else:
                ch1_x = int(round(rx0 + pl + pw * 0.112))
                ch30_x = int(round(rx0 + pl + pw * 0.888))

            ch = 31 if (row == 6 and col == 0) else (row * 5 + col + 1)
            if not (1 <= ch <= 31):
                continue

            change_btn = None
            cb_y0 = min(rh - 1, pb + 2)
            cb_y1 = min(rh, pb + max(16, int(ph * 0.14)))
            cb_x0 = pl + int(pw * 0.24)
            cb_x1 = pl + int(pw * 0.56)
            if cb_y1 > cb_y0 + 4 and cb_x1 > cb_x0 + 16:
                sub_b = b[cb_y0:cb_y1, cb_x0:cb_x1]
                sub_g = g[cb_y0:cb_y1, cb_x0:cb_x1]
                sub_r = r[cb_y0:cb_y1, cb_x0:cb_x1]
                btn_m = (
                    (sub_b > 135) & (sub_g > 100) & (sub_r < 100)
                    & ((sub_b.astype(np.int16) - sub_r.astype(np.int16)) > 45)
                )
                ys_b, xs_b = np.where(btn_m)
                if len(xs_b) >= 30:
                    change_btn = (int(rx0 + cb_x0 + xs_b.mean()), int(ry0 + cb_y0 + ys_b.mean()))
            if change_btn is None:
                change_btn = (
                    int(round(rx0 + pl + pw * 0.404)),
                    int(round(ry0 + pb + max(7, int(ph * 0.065)))),
                )
            cancel_btn = (int(round(rx0 + pl + pw * 0.596)), int(change_btn[1]))

            return {
                "ch": int(ch),
                "row": int(row),
                "col": int(col),
                "ch1": (int(ch1_x), int(ch1_y)),
                "ch30": (int(ch30_x), int(ch30_y)),
                "panel": (int(rx0 + pl), int(ry0 + pt), int(rx0 + pr), int(ry0 + pb)),
                "change_btn": change_btn,
                "cancel_btn": cancel_btn,
            }
        return None
    except Exception:
        return None


def detect_go_now_cv(img):
    """Detecta el panel flotante [Stop Route] | [Go Now] usando OpenCV (invariante a escala)."""
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 100 or h < 60:
            return None
        b, g, r = cv2.split(bgr)
        mask = (
            (r > 115) & (g > 135) & (b < 60)
            & ((g.astype(np.int16) - b.astype(np.int16)) > 95)
            & ((g.astype(np.int16) - r.astype(np.int16)) >= -5)
        )
        mask[:28, :] = False
        mask[h - 4:, :] = False
        mask[:, :20] = False
        mask[:, w - 6:] = False
        m_u8 = mask.astype(np.uint8) * 255
        closed = cv2.morphologyEx(m_u8, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (17, 3)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(closed, connectivity=8)

        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (22 <= bw <= 110 and 6 <= bh <= 34 and area >= 110):
                continue
            s = max(0.45, min(1.50, bw / 58.0))
            x1, y1 = x0 + bw - 1, y0 + bh - 1
            pad_x = max(1, int(round(3 * s)))
            top_r = mask[y0:min(h, y0 + 2), x0 + pad_x:max(x0 + pad_x + 1, x1 - pad_x)].mean()
            bot_r = mask[max(0, y1 - 1):y1 + 1, x0 + pad_x:max(x0 + pad_x + 1, x1 - pad_x)].mean()
            if top_r < 0.45 or bot_r < 0.45:
                continue

            bx0 = max(0, x0 - int(round(70 * s)))
            bx1 = min(w, x1 + max(4, int(round(6 * s))))
            by0 = max(0, y0 - int(round(24 * s)))
            by1 = max(1, y0 - max(4, int(round(6 * s))))
            if (bx1 - bx0) < max(36, int(round(65 * s))) or (by1 - by0) < max(6, int(round(9 * s))):
                continue
            sub = bgr[by0:by1, bx0:bx1]
            sb, sg, sr = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
            diff_br = sb.astype(np.int16) - sr.astype(np.int16)
            dark_r = ((sr >= 18) & (sr <= 68) & (sg >= 24) & (sg <= 78) & (sb >= 28) & (sb <= 88) & (diff_br >= -5) & (diff_br <= 28)).mean()
            if dark_r < 0.65:
                continue

            def _mid_gray_ratio(y_a, y_b):
                ya, yb = max(0, int(round(y_a))), max(1, int(round(y_b)))
                if (yb - ya) < 5:
                    return 0.0
                mx_pad = max(2, int(round(6 * s)))
                sm = bgr[ya:yb, bx0 + mx_pad:max(bx0 + mx_pad + 1, bx1 - mx_pad)]
                if sm.size == 0:
                    return 0.0
                mb, mg, mr = sm[:, :, 0], sm[:, :, 1], sm[:, :, 2]
                return float(((mr >= 55) & (mr <= 145) & (mg >= 62) & (mg <= 155) & (mb >= 68) & (mb <= 165) & (np.abs(mr.astype(np.int16) - mb.astype(np.int16)) <= 30)).mean())

            mid_r = max(
                _mid_gray_ratio(y0 - 44 * s, y0 - 30 * s),
                _mid_gray_ratio(y0 - 36 * s, y0 - 22 * s),
            )
            if mid_r < 0.34:
                continue

            sx0 = max(0, x0 - int(round(60 * s)))
            sx1 = max(1, x0 - max(4, int(round(8 * s))))
            sub_l = bgr[y0 + 1:min(h, y1), sx0:sx1]
            if sub_l.size == 0:
                continue
            lb_, lg_, lr_ = sub_l[:, :, 0], sub_l[:, :, 1], sub_l[:, :, 2]
            is_cyan = (lb_ > 140) & (lg_ > 120) & (lr_ < 95)
            slate_l = ((lr_ < 185) & (lg_ < 190) & (lb_ < 195) & (np.abs(lr_.astype(np.int16) - lb_.astype(np.int16)) <= 30) & (~is_cyan)).mean()
            if slate_l < 0.55:
                continue

            return (int(x0 + bw // 2), int(y0 + bh // 2))
        return None
    except Exception:
        return None


def detect_teleport_confirm_cv(img):
    """Detecta el modal 'Will you teleport to this map?' con OpenCV (inmune a océanos cian)."""
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 150 or h < 120:
            return None
        b, g, r = cv2.split(bgr)
        gi, ri, bi = g.astype(np.int16), r.astype(np.int16), b.astype(np.int16)
        # Botón verde oliva [Confirm]: exigir g >= r - 4 para jamás fusionarse con fondos dorados/amarillos (r > g)
        mask = (
            (r > 95) & (g > 120) & (b < 85)
            & ((gi - bi) > 60)
            & ((gi - ri) >= -4)
            & ((gi - ri) < 42)
        )
        mask[:50, :] = False
        mask[h - 10:, :] = False
        mask[:, :20] = False
        mask[:, w - 50:] = False
        m_u8 = mask.astype(np.uint8) * 255
        closed = cv2.morphologyEx(m_u8, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 3)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(closed, connectivity=8)

        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (28 <= bw <= 115 and 10 <= bh <= 40 and area >= 220):
                continue
            x1, y1 = x0 + bw - 1, y0 + bh - 1
            # Franja blanca inferior izquierda proporcional al ancho del botón [Confirm]
            wl = max(10, int(round(bw * 0.45)))
            sub_w = bgr[max(0, y0 - 2):min(h, y1 + 2), max(0, x0 - wl):max(1, x0 - 3)]
            if sub_w.size == 0:
                continue
            if ((sub_w[:, :, 2] > 200) & (sub_w[:, :, 1] > 200) & (sub_w[:, :, 0] > 195)).mean() < 0.55:
                continue

            # Botón gris [Cancel] a la derecha proporcional al ancho del botón [Confirm]
            gr_l = max(4, int(round(bw * 0.10)))
            gr_r = max(24, int(round(bw * 0.95)))
            sub_g = bgr[y0:min(h, y1 + 1), min(w - 1, x1 + gr_l):min(w, x1 + gr_r)]
            if sub_g.size == 0:
                continue
            gb, gg, gr = sub_g[:, :, 0], sub_g[:, :, 1], sub_g[:, :, 2]
            if ((gr >= 110) & (gr <= 200) & (np.abs(gr.astype(np.int16) - gg.astype(np.int16)) < 18) & (np.abs(gg.astype(np.int16) - gb.astype(np.int16)) < 18)).mean() < 0.30:
                continue

            # Encabezado cian superior proporcional al alto/ancho del botón [Confirm]
            cy_top = max(28, int(round(bh * 2.4)))
            cy_bot = max(8, int(round(bh * 0.6)))
            sub_c = bgr[max(0, y0 - cy_top):max(1, y0 - cy_bot), max(0, x0 - int(round(bw * 0.4))):min(w, x1 + int(round(bw * 1.25)))]
            if sub_c.size == 0:
                continue
            cb, cg, cr = sub_c[:, :, 0], sub_c[:, :, 1], sub_c[:, :, 2]
            if ((cb > 145) & (cg > 120) & (cr < 100)).mean() < 0.45:
                continue

            return (int(x0 + bw // 2), int(y0 + bh // 2))
        return None
    except Exception:
        return None


def detect_already_in_area_cv(img):
    """Detecta el popup cian 'The area you are currently in.' con UN solo botón oliva centrado [Confirm]."""
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 150 or h < 120:
            return None
        b, g, r = cv2.split(bgr)
        mask = (
            (r > 110) & (g > 125) & (b < 75)
            & ((g.astype(np.int16) - b.astype(np.int16)) > 65)
            & (np.abs(g.astype(np.int16) - r.astype(np.int16)) < 38)
        )
        mask[:60, :] = False
        mask[h - 10:, :] = False
        mask[:, :30] = False
        mask[:, w - 70:] = False
        m_u8 = mask.astype(np.uint8) * 255
        closed = cv2.morphologyEx(m_u8, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (23, 9)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(closed, connectivity=8)

        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (32 <= bw <= 88 and 10 <= bh <= 34 and area >= 300):
                continue
            x1, y1 = x0 + bw - 1, y0 + bh - 1
            sub_wl = bgr[max(0, y0 - 4):min(h, y1 + 2), max(0, x0 - 38):max(1, x0 - 5)]
            sub_wr = bgr[max(0, y0 - 4):min(h, y1 + 2), min(w - 1, x1 + 5):min(w, x1 + 38)]
            if sub_wl.size == 0 or sub_wr.size == 0:
                continue
            wl = float(((sub_wl[:, :, 2] > 205) & (sub_wl[:, :, 1] > 205) & (sub_wl[:, :, 0] > 200)).mean())
            wr = float(((sub_wr[:, :, 2] > 205) & (sub_wr[:, :, 1] > 205) & (sub_wr[:, :, 0] > 200)).mean())
            if wl < 0.55 or wr < 0.60:
                continue

            # Distinguir del modal [Confirm] [Cancel]: aquí NO hay botón gris [Cancel] a la derecha
            sub_g = bgr[y0:min(h, y1 + 1), min(w - 1, x1 + 8):min(w, x1 + 60)]
            if sub_g.size > 0:
                gb, gg, gr = sub_g[:, :, 0], sub_g[:, :, 1], sub_g[:, :, 2]
                cancel_r = float(((gr >= 115) & (gr <= 195) & (np.abs(gr.astype(np.int16) - gg.astype(np.int16)) < 16) & (np.abs(gg.astype(np.int16) - gb.astype(np.int16)) < 16)).mean())
                if cancel_r >= 0.15:
                    continue

            sub_c = bgr[max(0, y0 - 54):max(1, y0 - 14), max(0, x0 - 55):min(w, x1 + 55)]
            if sub_c.size == 0:
                continue
            cb, cg, cr = sub_c[:, :, 0], sub_c[:, :, 1], sub_c[:, :, 2]
            if float(((cb > 150) & (cg > 125) & (cr < 95)).mean()) < 0.45:
                continue

            return (int(x0 + bw // 2), int(y0 + bh // 2))
        return None
    except Exception:
        return None


def detect_death_dialog_cv(img, region=None):
    """Detecta el popup cian de muerte/revive ('Click OK... to revive') usando OpenCV (invariante a escala)."""
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        rx0, ry0, rx1, ry1 = region if region else (0, 0, w, h)
        rx0, ry0 = max(0, int(rx0)), max(0, int(ry0))
        rx1, ry1 = min(w, int(rx1)), min(h, int(ry1))
        roi = bgr[ry0:ry1, rx0:rx1]
        rh, rw = roi.shape[:2]
        if rw < 140 or rh < 80:
            return None

        b, g, r = cv2.split(roi)
        olive = (
            (r > 120) & (g > 130) & (b < 85)
            & ((g.astype(np.int16) - b.astype(np.int16)) > 55)
            & (np.abs(g.astype(np.int16) - r.astype(np.int16)) < 45)
        ).astype(np.uint8) * 255
        closed = cv2.morphologyEx(olive, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (13, 5)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(closed, connectivity=8)

        diff_br = b.astype(np.int16) - r.astype(np.int16)
        cyan = (b > 130) & (g > 105) & (r < 80) & (diff_br > 65)
        dark_teal = (b > 85) & (g > 60) & (r < 70) & (diff_br > 35) & (b < 175)

        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (24 <= bw <= 115 and 7 <= bh <= 42 and area >= 140):
                continue
            aspect = float(bw) / float(max(1, bh))
            solidity = float(area) / float(max(1, bw * bh))
            if not (1.45 <= aspect <= 4.6) or solidity < 0.52:
                continue
            s = max(0.45, min(1.50, bw / 66.0))
            x1 = x0 + bw - 1
            cx, cy = int(x0 + bw // 2), int(y0 + bh // 2)

            # Guardia 1: ambos flancos del botón OK son cian (escalado con s)
            flank_near = max(8, int(round(16 * s)))
            flank_far = max(24, int(round(70 * s)))
            l_band = cyan[cy, max(0, x0 - flank_far):max(1, x0 - flank_near)]
            r_band = cyan[cy, min(rw - 1, x1 + flank_near):min(rw, x1 + flank_far)]
            if l_band.size < 6 or r_band.size < 6:
                continue
            if l_band.mean() < 0.45 or r_band.mean() < 0.45:
                continue

            # Guardia 2: cuerpo grande azul/cian arriba (escalado con s) y libre de explosiones de skills cálidas
            dy_top_far = int(round(104 * s))
            dy_top_near = int(round(76 * s))
            half_w = int(round(92 * s))
            ty0, ty1 = max(0, cy - dy_top_far), max(1, cy - dy_top_near)
            tx0, tx1 = max(0, cx - half_w), min(rw, cx + half_w)
            if (ty1 - ty0) < 6 or (tx1 - tx0) < 24:
                continue
            if cyan[ty0:ty1, tx0:tx1].mean() < 0.32:
                continue
            warm_noise = (
                (r[ty0:ty1, tx0:tx1] > 155)
                & ((r[ty0:ty1, tx0:tx1].astype(np.int16) - b[ty0:ty1, tx0:tx1].astype(np.int16)) > 35)
            ).mean()
            if float(warm_noise) >= 0.08:
                continue

            # Guardia 3: banda interior azul oscura (penalty box, escalado con s)
            dy_box_far = int(round(56 * s))
            dy_box_near = int(round(34 * s))
            half_bw = int(round(96 * s))
            by0, by1 = max(0, cy - dy_box_far), max(1, cy - dy_box_near)
            bx0, bx1 = max(0, cx - half_bw), min(rw, cx + half_bw)
            if (by1 - by0) < 5 or dark_teal[by0:by1, bx0:bx1].mean() < 0.22:
                continue

            return (rx0 + cx, ry0 + cy)
        return None
    except Exception:
        return None


def _find_first_green_result_y(roi, cl, cr, card_top):
    """Ubica el centro Y del primer ícono verde de resultado debajo del panel SEARCH."""
    rh, rw = roi.shape[:2]
    ry_a = min(rh - 1, max(0, int(card_top + 66)))
    ry_b = min(rh, max(ry_a + 1, int(card_top + 168)))
    rx_a = max(0, int(cl + 2))
    rx_b = min(rw, max(rx_a + 1, int(cl + int((cr - cl) * 0.42))))
    if (ry_b - ry_a) < 8 or (rx_b - rx_a) < 8:
        return (int(card_top + 86), False)
    sub = roi[ry_a:ry_b, rx_a:rx_b]
    sb, sg, sr = sub[:, :, 0].astype(np.int16), sub[:, :, 1].astype(np.int16), sub[:, :, 2].astype(np.int16)
    gmask = (sg > 145) & ((sg - sb) > 35) & ((sg - sr) > 15)
    row_cnt = gmask.sum(axis=1)
    run_start = None
    for off, cnt in enumerate(row_cnt):
        if cnt >= 3:
            if run_start is None:
                run_start = off
        else:
            if run_start is not None:
                if (off - run_start) >= 3:
                    return (int(round(ry_a + (run_start + off - 1) / 2.0)), True)
                run_start = None
    if run_start is not None and (len(row_cnt) - run_start) >= 3:
        return (int(round(ry_a + (run_start + len(row_cnt) - 1) / 2.0)), True)
    return (int(card_top + 86), False)


def _find_search_input_center_y(gray_all, cl, cr, card_top, rh):
    """Calcula el centro Y real de la banda blanca del campo SEARCH detectando dónde inicia la barra gris 'All'."""
    ix0, ix1 = max(0, int(cl + 8)), max(int(cl + 9), int(cr - 8))
    y_start = max(0, int(card_top + 10))
    y_end = min(int(rh), int(card_top + 48))
    run_start = None
    all_top = None
    for y in range(y_start, y_end):
        row = gray_all[y, ix0:ix1]
        if row.size > 0 and float(row.mean()) >= 0.45:
            if run_start is None:
                run_start = y
            if (y - run_start + 1) >= 4:
                all_top = run_start
                break
        else:
            run_start = None
    if all_top is not None and (all_top - card_top) >= 12:
        return int(round((card_top + all_top - 1) / 2.0))
    return int(round(card_top + max(8.0, (cr - cl) * 0.12)))


def detect_world_map_search_cv(img, region=None):
    """
    Auto-localiza el panel SEARCH del World Map en 2 etapas:
      1) Anclado en el título amarillo 'SEARCH'.
      2) Respaldo estructural (caja blanca + barra gris 'All' + fila blanca 'Level Range' + resultados oscuros),
         útil cuando el título superior está recortado o tenue.
    Además detecta la fila Y del primer resultado verde en vivo si existe.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 120 or h < 140:
            return None
        rx0, ry0, rx1, ry1 = region if region else (0, 0, w, h)
        rx0, ry0 = max(0, int(rx0)), max(0, int(ry0))
        rx1, ry1 = min(w, int(rx1)), min(h, int(ry1))
        roi = bgr[ry0:ry1, rx0:rx1]
        rh, rw = roi.shape[:2]
        if rw < 100 or rh < 120:
            return None

        b, g, r = cv2.split(roi)
        gi, bi, ri = g.astype(np.int16), b.astype(np.int16), r.astype(np.int16)
        dark_slate = (r < 110) & (g < 120) & (b < 130) & (np.abs(ri - bi) < 35)
        white = (r > 210) & (g > 210) & (b > 210)
        gray_all = (r >= 125) & (r <= 210) & (g >= 130) & (g <= 215) & (b >= 135) & (b <= 220) & (np.abs(ri - bi) < 25)

        # Etapa 1: ancla en título amarillo 'SEARCH'
        yt = ((r > 125) & (g > 130) & (b < 95) & ((gi - bi) > 55)).astype(np.uint8) * 255
        closed = cv2.morphologyEx(yt, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 3)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(closed, connectivity=8)

        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (18 <= bw <= 85 and 4 <= bh <= 22 and area >= 65):
                continue
            cy_probe = min(rh - 1, y0 + bh + 16)
            if cy_probe + 100 > rh:
                continue
            probe_band = white[max(0, y0 + bh + 4):min(rh, y0 + bh + 28), x0:min(rw, x0 + bw)]
            if probe_band.size == 0 or probe_band.mean() < 0.45:
                continue

            in_y0, in_y1 = max(0, y0 + bh + 8), min(rh, y0 + bh + 26)
            col_w = white[in_y0:in_y1, :].mean(axis=0)
            cx_start = min(rw - 1, max(0, x0 + bw // 2))
            cl = cx_start
            while cl > 0 and col_w[cl - 1] >= 0.35:
                cl -= 1
            cr = cx_start
            while cr < rw - 1 and col_w[cr + 1] >= 0.35:
                cr += 1
            if not (54 <= (cr - cl + 1) <= 195):
                continue

            box_w = cr - cl + 1
            card_top = cy_probe
            for yy in range(max(0, y0 + bh), cy_probe + 1):
                if white[yy, cl + 6:max(cl + 7, cr - 6)].mean() >= 0.55:
                    card_top = yy
                    break

            hy0, hy1 = max(0, card_top - 18), max(1, card_top - 4)
            if dark_slate[hy0:hy1, cl + 2:max(cl + 3, cr - 2)].mean() < 0.45:
                continue

            by0 = min(rh - 1, card_top + max(56, int(round(box_w * 0.82))))
            by1 = min(rh, card_top + max(86, int(round(box_w * 1.15))))
            if (by1 - by0) < 20 or dark_slate[by0:by1, cl + 8:max(cl + 9, cr - 8)].mean() < 0.60:
                continue

            ay0 = min(rh - 1, card_top + max(12, int((cr - cl) * 0.22)))
            ay1 = min(rh, card_top + max(28, int((cr - cl) * 0.44)))
            if (ay1 - ay0) < 6 or gray_all[ay0:ay1, cl + 12:max(cl + 13, cr - 12)].mean() < 0.35:
                continue

            res_y, has_res = _find_first_green_result_y(roi, cl, cr, card_top)
            sx = rx0 + (cl + cr) // 2
            sy = ry0 + _find_search_input_center_y(gray_all, cl, cr, card_top, rh)
            return {
                "search": (int(sx), int(sy)),
                "result": (int(sx), int(ry0 + res_y)),
                "panel_left": int(rx0 + cl),
                "card": (int(rx0 + cl), int(ry0 + card_top), int(rx0 + cr), int(ry0 + card_top + 69)),
                "has_results": bool(has_res),
            }

        # Etapa 2: respaldo estructural independiente del título (para bordes recortados o tenues)
        # El panel SEARCH completo puede salir unido por sus bordes blancos (bh ~ 48..95)
        # o separado como caja blanca de texto (bh ~ 12..34).
        w_u8 = white.astype(np.uint8) * 255
        w_closed = cv2.morphologyEx(w_u8, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 1)))
        num_w, _lw, stats_w, _cw = cv2.connectedComponentsWithStats(w_closed, connectivity=8)
        for i in range(1, num_w):
            x0, y0, bw, bh, area = stats_w[i]
            if not (54 <= bw <= 195 and 12 <= bh <= 95):
                continue
            if area < bw * bh * 0.48:
                continue
            cl, cr = int(x0), int(x0 + bw - 1)
            in_top, in_bot = int(y0), int(y0 + bh - 1)
            ix0, ix1 = cl + 6, max(cl + 7, cr - 6)

            if bh >= 42:
                # Tarjeta SEARCH completa unida: blanco arriba -> barra gris 'All' -> blanco 'Level Range' -> oscuro abajo
                t_a, t_b = in_top, in_top + int(bh * 0.36)
                m_a, m_b = in_top + int(bh * 0.38), in_top + int(bh * 0.63)
                l_a, l_b = in_top + int(bh * 0.64), in_bot
                d_a, d_b = min(rh - 1, in_bot + 5), min(rh, in_bot + 60)
                if (t_b - t_a) < 8 or (m_b - m_a) < 8 or (l_b - l_a) < 10 or (d_b - d_a) < 18:
                    continue
                if float(white[t_a:t_b, ix0:ix1].mean()) < 0.42:
                    continue
                if float(gray_all[m_a:m_b, ix0:ix1].mean()) < 0.55:
                    continue
                if float(white[l_a:l_b, ix0:ix1].mean()) < 0.55:
                    continue
                if float(dark_slate[d_a:d_b, ix0:ix1].mean()) < 0.65:
                    continue
                res_y, has_res = _find_first_green_result_y(roi, cl, cr, in_top)
                sx = rx0 + (cl + cr) // 2
                sy = ry0 + _find_search_input_center_y(gray_all, cl, cr, in_top, rh)
                return {
                    "search": (int(sx), int(sy)),
                    "result": (int(sx), int(ry0 + res_y)),
                    "panel_left": int(rx0 + cl),
                    "card": (int(rx0 + cl), int(ry0 + in_top), int(rx0 + cr), int(ry0 + in_bot)),
                    "has_results": bool(has_res),
                }
            elif bh <= 34:
                # Caja blanca de texto separada
                ay0, ay1 = min(rh - 1, in_bot + 2), min(rh, in_bot + 20)
                ly0, ly1 = min(rh - 1, in_bot + 20), min(rh, in_bot + 50)
                by0, by1 = min(rh - 1, in_bot + 62), min(rh, in_bot + 118)
                if (ay1 - ay0) < 6 or (ly1 - ly0) < 12 or (by1 - by0) < 18:
                    continue
                if float(gray_all[ay0:ay1, cl + 8:max(cl + 9, cr - 8)].mean()) < 0.42:
                    continue
                if float(white[ly0:ly1, cl + 4:max(cl + 5, cr - 4)].mean()) < 0.45:
                    continue
                if float(dark_slate[by0:by1, cl + 8:max(cl + 9, cr - 8)].mean()) < 0.62:
                    continue
                res_y, has_res = _find_first_green_result_y(roi, cl, cr, in_top)
                sx = rx0 + (cl + cr) // 2
                return {
                    "search": (int(sx), int(ry0 + (in_top + in_bot) // 2)),
                    "result": (int(sx), int(ry0 + res_y)),
                    "panel_left": int(rx0 + cl),
                    "card": (int(rx0 + cl), int(ry0 + in_top), int(rx0 + cr), int(ry0 + in_top + 69)),
                    "has_results": bool(has_res),
                }
        return None
    except Exception:
        return None


def detect_blocking_system_popup_cv(img):
    """
    Detecta un aviso cian/azul bloqueante de MapleStory (no es muerte, teleport ni canales),
    como mensajes de error/cooldown al intentar cambiar de canal o mapa.
    Devuelve (btn_x, btn_y) para cerrarlo, o None.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 220 or h < 140:
            return None
        b, g, r = cv2.split(bgr)
        cyan = ((b > 150) & (g > 120) & (r < 95)).astype(np.uint8) * 255
        closed = cv2.morphologyEx(cyan, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 11)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(closed, connectivity=8)

        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (160 <= bw <= 380 and 55 <= bh <= 185):
                continue
            fill = area / max(1.0, bw * bh)
            if fill < 0.55:
                continue
            # Buscar botón oliva [OK]/[Confirm] dentro de la parte baja o franja blanca justo debajo
            bx0, bx1 = max(0, x0 + 8), min(w, x0 + bw - 8)
            by0, by1 = min(h - 1, y0 + int(bh * 0.55)), min(h, y0 + bh + 40)
            if (by1 - by0) < 12 or (bx1 - bx0) < 40:
                continue
            sub = bgr[by0:by1, bx0:bx1]
            sb, sg, sr = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
            olive_m = (sr > 115) & (sg > 125) & (sb < 80) & ((sg.astype(np.int16) - sb.astype(np.int16)) > 60)
            ys_o, xs_o = np.where(olive_m)
            if len(xs_o) >= 120:
                return (int(bx0 + xs_o.mean()), int(by0 + ys_o.mean()))
        return None
    except Exception:
        return None


def detect_login_screen_cv(img, region=None):
    """
    Detecta la pantalla de selección de mundo/personaje tras desconexión en MapleStory
    (incluyendo fondos claros de evento como Sunny Sunday), localizando el botón cian
    [Log In] debajo del personaje (lado izquierdo) y si hay modal central.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]

        def _scan_region(rx0, ry0, rx1, ry1):
            rx0, ry0 = max(0, int(rx0)), max(0, int(ry0))
            rx1, ry1 = min(w, int(rx1)), min(h, int(ry1))
            rw, rh = rx1 - rx0, ry1 - ry0
            if rw < 360 or rh < 220:
                return None

            roi = bgr[ry0:ry1, rx0:rx1]

            # Guardia A: panel de mundos a la derecha (encabezados naranja/dorado: Heroic / Interactive)
            wx0 = int(rw * 0.76)
            wy0, wy1 = int(rh * 0.04), int(rh * 0.60)
            wroi = roi[wy0:wy1, wx0:rw]
            if wroi.size == 0:
                return None
            wb, wg, wr = cv2.split(wroi)
            orange_ratio = float(((wr > 155) & (wg > 95) & (wg < 215) & (wb < 95)).mean())
            if orange_ratio < 0.0018:
                return None

            # Franja izquierda inferior para botón cian [Log In]
            lx1 = int(rw * 0.22)
            ly0, ly1 = int(rh * 0.58), int(rh * 0.88)
            lroi = roi[ly0:ly1, 0:lx1]
            if lroi.size == 0:
                return None
            b, g, r = cv2.split(lroi)
            bi, gi, ri = b.astype(np.int16), g.astype(np.int16), r.astype(np.int16)
            cyan = ((b > 120) & (g > 105) & (r < 110) & ((bi - ri) > 42) & ((gi - ri) > 30)).astype(np.uint8) * 255
            closed = cv2.morphologyEx(cyan, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 5)))
            num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(closed, connectivity=8)

            found_btn = None
            best_area = 0
            for i in range(1, num):
                x0, y0, bw, bh, area = stats[i]
                if bw < 28 or bh < 10 or area < 180:
                    continue
                aspect = bw / max(1.0, float(bh))
                fill = area / max(1.0, float(bw * bh))
                if not (2.2 <= aspect <= 5.5 and fill >= 0.70):
                    continue
                if not (0.06 <= (bw / float(rw)) <= 0.19 and 0.025 <= (bh / float(rh)) <= 0.09):
                    continue

                # Guardia B: tarjeta de personaje gris/blanca encima del botón [Log In] (soporta tema claro Sunny Sunday)
                cy_top = max(0, ly0 + y0 - int(round(bh * 2.2)))
                cy_bot = max(cy_top + 1, ly0 + y0 - max(3, int(round(bh * 0.2))))
                cx0, cx1 = max(0, x0), min(rw, x0 + bw)
                card = roi[cy_top:cy_bot, cx0:cx1]
                if card.size == 0:
                    continue
                cb, cg, cr = cv2.split(card)
                neutral_r = float((
                    (np.abs(cr.astype(np.int16) - cb.astype(np.int16)) <= 35)
                    & (cb >= 70) & (cb <= 252)
                    & (cg >= 70) & (cg <= 252)
                    & (cr >= 70) & (cr <= 252)
                ).mean())
                if neutral_r < 0.30:
                    continue

                if area > best_area:
                    best_area = int(area)
                    found_btn = (rx0 + int(x0 + bw // 2), ry0 + ly0 + int(y0 + bh // 2))

            if found_btn is None:
                return None

            # Guardia C: vetar si hay HUD in-game real (barra HP/MP, ícono Familiar o buff F6) dentro de la misma ventana
            try:
                vp_check = detect_game_viewport_cv(roi)
                if vp_check is not None and vp_check.get("hp_bar") is not None:
                    return None
            except Exception:
                pass
            try:
                if "detect_familiar_icon_cv" in globals() and detect_familiar_icon_cv(roi) is not None:
                    return None
            except Exception:
                pass
            try:
                if "detect_town_buff_f6_cv" in globals() and detect_town_buff_f6_cv(roi) is not None:
                    return None
            except Exception:
                pass

            # Comprobar si existe el modal central ("Connection with the game server has been lost.")
            mx0, mx1 = int(rw * 0.28), int(rw * 0.72)
            my0, my1 = int(rh * 0.36), int(rh * 0.64)
            mroi = roi[my0:my1, mx0:mx1]
            mb, mg, mr = cv2.split(mroi)
            bright_ratio = float(((mb > 170) & (mg > 170) & (mr > 170)).mean())
            has_modal = bright_ratio >= 0.25
            modal_center = (rx0 + int((mx0 + mx1) // 2), ry0 + int((my0 + my1) // 2))

            return {
                "login_btn": found_btn,
                "has_modal": bool(has_modal),
                "modal_center": modal_center,
            }

        if region is not None:
            rx0, ry0, rx1, ry1 = [int(v) for v in region]
            return _scan_region(rx0, ry0, rx1, ry1)

        candidates = []
        tb = detect_maple_titlebar_cv(bgr)
        if tb is not None:
            tx, ty, tw = [int(v) for v in tb]
            candidates.append((tx, ty, tx + tw, ty + int(round(tw * 0.68))))
        candidates.append((0, 0, w, h))
        if w >= 1100:
            # Respaldo para escritorio dividido con CRD a la izquierda (con o sin Task Manager abajo)
            candidates.append((0, 0, int(w * 0.56), h))
            candidates.append((0, 0, int(w * 0.56), int(h * 0.72)))

        for cand in candidates:
            res = _scan_region(*cand)
            if res is not None:
                return res
        return None
    except Exception:
        return None


def detect_escape_menu_cv(img):
    """
    Detecta el MENU de Escape de MapleStory (fila horizontal de pestañas cian
    Character|Item|Battle|Adventure|Community|Events|Other sobre el panel gris claro),
    usando cierre SOLO horizontal para no fusionarse verticalmente con el badge 'Scania-Channel'.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 480 or h < 220:
            return None
        b, g, r = cv2.split(bgr)
        bi, ri = b.astype(np.int16), r.astype(np.int16)
        dark_slate = (r < 110) & (g < 120) & (b < 130) & (np.abs(ri - bi) < 35)
        white_bg = (r > 210) & (g > 210) & (b > 210)
        cyan = ((b > 145) & (g > 130) & (r < 135) & ((bi - ri) > 50)).astype(np.uint8) * 255
        h_closed = cv2.morphologyEx(cyan, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (25, 1)))

        qual_rows = []
        row_sums = (h_closed > 0).sum(axis=1)
        max_y = max(0, h - 100)
        for y in range(max_y):
            if row_sums[y] < 380:
                continue
            xs = np.flatnonzero(h_closed[y])
            if len(xs) < 380:
                continue
            splits = np.where(np.diff(xs) > 1)[0]
            starts = np.r_[0, splits + 1]
            ends = np.r_[splits, len(xs) - 1]
            best_w = 0
            best_pair = None
            for s_i, e_i in zip(starts, ends):
                x0, x1 = int(xs[s_i]), int(xs[e_i])
                rw = x1 - x0 + 1
                if rw >= 380 and rw > best_w:
                    best_w = rw
                    best_pair = (x0, x1)
            if best_pair is not None:
                qual_rows.append((y, best_pair[0], best_pair[1]))

        if not qual_rows:
            return None

        bands = []
        cur_band = [qual_rows[0]]
        for item in qual_rows[1:]:
            if item[0] == cur_band[-1][0] + 1:
                cur_band.append(item)
            else:
                bands.append(cur_band)
                cur_band = [item]
        bands.append(cur_band)

        for band in bands:
            y0, y1 = band[0][0], band[-1][0]
            bh = y1 - y0 + 1
            if not (10 <= bh <= 46):
                continue
            x0 = int(round(float(np.median([t[1] for t in band]))))
            x1 = int(round(float(np.median([t[2] for t in band]))))
            if (x1 - x0 + 1) < 380:
                continue
            if float((cyan[y0:y1 + 1, x0:min(w, x1 + 1)] > 0).mean()) < 0.35:
                continue
            if y0 >= 10:
                hy0, hy1 = max(0, y0 - 24), max(1, y0 - 3)
                if (hy1 - hy0) >= 6:
                    if float(dark_slate[hy0:hy1, x0:min(w, x1 + 1)].mean()) < 0.35:
                        continue
                    if float(white_bg[hy0:hy1, x0:min(w, x1 + 1)].mean()) >= 0.40:
                        continue
            py0, py1 = min(h - 1, y1 + 4), min(h, y1 + 120)
            if (py1 - py0) < 40:
                continue
            sub = bgr[py0:py1, x0:min(w, x1 + 1)]
            sb, sg, sr = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
            mn = np.minimum(np.minimum(sr, sg), sb)
            mx = np.maximum(np.maximum(sr, sg), sb)
            lg = float(((mn > 150) & ((mx - mn) < 55)).mean())
            bright = float((mn > 150).mean())
            if lg >= 0.55 and bright >= 0.60:
                return (int(x0), int(y0), int(x1), int(py1))
        return None
    except Exception:
        return None


def detect_npc_dialog_cv(img, region=None):
    """
    Detecta un cuadro clásico de diálogo NPC de MapleStory (banda horizontal marrón/oscura
    en la parte inferior-media con un botón cian/azul OK o NEXT).
    Devuelve {"rect": (x0, y0, x1, y1), "ok_btn": (bx, by)} o None.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 300 or h < 200:
            return None

        if region is not None:
            rx0 = max(0, int(region[0]))
            ry0 = max(0, int(region[1]))
            rx1 = min(w, int(region[2]))
            ry1 = min(h, int(region[3]))
        else:
            rx0, ry0, rx1, ry1 = 0, 0, w, h

        reg_bgr = bgr[ry0:ry1, rx0:rx1]
        reg_h, reg_w = reg_bgr.shape[:2]
        if reg_w < 300 or reg_h < 200:
            return None

        # Evitar falsos positivos con el diálogo de muerte o el menú Escape
        if detect_death_dialog_cv(reg_bgr) is not None or detect_escape_menu_cv(reg_bgr) is not None:
            return None

        ox = rx0 + int(reg_w * 0.10)
        oy = ry0 + int(reg_h * 0.48)
        ox1 = rx0 + int(reg_w * 0.92)
        oy1 = ry0 + int(reg_h * 0.95)
        roi = bgr[oy:oy1, ox:ox1]
        rh, rw = roi.shape[:2]
        if rw < 180 or rh < 80:
            return None

        b, g, r = cv2.split(roi)
        bi, ri = b.astype(np.int16), r.astype(np.int16)
        cyan = ((b > 135) & (g > 115) & (r < 115) & ((bi - ri) > 45)).astype(np.uint8) * 255
        # Cerrar huecos pequeños causados por el texto blanco 'OK' / 'NEXT' dentro del botón
        cyan_closed = cv2.morphologyEx(cyan, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 3)))
        num, _lbl, stats, _cen = cv2.connectedComponentsWithStats(cyan_closed, connectivity=8)

        min_bw = max(18, int(rw * 0.032))
        max_bw = max(min_bw + 20, int(rw * 0.25))
        min_bh = max(8, int(rh * 0.035))
        max_bh = max(min_bh + 8, int(rh * 0.22))

        best = None
        for i in range(1, num):
            x0, y0, bw, bh, area = stats[i]
            if not (min_bw <= bw <= max_bw and min_bh <= bh <= max_bh and area >= 120):
                continue
            aspect = bw / max(1.0, float(bh))
            fill = area / max(1.0, float(bw * bh))
            if not (1.4 <= aspect <= 5.0 and fill >= 0.55):
                continue

            # Verificar banda de diálogo marrón oscura / neutra encima y a la izquierda del botón
            strip_y1 = max(2, y0 - 2)
            strip_y0 = max(0, strip_y1 - max(24, int(round(bh * 3.0))))
            if (strip_y1 - strip_y0) < 16:
                continue
            strip_x0 = max(0, x0 - int(round(rw * 0.65)))
            strip_x1 = min(rw, x0 + bw + int(round(bw * 0.8)))
            strip = roi[strip_y0:strip_y1, strip_x0:strip_x1]
            if strip.size == 0 or strip.shape[1] < int(rw * 0.22):
                continue

            sb, sg, sr = cv2.split(strip)
            lum = 0.114 * sb.astype(np.float32) + 0.587 * sg.astype(np.float32) + 0.299 * sr.astype(np.float32)
            mx = np.maximum(np.maximum(sr, sg), sb).astype(np.int16)
            mn = np.minimum(np.minimum(sr, sg), sb).astype(np.int16)
            sat = mx - mn
            warm_dark = (lum >= 30.0) & (lum <= 135.0) & (sat <= 65)

            # Contar columnas que pertenecen mayormente al cuadro de diálogo
            col_ratio = warm_dark.mean(axis=0)
            ok_cols = np.where(col_ratio >= 0.48)[0]
            if len(ok_cols) < int(rw * 0.22):
                continue

            # Medir el segmento contiguo más largo de columnas de diálogo (permite pequeños huecos de texto)
            col_mask = (col_ratio >= 0.48).astype(np.uint8)
            col_closed = cv2.morphologyEx(col_mask.reshape(1, -1), cv2.MORPH_CLOSE, np.ones((1, 17), np.uint8))[0]
            run_xs = np.where(col_closed > 0)[0]
            if len(run_xs) == 0:
                continue
            gaps = np.where(np.diff(run_xs) > 1)[0]
            starts = np.r_[0, gaps + 1]
            ends = np.r_[gaps, len(run_xs) - 1]
            best_span = 0
            best_sx0, best_sx1 = 0, 0
            for si, ei in zip(starts, ends):
                sx0, sx1 = int(run_xs[si]), int(run_xs[ei])
                span = sx1 - sx0 + 1
                if span > best_span:
                    best_span = span
                    best_sx0, best_sx1 = sx0, sx1
            if best_span < int(rw * 0.22):
                continue

            # El botón OK debe estar alineado horizontalmente dentro o muy cerca de la caja de diálogo
            btn_cx_rel = (x0 + bw // 2) - strip_x0
            if not (best_sx0 - int(bw * 1.2) <= btn_cx_rel <= best_sx1 + int(bw * 2.2)):
                continue

            box_patch = warm_dark[:, best_sx0:best_sx1 + 1]
            dialog_ratio = float(box_patch.mean())
            if dialog_ratio < 0.45:
                continue

            lum_patch = lum[:, best_sx0:best_sx1 + 1]
            # Asegurar uniformidad relativa (descarta fondos ruidosos/explosiones) y descartar fade negro puro
            if float(lum_patch.std()) > 48.0 or float(lum_patch.mean()) < 34.0:
                continue

            score = dialog_ratio * (best_span / float(rw)) * fill
            if best is None or score > best[0]:
                bx0 = ox + strip_x0 + best_sx0
                by0 = oy + strip_y0
                bx1 = ox + strip_x0 + best_sx1
                by1 = oy + y0 + bh
                btn_pt = (ox + int(x0 + bw // 2), oy + int(y0 + bh // 2))
                best = (score, (int(bx0), int(by0), int(bx1), int(by1)), btn_pt)

        if best is None:
            return None
        return {"rect": best[1], "ok_btn": best[2]}
    except Exception:
        return None


def detect_maple_titlebar_cv(img):
    """
    Localiza la barra de título blanca de la ventana MapleStory (con ícono naranja
    de hoja Maple a la izquierda e interior oscuro del juego debajo).
    Devuelve (client_x, client_y, client_w) o None.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 520 or h < 300:
            return None
        b, g, r = cv2.split(bgr)
        white = (
            (r > 218) & (g > 218) & (b > 218)
            & (np.abs(r.astype(np.int16) - b.astype(np.int16)) < 22)
        ).astype(np.uint8) * 255
        for y in range(2, int(h * 0.30), 2):
            xs = np.where(white[y, :] > 0)[0]
            if len(xs) < 420:
                continue
            gaps = np.where(np.diff(xs) > 36)[0]
            starts = np.r_[0, gaps + 1]
            ends = np.r_[gaps, len(xs) - 1]
            for s_i, e_i in zip(starts, ends):
                x0, x1 = int(xs[s_i]), int(xs[e_i])
                bw = x1 - x0 + 1
                if not (480 <= bw <= 1450):
                    continue
                y_top = y
                while y_top > 0 and (white[y_top - 1, x0 + 40:x1 - 40].mean() > 140):
                    y_top -= 1
                y_bot = y
                while y_bot < min(h - 1, y + 36) and (white[y_bot, x0 + 40:x1 - 40].mean() > 140):
                    y_bot += 1
                th = y_bot - y_top
                if not (10 <= th <= 36):
                    continue
                sub_ic = bgr[y_top:y_bot, max(0, x0 - 4):min(w, x0 + 38)]
                if sub_ic.size == 0:
                    continue
                ib = sub_ic[:, :, 0].astype(np.int16)
                ig = sub_ic[:, :, 1].astype(np.int16)
                ir = sub_ic[:, :, 2].astype(np.int16)
                orange = int(((ir > 145) & (ig > 80) & (ib < 120) & ((ir - ib) > 50)).sum())
                below = bgr[y_bot + 2:min(h, y_bot + 36), x0 + 10:min(w, x0 + min(bw - 20, 260))]
                if below.size == 0:
                    continue
                b_mean = float(below.mean())
                b_sat = float((below.max(axis=2).astype(np.int16) - below.min(axis=2).astype(np.int16)).mean())
                b_std = float(below.std())
                is_flat_light_ui = (b_mean > 205.0 and b_sat < 18.0 and b_std < 26.0) or (b_mean > 232.0 and b_sat < 25.0)
                if is_flat_light_ui:
                    continue
                if orange < 4:
                    # Respaldo 1: ventana MapleStory pegada al borde izquierdo (hoja naranja recortada)
                    edge_dark_ok = (x0 <= 8 and 14 <= th <= 34 and b_mean < 125)
                    t_slice_edge = bgr[max(0, y_top + 3):max(1, y_bot - 3), x0:min(w, x0 + 110)]
                    edge_txt_ok = False
                    if edge_dark_ok and t_slice_edge.size > 0:
                        t_gray = 0.114 * t_slice_edge[:, :, 0] + 0.587 * t_slice_edge[:, :, 1] + 0.299 * t_slice_edge[:, :, 2]
                        edge_txt_ok = int((t_gray < 130).sum()) >= 25
                    # Respaldo 2: ventana MapleStory en mapa/ciudad clara bajo compresión CRD
                    crd_bright_ok = False
                    if not edge_txt_ok and x0 <= 40 and 14 <= th <= 34 and b_sat >= 24.0 and b_std >= 34.0:
                        t_slice = bgr[max(0, y_top + 2):max(1, y_bot - 2), x0:min(w, x0 + 130)]
                        mm_roi = bgr[y_bot + 18:min(h, y_bot + 150), x0 + 4:min(w, x0 + 260)]
                        if t_slice.size > 0 and mm_roi.size > 0:
                            t_gray = 0.114 * t_slice[:, :, 0] + 0.587 * t_slice[:, :, 1] + 0.299 * t_slice[:, :, 2]
                            mm_dark = float((mm_roi.mean(axis=2) < 95).mean())
                            crd_bright_ok = (int((t_gray < 150).sum()) >= 10) and (mm_dark >= 0.35)
                    if not (edge_txt_ok or crd_bright_ok):
                        continue
                return (int(x0), int(y_bot), int(bw))
        return None
    except Exception:
        return None


def extract_minimap_features_cv(img, game_rect=None):
    """
    Extrae la firma visual del minimapa (título 96x20 + cuerpo 64x36 suavizado)
    para aprender y reconocer en qué mapa se encuentra el personaje.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        if detect_world_map_search_cv(bgr) is not None or detect_escape_menu_cv(bgr) is not None:
            return None
        h, w = bgr.shape[:2]
        origin = detect_maple_titlebar_cv(bgr)
        if origin is not None:
            cx, cy, cw = origin
        elif game_rect is not None and len(game_rect) == 4:
            cx, cy, cw = int(game_rect[0]), int(game_rect[1]), int(game_rect[2])
        else:
            return None
        if cw < 420:
            return None

        s = max(0.75, min(1.8, cw / 705.0))
        # Guardia anti-WORLD MAP (incluso si el banner 'Burning Stage' oculta SEARCH):
        # detecta el título amarillo 'MAP INFO' junto a la barra blanca del World Map
        mi_roi = bgr[max(0, cy):min(h, cy + int(20 * s)), max(0, cx):min(w, cx + int(58 * s))]
        wm_roi = bgr[max(0, cy + int(22 * s)):min(h, cy + int(44 * s)), max(0, cx + int(110 * s)):min(w, cx + int(210 * s))]
        if mi_roi.size > 0 and wm_roi.size > 0:
            mb, mg, mr = mi_roi[:, :, 0].astype(np.int16), mi_roi[:, :, 1].astype(np.int16), mi_roi[:, :, 2].astype(np.int16)
            mi_yellow = int(((mr > 150) & (mg > 150) & (mb < 110) & ((mg - mb) > 65)).sum())
            wb, wg, wr = wm_roi[:, :, 0], wm_roi[:, :, 1], wm_roi[:, :, 2]
            wm_white = float(((wr > 215) & (wg > 215) & (wb > 215)).mean())
            if mi_yellow >= 5 and wm_white >= 0.50:
                return None
        tx0, tx1 = max(0, cx + int(22 * s)), min(w, cx + int(126 * s))
        ty0, ty1 = max(0, cy + int(14 * s)), min(h, cy + int(37 * s))
        bx0, bx1 = max(0, cx + int(4 * s)), min(w, cx + int(102 * s))
        by0, by1 = max(0, cy + int(40 * s)), min(h, cy + int(92 * s))
        if (tx1 - tx0) < 40 or (ty1 - ty0) < 10 or (bx1 - bx0) < 40 or (by1 - by0) < 20:
            return None

        t_gray = cv2.cvtColor(bgr[ty0:ty1, tx0:tx1], cv2.COLOR_BGR2GRAY)
        b_gray = cv2.cvtColor(bgr[by0:by1, bx0:bx1], cv2.COLOR_BGR2GRAY)
        if float(t_gray.mean()) < 12.0 and float(b_gray.mean()) < 12.0:
            return None

        title_f = cv2.resize(t_gray, (96, 20), interpolation=cv2.INTER_AREA)
        body_f = cv2.medianBlur(cv2.resize(b_gray, (64, 36), interpolation=cv2.INTER_AREA), 3)
        return {"title": title_f, "body": body_f, "client_origin": (int(cx), int(cy), int(cw))}
    except Exception:
        return None


def get_client_origin_cv(img, game_rect=None):
    """Devuelve (cx, cy, cw) del área cliente de MapleStory (bajo la barra de título) o None."""
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        origin = detect_maple_titlebar_cv(bgr)
        if origin is not None:
            return (int(origin[0]), int(origin[1]), int(origin[2]))
        if game_rect is not None and len(game_rect) == 4:
            return (int(game_rect[0]), int(game_rect[1]), int(game_rect[2]))
        return None
    except Exception:
        return None


def get_minimap_name_rect(origin, img_w=None, img_h=None):
    """
    Rectángulo (x0, y0, x1, y1) de la cabecera del minimapa (arriba a la izquierda del juego),
    donde MapleStory escribe el nombre del mapa. Más ancho que la firma visual para nombres largos.
    """
    if not origin:
        return None
    cx, cy, cw = int(origin[0]), int(origin[1]), int(origin[2])
    if cw < 420:
        return None
    s = max(0.75, min(1.8, cw / 705.0))
    x0 = cx + int(4 * s)
    x1 = cx + int(min(cw * 0.42, 240 * s))
    y0 = cy + int(8 * s)
    y1 = cy + int(44 * s)
    if img_w is not None:
        x0, x1 = max(0, x0), min(int(img_w), x1)
    if img_h is not None:
        y0, y1 = max(0, y0), min(int(img_h), y1)
    if (x1 - x0) < 40 or (y1 - y0) < 10:
        return None
    return (x0, y0, x1, y1)


def compare_minimap_features_cv(feat_a, feat_b):
    """Compara dos firmas de minimapa y devuelve similitud combinada (0..1)."""
    if not CV_AVAILABLE or not feat_a or not feat_b:
        return 0.0
    try:
        ta, ma = feat_a.get("title"), feat_a.get("body")
        tb, mb = feat_b.get("title"), feat_b.get("body")
        if ta is None or ma is None or tb is None or mb is None:
            return 0.0
        st = float(cv2.matchTemplate(tb, ta[2:-2, 2:-2], cv2.TM_CCOEFF_NORMED).max())
        sm = float(cv2.matchTemplate(mb, ma[2:-2, 2:-2], cv2.TM_CCOEFF_NORMED).max())
        return float(0.65 * st + 0.35 * sm)
    except Exception:
        return 0.0


def compute_frame_diff_cv(img_a, img_b):
    """Calcula la diferencia media de luminancia (0.0 = pantalla congelada)."""
    if not CV_AVAILABLE:
        return 0.0
    try:
        a = to_bgr(img_a)
        b = to_bgr(img_b)
        if a is None or b is None:
            return 0.0
        ga = cv2.cvtColor(cv2.resize(a, (160, 120)), cv2.COLOR_BGR2GRAY)
        gb = cv2.cvtColor(cv2.resize(b, (160, 120)), cv2.COLOR_BGR2GRAY)
        return float(cv2.absdiff(ga, gb).mean())
    except Exception:
        return 0.0


def compute_gameplay_activity_diff_cv(img_a, img_b, region=None):
    """Calcula la diferencia media de luminancia en la zona central del gameplay (confirmar Frenzy / Anti-Freeze)."""
    if not CV_AVAILABLE:
        return 0.0
    try:
        a = to_bgr(img_a)
        b = to_bgr(img_b)
        if a is None or b is None:
            return 0.0
        if region is not None and len(region) == 4:
            rx0, ry0, rx1, ry1 = [int(v) for v in region]
            a = a[max(0, ry0):min(a.shape[0], ry1), max(0, rx0):min(a.shape[1], rx1)]
            b = b[max(0, ry0):min(b.shape[0], ry1), max(0, rx0):min(b.shape[1], rx1)]
        if a.size == 0 or b.size == 0:
            return 0.0
        ah, aw = a.shape[:2]
        bh, bw = b.shape[:2]
        ca = a[int(ah * 0.20):max(1, int(ah * 0.85)), int(aw * 0.15):max(1, int(aw * 0.85))]
        cb = b[int(bh * 0.20):max(1, int(bh * 0.85)), int(bw * 0.15):max(1, int(bw * 0.85))]
        if ca.size == 0 or cb.size == 0:
            return 0.0
        ga = cv2.cvtColor(cv2.resize(ca, (160, 100)), cv2.COLOR_BGR2GRAY)
        gb = cv2.cvtColor(cv2.resize(cb, (160, 100)), cv2.COLOR_BGR2GRAY)
        return float(cv2.absdiff(ga, gb).mean())
    except Exception:
        return 0.0


def compute_center_cast_signal_cv(img_a, img_b, region=None):
    """Compara el cambio en el recorte central sobre el personaje vs fondo externo
    y mide ganancia de píxeles con firma de aura/destello Frenzy para confirmar 1 solo casteo."""
    zero = {"center_diff": 0.0, "outer_diff": 0.0, "aura_gain": 0.0}
    if not CV_AVAILABLE:
        return zero
    try:
        a = to_bgr(img_a)
        b = to_bgr(img_b)
        if a is None or b is None:
            return zero
        if region is not None and len(region) == 4:
            rx0, ry0, rx1, ry1 = [int(v) for v in region]
            a = a[max(0, ry0):min(a.shape[0], ry1), max(0, rx0):min(a.shape[1], rx1)]
            b = b[max(0, ry0):min(b.shape[0], ry1), max(0, rx0):min(b.shape[1], rx1)]
        if a.size == 0 or b.size == 0:
            return zero
        ah, aw = a.shape[:2]
        bh, bw = b.shape[:2]

        # Recorte central pequeño sobre el personaje
        cy0a, cy1a = int(ah * 0.32), max(int(ah * 0.32) + 1, int(ah * 0.70))
        cx0a, cx1a = int(aw * 0.34), max(int(aw * 0.34) + 1, int(aw * 0.66))
        cy0b, cy1b = int(bh * 0.32), max(int(bh * 0.32) + 1, int(bh * 0.70))
        cx0b, cx1b = int(bw * 0.34), max(int(bw * 0.34) + 1, int(bw * 0.66))
        ca = cv2.resize(a[cy0a:cy1a, cx0a:cx1a], (96, 64))
        cb = cv2.resize(b[cy0b:cy1b, cx0b:cx1b], (96, 64))
        center_diff = float(cv2.absdiff(cv2.cvtColor(ca, cv2.COLOR_BGR2GRAY), cv2.cvtColor(cb, cv2.COLOR_BGR2GRAY)).mean())

        # Franjas externas izquierda y derecha para descontar ruido global/farm
        oy0a, oy1a = int(ah * 0.25), max(int(ah * 0.25) + 1, int(ah * 0.80))
        oy0b, oy1b = int(bh * 0.25), max(int(bh * 0.25) + 1, int(bh * 0.80))
        la = cv2.cvtColor(cv2.resize(a[oy0a:oy1a, int(aw * 0.10):max(int(aw * 0.10) + 1, int(aw * 0.30))], (48, 64)), cv2.COLOR_BGR2GRAY)
        lb = cv2.cvtColor(cv2.resize(b[oy0b:oy1b, int(bw * 0.10):max(int(bw * 0.10) + 1, int(bw * 0.30))], (48, 64)), cv2.COLOR_BGR2GRAY)
        ra = cv2.cvtColor(cv2.resize(a[oy0a:oy1a, int(aw * 0.70):max(int(aw * 0.70) + 1, int(aw * 0.90))], (48, 64)), cv2.COLOR_BGR2GRAY)
        rb = cv2.cvtColor(cv2.resize(b[oy0b:oy1b, int(bw * 0.70):max(int(bw * 0.70) + 1, int(bw * 0.90))], (48, 64)), cv2.COLOR_BGR2GRAY)
        outer_diff = float(0.5 * (cv2.absdiff(la, lb).mean() + cv2.absdiff(ra, rb).mean()))

        def _aura_ratio(patch):
            pb, pg, pr = patch[:, :, 0].astype(np.int16), patch[:, :, 1].astype(np.int16), patch[:, :, 2].astype(np.int16)
            sat = np.maximum(np.maximum(pr, pg), pb) - np.minimum(np.minimum(pr, pg), pb)
            mask = (pb > 135) & ((pb > pg + 18) | (pr > 135)) & (sat > 35)
            return float(mask.mean())

        aura_gain = max(0.0, _aura_ratio(cb) - _aura_ratio(ca))
        return {
            "center_diff": round(center_diff, 3),
            "outer_diff": round(outer_diff, 3),
            "aura_gain": round(aura_gain, 4),
        }
    except Exception:
        return zero


def detect_burning_stage_banner_cv(img, region=None):
    """
    Detecta el banner horizontal oscuro con bordes finos dorados/brillantes y hojas de arce
    ('Burning Stage 10: 100% Bonus EXP!') que aparece al activar/renovar el mapa con FSR.
    Devuelve {"rect": (x0, y0, x1, y1), "text_rect": (tx0, ty0, tx1, ty1)} o None.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]
        if w < 180 or h < 24:
            return None

        if region is not None and len(region) == 4:
            rx0 = max(0, int(region[0]))
            ry0 = max(0, int(region[1]))
            rx1 = min(w, int(region[2]))
            ry1 = min(h, int(region[3]))
            is_crop = (ry1 - ry0) < 120
        elif h < 120:
            rx0, ry0, rx1, ry1 = 0, 0, w, h
            is_crop = True
        else:
            rx0 = int(w * 0.12)
            ry0 = int(h * 0.10)
            rx1 = int(w * 0.90)
            ry1 = int(h * 0.42)
            is_crop = False

        roi = bgr[ry0:ry1, rx0:rx1]
        rh, rw = roi.shape[:2]
        if rw < 180 or rh < 24:
            return None

        b = roi[:, :, 0].astype(np.float32)
        g = roi[:, :, 1].astype(np.float32)
        r = roi[:, :, 2].astype(np.float32)
        lum = 0.114 * b + 0.587 * g + 0.299 * r

        # Bordes horizontales finos: píxel brillante flanqueado arriba/abajo por sombra oscura
        # (inmune al tinte verde/azul tras compresión JPEG de Chrome Remote Desktop).
        min_bw = max(120, int(rw * (0.55 if is_crop else 0.28)))
        min_bh = 16 if is_crop else max(16, int(h * 0.032))
        max_bh = (rh - 1) if is_crop else max(min_bh + 12, int(h * 0.14))

        ridge = np.zeros((rh, rw), dtype=np.uint8)
        for y in range(1, rh - 1):
            cur = lum[y]
            d_up = cur - lum[y - 1]
            d_dn = cur - lum[y + 1]
            mask = (cur >= 92.0) & (d_up >= 28.0) & (d_dn >= 28.0)
            # Tolerar borde de 2px con el píxel vecino en la otra dirección
            if y >= 2:
                mask |= (cur >= 92.0) & ((cur - lum[y - 2]) >= 32.0) & (d_dn >= 35.0)
            if y <= rh - 3:
                mask |= (cur >= 92.0) & (d_up >= 35.0) & ((cur - lum[y + 2]) >= 32.0)
            ridge[y] = mask.astype(np.uint8)

        # Extraer segmentos horizontales continuos en cada fila candidata
        segs = []
        close_k = np.ones((1, 9), np.uint8)
        for y in range(1, rh - 1):
            if int(ridge[y].sum()) < int(min_bw * 0.65):
                continue
            closed = cv2.morphologyEx(ridge[y:y + 1, :], cv2.MORPH_CLOSE, close_k)[0]
            xs = np.where(closed > 0)[0]
            if len(xs) < min_bw:
                continue
            gaps = np.where(np.diff(xs) > 1)[0]
            starts = np.r_[0, gaps + 1]
            ends = np.r_[gaps, len(xs) - 1]
            for si, ei in zip(starts, ends):
                sx0, sx1 = int(xs[si]), int(xs[ei])
                sw = sx1 - sx0 + 1
                if sw >= min_bw and float(ridge[y, sx0:sx1 + 1].mean()) >= 0.72:
                    segs.append((y, sx0, sx1, sw))

        # Agrupar filas vecinas (±1px) por el mismo borde para no duplicar
        best = None
        for i in range(len(segs)):
            y0, x0a, x1a, wa = segs[i]
            for j in range(i + 1, len(segs)):
                y1, x0b, x1b, wb = segs[j]
                bh = y1 - y0
                if bh < min_bh:
                    continue
                if bh > max_bh:
                    break
                ox0 = max(x0a, x0b)
                ox1 = min(x1a, x1b)
                ov = ox1 - ox0 + 1
                if ov < int(0.75 * max(wa, wb)):
                    continue
                if (ov / float(bh)) < 4.2:
                    continue
                # Interior oscuro entre bordes (excluyendo 2px de cada borde)
                iy0 = y0 + 2
                iy1 = y1 - 2
                if iy1 <= iy0 + 8:
                    continue
                ix0 = ox0 + 8
                ix1 = ox1 - 8
                if ix1 <= ix0 + 80:
                    continue
                inter_lum = lum[iy0:iy1, ix0:ix1]
                mean_lum = float(inter_lum.mean())
                if mean_lum > 95.0 or mean_lum < 12.0:
                    continue
                white_ratio = float((inter_lum > 155.0).mean())
                if not (0.015 <= white_ratio <= 0.50):
                    continue

                # Guardia anti-falsos positivos: tinte cálido/dorado en bordes u hojas amarillas en esquinas
                top_gb = float((g[y0, ox0:ox1 + 1] - b[y0, ox0:ox1 + 1]).mean())
                bot_gb = float((g[y1, ox0:ox1 + 1] - b[y1, ox0:ox1 + 1]).mean())
                border_warm = (top_gb >= 6.0 and bot_gb >= 4.0) or (max(top_gb, bot_gb) >= 18.0)

                leaf_px = 0
                if not border_warm:
                    for cx, cy in ((ox0, y0), (ox1, y0), (ox0, y1), (ox1, y1)):
                        lx0, lx1 = max(0, cx - 10), min(rw, cx + 11)
                        ly0, ly1 = max(0, cy - 10), min(rh, cy + 11)
                        patch_r = r[ly0:ly1, lx0:lx1]
                        patch_g = g[ly0:ly1, lx0:lx1]
                        patch_b = b[ly0:ly1, lx0:lx1]
                        leaf_px += int(((patch_r > 145) & (patch_g > 125) & ((patch_r - patch_b) > 40)).sum())
                if not border_warm and leaf_px < 20:
                    continue

                score = float(ov) * (1.0 - min(0.8, mean_lum / 120.0))
                if best is None or score > best[0]:
                    abs_x0 = rx0 + ox0
                    abs_y0 = ry0 + y0
                    abs_x1 = rx0 + ox1
                    abs_y1 = ry0 + y1
                    best = (
                        score,
                        {
                            "rect": (int(abs_x0), int(abs_y0), int(abs_x1), int(abs_y1)),
                            "text_rect": (
                                int(abs_x0 + 14),
                                int(abs_y0 + 3),
                                int(max(abs_x0 + 20, abs_x1 - 14)),
                                int(max(abs_y0 + 8, abs_y1 - 3)),
                            ),
                        },
                    )
        return best[1] if best is not None else None
    except Exception:
        return None


def detect_sacred_power_warning_cv(img, region=None):
    """Detecta la franja azul semitransparente de advertencia 'A minimum of X Sacred Power is needed'."""
    if not CV_AVAILABLE:
        return False
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return False
        h, w = bgr.shape[:2]
        if region is not None and len(region) == 4:
            gx, gy, gw, gh = [int(v) for v in region]
        else:
            vp = detect_game_viewport_cv(bgr)
            if vp is not None and vp.get("rect"):
                gx, gy, gw, gh = [int(v) for v in vp["rect"]]
            else:
                gx, gy, gw, gh = 0, 0, w, h
        if gw < 260 or gh < 180:
            return False

        y0 = max(0, gy + int(gh * 0.16))
        y1 = min(h, gy + int(gh * 0.40))
        x0 = max(0, gx + int(gw * 0.16))
        x1 = min(w, gx + int(gw * 0.84))
        band = bgr[y0:y1, x0:x1]
        if band.shape[0] < 10 or band.shape[1] < 100:
            return False
        bb = band[:, :, 0].astype(np.int16)
        bg = band[:, :, 1].astype(np.int16)
        br = band[:, :, 2].astype(np.int16)
        blue_mask = (bb > 105) & (bg > 80) & (br < 125) & ((bb - br) > 22)
        row_ratios = blue_mask.mean(axis=1)
        qual_idxs = np.flatnonzero(row_ratios >= 0.45)
        if qual_idxs.size < 8:
            return False
        ry_a, ry_b = int(qual_idxs[0]), int(qual_idxs[-1]) + 1
        span = ry_b - ry_a
        if not (12 <= span <= max(90, int(gh * 0.20))):
            return False
        sub = band[ry_a:ry_b, :]
        white_txt = float(((sub[:, :, 0] > 185) & (sub[:, :, 1] > 185) & (sub[:, :, 2] > 185)).mean())
        return bool(white_txt >= 0.012)
    except Exception:
        return False


def detect_unexpected_modal_cv(img, region=None):
    """Detecta un popup inesperado/bloqueante cuando no está abierto ningún diálogo conocido."""
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        if (
            detect_death_dialog_cv(bgr, region=region) is not None
            or detect_go_now_cv(bgr) is not None
            or detect_teleport_confirm_cv(bgr) is not None
            or detect_already_in_area_cv(bgr) is not None
            or detect_channel_dialog_cv(bgr, region=region) is not None
            or detect_world_map_search_cv(bgr, region=region) is not None
            or detect_escape_menu_cv(bgr) is not None
        ):
            return None
        pos = detect_blocking_system_popup_cv(bgr)
        if pos is not None:
            return {"kind": "blocking_popup", "pos": pos}
        return None
    except Exception:
        return None


def diagnose_screen_state_cv(img):
    """Clasifica el estado actual del juego en una sola pasada OpenCV."""
    t0 = time.perf_counter()
    if not CV_AVAILABLE:
        return {"state": "UNAVAILABLE", "pos": None, "details": {}, "elapsed_ms": 0.0}

    bgr = to_bgr(img)
    if bgr is None:
        return {"state": "UNKNOWN", "pos": None, "details": {}, "elapsed_ms": 0.0}

    pos_dead = detect_death_dialog_cv(bgr)
    if pos_dead is not None:
        return {"state": "DEAD", "pos": pos_dead, "details": {}, "elapsed_ms": (time.perf_counter() - t0) * 1000.0}

    pos_go = detect_go_now_cv(bgr)
    if pos_go is not None:
        return {"state": "GO_NOW", "pos": pos_go, "details": {}, "elapsed_ms": (time.perf_counter() - t0) * 1000.0}

    pos_tc = detect_teleport_confirm_cv(bgr)
    if pos_tc is not None:
        return {"state": "TELEPORT_CONFIRM", "pos": pos_tc, "details": {}, "elapsed_ms": (time.perf_counter() - t0) * 1000.0}

    pos_ai = detect_already_in_area_cv(bgr)
    if pos_ai is not None:
        return {"state": "ALREADY_IN_AREA", "pos": pos_ai, "details": {}, "elapsed_ms": (time.perf_counter() - t0) * 1000.0}

    ch_info = detect_channel_dialog_cv(bgr)
    if ch_info is not None:
        return {
            "state": "CHANNEL_CHANGE_OPEN",
            "pos": ch_info.get("change_btn"),
            "details": ch_info,
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        }

    wm_info = detect_world_map_search_cv(bgr)
    if wm_info is not None:
        return {
            "state": "WORLD_MAP_OPEN",
            "pos": wm_info.get("search"),
            "details": wm_info,
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        }

    esc_menu = detect_escape_menu_cv(bgr)
    if esc_menu is not None:
        return {"state": "ESC_MENU_OPEN", "pos": (int((esc_menu[0] + esc_menu[2]) // 2), int((esc_menu[1] + esc_menu[3]) // 2)), "details": {"esc_menu": esc_menu}, "elapsed_ms": (time.perf_counter() - t0) * 1000.0}

    login_info = detect_login_screen_cv(bgr)
    if login_info is not None:
        return {"state": "LOGIN_SCREEN", "pos": login_info.get("login_btn"), "details": login_info, "elapsed_ms": (time.perf_counter() - t0) * 1000.0}

    pos_pop = detect_blocking_system_popup_cv(bgr)
    if pos_pop is not None:
        return {"state": "BLOCKING_POPUP", "pos": pos_pop, "details": {}, "elapsed_ms": (time.perf_counter() - t0) * 1000.0}

    return {"state": "GAMEPLAY", "pos": None, "details": {}, "elapsed_ms": (time.perf_counter() - t0) * 1000.0}


def analyze_live_frame_cv(img, exclude_rect=None):
    """
    Análisis integral en tiempo real de un frame completo de pantalla:
    localiza el viewport de MapleStory, SEARCH, CHANNEL CHANGE y popups en una sola pasada.
    """
    t0 = time.perf_counter()
    if not CV_AVAILABLE:
        return {
            "state": "UNAVAILABLE",
            "game": None,
            "search": None,
            "channel": None,
            "go_now": None,
            "teleport_confirm": None,
            "death": None,
            "blocking_popup": None,
            "elapsed_ms": 0.0,
        }
    bgr = to_bgr(img)
    if bgr is None:
        return {
            "state": "NO_GAME",
            "game": None,
            "search": None,
            "channel": None,
            "go_now": None,
            "teleport_confirm": None,
            "death": None,
            "blocking_popup": None,
            "elapsed_ms": 0.0,
        }
    if exclude_rect:
        bgr = _mask_excluded_rects(bgr, exclude_rect)

    game = detect_game_viewport_cv(bgr)
    if game is not None:
        gx, gy, gw, gh = game["rect"]
        region = (gx, gy, gx + gw, gy + gh)
    else:
        region = None

    channel = detect_channel_dialog_cv(bgr, region=region)
    if channel is None and region is not None:
        channel = detect_channel_dialog_cv(bgr)

    search = detect_world_map_search_cv(bgr, region=region)
    if search is None and region is not None:
        search = detect_world_map_search_cv(bgr)

    go_now = detect_go_now_cv(bgr)
    teleport_confirm = detect_teleport_confirm_cv(bgr)
    death = detect_death_dialog_cv(bgr, region=region)
    esc_menu = detect_escape_menu_cv(bgr)
    blocking_popup = None
    if death is None and go_now is None and teleport_confirm is None and channel is None and esc_menu is None:
        blocking_popup = detect_blocking_system_popup_cv(bgr)
    familiar = detect_familiar_icon_cv(bgr, region=region)
    fsr = detect_fsr_icon_cv(bgr, region=region)

    if death is not None:
        state = "DEAD"
    elif go_now is not None:
        state = "GO_NOW"
    elif teleport_confirm is not None:
        state = "TELEPORT_CONFIRM"
    elif channel is not None:
        state = "CHANNEL_CHANGE_OPEN"
    elif esc_menu is not None:
        state = "ESC_MENU_OPEN"
    elif search is not None:
        state = "WORLD_MAP_OPEN"
    elif blocking_popup is not None:
        state = "BLOCKING_POPUP"
    elif game is not None:
        state = "GAMEPLAY"
    else:
        state = "NO_GAME"

    return {
        "state": state,
        "game": game,
        "search": search,
        "channel": channel,
        "esc_menu": esc_menu,
        "go_now": go_now,
        "teleport_confirm": teleport_confirm,
        "death": death,
        "blocking_popup": blocking_popup,
        "familiar": familiar,
        "fsr": fsr,
        "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
    }


def render_live_overlay_cv(img, analysis, max_w=760, max_h=460):
    """Dibuja cajas/miras anotadas sobre el frame y devuelve PIL.Image (RGB) escalado."""
    if not CV_AVAILABLE or img is None:
        return None
    from PIL import Image as _PILImage
    canvas = to_bgr(img).copy()
    an = analysis or {}

    def _draw_cross(pt, color, label=None):
        if pt is None:
            return
        px, py = int(pt[0]), int(pt[1])
        cv2.circle(canvas, (px, py), 8, color, 2, cv2.LINE_AA)
        cv2.line(canvas, (px - 12, py), (px + 12, py), color, 1, cv2.LINE_AA)
        cv2.line(canvas, (px, py - 12), (px, py + 12), color, 1, cv2.LINE_AA)
        if label:
            cv2.putText(canvas, label, (px + 10, max(16, py - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.48, color, 1, cv2.LINE_AA)

    game = an.get("game")
    if game and game.get("rect"):
        gx, gy, gw, gh = game["rect"]
        cv2.rectangle(canvas, (gx, gy), (gx + gw, gy + gh), (250, 165, 96), 2)
        cv2.putText(canvas, "MAPLE VIEWPORT", (gx + 6, max(18, gy + 18)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (250, 165, 96), 2, cv2.LINE_AA)
        _draw_cross(game.get("focus"), (250, 165, 96), "FOCUS")

    search = an.get("search")
    if search:
        if search.get("card"):
            x0, y0, x1, y1 = search["card"]
            cv2.rectangle(canvas, (x0, y0), (x1, y1), (129, 185, 16), 2)
            cv2.putText(canvas, "SEARCH", (x0, max(16, y0 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (129, 185, 16), 2, cv2.LINE_AA)
        if search.get("search"):
            sx, sy = int(search["search"][0]), int(search["search"][1])
            cv2.circle(canvas, (sx, sy), 6, (129, 185, 16), 2, cv2.LINE_AA)
        if search.get("result"):
            _draw_cross(search["result"], (80, 240, 120), "RESULT")

    ch = an.get("channel")
    if ch:
        if ch.get("panel"):
            x0, y0, x1, y1 = ch["panel"]
            cv2.rectangle(canvas, (x0, y0), (x1, y1), (255, 210, 0), 2)
            cv2.putText(
                canvas, f"CH. {ch['ch']:02d} ACTIVO", (x0, max(16, y0 - 6)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 210, 0), 2, cv2.LINE_AA,
            )
        if ch.get("ch1") and ch.get("ch30"):
            cx1, cy1 = ch["ch1"]
            cx30, cy30 = ch["ch30"]
            for num_ch in range(1, 32):
                rr, cc = (6, 0) if num_ch == 31 else ((num_ch - 1) // 5, (num_ch - 1) % 5)
                px = int(round(cx1 + cc * (cx30 - cx1) / 4.0))
                py = int(round(cy1 + rr * (cy30 - cy1) / 5.0))
                if num_ch == ch.get("ch"):
                    cv2.circle(canvas, (px, py), 6, (0, 255, 255), 2, cv2.LINE_AA)
                else:
                    cv2.circle(canvas, (px, py), 2, (255, 210, 0), -1, cv2.LINE_AA)
        if ch.get("change_btn"):
            _draw_cross(ch["change_btn"], (220, 80, 255), "BTN CC")

    _draw_cross(an.get("go_now"), (0, 210, 255), "GO NOW")
    _draw_cross(an.get("teleport_confirm"), (0, 220, 120), "CONFIRM")
    _draw_cross(an.get("death"), (60, 60, 255), "DEAD")
    _draw_cross(an.get("blocking_popup"), (0, 140, 255), "POPUP")

    fam = an.get("familiar")
    if fam and fam.get("box"):
        fx, fy, fw, fh = fam["box"]
        cv2.rectangle(canvas, (fx, fy), (fx + fw, fy + fh), (249, 121, 232), 2)
        cv2.putText(canvas, "FAMILIAR", (max(0, fx - 12), max(14, fy + fh + 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (249, 121, 232), 1, cv2.LINE_AA)

    fsr = an.get("fsr")
    if fsr and fsr.get("box"):
        fx, fy, fw, fh = fsr["box"]
        is_ready = bool(fsr.get("ready"))
        col = (80, 230, 110) if is_ready else (60, 146, 251)
        lbl = "FSR READY" if is_ready else "FSR CD"
        cv2.rectangle(canvas, (fx, fy), (fx + fw, fy + fh), col, 2)
        cv2.putText(canvas, lbl, (max(0, fx - 14), max(14, fy - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.42, col, 1, cv2.LINE_AA)

    ch_h, ch_w = canvas.shape[:2]
    scale = min(float(max_w) / max(1, ch_w), float(max_h) / max(1, ch_h), 1.0)
    if scale < 1.0:
        nw = max(1, int(round(ch_w * scale)))
        nh = max(1, int(round(ch_h * scale)))
        canvas = cv2.resize(canvas, (nw, nh), interpolation=cv2.INTER_AREA)
    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
    return _PILImage.fromarray(rgb)


_FAMILIAR_ICON_TOP_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAABQAAAAMCAIAAADtbgqsAAAC3UlEQVQoFQXBaUiTYRwA8Of/vO9udW/LuTTnnEdBgdphiWnSQYcEQalzSnkQaVEYBGYUfuiTBQl9U3TzmFAU0klJfihplWnkUPJA8t7SNrc556537/P0+4Ht48Oa2x03G5sBEEaEUgqIIoQwYAoMIQQAEFBCgAHAmBJCBAosxi3NTdBwpaT2WnPKzsxwmGEBydkoQwTAmIZYgQAlCAFlMWVYEmV4sVzCB3gsIEGMfk7boMJwqdfUNTzosU4GEhSS08miBAWAB7sX6aZfEAjCAEoZUumxEL/F7tMINi9sbAXYUOzZXWA0VFvMppbeOVdGWmjVXRLki2ScfzniWMFOvETiCPgYDUnekSjE6cNUq9j6GxYoQSqiKtBAuaGqz2QefO8emo9wYihJkmg3wD4VdEv5/Vd1oEbIi8Y7V+Q+kXa3xKNG/Q5h1R8o2q04cUYFxrLLls4u+6AzuKGSylFKlig66nOMh13JvgP16UhCUQQmLMuyKZkuQzkh3uyjOEbHSadn79ZlQGVZVY/J7H31T+KOibJRZb7SZfWGltj1WHfOdR3iEPKiyR671B6blBSzKKEvBd4e5AsS+TKDCiqNtT3tHdNP1iMLckKpwPj02oSAh7p8flVeRH9Ms2j9tzaE1MrtHAd/VjY9mBUQ4bShww1qMBpqLO2db+6NFVbsYUUMWhbePf2m4NU5qVlfZocvN+b1tn7L1+dPLM4EGGdx6X6sZymln7tt51sOgdFQbWkzvbj/48Kd3PYbX09VZDIqnKbQfPmwEBRvnKnLGTCPSQLbik7p5rdWwY8Humfq2wqfPRgyPiqC8vKavrbO1022c2XZv747Uo/HzX5dy7uYPjU6t+doGssxKIBG3v0+dGLvJ/NEVnHq1Gt3wUnd815r6eMjUG6o7usw2R47Z0fcGaUiaQzS6hOtrQ5OHrcaXDtYmjLav5wo03i8noJbya41j9O+ufKWZubGZzep/wMxDlYxJdh6GwAAAABJRU5ErkJggg=="
)
_FAMILIAR_TMPL_CACHE = None


def _get_familiar_template_bgr():
    global _FAMILIAR_TMPL_CACHE
    if _FAMILIAR_TMPL_CACHE is not None:
        return _FAMILIAR_TMPL_CACHE
    if not CV_AVAILABLE:
        return None
    try:
        raw = base64.b64decode(_FAMILIAR_ICON_TOP_B64)
        arr = np.frombuffer(raw, dtype=np.uint8)
        tmpl = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if tmpl is not None:
            _FAMILIAR_TMPL_CACHE = tmpl
        return tmpl
    except Exception:
        return None


def _estimate_familiar_digits_cv(icon_bgr):
    """
    Estima si el contador numérico del ícono de Familiar está en rango bajo (<1000, 1–3 dígitos)
    o completo de 4 dígitos (1000..2000) midiendo la extensión del contorno negro inferior.
    """
    if not CV_AVAILABLE or icon_bgr is None or icon_bgr.size == 0:
        return {"digit_count_est": "unknown", "blk_span": 0.0, "right_blk": 0.0, "left_blk": 0.0}
    try:
        ih, iw = icon_bgr.shape[:2]
        if iw < 10 or ih < 10:
            return {"digit_count_est": "unknown", "blk_span": 0.0, "right_blk": 0.0, "left_blk": 0.0}
        by0 = int(ih * 0.54)
        by1 = max(by0 + 2, ih - 2)
        bx0 = 2
        bx1 = max(bx0 + 2, iw - 2)
        band = icon_bgr[by0:by1, bx0:bx1]
        if band.size == 0:
            return {"digit_count_est": "unknown", "blk_span": 0.0, "right_blk": 0.0, "left_blk": 0.0}
        gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
        rw = gray.shape[1]
        half = max(1, rw // 2)
        left_blk = float((gray[:, :half] < 55).mean())
        right_blk = float((gray[:, half:] < 55).mean())
        # Señal robusta en las columnas derechas (x >= 78%) donde vive el 4.º dígito (>=1000)
        rcol_start = int(rw * 0.78)
        rc_dark = float((gray[:, rcol_start:] < 85).mean()) if rcol_start < rw else 0.0
        col_dark85 = (gray < 85).mean(axis=0)
        idx85 = np.where(col_dark85 >= 0.25)[0]
        span85 = float((idx85.max() + 1) / rw) if len(idx85) else 0.0
        est = "low" if (rc_dark < 0.20 or span85 < 0.90) else "4digits"
        return {
            "digit_count_est": est,
            "blk_span": float(span85),
            "r_dark": float(rc_dark),
            "right_blk": float(right_blk),
            "left_blk": float(left_blk),
        }
    except Exception:
        return {"digit_count_est": "unknown", "blk_span": 0.0, "right_blk": 0.0, "left_blk": 0.0}


def detect_familiar_icon_cv(img, region=None):
    """
    Detecta dinámicamente el ícono magenta de Familiar Gauge en toda la esquina superior
    derecha (aunque cambie de columna o de fila en la barra de buffs) y estima si el
    gauge visible es bajo (<1000) o de 4 dígitos (1000..2000).
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        tmpl = _get_familiar_template_bgr()
        if bgr is None or tmpl is None:
            return None
        h, w = bgr.shape[:2]
        if w < 240 or h < 180:
            return None

        if region is not None:
            rx0, ry0, rx1, ry1 = [int(v) for v in region]
            rw = max(1, rx1 - rx0)
            rh = max(1, ry1 - ry0)
            x0 = max(0, rx0 + int(rw * 0.35))
            y0 = max(0, ry0)
            x1 = min(w, rx1)
            y1 = min(h, ry0 + int(rh * 0.26))
        else:
            tb = detect_maple_titlebar_cv(bgr)
            if tb is not None:
                cx, cy, cw = tb
                x0 = max(0, cx + int(cw * 0.35))
                y0 = max(0, cy)
                x1 = min(w, cx + cw)
                y1 = min(h, cy + int(cw * 0.25))
            else:
                vp = detect_game_viewport_cv(bgr)
                if vp is not None and vp.get("rect"):
                    gx, gy, gw, gh = vp["rect"]
                    x0 = max(0, gx + int(gw * 0.35))
                    y0 = max(0, gy)
                    x1 = min(w, gx + gw)
                    y1 = min(h, gy + int(gh * 0.26))
                else:
                    x0 = max(0, int(w * 0.35))
                    y0 = 0
                    x1 = w
                    y1 = min(h, int(h * 0.26))

        roi = bgr[y0:y1, x0:x1]
        if roi.shape[1] < 24 or roi.shape[0] < 16:
            return None

        rb = roi[:, :, 0].astype(np.int16)
        rg = roi[:, :, 1].astype(np.int16)
        rr = roi[:, :, 2].astype(np.int16)
        is_mag = ((rr > 130) & (rb > 130) & ((rr - rg) > 22) & ((rb - rg) > 20)).astype(np.float32)

        best_score = -1.0
        best_mag = 0.0
        best_box = None
        for sc in (0.65, 0.72, 0.80, 0.85, 0.90, 0.95, 1.0, 1.08, 1.18, 1.30, 1.45, 1.60):
            tw = max(8, int(round(tmpl.shape[1] * sc)))
            th = max(6, int(round(tmpl.shape[0] * sc)))
            if tw >= roi.shape[1] or th >= roi.shape[0]:
                continue
            t_rs = cv2.resize(tmpl, (tw, th), interpolation=cv2.INTER_AREA if sc < 1.0 else cv2.INTER_CUBIC)
            res = cv2.matchTemplate(roi, t_rs, cv2.TM_CCOEFF_NORMED)
            res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
            mag_full = cv2.boxFilter(is_mag, -1, (tw, th), normalize=True, borderType=cv2.BORDER_CONSTANT)
            mag_grid = mag_full[th // 2 : th // 2 + res.shape[0], tw // 2 : tw // 2 + res.shape[1]]
            masked_res = np.where(mag_grid >= 0.28, res, -1.0)
            _minv, maxv, _minl, maxl = cv2.minMaxLoc(masked_res)
            if maxv > best_score and maxv > 0.0:
                px, py = int(maxl[0]), int(maxl[1])
                patch = roi[py:py + th, px:px + tw]
                pb = patch[:, :, 0].astype(np.int16)
                pg = patch[:, :, 1].astype(np.int16)
                pr = patch[:, :, 2].astype(np.int16)
                mag_r = float(((pr > 130) & (pb > 130) & ((pr - pg) > 22) & ((rb := pb) - pg > 20)).mean())
                _ = rb
                if mag_r >= 0.28:
                    # Filtro discriminante anti-impostor (loto rosado): el ícono REAL de Familiar tiene dos puntos azules en las esquinas superiores
                    bh_cand = int(round(tw * 1.05))
                    top_h = max(1, min(th, int(round(bh_cand * 0.42))))
                    top_p = roi[py:py + top_h, px:px + tw]
                    tb = top_p[:, :, 0].astype(np.int16)
                    tr = top_p[:, :, 2].astype(np.int16)
                    cw = max(1, int(tw * 0.32))
                    l_blue = float(((tb[:, :cw] > 140) & ((tb[:, :cw] - tr[:, :cw]) > 12)).mean())
                    r_blue = float(((tb[:, -cw:] > 140) & ((tb[:, -cw:] - tr[:, -cw:]) > 12)).mean())
                    if l_blue < 0.16 or r_blue < 0.16:
                        continue
                    best_score = float(maxv)
                    best_mag = mag_r
                    best_box = (int(x0 + px), int(y0 + py), int(tw), int(bh_cand))

        if best_box is None:
            return None
        if not ((best_score >= 0.70 and best_mag >= 0.28) or (best_score >= 0.56 and best_mag >= 0.45)):
            return None
        ax, ay, tw, bh = best_box
        dy0 = min(h - 1, ay + int(bh * 0.46))
        dy1 = min(h, ay + bh + 2)
        digits_patch = bgr[dy0:dy1, ax:min(w, ax + tw)].copy()
        icon_patch = bgr[ay:min(h, ay + bh), ax:min(w, ax + tw)]
        est_info = _estimate_familiar_digits_cv(icon_patch)
        return {
            "box": best_box,
            "score": float(best_score),
            "mag_ratio": float(best_mag),
            "digits_patch": digits_patch,
            **est_info,
        }
    except Exception:
        return None


def compute_familiar_digits_diff_cv(patch_a, patch_b):
    """Compara la franja inferior de dígitos del ícono de Familiar (0.0 = idéntico)."""
    if not CV_AVAILABLE or patch_a is None or patch_b is None:
        return 0.0
    try:
        a = to_bgr(patch_a)
        b = to_bgr(patch_b)
        if a is None or b is None or a.size == 0 or b.size == 0:
            return 0.0
        ga = cv2.cvtColor(cv2.resize(a, (32, 16), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        gb = cv2.cvtColor(cv2.resize(b, (32, 16), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        return float(cv2.absdiff(ga, gb).mean())
    except Exception:
        return 0.0


_FSR_ICON_BODY_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAABEAAAAMCAIAAAALR8HoAAACbUlEQVQoFR3BW0hTcRwA4N/vnOOZzjOdR81NV96ipkGFVoTSQ5eHXGRhERgLwsTARNBezCQykWgU9VKCWJSXBG8PKSliaWkwLC/M5jV0dLEtZffr2c75R30feuZnZFubURKBWG5y4Ys4M7ZbFcXIfqo4C0QCEK1c2VbFH7sRhxqBVWDIHyuJ6Pk8HWu3YlAAQEjlPzVXJwStuUcIgOhxgSIxEqHZqXXFvoaemvom/VndIT4NXVMTih8bGJYAKKAk5x6ls6UyYyf9zRxkdWXRs918Cvpzj+u7Lbo6XW/bwPX8K2h/P6JcW0Nlguh2uzKTlprKC/PkosQarcrC5yPG2rIDako/bttRqh21Tch87ObrLbS/G1SuLBNAEi83Tg4VSgsgebcE3lPSkFV02W76aDQ00bpLxfW1/ClecpBzmjNoG30TNWsMInInC9yNlWnJEXcQvybnFxg6gJaD4HuoL80ruVhteERYQII1FVX4Z2yYTH8IMQx/4qi3royPh98pB3cZOkHOA8KKad5q2XjS8UogIiChCKEJ4npPO7NmZhScPCfb8bgxSfL7Km6nFF8DigEgAKR/sNNJbT970ZqqUt2/dxcjDDrGh0Mjb7msbIfP+31xLsdiClbWqc9fJYgICACdAy/bRltMxmVOIT9ctB8EGsPmOWt/b7JWC1ycS4osPn2QWXUz/fQFghQQCilo72u/09rgsLpIWNJo1YHVEHpXl6Jtv2giAhC/3cVq1IEEXpGxF5CB/7r6usqryjGGEpyhGFbWfKsRHesbbMBDkTAgEpFISFhNOqNMhH8QAJaWzSIdFpGiJWSAAhH+Aq/VF/UU4qPrAAAAAElFTkSuQmCC"
)
_FSR_TMPL_CACHE = None


def _get_fsr_template_bgr():
    global _FSR_TMPL_CACHE
    if _FSR_TMPL_CACHE is not None:
        return _FSR_TMPL_CACHE
    if not CV_AVAILABLE:
        return None
    try:
        raw = base64.b64decode(_FSR_ICON_BODY_B64)
        arr = np.frombuffer(raw, dtype=np.uint8)
        tmpl = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if tmpl is not None:
            _FSR_TMPL_CACHE = tmpl
        return tmpl
    except Exception:
        return None


def _classify_fsr_patch_ready(patch):
    """Clasifica un recorte del ícono FSR como listo (sin número en CD) o en cooldown."""
    ph, pw = patch.shape[:2]
    tr_y0 = max(0, int(ph * 0.05))
    tr_y1 = max(tr_y0 + 2, int(ph * 0.42))
    tr_x0 = max(0, int(pw * 0.58))
    tr_x1 = max(tr_x0 + 1, pw - max(1, int(pw * 0.06)))
    tr = patch[tr_y0:tr_y1, tr_x0:tr_x1]
    tr_gray = cv2.cvtColor(tr, cv2.COLOR_BGR2GRAY)
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    v_mean = float(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[:, :, 2].mean())
    wb = float(((patch[:, :, 0] > 168) & (patch[:, :, 1] > 165) & (patch[:, :, 2] > 178)).mean())
    pb = patch[:, :, 0].astype(np.int16)
    pg = patch[:, :, 1].astype(np.int16)
    pr = patch[:, :, 2].astype(np.int16)
    bright_orange = float(((pr > 150) & (pg > 55) & (pb < 90) & ((pr - pb) > 80)).mean())
    dark_ratio = float((gray < 70).mean())
    tr_mean = float(tr_gray.mean())
    tr_dark = float((tr_gray < 115).mean())
    tr_bright = float((tr_gray > 190).mean())
    ready = bool(
        wb >= 0.28
        and v_mean >= 165.0
        and tr_dark <= 0.14
        and tr_bright >= 0.45
        and tr_mean >= 175.0
        and bright_orange >= 0.025
        and dark_ratio <= 0.45
    )
    return {
        "ready": ready,
        "on_cd": (not ready),
        "v_mean": v_mean,
        "white_bg": wb,
        "bright_orange": bright_orange,
        "dark_ratio": dark_ratio,
        "tr_mean": tr_mean,
        "tr_dark": tr_dark,
        "tr_bright": tr_bright,
    }


def detect_fsr_icon_cv(img, region=None, hint_box=None):
    """
    Detecta el ícono de Firestarter Ring (Tecla 2) en la barra inferior derecha y
    determina si está disponible (sin número arriba a la derecha, fondo claro) o en CD.
    Soporta detección oscurecida por cooldown (con/sin dígitos) y fallback por hint_box
    solo para confirmar ON_CD (nunca ready=True desde hint_box solo).
    Devuelve {"box": (x, y, w, h), "score": float, "ready": bool, "on_cd": bool, ...} o None.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]

        def _orange_ratio(patch):
            if patch.size == 0:
                return 0.0
            pb = patch[:, :, 0].astype(np.int16)
            pg = patch[:, :, 1].astype(np.int16)
            pr = patch[:, :, 2].astype(np.int16)
            return float(((pr > 150) & (pg > 55) & (pb < 90) & ((pr - pb) > 80)).mean())

        def _dark_warm_ratio(patch):
            if patch.size == 0:
                return 0.0
            pb = patch[:, :, 0].astype(np.int16)
            pg = patch[:, :, 1].astype(np.int16)
            pr = patch[:, :, 2].astype(np.int16)
            return float(((pr > 50) & (pg > 20) & ((pr - pb) > 22) & (pr >= pg)).mean())

        # Caso directo: recorte individual del ícono FSR
        if w <= 48 and h <= 48 and w >= 12 and h >= 12:
            if _orange_ratio(bgr) >= 0.025:
                cls = _classify_fsr_patch_ready(bgr)
                return {"box": (0, 0, int(w), int(h)), "score": 1.0, **cls}
            if _dark_warm_ratio(bgr) >= 0.020:
                cls = _classify_fsr_patch_ready(bgr)
                return {
                    "box": (0, 0, int(w), int(h)),
                    "score": 1.0,
                    **cls,
                    "ready": False,
                    "on_cd": True,
                    "reason": "darkened_match",
                }
            return None

        tmpl = _get_fsr_template_bgr()
        if tmpl is None or w < 220 or h < 140:
            return None

        if region is not None:
            rx0, ry0, rx1, ry1 = [int(v) for v in region]
            rw = max(1, rx1 - rx0)
            rh = max(1, ry1 - ry0)
            x0 = max(0, rx0 + int(rw * 0.42))
            y0 = max(0, ry0 + int(rh * 0.72))
            x1 = min(w, rx1)
            y1 = min(h, ry1)
        else:
            vp = detect_game_viewport_cv(bgr)
            if vp is not None and vp.get("rect"):
                gx, gy, gw, gh = vp["rect"]
                x0 = max(0, gx + int(gw * 0.42))
                y0 = max(0, gy + int(gh * 0.72))
                x1 = min(w, gx + gw)
                y1 = min(h, gy + gh)
            else:
                x0 = max(0, int(w * 0.40))
                y0 = max(0, int(h * 0.72))
                x1 = w
                y1 = h

        best_score = 0.0
        best_box = None
        roi = bgr[y0:y1, x0:x1]
        if roi.shape[1] >= 18 and roi.shape[0] >= 14:
            for sc in (0.52, 0.60, 0.70, 0.78, 0.85, 0.92, 1.0, 1.08, 1.18, 1.30, 1.45):
                tw = max(10, int(round(tmpl.shape[1] * sc)))
                th = max(8, int(round(tmpl.shape[0] * sc)))
                if tw >= roi.shape[1] or th >= roi.shape[0]:
                    continue
                t_rs = cv2.resize(tmpl, (tw, th), interpolation=cv2.INTER_AREA if sc < 1.0 else cv2.INTER_CUBIC)
                res = cv2.matchTemplate(roi, t_rs, cv2.TM_CCOEFF_NORMED)
                res = np.nan_to_num(res, nan=0.0, posinf=0.0, neginf=0.0)
                _minv, maxv, _minl, maxl = cv2.minMaxLoc(res)
                if maxv > best_score:
                    full_w = int(round(tw / 0.85))
                    full_h = int(round(th / 0.60))
                    fx = max(0, min(w - full_w, x0 + int(maxl[0]) - int(round(full_w * 0.10))))
                    fy = max(0, min(h - full_h, y0 + int(maxl[1]) - int(round(full_h * 0.35))))
                    best_score = float(maxv)
                    best_box = (int(fx), int(fy), int(full_w), int(full_h))

        # Caso A: Match fuerte/brillante
        if best_box is not None and best_score >= 0.72:
            fx, fy, fw, fh = best_box
            patch = bgr[fy:fy + fh, fx:fx + fw]
            if _orange_ratio(patch) >= 0.025:
                cls = _classify_fsr_patch_ready(patch)
                return {"box": best_box, "score": float(best_score), **cls}
            if _dark_warm_ratio(patch) >= 0.020:
                cls = _classify_fsr_patch_ready(patch)
                return {
                    "box": best_box,
                    "score": float(best_score),
                    **cls,
                    "ready": False,
                    "on_cd": True,
                    "reason": "darkened_match",
                }

        # Caso B: Match oscurecido o parcialmente tapado por dígito de CD
        if best_box is not None and best_score >= 0.56:
            fx, fy, fw, fh = best_box
            patch = bgr[fy:fy + fh, fx:fx + fw]
            if _dark_warm_ratio(patch) >= 0.020:
                cls = _classify_fsr_patch_ready(patch)
                return {
                    "box": best_box,
                    "score": float(best_score),
                    **cls,
                    "ready": False,
                    "on_cd": True,
                    "reason": "darkened_cd_match",
                }

        # Caso C: Posición cacheada del slot FSR (solo para confirmar CD, nunca READY)
        if hint_box is not None and len(hint_box) == 4:
            hx, hy, hw, hh = [int(round(v)) for v in hint_box]
            hx0 = max(0, hx)
            hy0 = max(0, hy)
            hx1 = min(w, hx + hw)
            hy1 = min(h, hy + hh)
            if (hx1 - hx0) >= 10 and (hy1 - hy0) >= 10:
                h_patch = bgr[hy0:hy1, hx0:hx1]
                cls = _classify_fsr_patch_ready(h_patch)
                if not cls["ready"]:
                    return {
                        "box": (int(hx0), int(hy0), int(hx1 - hx0), int(hy1 - hy0)),
                        "score": float(best_score),
                        **cls,
                        "ready": False,
                        "on_cd": True,
                        "reason": "hint_box_cd",
                    }
        return None
    except Exception:
        return None


def save_diagnostic_snapshot_cv(img, diag, reason, debug_dir, max_files=15):
    """Guarda una captura anotada JPEG en debug_cv/ y mantiene como máximo max_files archivos."""
    if not CV_AVAILABLE or img is None:
        return None
    try:
        os.makedirs(debug_dir, exist_ok=True)
        canvas = to_bgr(img).copy()
        state = (diag or {}).get("state", "UNKNOWN")
        pos = (diag or {}).get("pos")
        details = (diag or {}).get("details") or {}

        if "panel" in details and details["panel"]:
            x0, y0, x1, y1 = details["panel"]
            cv2.rectangle(canvas, (x0, y0), (x1, y1), (255, 190, 0), 2)
        if "card" in details and details["card"]:
            x0, y0, x1, y1 = details["card"]
            cv2.rectangle(canvas, (x0, y0), (x1, y1), (0, 230, 120), 2)
        if pos is not None:
            px, py = int(pos[0]), int(pos[1])
            cv2.circle(canvas, (px, py), 10, (0, 0, 255), 2)
            cv2.line(canvas, (px - 14, py), (px + 14, py), (0, 0, 255), 1)
            cv2.line(canvas, (px, py - 14), (px, py + 14), (0, 0, 255), 1)

        label = f"OpenCV: {state} | {reason}"
        cv2.rectangle(canvas, (0, 0), (canvas.shape[1], 28), (15, 18, 22), -1)
        cv2.putText(canvas, label[:95], (8, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (0, 230, 180), 1, cv2.LINE_AA)

        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", str(reason or "err")).strip("_")[:28] or "err"
        out_path = os.path.join(debug_dir, f"err_{ts}_{slug}.jpg")
        cv2.imwrite(out_path, canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 86])

        # Rotación para no llenar el disco
        files = sorted(
            [os.path.join(debug_dir, fn) for fn in os.listdir(debug_dir) if fn.endswith(".jpg")],
            key=os.path.getmtime,
        )
        while len(files) > max_files:
            old = files.pop(0)
            try:
                os.remove(old)
            except Exception:
                pass
        return out_path
    except Exception:
        return None


_TOWN_BUFF_F6_TEMPLATE_CACHE = {}


def _load_town_buff_f6_template(template_path=None):
    """Carga y cachea assets/town_buff_f6.png tanto en modo .py como en PyInstaller (.exe)."""
    if not CV_AVAILABLE:
        return None
    import sys as _sys
    candidates = []
    if template_path:
        candidates.append(template_path)
    meipass = getattr(_sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "assets", "town_buff_f6.png"))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "town_buff_f6.png"))
    for p in candidates:
        if p and os.path.exists(p):
            if p not in _TOWN_BUFF_F6_TEMPLATE_CACHE:
                img = cv2.imread(p)
                if img is not None and img.size > 0:
                    _TOWN_BUFF_F6_TEMPLATE_CACHE[p] = img
            return _TOWN_BUFF_F6_TEMPLATE_CACHE.get(p)
    return None


def detect_town_buff_f6_cv(img, region=None, template_path=None):
    """
    Detecta el buff de ciudad (tecla F6) EXCLUSIVAMENTE en la barra de buffs
    superior derecha del juego — JAMÁS escanea la barra inferior del teclado.
    Recorta la plantilla al 70% superior para tolerar el contador numérico inferior.
    """
    if not CV_AVAILABLE:
        return None
    try:
        tpl = _load_town_buff_f6_template(template_path=template_path)
        if tpl is None:
            return None
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]

        if region is not None:
            rx0, ry0, rx1, ry1 = [int(v) for v in region]
            rx0, ry0 = max(0, rx0), max(0, ry0)
            rx1, ry1 = min(w, rx1), min(h, ry1)
            rw, rh = rx1 - rx0, ry1 - ry0
            if rw < 140 or rh < 100:
                return None
            sx0 = rx0 + int(rw * 0.42)
            sx1 = rx1
            sy0 = ry0
            sy1 = min(ry1, ry0 + min(195, max(90, int(rh * 0.28))))
        else:
            tb = detect_maple_titlebar_cv(bgr)
            if tb is not None:
                tx, ty, tw = [int(v) for v in tb]
                sx0 = max(0, tx + int(tw * 0.42))
                sx1 = min(w, tx + tw)
                sy0 = max(0, ty)
                sy1 = min(h, ty + min(195, max(90, int(tw * 0.20))))
            else:
                sx0 = int(w * 0.42)
                sx1 = w
                sy0 = 0
                sy1 = min(h, min(195, max(90, int(h * 0.28))))

        roi = bgr[sy0:sy1, sx0:sx1]
        rh_s, rw_s = roi.shape[:2]
        if rw_s < 20 or rh_s < 20:
            return None

        th_orig, tw_orig = tpl.shape[:2]
        tpl_top_h = max(10, int(round(th_orig * 0.71)))
        tpl_top = tpl[:tpl_top_h, :, :]

        best_score = -1.0
        best_box = None
        for sz in (16, 18, 20, 22, 24, 26, 28, 30, 32):
            th = max(10, int(round(sz * (tpl_top_h / float(tw_orig)))))
            if rw_s < sz or rh_s < th:
                continue
            t_rs = cv2.resize(tpl_top, (sz, th), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(roi, t_rs, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(res)
            if float(mx) > best_score:
                lx, ly = int(loc[0]), int(loc[1])
                patch = roi[ly:min(rh_s, ly + sz), lx:min(rw_s, lx + sz)]
                if patch.size == 0:
                    continue
                pb, pg, pr = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
                gold_r = float(((pr > 130) & (pg > 105) & (pb < 110)).mean())
                cyan_r = float(((pb > 135) & (pg > 145)).mean())
                if gold_r >= 0.08 and cyan_r >= 0.08:
                    best_score = float(mx)
                    best_box = (sx0 + lx, sy0 + ly, int(sz), int(sz))

        if best_box is not None and best_score >= 0.68:
            return {"box": best_box, "score": round(best_score, 3)}
        return None
    except Exception:
        return None


_GEARDOCK_ICON_TEMPLATE_CACHE = {}


def _load_geardock_icon_template(template_path=None):
    """Carga y cachea assets/geardock_icon.png tanto en modo .py como en PyInstaller (.exe)."""
    if not CV_AVAILABLE:
        return None
    import sys as _sys
    candidates = []
    if template_path:
        candidates.append(template_path)
    meipass = getattr(_sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "assets", "geardock_icon.png"))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "geardock_icon.png"))
    for p in candidates:
        if p and os.path.exists(p):
            if p not in _GEARDOCK_ICON_TEMPLATE_CACHE:
                img = cv2.imread(p)
                if img is not None and img.size > 0:
                    _GEARDOCK_ICON_TEMPLATE_CACHE[p] = img
            return _GEARDOCK_ICON_TEMPLATE_CACHE.get(p)
    return None


def detect_geardock_icon_cv(img, region=None, template_path=None):
    """
    Detecta el icono de acceso rápido a Geardock (Maple Guide / tecla U) en
    cualquier posición del viewport del juego, ya que varía entre cuentas.
    Devuelve {"box": (x, y, w, h), "center": (cx, cy), "score": float, "scale": float} o None.
    """
    if not CV_AVAILABLE:
        return None
    try:
        tpl = _load_geardock_icon_template(template_path=template_path)
        if tpl is None:
            return None
        bgr = to_bgr(img)
        if bgr is None:
            return None
        h, w = bgr.shape[:2]

        if region is not None:
            rx0, ry0, rx1, ry1 = [int(v) for v in region]
            sx0, sy0 = max(0, rx0), max(0, ry0)
            sx1, sy1 = min(w, rx1), min(h, ry1)
        else:
            vp = detect_game_viewport_cv(bgr)
            if vp is not None and vp.get("rect"):
                vx, vy, vw, vh = [int(v) for v in vp["rect"]]
                sx0 = max(0, vx - 10)
                sy0 = max(0, vy - 10)
                sx1 = min(w, vx + vw + 10)
                sy1 = min(h, vy + vh + 10)
            else:
                tb = detect_maple_titlebar_cv(bgr)
                if tb is not None:
                    tx, ty, tw = [int(v) for v in tb]
                    sx0 = max(0, tx)
                    sy0 = max(0, ty)
                    sx1 = min(w, tx + tw)
                    sy1 = min(h, ty + int(round(tw * 0.72)))
                else:
                    sx0, sy0, sx1, sy1 = 0, 0, w, h

        roi = bgr[sy0:sy1, sx0:sx1]
        rh_s, rw_s = roi.shape[:2]
        if rw_s < 28 or rh_s < 24:
            return None

        th_orig, tw_orig = tpl.shape[:2]
        best_score = -1.0
        best_box = None
        best_scale = 1.0
        for scale in (0.65, 0.72, 0.80, 0.88, 0.94, 1.00, 1.06, 1.15, 1.25, 1.38, 1.50):
            mw = max(1, int(round(tw_orig * scale)))
            mh = max(1, int(round(th_orig * scale)))
            if mw < 22 or mh < 18 or rw_s < mw or rh_s < mh:
                continue
            interp = cv2.INTER_AREA if scale <= 1.0 else cv2.INTER_CUBIC
            t_rs = cv2.resize(tpl, (mw, mh), interpolation=interp)
            res = cv2.matchTemplate(roi, t_rs, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(res)
            mx_f = float(mx)
            if mx_f > best_score and mx_f >= 0.66:
                lx, ly = int(loc[0]), int(loc[1])
                patch = roi[ly:min(rh_s, ly + mh), lx:min(rw_s, lx + mw)]
                if patch.size == 0:
                    continue
                pb, pg, pr = patch[:, :, 0].astype(np.int16), patch[:, :, 1].astype(np.int16), patch[:, :, 2].astype(np.int16)
                gold_r = float(((pr > 105) & (pg > 75) & (pb < 95) & ((pr - pb) > 30)).mean())
                dark_r = float(((pr < 55) & (pg < 60) & (pb < 60)).mean())
                if gold_r >= 0.07 and dark_r >= 0.05:
                    best_score = mx_f
                    best_box = (sx0 + lx, sy0 + ly, mw, mh)
                    best_scale = scale

        if best_box is not None and best_score >= 0.66:
            bx, by, bw, bh = best_box
            return {
                "box": (bx, by, bw, bh),
                "center": (bx + bw // 2, by + bh // 2),
                "score": round(best_score, 3),
                "scale": round(best_scale, 2),
            }
        return None
    except Exception:
        return None


def find_empty_game_click_spot_cv(img, viewport_rect=None, avoid_boxes=None):
    """
    Encuentra un espacio vacío (cielo / fondo liso) en la franja superior-media
    del juego para enfocar MapleStory en ciudad SIN hacer clic en NPCs, portales,
    baúl/storage, minimapa ni barra de buffs.
    Devuelve (cx, cy) en coordenadas de `img` o None.
    """
    if not CV_AVAILABLE:
        return None
    try:
        bgr = to_bgr(img)
        if bgr is None:
            return None
        hh, ww = bgr.shape[:2]

        gx = gy = gw = gh = 0
        if viewport_rect is not None and len(viewport_rect) == 4:
            gx, gy, gw, gh = [int(v) for v in viewport_rect]
        else:
            vp = detect_game_viewport_cv(bgr)
            if vp is not None and vp.get("rect"):
                gx, gy, gw, gh = [int(v) for v in vp["rect"]]
            else:
                tb = detect_maple_titlebar_cv(bgr)
                if tb is not None:
                    tx, ty, tw = [int(v) for v in tb]
                    gx, gy, gw, gh = tx, ty, tw, min(hh - ty, int(round(tw * 0.62)))
        if gw < 300 or gh < 200:
            return None

        gx0 = max(0, gx)
        gy0 = max(0, gy)
        gx1 = min(ww, gx + gw)
        gy1 = min(hh, gy + gh)
        gw, gh = gx1 - gx0, gy1 - gy0
        if gw < 300 or gh < 200:
            return None

        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 60, 150)

        norm_avoid = []
        for ab in (avoid_boxes or ()):
            if ab and len(ab) == 4:
                ax, ay, aw, ah = [int(v) for v in ab]
                if aw > 0 and ah > 0:
                    norm_avoid.append((ax - 16, ay - 16, ax + aw + 16, ay + ah + 16))

        def _overlaps_avoid(cx, cy):
            for ax0, ay0, ax1, ay1 in norm_avoid:
                if ax0 <= cx <= ax1 and ay0 <= cy <= ay1:
                    return True
            return False

        bands = (
            (gx0 + int(gw * 0.27), gx0 + int(gw * 0.68), gy0 + int(gh * 0.13), gy0 + int(gh * 0.34)),
            (gx0 + int(gw * 0.72), gx0 + int(gw * 0.92), gy0 + int(gh * 0.26), gy0 + int(gh * 0.42)),
        )
        half = 16
        step = 14
        for bx0, bx1, by0, by1 in bands:
            bx0, by0 = max(half, bx0), max(half, by0)
            bx1, by1 = min(ww - half, bx1), min(hh - half, by1)
            if (bx1 - bx0) < 4 or (by1 - by0) < 4:
                continue
            best_energy = None
            best_pt = None
            for cy in range(by0, by1 + 1, step):
                for cx in range(bx0, bx1 + 1, step):
                    if _overlaps_avoid(cx, cy):
                        continue
                    g_patch = gray[cy - half:cy + half, cx - half:cx + half]
                    e_patch = edges[cy - half:cy + half, cx - half:cx + half]
                    if g_patch.size == 0:
                        continue
                    edge_density = float((e_patch > 0).mean())
                    luma_std = float(g_patch.std()) / 255.0

                    # Penalizar zonas con texto blanco/amarillo/cian (placas de NPC, baúl, portales, UI)
                    ux0, ux1 = max(0, cx - 24), min(ww, cx + 24)
                    uy0, uy1 = max(0, cy - 12), min(hh, cy + 24)
                    u_patch = bgr[uy0:uy1, ux0:ux1]
                    if u_patch.size > 0:
                        ub, ug, ur = u_patch[:, :, 0], u_patch[:, :, 1], u_patch[:, :, 2]
                        ui_mask = (
                            ((ur > 210) & (ug > 210) & (ub > 210))
                            | ((ur > 215) & (ug > 190) & (ub < 90))
                            | ((ub > 190) & (ug > 200) & (ur < 110))
                        )
                        ui_pen = float(ui_mask.mean())
                    else:
                        ui_pen = 0.0

                    energy = edge_density * 2.5 + luma_std * 1.2 + ui_pen * 4.0
                    if best_energy is None or energy < best_energy:
                        best_energy = energy
                        best_pt = (int(cx), int(cy))
            if best_pt is not None:
                return best_pt
        return None
    except Exception:
        return None
