"""
MapleCast Live Board v1.0 (App Independiente)
Flujo exacto en vivo basado en la tabla web cambiante de inaribot.io/worker:
  1. Lee la tabla web en vivo (modo claro u oscuro).
  2. Hace clic directo en la fila del mapa en la web (para copiar su nombre exacto).
  3. Enfoca MapleStory -> W -> pega en SEARCH -> Enter -> doble clic en el mapa verde -> Enter.
  4. Abre CHANNEL CHANGE con la tecla | (scancode 0x29 en teclado ESP LAA), detecta el canal
     actual resaltado en cian, se desplaza con flechas (↑ ↓ ← →) hasta cada canal de la web,
     pulsa Enter y castea con Espacio.
  5. Cuando termina todos los canales del mapa, vuelve a la web y repite hasta el último mapa.

Inicio / Parada global: tecla 0 (fila superior o teclado numérico) o mover el mouse a una esquina.
"""

import os
import sys
import time
import re
import json
import queue
import socket
import base64
import io
import atexit
import ctypes
import contextlib
import hashlib
import difflib
import random
import threading
import asyncio
import zipfile
import platform
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from support_tools import (
    _normalize_keybind,
    _sanitize_support_config,
    build_support_bundle_zip,
    build_support_zip_bytes,
    send_support_bundle_to_discord,
    _parse_bridge_version,
    parse_interval_seconds,
    parse_hhmm,
    is_time_in_pause_window,
)
from bridge_parser import (
    sort_channels_nearest,
    _normalize_fsr_channels,
    LiveMapEntry,
    _clean_bridge_map_name,
    build_map_search_term,
    plan_ordered_route,
    _parse_worker_slot,
    _list_bridge_worker_names,
    _select_bridge_worker,
    parse_live_bridge_payload,
    extract_fsr_summary_from_payload,
    merge_live_rows_ordered,
)
from ui_theme_widgets import (
    UI_THEMES,
    LiveMapTableCanvas,
    OnboardingWizardDialog,
    _lerp_hex as _ui_lerp_hex,
)
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import pyautogui
import pydirectinput
import pyperclip
import mss
from PIL import Image
try:
    from PIL import ImageTk
except Exception:
    ImageTk = None

try:
    import vision_cv
    CV_VISION = bool(getattr(vision_cv, "CV_AVAILABLE", False))
except Exception:
    vision_cv = None
    CV_VISION = False

try:
    from metrics_tracker import SessionMetricsTracker, ERROR_KIND_LABELS
except Exception:
    SessionMetricsTracker = None
    ERROR_KIND_LABELS = {}

try:
    import license_manager
except Exception:
    license_manager = None

try:
    import ai_supervisor
    AI_SUPERVISOR_OK = True
except Exception:
    ai_supervisor = None
    AI_SUPERVISOR_OK = False

try:
    import voice_agent
    VOICE_AGENT_OK = True
except Exception:
    voice_agent = None
    VOICE_AGENT_OK = False

try:
    import firebase_telemetry
    FIREBASE_TELEMETRY_OK = True
except Exception:
    firebase_telemetry = None
    FIREBASE_TELEMETRY_OK = False

try:
    from map_memory import MapRouteMemory, map_base_key, strip_burning
except Exception:
    MapRouteMemory = None

    def map_base_key(label):
        return re.sub(r'[^a-z0-9]', '', re.sub(r'^\s*burning\s+', '', str(label or ""), flags=re.IGNORECASE).lower())

    def strip_burning(label):
        return re.sub(r'^\s*burning\s+', '', str(label or ""), flags=re.IGNORECASE).strip()

try:
    from discord_bridge import (
        send_discord_webhook,
        send_discord_channel_message,
        DiscordRemoteBot,
        is_valid_discord_webhook,
        build_discord_embed,
    )
except Exception:
    send_discord_webhook = None
    send_discord_channel_message = None
    DiscordRemoteBot = None
    is_valid_discord_webhook = lambda _u: False
    build_discord_embed = None

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.03
pydirectinput.PAUSE = 0.03


def _enable_windows_dpi_awareness():
    """Activa Per-Monitor DPI awareness en Windows (125%/150%+) antes de crear tk.Tk()."""
    if not hasattr(ctypes, "windll"):
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


if getattr(sys, "frozen", False):
    DATA_DIR = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE_DIR = getattr(sys, "_MEIPASS", DATA_DIR)
else:
    DATA_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = DATA_DIR
APP_DIR = DATA_DIR


def _resolve_bundle_path(*parts):
    ext_p = os.path.join(DATA_DIR, *parts)
    if os.path.exists(ext_p):
        return ext_p
    return os.path.join(BUNDLE_DIR, *parts)


LIVE_CONFIG_PATH = os.path.join(DATA_DIR, "live_board_config.json")
LEGACY_CONFIG_PATH = os.path.join(DATA_DIR, "sync_config.json")
LOG_PATH = os.path.join(DATA_DIR, "live_board.log")
USERSCRIPT_PATH = _resolve_bundle_path("inaribot_sync.user.js")
DEBUG_CV_DIR = os.path.join(DATA_DIR, "debug_cv")
LEARNED_MAPS_PATH = os.path.join(DATA_DIR, "learned_maps.json")
ROUTE_MEMORY_PATH = os.path.join(DATA_DIR, "map_route_memory.json")
METRICS_HISTORY_PATH = os.path.join(DATA_DIR, "metrics_history.json")
MAP_CATALOG_PATH = _resolve_bundle_path("map_catalog.json")
APP_LOGO_PNG = _resolve_bundle_path("assets", "app_logo.png")
APP_ICON_PNG = _resolve_bundle_path("assets", "app_icon.png")
APP_LOGO_ICO = _resolve_bundle_path("assets", "app_logo.ico")
FSR_LOGO_PNG = _resolve_bundle_path("assets", "fsr_logo.png")
SKULL_ICON_PNG = _resolve_bundle_path("assets", "skull_icon.png")


LIVE_BRIDGE_PORT = 8766
LIVE_REFRESH_INTERVAL_SEC = 15.0
# Datos de la web con más de 2 min sin actualizarse ya no se consideran "en vivo"
BRIDGE_STALE_SEC = 120.0
BRIDGE_CMD_TTL_SEC = 180.0
APP_NAME = "Soni3Laws"
APP_VERSION = "1.2.32"
ONNX_DATASET_MAX_IMAGES = 250
ONNX_MINIMAP_MAX_PER_MAP = 12
REQUIRED_USERSCRIPT_MIN_VER = (5, 6)
PRIORITY_WATCH_ROUNDS = 2
MAX_CONSECUTIVE_ABORTED_ROUNDS = 3
GAME_RETURN_MAX_WAIT_SEC = 1800.0
RETRY_PASS_MIN_REMAINING_SEC = 120.0

def parse_familiar_gauge_from_text(text):
    """Extrae el valor numérico (0..2000) del tooltip de Familiar Gauge de MapleStory (evita falsos 0/1)."""
    if not text:
        return None
    cleaned = re.sub(r'(?<=\d)[,\.](?=\d{3}\b)', '', str(text))
    # Quitar textos que contienen dígitos pero NO son el medidor ("Master Level: 1", "Lv. 1", "up to 3")
    cleaned = re.sub(r'(?:master\s+)?(?:level|lvl|lv)\s*[:.,]?\s*\d+', ' ', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\bup\s+to\s+\d+\b', ' ', cleaned, flags=re.IGNORECASE)

    # Prioridad 1: formato explícito "X / 2000"
    m_slash = re.search(r'\b(\d{1,4})\s*/\s*2000\b', cleaned)
    if m_slash:
        val = int(m_slash.group(1))
        if 0 <= val <= 2000:
            return val

    # Prioridad 2: número tras palabra clave del medidor (acepta 0..2000)
    m_kw = re.search(
        r'(?:gauge|fuel|energy|remaining|restante|carga|vitality|points|pts)\D{0,18}?(\d{1,4})\b(?!\s*(?:%|min|mins|sec|secs|hr|hrs|h|m|s)\b)',
        cleaned,
        flags=re.IGNORECASE,
    )
    if m_kw:
        val = int(m_kw.group(1))
        if 0 <= val <= 2000:
            return val

    # Prioridad 3 (estricta): entero aislado sin palabra clave SOLO si tiene 3-4 dígitos (100..2000)
    # para jamás confundir ruido OCR ('0', '1', '3') con un gauge vacío y disparar F7 por error.
    cands = []
    for m in re.finditer(r'(?<![\w.])(\d{3,4})(?![\w%])', cleaned):
        tail = cleaned[m.end():m.end() + 6]
        if re.match(r'\s*(?:%|min|mins|sec|secs|hr|hrs|h|m|s)\b', tail, flags=re.IGNORECASE):
            continue
        val = int(m.group(1))
        if 100 <= val <= 2000:
            cands.append(val)
    return cands[0] if cands else None


class _WIN32_RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]

KNOWN_MAPLE_MAPS = {
    "Geardock": [
        "B2 Zone 1",
        "B2 Zone 2",
        "B3 Zone 1",
        "B3 Zone 2",
        "B4",
        "Gob's Workshop 1",
        "Gob's Workshop 2",
        "Gob's Workshop 3",
        "Gob's Workshop 6",
        "Gob's Workshop 7",
        "Robot Depot 2",
        "Robot Depot 3",
        "Robot Depot 5",
        "Robot Depot 6",
        "Robot Depot 7",
        "Robot Depot 8",
        "Slumbering Kronos",
    ],
    "Tallahart": [
        "Fate-Fields of Eternity 1",
        "Fate-Fields of Eternity 2",
        "Fate-Fields of Judgment 1",
        "Fate-Fields of Judgment 2",
        "Fate-Fields of Judgment 3",
        "Fate-Fields of Providence 1",
        "Fate-Fields of Providence 2",
        "Fate-Fields of Providence 3",
        "Night Road 1",
        "Night Road 2",
        "Night Road 3",
        "Silent Ashlands 1",
        "Silent Ashlands 2",
        "Silent Ashlands 3",
    ],
    "Carcion": [
        "Among Tainted Trees 1",
        "Among Tainted Trees 2",
        "Among Tainted Trees 3",
        "Breathtaking Cave 2",
        "Breathtaking Cave 3",
        "Breathtaking Cave 4",
        "Calm Beach 1",
        "Calm Beach 2",
        "Calm Beach 3",
        "Enfolding Forest 1",
        "Enfolding Forest 2",
        "Sunken Ruins 2",
    ],
    "Arteria": [
        "Bottom Deck Passage 1",
        "Bottom Deck Passage 2",
        "Bottom Deck Passage 3",
        "Bottom Deck Passage 4",
        "Bottom Deck Passage 5",
        "Bottom Deck Passage 6",
        "Top Deck Passage 1",
        "Top Deck Passage 2",
        "Top Deck Passage 3",
        "Top Deck Passage 4",
        "Top Deck Passage 5",
        "Top Deck Passage 6",
    ],
    "Shangri-La": [
        "Drowsy Autumn 1",
        "Drowsy Autumn 2",
        "Drowsy Autumn 3",
        "Drowsy Autumn 4",
        "Blooming Spring 1",
        "Blooming Spring 2",
        "Blooming Spring 3",
        "Blooming Spring 4",
        "Harsh Winter 1",
        "Harsh Winter 2",
        "Harsh Winter 3",
        "Harsh Winter 4",
    ],
    "Odium": [
        "Captured Alley 1",
        "Captured Alley 2",
        "Road to the Castle's Gate 2",
    ],
    "Cernium": [
        "Royal Library Section 1",
        "Royal Library Section 2",
        "Royal Library Section 3",
        "Royal Library Section 4",
        "Royal Library Section 5",
        "Royal Library Section 6",
        "Western City Ramparts 1",
        "Western City Ramparts 2",
        "Western City Ramparts 3",
        "Eastern City Ramparts 1",
        "Eastern City Ramparts 2",
        "Eastern City Ramparts 3",
    ],
    "Burnium": [
        "Royal Library Section 1",
        "Royal Library Section 2",
        "Royal Library Section 3",
        "Royal Library Section 4",
        "Royal Library Section 5",
        "Royal Library Section 6",
        "Western City Ramparts 1",
        "Western City Ramparts 2",
        "Western City Ramparts 3",
        "Eastern City Ramparts 1",
        "Eastern City Ramparts 2",
        "Eastern City Ramparts 3",
    ],
    "Limina": [
        "End of the World 1-4",
        "End of the World 1-5",
        "End of the World 1-6",
        "End of the World 1-7",
        "End of the World 2-5",
        "End of the World 2-6",
        "End of the World 2-7",
        "End of the World 2-8",
        "The Final Edge of Light 6",
        "The Final Edge of Light 7",
    ],
    "Arcana": [
        "Train with No Destination 1",
        "Train with No Destination 2",
        "Train with No Destination 3",
        "Train with No Destination 4",
        "Northern Outskirts",
    ],
}

ALL_KNOWN_MAPS = []
for _rmaps in KNOWN_MAPLE_MAPS.values():
    for _m in _rmaps:
        if _m not in ALL_KNOWN_MAPS:
            ALL_KNOWN_MAPS.append(_m)

KNOWN_REGIONS = [
    "Geardock", "Tallahart", "Carcion", "Arteria", "Shangri-La",
    "Odium", "Cernium", "Burnium", "Hotel Arcus", "Limina",
    "Labyrinth", "Moonbridge", "Esfera", "Morass", "Arcana",
    "Lachelein", "Chu Chu", "Vanishing Journey",
]

UI_NOISE_PATTERNS = [
    "worker board", "inaribot.io", "sign out", "backup", "marcador", "todos los",
    "google", "fsr available", "since last complaint", "clear sos",
    "sos can be pressed", "sos 0/", "sos 1/", "sos 2/", "reroute", "rercute", "rerout",
    "abbrev", "14px", "wrap", "chain", "available)", "available",
    "last hour", "starts the range", "ends it.",
]


def _extract_map_number_suffix(name):
    m = re.search(r'(\d+(?:-\d+)?)\s*$', name.strip())
    return m.group(1) if m else ""


def _are_channel_anchors_valid(c1, c30):
    try:
        if not c1 or not c30 or len(c1) != 2 or len(c30) != 2:
            return False
        return (int(c30[0]) > int(c1[0]) + 150) and (int(c30[1]) > int(c1[1]) + 55)
    except (TypeError, ValueError):
        return False


def detect_death_revive_dialog(img, region=None):
    """
    Detecta el aviso azul-cian de muerte/revivir de MapleStory ("Click OK or use the
    Interact/Harvest key to revive."). Devuelve (ok_x, ok_y) o None.
    """
    if CV_VISION and vision_cv is not None:
        return vision_cv.detect_death_dialog_cv(img, region=region)
    try:
        rgb = img.convert("RGB")
        w, h = rgb.size
        px = rgb.load()
        rx0, ry0, rx1, ry1 = region if region else (0, 0, w, h)
        rx0, ry0 = max(0, int(rx0)), max(0, int(ry0))
        rx1, ry1 = min(w, int(rx1)), min(h, int(ry1))

        # 1. Buscar botón verde-oliva 'OK' (puenteando hasta 24px por el texto blanco 'OK')
        olive_rows = {}
        for y in range(ry0, ry1, 2):
            xs = []
            for x in range(rx0, rx1, 2):
                r, g, b = px[x, y][:3]
                if g > 125 and r > 110 and b < 55 and (g - b) > 85 and abs(r - g) < 42:
                    xs.append(x)
            if len(xs) >= 10:
                runs = []
                for x in xs:
                    if not runs or x > runs[-1][-1] + 24:
                        runs.append([x])
                    else:
                        runs[-1].append(x)
                for run in runs:
                    rw = run[-1] - run[0]
                    if 34 <= rw <= 95:
                        olive_rows.setdefault(y, []).append((run[0], run[-1]))

        blobs = []
        for y in sorted(olive_rows.keys()):
            for x0, x1 in olive_rows[y]:
                placed = False
                for b in blobs:
                    if y <= b[3] + 12 and not (x1 < b[0] - 8 or x0 > b[2] + 8):
                        b[0] = min(b[0], x0)
                        b[2] = max(b[2], x1)
                        b[3] = y
                        placed = True
                        break
                if not placed:
                    blobs.append([x0, y, x1, y])

        def is_cyan(x, y):
            if not (0 <= x < w and 0 <= y < h):
                return False
            r, g, b = px[x, y][:3]
            return (b > 130 and g > 105 and r < 80 and (b - r) > 65)

        def is_dark_teal(x, y):
            if not (0 <= x < w and 0 <= y < h):
                return False
            r, g, b = px[x, y][:3]
            return (b > 85 and g > 60 and r < 70 and (b - r) > 35 and b < 175)

        for bx0, by0, bx1, by1 in blobs:
            bw = bx1 - bx0
            bh = by1 - by0
            if not (36 <= bw <= 90 and 10 <= bh <= 34):
                continue
            cx = (bx0 + bx1) // 2
            cy = (by0 + by1) // 2

            # Guardia 1: ambos flancos del botón OK son cian (distingue de Confirm/Cancel)
            left_cyan = sum(1 for dx in range(16, 70, 6) if is_cyan(bx0 - dx, cy))
            right_cyan = sum(1 for dx in range(16, 70, 6) if is_cyan(bx1 + dx, cy))
            if left_cyan < 5 or right_cyan < 5:
                continue

            # Guardia 2: cuerpo grande azul/cian arriba (dy=80..104 px)
            top_cyan = 0
            top_tot = 0
            for dy in (80, 92, 104):
                for dx in range(-95, 96, 16):
                    top_tot += 1
                    if is_cyan(cx + dx, cy - dy):
                        top_cyan += 1
            if top_cyan / max(1, top_tot) < 0.35:
                continue

            # Guardia 3: banda interior azul oscura (penalty box) a dy=36..56 px
            band_hits = 0
            band_tot = 0
            for dy in (36, 46, 56):
                for dx in range(-100, 101, 16):
                    band_tot += 1
                    if is_dark_teal(cx + dx, cy - dy):
                        band_hits += 1
            if band_hits / max(1, band_tot) < 0.35:
                continue

            return (cx, cy)
        return None
    except Exception:
        return None


def detect_already_in_area_dialog(img):
    """Detecta el popup 'The area you are currently in.' con UN solo botón oliva centrado [Confirm]."""
    if CV_VISION and vision_cv is not None:
        return vision_cv.detect_already_in_area_cv(img)
    return None


def detect_teleport_confirm_dialog(img):
    """
    Detecta la ventana cian 'Will you teleport to this map?' con botones [Confirm]/[Cancel].
    Anclado en [Confirm] oliva + [Cancel] gris + franja blanca (inmune a fondos/océanos cian).
    Devuelve (confirm_x, confirm_y) del botón [Confirm], o None si no está visible.
    """
    if CV_VISION and vision_cv is not None:
        return vision_cv.detect_teleport_confirm_cv(img)
    try:
        rgb = img.convert("RGB")
        w, h = rgb.size
        if w < 150 or h < 120:
            return None
        px = rgb.load()

        # Paso 1: localizar franjas horizontales del botón oliva [Confirm]
        olive_rows = {}
        for y in range(60, h - 10, 2):
            xs = []
            for x in range(30, w - 70, 3):
                r, g, b = px[x, y][:3]
                if r > 110 and g > 125 and b < 75 and (g - b) > 65 and abs(g - r) < 38:
                    xs.append(x)
            if len(xs) < 6:
                continue
            spans = []
            c0, c1 = xs[0], xs[0]
            for x in xs[1:]:
                if x <= c1 + 22:
                    c1 = x
                else:
                    spans.append((c0, c1))
                    c0, c1 = x, x
            spans.append((c0, c1))
            for x0, x1 in spans:
                if 32 <= (x1 - x0) <= 85:
                    olive_rows.setdefault(y, []).append((x0, x1))

        if not olive_rows:
            return None

        # Agrupar verticalmente (permite hueco <= 12px por el texto blanco 'Confirm')
        groups = []
        for y in sorted(olive_rows.keys()):
            for x0, x1 in olive_rows[y]:
                placed = False
                for grp in groups:
                    if y <= grp["y1"] + 12 and abs(x0 - grp["x0"]) <= 14 and abs(x1 - grp["x1"]) <= 14:
                        grp["y1"] = y
                        grp["x0"] = min(grp["x0"], x0)
                        grp["x1"] = max(grp["x1"], x1)
                        grp["cnt"] += 1
                        placed = True
                        break
                if not placed:
                    groups.append({"y0": y, "y1": y, "x0": x0, "x1": x1, "cnt": 1})

        for grp in groups:
            bw = grp["x1"] - grp["x0"]
            bh = grp["y1"] - grp["y0"] + 2
            if not (32 <= bw <= 85 and 10 <= bh <= 34 and grp["cnt"] >= 3):
                continue
            cx = (grp["x0"] + grp["x1"]) // 2
            cy = (grp["y0"] + grp["y1"]) // 2

            # Guardia 1: franja blanca inmediatamente a la izquierda de [Confirm]
            w_hit, w_tot = 0, 0
            for yy in range(max(0, grp["y0"] - 4), min(h, grp["y1"] + 2), 2):
                for xx in range(max(0, grp["x0"] - 38), max(1, grp["x0"] - 5), 4):
                    r, g, b = px[xx, yy][:3]
                    w_tot += 1
                    if r > 205 and g > 205 and b > 200:
                        w_hit += 1
            if w_tot == 0 or (w_hit / w_tot) < 0.55:
                continue

            # Guardia 2: botón gris neutro [Cancel] directamente a la derecha de [Confirm]
            g_hit, g_tot = 0, 0
            for yy in range(grp["y0"], min(h, grp["y1"] + 1), 2):
                for xx in range(min(w - 1, grp["x1"] + 8), min(w, grp["x1"] + 60), 3):
                    r, g, b = px[xx, yy][:3]
                    g_tot += 1
                    if 115 <= r <= 195 and abs(r - g) < 16 and abs(g - b) < 16:
                        g_hit += 1
            if g_tot == 0 or (g_hit / g_tot) < 0.30:
                continue

            # Guardia 3: cabecera cian sólida arriba (funciona incluso sobre mapas azules/cian)
            c_hit, c_tot = 0, 0
            for yy in range(max(0, grp["y0"] - 54), max(1, grp["y0"] - 14), 4):
                for xx in range(max(0, grp["x0"] - 35), min(w, grp["x1"] + 85), 5):
                    r, g, b = px[xx, yy][:3]
                    c_tot += 1
                    if b > 150 and g > 125 and r < 95:
                        c_hit += 1
            if c_tot == 0 or (c_hit / c_tot) < 0.45:
                continue

            return (cx, cy)
        return None
    except Exception:
        return None


def detect_go_now_button(img):
    """
    Detecta el panel flotante de navegación de MapleStory ([Stop Route] | [Go Now])
    y devuelve (go_x, go_y) del botón verde [Go Now], o None si no está visible.
    """
    if CV_VISION and vision_cv is not None:
        return vision_cv.detect_go_now_cv(img)
    try:
        rgb = img.convert("RGB")
        w, h = rgb.size
        if w < 120 or h < 70:
            return None
        px = rgb.load()

        lime_rows = {}
        for y in range(44, h - 4, 2):
            xs = []
            for x in range(44, w - 6, 2):
                r, g, b = px[x, y][:3]
                if r > 115 and g > 135 and b < 60 and (g - b) > 95 and (g - r) >= -5:
                    xs.append(x)
            if len(xs) < 10:
                continue
            spans = []
            c0, c1 = xs[0], xs[0]
            for x in xs[1:]:
                if x <= c1 + 28:
                    c1 = x
                else:
                    spans.append((c0, c1))
                    c0, c1 = x, x
            spans.append((c0, c1))
            for x0, x1 in spans:
                sw = x1 - x0
                if 36 <= sw <= 85:
                    lime_rows.setdefault(y, []).append((x0, x1))

        if not lime_rows:
            return None

        groups = []
        for y in sorted(lime_rows.keys()):
            for x0, x1 in lime_rows[y]:
                placed = False
                for grp in groups:
                    if y <= grp["y1"] + 8 and abs(x0 - grp["x0"]) <= 14 and abs(x1 - grp["x1"]) <= 14:
                        grp["y1"] = y
                        grp["x0"] = min(grp["x0"], x0)
                        grp["x1"] = max(grp["x1"], x1)
                        grp["cnt"] += 1
                        placed = True
                        break
                if not placed:
                    groups.append({"y0": y, "y1": y, "x0": x0, "x1": x1, "cnt": 1})

        for grp in groups:
            bw = grp["x1"] - grp["x0"]
            bh = grp["y1"] - grp["y0"] + 2
            if not (36 <= bw <= 85 and 8 <= bh <= 28 and grp["cnt"] >= 3):
                continue
            cx = (grp["x0"] + grp["x1"]) // 2
            cy = (grp["y0"] + grp["y1"]) // 2

            # Guardia 1: bordes superior e inferior del botón [Go Now] sólidamente verde oliva
            edge_hits, edge_tot = 0, 0
            for yy in (grp["y0"], grp["y1"]):
                for xx in range(grp["x0"] + 4, max(grp["x0"] + 5, grp["x1"] - 4), 3):
                    r, g, b = px[xx, yy][:3]
                    edge_tot += 1
                    if r > 110 and g > 130 and b < 65 and (g - b) > 90:
                        edge_hits += 1
            if edge_tot == 0 or (edge_hits / edge_tot) < 0.55:
                continue

            # Guardia 2: cuerpo oscuro pizarra arriba de [Stop Route] y [Go Now]
            bx0 = max(0, grp["x0"] - 70)
            bx1 = min(w, grp["x1"] + 6)
            by0 = max(0, grp["y0"] - 24)
            by1 = max(1, grp["y0"] - 6)
            if bx1 - bx0 < 75 or by1 - by0 < 10:
                continue
            dark_hits, dark_tot = 0, 0
            for yy in range(by0, by1, 3):
                for xx in range(bx0, bx1, 5):
                    r, g, b = px[xx, yy][:3]
                    dark_tot += 1
                    if 18 <= r <= 68 and 24 <= g <= 78 and 28 <= b <= 88 and -5 <= (b - r) <= 28:
                        dark_hits += 1
            if dark_tot == 0 or (dark_hits / dark_tot) < 0.72:
                continue

            # Guardia 3: franja gris media "Related Quest" arriba del cuerpo oscuro
            ry0 = max(0, grp["y0"] - 44)
            ry1 = max(1, grp["y0"] - 30)
            if ry1 - ry0 < 8:
                continue
            mid_hits, mid_tot = 0, 0
            for yy in range(ry0, ry1, 3):
                for xx in range(bx0 + 6, max(bx0 + 7, bx1 - 6), 5):
                    r, g, b = px[xx, yy][:3]
                    mid_tot += 1
                    if 55 <= r <= 145 and 62 <= g <= 155 and 68 <= b <= 165 and abs(r - b) <= 30:
                        mid_hits += 1
            if mid_tot == 0 or (mid_hits / mid_tot) < 0.50:
                continue

            # Guardia 4: botón neutro oscuro [Stop Route] a la izquierda (distingue de Confirm/Cancel)
            sx0 = max(0, grp["x0"] - 60)
            sx1 = max(1, grp["x0"] - 8)
            slate_l, tot_l = 0, 0
            for yy in range(grp["y0"] + 1, min(h, grp["y1"]), 3):
                for xx in range(sx0, sx1, 4):
                    r, g, b = px[xx, yy][:3]
                    tot_l += 1
                    if r < 185 and g < 190 and b < 195 and abs(r - b) <= 30 and not (b > 140 and g > 120 and r < 95):
                        slate_l += 1
            if tot_l == 0 or (slate_l / tot_l) < 0.60:
                continue

            return (cx, cy)
        return None
    except Exception:
        return None


def find_game_window_rect(exclude_hwnd=None, board_left=None):
    """Localiza automáticamente la ventana del juego (MapleStory o Chrome Remote Desktop) vía Win32."""
    try:
        if not hasattr(ctypes, "windll"):
            return None
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        skip_words = ("program manager", "maplecast", "antigravity", "worker board", "inaribot")
        native_hits = []
        rdp_hits = []
        browser_hits = []

        def _cb(hwnd, _lparam):
            if exclude_hwnd and int(hwnd) == int(exclude_hwnd):
                return True
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            low = title.lower()
            if any(sw in low for sw in skip_words):
                return True
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            rw, rh = rect.right - rect.left, rect.bottom - rect.top
            if rw < 450 or rh < 350:
                return True
            item = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
            if "maplestory" in low:
                native_hits.append(item)
            elif "remote desktop" in low:
                rdp_hits.append(item)
            elif any(bk in low for bk in ("chrome", "edge", "brave")):
                browser_hits.append(item)
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        picked = None
        if native_hits:
            picked = native_hits[0]
        elif rdp_hits:
            picked = rdp_hits[0]
        elif browser_hits:
            picked = min(browser_hits, key=lambda r: r[0])
        if not picked:
            return None

        sw, sh = pyautogui.size()
        left = max(0, picked[0])
        top = max(0, picked[1])
        right = min(int(sw), picked[2])
        bottom = min(int(sh), picked[3])
        if board_left is not None and int(board_left) > left + 350:
            right = min(right, int(board_left))
        width, height = right - left, bottom - top
        if width < 350 or height < 300:
            return None
        return (left, top, width, height)
    except Exception:
        return None


def auto_detect_world_map_search(img, region=None):
    """
    Auto-localiza el panel SEARCH del World Map sin calibración previa.
    Devuelve {"search": (sx, sy), "result": (rx, ry), "panel_left": x0, "card": (x0, y0, x1, y1)}
    o None si el World Map no está abierto.
    """
    if CV_VISION and vision_cv is not None:
        return vision_cv.detect_world_map_search_cv(img, region=region)
    try:
        rgb = img.convert("RGB")
        w, h = rgb.size
        if w < 120 or h < 140:
            return None
        px = rgb.load()
        rx0, ry0, rx1, ry1 = region if region else (0, 0, w, h)
        rx0, ry0 = max(0, int(rx0)), max(0, int(ry0))
        rx1, ry1 = min(w, int(rx1)), min(h, int(ry1))

        white_rows = {}
        for y in range(ry0 + 18, max(ry0 + 19, ry1 - 95), 3):
            xs = []
            for x in range(rx0, rx1, 2):
                r, g, b = px[x, y][:3]
                if r > 215 and g > 215 and b > 215:
                    xs.append(x)
            if len(xs) < 40:
                continue
            spans = []
            c0, c1 = xs[0], xs[0]
            for x in xs[1:]:
                if x <= c1 + 8:
                    c1 = x
                else:
                    spans.append((c0, c1))
                    c0, c1 = x, x
            spans.append((c0, c1))
            for x0, x1 in spans:
                sw = x1 - x0
                if 92 <= sw <= 145:
                    white_rows.setdefault(y, []).append((x0, x1))

        if not white_rows:
            return None

        groups = []
        for y in sorted(white_rows.keys()):
            for x0, x1 in white_rows[y]:
                placed = False
                for grp in groups:
                    if y <= grp["y1"] + 30 and abs(x0 - grp["x0"]) <= 14 and abs(x1 - grp["x1"]) <= 14:
                        grp["y1"] = y
                        grp["x0"] = min(grp["x0"], x0)
                        grp["x1"] = max(grp["x1"], x1)
                        grp["cnt"] += 1
                        placed = True
                        break
                if not placed:
                    groups.append({"y0": y, "y1": y, "x0": x0, "x1": x1, "cnt": 1})

        def _is_dark_slate(r, g, b):
            return (r < 110 and g < 120 and b < 130 and abs(r - b) < 35)

        for grp in groups:
            bw = grp["x1"] - grp["x0"]
            bh = grp["y1"] - grp["y0"]
            if not (92 <= bw <= 145 and 16 <= bh <= 90 and grp["cnt"] >= 5):
                continue

            card_top = grp["y0"]
            mid_x = (grp["x0"] + grp["x1"]) // 2
            while card_top > ry0 + 10:
                xs_check = range(grp["x0"] + 6, grp["x1"] - 6, 6)
                w_cnt = sum(1 for xx in xs_check if min(px[xx, card_top - 1][:3]) > 210)
                if w_cnt / max(1, len(xs_check)) >= 0.65:
                    card_top -= 1
                else:
                    break

            # Guardia 1: cabecera oscura pizarra arriba + título amarillo-verde "SEARCH"
            hdr_d, hdr_t = 0, 0
            yellow_title = 0
            for yy in range(max(0, card_top - 18), max(1, card_top - 4), 2):
                for xx in range(grp["x0"] + 2, min(w, grp["x1"] - 2), 4):
                    r, g, b = px[xx, yy][:3]
                    hdr_t += 1
                    if _is_dark_slate(r, g, b):
                        hdr_d += 1
                    if xx < mid_x and r > 125 and g > 130 and b < 95 and (g - b) > 55:
                        yellow_title += 1
            if hdr_t == 0 or (hdr_d / hdr_t) < 0.50 or yellow_title < 3:
                continue

            # Guardia 2: panel oscuro de resultados debajo (card_top + 96 .. card_top + 132)
            by0 = min(h - 1, card_top + 96)
            by1 = min(h, card_top + 132)
            if by1 - by0 < 20:
                continue
            bot_d, bot_t = 0, 0
            for yy in range(by0, by1, 4):
                for xx in range(grp["x0"] + 8, min(w, grp["x1"] - 8), 6):
                    r, g, b = px[xx, yy][:3]
                    bot_t += 1
                    if _is_dark_slate(r, g, b):
                        bot_d += 1
            if bot_t == 0 or (bot_d / bot_t) < 0.65:
                continue

            # Guardia 3: botón gris medio 'All' en card_top + 28 .. card_top + 42
            ay0 = min(h - 1, card_top + 28)
            ay1 = min(h, card_top + 42)
            gray_m, gray_t = 0, 0
            for yy in range(ay0, ay1, 2):
                for xx in range(grp["x0"] + 12, max(grp["x0"] + 13, grp["x1"] - 12), 5):
                    r, g, b = px[xx, yy][:3]
                    gray_t += 1
                    if 130 <= r <= 205 and 135 <= g <= 210 and 140 <= b <= 215 and abs(r - b) < 25:
                        gray_m += 1
            if gray_t == 0 or (gray_m / gray_t) < 0.40:
                continue

            sx = (grp["x0"] + grp["x1"]) // 2
            sy = card_top + 16
            rx = sx
            ry = card_top + 86
            return {
                "search": (sx, sy),
                "result": (rx, ry),
                "panel_left": grp["x0"],
                "card": (grp["x0"], card_top, grp["x1"], card_top + 69),
            }
        return None
    except Exception:
        return None


def auto_detect_channel_dialog(img, region=None):
    """
    Auto-detecta la ventana CHANNEL CHANGE (cuadrícula 5x7, CH.1..CH.31) y el canal
    actual resaltado en cian sin depender de calibración manual previa.
    Devuelve dict con ch, row, col, ch1, ch30, panel; o None si no está abierta.
    """
    if CV_VISION and vision_cv is not None:
        return vision_cv.detect_channel_dialog_cv(img, region=region)
    try:
        rgb = img.convert("RGB")
        w, h = rgb.size
        px = rgb.load()
        rx0, ry0, rx1, ry1 = region if region else (0, 0, w, h)
        rx0, ry0 = max(0, int(rx0)), max(0, int(ry0))
        rx1, ry1 = min(w, int(rx1)), min(h, int(ry1))

        # 1. Escaneo rápido (paso 2) buscando barras horizontales cian del botón activo
        cyan_rows = {}
        for y in range(ry0, ry1, 2):
            xs = []
            for x in range(rx0, rx1, 2):
                r, g, b = px[x, y][:3]
                if b > 165 and g > 135 and r < 110:
                    xs.append(x)
            if len(xs) >= 12:
                runs = []
                for x in xs:
                    if not runs or x > runs[-1][-1] + 6:
                        runs.append([x])
                    else:
                        runs[-1].append(x)
                for run in runs:
                    rw = run[-1] - run[0]
                    if 28 <= rw <= 130:
                        cyan_rows.setdefault(y, []).append((run[0], run[-1]))

        # Agrupar segmentos en bloques 2D candidatos
        blobs = []
        for y in sorted(cyan_rows.keys()):
            for x0, x1 in cyan_rows[y]:
                placed = False
                for b in blobs:
                    if y <= b[3] + 4 and not (x1 < b[0] - 6 or x0 > b[2] + 6):
                        b[0] = min(b[0], x0)
                        b[2] = max(b[2], x1)
                        b[3] = y
                        placed = True
                        break
                if not placed:
                    blobs.append([x0, y, x1, y])

        def is_panel_px(x, y):
            r, g, b = px[x, y][:3]
            if b > 155 and g > 125 and r < 115:
                return True
            if min(r, g, b) > 180 and (max(r, g, b) - min(r, g, b)) < 35:
                return True
            return False

        for bx0, by0, bx1, by1 in blobs:
            bw = bx1 - bx0
            bh = by1 - by0
            if not (35 <= bw <= 130 and 8 <= bh <= 42 and 1.6 <= (bw / max(1, bh)) <= 6.5):
                continue

            cx_mid = (bx0 + bx1) // 2
            cy_mid = (by0 + by1) // 2

            # 2. Expandir izquierda/derecha para ubicar el panel gris claro de CHANNEL CHANGE
            ya, yb = max(ry0, cy_mid - 30), min(ry1, cy_mid + 30)
            y_samples = list(range(ya, yb, 2))
            if not y_samples:
                continue

            def col_panel_ratio(x):
                hits = sum(1 for y in y_samples if is_panel_px(x, y))
                return hits / len(y_samples)

            pl = cx_mid
            while pl > rx0 and col_panel_ratio(pl) >= 0.45:
                pl -= 2
            pl += 2
            pr = cx_mid
            while pr < rx1 - 1 and col_panel_ratio(pr) >= 0.45:
                pr += 2
            pr -= 2
            pw = pr - pl
            if not (bw * 4.0 <= pw <= bw * 6.8):
                continue

            # 3. Expandir arriba/abajo para delimitar el panel completo
            x_samples = list(range(pl + 6, pr - 6, 4))
            if not x_samples:
                continue

            def row_panel_ratio(y):
                hits = sum(1 for x in x_samples if is_panel_px(x, y))
                return hits / len(x_samples)

            pt = cy_mid
            while pt > ry0 and row_panel_ratio(pt) >= 0.55:
                pt -= 1
            pt += 1
            pb = cy_mid
            while pb < ry1 - 1 and row_panel_ratio(pb) >= 0.55:
                pb += 1
            pb -= 1
            ph = pb - pt
            if ph < bh * 5.0 or ph > bh * 14.0:
                continue

            col = int(min(4, max(0, (cx_mid - pl) * 5 // max(1, pw))))

            # 4. Detectar las 7 bandas blancas de botones (las últimas 7 excluyen el header 'Scania')
            btn_x_samples = list(range(pl + 8, pr - 8, 4))
            if not btn_x_samples:
                continue
            bands = []
            for y in range(pt, pb + 1):
                w_cnt = sum(1 for x in btn_x_samples if min(px[x, y][:3]) > 230)
                if (w_cnt / len(btn_x_samples)) >= 0.35:
                    if not bands or y > bands[-1][-1] + 1:
                        bands.append([y])
                    else:
                        bands[-1].append(y)
            btn_bands = [b for b in bands if len(b) >= 6]
            if len(btn_bands) >= 7:
                btn_bands = btn_bands[-7:]
            if len(btn_bands) == 7:
                row_centers = [(b[0] + b[-1]) / 2.0 for b in btn_bands]
                row = min(range(7), key=lambda r: abs(row_centers[r] - cy_mid))
                ch = 31 if row == 6 else (row * 5 + col + 1)
                ch1_xy = (int(pl + pw * 0.10), int(round(row_centers[0])))
                ch30_xy = (int(pl + pw * 0.90), int(round(row_centers[5])))
                return {
                    "ch": ch,
                    "row": row,
                    "col": col,
                    "ch1": ch1_xy,
                    "ch30": ch30_xy,
                    "panel": (pl, pt, pr, pb),
                }
        return None
    except Exception:
        return None


def _is_game_focus_too_close(focus, search):
    try:
        if not focus or not search or len(focus) != 2 or len(search) != 2:
            return False
        return (abs(int(focus[0]) - int(search[0])) < 60) and (abs(int(focus[1]) - int(search[1])) < 60)
    except (TypeError, ValueError):
        return False


def compute_effective_cycle_interval(interval_sec, round_duration_sec, target_floor_sec=465.0, long_round_threshold_sec=270.0, had_retry_pass=False):
    """Ajusta levemente el intervalo cuando una ronda se alarga para evitar deriva > 9 min (SLA Frenzy)."""
    base = float(interval_sec or 0.0)
    dur = float(round_duration_sec or 0.0)
    if base <= 480.0:
        return base
    if dur <= float(long_round_threshold_sec) and not had_retry_pass:
        return base
    floor_v = float(target_floor_sec)
    extra_dur = max(0.0, dur - float(long_round_threshold_sec))
    retry_trim = 15.0 if had_retry_pass else 0.0
    trim = min(base - floor_v, extra_dur * 0.45 + retry_trim)
    return max(floor_v, base - max(0.0, trim))


def compute_round_anchor_ts(round_start_time, entries, max_lookback_sec=600.0):
    """Ancla el inicio efectivo de la ronda al casteo previo más antiguo heredado (si se reanudó tras pausa)."""
    orig_start = float(round_start_time)
    anchor = orig_start
    min_allowed = orig_start - float(max_lookback_sec)
    for ent in (entries or ()):
        if getattr(ent, "status", "") != "Casteado":
            continue
        te = float(getattr(ent, "timer_end", 0.0) or 0.0)
        if te <= 0.0:
            continue
        cast_ts = te - 600.0
        if min_allowed <= cast_ts < anchor:
            anchor = cast_ts
    return anchor


def select_next_map_index(remaining_pending, now_ts=None, urgent_sec=150.0):
    """Urgentes Primero (EDF): prioriza mapas próximos a vencer (<= urgent_sec) o con alerta roja
    sobre mapas nuevos, para evitar que una ola de mapas nuevos haga morir los activos."""
    if not remaining_pending:
        return 0
    now = float(now_ts if now_ts is not None else time.time())
    best_idx = None
    best_te = None
    for idx, ent in enumerate(remaining_pending):
        te = float(getattr(ent, "timer_end", 0.0) or 0.0)
        is_red = bool(getattr(ent, "alert_red", False))
        rem = (te - now) if te > 0 else None
        is_urgent = (rem is not None and rem <= float(urgent_sec)) or (is_red and rem is not None)
        if is_urgent:
            if best_te is None or te < best_te:
                best_te = te
                best_idx = idx
    return best_idx if best_idx is not None else 0


def should_start_round_early(
    entries,
    rem_sec,
    avg_tp_sec=6.0,
    avg_ch_sec=5.6,
    safety_margin_sec=30.0,
    min_extra_new_sec=15.0,
    now_ts=None,
):
    """Decide en ciudad si hay mapas o canales nuevos suficientes para poner en riesgo
    los mapas activos antes de su vencimiento. Simula el tiempo real acumulado hasta
    cada mapa activo más el tiempo EXTRA de mapas/canales nuevos. Devuelve (bool, motivo)."""
    rem_s = float(rem_sec)
    if not entries or rem_s <= 10.0:
        return (False, "")
    now = float(now_ts if now_ts is not None else time.time())
    tp_s = max(2.0, float(avg_tp_sec or 6.0))
    ch_s = max(2.0, float(avg_ch_sec or 5.6))
    margin_s = max(0.0, float(safety_margin_sec))

    new_maps = 0
    new_chs = 0
    active_items = []
    for ent in entries:
        chs = list(getattr(ent, "channels", None) or ())
        if not chs:
            continue
        cast_chs = set(getattr(ent, "cast_channels", None) or ())
        status = str(getattr(ent, "status", "") or "")
        te = float(getattr(ent, "timer_end", 0.0) or 0.0)
        label = str(getattr(ent, "label", "") or getattr(ent, "key", "") or "")
        if te > 0 and cast_chs:
            existing_n = sum(1 for c in chs if c in cast_chs)
            missing_n = len(chs) - existing_n
            active_items.append((te - now, max(1, existing_n), label))
            if missing_n > 0:
                new_chs += missing_n
        else:
            if "error" in status.lower():
                continue
            new_maps += 1
            new_chs += len(chs)

    extra_new_sec = new_maps * tp_s + new_chs * ch_s
    if extra_new_sec < float(min_extra_new_sec) or not active_items:
        return (False, "")

    active_items.sort(key=lambda x: x[0])
    cum_active = 0.0
    for r_s, ex_chs, label in active_items:
        cum_active += tp_s + ex_chs * ch_s
        if (rem_s + extra_new_sec + cum_active + margin_s) >= r_s:
            parts = []
            if new_maps:
                parts.append(f"+{new_maps} mapa(s)")
            if new_chs:
                parts.append(f"+{new_chs} CH")
            reason = (
                f"{', '.join(parts)} (+{int(round(extra_new_sec))}s extra) · "
                f"riesgo en '{label}' (espera {int(round(rem_s))}s + extra {int(round(extra_new_sec))}s "
                f"+ acum. {int(round(cum_active))}s >= {int(round(r_s))}s)"
            )
            return (True, reason)
    return (False, "")


def build_layout_safe_search_text(search_term):
    compact = re.sub(r'\s+', '', str(search_term or ""))
    if not compact:
        return ""
    if re.fullmatch(r'[A-Za-z0-9]+', compact):
        return compact[-20:]
    cleaned = re.sub(r"'s(?=[A-Z0-9]|$)", " ", compact)
    chunks = re.findall(r'[A-Za-z0-9]+', cleaned)
    if not chunks:
        return ""
    best = chunks[0]
    for ch in chunks[1:]:
        if len(ch) >= len(best):
            best = ch
    return best[-20:]


def match_region_name(raw_text):
    clean = re.sub(r'[^A-Za-z0-9\-\s]', '', raw_text or '').strip()
    if not clean or len(clean) < 4:
        return None
    low = clean.lower()
    for reg in KNOWN_REGIONS:
        if low == reg.lower():
            return reg
    matches = difflib.get_close_matches(low, [r.lower() for r in KNOWN_REGIONS], n=1, cutoff=0.75)
    if matches:
        for reg in KNOWN_REGIONS:
            if reg.lower() == matches[0]:
                return reg
    return None


def clean_live_map_name(raw_name, current_region=""):
    """Limpia glitches de OCR preservando SIEMPRE mapas nuevos o desconocidos."""
    txt = (raw_name or "").strip()
    txt = re.sub(r'^[\s:\-\u2022\u25cf\u25cb\u2620\U0001f480\|,]+', '', txt)
    txt = re.sub(r'[\s:\-\u2022\u25cf\u25cb\u2620\U0001f480\|,]+$', '', txt)
    txt = re.sub(r'\s+', ' ', txt).strip()

    if current_region == "Geardock" and (not txt or txt.lower() in ("84", "b4", "b 4", "8 4")):
        return "B4"
    if not txt:
        return ""

    # Preservar el prefijo "Burning " (incluso si OCR lo leyó como "Burnig"/"Burnlng"/"Burnin"/"urning")
    burning_m = re.match(r'^(?:burning|burnig|burnlng|burnin|urning)\b\s*', txt, re.IGNORECASE)
    has_burning = bool(burning_m)
    if has_burning:
        txt = txt[burning_m.end():].strip()
        if not txt:
            return "Burning"

    ocr_fixes = [
        (r'^2\s+Zone\b', 'B2 Zone'),
        (r'^3\s+Zone\b', 'B3 Zone'),
        (r'^82\s+Zone\b', 'B2 Zone'),
        (r'^83\s+Zone\b', 'B3 Zone'),
        (r'\bFie1ds\b', 'Fields'),
        (r'\bFieIds\b', 'Fields'),
        (r'\bA1\s*ley\b', 'Alley'),
        (r'\bA1ley\b', 'Alley'),
        (r'\bAiley\b', 'Alley'),
        (r'\bZane\b', 'Zone'),
        (r'\bZono\b', 'Zone'),
        (r'\bTraes\b', 'Trees'),
        (r'\bT\s+rees\b', 'Trees'),
        (r'\bAnong\b', 'Among'),
        (r'\bCeve\b', 'Cave'),
        (r'\bRuine\b', 'Ruins'),
        (r'\bAuttmn\b', 'Autumn'),
        (r'\bGobi\s*3\s+Workshop\b', "Gob's Workshop"),
        (r'\bGobi\s*s\s+Workshop\b', "Gob's Workshop"),
        (r"\bGob\s*'\s*s\s+Workshop\b", "Gob's Workshop"),
        (r'\bGob\s+s\s+Workshop\b', "Gob's Workshop"),
        (r'\bGobls\b', "Gob's"),
        (r'\b84\b', 'B4'),
        (r'^ght\s+Road\b', 'Night Road'),
        (r'^owsy\s+Aut', 'Drowsy Aut'),
        (r'^oyal\s+Library\b', 'Royal Library'),
        (r'^Aptured\b', 'Captured'),
        (r'^Obot\s+Depot\b', 'Robot Depot'),
        (r'^lm\s+Beach\b', 'Calm Beach'),
        (r'^te-Fields\b', 'Fate-Fields'),
        (r'^-Fields\b', 'Fate-Fields'),
        (r'^op\s+Deck\b', 'Top Deck'),
        (r'^folding\s+Forest\b', 'Enfolding Forest'),
        (r'^(?:rsh|reh)\s+Winter\b', 'Harsh Winter'),
        (r'^rain\s+with\s+No\b', 'Train with No'),
        (r'\s+I$', ' 1'),
        (r'\s+l$', ' 1'),
        (r'\b(\d+)z\b', r'\1 2'),
    ]
    for pat, repl in ocr_fixes:
        txt = re.sub(pat, repl, txt, flags=re.IGNORECASE)
    txt = re.sub(r'\s+', ' ', txt).strip()

    low = txt.lower()
    if low in ("b4", "84"):
        return "B4"

    region_candidates = KNOWN_MAPLE_MAPS.get(current_region, []) if current_region else []
    target_num = _extract_map_number_suffix(txt)

    def _find_best(candidates):
        if not candidates:
            return None
        cand_map = {c.lower(): c for c in candidates}
        if low in cand_map:
            return cand_map[low]
        if target_num:
            same_num = [c for c in candidates if _extract_map_number_suffix(c) == target_num]
            if same_num:
                m = difflib.get_close_matches(low, [c.lower() for c in same_num], n=1, cutoff=0.60)
                if m:
                    return cand_map[m[0]]
                for c in same_num:
                    if low in c.lower() and len(low) >= 4:
                        return c
        m_all = difflib.get_close_matches(low, list(cand_map.keys()), n=1, cutoff=0.75)
        if m_all:
            best = cand_map[m_all[0]]
            best_num = _extract_map_number_suffix(best)
            if not target_num or not best_num or target_num == best_num:
                return best
        return None

    matched = _find_best(region_candidates) or _find_best(ALL_KNOWN_MAPS)
    result = matched if matched else txt
    if has_burning and result and not result.lower().startswith("burning "):
        return f"Burning {result}"
    return result


def compute_arrow_path(from_ch, to_ch):
    """
    Calcula la secuencia exacta de flechas ('up', 'down', 'left', 'right') para ir
    desde `from_ch` (1..31) hasta `to_ch` (1..31) en la cuadrícula 5 columnas x 7 filas.
    Respeta de forma segura CH. 31 (fila 6, columna 0 únicamente).
    """
    if from_ch is None or to_ch is None:
        return []
    f_ch = max(1, min(31, int(from_ch)))
    t_ch = max(1, min(31, int(to_ch)))
    if f_ch == t_ch:
        return []

    r1, c1 = (6, 0) if f_ch == 31 else ((f_ch - 1) // 5, (f_ch - 1) % 5)
    r2, c2 = (6, 0) if t_ch == 31 else ((t_ch - 1) // 5, (t_ch - 1) % 5)

    moves = []
    if t_ch == 31:
        # Ir primero a columna 0 y luego bajar a fila 6
        if c1 > 0:
            moves.extend(["left"] * c1)
        if r2 > r1:
            moves.extend(["down"] * (r2 - r1))
    elif f_ch == 31:
        # Subir primero fuera de la fila 6 y luego moverse a la derecha
        if r1 > r2:
            moves.extend(["up"] * (r1 - r2))
        if c2 > 0:
            moves.extend(["right"] * c2)
    else:
        if r2 > r1:
            moves.extend(["down"] * (r2 - r1))
        elif r1 > r2:
            moves.extend(["up"] * (r1 - r2))
        if c2 > c1:
            moves.extend(["right"] * (c2 - c1))
        elif c1 > c2:
            moves.extend(["left"] * (c1 - c2))

    return moves


def extract_live_rows_from_image(
    img,
    board_origin=(0, 0),
    target_worker="auto",
    already_found_worker=False,
    initial_region="",
    is_scrolled_page=False,
):
    """
    Lee filas en vivo del Worker Board v1.2 en MODO CLARO (Foto 1) u OSCURO.
    Devuelve dict con:
      - mode: "light" | "dark"
      - worker: nombre detectado o None
      - reached_next_worker: bool
      - last_region: str
      - rows: lista de {"key", "label", "region", "channels", "click_x", "click_y"}
    """
    empty_res = {
        "mode": "light",
        "worker": None,
        "reached_next_worker": False,
        "last_region": initial_region,
        "rows": [],
    }
    try:
        import winocr
        from winrt.windows.media.ocr import OcrEngine
        lang = OcrEngine.available_recognizer_languages[0].language_tag
        w, h = img.size
        ox, oy = int(board_origin[0]), int(board_origin[1])

        # Detectar automáticamente Modo Claro vs Modo Oscuro
        sample_lums = []
        sample_x = min(w - 1, max(1, int(w * 0.04)))
        for sy in range(int(h * 0.2), int(h * 0.85), max(1, h // 20)):
            r, g, b = img.getpixel((sample_x, sy))[:3]
            sample_lums.append(0.299 * r + 0.587 * g + 0.114 * b)
        sample_lums.sort()
        median_lum = sample_lums[len(sample_lums) // 2] if sample_lums else 0
        is_light_mode = median_lum >= 128

        # WinOCR en color original 2x
        scale = 2.0
        up = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        ocr_res = asyncio.run(winocr.to_coroutine(winocr.recognize_pil(up, lang)))

        words = []
        for line in ocr_res.lines:
            for word in line.words:
                rect = word.bounding_rect
                words.append((
                    rect.y / scale,
                    rect.x / scale,
                    rect.width / scale,
                    rect.height / scale,
                    word.text.strip(),
                ))
        words.sort(key=lambda t: t[0])

        grouped_rows = []
        for item in words:
            if not item[4]:
                continue
            if not grouped_rows or abs(item[0] - grouped_rows[-1][0][0]) > 11.0:
                grouped_rows.append([item])
            else:
                grouped_rows[-1].append(item)

        def _is_pill_token(tok_x, tok_y, tok_w, tok_h, row_bg):
            cx1 = max(0, int(tok_x - 4))
            cy1 = max(0, int(tok_y - 2))
            cx2 = min(w - 1, int(tok_x + tok_w + 4))
            cy2 = min(h - 1, int(tok_y + tok_h + 2))
            pts = [(cx1, cy1), (cx2, cy1), (cx1, cy2), (cx2, cy2)]
            diffs = []
            sats = []
            for px, py in pts:
                r, g, b = img.getpixel((px, py))[:3]
                diffs.append(abs(r - row_bg[0]) + abs(g - row_bg[1]) + abs(b - row_bg[2]))
                sats.append(max(r, g, b) - min(r, g, b))
            avg_diff = sum(diffs) / len(diffs)
            avg_sat = sum(sats) / len(sats)

            if not is_light_mode:
                return avg_diff >= 26.0

            # En Modo Claro (Foto 1), los badges de canal tienen fondo/borde pastel saturado
            # y los dígitos internos son de color (teal/rojo/azul/dorado), no gris/negro neutro.
            max_stroke_sat = 0
            x0, x1 = max(0, int(tok_x)), min(w, int(tok_x + tok_w + 1))
            y0, y1 = max(0, int(tok_y)), min(h, int(tok_y + tok_h + 1))
            for px in range(x0, x1, 1):
                for py in range(y0, y1, 2):
                    r, g, b = img.getpixel((px, py))[:3]
                    s = max(r, g, b) - min(r, g, b)
                    if s > max_stroke_sat:
                        max_stroke_sat = s
            return avg_sat >= 6.5 or (avg_diff >= 26.0 and max_stroke_sat >= 22)

        target_low = (target_worker or "auto").strip().lower()
        target_slot = _parse_worker_slot(target_worker)
        is_auto = (target_slot is None) and target_low in ("", "auto")

        detected_worker = None
        worker_idx = 0
        found_worker = bool(already_found_worker)
        reached_next_worker = False
        current_region = initial_region
        sticky_header_y = None
        prev_row_had_sos = True
        prev_row_y = -999.0
        rows_out = []

        for row in grouped_rows:
            row.sort(key=lambda t: t[1])
            y_avg = sum(t[0] for t in row) / len(row)
            row_text = " ".join(t[4] for t in row).strip()
            row_low = row_text.lower()

            if "worker board" in row_low or "sign out" in row_low:
                sticky_header_y = y_avg
                continue

            # Detectar encabezado de cuenta/worker (ej: "Inti 20 maps · 25 ch" o "SALUS 0 maps · 0 ch")
            wm = re.search(r'\b([A-Za-z][A-Za-z0-9_-]{1,18})\s+([0-9Oo]+)\s*maps?\b', row_text, re.IGNORECASE)
            if wm:
                worker_idx += 1
                w_name = wm.group(1)
                raw_cnt = wm.group(2).upper().replace("O", "0")
                m_cnt = int(raw_cnt) if raw_cnt.isdigit() else 0
                if is_auto:
                    if not found_worker and m_cnt > 0:
                        found_worker = True
                        detected_worker = w_name
                    elif found_worker and (rows_out or detected_worker != w_name):
                        reached_next_worker = True
                        break
                elif target_slot is not None:
                    if worker_idx == target_slot:
                        found_worker = True
                        detected_worker = w_name
                    elif found_worker:
                        reached_next_worker = True
                        break
                else:
                    if target_low in w_name.lower():
                        found_worker = True
                        detected_worker = w_name
                    elif found_worker:
                        reached_next_worker = True
                        break
                continue

            if any(noise in row_low for noise in UI_NOISE_PATTERNS):
                continue

            if is_scrolled_page and sticky_header_y is not None and y_avg < (sticky_header_y + 30):
                continue

            if not is_auto and not found_worker:
                continue

            # Detectar encabezado de región (líneas sin SOS ni badges a la derecha)
            has_sos = any(re.fullmatch(r'sos', t[4], re.IGNORECASE) and t[1] > w * 0.50 for t in row)
            if not has_sos and not any(re.fullmatch(r'\d{1,2}', t[4]) and t[1] >= w * 0.44 for t in row):
                reg = match_region_name(row_text)
                if reg:
                    current_region = reg
                continue

            sos_x = None
            fsr_x = None
            for t in row:
                if sos_x is None and re.fullmatch(r'sos', t[4], re.IGNORECASE) and t[1] > w * 0.50:
                    sos_x = t[1]
                if fsr_x is None and re.fullmatch(r'\+?fsr', t[4], re.IGNORECASE) and t[1] > w * 0.35:
                    fsr_x = t[1]
            has_fsr_row = bool(re.search(r'\bfsr\b|\+fsr', row_text, re.IGNORECASE))

            cut_x = None
            if sos_x is not None and fsr_x is not None:
                cut_x = min(sos_x, fsr_x)
            elif sos_x is not None:
                cut_x = sos_x
            elif fsr_x is not None:
                cut_x = fsr_x

            row_tokens = [t for t in row if cut_x is None or t[1] < (cut_x - 2)]
            if not row_tokens:
                continue

            # Muestrear fondo de la fila dentro del borde izquierdo
            bg_x = min(w - 1, 22)
            bg_y = max(0, min(h - 1, int(y_avg - 4)))
            row_bg = img.getpixel((bg_x, bg_y))[:3]

            map_tokens = []
            channels = []
            saw_channel = False

            for ty, tok_x, tok_w, tok_h, tok_txt in row_tokens:
                if tok_txt in (":", ",", ".", "·"):
                    continue

                if re.fullmatch(r'\d{1,2}', tok_txt) and tok_x >= w * 0.44:
                    ch_val = int(tok_txt)
                    if 1 <= ch_val <= 31 and _is_pill_token(tok_x, ty, tok_w, tok_h, row_bg):
                        channels.append(ch_val)
                        saw_channel = True
                        continue

                if saw_channel:
                    if len(tok_txt) <= 2 and not re.search(r'[A-Za-z]{2}', tok_txt):
                        continue
                    if re.fullmatch(r'\d{1,2}', tok_txt) and 1 <= int(tok_txt) <= 31:
                        channels.append(int(tok_txt))
                        continue
                    continue

                map_tokens.append(tok_txt)

            if not channels:
                reg = match_region_name(" ".join(map_tokens))
                if reg:
                    current_region = reg
                continue

            raw_map_name = " ".join(map_tokens).strip()
            raw_clean_check = re.sub(r'[\s,.\u2022\u25cf\u25cb\u2620\U0001f480:\-\|]+', '', raw_map_name)

            # Continuación de canales envueltos en múltiples líneas (sin nombre de mapa)
            if not raw_clean_check and rows_out and (not prev_row_had_sos or (y_avg - prev_row_y) <= 28):
                for ch_v in channels:
                    if ch_v not in rows_out[-1]["channels"]:
                        rows_out[-1]["channels"].append(ch_v)
                prev_row_had_sos = (sos_x is not None)
                prev_row_y = y_avg
                continue

            if is_scrolled_page and y_avg < 60 and raw_map_name:
                mc = clean_live_map_name(raw_map_name, current_region)
                if mc == raw_map_name and re.search(r'[a-z][A-Z]|[0-9]{2,}', raw_map_name):
                    continue

            map_label = clean_live_map_name(raw_map_name, current_region)
            if not map_label:
                continue

            for reg_k, reg_list in KNOWN_MAPLE_MAPS.items():
                if map_label in reg_list:
                    current_region = reg_k
                    break

            norm_key = re.sub(r'[^a-z0-9]', '', map_label.lower())
            click_x = ox + int(min(w * 0.22, 80))
            click_y = oy + int(round(y_avg + 6))

            # Deduplicar canales preservando orden
            dedup_chs = []
            for c in channels:
                if c not in dedup_chs:
                    dedup_chs.append(c)

            fsr_chs = []
            if has_fsr_row:
                for m_ch in re.findall(r'\bCh\s*(\d{1,2})\b', row_text, re.IGNORECASE):
                    cv = int(m_ch)
                    if 1 <= cv <= 31 and cv not in fsr_chs:
                        fsr_chs.append(cv)
                if not fsr_chs and len(dedup_chs) == 1:
                    fsr_chs = [dedup_chs[0]]

            rows_out.append({
                "key": norm_key,
                "label": map_label,
                "region": current_region,
                "channels": dedup_chs,
                "click_x": click_x,
                "click_y": click_y,
                "fsr": has_fsr_row,
                "fsr_channels": fsr_chs,
                "fsr_requester": "",
            })
            prev_row_had_sos = (sos_x is not None)
            prev_row_y = y_avg

        return {
            "mode": "light" if is_light_mode else "dark",
            "worker": detected_worker,
            "reached_next_worker": reached_next_worker,
            "last_region": current_region,
            "rows": rows_out,
        }
    except Exception as e:
        print(f"Error en extract_live_rows_from_image: {e}")
        return empty_res


class MapMemoryBrain:
    """
    Memoria visual auto-aprendible de mapas basada en la firma del minimapa (título + mapa).
    Aprende cada mapa que visita para detectar en tiempo real en qué mapa está realmente,
    evitar castear en ciudad o en el mapa equivocado y recuperarse automáticamente.
    """
    MAX_MAPS = 80

    def __init__(self, path=LEARNED_MAPS_PATH):
        self.path = path
        self._lock = threading.RLock()
        self.maps = {}  # key -> {"label": str, "visits": int, "title": ndarray, "body": ndarray}
        self.load()

    @staticmethod
    def _encode_gray(arr):
        if arr is None:
            return ""
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    @staticmethod
    def _decode_gray(b64_str):
        if not b64_str or not CV_VISION or vision_cv is None:
            return None
        try:
            raw = base64.b64decode(b64_str)
            im = Image.open(io.BytesIO(raw)).convert("L")
            return vision_cv.np.asarray(im, dtype=vision_cv.np.uint8).copy()
        except Exception:
            return None

    def load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
            with self._lock:
                self.maps.clear()
                for k, v in data.items():
                    if not isinstance(v, dict):
                        continue
                    t_arr = self._decode_gray(v.get("title_b64"))
                    b_arr = self._decode_gray(v.get("body_b64"))
                    if t_arr is not None and b_arr is not None:
                        self.maps[str(k)] = {
                            "label": str(v.get("label") or k),
                            "visits": int(v.get("visits") or 1),
                            "title": t_arr,
                            "body": b_arr,
                        }
        except Exception:
            pass

    def save(self):
        if not self.path:
            return
        try:
            with self._lock:
                out = {
                    k: {
                        "label": v["label"],
                        "visits": int(v["visits"]),
                        "title_b64": self._encode_gray(v["title"]),
                        "body_b64": self._encode_gray(v["body"]),
                    }
                    for k, v in self.maps.items()
                }
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def count(self):
        with self._lock:
            return len(self.maps)

    def learn(self, map_key, label, feat):
        if not map_key or not feat or feat.get("title") is None or feat.get("body") is None:
            return False
        k = str(map_key).strip().lower()
        with self._lock:
            if k in self.maps:
                visits = int(self.maps[k]["visits"]) + 1
            else:
                if len(self.maps) >= self.MAX_MAPS:
                    # Eliminar el mapa menos visitado
                    oldest = min(self.maps.keys(), key=lambda mk: self.maps[mk]["visits"])
                    del self.maps[oldest]
                visits = 1
            self.maps[k] = {
                "label": str(label or k),
                "visits": visits,
                "title": feat["title"].copy(),
                "body": feat["body"].copy(),
            }
        self.save()
        return True

    def identify(self, feat, min_score=0.62):
        if not CV_VISION or vision_cv is None or not feat:
            return None
        with self._lock:
            if not self.maps:
                return None
            items = list(self.maps.items())
        scored = []
        for k, entry in items:
            sc = vision_cv.compare_minimap_features_cv(
                {"title": entry["title"], "body": entry["body"]},
                feat,
            )
            scored.append((sc, k, entry["label"]))
        scored.sort(reverse=True, key=lambda x: x[0])
        best_sc, best_k, best_lbl = scored[0]
        second_sc = scored[1][0] if len(scored) > 1 else 0.0
        margin = best_sc - second_sc
        if best_sc >= min_score and (margin >= 0.05 or best_sc >= 0.78):
            return {"key": best_k, "label": best_lbl, "score": float(best_sc), "margin": float(margin)}
        return None


def order_channels_for_chaining(pending_chs, current_ch=None, next_map_chs=None):
    """Ordena los canales pendientes de un mapa sin alterar el conjunto:
    1) Deduplica preservando orden original.
    2) Si current_ch esta en pending_chs, lo coloca primero para evitar 1 cambio de canal al llegar.
    3) Entre los restantes, si alguno coincide con next_map_chs, lo coloca al final para encadenar con el proximo mapa.
    """
    chs = []
    seen = set()
    for raw in (pending_chs or ()):
        try:
            v = int(raw)
        except (TypeError, ValueError):
            continue
        if v not in seen:
            seen.add(v)
            chs.append(v)
    if len(chs) <= 1:
        return chs

    cur_int = None
    if current_ch not in (None, "", "None"):
        try:
            cur_int = int(current_ch)
        except (TypeError, ValueError):
            cur_int = None

    next_set = set()
    for raw in (next_map_chs or ()):
        try:
            next_set.add(int(raw))
        except (TypeError, ValueError):
            continue

    start_ch = None
    remaining = list(chs)
    if cur_int is not None and cur_int in remaining:
        start_ch = cur_int
        remaining.remove(cur_int)

    end_ch = None
    if remaining and next_set:
        for cand in remaining:
            if cand in next_set:
                end_ch = cand
                remaining.remove(cand)
                break

    out = []
    if start_ch is not None:
        out.append(start_ch)
    out.extend(remaining)
    if end_ch is not None:
        out.append(end_ch)
    return out


class MapleCastLiveBoardApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Soni3Laws")
        try:
            sw = int(self.root.winfo_screenwidth())
            sh = int(self.root.winfo_screenheight())
            ww = min(680, max(540, sw - 20))
            hh = min(850, max(600, sh - 60))
            wx = max(0, sw - ww - 8)
            wy = max(0, min(16, sh - hh - 40))
            self.root.geometry(f"{ww}x{hh}+{wx}+{wy}")
        except Exception:
            self.root.geometry("680x850")
        self.root.minsize(540, 600)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#090C10")
        self._app_icon_photo = None
        self._header_logo_photo = None
        self._apply_app_icon()

        self.is_running = False
        self.stop_requested = False
        self.entries = []
        self.entries_by_key = {}
        self.current_map_key = None
        self.current_map_label = None
        self._last_teleported_map_key = ""
        self._last_teleported_map_label = ""
        self._force_next_channel_verify = False
        self._onnx_ds_lock = threading.RLock()
        self._onnx_ds_last_ts = {}
        self._onnx_ds_cap_logged = False
        self.current_channel = None
        self.last_scan_time = 0.0
        self._entries_lock = threading.RLock()
        self._last_live_merge_ts = 0.0
        self._active_visited_keys = set()
        self._active_deferred_keys = set()
        self._current_active_key = None
        self._auto_channel_anchors = None
        self._last_change_channel_btn = None
        self._last_cancel_channel_btn = None
        self._mouse_locked = False
        self._cv_game_viewport = None
        self._radar_win = None
        self._radar_after_id = None
        self._radar_last_analysis = None
        self._capture_excluded_hwnds = set()
        self._map_brain = MapMemoryBrain(LEARNED_MAPS_PATH)
        self._route_memory = MapRouteMemory(ROUTE_MEMORY_PATH, catalog_path=MAP_CATALOG_PATH) if MapRouteMemory is not None else None
        self._ocr_lang_cache = None
        self._guardian_waiting_game = False
        self._bridge_payload = None
        self._bridge_ts = 0.0
        self._bridge_worker = None
        self._bridge_server = None
        self._bridge_script_source = ""
        self._warned_old_userscript = False
        self._seen_fsr_keys = set()
        self._active_fsr_requests = []
        self._worker_fsr_status = ""
        self._fsr_done_this_round = set()
        self._last_fsr_rel_box = None
        self._last_fsr_cast_ts = 0.0
        self._last_town_fsr_check_ts = 0.0
        self._last_town_fsr_pending_keys = set()
        self._town_fsr_fail_until = {}
        self._bridge_cmd_lock = threading.Lock()
        self._bridge_cmd_event = threading.Event()
        self._bridge_closing = False
        self._bridge_commands = []
        self._bridge_cmd_seq = 0
        self._fsr_cv_state = "UNKNOWN"
        self._fsr_cv_checked_at = 0.0
        self._fsr_cv_info = None
        self._fsr_probe_inflight = False
        self._fsr_probe_last_ts = 0.0
        self._passive_skill_done_session = False
        self._last_maple_pid = None
        self._priority_watch_keys = set()
        self._priority_watch_channels = {}      # {(map_key, ch_int): remaining_rounds}; ch_int=0 = fallback mapa completo
        self._active_red_watch_targets = set()  # {(map_key, ch_int)} actualmente en rojo en la web (evita reset cada 15s)
        self._watch_armed_this_round = set()    # {(map_key, ch_int)} armados por fallo en Pasada 1 (Pasada 2 no descuenta)
        self._last_bridge_chs_by_map = {}       # {map_key: set(ch_int)} último snapshot para podar canales/mapas que ya terminaron
        self._worker_sos_active = False
        self._worker_sos_text = ""
        self._worker_complaints_text = ""
        self._metrics = SessionMetricsTracker(history_path=METRICS_HISTORY_PATH) if SessionMetricsTracker is not None else None
        self._cloud_hub = None
        if FIREBASE_TELEMETRY_OK and firebase_telemetry is not None:
            try:
                _pc_id = license_manager.get_machine_hwid() if license_manager is not None else socket.gethostname()
            except Exception:
                _pc_id = socket.gethostname()
            self._cloud_hub = firebase_telemetry.FirebaseTelemetryClient(
                outbox_path=os.path.join(DATA_DIR, "firebase_outbox.jsonl"),
                pc_id=_pc_id,
                pc_name=socket.gethostname(),
                app_version=APP_VERSION,
                get_state_fn=self._get_cloud_hub_pc_state,
            )
            if self._metrics is not None:
                self._metrics.set_telemetry_sink(lambda p: self._cloud_hub.enqueue_event(p))
        self._last_fsr_pill_text = "FSR: --"
        self._last_fsr_pill_fg = "#94A0B2"
        self._guardian_last_check_ts = 0.0
        self._guardian_last_frame = None
        self._guardian_freeze_since = 0.0
        self._guardian_freeze_samples = 0
        self._guardian_no_game_streak = 0
        self._guardian_popup_streak = 0
        self._stop_reason = None
        self._stop_status_msg = ""
        self._stop_after_round = False
        self._suppress_hotkey_until = 0.0
        self._discord_err_cooldowns = {}
        self._last_teleport_error = ""
        self._last_channel_error = ""
        try:
            self._pc_name = socket.gethostname()
        except Exception:
            self._pc_name = "PC"
        self._active_tab = "live"
        self._discord_bot = None
        if DiscordRemoteBot is not None:
            self._discord_bot = DiscordRemoteBot(callbacks={
                "status": self._discord_cmd_status,
                "summary": self._discord_cmd_summary,
                "diagnostic": self._discord_cmd_diagnostic,
                "update": self._discord_cmd_update,
                "metrics": self._discord_cmd_metrics,
                "metrics_rich": self._discord_cmd_metrics_rich,
                "errors": self._discord_cmd_errors,
                "learning": self._discord_cmd_learning,
                "screenshot": self._capture_discord_screenshot_bytes,
                "pause": self._discord_cmd_pause,
                "stop_after_round": self._discord_cmd_stop_after_round,
                "resume": self._discord_cmd_resume,
                "voice_audio": self._discord_cmd_voice_audio,
            })
        self.round_counter = 0
        self.round_start_time = None
        self.next_cycle_timestamp = None
        self._internal_clipboard_text = ""
        self._ui_queue = queue.SimpleQueue()

        self.worker_filter_var = tk.StringVar(value="Auto")
        self._worker_filter_cache = "Auto"
        self.worker_filter_var.trace_add("write", lambda *_: setattr(self, "_worker_filter_cache", (self.worker_filter_var.get() or "Auto").strip()))
        self.channel_key_var = tk.StringVar(value="|")
        self._channel_key_cache = "|"
        self.channel_key_var.trace_add("write", lambda *_: setattr(self, "_channel_key_cache", (self.channel_key_var.get() or "|").strip()))
        self.frenzy_key_var = tk.StringVar(value="space")
        self._frenzy_key_cache = "space"
        self.frenzy_key_var.trace_add("write", lambda *_: setattr(self, "_frenzy_key_cache", _normalize_keybind(self.frenzy_key_var.get(), "space")))
        self.fsr_key_var = tk.StringVar(value="2")
        self._fsr_key_cache = "2"
        self.fsr_key_var.trace_add("write", lambda *_: setattr(self, "_fsr_key_cache", _normalize_keybind(self.fsr_key_var.get(), "2")))
        self.town_key_var = tk.StringVar(value="1")
        self._town_key_cache = "1"
        self.town_key_var.trace_add("write", lambda *_: setattr(self, "_town_key_cache", _normalize_keybind(self.town_key_var.get(), "1")))
        self.world_map_key_var = tk.StringVar(value="w")
        self._world_map_key_cache = "w"
        self.world_map_key_var.trace_add("write", lambda *_: setattr(self, "_world_map_key_cache", _normalize_keybind(self.world_map_key_var.get(), "w")))
        self.familiar_key_var = tk.StringVar(value="f7")
        self._familiar_key_cache = "f7"
        self.familiar_key_var.trace_add("write", lambda *_: setattr(self, "_familiar_key_cache", _normalize_keybind(self.familiar_key_var.get(), "f7")))
        self.familiar_summon_key_var = tk.StringVar(value="f8")
        self._familiar_summon_key_cache = "f8"
        self.familiar_summon_key_var.trace_add("write", lambda *_: setattr(self, "_familiar_summon_key_cache", _normalize_keybind(self.familiar_summon_key_var.get(), "f8")))
        self.town_buff_f6_key_var = tk.StringVar(value="f6")
        self._town_buff_f6_key_cache = "f6"
        self.town_buff_f6_key_var.trace_add("write", lambda *_: setattr(self, "_town_buff_f6_key_cache", _normalize_keybind(self.town_buff_f6_key_var.get(), "f6")))
        self.auto_town_buff_f6_var = tk.BooleanVar(value=True)
        self._auto_town_buff_f6_cache = True
        self.auto_town_buff_f6_var.trace_add("write", lambda *_: setattr(self, "_auto_town_buff_f6_cache", bool(self.auto_town_buff_f6_var.get())))
        self.passive_skill_key_var = tk.StringVar(value="5")
        self._passive_skill_key_cache = "5"
        self.passive_skill_key_var.trace_add("write", lambda *_: setattr(self, "_passive_skill_key_cache", _normalize_keybind(self.passive_skill_key_var.get(), "5")))
        self.auto_passive_skill_var = tk.BooleanVar(value=True)
        self._auto_passive_skill_cache = True
        self.auto_passive_skill_var.trace_add("write", lambda *_: setattr(self, "_auto_passive_skill_cache", bool(self.auto_passive_skill_var.get())))
        self.scroll_top_var = tk.BooleanVar(value=True)
        self._scroll_top_cache = True
        self.scroll_top_var.trace_add("write", lambda *_: setattr(self, "_scroll_top_cache", bool(self.scroll_top_var.get())))
        self.auto_repeat_var = tk.BooleanVar(value=True)
        self._auto_repeat_cache = True
        self.auto_repeat_var.trace_add("write", lambda *_: setattr(self, "_auto_repeat_cache", bool(self.auto_repeat_var.get())))
        self.interval_minutes_var = tk.StringVar(value="8:30")
        self._interval_text_cache = "8:30"
        self.interval_minutes_var.trace_add("write", lambda *_: setattr(self, "_interval_text_cache", (self.interval_minutes_var.get() or "8:30").strip()))
        self.sound_alarms_var = tk.BooleanVar(value=True)
        self._sound_alarms_cache = True
        self.sound_alarms_var.trace_add("write", lambda *_: setattr(self, "_sound_alarms_cache", bool(self.sound_alarms_var.get())))
        self.auto_familiar_var = tk.BooleanVar(value=True)
        self._auto_familiar_cache = True
        self.auto_familiar_var.trace_add("write", lambda *_: setattr(self, "_auto_familiar_cache", bool(self.auto_familiar_var.get())))
        self.familiar_interval_var = tk.StringVar(value="60")
        self._familiar_interval_min_cache = 60.0
        self.familiar_threshold_var = tk.StringVar(value="1500")
        self._familiar_threshold_cache = 1500
        self._last_familiar_recharge_ts = 0.0
        self._familiar_defer_until = 0.0

        def _sync_fam_interval(*_):
            raw = (self.familiar_interval_var.get() or "60").strip().replace(",", ".")
            try:
                self._familiar_interval_min_cache = max(1.0, float(raw))
            except Exception:
                self._familiar_interval_min_cache = 60.0

        def _sync_fam_threshold(*_):
            raw = (self.familiar_threshold_var.get() or "1500").strip()
            try:
                self._familiar_threshold_cache = max(1, min(1999, int(float(raw))))
            except Exception:
                self._familiar_threshold_cache = 1500

        self.familiar_interval_var.trace_add("write", _sync_fam_interval)
        self.familiar_threshold_var.trace_add("write", _sync_fam_threshold)
        self.return_town_key1_var = tk.BooleanVar(value=True)
        self._return_town_cache = True
        self.return_town_key1_var.trace_add("write", lambda *_: setattr(self, "_return_town_cache", bool(self.return_town_key1_var.get())))
        self.rest_in_geardock_var = tk.BooleanVar(value=True)
        self._rest_in_geardock_cache = True
        self.rest_in_geardock_var.trace_add("write", lambda *_: setattr(self, "_rest_in_geardock_cache", bool(self.rest_in_geardock_var.get())))
        self.maple_guide_key_var = tk.StringVar(value="u")
        self._maple_guide_key_cache = "u"
        self.maple_guide_key_var.trace_add("write", lambda *_: setattr(self, "_maple_guide_key_cache", _normalize_keybind(self.maple_guide_key_var.get(), "u")))
        self.auto_fsr_var = tk.BooleanVar(value=True)
        self._auto_fsr_cache = True
        self.auto_fsr_var.trace_add("write", lambda *_: setattr(self, "_auto_fsr_cache", bool(self.auto_fsr_var.get())))
        self.confirm_frenzy_var = tk.BooleanVar(value=True)
        self._confirm_frenzy_cache = True
        self.confirm_frenzy_var.trace_add("write", lambda *_: setattr(self, "_confirm_frenzy_cache", bool(self.confirm_frenzy_var.get())))
        self.collect_onnx_dataset_var = tk.BooleanVar(value=False)
        self._collect_onnx_dataset_cache = False
        self.collect_onnx_dataset_var.trace_add("write", lambda *_: setattr(self, "_collect_onnx_dataset_cache", bool(self.collect_onnx_dataset_var.get())))
        self.combat_jump_cc_var = tk.BooleanVar(value=True)
        self._combat_jump_cc_cache = True
        self.combat_jump_cc_var.trace_add("write", lambda *_: setattr(self, "_combat_jump_cc_cache", bool(self.combat_jump_cc_var.get())))
        self.pause_on_sos_var = tk.BooleanVar(value=False)
        self._pause_on_sos_cache = False
        self.pause_on_sos_var.trace_add("write", lambda *_: setattr(self, "_pause_on_sos_cache", bool(self.pause_on_sos_var.get())))
        self.defensive_buff_key_var = tk.StringVar(value="")
        self._defensive_buff_key_cache = ""
        self.defensive_buff_key_var.trace_add("write", lambda *_: setattr(self, "_defensive_buff_key_cache", (self.defensive_buff_key_var.get() or "").strip().lower()))
        self.guardian_enabled_var = tk.BooleanVar(value=True)
        self._guardian_enabled_cache = True
        self.guardian_enabled_var.trace_add("write", lambda *_: setattr(self, "_guardian_enabled_cache", bool(self.guardian_enabled_var.get())))
        self.guardian_pause_popup_var = tk.BooleanVar(value=True)
        self._guardian_pause_popup_cache = True
        self.guardian_pause_popup_var.trace_add("write", lambda *_: setattr(self, "_guardian_pause_popup_cache", bool(self.guardian_pause_popup_var.get())))
        self.guardian_auto_resume_var = tk.BooleanVar(value=True)
        self._guardian_auto_resume_cache = True
        self.guardian_auto_resume_var.trace_add("write", lambda *_: setattr(self, "_guardian_auto_resume_cache", bool(self.guardian_auto_resume_var.get())))
        self.pc_alias_var = tk.StringVar(value="")
        self._pc_alias_cache = ""
        self.pc_alias_var.trace_add("write", lambda *_: setattr(self, "_pc_alias_cache", (self.pc_alias_var.get() or "").strip()))
        self.schedule_pause_enabled_var = tk.BooleanVar(value=False)
        self._schedule_pause_enabled_cache = False
        self.schedule_pause_enabled_var.trace_add("write", lambda *_: setattr(self, "_schedule_pause_enabled_cache", bool(self.schedule_pause_enabled_var.get())))
        self.schedule_pause_start_var = tk.StringVar(value="03:00")
        self._schedule_pause_start_cache = "03:00"
        self.schedule_pause_start_var.trace_add("write", lambda *_: setattr(self, "_schedule_pause_start_cache", (self.schedule_pause_start_var.get() or "03:00").strip()))
        self.schedule_pause_end_var = tk.StringVar(value="03:30")
        self._schedule_pause_end_cache = "03:30"
        self.schedule_pause_end_var.trace_add("write", lambda *_: setattr(self, "_schedule_pause_end_cache", (self.schedule_pause_end_var.get() or "03:30").strip()))
        self.watchdog_enabled_var = tk.BooleanVar(value=False)
        self._watchdog_enabled_cache = False
        self.watchdog_enabled_var.trace_add("write", lambda *_: setattr(self, "_watchdog_enabled_cache", bool(self.watchdog_enabled_var.get())))
        self._notified_update_ver = None
        self._watchdog_proc = None
        self.verify_minimap_ocr_var = tk.BooleanVar(value=True)
        self._verify_minimap_ocr_cache = True
        self.verify_minimap_ocr_var.trace_add("write", lambda *_: setattr(self, "_verify_minimap_ocr_cache", bool(self.verify_minimap_ocr_var.get())))
        self.discord_webhook_var = tk.StringVar(value="")
        self._discord_webhook_cache = ""
        self.discord_webhook_var.trace_add("write", lambda *_: setattr(self, "_discord_webhook_cache", (self.discord_webhook_var.get() or "").strip()))
        self.discord_bot_token_var = tk.StringVar(value="")
        self._discord_bot_token_cache = ""
        self.discord_bot_token_var.trace_add("write", lambda *_: setattr(self, "_discord_bot_token_cache", (self.discord_bot_token_var.get() or "").strip()))
        self.discord_channel_id_var = tk.StringVar(value="")
        self._discord_channel_id_cache = ""
        self.discord_channel_id_var.trace_add("write", lambda *_: setattr(self, "_discord_channel_id_cache", (self.discord_channel_id_var.get() or "").strip()))
        self.discord_alert_security_var = tk.BooleanVar(value=True)
        self._discord_alert_security_cache = True
        self.discord_alert_security_var.trace_add("write", lambda *_: setattr(self, "_discord_alert_security_cache", bool(self.discord_alert_security_var.get())))
        self.discord_alert_errors_var = tk.BooleanVar(value=True)
        self._discord_alert_errors_cache = True
        self.discord_alert_errors_var.trace_add("write", lambda *_: setattr(self, "_discord_alert_errors_cache", bool(self.discord_alert_errors_var.get())))
        self.discord_send_round_summary_var = tk.BooleanVar(value=False)
        self._discord_send_round_summary_cache = False
        self.discord_send_round_summary_var.trace_add("write", lambda *_: setattr(self, "_discord_send_round_summary_cache", bool(self.discord_send_round_summary_var.get())))
        self.discord_alert_fsr_var = tk.BooleanVar(value=False)
        self._discord_alert_fsr_cache = False
        self.discord_alert_fsr_var.trace_add("write", lambda *_: setattr(self, "_discord_alert_fsr_cache", bool(self.discord_alert_fsr_var.get())))
        self._consecutive_stale_clipboard = 0
        self._prefer_direct_type_until = 0.0
        self._revive_epoch = 0
        self._ai_supervisor = ai_supervisor.AISupervisor() if (AI_SUPERVISOR_OK and ai_supervisor is not None) else None
        self.ai_enabled_var = tk.BooleanVar(value=False)
        self._ai_enabled_cache = False
        self.ai_enabled_var.trace_add("write", lambda *_: setattr(self, "_ai_enabled_cache", bool(self.ai_enabled_var.get())))
        self.ai_provider_var = tk.StringVar(value="gemini")
        self._ai_provider_cache = "gemini"
        self.ai_provider_var.trace_add("write", lambda *_: setattr(self, "_ai_provider_cache", (self.ai_provider_var.get() or "gemini").strip().lower()))
        self.ai_model_var = tk.StringVar(value="gemini-flash-lite-latest")
        self._ai_model_cache = "gemini-flash-lite-latest"
        self.ai_model_var.trace_add("write", lambda *_: setattr(self, "_ai_model_cache", (self.ai_model_var.get() or "").strip()))
        self.ai_base_url_var = tk.StringVar(value="https://generativelanguage.googleapis.com/v1beta")
        self._ai_base_url_cache = "https://generativelanguage.googleapis.com/v1beta"
        self.ai_base_url_var.trace_add("write", lambda *_: setattr(self, "_ai_base_url_cache", (self.ai_base_url_var.get() or "").strip()))
        self.ai_api_key_var = tk.StringVar(value="")
        self._ai_api_key_cache = ""
        self.ai_api_key_var.trace_add("write", lambda *_: setattr(self, "_ai_api_key_cache", (self.ai_api_key_var.get() or "").strip()))
        self.ai_autocalib_on_start_var = tk.BooleanVar(value=True)
        self._ai_autocalib_on_start_cache = True
        self.ai_autocalib_on_start_var.trace_add("write", lambda *_: setattr(self, "_ai_autocalib_on_start_cache", bool(self.ai_autocalib_on_start_var.get())))

        # Agente de Voz Bidireccional (Etapa 4: Telegram & Discord + whitelist estricta)
        self.voice_enabled_var = tk.BooleanVar(value=False)
        self._voice_enabled_cache = False
        self.voice_enabled_var.trace_add("write", lambda *_: setattr(self, "_voice_enabled_cache", bool(self.voice_enabled_var.get())))
        self.voice_name_var = tk.StringVar(value="es-MX-DaliaNeural")
        self._voice_name_cache = "es-MX-DaliaNeural"
        self.voice_name_var.trace_add("write", lambda *_: setattr(self, "_voice_name_cache", (self.voice_name_var.get() or "es-MX-DaliaNeural").strip()))
        self.voice_stt_provider_var = tk.StringVar(value="auto")
        self._voice_stt_provider_cache = "auto"
        self.voice_stt_provider_var.trace_add("write", lambda *_: setattr(self, "_voice_stt_provider_cache", (self.voice_stt_provider_var.get() or "auto").strip().lower()))
        self.voice_stt_api_key_var = tk.StringVar(value="")
        self._voice_stt_api_key_cache = ""
        self.voice_stt_api_key_var.trace_add("write", lambda *_: setattr(self, "_voice_stt_api_key_cache", (self.voice_stt_api_key_var.get() or "").strip()))
        self.telegram_bot_token_var = tk.StringVar(value="")
        self._telegram_bot_token_cache = ""
        self.telegram_bot_token_var.trace_add("write", lambda *_: setattr(self, "_telegram_bot_token_cache", (self.telegram_bot_token_var.get() or "").strip()))
        self.telegram_chat_id_var = tk.StringVar(value="")
        self._telegram_chat_id_cache = ""
        self.telegram_chat_id_var.trace_add("write", lambda *_: setattr(self, "_telegram_chat_id_cache", (self.telegram_chat_id_var.get() or "").strip()))
        self.voice_alerts_telegram_var = tk.BooleanVar(value=True)
        self.cloud_hub_enabled_var = tk.BooleanVar(value=False)
        self._cloud_hub_enabled_cache = False
        self.cloud_hub_enabled_var.trace_add("write", lambda *_: setattr(self, "_cloud_hub_enabled_cache", bool(self.cloud_hub_enabled_var.get())))
        self.cloud_hub_email_var = tk.StringVar(value="")
        self._cloud_hub_email_cache = ""
        self.cloud_hub_email_var.trace_add("write", lambda *_: setattr(self, "_cloud_hub_email_cache", (self.cloud_hub_email_var.get() or "").strip()))
        self.cloud_hub_password_var = tk.StringVar(value="")
        self._cloud_hub_password_cache = ""
        self.cloud_hub_password_var.trace_add("write", lambda *_: setattr(self, "_cloud_hub_password_cache", self.cloud_hub_password_var.get() or ""))
        self._voice_alerts_telegram_cache = True
        self.voice_alerts_telegram_var.trace_add("write", lambda *_: setattr(self, "_voice_alerts_telegram_cache", bool(self.voice_alerts_telegram_var.get())))
        self.voice_alerts_discord_var = tk.BooleanVar(value=True)
        self._voice_alerts_discord_cache = True
        self.voice_alerts_discord_var.trace_add("write", lambda *_: setattr(self, "_voice_alerts_discord_cache", bool(self.voice_alerts_discord_var.get())))
        self._voice_dispatcher = None
        self._telegram_voice_bot = None
        if VOICE_AGENT_OK and voice_agent is not None:
            self._voice_dispatcher = voice_agent.VoiceCommandDispatcher(
                callbacks={
                    "status": self._discord_cmd_status,
                    "metrics": self._discord_cmd_metrics,
                    "screenshot": self._capture_discord_screenshot_bytes,
                    "pause": self._discord_cmd_pause,
                    "resume": self._discord_cmd_resume,
                    "autocalibrate": self._voice_cmd_autocalibrate,
                    "reload_familiars": self._voice_cmd_reload_familiars,
                    "return_town": self._voice_cmd_return_town,
                    "list_maps": self._voice_cmd_list_maps,
                },
                ai_supervisor=self._ai_supervisor,
            )
            self._telegram_voice_bot = voice_agent.TelegramVoiceBot(dispatcher=self._voice_dispatcher)
        self.verify_channel_var = tk.BooleanVar(value=True)
        self._verify_channel_cache = True
        self.verify_channel_var.trace_add("write", lambda *_: setattr(self, "_verify_channel_cache", bool(self.verify_channel_var.get())))
        self.lock_mouse_on_cc_var = tk.BooleanVar(value=True)
        self._lock_mouse_on_cc_cache = True
        self.lock_mouse_on_cc_var.trace_add("write", lambda *_: setattr(self, "_lock_mouse_on_cc_cache", bool(self.lock_mouse_on_cc_var.get())))
        self.always_top_var = tk.BooleanVar(value=True)
        self.ui_theme_var = tk.StringVar(value="dark")
        self._metrics_wheel_bound = False

        atexit.register(self._unlock_mouse)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.cfg = self.load_config()
        self._init_familiar_timer_from_config()
        self._sync_ai_supervisor_config()
        self.root.configure(bg=UI_THEMES[self._get_theme_name()]["BG"])
        self.setup_ui()
        self.root.after(20, self._apply_dark_titlebar)
        self.refresh_calibration_badge()
        self.start_live_bridge_server()
        self.start_ui_queue_pump()
        self.start_live_clock()
        self.start_emergency_hotkey_watcher()
        self._sync_discord_bot_state()
        self._sync_voice_agent_state()
        self._sync_cloud_hub_state()
        self._clear_watchdog_clean_exit()
        if self._watchdog_enabled_cache:
            self.root.after(1500, self._ensure_watchdog_running)
        if "--watchdog-restarted" in sys.argv:
            self.log_event("🔄 Soni3Laws se reinició automáticamente por el Watchdog tras un cierre inesperado.")
            self.root.after(3000, lambda: self._notify_discord(
                f"🔄 Reinicio automático completado ({self._get_pc_display_name()})",
                "Soni3Laws se cerró inesperadamente y el **Watchdog** volvió a abrir la aplicación automáticamente.",
                color=0xF59E0B,
            ))
        self.root.after(2500, lambda: self.check_and_prompt_update(manual=False))
        if (
            not self.cfg.get("onboarding_completed", False)
            and not self.cfg.get("board_crop")
            and not self.cfg.get("search_coords")
            and not getattr(self, "_skip_auto_wizard", False)
        ):
            self.root.after(900, self._maybe_open_onboarding_wizard)
        if self._ai_autocalib_on_start_cache:
            self.root.after(2600, self._maybe_run_startup_autocalibration)

    # ------------------------------------------------------------------
    # Config & Logging
    # ------------------------------------------------------------------
    def load_config(self):
        if os.path.exists(LIVE_CONFIG_PATH):
            try:
                with open(LIVE_CONFIG_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._apply_cfg_to_vars(data)
                return data
            except Exception:
                pass

        # Sembrar coordenadas desde sync_config.json (solo lectura, nunca lo modifica)
        seeded = {}
        if os.path.exists(LEGACY_CONFIG_PATH):
            try:
                with open(LEGACY_CONFIG_PATH, "r", encoding="utf-8") as f:
                    legacy = json.load(f)
                for k in ("game_focus_coords", "search_coords", "result_coords", "ch1_coords", "ch30_coords", "board_crop"):
                    if k in legacy:
                        seeded[k] = legacy[k]
            except Exception:
                pass
        seeded.setdefault("channel_key", "|")
        seeded.setdefault("worker_filter", "Auto")
        self._apply_cfg_to_vars(seeded)
        return seeded

    def _get_keybind(self, cache_attr, default):
        return _normalize_keybind(getattr(self, cache_attr, default), default)

    def _apply_cfg_to_vars(self, data):
        if "channel_key" in data and str(data["channel_key"]).strip():
            self.channel_key_var.set(str(data["channel_key"]))
        for k_name, var_obj, dflt in (
            ("frenzy_key", self.frenzy_key_var, "space"),
            ("fsr_key", self.fsr_key_var, "2"),
            ("town_key", self.town_key_var, "1"),
            ("world_map_key", self.world_map_key_var, "w"),
            ("familiar_key", self.familiar_key_var, "f7"),
            ("familiar_summon_key", self.familiar_summon_key_var, "f8"),
            ("town_buff_f6_key", self.town_buff_f6_key_var, "f6"),
            ("maple_guide_key", self.maple_guide_key_var, "u"),
            ("passive_skill_key", self.passive_skill_key_var, "5"),
        ):
            if k_name in data and str(data[k_name]).strip():
                var_obj.set(_normalize_keybind(data[k_name], dflt))
        if "auto_town_buff_f6" in data:
            self.auto_town_buff_f6_var.set(bool(data["auto_town_buff_f6"]))
        if "auto_passive_skill" in data:
            self.auto_passive_skill_var.set(bool(data["auto_passive_skill"]))
        if "worker_filter" in data and str(data["worker_filter"]).strip():
            self.worker_filter_var.set(str(data["worker_filter"]))
        if "scroll_top" in data:
            self.scroll_top_var.set(bool(data["scroll_top"]))
        if "interval_minutes" in data:
            self.interval_minutes_var.set(str(data["interval_minutes"]))
        if "return_town_key1" in data:
            self.return_town_key1_var.set(bool(data["return_town_key1"]))
        if "rest_in_geardock" in data:
            self.rest_in_geardock_var.set(bool(data["rest_in_geardock"]))
        if "verify_channel_before_cast" in data:
            self.verify_channel_var.set(bool(data["verify_channel_before_cast"]))
        if "lock_mouse_on_cc" in data:
            self.lock_mouse_on_cc_var.set(bool(data["lock_mouse_on_cc"]))
        if "sound_alarms" in data:
            self.sound_alarms_var.set(bool(data["sound_alarms"]))
        if "auto_familiar_f7" in data:
            self.auto_familiar_var.set(bool(data["auto_familiar_f7"]))
        if "familiar_interval_min" in data:
            self.familiar_interval_var.set(str(data["familiar_interval_min"]))
        if "familiar_threshold" in data:
            self.familiar_threshold_var.set(str(data["familiar_threshold"]))
        if "auto_fsr" in data:
            self.auto_fsr_var.set(bool(data["auto_fsr"]))
        if "ui_theme" in data and str(data["ui_theme"]).strip().lower() in ("dark", "light"):
            self.ui_theme_var.set(str(data["ui_theme"]).strip().lower())
        for k, var, is_bool in (
            ("confirm_frenzy", self.confirm_frenzy_var, True),
            ("collect_onnx_dataset", self.collect_onnx_dataset_var, True),
            ("combat_jump_cc", self.combat_jump_cc_var, True),
            ("pause_on_sos", self.pause_on_sos_var, True),
            ("defensive_buff_key", self.defensive_buff_key_var, False),
            ("guardian_enabled", self.guardian_enabled_var, True),
            ("guardian_pause_popup", self.guardian_pause_popup_var, True),
            ("guardian_auto_resume", self.guardian_auto_resume_var, True),
            ("pc_alias", self.pc_alias_var, False),
            ("schedule_pause_enabled", self.schedule_pause_enabled_var, True),
            ("schedule_pause_start", self.schedule_pause_start_var, False),
            ("schedule_pause_end", self.schedule_pause_end_var, False),
            ("watchdog_enabled", self.watchdog_enabled_var, True),
            ("verify_minimap_ocr", self.verify_minimap_ocr_var, True),
            ("discord_webhook", self.discord_webhook_var, False),
            ("discord_bot_token", self.discord_bot_token_var, False),
            ("discord_channel_id", self.discord_channel_id_var, False),
            ("discord_alert_security", self.discord_alert_security_var, True),
            ("discord_alert_errors", self.discord_alert_errors_var, True),
            ("discord_send_round_summary", self.discord_send_round_summary_var, True),
            ("discord_alert_fsr", self.discord_alert_fsr_var, True),
            ("ai_enabled", self.ai_enabled_var, True),
            ("ai_provider", self.ai_provider_var, False),
            ("ai_model", self.ai_model_var, False),
            ("ai_base_url", self.ai_base_url_var, False),
            ("ai_api_key", self.ai_api_key_var, False),
            ("voice_enabled", self.voice_enabled_var, True),
            ("voice_name", self.voice_name_var, False),
            ("voice_stt_provider", self.voice_stt_provider_var, False),
            ("voice_stt_api_key", self.voice_stt_api_key_var, False),
            ("telegram_bot_token", self.telegram_bot_token_var, False),
            ("telegram_chat_id", self.telegram_chat_id_var, False),
            ("voice_alerts_telegram", self.voice_alerts_telegram_var, True),
            ("voice_alerts_discord", self.voice_alerts_discord_var, True),
            ("cloud_hub_enabled", self.cloud_hub_enabled_var, True),
            ("cloud_hub_email", self.cloud_hub_email_var, False),
            ("cloud_hub_password", self.cloud_hub_password_var, False),
        ):
            if k in data:
                var.set(bool(data[k]) if is_bool else str(data[k] or ""))
        if "auto_calibrate_on_start" in data:
            self.ai_autocalib_on_start_var.set(bool(data["auto_calibrate_on_start"]))
        elif data.get("ai_autocalib_on_start") is True:
            self.ai_autocalib_on_start_var.set(True)

    def _on_close(self):
        self.stop_requested = True
        self._bridge_closing = True
        self._mark_watchdog_clean_exit()
        try:
            self._bridge_cmd_event.set()
        except Exception:
            pass
        self._unlock_mouse()
        self._close_radar_window()
        try:
            if getattr(self, "_discord_bot", None) is not None:
                self._discord_bot.stop()
        except Exception:
            pass
        try:
            if getattr(self, "_telegram_voice_bot", None) is not None:
                self._telegram_voice_bot.stop()
        except Exception:
            pass
        try:
            if getattr(self, "_cloud_hub", None) is not None:
                self._cloud_hub.stop()
        except Exception:
            pass
        try:
            if self._bridge_server:
                self._bridge_server.shutdown()
                self._bridge_server.server_close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def save_config(self, updates=None):
        if updates:
            self.cfg.update(updates)
        self.cfg["channel_key"] = self.channel_key_var.get().strip() or "|"
        self.cfg["frenzy_key"] = _normalize_keybind(self.frenzy_key_var.get(), "space")
        self.cfg["fsr_key"] = _normalize_keybind(self.fsr_key_var.get(), "2")
        self.cfg["town_key"] = _normalize_keybind(self.town_key_var.get(), "1")
        self.cfg["world_map_key"] = _normalize_keybind(self.world_map_key_var.get(), "w")
        self.cfg["familiar_key"] = _normalize_keybind(self.familiar_key_var.get(), "f7")
        self.cfg["familiar_summon_key"] = _normalize_keybind(self.familiar_summon_key_var.get(), "f8")
        self.cfg["town_buff_f6_key"] = _normalize_keybind(self.town_buff_f6_key_var.get(), "f6")
        self.cfg["maple_guide_key"] = _normalize_keybind(self.maple_guide_key_var.get(), "u")
        self.cfg["auto_town_buff_f6"] = bool(self.auto_town_buff_f6_var.get())
        self.cfg["passive_skill_key"] = _normalize_keybind(self.passive_skill_key_var.get(), "5")
        self.cfg["auto_passive_skill"] = bool(self.auto_passive_skill_var.get())
        self.cfg["worker_filter"] = self.worker_filter_var.get().strip() or "Auto"
        self.cfg["scroll_top"] = bool(self.scroll_top_var.get())
        self.cfg["interval_minutes"] = self.interval_minutes_var.get().strip() or "8:30"
        self.cfg["return_town_key1"] = bool(self.return_town_key1_var.get())
        self.cfg["rest_in_geardock"] = bool(self.rest_in_geardock_var.get())
        self.cfg["verify_channel_before_cast"] = bool(self.verify_channel_var.get())
        self.cfg["lock_mouse_on_cc"] = bool(self.lock_mouse_on_cc_var.get())
        self.cfg["sound_alarms"] = bool(self.sound_alarms_var.get())
        self.cfg["auto_familiar_f7"] = bool(self.auto_familiar_var.get())
        self.cfg["familiar_interval_min"] = self.familiar_interval_var.get().strip() or "60"
        self.cfg["familiar_threshold"] = self.familiar_threshold_var.get().strip() or "1500"
        self.cfg["last_familiar_recharge_ts"] = float(getattr(self, "_last_familiar_recharge_ts", 0.0) or 0.0)
        self.cfg["auto_fsr"] = bool(self.auto_fsr_var.get())
        self.cfg["confirm_frenzy"] = bool(self.confirm_frenzy_var.get())
        self.cfg["collect_onnx_dataset"] = bool(self.collect_onnx_dataset_var.get())
        self.cfg["combat_jump_cc"] = bool(self.combat_jump_cc_var.get())
        self.cfg["pause_on_sos"] = bool(self.pause_on_sos_var.get())
        self.cfg["defensive_buff_key"] = (self.defensive_buff_key_var.get() or "").strip().lower()
        self.cfg["guardian_enabled"] = bool(self.guardian_enabled_var.get())
        self.cfg["guardian_pause_popup"] = bool(self.guardian_pause_popup_var.get())
        self.cfg["guardian_auto_resume"] = bool(self.guardian_auto_resume_var.get())
        self.cfg["pc_alias"] = (self.pc_alias_var.get() or "").strip()
        self.cfg["schedule_pause_enabled"] = bool(self.schedule_pause_enabled_var.get())
        self.cfg["schedule_pause_start"] = (self.schedule_pause_start_var.get() or "03:00").strip()
        self.cfg["schedule_pause_end"] = (self.schedule_pause_end_var.get() or "03:30").strip()
        self.cfg["watchdog_enabled"] = bool(self.watchdog_enabled_var.get())
        self.cfg["verify_minimap_ocr"] = bool(self.verify_minimap_ocr_var.get())
        self.cfg["discord_webhook"] = (self.discord_webhook_var.get() or "").strip()
        self.cfg["discord_bot_token"] = (self.discord_bot_token_var.get() or "").strip()
        self.cfg["discord_channel_id"] = (self.discord_channel_id_var.get() or "").strip()
        self.cfg["discord_alert_security"] = bool(self.discord_alert_security_var.get())
        self.cfg["discord_alert_errors"] = bool(self.discord_alert_errors_var.get())
        self.cfg["discord_send_round_summary"] = bool(self.discord_send_round_summary_var.get())
        self.cfg["discord_alert_fsr"] = bool(self.discord_alert_fsr_var.get())
        self.cfg["ai_enabled"] = bool(self.ai_enabled_var.get())
        self.cfg["ai_provider"] = (self.ai_provider_var.get() or "gemini").strip().lower()
        self.cfg["ai_model"] = (self.ai_model_var.get() or "").strip()
        self.cfg["ai_base_url"] = (self.ai_base_url_var.get() or "").strip()
        self.cfg["ai_api_key"] = (self.ai_api_key_var.get() or "").strip()
        self.cfg["auto_calibrate_on_start"] = bool(self.ai_autocalib_on_start_var.get())
        self.cfg["ai_autocalib_on_start"] = bool(self.ai_autocalib_on_start_var.get())
        self.cfg["voice_enabled"] = bool(self.voice_enabled_var.get())
        self.cfg["voice_name"] = (self.voice_name_var.get() or "es-MX-DaliaNeural").strip()
        self.cfg["voice_stt_provider"] = (self.voice_stt_provider_var.get() or "auto").strip().lower()
        self.cfg["voice_stt_api_key"] = (self.voice_stt_api_key_var.get() or "").strip()
        self.cfg["telegram_bot_token"] = (self.telegram_bot_token_var.get() or "").strip()
        self.cfg["telegram_chat_id"] = (self.telegram_chat_id_var.get() or "").strip()
        self.cfg["voice_alerts_telegram"] = bool(self.voice_alerts_telegram_var.get())
        self.cfg["voice_alerts_discord"] = bool(self.voice_alerts_discord_var.get())
        self.cfg["cloud_hub_enabled"] = bool(self.cloud_hub_enabled_var.get())
        self.cfg["cloud_hub_email"] = (self.cloud_hub_email_var.get() or "").strip()
        self.cfg["cloud_hub_password"] = self.cloud_hub_password_var.get() or ""
        self.cfg["ui_theme"] = self._get_theme_name()
        self._sync_ai_supervisor_config()
        self._sync_discord_bot_state()
        self._sync_voice_agent_state()
        self._sync_cloud_hub_state()
        if self._watchdog_enabled_cache:
            self._ensure_watchdog_running()
        try:
            with open(LIVE_CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=2, ensure_ascii=False)
        except Exception as e:
            self.set_status(f"Error al guardar config: {e}", "#F8312F")

    def log_event(self, message):
        try:
            if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 512000:
                with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
                    tail = f.read()[-200000:]
                with open(LOG_PATH, "w", encoding="utf-8") as f:
                    f.write(tail)
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"[{ts}] {message}\n")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Thread-safe UI Queue & Global Start/Stop Hotkey (Tecla 0)
    # ------------------------------------------------------------------
    def start_ui_queue_pump(self):
        self.drain_ui_queue()
        try:
            self.root.after(60, self.start_ui_queue_pump)
        except (RuntimeError, tk.TclError):
            pass

    def drain_ui_queue(self):
        while True:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except (RuntimeError, tk.TclError):
                pass

    def _safe_ui(self, fn):
        try:
            if threading.current_thread() is threading.main_thread():
                fn()
            else:
                self._ui_queue.put(fn)
        except (RuntimeError, tk.TclError):
            pass

    def set_status(self, text, color="#8A99AD"):
        self._safe_ui(lambda: self.status_lbl.config(text=text, fg=color) if hasattr(self, "status_lbl") else None)

    def _copy_to_clipboard(self, text):
        self._internal_clipboard_text = text
        pyperclip.copy(text)

    def _request_stop(self, reason, status_msg=None, color="#FFB74D"):
        """Centraliza cualquier solicitud de parada guardando el motivo real (usuario vs automático)."""
        self._stop_reason = str(reason or "unknown")
        self._stop_status_msg = str(status_msg or "")
        self.stop_requested = True
        self._unlock_mouse()
        if status_msg:
            self.set_status(status_msg, color)

    def _emit_stop_status(self):
        reason = getattr(self, "_stop_reason", None)
        msg = getattr(self, "_stop_status_msg", "") or ""
        if reason in (None, "user_button", "user_key0"):
            self.set_status("🛑 Automatización detenida por el usuario.", "#FFB74D")
        else:
            shown = msg or f"🛑 Ronda detenida automáticamente ({reason})."
            self.set_status(shown, "#F87171")
            self.log_event(f"🛑 Ronda detenida ({reason}): {shown}")

    def start_emergency_hotkey_watcher(self):
        """Escucha la tecla global 0 (fila superior 0x30 o numpad 0x60) para iniciar o detener."""
        def hotkey_loop():
            VK_0 = 0x30
            VK_NUMPAD0 = 0x60
            VK_SHIFT = 0x10
            VK_CONTROL = 0x11
            VK_MENU = 0x12
            was_down = False
            while True:
                time.sleep(0.08)
                try:
                    if not hasattr(ctypes, "windll"):
                        continue
                    if time.time() < getattr(self, "_suppress_hotkey_until", 0.0):
                        was_down = False
                        continue
                    user32 = ctypes.windll.user32
                    # Ignorar combinaciones con Shift/Ctrl/Alt (ej. Shift+0 = '=')
                    if (
                        (user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                        or (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                        or (user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                    ):
                        was_down = False
                        continue
                    is_down = bool((user32.GetAsyncKeyState(VK_0) & 0x8000) or (user32.GetAsyncKeyState(VK_NUMPAD0) & 0x8000))
                    if is_down and not was_down:
                        was_down = True
                        if self.is_running and not self.stop_requested:
                            def _maybe_stop():
                                focused = self.root.focus_get()
                                if isinstance(focused, (tk.Entry, tk.Text)):
                                    return
                                if self.is_running and not self.stop_requested:
                                    self._request_stop("user_key0", "🛑 Detenido con tecla 0.", "#F8312F")
                                    self.log_event("Parada activada con tecla 0.")
                            self._safe_ui(_maybe_stop)
                        elif not self.is_running:
                            def _maybe_start():
                                focused = self.root.focus_get()
                                if isinstance(focused, (tk.Entry, tk.Text)):
                                    return
                                if not self.is_running:
                                    self.toggle_run()
                            self._safe_ui(_maybe_start)
                        time.sleep(0.45)
                    elif not is_down:
                        was_down = False
                except Exception:
                    pass

        threading.Thread(target=hotkey_loop, daemon=True).start()

    # ------------------------------------------------------------------
    # UI Layout (Obsidian Minimalist Dark)
    # ------------------------------------------------------------------
    def _apply_app_icon(self):
        """Aplica el logo oficial de la aplicación a la barra de título, barra de tareas y ventanas hijas."""
        try:
            if hasattr(ctypes, "windll"):
                try:
                    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MaxiVStudio.Soni3Laws")
                except Exception:
                    pass
            if os.path.exists(APP_LOGO_ICO):
                try:
                    self.root.iconbitmap(default=APP_LOGO_ICO)
                except Exception:
                    try:
                        self.root.iconbitmap(APP_LOGO_ICO)
                    except Exception:
                        pass
            icon_png_src = APP_ICON_PNG if os.path.exists(APP_ICON_PNG) else APP_LOGO_PNG
            if ImageTk is not None and os.path.exists(icon_png_src):
                icon_im = Image.open(icon_png_src).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
                self._app_icon_photo = ImageTk.PhotoImage(icon_im)
                self.root.iconphoto(True, self._app_icon_photo)
        except Exception:
            pass

    def _load_ui_status_icons(self):
        """Carga en memoria los íconos oficiales FSR (juego) y calavera (fallo de mapa) con fallback seguro."""
        self._fsr_icon_16 = None
        self._fsr_icon_20 = None
        self._skull_icon_18 = None
        if ImageTk is None:
            return
        try:
            if os.path.exists(FSR_LOGO_PNG):
                fsr_im = Image.open(FSR_LOGO_PNG).convert("RGBA")
                self._fsr_icon_16 = ImageTk.PhotoImage(fsr_im.resize((16, 16), Image.Resampling.LANCZOS))
                self._fsr_icon_20 = ImageTk.PhotoImage(fsr_im.resize((20, 20), Image.Resampling.LANCZOS))
        except Exception:
            self._fsr_icon_16 = None
            self._fsr_icon_20 = None
        try:
            if os.path.exists(SKULL_ICON_PNG):
                sk_im = Image.open(SKULL_ICON_PNG).convert("RGBA")
                self._skull_icon_18 = ImageTk.PhotoImage(sk_im.resize((18, 18), Image.Resampling.LANCZOS))
        except Exception:
            self._skull_icon_18 = None

    def _get_theme_name(self):
        try:
            v = (self.ui_theme_var.get() or "dark").strip().lower()
            return "light" if v == "light" else "dark"
        except Exception:
            return "dark"

    def toggle_ui_theme(self):
        """Cambia en vivo entre tema oscuro (Ember Slate) y tema claro sin afectar la lógica ni la ronda."""
        new_theme = "light" if self._get_theme_name() == "dark" else "dark"
        self.ui_theme_var.set(new_theme)
        self.save_config()

        prev_tab = getattr(self, "_active_tab", "live")
        saved_texts = {}
        for attr in ("status_lbl", "bridge_lbl", "preview_lbl", "discord_status_lbl"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    saved_texts[attr] = (w.cget("text"), w.cget("fg"))
                except Exception:
                    pass

        for child in self.root.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass

        T = UI_THEMES[new_theme]
        self.root.configure(bg=T["BG"])
        self.setup_ui()
        self._apply_dark_titlebar()
        self._switch_tab(prev_tab)
        self._set_run_button_state(self.is_running)
        self.refresh_calibration_badge()
        self.update_memory_badge()
        self.refresh_treeview()
        self._update_worker_combo_values(self._bridge_payload)
        self._update_live_pills_ui()
        self._refresh_fsr_banner_ui()
        self._refresh_metrics_ui()
        self._refresh_memory_ui()

        for attr, (txt, _old_fg) in saved_texts.items():
            w = getattr(self, attr, None)
            if w is not None and txt:
                try:
                    w.config(text=txt)
                except Exception:
                    pass
        lbl_mode = "Claro" if new_theme == "light" else "Oscuro"
        self.set_status(f"Tema cambiado a {lbl_mode}.", T["ACCENT"])

    def _apply_dark_titlebar(self):
        """Sincroniza la barra de título nativa de Windows 10/11 con el tema oscuro o claro."""
        try:
            if not hasattr(ctypes, "windll"):
                return
            T = UI_THEMES[self._get_theme_name()]
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            dark = ctypes.c_int(int(T["DWM_DARK"]))
            try:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
            except Exception:
                pass
            caption = ctypes.c_int(int(T["DWM_CAPTION"]))
            try:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
            except Exception:
                pass
        except Exception:
            pass

    @staticmethod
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

    def _animate_bg(self, widget, target_hex, steps=5, interval_ms=16):
        """Transición suave de color de fondo para hover/estado (0% CPU en reposo)."""
        if widget is None:
            return
        try:
            prev_job = getattr(widget, "_anim_bg_job", None)
            if prev_job is not None:
                try:
                    widget.after_cancel(prev_job)
                except Exception:
                    pass
                widget._anim_bg_job = None
            start_hex = str(widget.cget("bg") or target_hex)
            if not start_hex.startswith("#") or len(start_hex) != 7 or start_hex.lower() == str(target_hex).lower():
                widget.config(bg=target_hex)
                return

            def _step(i):
                try:
                    if not widget.winfo_exists():
                        return
                    t = 1.0 - ((1.0 - (i / float(steps))) ** 2)
                    widget.config(bg=self._lerp_hex(start_hex, target_hex, t))
                    if i < steps:
                        widget._anim_bg_job = widget.after(interval_ms, lambda: _step(i + 1))
                    else:
                        widget._anim_bg_job = None
                except (RuntimeError, tk.TclError):
                    pass

            _step(1)
        except (RuntimeError, tk.TclError):
            pass

    def _make_btn(
        self, parent, text, command,
        bg="#19202D", fg="#E2E8F0", hover_bg="#232D3F", border="#2B364A",
        font=("Segoe UI", 8, "bold"), padx=10, pady=4,
    ):
        """Botón plano moderno con borde hairline 1px y transición hover suave."""
        wrap = tk.Frame(parent, bg=border, bd=0, highlightthickness=0)
        btn = tk.Button(
            wrap, text=text, command=command,
            font=font, bg=bg, fg=fg,
            activebackground=hover_bg, activeforeground=fg,
            bd=0, relief="flat", cursor="hand2",
            padx=padx, pady=pady, highlightthickness=0,
        )
        btn.pack(fill="both", expand=True, padx=1, pady=1)

        def _on_enter(_e):
            if btn.cget("state") != "disabled":
                self._animate_bg(btn, hover_bg)

        def _on_leave(_e):
            self._animate_bg(btn, bg)

        btn.bind("<Enter>", _on_enter)
        btn.bind("<Leave>", _on_leave)
        return wrap, btn

    def _bind_tooltip(self, widget, text):
        """Tooltip flotante discreto adaptado al tema activo (sin ensuciar la interfaz)."""
        if widget is None or not text:
            return
        state = {"job": None, "win": None}

        def _hide(_e=None):
            if state["job"] is not None:
                try:
                    widget.after_cancel(state["job"])
                except Exception:
                    pass
                state["job"] = None
            if state["win"] is not None:
                try:
                    state["win"].destroy()
                except Exception:
                    pass
                state["win"] = None

        def _show():
            state["job"] = None
            try:
                if not widget.winfo_exists() or state["win"] is not None:
                    return
                T = getattr(self, "_ui_colors", UI_THEMES["dark"])
                tw = tk.Toplevel(widget)
                tw.wm_overrideredirect(True)
                try:
                    tw.attributes("-topmost", True)
                except Exception:
                    pass
                x = widget.winfo_rootx() + 4
                y = widget.winfo_rooty() + widget.winfo_height() + 5
                tw.wm_geometry(f"+{x}+{y}")
                lbl = tk.Label(
                    tw, text=text,
                    font=("Segoe UI", 7),
                    bg=T["CARD_ALT"], fg=T["TEXT"],
                    highlightbackground=T["BORDER_HI"], highlightthickness=1,
                    padx=8, pady=4,
                )
                lbl.pack()
                state["win"] = tw
            except (RuntimeError, tk.TclError):
                pass

        def _on_enter(_e=None):
            _hide()
            try:
                state["job"] = widget.after(380, _show)
            except Exception:
                pass

        widget.bind("<Enter>", _on_enter, add="+")
        widget.bind("<Leave>", _hide, add="+")
        widget.bind("<ButtonPress>", _hide, add="+")

    def _refresh_stop_after_round_btn(self):
        btn = getattr(self, "btn_stop_round", None)
        wrap = getattr(self, "_btn_stop_round_wrap", None)
        if btn is None:
            return
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        armed = bool(getattr(self, "_stop_after_round", False))
        try:
            if armed:
                btn.config(text="⏳ Fin de ronda", bg=T["AMBER_BG"], fg=T["AMBER_FG"], activebackground=T["BTN_HOVER"])
                if wrap is not None:
                    wrap.config(bg=T["AMBER_BD"])
            else:
                btn.config(text="Fin de ronda", bg=T["BTN_BG"], fg=T["BTN_FG"], activebackground=T["BTN_HOVER"])
                if wrap is not None:
                    wrap.config(bg=T["BTN_BD"])
        except Exception:
            pass

    def toggle_stop_after_round(self):
        if not self.is_running:
            self.set_status("ℹ️ Inicia una ronda primero para programar parada al finalizar.", "#60A5FA")
            return
        self._stop_after_round = not bool(getattr(self, "_stop_after_round", False))
        self._refresh_stop_after_round_btn()
        if self._stop_after_round:
            msg = "⏳ Parada limpia programada: terminará la ronda, volverá a ciudad y se detendrá."
            self.log_event(msg)
            self.set_status(msg, "#E8C476")
        else:
            msg = "🔄 Parada al final de ronda cancelada — continuará repitiendo."
            self.log_event(msg)
            self.set_status(msg, "#34D399")

    def _save_all_settings_ui(self):
        self.save_config()
        self._sync_discord_bot_state()
        if hasattr(self, "_update_ai_status_label"):
            self._update_ai_status_label()
        if hasattr(self, "_update_voice_status_label"):
            self._update_voice_status_label()
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        self.set_status("✅ Todos los ajustes guardados.", T["OK_FG"])

    def _build_maxiv_credit(self, parent, variant=None):
        """Distintivo oficial 'Desarrollado por MaxiV Studio' (light o dark, texto real + logo SVG en Canvas)."""
        is_dark = (self._get_theme_name() == "dark") if variant is None else (variant == "dark")
        pill_bg = "#161D28" if is_dark else "#FFFFFF"
        pill_bd = "#2B384A" if is_dark else "#CBD5E1"
        sub_fg = "#94A3B8" if is_dark else "#64748B"
        brand_fg = "#FFFFFF" if is_dark else "#1D1D1F"
        pill = tk.Frame(
            parent, bg=pill_bg,
            highlightbackground=pill_bd, highlightthickness=1,
            bd=0, padx=9, pady=3,
        )
        tk.Label(
            pill, text="Desarrollado por", font=("Segoe UI", 7),
            fg=sub_fg, bg=pill_bg, bd=0, padx=0,
        ).pack(side="left", padx=(0, 6))

        cv = tk.Canvas(pill, width=18, height=18, bg=pill_bg, highlightthickness=0, bd=0)
        cv.pack(side="left", padx=(0, 5))
        s = 18.0 / 40.0
        # Rectángulo redondeado #161618 con borde sutil blanco (aproximación fiel a rx=10.5)
        r_px = 10.5 * s
        x0, y0, x1, y1 = 1.5 * s, 1.5 * s, 38.5 * s, 38.5 * s
        cv.create_rectangle(x0 + r_px, y0, x1 - r_px, y1, fill="#161618", outline="")
        cv.create_rectangle(x0, y0 + r_px, x1, y1 - r_px, fill="#161618", outline="")
        for ax, ay, start in ((x0, y0, 90), (x1 - 2 * r_px, y0, 0), (x1 - 2 * r_px, y1 - 2 * r_px, 270), (x0, y1 - 2 * r_px, 180)):
            cv.create_arc(ax, ay, ax + 2 * r_px, ay + 2 * r_px, start=start, extent=90, fill="#161618", outline="#474B54", style="pieslice", width=1)
        cv.create_rectangle(x0 + r_px - 0.5, y0 + 0.8, x1 - r_px + 0.5, y1 - 0.8, fill="#161618", outline="")
        cv.create_rectangle(x0 + 0.8, y0 + r_px - 0.5, x1 - 0.8, y1 - r_px + 0.5, fill="#161618", outline="")
        cv.create_line(x0 + r_px, y0, x1 - r_px, y0, fill="#474B54", width=1)
        cv.create_line(x0 + r_px, y1, x1 - r_px, y1, fill="#474B54", width=1)
        cv.create_line(x0, y0 + r_px, x0, y1 - r_px, fill="#474B54", width=1)
        cv.create_line(x1, y0 + r_px, x1, y1 - r_px, fill="#474B54", width=1)
        cv.create_line(
            9.6*s, 28.4*s, 9.6*s, 11.6*s, 20*s, 19.2*s, 30.4*s, 11.6*s, 30.4*s, 28.4*s,
            fill="#F5F5F7", width=1.6, capstyle="round", joinstyle="round",
        )
        cv.create_line(
            14.3*s, 20*s, 20*s, 28.2*s, 25.7*s, 20*s,
            fill="#2997FF", width=1.6, capstyle="round", joinstyle="round",
        )

        # Texto real 'MaxiV Studio'
        tk.Label(pill, text="Maxi", font=("Segoe UI", 8, "bold"), fg=brand_fg, bg=pill_bg, bd=0, padx=0).pack(side="left")
        tk.Label(pill, text="V", font=("Segoe UI", 8, "bold"), fg="#0071E3", bg=pill_bg, bd=0, padx=0).pack(side="left")
        tk.Label(pill, text=" Studio", font=("Segoe UI", 8, "bold"), fg=brand_fg, bg=pill_bg, bd=0, padx=0).pack(side="left")
        return pill

    def _stop_run_pulse(self):
        job = getattr(self, "_run_pulse_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
            self._run_pulse_job = None

    def _start_run_pulse(self):
        self._stop_run_pulse()
        self._run_pulse_phase = 0.0

        def _tick():
            try:
                if not getattr(self, "is_running", False) or not hasattr(self, "_btn_run_wrap"):
                    self._run_pulse_job = None
                    return
                import math as _math
                self._run_pulse_phase += 0.45
                s = 0.5 + 0.5 * _math.sin(self._run_pulse_phase)
                T = getattr(self, "_ui_colors", UI_THEMES["dark"])
                c_wrap = self._lerp_hex(T["CTA_RUN_BD"], "#7F1D1D", s * 0.55)
                if self._btn_run_wrap.winfo_exists():
                    self._btn_run_wrap.config(bg=c_wrap)
                if hasattr(self, "live_state_badge") and self.live_state_badge.winfo_exists():
                    self.live_state_badge.config(highlightbackground=self._lerp_hex(T["EMERALD_BD"], T["EMERALD_FG"], s * 0.45))
                self._run_pulse_job = self.root.after(140, _tick)
            except (RuntimeError, tk.TclError):
                self._run_pulse_job = None

        self._run_pulse_job = self.root.after(140, _tick)

    def _set_run_button_state(self, running):
        """Actualiza el botón CTA principal respetando el tema activo y animación de pulso."""
        if not hasattr(self, "btn_run"):
            return
        T = UI_THEMES[self._get_theme_name()]
        if running:
            self._btn_run_idle = False
            self.btn_run.config(
                text="⏹  Detener Automatización",
                bg=T["CTA_RUN_BG"], fg=T["CTA_RUN_FG"],
                activebackground=T["CTA_RUN_HOVER"], activeforeground=T["CTA_RUN_FG"],
            )
            if hasattr(self, "_btn_run_wrap"):
                self._btn_run_wrap.config(bg=T["CTA_RUN_BD"])
            self._start_run_pulse()
        else:
            self._stop_run_pulse()
            self._btn_run_idle = True
            self.btn_run.config(
                text="▶  Iniciar Automatización",
                bg=T["CTA_IDLE_BG"], fg=T["CTA_IDLE_FG"],
                activebackground=T["CTA_IDLE_HOVER"], activeforeground=T["CTA_IDLE_FG"],
            )
            if hasattr(self, "_btn_run_wrap"):
                self._btn_run_wrap.config(bg=T["CTA_IDLE_BD"])

    def setup_ui(self):
        # Paleta dual: "Ember Slate Dark" (estilo mockup) / "Crisp Daylight Light"
        theme_name = self._get_theme_name()
        T = UI_THEMES[theme_name]
        BG = T["BG"]
        CARD = T["CARD"]
        CARD_ALT = T["CARD_ALT"]
        BORDER = T["BORDER"]
        DIVIDER = T["DIVIDER"]
        INPUT_BG = T["INPUT_BG"]
        INPUT_BD = T["INPUT_BD"]
        TEXT = T["TEXT"]
        SEC = T["SEC"]
        MUTED = T["MUTED"]
        ACCENT = T["ACCENT"]
        self._ui_colors = T
        self._load_ui_status_icons()

        # Estilos ttk modernos (Treeview + Scrollbar + Combobox)
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Live.Treeview",
            background=CARD, foreground=TEXT, fieldbackground=CARD,
            rowheight=32, borderwidth=0, relief="flat", font=("Segoe UI", 9),
        )
        style.layout("Live.Treeview", [("Live.Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "Live.Treeview.Heading",
            background=T["HEADING_BG"], foreground=SEC, relief="flat",
            borderwidth=0, padding=(8, 7), font=("Segoe UI", 8, "bold"),
        )
        style.map(
            "Live.Treeview.Heading",
            background=[("active", T["HEADING_HOVER"])],
            foreground=[("active", TEXT)],
        )
        style.map(
            "Live.Treeview",
            background=[("selected", T["SELECT_BG"])],
            foreground=[("selected", T["SELECT_FG"])],
        )
        style.configure(
            "Live.Vertical.TScrollbar",
            troughcolor=CARD, background=T["SCROLL_BG"],
            bordercolor=CARD, arrowcolor=MUTED,
            darkcolor=T["SCROLL_BG"], lightcolor=T["SCROLL_BG"],
            gripcount=0, width=9, relief="flat",
        )
        style.map("Live.Vertical.TScrollbar", background=[("active", T["SCROLL_HOVER"])])
        style.configure(
            "Live.TCombobox",
            fieldbackground=INPUT_BG, background=CARD_ALT, foreground=TEXT,
            arrowcolor=SEC, bordercolor=INPUT_BD, lightcolor=INPUT_BD, darkcolor=INPUT_BD,
            padding=(5, 2),
        )
        style.map(
            "Live.TCombobox",
            fieldbackground=[("readonly", INPUT_BG), ("focus", INPUT_BG)],
            foreground=[("readonly", TEXT), ("focus", TEXT)],
            bordercolor=[("focus", ACCENT)],
        )
        try:
            self.root.option_add("*TCombobox*Listbox.background", CARD_ALT)
            self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
            self.root.option_add("*TCombobox*Listbox.selectBackground", T["SELECT_BG"])
            self.root.option_add("*TCombobox*Listbox.selectForeground", T["SELECT_FG"])
        except Exception:
            pass

        # ── 1. Header Ember Slate + Botón Claro/Oscuro ──────────────────
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=16, pady=(12, 8))

        title_grp = tk.Frame(header, bg=BG)
        title_grp.pack(side="left")
        if ImageTk is not None and os.path.exists(APP_LOGO_PNG):
            try:
                hdr_im = Image.open(APP_LOGO_PNG).convert("RGBA").resize((36, 36), Image.Resampling.LANCZOS)
                self._header_logo_photo = ImageTk.PhotoImage(hdr_im)
                tk.Label(title_grp, image=self._header_logo_photo, bg=BG, bd=0).pack(side="left", padx=(0, 9))
            except Exception:
                self._header_logo_photo = None
        tk.Label(
            title_grp, text="Soni3Laws", font=("Segoe UI", 16, "bold"),
            fg=T["BRAND"], bg=BG,
        ).pack(side="left")
        tk.Label(
            title_grp, text=f"v{APP_VERSION}", font=("Segoe UI", 8),
            fg=MUTED, bg=BG,
        ).pack(side="left", padx=(8, 0), pady=(4, 0))
        self.live_state_badge = tk.Label(
            title_grp, text="● LISTO", font=("Segoe UI", 7, "bold"),
            fg=T["IDLE_PILL_FG"], bg=T["IDLE_PILL_BG"], padx=8, pady=2,
            highlightbackground=T["IDLE_PILL_BD"], highlightthickness=1,
        )
        self.live_state_badge.pack(side="left", padx=(9, 0), pady=(3, 0))

        chk_pin = tk.Checkbutton(
            header, text="Fijar", variable=self.always_top_var,
            command=lambda: self.root.attributes("-topmost", self.always_top_var.get()),
            bg=BG, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=BG, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0,
        )
        chk_pin.pack(side="right")
        self._bind_tooltip(chk_pin, "Mantener la ventana siempre encima del juego")

        theme_lbl = "☀ Claro" if theme_name == "dark" else "🌙 Oscuro"
        self._btn_theme_wrap, self.btn_theme = self._make_btn(
            header, theme_lbl, self.toggle_ui_theme,
            bg=T["AMBER_BG"] if theme_name == "dark" else T["BTN_BG"],
            fg=T["AMBER_FG"] if theme_name == "dark" else T["BTN_FG"],
            hover_bg=T["BTN_HOVER"],
            border=T["AMBER_BD"] if theme_name == "dark" else T["BTN_BD"],
            font=("Segoe UI", 7, "bold"), padx=8, pady=3,
        )
        self._btn_theme_wrap.pack(side="right", padx=(0, 8))

        self._btn_update_wrap, self.btn_update = self._make_btn(
            header, "Actualizar", lambda: self.check_and_prompt_update(manual=True),
            bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"],
            font=("Segoe UI", 7, "bold"), padx=8, pady=3,
        )
        self._btn_update_wrap.pack(side="right", padx=(0, 5))
        self.btn_update.bind("<Button-3>", lambda _e: self.configure_update_source())
        self._bind_tooltip(self.btn_update, "Buscar actualizaciones (clic derecho: configurar fuente)")

        if CV_VISION:
            self._btn_radar_wrap, self.btn_radar = self._make_btn(
                header, "Radar", self.open_cv_radar_window,
                bg=T["BLUE_PILL_BG"], fg=T["BLUE_PILL_FG"], hover_bg=T["BTN_HOVER"], border=T["BLUE_PILL_BD"],
                font=("Segoe UI", 7, "bold"), padx=8, pady=3,
            )
            self._bind_tooltip(self.btn_radar, "Abrir vista de radar visual OpenCV en tiempo real")
        else:
            self._btn_radar_wrap, self.btn_radar = self._make_btn(
                header, "Instalar CV", self.install_opencv_and_restart,
                bg=T["AMBER_BG"], fg=T["AMBER_FG"], hover_bg=T["BTN_HOVER"], border=T["AMBER_BD"],
                font=("Segoe UI", 7, "bold"), padx=8, pady=3,
            )
        self._btn_radar_wrap.pack(side="right", padx=(0, 5))

        # ── 2. Barra segmentada de 4 pestañas con indicador deslizante dorado ──
        tab_bar = tk.Frame(
            self.root, bg=T["TAB_BG"],
            highlightbackground=BORDER, highlightthickness=1,
            padx=3, pady=3,
        )
        tab_bar.pack(fill="x", padx=16, pady=(0, 9))
        tab_row_inner = tk.Frame(tab_bar, bg=T["TAB_BG"])
        tab_row_inner.pack(fill="x")
        self._tab_btns = {}
        self._tab_wraps = {}
        self._tab_order = ["live", "metrics", "memory", "security"]
        for tid, tlabel in (
            ("live", "⚡ En Vivo"),
            ("metrics", "📊 Métricas"),
            ("memory", "🧠 Memoria"),
            ("security", "⚙ Ajustes"),
        ):
            twrap = tk.Frame(tab_row_inner, bg=T["TAB_BG"])
            twrap.pack(side="left", fill="x", expand=True, padx=1)
            tb = tk.Button(
                twrap, text=tlabel,
                command=lambda t=tid: self._switch_tab(t),
                font=("Segoe UI", 8, "bold"),
                bg=T["TAB_ACTIVE_BG"] if tid == "live" else T["TAB_BG"],
                fg=TEXT if tid == "live" else MUTED,
                activebackground=T["TAB_ACTIVE_BG"], activeforeground=TEXT,
                relief="flat", bd=0, highlightthickness=0,
                cursor="hand2", pady=6,
            )
            tb.pack(fill="x")
            self._tab_btns[tid] = tb
            self._tab_wraps[tid] = twrap

        self._tab_ind_canvas = tk.Canvas(tab_bar, height=3, bg=T["TAB_BG"], highlightthickness=0, bd=0)
        self._tab_ind_canvas.pack(fill="x", pady=(1, 0))
        self._tab_ind_rect = self._tab_ind_canvas.create_rectangle(0, 0, 120, 3, fill=ACCENT, outline="")
        self._tab_ind_anim_job = None

        def _sync_tab_ind(_e=None):
            self._position_tab_indicator(getattr(self, "_active_tab", "live"), animate=False)

        self._tab_ind_canvas.bind("<Configure>", _sync_tab_ind)

        # Contenedor central intercambiable
        self._tab_host = tk.Frame(self.root, bg=BG)
        self._tab_host.pack(fill="both", expand=True)

        self._tab_frames = {}
        for tid in ("live", "metrics", "memory", "security"):
            self._tab_frames[tid] = tk.Frame(self._tab_host, bg=BG)
        live_page = self._tab_frames["live"]
        live_page.pack(fill="both", expand=True)

        # ── TAB 1: ⚡ En Vivo ──────────────────────────────────────────
        status_strip = tk.Frame(
            live_page, bg=CARD,
            highlightbackground=BORDER, highlightthickness=1,
            padx=12, pady=9,
        )
        status_strip.pack(fill="x", padx=16, pady=(0, 8))

        hero_top = tk.Frame(status_strip, bg=CARD)
        hero_top.pack(fill="x")

        self.memory_lbl = tk.Label(
            hero_top,
            text="📍 Ubicación: Sin detectar",
            font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w", width=1,
        )
        self.memory_lbl.pack(side="left", fill="x", expand=True)

        self.calib_status_lbl = tk.Label(
            hero_top, text="● Verificando...",
            font=("Segoe UI", 7, "bold"), fg=T["AMBER_FG"], bg=T["AMBER_BG"],
            highlightbackground=T["AMBER_BD"], highlightthickness=1,
            padx=9, pady=2, anchor="e",
        )
        self.calib_status_lbl.pack(side="right", padx=(8, 0))

        # Barra de carga del ciclo (0..100% respecto al intervalo configurado)
        bar_row = tk.Frame(status_strip, bg=CARD)
        bar_row.pack(fill="x", pady=(7, 0))
        self.load_bar_canvas = tk.Canvas(bar_row, height=6, bg=T["TRACK_BG"], highlightthickness=0, bd=0)
        self.load_bar_canvas.pack(fill="x", expand=True)

        # Mini-barra de telemetría en vivo: FSR | Fam | Racha | Estimador de carga
        pills_row = tk.Frame(live_page, bg=BG)
        pills_row.pack(fill="x", padx=16, pady=(0, 8))

        self.fsr_state_pill = tk.Label(
            pills_row, text="● FSR: --",
            font=("Segoe UI", 7, "bold"), fg=T["IDLE_PILL_FG"], bg=T["IDLE_PILL_BG"],
            highlightbackground=T["IDLE_PILL_BD"], highlightthickness=1, padx=9, pady=3,
        )
        self.fsr_state_pill.pack(side="left", padx=(0, 6))

        self.fam_state_pill = tk.Label(
            pills_row, text="🐾 Fam: --",
            font=("Segoe UI", 7, "bold"), fg=T["IDLE_PILL_FG"], bg=T["CARD"],
            highlightbackground=BORDER, highlightthickness=1, padx=9, pady=3,
        )
        self.fam_state_pill.pack(side="left", padx=(0, 6))

        self.streak_pill = tk.Label(
            pills_row, text="✨ Racha: 0",
            font=("Segoe UI", 7, "bold"), fg=T["IDLE_PILL_FG"], bg=T["CARD"],
            highlightbackground=BORDER, highlightthickness=1, padx=9, pady=3,
        )
        self.streak_pill.pack(side="left", padx=(0, 6))

        self.load_est_lbl = tk.Label(
            pills_row, text="⏱ Carga: -- / 8:30",
            font=("Segoe UI", 7, "bold"), fg=T["BLUE_PILL_FG"], bg=T["BLUE_PILL_BG"],
            highlightbackground=T["BLUE_PILL_BD"], highlightthickness=1, padx=9, pady=3, anchor="e",
        )
        self.load_est_lbl.pack(side="right")

        # ── Tarjeta compacta Web Bridge y FSR ──────────────────────────
        ctrl_card = tk.Frame(
            live_page, bg=CARD,
            highlightbackground=BORDER, highlightthickness=1,
            padx=12, pady=10,
        )
        ctrl_card.pack(fill="x", padx=16, pady=(0, 8))

        row1 = tk.Frame(ctrl_card, bg=CARD)
        row1.pack(fill="x")

        self.bridge_lbl = tk.Label(
            row1,
            text="● Web Bridge · Esperando conexión",
            font=("Segoe UI", 8, "bold"), fg=SEC, bg=CARD, anchor="w",
        )
        self.bridge_lbl.pack(side="left", fill="x", expand=True)

        btn_scan_w, btn_scan = self._make_btn(
            row1, "Escanear", self.trigger_preview_scan,
            bg=T["BLUE_BG"], fg=T["BLUE_FG"], hover_bg=T["BLUE_HOVER"], border=T["BLUE_BD"],
            font=("Segoe UI", 8, "bold"), padx=11, pady=3,
        )
        btn_scan_w.pack(side="right", padx=(8, 0))
        self._bind_tooltip(btn_scan, "Leer nuevamente la tabla web de mapas ahora")

        self.worker_combo = ttk.Combobox(
            row1, textvariable=self.worker_filter_var, values=("Auto",),
            width=12, font=("Segoe UI", 8, "bold"), style="Live.TCombobox",
        )
        self.worker_combo.pack(side="right", padx=(5, 0))
        self.worker_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_worker_filter_changed())
        self.worker_combo.bind("<Return>", lambda _e: self._on_worker_filter_changed())
        self.worker_combo.bind("<FocusOut>", lambda _e: self._on_worker_filter_changed(only_if_changed=True))
        tk.Label(row1, text="Cuenta", font=("Segoe UI", 8), fg=MUTED, bg=CARD).pack(side="right")

        tk.Frame(ctrl_card, bg=DIVIDER, height=1).pack(fill="x", pady=8)

        row_fsr = tk.Frame(ctrl_card, bg=CARD)
        row_fsr.pack(fill="x")
        self.fsr_icon_lbl = tk.Label(row_fsr, bg=CARD, bd=0)
        self.fsr_lbl = tk.Label(
            row_fsr,
            text="🔥 FSR: Sin solicitudes activas",
            font=("Segoe UI", 8), fg=MUTED, bg=CARD, anchor="w", width=1,
        )
        self.fsr_lbl.pack(side="left", fill="x", expand=True)
        tk.Checkbutton(
            row_fsr, text="Auto FSR", variable=self.auto_fsr_var,
            bg=CARD, fg=T["FSR_FG"], selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=T["FSR_FG"],
            font=("Segoe UI", 8, "bold"), cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="right", padx=(6, 0))

        # ── Tarjeta principal de Mapas en Vivo ─────────────────────────
        table_card = tk.Frame(
            live_page, bg=CARD,
            highlightbackground=BORDER, highlightthickness=1,
        )
        table_card.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        thdr = tk.Frame(table_card, bg=CARD, padx=12, pady=8)
        thdr.pack(fill="x")
        tk.Label(thdr, text="Mapas en vivo", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        self.live_progress_lbl = tk.Label(
            thdr, text="(0/0)", font=("Segoe UI", 7, "bold"),
            fg=T["BLUE_PILL_FG"], bg=T["BLUE_PILL_BG"], padx=7, pady=1,
            highlightbackground=T["BLUE_PILL_BD"], highlightthickness=1,
        )
        self.live_progress_lbl.pack(side="left", padx=(8, 0))
        self.preview_lbl = tk.Label(
            thdr, text="Esperando datos de la tabla web…",
            font=("Segoe UI", 8, "bold"), fg=MUTED, bg=CARD, anchor="e", width=1,
        )
        self.preview_lbl.pack(side="right", fill="x", expand=True, padx=(10, 0))

        tk.Frame(table_card, bg=DIVIDER, height=1).pack(fill="x")

        tc = tk.Frame(table_card, bg=CARD)
        tc.pack(fill="both", expand=True, padx=1)

        self.tree = LiveMapTableCanvas(tc, theme=T)
        self.tree.pack(fill="both", expand=True)

        tk.Frame(table_card, bg=DIVIDER, height=1).pack(fill="x")

        tbtns = tk.Frame(table_card, bg=CARD, padx=10, pady=8)
        tbtns.pack(fill="x")

        btn_reset_w, btn_reset = self._make_btn(
            tbtns, "Reset", self.reset_entries,
            bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"],
            font=("Segoe UI", 8, "bold"), padx=12, pady=3,
        )
        btn_reset_w.pack(side="left")
        self._bind_tooltip(btn_reset, "Limpiar la lista de mapas y estados de la ronda")

        btn_test_w, btn_test = self._make_btn(
            tbtns, "Probar mapa", self.test_selected_entry,
            bg=T["BLUE_BG"], fg=T["BLUE_FG"], hover_bg=T["BLUE_HOVER"], border=T["BLUE_BD"],
            font=("Segoe UI", 8, "bold"), padx=12, pady=3,
        )
        btn_test_w.pack(side="right")
        self._bind_tooltip(btn_test, "Ir al mapa seleccionado en la tabla para probar el teleport")

        # ── Controles rápidos de ejecución (Tab En Vivo) ───────────────
        ctrl = tk.Frame(live_page, bg=BG)
        ctrl.pack(fill="x", padx=16, pady=(0, 6))

        cyc_card = tk.Frame(ctrl, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=9)
        cyc_card.pack(fill="x", pady=(0, 8))

        cyc_row = tk.Frame(cyc_card, bg=CARD)
        cyc_row.pack(fill="x")

        tk.Checkbutton(
            cyc_row, text="Repetir cada", variable=self.auto_repeat_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="left")
        tk.Entry(
            cyc_row, textvariable=self.interval_minutes_var, width=5,
            font=("Segoe UI", 8, "bold"), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat", justify="center",
            highlightbackground=INPUT_BD, highlightcolor=ACCENT, highlightthickness=1,
        ).pack(side="left", padx=4, ipady=2)
        tk.Label(cyc_row, text="min", font=("Segoe UI", 8), fg=MUTED, bg=CARD).pack(side="left")

        btn_passive_w, btn_passive = self._make_btn(
            cyc_row, "Activar Pasiva", self.trigger_manual_passive_skill,
            bg=T["BLUE_PILL_BG"], fg=T["BLUE_PILL_FG"], hover_bg=T["BTN_HOVER"], border=T["BLUE_PILL_BD"],
            font=("Segoe UI", 8, "bold"), padx=9, pady=3,
        )
        btn_passive_w.pack(side="right")
        self._bind_tooltip(btn_passive, "Activar manualmente la skill pasiva (tecla configurada en Ajustes)")

        btn_fam_w, btn_fam = self._make_btn(
            cyc_row, "Recargar Fam", self.trigger_manual_familiar_recharge,
            bg=T["VIOLET_BG"], fg=T["VIOLET_FG"], hover_bg=T["VIOLET_HOVER"], border=T["VIOLET_BD"],
            font=("Segoe UI", 8, "bold"), padx=9, pady=3,
        )
        btn_fam_w.pack(side="right", padx=(0, 5))
        self._bind_tooltip(btn_fam, "Recargar e invocar familiares manualmente ahora")

        self._btn_stop_round_wrap, self.btn_stop_round = self._make_btn(
            cyc_row, "Fin de ronda", self.toggle_stop_after_round,
            bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"],
            font=("Segoe UI", 8, "bold"), padx=9, pady=3,
        )
        self._btn_stop_round_wrap.pack(side="right", padx=(0, 5))
        self._bind_tooltip(self.btn_stop_round, "Termina la ronda actual, vuelve a ciudad y se detiene solo")
        self._refresh_stop_after_round_btn()

        self._btn_run_idle = True
        self._btn_run_wrap = tk.Frame(ctrl, bg=T["CTA_IDLE_BD"], bd=0, highlightthickness=0)
        self._btn_run_wrap.pack(fill="x")
        self.btn_run = tk.Button(
            self._btn_run_wrap,
            text="▶  Iniciar Automatización",
            font=("Segoe UI", 10, "bold"),
            bg=T["CTA_IDLE_BG"], fg=T["CTA_IDLE_FG"],
            activebackground=T["CTA_IDLE_HOVER"], activeforeground=T["CTA_IDLE_FG"],
            relief="flat", bd=0, highlightthickness=0,
            cursor="hand2", pady=11, command=self.toggle_run,
        )
        self.btn_run.pack(fill="x", padx=1, pady=1)

        def _run_enter(_e):
            t_cur = self._ui_colors
            self._animate_bg(self.btn_run, t_cur["CTA_IDLE_HOVER"] if self._btn_run_idle else t_cur["CTA_RUN_HOVER"])

        def _run_leave(_e):
            t_cur = self._ui_colors
            self._animate_bg(self.btn_run, t_cur["CTA_IDLE_BG"] if self._btn_run_idle else t_cur["CTA_RUN_BG"])

        self.btn_run.bind("<Enter>", _run_enter)
        self.btn_run.bind("<Leave>", _run_leave)

        # Footer global (siempre visible en las 4 pestañas)
        footer = tk.Frame(self.root, bg=BG)
        footer.pack(fill="x", padx=16, pady=(3, 10))

        self.status_lbl = tk.Label(
            footer, text="Listo para iniciar.",
            font=("Segoe UI", 8), fg=T["STATUS_FG"], bg=BG, anchor="w", width=1,
        )
        self.status_lbl.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self._build_maxiv_credit(footer, variant=theme_name).pack(side="right")

        # ── TAB 2: 📊 Métricas ─────────────────────────────────────────
        self._build_metrics_tab(self._tab_frames["metrics"], BG, CARD, BORDER, DIVIDER, TEXT, SEC, MUTED)

        # ── TAB 3: 🧠 Memoria ──────────────────────────────────────────
        self._build_memory_tab(self._tab_frames["memory"], BG, CARD, BORDER, DIVIDER, INPUT_BG, INPUT_BD, TEXT, SEC, MUTED)

        # ── TAB 4: 🛡 Seguridad & Discord ─────────────────────────────
        self._build_security_discord_tab(self._tab_frames["security"], BG, CARD, BORDER, DIVIDER, INPUT_BG, INPUT_BD, TEXT, SEC, MUTED)
        self._refresh_fsr_banner_ui()

    def _position_tab_indicator(self, tab_id, animate=True):
        cvs = getattr(self, "_tab_ind_canvas", None)
        rect = getattr(self, "_tab_ind_rect", None)
        if cvs is None or rect is None:
            return
        try:
            if not cvs.winfo_exists():
                return
            w_total = int(cvs.winfo_width())
            if w_total <= 4:
                return
            twrap = getattr(self, "_tab_wraps", {}).get(tab_id)
            if twrap is not None and twrap.winfo_width() > 4:
                tx0 = float(twrap.winfo_x()) + 6.0
                tx1 = tx0 + max(12.0, float(twrap.winfo_width()) - 12.0)
            else:
                order = getattr(self, "_tab_order", ["live", "metrics", "memory", "security"])
                idx = order.index(tab_id) if tab_id in order else 0
                seg = w_total / float(max(1, len(order)))
                tx0 = idx * seg + 6.0
                tx1 = (idx + 1) * seg - 6.0

            prev_job = getattr(self, "_tab_ind_anim_job", None)
            if prev_job is not None:
                try:
                    cvs.after_cancel(prev_job)
                except Exception:
                    pass
                self._tab_ind_anim_job = None

            T = getattr(self, "_ui_colors", UI_THEMES["dark"])
            cvs.itemconfigure(rect, fill=T["ACCENT"])
            if not animate:
                cvs.coords(rect, tx0, 0, tx1, 3)
                return

            cur = cvs.coords(rect)
            cx0, cx1 = (float(cur[0]), float(cur[2])) if len(cur) == 4 else (tx0, tx1)
            steps = 8

            def _glide(i):
                try:
                    if not cvs.winfo_exists():
                        return
                    t = 1.0 - ((1.0 - (i / float(steps))) ** 3)
                    nx0 = cx0 + (tx0 - cx0) * t
                    nx1 = cx1 + (tx1 - cx1) * t
                    cvs.coords(rect, nx0, 0, nx1, 3)
                    if i < steps:
                        self._tab_ind_anim_job = cvs.after(16, lambda: _glide(i + 1))
                    else:
                        self._tab_ind_anim_job = None
                except (RuntimeError, tk.TclError):
                    pass

            _glide(1)
        except (RuntimeError, tk.TclError):
            pass

    def _switch_tab(self, tab_id):
        if tab_id not in getattr(self, "_tab_frames", {}):
            return
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        self._active_tab = tab_id
        for tid, frm in self._tab_frames.items():
            frm.pack_forget()
            btn = self._tab_btns.get(tid)
            if btn is not None:
                if tid == tab_id:
                    btn.config(fg=T["TEXT"])
                    self._animate_bg(btn, T["TAB_ACTIVE_BG"], steps=4, interval_ms=14)
                else:
                    btn.config(fg=T["MUTED"])
                    self._animate_bg(btn, T["TAB_BG"], steps=4, interval_ms=14)
        self._position_tab_indicator(tab_id, animate=True)
        self._tab_frames[tab_id].pack(fill="both", expand=True)
        if tab_id == "metrics":
            self._refresh_metrics_ui()
        elif tab_id == "memory":
            self._refresh_memory_ui()

    def _build_metrics_tab(self, parent, BG, CARD, BORDER, DIVIDER, TEXT, SEC, MUTED):
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        scroll_wrap = tk.Frame(parent, bg=BG)
        scroll_wrap.pack(fill="both", expand=True, padx=0, pady=0)

        m_canvas = tk.Canvas(scroll_wrap, bg=BG, highlightthickness=0, bd=0)
        self._metrics_canvas = m_canvas
        m_sb = ttk.Scrollbar(scroll_wrap, orient="vertical", command=m_canvas.yview, style="Live.Vertical.TScrollbar")
        m_canvas.configure(yscrollcommand=m_sb.set)
        m_canvas.pack(side="left", fill="both", expand=True)
        m_sb.pack(side="right", fill="y")

        inner = tk.Frame(m_canvas, bg=BG)
        win_id = m_canvas.create_window((0, 0), window=inner, anchor="nw")

        def _on_inner_cfg(_e):
            m_canvas.configure(scrollregion=m_canvas.bbox("all"))

        def _on_canvas_cfg(e):
            m_canvas.itemconfigure(win_id, width=e.width)

        inner.bind("<Configure>", _on_inner_cfg)
        m_canvas.bind("<Configure>", _on_canvas_cfg)

        if not getattr(self, "_metrics_wheel_bound", False):
            def _on_wheel(e):
                cur_tab = getattr(self, "_active_tab", "live")
                if cur_tab == "metrics":
                    cv = getattr(self, "_metrics_canvas", None)
                    if cv is None or not cv.winfo_exists():
                        return
                    w = e.widget
                    if hasattr(self, "metrics_tree") and (w is self.metrics_tree or str(w).startswith(str(self.metrics_tree))):
                        return
                elif cur_tab == "security":
                    cv = getattr(self, "_security_canvas", None)
                    if cv is None or not cv.winfo_exists():
                        return
                else:
                    return
                try:
                    cv.yview_scroll(int(-1 * (e.delta / 120)), "units")
                except Exception:
                    pass
            self.root.bind_all("<MouseWheel>", _on_wheel, add="+")
            self._metrics_wheel_bound = True

        # 8 Tarjetas KPI (4 columnas x 2 filas) con franja superior de acento
        kpi_grid = tk.Frame(inner, bg=BG)
        kpi_grid.pack(fill="x", padx=16, pady=(0, 8))
        for c in range(4):
            kpi_grid.columnconfigure(c, weight=1, uniform="kpi4")

        self._kpi_labels = {}
        ka = T["KPI_ACCENTS"]
        kpi_defs = [
            ("rounds", "RONDAS & RACHA", ka["rounds"]),
            ("channels", "ÉXITO CANALES", ka["channels"]),
            ("maps", "ÉXITO MAPAS", ka["maps"]),
            ("speed", "VELOCIDAD REAL", ka["speed"]),
            ("fsr", "FSR & FRENZY", ka["fsr"]),
            ("ocr", "PROTECCIÓN OCR", ka["ocr"]),
            ("incidents", "INCIDENTES", ka["incidents"]),
            ("session", "SESIÓN & HOY", ka["session"]),
        ]
        for idx, (key, title, accent) in enumerate(kpi_defs):
            r, c = divmod(idx, 4)
            outer = tk.Frame(kpi_grid, bg=BORDER, bd=0, highlightthickness=0)
            outer.grid(
                row=r, column=c, sticky="nsew",
                padx=(0 if c == 0 else 3, 0 if c == 3 else 3),
                pady=(0 if r == 0 else 6, 0),
            )
            tk.Frame(outer, bg=accent, height=2).pack(fill="x")
            card = tk.Frame(outer, bg=CARD, padx=8, pady=7)
            card.pack(fill="both", expand=True, padx=1, pady=(0, 1))
            tk.Label(card, text=title, font=("Segoe UI", 6, "bold"), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
            val_lbl = tk.Label(card, text="--", font=("Segoe UI", 10, "bold"), fg=accent, bg=CARD, anchor="w", width=1)
            val_lbl.pack(fill="x", pady=(2, 1))
            sub_lbl = tk.Label(card, text="Sin datos aún", font=("Segoe UI", 6), fg=SEC, bg=CARD, anchor="w", width=1)
            sub_lbl.pack(fill="x")
            self._kpi_labels[key] = (val_lbl, sub_lbl)

        # Gráfico de duración de las últimas 15 rondas
        chart_card = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        chart_card.pack(fill="x", padx=16, pady=(0, 8))
        chdr = tk.Frame(chart_card, bg=CARD)
        chdr.pack(fill="x", pady=(0, 5))
        tk.Label(chdr, text="Historial de rondas", font=("Segoe UI", 8, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        self._metrics_cap_lbl = tk.Label(chdr, text="Cap. 8m: --", font=("Segoe UI", 7, "bold"), fg=T["INFO_FG"], bg=CARD, anchor="e")
        self._metrics_cap_lbl.pack(side="right")
        self.metrics_chart_canvas = tk.Canvas(chart_card, height=84, bg=T["CHART_BG"], highlightthickness=1, highlightbackground=DIVIDER)
        self.metrics_chart_canvas.pack(fill="x")
        legend_row = tk.Frame(chart_card, bg=CARD)
        legend_row.pack(fill="x", pady=(4, 0))
        for dot_c, dot_txt in (("#10B981", "Limpia"), ("#F59E0B", "Con error/recup."), ("#EF4444", "Abortada"), (T["INFO_FG"], "Meta ciclo")):
            tk.Label(legend_row, text="●", font=("Segoe UI", 7), fg=dot_c, bg=CARD).pack(side="left")
            tk.Label(legend_row, text=f" {dot_txt}   ", font=("Segoe UI", 7), fg=MUTED, bg=CARD).pack(side="left")

        # Distribución de errores y soluciones automáticas (gráfico horizontal)
        echart_card = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        echart_card.pack(fill="x", padx=16, pady=(0, 8))
        echdr = tk.Frame(echart_card, bg=CARD)
        echdr.pack(fill="x", pady=(0, 5))
        tk.Label(echdr, text="Distribución de errores y soluciones", font=("Segoe UI", 8, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        self._metrics_res_rate_lbl = tk.Label(echdr, text="Resolución automática: 100%", font=("Segoe UI", 7, "bold"), fg=T["OK_FG"], bg=CARD, anchor="e")
        self._metrics_res_rate_lbl.pack(side="right")
        self.metrics_error_chart_canvas = tk.Canvas(echart_card, height=112, bg=T["CHART_BG"], highlightthickness=1, highlightbackground=DIVIDER)
        self.metrics_error_chart_canvas.pack(fill="x")
        e_legend = tk.Frame(echart_card, bg=CARD)
        e_legend.pack(fill="x", pady=(4, 0))
        for dot_c, dot_txt in (("#16A368", "Resuelto automáticamente"), ("#F59E0B", "Total / Pendiente")):
            tk.Label(e_legend, text="●", font=("Segoe UI", 7), fg=dot_c, bg=CARD).pack(side="left")
            tk.Label(e_legend, text=f" {dot_txt}   ", font=("Segoe UI", 7), fg=MUTED, bg=CARD).pack(side="left")

        # Auto-aprendizaje de errores (reglas activas que se aplican automáticamente)
        rcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        rcard.pack(fill="x", padx=16, pady=(0, 8))
        rhdr = tk.Frame(rcard, bg=CARD, padx=12, pady=7)
        rhdr.pack(fill="x")
        r_left = tk.Frame(rhdr, bg=CARD)
        r_left.pack(side="left", fill="x", expand=True)
        tk.Label(r_left, text="Auto-aprendizaje de errores (Reglas activas)", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x")
        tk.Label(r_left, text="Aprende automáticamente de fallos repetidos para ajustar tiempos, verificación y defensas.", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        r_right = tk.Frame(rhdr, bg=CARD)
        r_right.pack(side="right")
        self._metrics_rules_cnt_lbl = tk.Label(r_right, text="0 reglas activas", font=("Segoe UI", 7, "bold"), fg=T["ACCENT"], bg=CARD)
        self._metrics_rules_cnt_lbl.pack(side="left", padx=(0, 8))
        w_clr_r, _ = self._make_btn(r_right, "Limpiar reglas", self._clear_learned_rules_ui, bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"], font=("Segoe UI", 7, "bold"), padx=8, pady=2)
        w_clr_r.pack(side="left")

        tk.Frame(rcard, bg=DIVIDER, height=1).pack(fill="x")
        rtc = tk.Frame(rcard, bg=CARD)
        rtc.pack(fill="x", padx=1)
        rcols = ("target", "issue", "action", "prevented")
        self.metrics_rules_tree = ttk.Treeview(rtc, columns=rcols, show="headings", height=4, style="Live.Treeview")
        for col, lbl, w, anc in (
            ("target", "Objetivo", 140, "w"),
            ("issue", "Error repetido", 120, "w"),
            ("action", "Solución automática", 255, "w"),
            ("prevented", "Evitados", 62, "center"),
        ):
            self.metrics_rules_tree.heading(col, text=lbl, anchor=anc)
            self.metrics_rules_tree.column(col, width=w, anchor=anc, stretch=(col == "action"))
        self.metrics_rules_tree.tag_configure("rule", background=CARD, foreground=TEXT)
        self.metrics_rules_tree.tag_configure("empty", background=CARD, foreground=MUTED)
        self.metrics_rules_tree.pack(fill="x")

        # Registro cronológico de errores y soluciones aplicadas
        evcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        evcard.pack(fill="x", padx=16, pady=(0, 8))
        evhdr = tk.Frame(evcard, bg=CARD, padx=12, pady=7)
        evhdr.pack(fill="x")
        tk.Label(evhdr, text="Registro de errores y soluciones", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x")
        tk.Label(evhdr, text="Detalle en vivo de qué ocurrió en cada incidente y cómo lo resolvió Soni3Laws.", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")

        tk.Frame(evcard, bg=DIVIDER, height=1).pack(fill="x")
        evtc = tk.Frame(evcard, bg=CARD)
        evtc.pack(fill="x", padx=1)
        evcols = ("time", "event", "where", "solution", "state")
        self.metrics_events_tree = ttk.Treeview(evtc, columns=evcols, show="headings", height=5, style="Live.Treeview")
        for col, lbl, w, anc in (
            ("time", "Hora", 64, "center"),
            ("event", "Incidente", 118, "w"),
            ("where", "Mapa / CH", 138, "w"),
            ("solution", "Solución aplicada", 205, "w"),
            ("state", "Estado", 62, "center"),
        ):
            self.metrics_events_tree.heading(col, text=lbl, anchor=anc)
            self.metrics_events_tree.column(col, width=w, anchor=anc, stretch=(col == "solution"))
        self.metrics_events_tree.tag_configure("ok", background=CARD, foreground=T["OK_FG"])
        self.metrics_events_tree.tag_configure("warn", background=T["METRIC_WARN_BG"], foreground=T["METRIC_WARN_FG"])
        self.metrics_events_tree.tag_configure("empty", background=CARD, foreground=MUTED)
        evsb = ttk.Scrollbar(evtc, orient="vertical", command=self.metrics_events_tree.yview, style="Live.Vertical.TScrollbar")
        self.metrics_events_tree.configure(yscrollcommand=evsb.set)
        self.metrics_events_tree.pack(side="left", fill="x", expand=True)
        evsb.pack(side="right", fill="y")

        # Franja de canales con más fallos
        pch_card = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=6)
        pch_card.pack(fill="x", padx=16, pady=(0, 8))
        self._problem_ch_lbl = tk.Label(
            pch_card,
            text="✅ Sin fallos de canal registrados en esta sesión.",
            font=("Segoe UI", 7, "bold"), fg=T["OK_FG"], bg=CARD, anchor="w", width=1,
        )
        self._problem_ch_lbl.pack(fill="x")

        # Tabla por mapa
        mcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        mcard.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        mhdr = tk.Frame(mcard, bg=CARD, padx=12, pady=7)
        mhdr.pack(fill="x")
        tk.Label(mhdr, text="Rendimiento y fallos por mapa", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        self._metrics_util_lbl = tk.Label(mhdr, text="Uso activo: --%", font=("Segoe UI", 7), fg=SEC, bg=CARD, anchor="e")
        self._metrics_util_lbl.pack(side="right")

        tk.Frame(mcard, bg=DIVIDER, height=1).pack(fill="x")
        mtc = tk.Frame(mcard, bg=CARD)
        mtc.pack(fill="both", expand=True, padx=1)

        mcols = ("map", "visits", "ch_ok", "pct", "errors", "complaints", "fsr", "avg")
        self.metrics_tree = ttk.Treeview(mtc, columns=mcols, show="headings", height=7, style="Live.Treeview")
        for col, lbl, w, anc in (
            ("map", "Mapa", 175, "w"),
            ("visits", "Vis.", 42, "center"),
            ("ch_ok", "CH", 42, "center"),
            ("pct", "Éxito%", 54, "center"),
            ("errors", "Err", 38, "center"),
            ("complaints", "Alert.", 46, "center"),
            ("fsr", "FSR", 40, "center"),
            ("avg", "Prom.(s)", 62, "center"),
        ):
            self.metrics_tree.heading(col, text=lbl, anchor=anc)
            self.metrics_tree.column(col, width=w, anchor=anc, stretch=(col == "map"))
        self.metrics_tree.tag_configure("ok", background=CARD, foreground=TEXT)
        self.metrics_tree.tag_configure("warn", background=T["METRIC_WARN_BG"], foreground=T["METRIC_WARN_FG"])

        msb = ttk.Scrollbar(mtc, orient="vertical", command=self.metrics_tree.yview, style="Live.Vertical.TScrollbar")
        self.metrics_tree.configure(yscrollcommand=msb.set)
        self.metrics_tree.pack(side="left", fill="both", expand=True)
        msb.pack(side="right", fill="y")

        tk.Frame(mcard, bg=DIVIDER, height=1).pack(fill="x")
        mbar = tk.Frame(mcard, bg=CARD, padx=10, pady=8)
        mbar.pack(fill="x")

        w_cp, _ = self._make_btn(mbar, "Copiar", self.copy_metrics_report, bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"], font=("Segoe UI", 8, "bold"), padx=11, pady=3)
        w_cp.pack(side="left")
        w_csv, _ = self._make_btn(mbar, "Exportar CSV", self.export_metrics_csv, bg=T["TEAL_BTN_BG"], fg=T["TEAL_BTN_FG"], hover_bg=T["TEAL_BTN_HOVER"], border=T["TEAL_BTN_BD"], font=("Segoe UI", 8, "bold"), padx=10, pady=3)
        w_csv.pack(side="left", padx=(6, 0))
        w_dc, _ = self._make_btn(mbar, "Enviar a Discord", self.send_metrics_to_discord, bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"], hover_bg=T["INDIGO_BTN_HOVER"], border=T["INDIGO_BTN_BD"], font=("Segoe UI", 8, "bold"), padx=10, pady=3)
        w_dc.pack(side="left", padx=(6, 0))
        w_rs, _ = self._make_btn(mbar, "Reiniciar", self.reset_session_metrics, bg=T["RED_BTN_BG"], fg=T["RED_BTN_FG"], hover_bg=T["RED_BTN_HOVER"], border=T["RED_BTN_BD"], font=("Segoe UI", 8), padx=11, pady=3)
        w_rs.pack(side="right")

    def _build_memory_tab(self, parent, BG, CARD, BORDER, DIVIDER, INPUT_BG, INPUT_BD, TEXT, SEC, MUTED):
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        ka = T["KPI_ACCENTS"]
        krow = tk.Frame(parent, bg=BG)
        krow.pack(fill="x", padx=16, pady=(0, 8))
        for c in range(4):
            krow.columnconfigure(c, weight=1, uniform="memkpi")

        self._mem_kpi_labels = {}
        for idx, (key, title, accent) in enumerate((
            ("routes", "MAPAS EN RUTA", ka["speed"]),
            ("visual", "FIRMAS MINIMAPA", ka["ocr"]),
            ("prevented", "ERRORES EVITADOS", ka["channels"]),
            ("ocr_ok", "ACIERTOS OCR", ka["incidents"]),
        )):
            outer = tk.Frame(krow, bg=BORDER, bd=0, highlightthickness=0)
            outer.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 3, 0 if idx == 3 else 3))
            tk.Frame(outer, bg=accent, height=2).pack(fill="x")
            card = tk.Frame(outer, bg=CARD, padx=8, pady=7)
            card.pack(fill="both", expand=True, padx=1, pady=(0, 1))
            tk.Label(card, text=title, font=("Segoe UI", 6, "bold"), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
            vl = tk.Label(card, text="0", font=("Segoe UI", 12, "bold"), fg=accent, bg=CARD, anchor="w")
            vl.pack(fill="x", pady=(1, 0))
            self._mem_kpi_labels[key] = vl

        ctrl_mem = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=9)
        ctrl_mem.pack(fill="x", padx=16, pady=(0, 8))

        tk.Checkbutton(
            ctrl_mem,
            text="Verificar mapa automáticamente (minimapa y portapapeles)",
            variable=self.verify_minimap_ocr_var,
            command=lambda: self.save_config(),
            bg=CARD, fg=TEXT, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8, "bold"), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(fill="x")

        frow = tk.Frame(ctrl_mem, bg=CARD)
        frow.pack(fill="x", pady=(7, 0))
        tk.Label(frow, text="Filtrar mapa:", font=("Segoe UI", 8), fg=MUTED, bg=CARD).pack(side="left")
        self._memory_filter_var = tk.StringVar(value="")
        self._memory_filter_var.trace_add("write", lambda *_: self._refresh_memory_ui())
        tk.Entry(
            frow, textvariable=self._memory_filter_var, width=22,
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(side="left", padx=(6, 8), ipady=2)

        self._mem_ocr_test_lbl = tk.Label(
            frow, text="Sin prueba OCR aún", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="e", width=1,
        )
        self._mem_ocr_test_lbl.pack(side="right", fill="x", expand=True)

        tcard = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        tcard.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        th = tk.Frame(tcard, bg=CARD, padx=12, pady=7)
        th.pack(fill="x")
        tk.Label(th, text="Memoria persistente de mapas y alias aprendidos", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        _cat_cnt = self._route_memory.catalog_count() if getattr(self, "_route_memory", None) is not None and hasattr(self._route_memory, "catalog_count") else 0
        self._mem_catalog_lbl = tk.Label(th, text=f"{_cat_cnt} mapas en catálogo", font=("Segoe UI", 7), fg=MUTED, bg=CARD)
        self._mem_catalog_lbl.pack(side="right")

        tk.Frame(tcard, bg=DIVIDER, height=1).pack(fill="x")
        tc = tk.Frame(tcard, bg=CARD)
        tc.pack(fill="both", expand=True, padx=1)

        mcols = ("map", "term", "alias", "ok", "fail", "pct", "tp")
        self.memory_tree = ttk.Treeview(tc, columns=mcols, show="headings", height=10, style="Live.Treeview")
        for col, lbl, w, anc in (
            ("map", "Mapa", 150, "w"),
            ("term", "SEARCH", 105, "w"),
            ("alias", "Alias Minimapa", 130, "w"),
            ("ok", "OK", 42, "center"),
            ("fail", "Err", 40, "center"),
            ("pct", "%", 48, "center"),
            ("tp", "TP(s)", 50, "center"),
        ):
            self.memory_tree.heading(col, text=lbl, anchor=anc)
            self.memory_tree.column(col, width=w, anchor=anc, stretch=(col in ("map", "alias")))
        self.memory_tree.tag_configure("ok", background=CARD, foreground=TEXT)
        self.memory_tree.tag_configure("warn", background=T["METRIC_WARN_BG"], foreground=T["METRIC_WARN_FG"])

        msb = ttk.Scrollbar(tc, orient="vertical", command=self.memory_tree.yview, style="Live.Vertical.TScrollbar")
        self.memory_tree.configure(yscrollcommand=msb.set)
        self.memory_tree.pack(side="left", fill="both", expand=True)
        msb.pack(side="right", fill="y")

        tk.Frame(tcard, bg=DIVIDER, height=1).pack(fill="x")
        mbar = tk.Frame(tcard, bg=CARD, padx=10, pady=8)
        mbar.pack(fill="x")

        w_ocr, _ = self._make_btn(mbar, "Probar OCR", self.test_minimap_ocr_now, bg=T["BLUE_BG"], fg=T["BLUE_FG"], hover_bg=T["BLUE_HOVER"], border=T["BLUE_BD"], font=("Segoe UI", 8, "bold"), padx=11, pady=3)
        w_ocr.pack(side="left")
        w_ai_mm, _ = self._make_btn(mbar, "Verificar IA", self.verify_current_map_with_ai_now, bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"], hover_bg=T["INDIGO_BTN_HOVER"], border=T["INDIGO_BTN_BD"], font=("Segoe UI", 8, "bold"), padx=11, pady=3)
        w_ai_mm.pack(side="left", padx=(6, 0))
        w_fg, _ = self._make_btn(mbar, "Olvidar", self.forget_selected_memory_map, bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"], font=("Segoe UI", 8), padx=11, pady=3)
        w_fg.pack(side="left", padx=(6, 0))
        w_cl, _ = self._make_btn(mbar, "Limpiar", self.clear_route_memory, bg=T["RED_BTN_BG"], fg=T["RED_BTN_FG"], hover_bg=T["RED_BTN_HOVER"], border=T["RED_BTN_BD"], font=("Segoe UI", 8), padx=11, pady=3)
        w_cl.pack(side="right")

    def _build_security_discord_tab(self, parent, BG, CARD, BORDER, DIVIDER, INPUT_BG, INPUT_BD, TEXT, SEC, MUTED):
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])

        # Barra fija superior de salto rápido + Guardar todo
        jump_bar = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=8, pady=5)
        jump_bar.pack(fill="x", padx=16, pady=(0, 8))
        jump_links = tk.Frame(jump_bar, bg=CARD)
        jump_links.pack(side="left", fill="x", expand=True)

        w_save_all, btn_save_all = self._make_btn(
            jump_bar, "Guardar todo", self._save_all_settings_ui,
            bg=T["EMERALD_BG"], fg=T["EMERALD_FG"], hover_bg=T["TEAL_BTN_HOVER"], border=T["EMERALD_BD"],
            font=("Segoe UI", 7, "bold"), padx=9, pady=2,
        )
        w_save_all.pack(side="right", padx=(6, 0))
        self._bind_tooltip(btn_save_all, "Guardar teclas, calibración, guardián, Discord, IA y voz")

        scroll_wrap = tk.Frame(parent, bg=BG)
        scroll_wrap.pack(fill="both", expand=True, padx=0, pady=0)

        s_canvas = tk.Canvas(scroll_wrap, bg=BG, highlightthickness=0, bd=0)
        self._security_canvas = s_canvas
        s_sb = ttk.Scrollbar(scroll_wrap, orient="vertical", command=s_canvas.yview, style="Live.Vertical.TScrollbar")
        s_canvas.configure(yscrollcommand=s_sb.set)
        s_canvas.pack(side="left", fill="both", expand=True)
        s_sb.pack(side="right", fill="y")

        inner = tk.Frame(s_canvas, bg=BG)
        s_win_id = s_canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: s_canvas.configure(scrollregion=s_canvas.bbox("all")))
        s_canvas.bind("<Configure>", lambda e: s_canvas.itemconfigure(s_win_id, width=e.width))

        self._settings_cards = {}

        def _jump_to(card_key):
            card = self._settings_cards.get(card_key)
            if card is None:
                return
            try:
                inner.update_idletasks()
                total_h = max(1, int(inner.winfo_height()) - int(s_canvas.winfo_height()))
                frac = max(0.0, min(1.0, (float(card.winfo_y()) - 4.0) / float(total_h)))
                s_canvas.yview_moveto(frac)
            except Exception:
                pass

        for j_lbl, j_key in (
            ("Teclas", "keys"),
            ("Calibración", "calib"),
            ("Recorrido", "route"),
            ("Guardián", "guardian"),
            ("Discord", "discord"),
            ("IA", "ai"),
            ("Voz", "voice"),
            ("Licencia", "license"),
        ):
            jb = tk.Button(
                jump_links, text=j_lbl, command=lambda k=j_key: _jump_to(k),
                font=("Segoe UI", 7, "bold"), bg=CARD, fg=SEC,
                activebackground=T["BTN_HOVER"], activeforeground=T["ACCENT"],
                relief="flat", bd=0, highlightthickness=0, cursor="hand2", padx=5, pady=2,
            )
            jb.pack(side="left")
            jb.bind("<Enter>", lambda _e, b=jb: b.config(fg=T["ACCENT"]))
            jb.bind("<Leave>", lambda _e, b=jb: b.config(fg=SEC))

        kcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
        kcard.pack(fill="x", padx=16, pady=(0, 8))
        self._settings_cards["keys"] = kcard
        khdr = tk.Frame(kcard, bg=CARD)
        khdr.pack(fill="x", pady=(0, 6))
        tk.Label(khdr, text="Teclas del Juego", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(side="left")

        def _reset_keys():
            self.frenzy_key_var.set("space")
            self.fsr_key_var.set("2")
            self.channel_key_var.set("|")
            self.town_key_var.set("1")
            self.world_map_key_var.set("w")
            self.familiar_key_var.set("f7")
            self.familiar_summon_key_var.set("f8")
            self.town_buff_f6_key_var.set("f6")
            self.passive_skill_key_var.set("5")
            self.save_config()
            self.set_status("⌨ Teclas restauradas (space, 2, |, 1, w, f7, f8, f6, 5).", T["INFO_FG"])

        w_rk, _ = self._make_btn(khdr, "Restaurar", _reset_keys, bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"], font=("Segoe UI", 7, "bold"), padx=8, pady=2)
        w_rk.pack(side="right")

        def _render_key_row(parent_row, pairs, pady_top=0):
            row_f = tk.Frame(parent_row, bg=CARD)
            row_f.pack(fill="x", pady=(pady_top, 0))
            for idx_k, (lbl_k, var_k) in enumerate(pairs):
                cell = tk.Frame(row_f, bg=CARD)
                cell.pack(side="left", fill="x", expand=True, padx=(0 if idx_k == 0 else 8, 0))
                tk.Label(cell, text=lbl_k, font=("Segoe UI", 7, "bold"), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
                tk.Entry(
                    cell, textvariable=var_k, width=8,
                    font=("Segoe UI", 8, "bold"), bg=INPUT_BG, fg=T["BLUE_PILL_FG"],
                    insertbackground=TEXT, bd=0, relief="flat", justify="center",
                    highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
                ).pack(fill="x", pady=(2, 0), ipady=3)

        _render_key_row(kcard, (
            ("Frenzy", self.frenzy_key_var),
            ("FSR", self.fsr_key_var),
            ("Cambio CH", self.channel_key_var),
            ("Ciudad", self.town_key_var),
            ("Mapa", self.world_map_key_var),
        ), pady_top=0)
        _render_key_row(kcard, (
            ("Esencia Fam", self.familiar_key_var),
            ("Invocar Fam", self.familiar_summon_key_var),
            ("Buff Ciudad", self.town_buff_f6_key_var),
            ("Pasiva", self.passive_skill_key_var),
        ), pady_top=8)

        tk.Label(
            kcard,
            text="Personaliza cada tecla según tu configuración dentro del juego.",
            font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w",
        ).pack(fill="x", pady=(7, 0))

        # --- Tarjeta Conexión Web y Calibración ---
        ccard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        ccard.pack(fill="x", padx=16, pady=(0, 8))
        self._settings_cards["calib"] = ccard
        tk.Label(ccard, text="Conexión Web y Calibración", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x", pady=(0, 2))
        tk.Label(ccard, text="Calibra el juego automáticamente o copia el script para conectar inaribot.io.", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x", pady=(0, 8))

        c_row1 = tk.Frame(ccard, bg=CARD)
        c_row1.pack(fill="x", pady=(0, 8))
        w_ad, btn_ad = self._make_btn(
            c_row1, "Auto-Detectar", self.auto_calibrate_game_and_channels,
            bg=T["BLUE_BG"], fg=T["BLUE_FG"], hover_bg=T["BLUE_HOVER"], border=T["BLUE_BD"],
            font=("Segoe UI", 8, "bold"), padx=12, pady=4,
        )
        w_ad.pack(side="left")
        self._bind_tooltip(btn_ad, "Detectar automáticamente el área de juego, buscador y canales")
        w_sc, btn_sc = self._make_btn(
            c_row1, "Copiar Script", self.copy_userscript_to_clipboard,
            bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"], hover_bg=T["INDIGO_BTN_HOVER"], border=T["INDIGO_BTN_BD"],
            font=("Segoe UI", 8, "bold"), padx=12, pady=4,
        )
        w_sc.pack(side="left", padx=(8, 0))
        self._bind_tooltip(btn_sc, "Copiar el script Tampermonkey v5.7 (con auto-actualización) para el navegador")
        w_ck, btn_ck = self._make_btn(
            c_row1, "Chequeo rápido", self.show_preflight_diagnostic_modal,
            bg=T["EMERALD_BG"], fg=T["EMERALD_FG"], hover_bg=T["TEAL_BTN_HOVER"], border=T["EMERALD_BD"],
            font=("Segoe UI", 8, "bold"), padx=12, pady=4,
        )
        w_ck.pack(side="left", padx=(8, 0))
        self._bind_tooltip(btn_ck, "Verificar Web Bridge, juego visible, calibración, teclas y actualizador")
        w_wz, btn_wz = self._make_btn(
            c_row1, "Asistente inicial", self.open_onboarding_wizard,
            bg=T["AMBER_BG"], fg=T["ACCENT"], hover_bg=T["CARD_ALT"], border=T["AMBER_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_wz.pack(side="left", padx=(8, 0))
        self._bind_tooltip(btn_wz, "Abrir guía paso a paso (Tampermonkey → Teclas → Auto-Detectar)")

        c_row2 = tk.Frame(ccard, bg=CARD)
        c_row2.pack(fill="x", pady=(0, 6))
        tk.Label(c_row2, text="Calibración manual:", font=("Segoe UI", 8), fg=SEC, bg=CARD).pack(side="left", padx=(0, 8))
        for m_lbl, m_cmd in (
            ("Web", self.start_board_calibration),
            ("Juego", self.start_game_calibration),
            ("Canales", self.start_channel_calibration),
        ):
            mw, _ = self._make_btn(
                c_row2, m_lbl, m_cmd,
                bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"],
                font=("Segoe UI", 7, "bold"), padx=10, pady=3,
            )
            mw.pack(side="left", padx=(0, 6))

        tk.Checkbutton(
            ccard, text="Subir al inicio de la tabla antes de escanear", variable=self.scroll_top_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(fill="x", pady=(2, 0))

        tk.Checkbutton(
            ccard,
            text="Auto-calibrar juego, buscador (W) y canales (|) al abrir la app",
            variable=self.ai_autocalib_on_start_var,
            command=self.save_config,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(fill="x", pady=(2, 0))

        # --- Tarjeta Recorrido, Familiars y Pasiva ---
        pcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        pcard.pack(fill="x", padx=16, pady=(0, 8))
        self._settings_cards["route"] = pcard
        tk.Label(pcard, text="Recorrido, Familiars y Pasiva", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x", pady=(0, 6))

        pf_row = tk.Frame(pcard, bg=CARD)
        pf_row.pack(fill="x", pady=(0, 6))
        tk.Checkbutton(
            pf_row, text="Familiars cada", variable=self.auto_familiar_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="left")
        tk.Entry(
            pf_row, textvariable=self.familiar_interval_var, width=4,
            font=("Segoe UI", 8, "bold"), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat", justify="center",
            highlightbackground=INPUT_BD, highlightcolor=T["VIOLET_FG"], highlightthickness=1,
        ).pack(side="left", padx=5, ipady=2)
        tk.Label(pf_row, text="min", font=("Segoe UI", 8), fg=MUTED, bg=CARD).pack(side="left")

        tk.Checkbutton(
            pf_row, text="Activar skill pasiva al iniciar / reconectar", variable=self.auto_passive_skill_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="right")

        pgrid = tk.Frame(pcard, bg=CARD)
        pgrid.pack(fill="x")
        pgrid.columnconfigure(0, weight=1)
        pgrid.columnconfigure(1, weight=1)
        for idx_p, (txt_p, var_p) in enumerate((
            ("Volver a ciudad al terminar", self.return_town_key1_var),
            ("Descansar en Geardock (icono / U)", self.rest_in_geardock_var),
            ("Alarmas sonoras", self.sound_alarms_var),
            ("Verificar todos los canales", self.verify_channel_var),
            ("Bloquear mouse al cambiar CH", self.lock_mouse_on_cc_var),
        )):
            rp, cp = divmod(idx_p, 2)
            tk.Checkbutton(
                pgrid, text=txt_p, variable=var_p,
                bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
                activebackground=CARD, activeforeground=TEXT,
                font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
            ).grid(row=rp, column=cp, sticky="w", padx=(0, 12), pady=1)

        sched_row = tk.Frame(pcard, bg=CARD)
        sched_row.pack(fill="x", pady=(6, 0))
        tk.Checkbutton(
            sched_row, text="Pausa programada de", variable=self.schedule_pause_enabled_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="left")
        tk.Entry(
            sched_row, textvariable=self.schedule_pause_start_var, width=6,
            font=("Segoe UI", 8, "bold"), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat", justify="center",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(side="left", padx=5, ipady=2)
        tk.Label(sched_row, text="a", font=("Segoe UI", 8), fg=MUTED, bg=CARD).pack(side="left")
        tk.Entry(
            sched_row, textvariable=self.schedule_pause_end_var, width=6,
            font=("Segoe UI", 8, "bold"), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat", justify="center",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(side="left", padx=5, ipady=2)
        tk.Label(sched_row, text="(descanso en ciudad, formato 24h)", font=("Segoe UI", 7), fg=MUTED, bg=CARD).pack(side="left", padx=(4, 0))

        gcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        gcard.pack(fill="x", padx=16, pady=(0, 8))
        self._settings_cards["guardian"] = gcard
        tk.Label(gcard, text="Guardián y Recuperación", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x", pady=(0, 6))

        for txt, var in (
            ("Protección anti-desconexión y pantalla congelada", self.guardian_enabled_var),
            ("Reanudar automáticamente al detectar el juego", self.guardian_auto_resume_var),
            ("Pausar y alertar ante ventanas inesperadas", self.guardian_pause_popup_var),
            ("Confirmar casteo de Frenzy y recastear si falla", self.confirm_frenzy_var),
            ("Recolectar dataset ONNX (máx. 250 capturas)", self.collect_onnx_dataset_var),
            ("Salto anti-combate al cambiar de canal", self.combat_jump_cc_var),
            ("Pausar automáticamente si hay SOS activo", self.pause_on_sos_var),
            ("Activar Buff de Ciudad al regresar", self.auto_town_buff_f6_var),
            ("Auto-reiniciar si la app se cierra por error (Watchdog)", self.watchdog_enabled_var),
        ):
            tk.Checkbutton(
                gcard, text=txt, variable=var,
                bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
                activebackground=CARD, activeforeground=TEXT,
                font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
            ).pack(fill="x", pady=1)

        buff_row = tk.Frame(gcard, bg=CARD)
        buff_row.pack(fill="x", pady=(8, 0))
        tk.Label(buff_row, text="Buff defensivo (Sacred Power):", font=("Segoe UI", 8), fg=MUTED, bg=CARD).pack(side="left")
        tk.Entry(
            buff_row, textvariable=self.defensive_buff_key_var, width=6,
            font=("Segoe UI", 8, "bold"), bg=INPUT_BG, fg=T["BLUE_PILL_FG"],
            insertbackground=TEXT, bd=0, relief="flat", justify="center",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(side="left", padx=(8, 6), ipady=2)
        tk.Label(buff_row, text="(opcional)", font=("Segoe UI", 7), fg=MUTED, bg=CARD).pack(side="left")

        dcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        dcard.pack(fill="x", padx=16, pady=(0, 8))
        self._settings_cards["discord"] = dcard
        tk.Label(dcard, text="Discord", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x", pady=(0, 6))

        tk.Label(dcard, text="Etiqueta de esta PC (multi-PC, ej. PC-1 / Salus):", font=("Segoe UI", 8), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            dcard, textvariable=self.pc_alias_var,
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 8), ipady=3)

        tk.Label(dcard, text="Webhook URL:", font=("Segoe UI", 8), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            dcard, textvariable=self.discord_webhook_var,
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["INDIGO_BTN_FG"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 8), ipady=3)

        bot_row = tk.Frame(dcard, bg=CARD)
        bot_row.pack(fill="x", pady=(0, 6))
        bot_left = tk.Frame(bot_row, bg=CARD)
        bot_left.pack(side="left", fill="x", expand=True, padx=(0, 6))
        tk.Label(bot_left, text="Bot Token (opcional):", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            bot_left, textvariable=self.discord_bot_token_var, show="•",
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["INDIGO_BTN_FG"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 0), ipady=3)

        bot_right = tk.Frame(bot_row, bg=CARD)
        bot_right.pack(side="right", fill="x")
        tk.Label(bot_right, text="Channel ID:", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            bot_right, textvariable=self.discord_channel_id_var, width=20,
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["INDIGO_BTN_FG"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 0), ipady=3)

        tgrid = tk.Frame(dcard, bg=CARD)
        tgrid.pack(fill="x", pady=(4, 8))
        for idx, (lbl, var) in enumerate((
            ("Alertas de seguridad / DC (foto)", self.discord_alert_security_var),
            ("Alertas de fallos / errores (con foto)", self.discord_alert_errors_var),
            ("Resumen al terminar ronda", self.discord_send_round_summary_var),
            ("Avisar cada FSR completado", self.discord_alert_fsr_var),
        )):
            r, c = divmod(idx, 2)
            tk.Checkbutton(
                tgrid, text=lbl, variable=var,
                bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
                activebackground=CARD, activeforeground=TEXT,
                font=("Segoe UI", 7), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
            ).grid(row=r, column=c, sticky="w", padx=(0, 12), pady=1)

        d_btns = tk.Frame(dcard, bg=CARD)
        d_btns.pack(fill="x")
        w_sv, _ = self._make_btn(d_btns, "Guardar", lambda: (self.save_config(), self.set_status("✅ Seguridad y Discord guardados.", T["OK_FG"])), bg=T["EMERALD_BG"], fg=T["EMERALD_FG"], hover_bg=T["TEAL_BTN_HOVER"], border=T["EMERALD_BD"], font=("Segoe UI", 8, "bold"), padx=12, pady=4)
        w_sv.pack(side="left")
        w_ts, _ = self._make_btn(d_btns, "Probar Discord", self.test_discord_connection, bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"], hover_bg=T["INDIGO_BTN_HOVER"], border=T["INDIGO_BTN_BD"], font=("Segoe UI", 8, "bold"), padx=12, pady=4)
        w_ts.pack(side="left", padx=(8, 0))

        self.discord_status_lbl = tk.Label(
            dcard,
            text="Sin configurar. Pega tu Webhook URL o Bot Token para recibir alertas en tu celular.",
            font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w", width=1,
        )
        self.discord_status_lbl.pack(fill="x", pady=(8, 0))

        # --- Tarjeta Agente IA Supervisor (Multi-Proveedor + Autocalibración Híbrida) ---
        aicard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        aicard.pack(fill="x", padx=16, pady=(0, 8))
        self._settings_cards["ai"] = aicard
        tk.Label(aicard, text="Agente IA Supervisor", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x", pady=(0, 4))

        tk.Checkbutton(
            aicard, text="Activar supervisor IA",
            variable=self.ai_enabled_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(fill="x", pady=(0, 6))

        ai_choices = ai_supervisor.provider_choices() if (AI_SUPERVISOR_OK and ai_supervisor is not None) else [("gemini", "Google Gemini (AI Studio - Gratis)")]
        self._ai_label_to_key = {lbl: key for key, lbl in ai_choices}
        self._ai_key_to_label = {key: lbl for key, lbl in ai_choices}
        cur_p_key = (self.ai_provider_var.get() or "gemini").strip().lower()
        cur_p_label = self._ai_key_to_label.get(cur_p_key, ai_choices[0][1])
        self._ai_provider_label_var = tk.StringVar(value=cur_p_label)

        prov_row = tk.Frame(aicard, bg=CARD)
        prov_row.pack(fill="x", pady=(0, 6))
        tk.Label(prov_row, text="Proveedor:", font=("Segoe UI", 8), fg=MUTED, bg=CARD).pack(side="left")
        self.ai_provider_combo = ttk.Combobox(
            prov_row,
            textvariable=self._ai_provider_label_var,
            values=[lbl for _, lbl in ai_choices],
            state="readonly",
            font=("Segoe UI", 8, "bold"),
            style="Live.TCombobox",
        )
        self.ai_provider_combo.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.ai_provider_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_ai_provider_selected())

        self.ai_provider_hint_lbl = tk.Label(
            aicard, text="", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w",
        )
        self.ai_provider_hint_lbl.pack(fill="x", pady=(0, 6))

        ai_mb_row = tk.Frame(aicard, bg=CARD)
        ai_mb_row.pack(fill="x", pady=(0, 6))
        ai_m_col = tk.Frame(ai_mb_row, bg=CARD)
        ai_m_col.pack(side="left", fill="x", expand=True, padx=(0, 6))
        tk.Label(ai_m_col, text="Modelo:", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            ai_m_col, textvariable=self.ai_model_var,
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 0), ipady=3)

        ai_u_col = tk.Frame(ai_mb_row, bg=CARD)
        ai_u_col.pack(side="right", fill="x", expand=True)
        tk.Label(ai_u_col, text="Base URL:", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            ai_u_col, textvariable=self.ai_base_url_var,
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 0), ipady=3)

        tk.Label(aicard, text="API Key:", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        ai_key_row = tk.Frame(aicard, bg=CARD)
        ai_key_row.pack(fill="x", pady=(2, 6))
        self._ai_key_visible = False
        self.ai_api_key_entry = tk.Entry(
            ai_key_row, textvariable=self.ai_api_key_var, show="•",
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        )
        self.ai_api_key_entry.pack(side="left", fill="x", expand=True, ipady=3)

        def _toggle_ai_key_visibility():
            self._ai_key_visible = not self._ai_key_visible
            self.ai_api_key_entry.config(show="" if self._ai_key_visible else "•")
            ai_eye_lbl.config(text="Ocultar" if self._ai_key_visible else "Ver")

        w_eye, ai_eye_lbl = self._make_btn(
            ai_key_row, "Ver", _toggle_ai_key_visibility,
            bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"],
            font=("Segoe UI", 7, "bold"), padx=8, pady=3,
        )
        w_eye.pack(side="left", padx=(6, 0))

        tk.Checkbutton(
            aicard, text="Autocalibrar al iniciar (OpenCV + IA si está activa)",
            variable=self.ai_autocalib_on_start_var,
            command=self.save_config,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(fill="x", pady=(0, 8))

        ai_btns = tk.Frame(aicard, bg=CARD)
        ai_btns.pack(fill="x")
        w_aisv, _ = self._make_btn(
            ai_btns, "Guardar IA",
            lambda: (self.save_config(), self._update_ai_status_label(), self.set_status("✅ Configuración de Agente IA guardada.", T["OK_FG"])),
            bg=T["EMERALD_BG"], fg=T["EMERALD_FG"], hover_bg=T["TEAL_BTN_HOVER"], border=T["EMERALD_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_aisv.pack(side="left")
        w_aits, _ = self._make_btn(
            ai_btns, "Probar conexión", self.test_ai_connection,
            bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"], hover_bg=T["INDIGO_BTN_HOVER"], border=T["INDIGO_BTN_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_aits.pack(side="left", padx=(6, 0))
        w_aica, _ = self._make_btn(
            ai_btns, "Autocalibrar ahora",
            lambda: self.auto_calibrate_game_and_channels(use_ai_assist=True),
            bg=T["BLUE_BG"], fg=T["BLUE_FG"], hover_bg=T["BLUE_HOVER"], border=T["BLUE_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_aica.pack(side="left", padx=(6, 0))

        self.ai_status_lbl = tk.Label(
            aicard, text="", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w", width=1,
        )
        self.ai_status_lbl.pack(fill="x", pady=(8, 0))
        self._update_ai_provider_hint()
        self._update_ai_status_label()

        # --- Tarjeta Agente de Voz Bidireccional (Telegram & Discord) ---
        vcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        vcard.pack(fill="x", padx=16, pady=(0, 8))
        self._settings_cards["voice"] = vcard
        tk.Label(vcard, text="Agente de Voz", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x", pady=(0, 4))

        tk.Checkbutton(
            vcard, text="Activar alertas y comandos por voz",
            variable=self.voice_enabled_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(fill="x", pady=(0, 6))

        v_choices = voice_agent.VOICE_PRESETS if (VOICE_AGENT_OK and voice_agent is not None) else [("es-MX-DaliaNeural", "Dalia (México · Femenina)")]
        self._voice_lbl_to_id = {lbl: vid for vid, lbl in v_choices}
        self._voice_id_to_lbl = {vid: lbl for vid, lbl in v_choices}
        self._voice_name_lbl_var = tk.StringVar(value=self._voice_id_to_lbl.get(self.voice_name_var.get(), v_choices[0][1]))

        s_choices = voice_agent.STT_PROVIDERS if (VOICE_AGENT_OK and voice_agent is not None) else [("auto", "Auto (según proveedor IA)")]
        self._stt_lbl_to_key = {lbl: sk for sk, lbl in s_choices}
        self._stt_key_to_lbl = {sk: lbl for sk, lbl in s_choices}
        self._stt_prov_lbl_var = tk.StringVar(value=self._stt_key_to_lbl.get(self.voice_stt_provider_var.get(), s_choices[0][1]))

        vs_row = tk.Frame(vcard, bg=CARD)
        vs_row.pack(fill="x", pady=(0, 6))
        v_col = tk.Frame(vs_row, bg=CARD)
        v_col.pack(side="left", fill="x", expand=True, padx=(0, 6))
        tk.Label(v_col, text="Voz neuronal:", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        vc = ttk.Combobox(v_col, textvariable=self._voice_name_lbl_var, values=[lbl for _, lbl in v_choices], state="readonly", font=("Segoe UI", 8), style="Live.TCombobox")
        vc.pack(fill="x", pady=(2, 0))
        vc.bind("<<ComboboxSelected>>", lambda _e: self.voice_name_var.set(self._voice_lbl_to_id.get(self._voice_name_lbl_var.get(), "es-MX-DaliaNeural")))

        s_col = tk.Frame(vs_row, bg=CARD)
        s_col.pack(side="right", fill="x", expand=True)
        tk.Label(s_col, text="Transcripción (STT):", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        sc = ttk.Combobox(s_col, textvariable=self._stt_prov_lbl_var, values=[lbl for _, lbl in s_choices], state="readonly", font=("Segoe UI", 8), style="Live.TCombobox")
        sc.pack(fill="x", pady=(2, 0))
        sc.bind("<<ComboboxSelected>>", lambda _e: self.voice_stt_provider_var.set(self._stt_lbl_to_key.get(self._stt_prov_lbl_var.get(), "auto")))

        tk.Label(vcard, text="STT API Key (opcional):", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            vcard, textvariable=self.voice_stt_api_key_var, show="•",
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 6), ipady=3)

        tg_row = tk.Frame(vcard, bg=CARD)
        tg_row.pack(fill="x", pady=(0, 6))
        tg_l = tk.Frame(tg_row, bg=CARD)
        tg_l.pack(side="left", fill="x", expand=True, padx=(0, 6))
        tk.Label(tg_l, text="Telegram Bot Token (@BotFather):", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            tg_l, textvariable=self.telegram_bot_token_var, show="•",
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 0), ipady=3)

        tg_r = tk.Frame(tg_row, bg=CARD)
        tg_r.pack(side="right", fill="x")
        tk.Label(tg_r, text="Chat ID autorizado:", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            tg_r, textvariable=self.telegram_chat_id_var, width=18,
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 0), ipady=3)

        vt_grid = tk.Frame(vcard, bg=CARD)
        vt_grid.pack(fill="x", pady=(0, 6))
        tk.Checkbutton(
            vt_grid, text="Alertas de voz a Telegram", variable=self.voice_alerts_telegram_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 7), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(side="left", padx=(0, 14))
        tk.Checkbutton(
            vt_grid, text="Alertas de voz a Discord", variable=self.voice_alerts_discord_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 7), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(side="left")

        v_btns = tk.Frame(vcard, bg=CARD)
        v_btns.pack(fill="x")
        w_vsv, _ = self._make_btn(
            v_btns, "Guardar Voz",
            lambda: (self.save_config(), self.set_status("✅ Configuración de voz guardada.", T["OK_FG"])),
            bg=T["EMERALD_BG"], fg=T["EMERALD_FG"], hover_bg=T["TEAL_BTN_HOVER"], border=T["EMERALD_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_vsv.pack(side="left")
        w_vts, _ = self._make_btn(
            v_btns, "Probar voz", self.test_voice_synthesis_now,
            bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"], hover_bg=T["INDIGO_BTN_HOVER"], border=T["INDIGO_BTN_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_vts.pack(side="left", padx=(6, 0))
        w_vst, _ = self._make_btn(
            v_btns, "Enviar estado",
            lambda: self._send_voice_alert_async(self._discord_cmd_status(), title="📢 Estado Soni3Laws (Voz)"),
            bg=T["BLUE_BG"], fg=T["BLUE_FG"], hover_bg=T["BLUE_HOVER"], border=T["BLUE_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_vst.pack(side="left", padx=(6, 0))

        self.voice_status_lbl = tk.Label(
            vcard, text="", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w", width=1,
        )
        self.voice_status_lbl.pack(fill="x", pady=(8, 0))
        self._update_voice_status_label()

        # --- Tarjeta Cloud Hub (Firebase 24/7 — sin túneles ni instalaciones extra) ---
        chcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        chcard.pack(fill="x", padx=16, pady=(0, 8))
        self._settings_cards["cloud_hub"] = chcard
        tk.Label(chcard, text="Cloud Hub (Firebase 24/7)", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x", pady=(0, 4))
        tk.Checkbutton(
            chcard, text="Enviar eventos y capturas a la web admin (Firebase) en tiempo real",
            variable=self.cloud_hub_enabled_var,
            bg=CARD, fg=SEC, selectcolor=T["CHECK_SELECT"],
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0, anchor="w",
        ).pack(fill="x", pady=(0, 6))
        tk.Label(chcard, text="Correo del Cloud Hub:", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        tk.Entry(
            chcard, textvariable=self.cloud_hub_email_var,
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        ).pack(fill="x", pady=(2, 6), ipady=3)
        tk.Label(chcard, text="Contraseña:", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x")
        ch_pw_row = tk.Frame(chcard, bg=CARD)
        ch_pw_row.pack(fill="x", pady=(2, 8))
        self._ch_pw_visible = False
        self.ch_pw_entry = tk.Entry(
            ch_pw_row, textvariable=self.cloud_hub_password_var, show="•",
            font=("Segoe UI", 8), bg=INPUT_BG, fg=TEXT,
            insertbackground=TEXT, bd=0, relief="flat",
            highlightbackground=INPUT_BD, highlightcolor=T["ACCENT"], highlightthickness=1,
        )
        self.ch_pw_entry.pack(side="left", fill="x", expand=True, ipady=3)

        def _toggle_ch_pw():
            self._ch_pw_visible = not self._ch_pw_visible
            self.ch_pw_entry.config(show="" if self._ch_pw_visible else "•")
            ch_eye_lbl.config(text="Ocultar" if self._ch_pw_visible else "Ver")

        w_cheye, ch_eye_lbl = self._make_btn(
            ch_pw_row, "Ver", _toggle_ch_pw,
            bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"],
            font=("Segoe UI", 7, "bold"), padx=8, pady=3,
        )
        w_cheye.pack(side="left", padx=(6, 0))
        ch_btns = tk.Frame(chcard, bg=CARD)
        ch_btns.pack(fill="x")
        w_chsv, _ = self._make_btn(
            ch_btns, "Guardar Cloud",
            lambda: (self.save_config(), self.set_status("✅ Cloud Hub (Firebase) guardado.", T["OK_FG"])),
            bg=T["EMERALD_BG"], fg=T["EMERALD_FG"], hover_bg=T["TEAL_BTN_HOVER"], border=T["EMERALD_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_chsv.pack(side="left")
        w_chts, _ = self._make_btn(
            ch_btns, "Probar conexión", self.test_cloud_hub_connection,
            bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"], hover_bg=T["INDIGO_BTN_HOVER"], border=T["INDIGO_BTN_BD"],
            font=("Segoe UI", 8, "bold"), padx=10, pady=4,
        )
        w_chts.pack(side="left", padx=(6, 0))
        self.cloud_hub_status_lbl = tk.Label(
            chcard, text="", font=("Segoe UI", 7), fg=MUTED, bg=CARD, anchor="w", width=1,
        )
        self.cloud_hub_status_lbl.pack(fill="x", pady=(6, 0))

        lcard = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        lcard.pack(fill="x", padx=16, pady=(0, 10))
        self._settings_cards["license"] = lcard
        tk.Label(lcard, text="Licencia y Soporte", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=CARD, anchor="w").pack(fill="x", pady=(0, 6))

        cur_hwid = license_manager.get_machine_hwid() if license_manager is not None else "N/D"
        self.license_status_lbl = tk.Label(
            lcard,
            text=self._get_license_summary_text(),
            font=("Segoe UI", 8, "bold"), fg=SEC, bg=CARD, anchor="w",
        )
        self.license_status_lbl.pack(fill="x")
        tk.Label(lcard, text=f"ID de PC (HWID): {cur_hwid}", font=("Consolas", 7), fg=MUTED, bg=CARD, anchor="w").pack(fill="x", pady=(2, 8))

        l_btns = tk.Frame(lcard, bg=CARD)
        l_btns.pack(fill="x")

        def _copy_hwid_btn():
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(cur_hwid)
                self.set_status(f"HWID copiado: {cur_hwid}", T["OK_FG"])
            except Exception:
                pass

        w_ch, _ = self._make_btn(l_btns, "Copiar HWID", _copy_hwid_btn, bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"], font=("Segoe UI", 8, "bold"), padx=10, pady=4)
        w_ch.pack(side="left")
        w_ac, _ = self._make_btn(l_btns, "Activar licencia", self.open_license_dialog, bg=T["BLUE_BG"], fg=T["BLUE_FG"], hover_bg=T["BLUE_HOVER"], border=T["BLUE_BD"], font=("Segoe UI", 8, "bold"), padx=10, pady=4)
        w_ac.pack(side="left", padx=(8, 0))
        w_sp, _ = self._make_btn(l_btns, "Exportar soporte", self.export_support_zip_dialog, bg=T["TEAL_BTN_BG"], fg=T["TEAL_BTN_FG"], hover_bg=T["TEAL_BTN_HOVER"], border=T["TEAL_BTN_BD"], font=("Segoe UI", 8, "bold"), padx=10, pady=4)
        w_sp.pack(side="right")
        w_ds, _ = self._make_btn(l_btns, "Exportar dataset (.zip)", self.export_dataset_zip_dialog, bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"], font=("Segoe UI", 8, "bold"), padx=10, pady=4)
        w_ds.pack(side="right", padx=(0, 8))
        w_sd, _ = self._make_btn(l_btns, "Enviar a Discord", self.send_support_to_discord_dialog, bg=T["INDIGO_BTN_BG"], fg=T["INDIGO_BTN_FG"], hover_bg=T["INDIGO_BTN_HOVER"], border=T["INDIGO_BTN_BD"], font=("Segoe UI", 8, "bold"), padx=10, pady=4)
        w_sd.pack(side="right", padx=(0, 8))

    def _sync_ai_supervisor_config(self):
        sup = getattr(self, "_ai_supervisor", None)
        if sup is None:
            return
        sup.configure(
            enabled=bool(self._ai_enabled_cache),
            provider=self._ai_provider_cache or "gemini",
            model=self._ai_model_cache or "",
            base_url=self._ai_base_url_cache or "",
            api_key=self._ai_api_key_cache or "",
        )

    def _update_ai_provider_hint(self):
        if not hasattr(self, "ai_provider_hint_lbl") or not AI_SUPERVISOR_OK or ai_supervisor is None:
            return
        preset = ai_supervisor.get_provider_preset(self.ai_provider_var.get() or "gemini")
        hint = str(preset.get("hint") or "")
        req = "Requiere API key" if preset.get("requires_api_key", True) else "API key opcional"
        self.ai_provider_hint_lbl.config(text=f"{req} · {hint}" if hint else req)

    def _on_ai_provider_selected(self):
        if not AI_SUPERVISOR_OK or ai_supervisor is None:
            return
        lbl = self._ai_provider_label_var.get() if hasattr(self, "_ai_provider_label_var") else ""
        key = getattr(self, "_ai_label_to_key", {}).get(lbl, "gemini")
        preset = ai_supervisor.get_provider_preset(key)
        self.ai_provider_var.set(key)
        if key != "custom":
            self.ai_base_url_var.set(preset.get("base_url") or "")
            self.ai_model_var.set(preset.get("default_model") or "")
        self._update_ai_provider_hint()
        self._sync_ai_supervisor_config()
        self._update_ai_status_label()

    def _update_ai_status_label(self, override_text=None, color=None):
        if not hasattr(self, "ai_status_lbl"):
            return
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        if override_text is not None:
            fg_col = color or T["MUTED"]
            self._safe_ui(lambda: self.ai_status_lbl.config(text=override_text, fg=fg_col) if hasattr(self, "ai_status_lbl") else None)
            return
        sup = getattr(self, "_ai_supervisor", None)
        if sup is None:
            msg, fg_col = "Módulo ai_supervisor.py no disponible.", "#F87171"
        else:
            self._sync_ai_supervisor_config()
            ok, why = sup.is_configured()
            st = sup.get_stats()
            if not ok:
                msg, fg_col = f"⚪ Sin configurar ({why})", T["MUTED"]
            elif not st["enabled"]:
                msg, fg_col = f"🟡 Configurado ({st['provider']} · {st['model']}) pero desactivado · hoy {st['calls_today']}/{st['daily_limit']}", T["AMBER_FG"]
            else:
                lat = f" · {st['last_latency_ms']:.0f} ms" if st["last_latency_ms"] > 0 else ""
                msg, fg_col = f"🟢 Activo · {st['provider']} ({st['model']}){lat} · hoy {st['calls_today']}/{st['daily_limit']}", T["OK_FG"]
        self._safe_ui(lambda: self.ai_status_lbl.config(text=msg, fg=fg_col) if hasattr(self, "ai_status_lbl") else None)

    def test_ai_connection(self):
        sup = getattr(self, "_ai_supervisor", None)
        if sup is None:
            self.set_status("No se encontró ai_supervisor.py.", "#F87171")
            return
        self.save_config()
        ok_cfg, why = sup.is_configured()
        if not ok_cfg:
            self._update_ai_status_label(f"⚠️ {why}", "#FFB74D")
            self.set_status(f"IA no configurada: {why}", "#FFB74D")
            return
        self._update_ai_status_label("⏳ Probando conexión con el proveedor IA...", "#00E5FF")

        def _worker():
            ok, msg, _ms = sup.test_connection(timeout=18)
            st = sup.get_stats()
            if ok:
                full = f"✅ {msg} · {st['provider']}/{st['model']} · hoy {st['calls_today']}/{st['daily_limit']}"
                self._update_ai_status_label(full, "#69F0AE")
                self.set_status(f"🤖 IA: {msg}", "#69F0AE")
                self.log_event(f"🤖 Prueba IA OK: {full}")
            else:
                full = f"❌ Error ({st['provider']}): {msg}"
                self._update_ai_status_label(full, "#F87171")
                self.set_status(f"🤖 IA error: {msg}", "#F87171")
                self.log_event(f"🤖 Prueba IA falló: {full}")

        threading.Thread(target=_worker, daemon=True).start()

    def _maybe_run_startup_autocalibration(self, _sync_for_test=False):
        if self.is_running or self.stop_requested:
            return
        if not self._ai_autocalib_on_start_cache:
            return
        try:
            if not self.root.winfo_viewable():
                return
        except Exception:
            return
        dlg = getattr(self, "_onboarding_dialog", None)
        if dlg is not None:
            try:
                if dlg.win.winfo_exists():
                    return
            except Exception:
                pass

        def _check_and_run():
            try:
                game_visible = bool(
                    self.detect_game_viewport_live(save_focus_if_missing=False) is not None
                    or self._get_auto_game_window_box() is not None
                    or self._is_any_game_surface_visible()
                )
            except Exception:
                game_visible = False
            if self.is_running or self.stop_requested:
                return
            if not game_visible:
                self.log_event(
                    "ℹ️ Auto-calibración inicial omitida: MapleStory no está visible en pantalla. "
                    "Abre el juego y pulsa 'Auto-Detectar'."
                )
                return
            sup = getattr(self, "_ai_supervisor", None)
            ai_ready = False
            if sup is not None and self._ai_enabled_cache:
                try:
                    ai_ready = bool(sup.is_configured()[0])
                except Exception:
                    ai_ready = False
            if ai_ready:
                self.log_event("🤖 Autocalibración inicial (OpenCV + IA) disparada al abrir la app.")
            else:
                self.log_event("🔍 Autocalibración inicial (OpenCV) disparada al abrir la app.")
            self.auto_calibrate_game_and_channels(use_ai_assist=ai_ready)

        if _sync_for_test:
            _check_and_run()
        else:
            threading.Thread(target=_check_and_run, daemon=True).start()

    def _ai_locate_and_refine_world_map(self, full_img, ox=0, oy=0):
        """Localiza World Map SEARCH con IA [0..1000] y refina al píxel con OpenCV en ROI local."""
        sup = getattr(self, "_ai_supervisor", None)
        if sup is None or full_img is None:
            return None
        ai_res = sup.locate_world_map_ui(full_img, orig_offset=(ox, oy), bypass_cooldown=True)
        if not ai_res or ai_res.get("anti_bot") or not ai_res.get("search"):
            return None
        iw, ih = full_img.size
        ax, ay = ai_res["search"]
        rx0 = max(0, int((ax - ox) - 180))
        ry0 = max(0, int((ay - oy) - 140))
        rx1 = min(iw, int((ax - ox) + 180))
        ry1 = min(ih, int((ay - oy) + 220))
        if rx1 - rx0 >= 40 and ry1 - ry0 >= 40:
            roi = full_img.crop((rx0, ry0, rx1, ry1))
            cv_res = auto_detect_world_map_search(roi)
            if cv_res is None and CV_VISION and vision_cv is not None:
                cv_res = vision_cv.detect_world_map_search_cv(vision_cv.to_bgr(roi))
            if cv_res is not None:
                r_search = (ox + rx0 + int(cv_res["search"][0]), oy + ry0 + int(cv_res["search"][1]))
                r_result = (ox + rx0 + int(cv_res["result"][0]), oy + ry0 + int(cv_res["result"][1]))
                raw_fx = ox + rx0 + int(cv_res.get("panel_left", cv_res["search"][0] - 80)) - 210
                raw_fy = r_search[1] + 220
                safe_fx = max(ox + 60, min(ox + iw - 100, raw_fx))
                safe_fy = max(oy + 80, min(oy + ih - 80, raw_fy))
                if _is_game_focus_too_close((safe_fx, safe_fy), r_search):
                    safe_fx = max(ox + 60, r_search[0] - 320)
                    safe_fy = min(oy + ih - 80, r_search[1] + 120)
                return (r_search, r_result, (safe_fx, safe_fy), "IA+OpenCV")

        # Fallback geométrico validado directamente desde IA
        if not (ox <= ax < ox + iw and oy <= ay < oy + ih):
            return None
        ai_search = (int(ax), int(ay))
        res_pt = ai_res.get("result")
        if res_pt and res_pt[1] > ai_search[1] + 12 and res_pt[1] < oy + ih:
            ai_result = (int(res_pt[0]), int(res_pt[1]))
        else:
            ai_result = (ai_search[0], min(oy + ih - 10, ai_search[1] + 68))
        foc_pt = ai_res.get("focus")
        if foc_pt and not _is_game_focus_too_close(foc_pt, ai_search):
            safe_focus = (int(foc_pt[0]), int(foc_pt[1]))
        else:
            safe_focus = (max(ox + 60, ai_search[0] - 320), min(oy + ih - 80, ai_search[1] + 120))
        return (ai_search, ai_result, safe_focus, "IA")

    def _ai_locate_and_refine_channels(self, full_img, ox=0, oy=0):
        """Localiza CH.1 y CH.30 con IA [0..1000] y refina al píxel con OpenCV en ROI local."""
        sup = getattr(self, "_ai_supervisor", None)
        if sup is None or full_img is None:
            return None
        ai_res = sup.locate_channel_grid_ui(full_img, orig_offset=(ox, oy), bypass_cooldown=True)
        if not ai_res or ai_res.get("anti_bot") or not ai_res.get("ch1") or not ai_res.get("ch30"):
            return None
        ai_c1 = (int(ai_res["ch1"][0]), int(ai_res["ch1"][1]))
        ai_c30 = (int(ai_res["ch30"][0]), int(ai_res["ch30"][1]))
        iw, ih = full_img.size
        rx0 = max(0, min(ai_c1[0], ai_c30[0]) - ox - 90)
        ry0 = max(0, min(ai_c1[1], ai_c30[1]) - oy - 90)
        rx1 = min(iw, max(ai_c1[0], ai_c30[0]) - ox + 90)
        ry1 = min(ih, max(ai_c1[1], ai_c30[1]) - oy + 90)
        if rx1 - rx0 >= 80 and ry1 - ry0 >= 80:
            roi = full_img.crop((rx0, ry0, rx1, ry1))
            cv_res = auto_detect_channel_dialog(roi)
            if cv_res is None and CV_VISION and vision_cv is not None:
                cv_res = vision_cv.detect_channel_dialog_cv(roi)
            if cv_res is not None and cv_res.get("ch1") and cv_res.get("ch30"):
                r_c1 = (ox + rx0 + int(cv_res["ch1"][0]), oy + ry0 + int(cv_res["ch1"][1]))
                r_c30 = (ox + rx0 + int(cv_res["ch30"][0]), oy + ry0 + int(cv_res["ch30"][1]))
                if _are_channel_anchors_valid(r_c1, r_c30):
                    return (r_c1, r_c30, "IA+OpenCV")
        if _are_channel_anchors_valid(ai_c1, ai_c30):
            return (ai_c1, ai_c30, "IA")
        return None

    def _ai_is_active(self):
        sup = getattr(self, "_ai_supervisor", None)
        if sup is None or not getattr(self, "_ai_enabled_cache", False):
            return False
        ok, _ = sup.is_configured()
        return bool(ok)

    def _grab_masked_full_pil(self):
        full_img, ox, oy = self._grab_full_screen_for_cv()
        if CV_VISION and vision_cv is not None:
            excl = self._get_own_window_rects(ox, oy)
            bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
            full_img = Image.fromarray(bgr[:, :, ::-1])
        return (full_img, ox, oy)

    def _try_ai_verify_and_learn_map(
        self,
        display_name,
        base_key,
        used_term="",
        full_img=None,
        ox=0,
        oy=0,
        bypass_cooldown=False,
    ):
        """Segunda opinión IA sobre el minimapa actual; autoaprende con los 5 guardrails si confirma llegada."""
        if not self._ai_is_active():
            return ("unknown", "")
        sup = self._ai_supervisor
        rmem = getattr(self, "_route_memory", None)
        try:
            if full_img is None:
                full_img, ox, oy = self._grab_masked_full_pil()
            res = sup.verify_minimap_and_learn(
                full_img, display_name, current_search_term=used_term,
                orig_offset=(ox, oy), bypass_cooldown=bypass_cooldown,
            )
            if not res:
                return ("unknown", "")
            if res.get("anti_bot"):
                reason = str(res.get("reason") or "anti_bot_detected")
                self._trigger_guardian_alert(
                    "ANTI_BOT",
                    f"🤖 IA detectó posible anti-bot/CAPTCHA ({reason}). Pausado para atención humana.",
                )
                return ("anti_bot", reason)
            conf = float(res.get("confidence") or 0.0)
            mm_name = str(res.get("minimap_name") or "").strip()
            if conf < 0.80:
                return ("unknown", mm_name)
            if res.get("is_target_map"):
                if rmem is not None and hasattr(rmem, "learn_from_ai"):
                    # Solo aprender alias del minimapa aquí; NUNCA sobrescribir search_term sin probarlo en SEARCH
                    ok_l, why_l = rmem.learn_from_ai(
                        base_key, display_name,
                        suggested_search_term="",
                        observed_minimap=mm_name,
                        confidence=conf,
                        verified_arrival=True,
                    )
                    if ok_l and why_l == "learned":
                        self.log_event(f"🤖 Alias de minimapa aprendido para '{display_name}': '{mm_name}' (conf={conf:.2f})")
                        self._safe_ui(self._refresh_memory_ui)
                return ("match", mm_name or display_name)
            if res.get("is_town"):
                return ("mismatch", "ciudad (IA)")
            if mm_name:
                return ("mismatch", f"IA ve '{mm_name}'")
            return ("unknown", "")
        except Exception:
            return ("unknown", "")

    def _handle_popup_with_ai(self, pil_img, ox=0, oy=0, context="guardian", target_label=""):
        """Clasifica un popup desconocido con IA. Ante anti-bot/DC/duda pausa y alerta sin pulsar nada."""
        if not self._ai_is_active() or pil_img is None:
            return "UNAVAILABLE"
        try:
            res = self._ai_supervisor.classify_unknown_popup(
                pil_img, context=context, orig_offset=(ox, oy), bypass_cooldown=False,
            )
            if not res:
                return "UNAVAILABLE"
            cat = str(res.get("category") or "unknown").lower()
            act = str(res.get("action") or "pause_and_alert_human").lower()
            conf = float(res.get("confidence") or 0.0)
            reason = str(res.get("reason") or cat)
            if res.get("anti_bot") or cat == "anti_bot":
                self._trigger_guardian_alert(
                    "ANTI_BOT",
                    f"🤖 IA detectó posible anti-bot/CAPTCHA ({reason}). Pausado para atención humana.",
                )
                return "ANTI_BOT"
            if cat == "login_screen" and conf >= 0.72:
                self.recover_login_screen_if_present(
                    force_login_pos=res.get("dismiss_point"),
                    has_modal_hint=True,
                )
                return "RELOGGED"
            if cat == "disconnect":
                self._trigger_guardian_alert(
                    "DISCONNECT",
                    f"🤖 IA detectó desconexión ({reason}).",
                )
                return "DISCONNECT"
            if cat == "death":
                self.revive_if_dead(force_pos=res.get("dismiss_point"), force_revive=True)
                return "DEAD"
            if cat == "go_now" and conf >= 0.70:
                self.click_go_now_if_present(
                    target_label or self.current_map_label or "",
                    force_pos=res.get("dismiss_point"),
                )
                return "GO_NOW"
            if cat == "harmless_notice" and conf >= 0.82:
                pt = res.get("dismiss_point")
                if act == "click_button" and pt is not None:
                    self._click_and_relock(pt[0], pt[1])
                    time.sleep(0.18)
                    self.log_event(f"🤖 IA cerró aviso inofensivo (clic): {reason}")
                    return "DISMISSED"
                if act == "dismiss_esc":
                    pydirectinput.press("esc")
                    time.sleep(0.18)
                    self.log_event(f"🤖 IA cerró aviso inofensivo (Esc): {reason}")
                    return "DISMISSED"
            if cat in ("none", "gameplay", "normal") and conf >= 0.65:
                return "NONE"
            return "PAUSE_HUMAN"
        except Exception:
            return "UNAVAILABLE"

    def verify_current_map_with_ai_now(self):
        if not self._ai_is_active():
            msg = "🤖 Activa y configura el Agente IA en 'Seguridad & Discord' primero."
            self._safe_ui(lambda: self._mem_ocr_test_lbl.config(text=msg, fg="#FBBF24") if hasattr(self, "_mem_ocr_test_lbl") else None)
            self.set_status(msg, "#FBBF24")
            return

        def _run():
            target_lbl = self.current_map_label or "Mapa actual"
            base_key = map_base_key(target_lbl)
            self.set_status(f"🤖 Verificando minimapa con IA ({target_lbl})...", "#60A5FA")
            verdict, detail = self._try_ai_verify_and_learn_map(
                target_lbl, base_key, used_term="", bypass_cooldown=True,
            )
            color = "#34D399" if verdict == "match" else ("#F87171" if verdict in ("anti_bot", "mismatch") else "#FBBF24")
            msg = f"IA ({verdict}): {detail or '(sin confirmación)'}"
            self._safe_ui(lambda m=msg, c=color: self._mem_ocr_test_lbl.config(text=m, fg=c) if hasattr(self, "_mem_ocr_test_lbl") else None)
            self.set_status(f"🤖 {msg}", color)

        threading.Thread(target=_run, daemon=True).start()

    def _get_license_summary_text(self):
        if license_manager is None:
            return "🛠 Módulo license_manager.py no encontrado"
        vr = license_manager.check_local_license(DATA_DIR)
        if vr.get("valid"):
            pl = vr.get("payload") or {}
            plan = str(pl.get("plan") or "standard").upper()
            user = str(pl.get("u") or "Cliente")
            exp = str(pl.get("exp") or "")
            exp_lbl = "Vitalicia" if exp == "LIFETIME" else f"vence {exp}"
            return f"🟢 Activa · {plan} · {user} ({exp_lbl})"
        if not license_manager.is_license_required():
            return "🛠 Modo Dev (Local) · sin clave activada"
        return f"🔴 Sin licencia activa ({vr.get('code')})"

    def open_license_dialog(self):
        if license_manager is None:
            messagebox.showerror("Licencia", "No se encontró el módulo license_manager.py.")
            return
        res = license_manager.show_license_activation_dialog(
            self.root, DATA_DIR, app_version=APP_VERSION,
            theme=self._get_theme_name(), allow_cancel=True, logo_png=APP_LOGO_PNG,
        )
        if hasattr(self, "license_status_lbl"):
            try:
                self.license_status_lbl.config(text=self._get_license_summary_text())
            except Exception:
                pass
        if res and res.get("valid"):
            self.set_status("🔑 Licencia activada correctamente.", self._ui_colors["OK_FG"])

    def _maybe_open_onboarding_wizard(self):
        try:
            if not self.root.winfo_viewable():
                return
            if self.cfg.get('onboarding_completed', False):
                return
            self.open_onboarding_wizard()
        except Exception:
            pass

    def open_onboarding_wizard(self):
        existing = getattr(self, '_onboarding_dialog', None)
        if existing is not None:
            try:
                if existing.win.winfo_exists():
                    existing.win.lift()
                    existing.win.focus_force()
                    return existing
            except Exception:
                pass
        dlg = OnboardingWizardDialog(self, parent=self.root)
        self._onboarding_dialog = dlg
        return dlg

    def send_support_to_discord_dialog(self):
        wh, tok, cid = self._get_discord_creds()
        if not wh and not (tok and cid):
            messagebox.showwarning(
                'Discord no configurado',
                'Configura tu Webhook URL o Bot Token + Channel ID en Ajustes → Discord para enviar soporte en 1 clic.',
            )
            return
        self.set_status('📦 Preparando y enviando soporte a Discord...', self._ui_colors['INFO_FG'])
        hwid = license_manager.get_machine_hwid() if license_manager is not None else ''
        pc_lbl = self._get_pc_display_name()
        theme_nm = self._get_theme_name()

        def _worker():
            try:
                ok, detail, added = send_support_bundle_to_discord(
                    DATA_DIR,
                    pc_name=pc_lbl,
                    app_version=APP_VERSION,
                    hwid=hwid,
                    theme=theme_nm,
                    cv_ok=CV_VISION,
                    webhook_url=wh,
                    bot_token=tok,
                    channel_id=cid,
                )
                if ok:
                    self.set_status(f'✅ Soporte enviado a Discord ({len(added)} archivos).', self._ui_colors['OK_FG'])
                    self._safe_ui(lambda: messagebox.showinfo(
                        'Soporte enviado',
                        f'Paquete de soporte ({len(added)} archivo(s)) enviado a Discord correctamente.\n'
                        'Webhooks, tokens, API keys y licencia fueron omitidos por seguridad.',
                    ))
                else:
                    self.set_status(f'❌ Error enviando soporte: {detail}', '#F87171')
                    self._safe_ui(lambda d=detail: messagebox.showerror('Error enviando soporte', str(d)))
            except Exception as ex:
                self.set_status(f'❌ Error enviando soporte: {ex}', '#F87171')
                self._safe_ui(lambda e=ex: messagebox.showerror('Error enviando soporte', str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def export_support_zip_dialog(self):
        default_name = f"soporte_maplecast_{time.strftime('%Y%m%d_%H%M%S')}.zip"
        out_path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Guardar paquete de soporte técnico",
            initialdir=DATA_DIR,
            initialfile=default_name,
            defaultextension=".zip",
            filetypes=[("Archivo ZIP", "*.zip")],
        )
        if not out_path:
            return
        try:
            hwid = license_manager.get_machine_hwid() if license_manager is not None else ""
            added = build_support_bundle_zip(
                DATA_DIR, out_path, app_version=APP_VERSION,
                hwid=hwid, theme=self._get_theme_name(), cv_ok=CV_VISION,
            )
            self.set_status(f"📦 Soporte exportado ({len(added)} archivos): {os.path.basename(out_path)}", self._ui_colors["OK_FG"])
            messagebox.showinfo(
                "Soporte exportado",
                f"Se creó el archivo:\n{out_path}\n\nIncluye {len(added)} archivo(s).\nLos webhooks, tokens de Discord y licencias fueron omitidos por seguridad.",
            )
        except Exception as e:
            self.set_status(f"Error exportando soporte: {e}", "#F87171")
            messagebox.showerror("Error exportando soporte", str(e))

    def _collect_onnx_sample_async(self, tag, img=None, map_key=None):
        """Guarda en segundo plano capturas locales para entrenar ONNX (UI y minimapa auto-etiquetado)."""
        if not getattr(self, "_collect_onnx_dataset_cache", False):
            return
        safe_tag = re.sub(r"[^a-z0-9_-]", "", str(tag or "ui").lower())[:24] or "ui"
        safe_mk = re.sub(r"[^a-z0-9_-]", "", str(map_key or "unknown").lower())[:48] or "unknown"
        now = time.time()
        min_cd = 3600.0 if safe_tag == "frenzy_cast" else (180.0 if safe_tag == "minimap" else 300.0)
        ck = (safe_tag, safe_mk)
        lock = getattr(self, "_onnx_ds_lock", None)
        if lock is None:
            return
        with lock:
            last_map = getattr(self, "_onnx_ds_last_ts", {})
            if (now - float(last_map.get(ck, 0.0))) < min_cd:
                return
            last_map[ck] = now
            self._onnx_ds_last_ts = last_map

        def _worker():
            try:
                if safe_tag == "minimap":
                    m_dir = os.path.join(DATA_DIR, "dataset_maps", safe_mk)
                    os.makedirs(m_dir, exist_ok=True)
                    existing_m = [f for f in os.listdir(m_dir) if f.lower().endswith((".jpg", ".png"))]
                    if len(existing_m) >= ONNX_MINIMAP_MAX_PER_MAP:
                        return
                    src_img = img
                    if src_img is None:
                        src_img, _, _ = self._grab_full_screen_for_cv()
                    if src_img is None:
                        return
                    if not isinstance(src_img, Image.Image):
                        return
                    sw, sh = src_img.size
                    crop_box = (0, 0, min(sw, max(160, int(sw * 0.28))), min(sh, max(140, int(sh * 0.30))))
                    crop_im = src_img.crop(crop_box).convert("RGB")
                    out_fn = os.path.join(m_dir, f"{safe_mk}_{time.strftime('%Y%m%d_%H%M%S')}_{len(existing_m)+1:02d}.jpg")
                    crop_im.save(out_fn, format="JPEG", quality=85)
                    return

                r_dir = os.path.join(DATA_DIR, "dataset_raw")
                os.makedirs(r_dir, exist_ok=True)
                existing_r = [f for f in os.listdir(r_dir) if f.lower().endswith((".jpg", ".png"))]
                if len(existing_r) >= ONNX_DATASET_MAX_IMAGES:
                    if not getattr(self, "_onnx_ds_cap_logged", False):
                        self._onnx_ds_cap_logged = True
                        self._collect_onnx_dataset_cache = False
                        self.log_event(f"📸 Dataset ONNX alcanzó el tope ({ONNX_DATASET_MAX_IMAGES} capturas) -> recolección pausada.")
                    return
                src_img = img
                if src_img is None:
                    src_img, _, _ = self._grab_full_screen_for_cv()
                if src_img is None or not isinstance(src_img, Image.Image):
                    return
                rgb = src_img.convert("RGB")
                out_fn = os.path.join(r_dir, f"{safe_tag}_{safe_mk}_{time.strftime('%Y%m%d_%H%M%S')}.jpg")
                rgb.save(out_fn, format="JPEG", quality=82)
            except Exception:
                pass

        threading.Thread(target=_worker, name="OnnxDatasetCollector", daemon=True).start()

    def export_dataset_zip_dialog(self):
        default_name = f"soni3laws_dataset_{time.strftime('%Y%m%d_%H%M%S')}.zip"
        out_path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Guardar dataset ONNX (.zip)",
            initialdir=DATA_DIR,
            initialfile=default_name,
            defaultextension=".zip",
            filetypes=[("Archivo ZIP", "*.zip")],
        )
        if not out_path:
            return
        try:
            count = 0
            with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for sub in ("dataset_raw", "dataset_maps"):
                    root_sub = os.path.join(DATA_DIR, sub)
                    if not os.path.isdir(root_sub):
                        continue
                    for dirpath, _dirnames, filenames in os.walk(root_sub):
                        for fn in filenames:
                            full = os.path.join(dirpath, fn)
                            arc = os.path.relpath(full, DATA_DIR)
                            zf.write(full, arcname=arc)
                            count += 1
            if count == 0:
                messagebox.showinfo(
                    "Dataset vacío",
                    "Aún no hay capturas en dataset_raw/ ni dataset_maps/.\nActiva 'Recolectar dataset ONNX' en Ajustes y deja correr el bot.",
                )
                try:
                    os.remove(out_path)
                except Exception:
                    pass
                return
            self.set_status(f"📸 Dataset exportado ({count} imágenes): {os.path.basename(out_path)}", self._ui_colors["OK_FG"])
            messagebox.showinfo(
                "Dataset exportado",
                f"Se creó el archivo:\n{out_path}\n\nIncluye {count} captura(s) en dataset_raw/ y dataset_maps/.",
            )
        except Exception as e:
            self.set_status(f"Error exportando dataset: {e}", "#F87171")
            messagebox.showerror("Error exportando dataset", str(e))

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Auto-Actualizador (GitHub Raw / OneDrive / Red Local)
    # ------------------------------------------------------------------
    def _import_updater(self):
        try:
            if APP_DIR not in sys.path:
                sys.path.insert(0, APP_DIR)
            import updater as _upd
            return _upd
        except Exception:
            return None

    def _restart_application(self, exe_swap_script=None):
        self._mark_watchdog_clean_exit()
        try:
            import subprocess
            if exe_swap_script:
                upd = self._import_updater()
                if upd is not None and hasattr(upd, "launch_exe_swap_script"):
                    if not upd.launch_exe_swap_script(exe_swap_script):
                        raise RuntimeError("No se pudo iniciar el reemplazador del ejecutable.")
                else:
                    raise RuntimeError("Actualizador sin soporte launch_exe_swap_script.")
            elif getattr(sys, "frozen", False):
                subprocess.Popen([sys.executable], cwd=DATA_DIR)
            else:
                subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=APP_DIR)
        except Exception as e:
            messagebox.showerror("Reinicio", f"Actualización instalada. Cierra y abre manualmente la app.\n({e})")
            return
        try:
            if self._bridge_server:
                self._bridge_server.shutdown()
                self._bridge_server.server_close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        if exe_swap_script or getattr(sys, "frozen", False):
            os._exit(0)

    def configure_update_source(self, on_saved=None):
        """Diálogo oscuro minimalista para configurar URL de GitHub Raw o carpeta compartida."""
        upd = self._import_updater()
        if upd is None:
            messagebox.showerror("Actualizador", "No se encontró updater.py junto a la aplicación.")
            return
        cur = upd.load_update_config(APP_DIR)

        win = tk.Toplevel(self.root)
        win.title("Fuente de actualizaciones")
        win.geometry("460x185")
        win.resizable(False, False)
        win.configure(bg="#0B0D10")
        win.attributes("-topmost", True)
        win.grab_set()

        tk.Label(
            win, text="Configurar origen de actualizaciones",
            font=("Segoe UI", 10, "bold"), fg="#F3F5F8", bg="#0B0D10",
        ).pack(anchor="w", padx=16, pady=(14, 4))
        tk.Label(
            win,
            text="Pega una URL de GitHub Raw o una carpeta compartida (OneDrive / Google Drive / \\\\PC\\carpeta):",
            font=("Segoe UI", 8), fg="#94A0B2", bg="#0B0D10", wraplength=428, justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 8))

        src_var = tk.StringVar(value=cur.get("source", ""))
        ent = tk.Entry(
            win, textvariable=src_var, font=("Segoe UI", 9),
            bg="#13161B", fg="#F3F5F8", insertbackground="#F3F5F8",
            bd=0, relief="flat", highlightbackground="#262C36",
            highlightcolor="#2997FF", highlightthickness=1,
        )
        ent.pack(fill="x", padx=16, ipady=5)
        ent.focus_set()

        btn_row = tk.Frame(win, bg="#0B0D10")
        btn_row.pack(fill="x", padx=16, pady=14)

        def _save():
            upd.save_update_config(APP_DIR, {
                "source": src_var.get().strip(),
                "auto_check_on_start": True,
            })
            win.destroy()
            if on_saved:
                on_saved()

        w_cancel, _ = self._make_btn(btn_row, "Cancelar", win.destroy, bg="#1A1E25", fg="#94A0B2", hover_bg="#252B36", border="#2A313D", padx=12, pady=4)
        w_cancel.pack(side="right", padx=(8, 0))
        w_save, _ = self._make_btn(btn_row, "Guardar y buscar", _save, bg="#10B981", fg="#05140E", hover_bg="#34D399", border="#34D399", padx=12, pady=4)
        w_save.pack(side="right")

    def check_and_prompt_update(self, manual=False):
        """Verifica en segundo plano si existe una nueva versión disponible."""
        upd = self._import_updater()
        if upd is None:
            if manual:
                messagebox.showinfo("Actualizador", "No se encontró el módulo updater.py.")
            return

        def _worker():
            res = upd.check_for_update(APP_DIR, current_version=APP_VERSION, timeout=8)
            status = res.get("status")

            if status == "unconfigured":
                if manual:
                    self._safe_ui(lambda: self.configure_update_source(on_saved=lambda: self.check_and_prompt_update(manual=True)))
                return

            if status == "error":
                if manual:
                    err = res.get("error", "Error desconocido")
                    self._safe_ui(lambda e=err: messagebox.showwarning(
                        "Error al buscar actualizaciones",
                        f"{e}\n\n(Clic derecho en 'Actualizar' para cambiar la URL o carpeta).",
                    ))
                return

            if status == "up_to_date":
                if manual:
                    lv = res.get("local_version", APP_VERSION)
                    self.set_status(f"Ya tienes la última versión (v{lv}).", "#34D399")
                    self._safe_ui(lambda v=lv: messagebox.showinfo("Actualizado", f"Ya estás usando la última versión (v{v})."))
                return

            if status == "available":
                rv = res.get("remote_version", "")
                lv = res.get("local_version", APP_VERSION)
                notes = res.get("notes") or "Mejoras y correcciones."

                def _highlight():
                    if hasattr(self, "btn_update"):
                        self.btn_update.config(text=f"↓ v{rv}", bg="#0E261E", fg="#34D399")
                        if hasattr(self, "_btn_update_wrap"):
                            self._btn_update_wrap.config(bg="#1B4332")

                self._safe_ui(_highlight)
                self.set_status(f"Nueva versión v{rv} disponible — pulsa Actualizar.", "#34D399")
                if not manual and rv != getattr(self, "_notified_update_ver", None):
                    self._notified_update_ver = rv
                    pc_lbl = self._get_pc_display_name()
                    self._notify_discord(
                        f"⬇️ Nueva versión v{rv} disponible ({pc_lbl})",
                        f"Versión actual: **v{lv}** → Nueva: **v{rv}**\n{notes}\n\n"
                        "Envía `!actualizar si` para instalarla automáticamente (cuando esté detenida) o pulsa **Actualizar** en la app.",
                        color=0x38BDF8,
                    )

                if manual:
                    def _ask_and_apply():
                        ok_go = messagebox.askyesno(
                            f"Actualización v{rv}",
                            f"Versión actual: v{lv}\nNueva versión: v{rv}\n\nNovedades:\n{notes}\n\n¿Deseas actualizar ahora? (Tu configuración no se borrará)",
                        )
                        if not ok_go:
                            return

                        def _do_apply():
                            ok, msg = upd.apply_update(APP_DIR, res, progress_cb=lambda m: self.set_status(m, "#60A5FA"))
                            if ok:
                                swap_sc = res.get("_exe_swap_script")
                                self._safe_ui(lambda sc=swap_sc: (
                                    messagebox.showinfo("Actualización completada", f"{msg}\n\nLa aplicación se reiniciará ahora."),
                                    self._restart_application(exe_swap_script=sc),
                                ))
                            else:
                                self.set_status(msg, "#F87171")
                                self._safe_ui(lambda m=msg: messagebox.showerror("Error al actualizar", m))

                        threading.Thread(target=_do_apply, daemon=True).start()

                    self._safe_ui(_ask_and_apply)

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Calibración
    # ------------------------------------------------------------------
    def get_calibration_summary(self):
        missing = []
        if "board_crop" not in self.cfg:
            missing.append("Tabla Web")
        if "game_focus_coords" not in self.cfg:
            missing.append("Foco Juego")
        elif "search_coords" in self.cfg and _is_game_focus_too_close(self.cfg.get("game_focus_coords"), self.cfg.get("search_coords")):
            missing.append("Foco Juego (muy cerca de SEARCH)")
        if "search_coords" not in self.cfg or "result_coords" not in self.cfg:
            missing.append("SEARCH/Mapa")
        if "ch1_coords" not in self.cfg or "ch30_coords" not in self.cfg:
            missing.append("Canales CH1–CH31")
        elif not _are_channel_anchors_valid(self.cfg.get("ch1_coords"), self.cfg.get("ch30_coords")):
            missing.append("Canales CH1–CH31 (invertidos: CH.1 sup-izq → CH.30 inf-der)")
        if not missing:
            return (True, "● Calibrado", [])
        return (False, f"● Auto ({len(missing)} pend.)", missing)

    def refresh_calibration_badge(self):
        ok, txt, _ = self.get_calibration_summary()
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        bg = T["EMERALD_BG"] if ok else T["AMBER_BG"]
        fg = T["EMERALD_FG"] if ok else T["AMBER_FG"]
        bd = T["EMERALD_BD"] if ok else T["AMBER_BD"]
        self._safe_ui(lambda: self.calib_status_lbl.config(text=txt, fg=fg, bg=bg, highlightbackground=bd) if hasattr(self, "calib_status_lbl") else None)

    def _beep(self, freq=1200, dur=220):
        try:
            import winsound
            winsound.Beep(freq, dur)
        except Exception:
            pass

    def _play_alarm_pattern(self, notes):
        """Reproduce una secuencia de tonos en segundo plano sin bloquear el bucle ni la UI."""
        if not self._sound_alarms_cache:
            return

        def _worker():
            try:
                import winsound
                for i, (freq, dur_ms) in enumerate(notes):
                    try:
                        winsound.Beep(int(freq), int(dur_ms))
                    except Exception:
                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    if i < len(notes) - 1:
                        time.sleep(0.06)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _play_30s_warning_alarm(self):
        """Alarma sonora de aviso cuando faltan 30 segundos para iniciar el próximo recorrido."""
        self._play_alarm_pattern([(880, 170), (1100, 170), (880, 210)])

    def _play_round_start_alarm(self):
        """Alarma sonora ascendente justo cuando inicia el siguiente recorrido."""
        self._play_alarm_pattern([(988, 130), (1318, 130), (1568, 280)])

    def _play_error_alarm(self, kind="error"):
        """Alarma sonora grave y distintiva cuando falla un mapa o un canal (respeta checkbox Alarmas)."""
        if kind == "map":
            notes = [(520, 160), (390, 160), (300, 260)]
        elif kind == "channel":
            notes = [(620, 140), (420, 140), (420, 220)]
        else:
            notes = [(520, 160), (370, 260)]
        self._play_alarm_pattern(notes)

    def _play_fsr_detected_alarm(self):
        """Chime brillante corto y distintivo cuando se detecta una nueva solicitud FSR en la web."""
        self._play_alarm_pattern([(1175, 110), (1568, 190)])

    def start_board_calibration(self):
        def _run():
            for sec in range(4, 0, -1):
                self.set_status(f"📐 Pon el mouse en la ESQUINA SUP. IZQUIERDA de la tabla web en {sec}s...", "#FFD54F")
                time.sleep(1)
            self._beep(1100, 200)
            p1 = pyautogui.position()

            for sec in range(4, 0, -1):
                self.set_status(f"📐 Pon el mouse en la ESQUINA INF. DERECHA de la tabla web en {sec}s...", "#81C784")
                time.sleep(1)
            self._beep(1500, 250)
            p2 = pyautogui.position()

            left, top = min(p1.x, p2.x), min(p1.y, p2.y)
            width, height = abs(p1.x - p2.x), abs(p1.y - p2.y)
            self.save_config({"board_crop": [left, top, width, height]})
            self.refresh_calibration_badge()
            self.set_status(f"✅ Tabla web calibrada: {width}x{height} px en ({left}, {top})", "#00E5FF")
            self.log_event(f"Tabla web calibrada: {[left, top, width, height]}")

        threading.Thread(target=_run, daemon=True).start()

    def auto_calibrate_game_and_channels(self, use_ai_assist=None):
        """Auto-detecta ventana del juego, Foco, SEARCH/Resultado (W) y cuadrícula CH.1–CH.31 (|)."""
        def _run():
            self.stop_requested = False
            sup = getattr(self, "_ai_supervisor", None)
            if sup is not None:
                self._sync_ai_supervisor_config()
            ai_ready = bool(
                sup is not None
                and sup.is_configured()[0]
                and (use_ai_assist is True or (use_ai_assist is None and self._ai_enabled_cache))
            )
            mode_wmap = "OpenCV"
            mode_ch = "OpenCV"

            self.set_status("🤖 Auto-detectando juego en pantalla (OpenCV)...", "#00E5FF")
            cv_vp = self.detect_game_viewport_live(save_focus_if_missing=True)
            if cv_vp is not None and cv_vp.get("focus"):
                fx, fy = cv_vp["focus"]
            else:
                win_box = self._get_auto_game_window_box()
                if win_box is not None:
                    fx = int(win_box["left"] + win_box["width"] * 0.34)
                    fy = int(win_box["top"] + win_box["height"] * 0.48)
                else:
                    fx, fy = self._get_safe_game_focus_coords()
                    if ai_ready:
                        try:
                            full_img0, ox0, oy0 = self._grab_full_screen_for_cv()
                            if CV_VISION and vision_cv is not None:
                                excl0 = self._get_own_window_rects(ox0, oy0)
                                bgr0 = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img0), excl0)
                                full_img0 = Image.fromarray(bgr0[:, :, ::-1])
                            ai_vp = sup.locate_world_map_ui(full_img0, orig_offset=(ox0, oy0), bypass_cooldown=True)
                            if ai_vp and not ai_vp.get("anti_bot"):
                                if ai_vp.get("focus"):
                                    fx, fy = ai_vp["focus"]
                                elif ai_vp.get("game_window"):
                                    gl, gt, gw, gh = ai_vp["game_window"]
                                    fx, fy = int(gl + gw * 0.34), int(gt + gh * 0.48)
                        except Exception:
                            pass

            wmap_k = self._get_keybind("_world_map_key_cache", "w")
            self.set_status(f"🤖 1/2: Abriendo World Map ({wmap_k.upper()}) para localizar SEARCH...", "#FFD54F")
            cal_fx, cal_fy = self._click_game_focus_safe(relock=False)
            self.log_event(f"🎯 Foco inicial de calibración (derecha del centro): ({cal_fx}, {cal_fy})")
            time.sleep(0.18)
            located = self.auto_locate_world_map_search(save_if_drifted=True)
            if located is None:
                pydirectinput.press(wmap_k)
                time.sleep(0.60)
                located = self.auto_locate_world_map_search(save_if_drifted=True)
            if located is None:
                self._click_game_focus_safe(relock=False)
                time.sleep(0.15)
                pydirectinput.press(wmap_k)
                time.sleep(0.65)
                located = self.auto_locate_world_map_search(save_if_drifted=True)
            if located is None and ai_ready:
                self.set_status("🤖 1/2: OpenCV no halló SEARCH -> consultando Agente IA...", "#00E5FF")
                try:
                    full_img1, ox1, oy1 = self._grab_full_screen_for_cv()
                    if CV_VISION and vision_cv is not None:
                        excl1 = self._get_own_window_rects(ox1, oy1)
                        bgr1 = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img1), excl1)
                        full_img1 = Image.fromarray(bgr1[:, :, ::-1])
                    ai_loc = self._ai_locate_and_refine_world_map(full_img1, ox1, oy1)
                    if ai_loc is not None:
                        r_search, r_result, r_focus, mode_wmap = ai_loc
                        located = (r_search, r_result, r_focus)
                        self.save_config({
                            "search_coords": [r_search[0], r_search[1]],
                            "result_coords": [r_result[0], r_result[1]],
                            "game_focus_coords": [r_focus[0], r_focus[1]],
                        })
                        self.refresh_calibration_badge()
                except Exception as e:
                    self.log_event(f"🤖 Error en autocalibración IA (World Map): {e}")
            if located is not None:
                fx, fy = located[2]
                pydirectinput.press("esc")
                time.sleep(0.25)

            self.set_status("🤖 2/2: Abriendo Canales (|) para localizar CH.1–CH.31...", "#CE93D8")
            self._click_game_focus_safe(relock=False)
            self._park_mouse_away_from_channels()
            time.sleep(0.12)
            self.open_channel_dialog()
            time.sleep(0.45)
            ch_det = self.detect_active_channel_in_grid(force_auto=True)
            if ch_det is None:
                self._click_game_focus_safe(relock=False)
                self._park_mouse_away_from_channels()
                time.sleep(0.12)
                self.open_channel_dialog()
                time.sleep(0.55)
                ch_det = self.detect_active_channel_in_grid(force_auto=True)
            if ch_det is None and ai_ready:
                self.set_status("🤖 2/2: OpenCV no halló canales -> consultando Agente IA...", "#CE93D8")
                try:
                    full_img2, ox2, oy2 = self._grab_full_screen_for_cv()
                    if CV_VISION and vision_cv is not None:
                        excl2 = self._get_own_window_rects(ox2, oy2)
                        bgr2 = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img2), excl2)
                        full_img2 = Image.fromarray(bgr2[:, :, ::-1])
                    ai_ch = self._ai_locate_and_refine_channels(full_img2, ox2, oy2)
                    if ai_ch is not None:
                        r_c1, r_c30, mode_ch = ai_ch
                        self._auto_channel_anchors = (r_c1, r_c30)
                        self.save_config({
                            "ch1_coords": [r_c1[0], r_c1[1]],
                            "ch30_coords": [r_c30[0], r_c30[1]],
                        })
                        ch_det = 1
                except Exception as e:
                    self.log_event(f"🤖 Error en autocalibración IA (Canales): {e}")
            if ch_det is not None:
                self._close_channel_dialog_clean()

            self.refresh_calibration_badge()
            self._update_ai_status_label()
            parts = []
            if located is not None:
                parts.append(f"SEARCH={located[0]} [{mode_wmap}]")
            if ch_det is not None and self._auto_channel_anchors is not None:
                parts.append(f"CH1={self._auto_channel_anchors[0]} [{mode_ch}]")
            if located is not None and ch_det is not None:
                self._beep(1400, 220)
                msg = "✅ Auto-detección completa: " + " | ".join(parts)
                self.set_status(msg, "#69F0AE")
                self.log_event(msg)
            elif parts:
                msg = "⚠️ Auto-detección parcial: " + " | ".join(parts)
                self.set_status(msg, "#FFB74D")
                self.log_event(msg)
            else:
                msg = "❌ No se pudo auto-detectar el juego. Asegúrate de que MapleStory/Remoto esté visible."
                self.set_status(msg, "#F8312F")
                self.log_event(msg)

        threading.Thread(target=_run, daemon=True).start()

    def start_game_calibration(self):
        def _run():
            for sec in range(4, 0, -1):
                self.set_status(f"🎯 1/3: Pon el mouse sobre tu PERSONAJE / CENTRO del juego (LEJOS de SEARCH) en {sec}s...", "#00E5FF")
                time.sleep(1)
            self._beep(1000, 200)
            p_focus = pyautogui.position()

            for sec in range(4, 0, -1):
                self.set_status(f"🎯 2/3: Pon el mouse en la caja SEARCH (Foto 2) en {sec}s...", "#FFD54F")
                time.sleep(1)
            self._beep(1250, 220)
            p_search = pyautogui.position()

            for sec in range(4, 0, -1):
                self.set_status(f"🎯 3/3: Pon el mouse en el 1er RESULTADO VERDE debajo (Foto 3) en {sec}s...", "#81C784")
                time.sleep(1)
            self._beep(1600, 280)
            p_res = pyautogui.position()

            if _is_game_focus_too_close((p_focus.x, p_focus.y), (p_search.x, p_search.y)):
                self.set_status("❌ Error: Foco del juego y SEARCH quedaron en el mismo sitio. Vuelve a calibrar.", "#F8312F")
                self._safe_ui(lambda: messagebox.showwarning(
                    "Calibración inválida",
                    "El punto 'Foco Juego' (Paso 1/3) quedó demasiado cerca de la caja SEARCH (Paso 2/3).\n\n"
                    "Repite 'Calibrar Juego' y en el Paso 1/3 pon el mouse sobre tu personaje o el centro del juego (LEJOS de SEARCH).",
                ))
                return

            self.save_config({
                "game_focus_coords": [p_focus.x, p_focus.y],
                "search_coords": [p_search.x, p_search.y],
                "result_coords": [p_res.x, p_res.y],
            })
            self.refresh_calibration_badge()
            self.set_status(f"✅ Juego calibrado: Foco {p_focus} | Search {p_search} | Resultado {p_res}", "#00E5FF")
            self.log_event(f"Juego calibrado: focus={p_focus}, search={p_search}, result={p_res}")

        threading.Thread(target=_run, daemon=True).start()

    def start_channel_calibration(self):
        def _run():
            for sec in range(5, 0, -1):
                self.set_status(f"🎯 CANAL 1/2: Abre CHANNEL CHANGE (Foto 4) y apunta al centro de 'CH. 1' en {sec}s...", "#CE93D8")
                time.sleep(1)
            self._beep(1200, 220)
            p1 = pyautogui.position()

            for sec in range(5, 0, -1):
                self.set_status(f"🎯 CANAL 2/2: Apunta al centro de 'CH. 30' (mapea CH.1–CH.31) en {sec}s...", "#81C784")
                time.sleep(1)
            self._beep(1600, 280)
            p30 = pyautogui.position()

            if not _are_channel_anchors_valid((p1.x, p1.y), (p30.x, p30.y)):
                self.set_status("❌ Error: CH. 1 debe estar arriba-izquierda y CH. 30 abajo-derecha. Repite la calibración.", "#F8312F")
                self._safe_ui(lambda: messagebox.showwarning(
                    "Calibración de canales inválida",
                    "Las coordenadas de canales quedaron invertidas o demasiado juntas.\n\n"
                    "Primero marca 'CH. 1' (esquina SUPERIOR IZQUIERDA) y luego 'CH. 30' (esquina INFERIOR DERECHA).",
                ))
                return

            self.save_config({"ch1_coords": [p1.x, p1.y], "ch30_coords": [p30.x, p30.y]})
            self.refresh_calibration_badge()
            self.set_status(f"✅ Canales CH.1–CH.31 calibrados: CH.1 {p1} | CH.30 {p30}", "#00E5FF")
            self.log_event(f"Canales calibrados: ch1={p1}, ch30={p30}")

        threading.Thread(target=_run, daemon=True).start()

    # ------------------------------------------------------------------
    # Lectura de Tabla Web & Treeview
    # ------------------------------------------------------------------
    def _get_board_crop_box(self):
        c = self.cfg.get("board_crop")
        if c and len(c) == 4 and int(c[2]) > 50 and int(c[3]) > 50:
            return {"left": int(c[0]), "top": int(c[1]), "width": int(c[2]), "height": int(c[3])}
        sw, sh = pyautogui.size()
        return {"left": int(sw * 0.62), "top": 0, "width": int(sw * 0.38), "height": int(sh)}

    def grab_board_image(self):
        box = self._get_board_crop_box()
        with mss.MSS() as sct:
            shot = sct.grab(box)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return img, box

    def update_memory_badge(self):
        cur_ch = getattr(self, "current_channel", None)
        ch_txt = f"CH. {cur_ch}" if cur_ch is not None else "Sin detectar"
        map_txt = getattr(self, "current_map_label", None) or "Ubicación: Sin detectar"
        brain = getattr(self, "_map_brain", None)
        learned = brain.count() if hasattr(brain, "count") else 0
        rmem = getattr(self, "_route_memory", None)
        rm_cnt = rmem.count() if (rmem is not None and hasattr(rmem, "count")) else 0
        mem_parts = []
        if rm_cnt > 0:
            mem_parts.append(f"🧭{rm_cnt}")
        if learned > 0:
            mem_parts.append(f"🧠{learned}")
        brain_txt = f"  ·  {' '.join(mem_parts)}" if mem_parts else ""
        if cur_ch is None and not getattr(self, "current_map_label", None):
            txt = f"📍 Ubicación: Sin detectar{brain_txt}"
        else:
            txt = f"📍 {map_txt}  ·  {ch_txt}{brain_txt}"
        self._safe_ui(lambda t=txt: self.memory_lbl.config(text=t) if hasattr(self, "memory_lbl") else None)

    def copy_userscript_to_clipboard(self):
        try:
            with open(USERSCRIPT_PATH, "r", encoding="utf-8") as f:
                code = f.read()
            self._copy_to_clipboard(code)
            self.set_status("✅ Script Tampermonkey v5.6 (long-poll instantáneo + multi-cuenta + <Main Process 1> + FSR) copiado. Pégalo en Tampermonkey.", "#69F0AE")
        except Exception as e:
            self.set_status(f"Error copiando script: {e}", "#F8312F")

    def _get_effective_fsr_state(self):
        """Devuelve (estado, fuente): ('ON_CD'|'READY'|'UNKNOWN', 'game'|'web'|'none').
        La lectura en juego (CV / cast reciente) tiene prioridad sobre 'FSR Available' de la web.
        """
        now = time.time()
        last_cast = float(getattr(self, "_last_fsr_cast_ts", 0.0) or 0.0)
        if last_cast > 0.0 and (now - last_cast) < 30.0:
            return ("ON_CD", "game")
        cv_st = str(getattr(self, "_fsr_cv_state", "UNKNOWN") or "UNKNOWN")
        cv_at = float(getattr(self, "_fsr_cv_checked_at", 0.0) or 0.0)
        if cv_st == "ON_CD" and cv_at > 0.0 and (now - cv_at) <= 180.0:
            return ("ON_CD", "game")
        if cv_st == "READY" and cv_at > 0.0 and (now - cv_at) <= 90.0:
            return ("READY", "game")
        wstat = str(getattr(self, "_worker_fsr_status", "") or "").lower()
        if wstat:
            if "cd" in wstat or re.search(r"\d", wstat):
                return ("ON_CD", "web")
            if "available" in wstat:
                return ("READY", "web")
        return ("UNKNOWN", "none")

    def _sync_fsr_ui_texts(self):
        """Sincroniza el texto/color del pill FSR respetando prioridad del estado real en juego."""
        eff_state, eff_src = self._get_effective_fsr_state()
        wstat = str(getattr(self, "_worker_fsr_status", "") or "")
        reqs = list(getattr(self, "_active_fsr_requests", None) or ())
        if eff_state == "ON_CD":
            if eff_src == "web" and wstat and ("cd" in wstat.lower() or re.search(r"\d", wstat)):
                self._last_fsr_pill_text = f"⏳ {wstat[:18]}"
            else:
                self._last_fsr_pill_text = "⏳ FSR: en CD"
            self._last_fsr_pill_fg = "#FB923C"
        elif eff_state == "READY":
            self._last_fsr_pill_text = "🔥 FSR: Listo"
            self._last_fsr_pill_fg = "#34D399"
        elif reqs:
            self._last_fsr_pill_text = f"🔥 FSR: {len(reqs)} req."
            self._last_fsr_pill_fg = "#FB923C"
        else:
            self._last_fsr_pill_text = "FSR: --"
            self._last_fsr_pill_fg = "#94A0B2"

    def _record_fsr_cv_state(self, state, info=None):
        """Registra el estado CV verificado en juego (nunca degrada a ON_CD por simple oclusión)."""
        if state == "READY":
            self._fsr_cv_state = "READY"
        elif state == "ON_CD":
            is_explicit = isinstance(info, dict) and (
                bool(info.get("on_cd")) or info.get("reason") == "recent_local_cast"
            )
            if not is_explicit:
                return
            self._fsr_cv_state = "ON_CD"
        else:
            return
        self._fsr_cv_checked_at = time.time()
        self._fsr_cv_info = info
        self._sync_fsr_ui_texts()
        self._safe_ui(self._refresh_fsr_banner_ui)
        self._safe_ui(self._update_live_pills_ui)

    def _format_fsr_banner(self, requests, worker_status=""):
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        eff_state, eff_src = self._get_effective_fsr_state()
        if not requests:
            if eff_state == "ON_CD":
                if eff_src == "game":
                    return ("⏳ FSR: En cooldown (juego)", T["AMBER_FG"], ("Segoe UI", 8, "bold"))
                suffix = f" · {worker_status}" if worker_status else " · En CD"
                return (f"⏳ FSR: Sin solicitudes{suffix}", T["AMBER_FG"], ("Segoe UI", 8, "bold"))
            if eff_state == "READY":
                suffix = " · Disponible (juego)" if eff_src == "game" else (f" · {worker_status}" if worker_status else "")
                return (f"🔥 FSR: Sin solicitudes activas{suffix}", T["MUTED"], ("Segoe UI", 8))
            return ("🔥 FSR: Sin solicitudes activas", T["MUTED"], ("Segoe UI", 8))
        first = requests[0]
        chs = first.get("channels") or []
        ch_part = f" · Ch {', '.join(str(c) for c in chs)}" if chs else ""
        req_part = f" ({first['requester']})" if first.get("requester") else ""
        extra = f"  (+{len(requests) - 1} más)" if len(requests) > 1 else ""
        if eff_state == "ON_CD":
            txt = f"⏳ FSR EN CD · ({len(requests)}): {first['map']}{ch_part}{req_part}{extra}"
            return (txt, T["AMBER_FG"], ("Segoe UI", 8, "bold"))
        prefix = "" if getattr(self, "_fsr_icon_20", None) is not None else "🔥 "
        txt = f"{prefix}FSR DETECTADO ({len(requests)}): {first['map']}{ch_part}{req_part}{extra}"
        return (txt, T["FSR_FG"], ("Segoe UI", 8, "bold"))

    def _refresh_fsr_banner_ui(self):
        """Muestra el logo oficial de Firestarter Ring en el banner únicamente cuando hay una solicitud FSR activa."""
        if not hasattr(self, "fsr_lbl"):
            return
        try:
            T = getattr(self, "_ui_colors", UI_THEMES["dark"])
            reqs = list(getattr(self, "_active_fsr_requests", None) or ())
            wstat = str(getattr(self, "_worker_fsr_status", "") or "")
            txt, fg, fnt = self._format_fsr_banner(reqs, worker_status=wstat)
            icon_lbl = getattr(self, "fsr_icon_lbl", None)
            fsr_img = getattr(self, "_fsr_icon_20", None)
            if icon_lbl is not None:
                if reqs and fsr_img is not None:
                    icon_lbl.config(image=fsr_img, bg=T["CARD"])
                    if icon_lbl.winfo_manager() != "pack":
                        icon_lbl.pack(side="left", padx=(0, 6), before=self.fsr_lbl)
                else:
                    if icon_lbl.winfo_manager():
                        icon_lbl.pack_forget()
            self.fsr_lbl.config(text=txt, fg=fg, font=fnt)
        except Exception:
            pass

    def _handle_bridge_fsr_update(self, payload, rows=None):
        """Detecta cambios FSR en vivo desde Web Bridge, actualiza banner/tabla y emite alerta única."""
        summary = extract_fsr_summary_from_payload(payload, target_worker=self._worker_filter_cache)
        requests = summary.get("requests") or []
        worker_status = summary.get("worker_fsr_status") or ""

        self._active_fsr_requests = list(requests)
        self._worker_fsr_status = worker_status

        # Extraer estado SOS / quejas exclusivamente del worker seleccionado
        chosen_obj = None
        try:
            _, chosen_obj = _select_bridge_worker(payload, target_worker=self._worker_filter_cache)
            if isinstance(chosen_obj, dict):
                self._worker_sos_active = bool(chosen_obj.get("sos_active", False))
                self._worker_sos_text = str(chosen_obj.get("sos_text") or "")
                self._worker_complaints_text = str(chosen_obj.get("complaints_text") or "")
            else:
                self._worker_sos_active = False
                self._worker_sos_text = ""
                self._worker_complaints_text = ""
        except Exception:
            pass

        pruned_changed = False
        if chosen_obj is not None and rows is not None:
            pruned_changed = self._prune_removed_targets(rows)

        metrics = getattr(self, "_metrics", None)
        self._ensure_priority_watch_state()
        cur_red_targets = set()
        red_label_by_key = {}
        if rows:
            for r in rows:
                if r.get("alert_red") and r.get("key"):
                    rk = r["key"]
                    red_label_by_key[rk] = r.get("label", rk)
                    cchs = [int(c) for c in (r.get("complaint_channels") or []) if isinstance(c, int) and 1 <= c <= 31]
                    if cchs:
                        for c in cchs:
                            cur_red_targets.add((rk, c))
                    else:
                        cur_red_targets.add((rk, 0))
        newly_red = cur_red_targets - self._active_red_watch_targets
        notified_metric_keys = set()
        for rk, rch in newly_red:
            self._arm_channel_watch(rk, [rch] if rch > 0 else None, rounds=PRIORITY_WATCH_ROUNDS)
            if metrics is not None and rk not in notified_metric_keys:
                notified_metric_keys.add(rk)
                metrics.record_complaint(rk, red_label_by_key.get(rk, rk))
        self._active_red_watch_targets = cur_red_targets

        self._sync_fsr_ui_texts()

        current_keys = set()
        fsr_by_key = {}
        for req in requests:
            rk = req["key"]
            fsr_by_key[rk] = req
            rchs = req.get("channels") or []
            if rchs:
                for ch_v in rchs:
                    current_keys.add((rk, int(ch_v)))
            else:
                current_keys.add((rk, 0))

        newly_detected = current_keys - self._seen_fsr_keys
        cleared = self._seen_fsr_keys - current_keys
        self._seen_fsr_keys = current_keys

        missing_in_table = False
        with self._entries_lock:
            for ent in self.entries:
                rinfo = fsr_by_key.get(ent.key)
                if rinfo is not None:
                    ent.has_fsr = True
                    ent.fsr_channels = list(rinfo.get("channels") or [])
                    ent.fsr_requester = str(rinfo.get("requester") or "")
                else:
                    ent.has_fsr = False
                    ent.fsr_channels = []
                    ent.fsr_requester = ""
            if requests:
                missing_in_table = any(req["key"] not in self.entries_by_key for req in requests)

        self._safe_ui(self._refresh_fsr_banner_ui)

        if newly_detected:
            if metrics is not None:
                for _k in newly_detected:
                    metrics.record_fsr("detected")
            desc_parts = []
            for req in requests:
                rchs = req.get("channels") or []
                match = any(((req["key"], int(c)) in newly_detected) for c in rchs) if rchs else ((req["key"], 0) in newly_detected)
                if match:
                    c_str = f" Ch {','.join(str(c) for c in rchs)}" if rchs else ""
                    who = f" ({req['requester']})" if req.get("requester") else ""
                    desc_parts.append(f"{req['map']}{c_str}{who}")
            log_msg = "🔥 FSR DETECTADO en vivo: " + (" | ".join(desc_parts) or f"{len(requests)} solicitud(es)")
            self.log_event(log_msg)
            self.set_status(log_msg, "#FB923C")
            self._play_fsr_detected_alarm()
            self._safe_ui(self.refresh_treeview)
            if not self.is_running and missing_in_table:
                self.refresh_from_bridge_live(force=True)
        elif cleared:
            self.log_event("✅ Solicitud FSR finalizada.")
            self._safe_ui(self.refresh_treeview)
        elif pruned_changed:
            self._safe_ui(self.refresh_treeview)
        return summary

    def _apply_bridge_rows(self, rows, preserve_done=False):
        with self._entries_lock:
            merged, new_def, _up, _df = merge_live_rows_ordered(
                self.entries, rows,
                visited_keys=self._active_visited_keys,
                deferred_keys=self._active_deferred_keys,
                current_active_key=self._current_active_key,
                preserve_done=preserve_done,
            )
            self.entries = merged
            self.entries_by_key = {e.key: e for e in self.entries}
            if preserve_done:
                self._active_deferred_keys = new_def
            self.last_scan_time = time.time()
            self._last_live_merge_ts = self.last_scan_time
            total_ch = sum(len(e.channels) for e in self.entries)
        self._prune_removed_targets(rows)
        self._safe_ui(self.refresh_treeview)
        return total_ch

    def _update_worker_combo_values(self, payload):
        names = _list_bridge_worker_names(payload)
        slots = [f"#{i + 1}" for i in range(len(names))] if names else []
        vals = ["Auto"] + [n for n in names if n.lower() != "auto"] + slots
        def _apply():
            if hasattr(self, "worker_combo"):
                cur_vals = list(self.worker_combo.cget("values") or ())
                if cur_vals != vals:
                    self.worker_combo["values"] = vals
        self._safe_ui(_apply)

    def _on_worker_filter_changed(self, only_if_changed=False):
        new_val = (self.worker_filter_var.get() or "Auto").strip() or "Auto"
        if only_if_changed and new_val == getattr(self, "_last_applied_worker_filter", None):
            return
        self._last_applied_worker_filter = new_val
        self._worker_filter_cache = new_val
        self.save_config()
        # Resetear estado previo de otra cuenta para no mezclar mapas/alertas
        self._active_fsr_requests = []
        self._worker_fsr_status = ""
        self._worker_sos_active = False
        self._worker_sos_text = ""
        self._worker_complaints_text = ""
        self._active_red_watch_targets = set()
        self._ensure_priority_watch_state()
        self._priority_watch_channels.clear()
        self._watch_armed_this_round.clear()
        self._sync_priority_watch_keys()
        self._last_bridge_chs_by_map = {}
        if self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC:
            wname, chosen_obj = _select_bridge_worker(self._bridge_payload, target_worker=new_val)
            self._bridge_worker = wname
            _, rows = parse_live_bridge_payload(self._bridge_payload, target_worker=new_val)
            self._handle_bridge_fsr_update(self._bridge_payload, rows)
            with self._entries_lock:
                self._active_visited_keys.clear()
                self._active_deferred_keys.clear()
                self._current_active_key = None
            self._apply_bridge_rows(rows, preserve_done=False)
            if chosen_obj is None:
                avail = ", ".join(_list_bridge_worker_names(self._bridge_payload)) or "ninguna"
                msg = f"⚠️ Cuenta '{new_val}' no encontrada en la web (disponibles: {avail})"
                self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#FBBF24") if hasattr(self, "preview_lbl") else None)
                self.set_status(msg, "#FBBF24")
            elif not rows:
                p_lbl = "PAUSADO" if chosen_obj.get("paused") else "en espera"
                msg = f"⚡ Web Bridge ({wname}) | 0 mapas asignados ({p_lbl})"
                self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#94A3B8") if hasattr(self, "preview_lbl") else None)
                self.set_status(msg, "#94A3B8")
            else:
                total_ch = sum(len(r["channels"]) for r in rows)
                msg = f"⚡ Cuenta cambiada a '{wname}' | {len(rows)} mapas · {total_ch} ch"
                self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#69F0AE") if hasattr(self, "preview_lbl") else None)
                self.set_status(msg, "#69F0AE")
        else:
            self.set_status(f"Cuenta objetivo guardada: '{new_val}' (esperando datos de la web).", "#60A5FA")

    def refresh_from_bridge_live(self, force=False):
        """Actualiza la tabla cada 10–20s (15s por defecto) respetando estrictamente la cuenta/worker seleccionada."""
        now = time.time()
        if self._bridge_payload is None or (now - self._bridge_ts) > BRIDGE_STALE_SEC:
            return False
        if not force and self._last_live_merge_ts > 0 and (now - self._last_live_merge_ts) < LIVE_REFRESH_INTERVAL_SEC:
            return False

        target = self._worker_filter_cache
        wname, chosen_obj = _select_bridge_worker(self._bridge_payload, target_worker=target)
        _, rows = parse_live_bridge_payload(self._bridge_payload, target_worker=target)
        self._update_worker_combo_values(self._bridge_payload)

        if chosen_obj is None:
            avail = ", ".join(_list_bridge_worker_names(self._bridge_payload)) or "ninguna"
            self._last_live_merge_ts = now
            if not self.is_running:
                with self._entries_lock:
                    self.entries = []
                    self.entries_by_key = {}
                self._safe_ui(self.refresh_treeview)
            pmsg = f"⚠️ Cuenta '{target}' no encontrada (web: {avail})"
            self._safe_ui(lambda m=pmsg: self.preview_lbl.config(text=m, fg="#FBBF24") if hasattr(self, "preview_lbl") else None)
            return False

        if not rows:
            self._last_live_merge_ts = now
            self.last_scan_time = now
            self._prune_removed_targets(rows)
            if not self.is_running:
                with self._entries_lock:
                    self.entries = []
                    self.entries_by_key = {}
                self._safe_ui(self.refresh_treeview)
            p_lbl = "PAUSADO" if chosen_obj.get("paused") else "en espera"
            pmsg = f"⚡ Web Bridge ({wname}) | 0 mapas asignados ({p_lbl})"
            self._safe_ui(lambda m=pmsg: self.preview_lbl.config(text=m, fg="#94A3B8") if hasattr(self, "preview_lbl") else None)
            return True

        self._prune_removed_targets(rows)
        with self._entries_lock:
            if self.is_running:
                merged, new_def, added_up, added_def = merge_live_rows_ordered(
                    self.entries, rows,
                    visited_keys=self._active_visited_keys,
                    deferred_keys=self._active_deferred_keys,
                    current_active_key=self._current_active_key,
                    preserve_done=True,
                )
                self.entries = merged
                self.entries_by_key = {e.key: e for e in self.entries}
                self._active_deferred_keys = new_def
                if added_up:
                    self.log_event(f"🆕 Nuevo mapa (este recorrido): {', '.join(added_up)}")
                if added_def:
                    self.log_event(f"⏭️ Nuevo mapa (próximo ciclo): {', '.join(added_def)}")
            else:
                has_done_or_prog = any(e.status in ("Casteado", "En curso") for e in self.entries)
                merged, _, _, _ = merge_live_rows_ordered(
                    self.entries, rows,
                    preserve_done=has_done_or_prog,
                )
                self.entries = merged
                self.entries_by_key = {e.key: e for e in self.entries}
            self._last_live_merge_ts = now
            self.last_scan_time = now
            n_maps = len(self.entries)
            total_ch = sum(len(e.channels) for e in self.entries)

        self._safe_ui(self.refresh_treeview)
        pmsg = f"⚡ Web Bridge ({wname}) | {n_maps} mapas · {total_ch} ch · sync 15s"
        self._safe_ui(lambda m=pmsg: self.preview_lbl.config(text=m, fg="#69F0AE") if hasattr(self, "preview_lbl") else None)
        return True

    def start_live_bridge_server(self):
        app_ref = self

        class LiveBridgeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def _send_json(self, status, data):
                raw = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                self.wfile.write(raw)

            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()

            def do_GET(self):
                if self.path.startswith("/api/health"):
                    self._send_json(200, {"ok": True, "app": "MapleCastLiveBoard"})
                elif self.path.startswith("/api/live-board/commands"):
                    try:
                        qs = parse_qs(urlparse(self.path).query)
                        wait_raw = (qs.get("wait") or ["0"])[0]
                        wait_sec = max(0.0, min(25.0, float(wait_raw or 0.0)))
                    except Exception:
                        wait_sec = 0.0
                    cmds = app_ref._peek_bridge_commands()
                    if wait_sec > 0.0 and not cmds:
                        deadline = time.monotonic() + wait_sec
                        evt = getattr(app_ref, "_bridge_cmd_event", None)
                        while not getattr(app_ref, "_bridge_closing", False):
                            cmds = app_ref._peek_bridge_commands()
                            if cmds:
                                break
                            rem = deadline - time.monotonic()
                            if rem <= 0.0:
                                break
                            if evt is not None:
                                evt.wait(timeout=min(1.0, rem))
                            else:
                                time.sleep(min(0.1, rem))
                        cmds = app_ref._peek_bridge_commands()
                    self._send_json(200, {"ok": True, "commands": cmds})
                else:
                    self._send_json(404, {"ok": False})

            def do_POST(self):
                if self.path.startswith("/api/live-board/command-ack"):
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        data = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                        app_ref._ack_bridge_command(
                            data.get("id"),
                            ok=bool(data.get("ok", True)),
                            detail=str(data.get("detail") or ""),
                        )
                        self._send_json(200, {"ok": True})
                    except Exception as ex:
                        self._send_json(400, {"ok": False, "error": str(ex)})
                    return
                if not self.path.startswith("/api/live-board"):
                    self._send_json(404, {"ok": False})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > 524288:
                        self._send_json(400, {"ok": False, "error": "bad length"})
                        return
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                    has_workers = isinstance(payload.get("workers"), list) and len(payload.get("workers")) > 0
                    target_w = app_ref._worker_filter_cache
                    wname, chosen_obj = _select_bridge_worker(payload, target_worker=target_w)
                    _, rows = parse_live_bridge_payload(payload, target_worker=target_w)
                    if not has_workers and not rows:
                        self._send_json(200, {"ok": True, "maps": 0, "commands": app_ref._peek_bridge_commands()})
                        return
                    app_ref._bridge_payload = payload
                    app_ref._bridge_ts = time.time()
                    app_ref._bridge_worker = wname
                    app_ref._update_worker_combo_values(payload)
                    src = str(payload.get("source") or "")
                    app_ref._bridge_script_source = src
                    sver = _parse_bridge_version(src)
                    app_ref._handle_bridge_fsr_update(payload, rows)
                    total_ch = sum(len(r["channels"]) for r in rows)
                    ver_lbl = f"v{sver[0]}.{sver[1]}" if sver != (0, 0) else "antiguo"
                    if chosen_obj is None:
                        avail = ", ".join(_list_bridge_worker_names(payload)) or "ninguna"
                        bmsg = f"⚠️ Cuenta '{target_w}' no encontrada (web: {avail})"
                        app_ref._safe_ui(lambda m=bmsg: app_ref.bridge_lbl.config(text=m, fg="#FBBF24") if hasattr(app_ref, "bridge_lbl") else None)
                        if not app_ref.is_running:
                            app_ref.refresh_from_bridge_live(force=True)
                    elif sver < REQUIRED_USERSCRIPT_MIN_VER:
                        bmsg = f"⚠️ Script {ver_lbl} antiguo ({wname}: {len(rows)}m · {total_ch}ch) — pulsa 'Script' (v5.6)"
                        app_ref._safe_ui(lambda m=bmsg: app_ref.bridge_lbl.config(text=m, fg="#FBBF24") if hasattr(app_ref, "bridge_lbl") else None)
                        if not getattr(app_ref, "_warned_old_userscript", False):
                            app_ref._warned_old_userscript = True
                            app_ref.log_event(f"⚠️ Tampermonkey {ver_lbl} detectado — actualiza con el botón 'Script' (v5.6) para confirmación instantánea ✓ +FSR, multi-cuenta estricta y <Main Process 1>.")
                    elif not rows:
                        p_lbl = "pausado" if chosen_obj.get("paused") else "en espera"
                        bmsg = f"🟢 Web Bridge {ver_lbl}: {wname} (0 mapas · {p_lbl})"
                        app_ref._safe_ui(lambda m=bmsg: app_ref.bridge_lbl.config(text=m, fg="#94A3B8") if hasattr(app_ref, "bridge_lbl") else None)
                        if not app_ref.is_running:
                            app_ref.refresh_from_bridge_live(force=True)
                    else:
                        bmsg = f"🟢 Web Bridge {ver_lbl}: {wname} ({len(rows)} mapas · {total_ch} ch)"
                        app_ref._safe_ui(lambda m=bmsg: app_ref.bridge_lbl.config(text=m, fg="#69F0AE") if hasattr(app_ref, "bridge_lbl") else None)
                        if app_ref._last_live_merge_ts == 0.0 and not app_ref.is_running:
                            app_ref.refresh_from_bridge_live(force=True)
                    self._send_json(200, {
                        "ok": True, "worker": wname or "", "maps": len(rows), "channels": total_ch,
                        "commands": app_ref._peek_bridge_commands(),
                    })
                except Exception as ex:
                    self._send_json(400, {"ok": False, "error": str(ex)})

        try:
            srv = ThreadingHTTPServer(("127.0.0.1", LIVE_BRIDGE_PORT), LiveBridgeHandler)
            srv.daemon_threads = True
            self._bridge_server = srv
            threading.Thread(target=srv.serve_forever, daemon=True).start()
        except OSError:
            self._safe_ui(lambda: self.bridge_lbl.config(
                text=f"⚠️ Puerto {LIVE_BRIDGE_PORT} ocupado (usando OCR)", fg="#FFB74D"
            ) if hasattr(self, "bridge_lbl") else None)

    def scan_full_web_table(self, preserve_done=False):
        """Escanea toda la tabla web: usa Web Bridge en tiempo real (<1ms) o WinOCR + scroll como respaldo."""
        if self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC:
            target = self._worker_filter_cache
            is_specific = target.strip().lower() not in ("", "auto")
            wname, chosen_obj = _select_bridge_worker(self._bridge_payload, target_worker=target)
            _, rows = parse_live_bridge_payload(self._bridge_payload, target_worker=target)
            if chosen_obj is not None or is_specific:
                total_ch = self._apply_bridge_rows(rows, preserve_done=preserve_done)
                if chosen_obj is None:
                    avail = ", ".join(_list_bridge_worker_names(self._bridge_payload)) or "ninguna"
                    msg = f"⚠️ Cuenta '{target}' no encontrada en la web (disponibles: {avail})"
                    self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#FBBF24"))
                    self.set_status(msg, "#FBBF24")
                elif not rows:
                    p_lbl = "PAUSADO" if chosen_obj.get("paused") else "en espera"
                    msg = f"⚡ Web Bridge ({wname}) | 0 mapas asignados ({p_lbl})"
                    self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#94A3B8"))
                    self.set_status(msg, "#94A3B8")
                else:
                    msg = f"⚡ Web Bridge en vivo | {wname} | {len(self.entries)} mapas · {total_ch} canales (0 OCR)"
                    self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#69F0AE"))
                    self.set_status(msg, "#69F0AE")
                return (len(self.entries), total_ch, "WebBridge")

        box = self._get_board_crop_box()
        board_cx = box["left"] + box["width"] // 2
        board_cy = box["top"] + box["height"] // 2

        if self._scroll_top_cache:
            pyautogui.moveTo(board_cx, board_cy)
            time.sleep(0.15)
            pyautogui.scroll(1500)
            time.sleep(0.25)
            pyautogui.scroll(1500)
            time.sleep(0.32)

        new_entries = []
        new_by_key = {}
        last_region = ""
        found_worker = False
        prev_hash = None
        mode_txt = "Claro"

        for page_idx in range(10):
            if self.stop_requested:
                break
            img, box = self.grab_board_image()
            parsed = extract_live_rows_from_image(
                img,
                board_origin=(box["left"], box["top"]),
                target_worker=self.worker_filter_var.get().strip() or "auto",
                already_found_worker=(page_idx > 0 and found_worker),
                initial_region=last_region,
                is_scrolled_page=(page_idx > 0),
            )
            mode_txt = "Claro" if parsed["mode"] == "light" else "Oscuro"
            if parsed["worker"]:
                found_worker = True
            if parsed["last_region"]:
                last_region = parsed["last_region"]

            for r in parsed["rows"]:
                k = r["key"]
                if preserve_done and k in self.entries_by_key:
                    ent = self.entries_by_key[k]
                    ent.region = r.get("region", ent.region)
                    ent.click_x = r["click_x"]
                    ent.click_y = r["click_y"]
                    ent.has_fsr = bool(r.get("fsr", False))
                    ent.fsr_channels = _normalize_fsr_channels(r.get("fsr_channels"))
                    ent.fsr_requester = str(r.get("fsr_requester") or "")
                    for ch_v in r["channels"]:
                        if ch_v not in ent.channels:
                            ent.channels.append(ch_v)
                    if ent.status == "Casteado" and any(ch_v not in ent.cast_channels for ch_v in ent.channels):
                        ent.status = "Pendiente"
                    if k not in new_by_key:
                        new_entries.append(ent)
                        new_by_key[k] = ent
                else:
                    if k not in new_by_key:
                        ent = LiveMapEntry(
                            k, r["label"], r["channels"], r["click_x"], r["click_y"],
                            region=r.get("region", ""),
                            has_fsr=bool(r.get("fsr", False)),
                            fsr_channels=r.get("fsr_channels"),
                            fsr_requester=r.get("fsr_requester", ""),
                        )
                        new_entries.append(ent)
                        new_by_key[k] = ent
                    else:
                        ent = new_by_key[k]
                        if not ent.region and r.get("region"):
                            ent.region = r["region"]
                        if r.get("fsr"):
                            ent.has_fsr = True
                            for fv in _normalize_fsr_channels(r.get("fsr_channels")):
                                if fv not in ent.fsr_channels:
                                    ent.fsr_channels.append(fv)
                        for ch_v in r["channels"]:
                            if ch_v not in ent.channels:
                                ent.channels.append(ch_v)

            if parsed["reached_next_worker"]:
                break
            cur_hash = hashlib.md5(img.resize((120, 120)).tobytes()).hexdigest()
            if prev_hash is not None and cur_hash == prev_hash:
                break
            prev_hash = cur_hash
            self.set_status(f"📜 Escaneando tabla web completa (pág. {page_idx + 1})...", "#FFD54F")
            pyautogui.moveTo(board_cx, board_cy)
            pyautogui.scroll(-380)
            time.sleep(0.42)

        # Si OCR devolvió 0 filas, jamás borrar los mapas existentes:
        # 1) Reintentar último payload del Web Bridge aunque sea antiguo.
        # 2) Si sigue vacío, conservar la lista previa y resetear estados si no se preserva.
        if not new_entries:
            if self._bridge_payload is not None:
                wname, rows = parse_live_bridge_payload(self._bridge_payload, target_worker=self._worker_filter_cache)
                if rows:
                    total_ch = self._apply_bridge_rows(rows, preserve_done=preserve_done)
                    msg = f"⚡ Web Bridge (última copia) | {wname} | {len(self.entries)} mapas · {total_ch} canales"
                    self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#69F0AE"))
                    self.set_status(msg, "#69F0AE")
                    return (len(self.entries), total_ch, "WebBridgeCached")
            if self.entries:
                with self._entries_lock:
                    if not preserve_done:
                        for ent in self.entries:
                            ent.status = "Pendiente"
                            ent.cast_channels.clear()
                            ent.timer_end = None
                    total_ch = sum(len(e.channels) for e in self.entries)
                self._safe_ui(self.refresh_treeview)
                msg = f"⚠️ Escaneo sin cambios — conservando {len(self.entries)} mapas previos · {total_ch} ch"
                self.log_event(msg)
                self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#FFB74D"))
                self.set_status(msg, "#FFB74D")
                return (len(self.entries), total_ch, "Cached")

        # Preservar el orden exacto de la tabla web
        self.entries = new_entries
        self.entries_by_key = {e.key: e for e in self.entries}
        self.last_scan_time = time.time()
        self._safe_ui(self.refresh_treeview)
        total_ch = sum(len(e.channels) for e in self.entries)
        msg = f"Modo {mode_txt} | {len(self.entries)} mapas cargados · {total_ch} canales (orden web)"
        self._safe_ui(lambda m=msg: self.preview_lbl.config(text=m, fg="#69F0AE" if self.entries else "#FFB74D"))
        self.set_status(f"✅ {msg}", "#00E5FF" if self.entries else "#FFB74D")
        return (len(self.entries), total_ch, mode_txt)

    def trigger_preview_scan(self):
        def _scan():
            self.set_status("👁️ Escaneando tabla web completa...", "#FFD54F")
            self.scan_full_web_table(preserve_done=False)

        threading.Thread(target=_scan, daemon=True).start()

    def _ensure_priority_watch_state(self):
        if not hasattr(self, "_priority_watch_channels") or self._priority_watch_channels is None:
            self._priority_watch_channels = {}
        if not hasattr(self, "_priority_watch_keys") or self._priority_watch_keys is None:
            self._priority_watch_keys = set()
        if not hasattr(self, "_active_red_watch_targets") or self._active_red_watch_targets is None:
            self._active_red_watch_targets = set()
        if not hasattr(self, "_watch_armed_this_round") or self._watch_armed_this_round is None:
            self._watch_armed_this_round = set()

    def _sync_priority_watch_keys(self):
        self._ensure_priority_watch_state()
        self._priority_watch_keys = {k for (k, _c), rem in self._priority_watch_channels.items() if rem > 0}

    def _prune_removed_targets(self, active_rows):
        """Limpia fallos previos, watches y estados obsoletos de canales/mapas que ya terminaron y salieron de la web."""
        if active_rows is None:
            return False
        self._ensure_priority_watch_state()
        active_map_keys = set()
        active_chs_by_map = {}
        active_order_by_map = {}
        active_pairs = set()
        for r in active_rows:
            if not isinstance(r, dict):
                continue
            mk = r.get("key")
            if not mk:
                continue
            active_map_keys.add(mk)
            raw_chs = [int(c) for c in (r.get("channels") or ())]
            chs = set(raw_chs)
            active_chs_by_map[mk] = chs
            active_order_by_map[mk] = raw_chs
            for c in chs:
                active_pairs.add((mk, c))

        prev_chs_by_map = getattr(self, "_last_bridge_chs_by_map", None) or {}
        changed = False
        watch_changed = False
        removed_map_keys = set(prev_chs_by_map.keys()) - active_map_keys
        removed_chs_by_map = {}
        for mk, prev_chs in prev_chs_by_map.items():
            if mk in active_chs_by_map:
                gone = set(prev_chs or ()) - active_chs_by_map[mk]
                if gone:
                    removed_chs_by_map.setdefault(mk, set()).update(gone)

        for key_t in list(self._priority_watch_channels.keys()):
            mk, ch_i = key_t
            remove = False
            if ch_i == 0:
                if mk not in active_map_keys:
                    remove = True
                else:
                    prev_chs = prev_chs_by_map.get(mk)
                    if prev_chs and prev_chs.isdisjoint(active_chs_by_map.get(mk, set())):
                        remove = True
            else:
                if (mk, ch_i) not in active_pairs:
                    remove = True
            if remove:
                self._priority_watch_channels.pop(key_t, None)
                self._watch_armed_this_round.discard(key_t)
                changed = True
                watch_changed = True
        for key_t in list(self._active_red_watch_targets):
            mk, ch_i = key_t
            remove = False
            if ch_i == 0:
                if mk not in active_map_keys:
                    remove = True
                else:
                    prev_chs = prev_chs_by_map.get(mk)
                    if prev_chs and prev_chs.isdisjoint(active_chs_by_map.get(mk, set())):
                        remove = True
            else:
                if (mk, ch_i) not in active_pairs:
                    remove = True
            if remove:
                self._active_red_watch_targets.discard(key_t)
                changed = True
        if watch_changed:
            self._sync_priority_watch_keys()

        if hasattr(self, "_town_fsr_fail_until") and isinstance(self._town_fsr_fail_until, dict):
            for pair in list(self._town_fsr_fail_until.keys()):
                if pair not in active_pairs:
                    self._town_fsr_fail_until.pop(pair, None)
        if hasattr(self, "_fsr_done_this_round") and isinstance(self._fsr_done_this_round, set):
            for pair in list(self._fsr_done_this_round):
                if pair not in active_pairs:
                    self._fsr_done_this_round.discard(pair)

        with self._entries_lock:
            cur_active = getattr(self, "_current_active_key", None)
            for mk in list(getattr(self, "_active_visited_keys", ())):
                if mk not in active_map_keys:
                    self._active_visited_keys.discard(mk)
                    changed = True
            for mk in list(getattr(self, "_active_deferred_keys", ())):
                if mk not in active_map_keys:
                    self._active_deferred_keys.discard(mk)
                    changed = True
            watch_sync_needed = False
            for ent in list(self.entries_by_key.values()):
                if ent.key in active_chs_by_map:
                    live_chs = active_chs_by_map[ent.key]
                    old_failed = set(getattr(ent, "failed_channels", ()))
                    old_complaint = {int(c) for c in (getattr(ent, "complaint_channels", None) or ())}
                    gone_chs = (
                        {int(c) for c in (ent.channels or ())}
                        | set(ent.cast_channels)
                        | old_failed
                        | old_complaint
                    ) - live_chs
                    if gone_chs:
                        removed_chs_by_map.setdefault(ent.key, set()).update(gone_chs)
                        ent.cast_channels.difference_update(gone_chs)
                        if hasattr(ent, "failed_channels"):
                            ent.failed_channels.difference_update(gone_chs)
                        if hasattr(ent, "complaint_channels") and ent.complaint_channels:
                            ent.complaint_channels = [int(c) for c in ent.complaint_channels if int(c) in live_chs]
                        if (
                            not getattr(ent, "complaint_channels", None)
                            and getattr(ent, "alert_red", False)
                            and (ent.key, 0) not in self._active_red_watch_targets
                            and not any((ent.key, int(c)) in self._active_red_watch_targets for c in live_chs)
                        ):
                            ent.alert_red = False
                        if ent.key != cur_active:
                            filtered_chs = [int(c) for c in (ent.channels or ()) if int(c) in live_chs]
                            ent.channels = filtered_chs if filtered_chs else list(active_order_by_map.get(ent.key) or ())
                        if old_failed and not getattr(ent, "failed_channels", None):
                            if (ent.key, 0) not in self._active_red_watch_targets and (ent.key, 0) in self._priority_watch_channels:
                                self._priority_watch_channels.pop((ent.key, 0), None)
                                self._watch_armed_this_round.discard((ent.key, 0))
                                watch_sync_needed = True
                        if "error" in (ent.status or "").lower() and not getattr(ent, "failed_channels", None):
                            ent.status = "Casteado" if (live_chs and all(c in ent.cast_channels for c in live_chs)) else "Pendiente"
                        changed = True
                else:
                    removed_map_keys.add(ent.key)
                    ent_changed = False
                    if getattr(ent, "failed_channels", None):
                        ent.failed_channels.clear()
                        ent_changed = True
                    if getattr(ent, "alert_red", False):
                        ent.alert_red = False
                        ent_changed = True
                    if getattr(ent, "complaint_channels", None):
                        ent.complaint_channels = []
                        ent_changed = True
                    if ent.key != cur_active:
                        if ent.cast_channels:
                            ent.cast_channels.clear()
                            ent_changed = True
                        if ent.timer_end is not None:
                            ent.timer_end = None
                            ent_changed = True
                        if (
                            "error" in (ent.status or "").lower()
                            or ent.status in ("Casteado", "Próximo ciclo", "Proximo ciclo")
                        ):
                            ent.status = "Pendiente"
                            ent_changed = True
                    if ent_changed:
                        changed = True
            if watch_sync_needed:
                self._sync_priority_watch_keys()

        metrics = getattr(self, "_metrics", None)
        if metrics is not None and hasattr(metrics, "clear_strict_channel_rules"):
            for mk in removed_map_keys:
                metrics.clear_strict_channel_rules(mk, None)
            for mk, gone_chs in removed_chs_by_map.items():
                if gone_chs and mk not in removed_map_keys:
                    metrics.clear_strict_channel_rules(mk, gone_chs)

        self._last_bridge_chs_by_map = active_chs_by_map
        return changed

    def _arm_channel_watch(self, map_key, channels=None, rounds=PRIORITY_WATCH_ROUNDS, mark_armed_this_round=False):
        if not map_key:
            return
        self._ensure_priority_watch_state()
        targets = [int(c) for c in (channels or []) if isinstance(c, int) and 1 <= c <= 31] or [0]
        r_val = max(1, int(rounds))
        for c in targets:
            key_t = (map_key, c)
            self._priority_watch_channels[key_t] = max(int(self._priority_watch_channels.get(key_t, 0)), r_val)
            if mark_armed_this_round:
                self._watch_armed_this_round.add(key_t)
        self._sync_priority_watch_keys()

    def _is_channel_watched(self, map_key, ch):
        self._ensure_priority_watch_state()
        try:
            ch_i = int(ch)
        except Exception:
            ch_i = 0
        return (
            int(self._priority_watch_channels.get((map_key, ch_i), 0)) > 0
            or int(self._priority_watch_channels.get((map_key, 0), 0)) > 0
        )

    def _get_channel_watch_remaining(self, map_key, ch):
        self._ensure_priority_watch_state()
        try:
            ch_i = int(ch)
        except Exception:
            ch_i = 0
        return max(
            int(self._priority_watch_channels.get((map_key, ch_i), 0)),
            int(self._priority_watch_channels.get((map_key, 0), 0)),
        )

    def _consume_channel_watch_round(self, map_key, ch, map_label="", is_retry=False):
        self._ensure_priority_watch_state()
        try:
            ch_i = int(ch)
        except Exception:
            return
        key_t = (map_key, ch_i)
        if key_t not in self._priority_watch_channels:
            return
        if is_retry and key_t in self._watch_armed_this_round:
            return
        rem = int(self._priority_watch_channels.get(key_t, 0)) - 1
        if rem <= 0:
            self._priority_watch_channels.pop(key_t, None)
            self.log_event(f"✅ {map_label or map_key} CH.{ch_i}: verificación estricta completada ({PRIORITY_WATCH_ROUNDS}/{PRIORITY_WATCH_ROUNDS} recorridos) -> casteo normal.")
        else:
            self._priority_watch_channels[key_t] = rem
            self.log_event(f"🛡️ {map_label or map_key} CH.{ch_i}: verificación estricta OK (queda {rem} recorrido).")
        self._sync_priority_watch_keys()

    def _consume_map_wide_watch_round(self, map_key, map_label="", is_retry=False):
        self._ensure_priority_watch_state()
        key_t = (map_key, 0)
        if key_t not in self._priority_watch_channels:
            return
        if is_retry and key_t in self._watch_armed_this_round:
            return
        rem = int(self._priority_watch_channels.get(key_t, 0)) - 1
        if rem <= 0:
            self._priority_watch_channels.pop(key_t, None)
            self.log_event(f"✅ {map_label or map_key}: verificación estricta de mapa completada ({PRIORITY_WATCH_ROUNDS}/{PRIORITY_WATCH_ROUNDS} recorridos) -> casteo normal.")
        else:
            self._priority_watch_channels[key_t] = rem
            self.log_event(f"🛡️ {map_label or map_key}: verificación estricta de mapa OK (queda {rem} recorrido).")
        self._sync_priority_watch_keys()

    def _entry_tag(self, ent, now=None):
        if now is None:
            now = time.time()
        st = ent.status.lower()
        if "curso" in st or "reintentando" in st:
            return "en_curso"
        if "error" in st or "detenido" in st:
            return "error"
        if "próximo" in st or "proximo" in st:
            return "proximo"
        if ent.timer_end and (ent.timer_end - now) <= 0:
            return "expirado"
        if "casteado" in st:
            return "casteado"
        if getattr(ent, "has_fsr", False):
            return "fsr"
        if ent.key in getattr(self, "_priority_watch_keys", ()):
            return "alerta"
        return "pendiente"

    def refresh_treeview(self):
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        now = time.time()
        active_iid = None
        watch_map = getattr(self, "_priority_watch_channels", {}) or {}
        for idx, ent in enumerate(self.entries):
            timer_txt = "--:--"
            if ent.timer_end:
                rem = int(ent.timer_end - now)
                timer_txt = f"{rem // 60:02d}:{rem % 60:02d}" if rem > 0 else "00:00 (EXP)"
            tag = self._entry_tag(ent, now)
            iid = str(idx)
            if tag == "en_curso":
                active_iid = iid
            has_fsr = bool(getattr(ent, "has_fsr", False))
            is_error = ("error" in (ent.status or "").lower())
            watched_chs = {c for (k, c), r_rem in watch_map.items() if k == ent.key and r_rem > 0}
            has_alert = bool(watched_chs)
            map_wide_watch = 0 in watched_chs
            fsr_chs = set(getattr(ent, "fsr_channels", ()) or ())
            skull_img = getattr(self, "_skull_icon_18", None)
            fsr_img = getattr(self, "_fsr_icon_20", None)
            row_image = None
            if is_error and skull_img is not None:
                row_image = skull_img
            elif has_fsr and fsr_img is not None:
                row_image = fsr_img
            prefix = ""
            if is_error and skull_img is None:
                prefix += "💀"
            if has_fsr:
                prefix += "🔥"
            if has_alert:
                prefix += "⚠️"
            map_txt = f"{prefix} {ent.label}" if prefix else ent.label
            status_disp = ent.status

            def _fmt_ch(c):
                is_f = c in fsr_chs
                is_w = (c in watched_chs) or map_wide_watch
                if is_f and is_w:
                    return f"🔥⚠️{c}"
                if is_f:
                    return f"🔥{c}"
                if is_w:
                    return f"⚠️{c}"
                return str(c)

            ch_txt = ", ".join(_fmt_ch(c) for c in ent.channels)
            if has_fsr and not fsr_chs:
                ch_txt = f"{ch_txt} 🔥"
            insert_kw = {
                "iid": iid,
                "text": "",
                "values": (idx + 1, map_txt, ch_txt, status_disp, timer_txt),
                "tags": (tag,),
            }
            if row_image is not None:
                insert_kw["image"] = row_image
            self.tree.insert("", "end", **insert_kw)
        if active_iid is not None:
            try:
                self.tree.see(active_iid)
            except Exception:
                pass

    def reset_entries(self):
        with self._entries_lock:
            self.entries.clear()
            self.entries_by_key.clear()
            self._active_visited_keys.clear()
            self._active_deferred_keys.clear()
            self._current_active_key = None
            self._last_live_merge_ts = 0.0
        self._seen_fsr_keys.clear()
        self._active_fsr_requests = []
        self._worker_fsr_status = ""
        self._fsr_done_this_round.clear()
        self._last_town_fsr_check_ts = 0.0
        self._last_town_fsr_pending_keys.clear()
        self._town_fsr_fail_until.clear()
        self._ensure_priority_watch_state()
        self._priority_watch_channels.clear()
        self._priority_watch_keys.clear()
        self._active_red_watch_targets.clear()
        self._watch_armed_this_round.clear()
        self._last_bridge_chs_by_map = {}
        self._safe_ui(self._refresh_fsr_banner_ui)
        self.current_map_key = None
        self.current_map_label = None
        self._last_teleported_map_key = ""
        self._last_teleported_map_label = ""
        self._force_next_channel_verify = False
        self._onnx_ds_lock = threading.RLock()
        self._onnx_ds_last_ts = {}
        self._onnx_ds_cap_logged = False
        self.current_channel = None
        self.last_scan_time = 0.0
        self.update_memory_badge()
        self.refresh_treeview()
        self.set_status("🔄 Lista y memoria limpiadas. Pulsa 'Escanear Todo' o inicia con 0.", "#00E5FF")

    def start_live_clock(self):
        now = time.time()
        self._prune_expired_bridge_commands()
        # Actualización periódica automática cada 15s desde Web Bridge (en reposo o durante la ronda)
        if self._bridge_payload is not None and (now - self._bridge_ts) <= BRIDGE_STALE_SEC:
            if (now - self._last_live_merge_ts) >= LIVE_REFRESH_INTERVAL_SEC:
                self.refresh_from_bridge_live(force=False)
        # Sondeo periódico CV en segundo plano cada 12s para mostrar si FSR está Listo o en CD real en juego
        if CV_VISION and vision_cv is not None and (now - float(getattr(self, "_fsr_probe_last_ts", 0.0) or 0.0)) >= 12.0:
            self._probe_fsr_status_async()
        with self._entries_lock:
            snapshot = list(self.entries)
        if snapshot:
            for idx, ent in enumerate(snapshot):
                timer_txt = "--:--"
                if ent.timer_end:
                    rem = int(ent.timer_end - now)
                    timer_txt = f"{rem // 60:02d}:{rem % 60:02d}" if rem > 0 else "00:00 (EXP)"
                try:
                    iid = str(idx)
                    self.tree.set(iid, "timer", timer_txt)
                    self.tree.item(iid, tags=(self._entry_tag(ent, now),))
                except Exception:
                    pass
        self._update_live_pills_ui()
        tab_now = getattr(self, "_active_tab", "live")
        if tab_now == "metrics":
            self._refresh_metrics_ui()
        elif tab_now == "memory":
            self._refresh_memory_ui()
        try:
            self.root.after(1000, self.start_live_clock)
        except (RuntimeError, tk.TclError):
            pass

    def _update_live_pills_ui(self):
        try:
            T = getattr(self, "_ui_colors", UI_THEMES["dark"])
            # Estado global en el header
            if hasattr(self, "live_state_badge"):
                if getattr(self, "_guardian_waiting_game", False):
                    self.live_state_badge.config(text="● GUARDIÁN", fg=T["AMBER_FG"], bg=T["AMBER_BG"], highlightbackground=T["AMBER_BD"])
                elif self.is_running and self.next_cycle_timestamp and time.time() < self.next_cycle_timestamp and not getattr(self, "_current_active_key", None):
                    self.live_state_badge.config(text="● ESPERA CIUDAD", fg=T["BLUE_PILL_FG"], bg=T["BLUE_PILL_BG"], highlightbackground=T["BLUE_PILL_BD"])
                elif self.is_running:
                    self.live_state_badge.config(text="● EN RECORRIDO", fg=T["EMERALD_FG"], bg=T["EMERALD_BG"], highlightbackground=T["EMERALD_BD"])
                else:
                    self.live_state_badge.config(text="● LISTO", fg=T["IDLE_PILL_FG"], bg=T["IDLE_PILL_BG"], highlightbackground=T["IDLE_PILL_BD"])

            if hasattr(self, "fsr_state_pill"):
                active_fsr = list(getattr(self, "_active_fsr_requests", None) or ())
                fsr_pill_img = getattr(self, "_fsr_icon_16", None)
                eff_state, _eff_src = self._get_effective_fsr_state()
                self._sync_fsr_ui_texts()
                if active_fsr:
                    if eff_state == "ON_CD":
                        self.fsr_state_pill.config(
                            image="", compound="none",
                            text=f"⏳ FSR CD ({len(active_fsr)} req.)",
                            fg=T["AMBER_FG"], bg=T["AMBER_BG"], highlightbackground=T["AMBER_BD"],
                        )
                    elif fsr_pill_img is not None:
                        self.fsr_state_pill.config(
                            image=fsr_pill_img, compound="left",
                            text=f" FSR: {len(active_fsr)} req.",
                            fg=T["FSR_FG"], bg=T["AMBER_BG"], highlightbackground=T["AMBER_BD"],
                        )
                    else:
                        self.fsr_state_pill.config(
                            image="", compound="none",
                            text=f"🔥 FSR: {len(active_fsr)} req.",
                            fg=T["FSR_FG"], bg=T["AMBER_BG"], highlightbackground=T["AMBER_BD"],
                        )
                else:
                    ftxt = getattr(self, "_last_fsr_pill_text", "FSR: --")
                    flow = ftxt.lower()
                    if "listo" in flow:
                        self.fsr_state_pill.config(image="", compound="none", text=f"● {ftxt.lstrip('🔥● ')}", fg=T["EMERALD_FG"], bg=T["EMERALD_BG"], highlightbackground=T["EMERALD_BD"])
                    elif "cd" in flow or "espera" in flow:
                        self.fsr_state_pill.config(image="", compound="none", text=ftxt, fg=T["AMBER_FG"], bg=T["AMBER_BG"], highlightbackground=T["AMBER_BD"])
                    else:
                        self.fsr_state_pill.config(image="", compound="none", text=ftxt, fg=T["IDLE_PILL_FG"], bg=T["IDLE_PILL_BG"], highlightbackground=T["IDLE_PILL_BD"])

            metrics = getattr(self, "_metrics", None)
            if hasattr(self, "fam_state_pill"):
                if not getattr(self, "_auto_familiar_cache", False):
                    self.fam_state_pill.config(
                        text="🐾 Fam: OFF",
                        fg=T["IDLE_PILL_FG"], bg=T["CARD"], highlightbackground=T["BORDER"],
                    )
                else:
                    rem_sec = self._get_familiar_remaining_seconds()
                    if rem_sec <= 0.0:
                        self.fam_state_pill.config(
                            text="🐾 Fam: Ahora",
                            fg=T["VIOLET_FG"], bg=T["VIOLET_BG"], highlightbackground=T["VIOLET_BD"],
                        )
                    else:
                        import math as _math
                        rem_min = max(1, int(_math.ceil(rem_sec / 60.0)))
                        self.fam_state_pill.config(
                            text=f"🐾 Fam: {rem_min}m",
                            fg=T["EMERALD_FG"], bg=T["EMERALD_BG"], highlightbackground=T["EMERALD_BD"],
                        )
            if hasattr(self, "streak_pill") and metrics is not None:
                st = int(getattr(metrics, "current_clean_streak", 0) or 0)
                if st >= 2:
                    self.streak_pill.config(text=f"✨ Racha: {st}", fg=T["EMERALD_FG"], bg=T["EMERALD_BG"], highlightbackground=T["EMERALD_BD"])
                elif st == 1:
                    self.streak_pill.config(text=f"✨ Racha: {st}", fg=T["BLUE_PILL_FG"], bg=T["BLUE_PILL_BG"], highlightbackground=T["BLUE_PILL_BD"])
                else:
                    self.streak_pill.config(text=f"✨ Racha: {st}", fg=T["IDLE_PILL_FG"], bg=T["CARD"], highlightbackground=T["BORDER"])
            with self._entries_lock:
                n_maps = len(self.entries)
                n_ch = sum(len(e.channels) for e in self.entries)
                n_done = sum(1 for e in self.entries if "casteado" in (e.status or "").lower())
            if hasattr(self, "live_progress_lbl"):
                all_done = (n_maps > 0 and n_done == n_maps)
                self.live_progress_lbl.config(
                    text=f"({n_done}/{n_maps})",
                    fg=T["EMERALD_FG"] if all_done else T["BLUE_PILL_FG"],
                    bg=T["EMERALD_BG"] if all_done else T["BLUE_PILL_BG"],
                    highlightbackground=T["EMERALD_BD"] if all_done else T["BLUE_PILL_BD"],
                )
            target_sec = parse_interval_seconds(getattr(self, "_interval_text_cache", "8:30"), default_sec=510.0)
            est_sec = metrics.estimate_cycle_seconds(n_maps, n_ch) if metrics is not None else 0.0
            if hasattr(self, "load_est_lbl"):
                tm, ts = divmod(int(round(target_sec)), 60)
                if n_maps == 0:
                    self.load_est_lbl.config(text=f"⏱ Carga: -- / {tm}:{ts:02d}", fg=T["BLUE_PILL_FG"], bg=T["BLUE_PILL_BG"], highlightbackground=T["BLUE_PILL_BD"])
                else:
                    em, es = divmod(int(round(est_sec)), 60)
                    over = est_sec > target_sec
                    warn = " ⚠" if over else ""
                    self.load_est_lbl.config(
                        text=f"⏱ ~{em}m{es:02d}s / {tm}:{ts:02d}{warn}",
                        fg=T["ERR_FG"] if over else T["BLUE_PILL_FG"],
                        bg=T["RED_BTN_BG"] if over else T["BLUE_PILL_BG"],
                        highlightbackground=T["RED_BTN_BD"] if over else T["BLUE_PILL_BD"],
                    )
            if hasattr(self, "load_bar_canvas"):
                cw = max(60, int(self.load_bar_canvas.winfo_width() or 300))
                self.load_bar_canvas.delete("all")
                if n_maps > 0 and target_sec > 0:
                    ratio = max(0.0, min(1.0, est_sec / target_sec))
                    bar_color = "#EF4444" if est_sec > target_sec else ("#F59E0B" if ratio >= 0.80 else "#10B981")
                    self.load_bar_canvas.create_rectangle(0, 0, int(cw * ratio), 6, fill=bar_color, outline="")
        except Exception:
            pass

    def _render_metrics_chart(self, history, target_sec):
        if not hasattr(self, "metrics_chart_canvas"):
            return
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        c = self.metrics_chart_canvas
        try:
            c.delete("all")
            w = max(240, int(c.winfo_width() or 560))
            h = max(60, int(c.winfo_height() or 84))
            pad_l, pad_r, pad_t, pad_b = 34, 10, 10, 18
            plot_w = max(40, w - pad_l - pad_r)
            plot_h = max(24, h - pad_t - pad_b)
            rows = list(history)[-15:]
            if not rows:
                c.create_text(w // 2, h // 2, text="Sin rondas registradas todavía", fill=T["MUTED"], font=("Segoe UI", 8))
                return
            max_val = max(float(target_sec or 60.0) * 1.15, max(float(r["duration_sec"]) for r in rows) * 1.15, 30.0)
            if target_sec and target_sec > 0:
                ty = pad_t + plot_h * (1.0 - min(1.0, float(target_sec) / max_val))
                c.create_line(pad_l, ty, w - pad_r, ty, fill=T["INFO_FG"], dash=(4, 3), width=1)
                tm, ts = divmod(int(round(target_sec)), 60)
                c.create_text(pad_l - 4, ty, text=f"{tm}:{ts:02d}", fill=T["INFO_FG"], anchor="e", font=("Segoe UI", 6, "bold"))
            c.create_line(pad_l, pad_t + plot_h, w - pad_r, pad_t + plot_h, fill=T["AXIS_COL"], width=1)
            slot_w = plot_w / max(1, len(rows))
            bar_w = max(8, min(28, slot_w * 0.68))
            for idx, r in enumerate(rows):
                dur = max(0.0, float(r["duration_sec"]))
                bh = max(3.0, plot_h * min(1.0, dur / max_val))
                cx = pad_l + idx * slot_w + slot_w / 2.0
                x0 = cx - bar_w / 2.0
                x1 = cx + bar_w / 2.0
                y1 = pad_t + plot_h
                y0 = y1 - bh
                if r.get("aborted"):
                    col = "#EF4444"
                elif r.get("errors", 0) > 0 or r.get("recovered", 0) > 0:
                    col = "#F59E0B"
                else:
                    col = "#10B981"
                c.create_rectangle(x0, y0, x1, y1, fill=col, outline="")
                c.create_text(cx, y1 + 8, text=f"#{r.get('round', idx + 1)}", fill=T["MUTED"], font=("Segoe UI", 6))
        except Exception:
            pass

    def _render_error_breakdown_chart(self, breakdown):
        if not hasattr(self, "metrics_error_chart_canvas"):
            return
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        c = self.metrics_error_chart_canvas
        try:
            c.delete("all")
            w = max(260, int(c.winfo_width() or 560))
            h = max(72, int(c.winfo_height() or 96))
            items = sorted(
                (breakdown or {}).items(),
                key=lambda kv: (-int(kv[1].get("count", 0)), kv[0]),
            )[:5]
            if not items:
                c.create_text(w // 2, h // 2, text="Sin errores registrados en esta sesión", fill=T["OK_FG"], font=("Segoe UI", 8, "bold"))
                return
            max_c = max(1, max(int(v.get("count", 0)) for _, v in items))
            bx0, bx1 = 122, w - 54
            plot_h = h - 16
            row_h = max(18, min(22, plot_h // max(1, len(items))))
            y_cur = 8
            for kind, info in items:
                cnt = int(info.get("count", 0))
                res = int(info.get("resolved", 0))
                lbl = ERROR_KIND_LABELS.get(kind, kind)[:16]
                c.create_text(10, y_cur + row_h // 2, text=lbl, fill=T["TEXT"], anchor="w", font=("Segoe UI", 7, "bold"))
                c.create_rectangle(bx0, y_cur + 4, bx1, y_cur + row_h - 4, fill=T["TRACK_BG"], outline="")
                tw = max(4, int((bx1 - bx0) * (cnt / float(max_c))))
                c.create_rectangle(bx0, y_cur + 4, bx0 + tw, y_cur + row_h - 4, fill="#F59E0B", outline="")
                if res > 0:
                    rw = max(4, int((bx1 - bx0) * (min(cnt, res) / float(max_c))))
                    c.create_rectangle(bx0, y_cur + 4, bx0 + rw, y_cur + row_h - 4, fill="#16A368", outline="")
                c.create_text(bx1 + 8, y_cur + row_h // 2, text=f"{res}/{cnt}", fill=T["SEC"], anchor="w", font=("Segoe UI", 7, "bold"))
                y_cur += row_h
        except Exception:
            pass

    def _clear_learned_rules_ui(self):
        metrics = getattr(self, "_metrics", None)
        if metrics is None:
            return
        metrics.clear_learned_rules()
        self._refresh_metrics_ui()
        self.set_status("🧠 Reglas de auto-aprendizaje reiniciadas.", "#60A5FA")

    def _refresh_metrics_ui(self):
        metrics = getattr(self, "_metrics", None)
        if metrics is None or not hasattr(self, "_kpi_labels"):
            return
        try:
            snap = metrics.get_snapshot()
            lt = snap["lifetime"]
            cap_m, cap_ch = metrics.estimate_8min_capacity()
            fmt = metrics._fmt_dur
            fam_val = f"{snap['last_familiar_gauge']}/2000" if snap["last_familiar_gauge"] is not None else "--"
            updates = {
                "rounds": (
                    f"{snap['rounds_completed']} / {snap['rounds_started']}",
                    f"Racha {snap['current_clean_streak']} (mej. {snap['best_clean_streak']}) · {fmt(snap['avg_round_sec'])}",
                ),
                "channels": (
                    f"{snap['channels_ok']} ({snap['success_rate_pct']:.1f}%)",
                    f"{snap['channels_failed']} err · {snap['channels_per_min']:.1f} ch/m",
                ),
                "maps": (
                    f"{snap['maps_ok']} ({snap['map_success_rate_pct']:.1f}%)",
                    f"1.º {snap['first_try_map_rate_pct']:.0f}% · rec. {snap['maps_recovered']}",
                ),
                "speed": (
                    f"CH {snap['ch_p50_sec']:.1f}s",
                    f"P95 {snap['ch_p95_sec']:.1f}s · TP {snap['tp_p50_sec']:.1f}/{snap['tp_p95_sec']:.1f}s",
                ),
                "fsr": (
                    f"{snap['fsr_cast_ok']} / {snap['frenzy_casts']}",
                    f"Web✓ {snap['fsr_web_confirmed']} · rec. {snap['frenzy_recasts']}",
                ),
                "ocr": (
                    f"{snap['minimap_checks_ok']} OK · {snap['wrong_map_prevented']} ev.",
                    f"Portapap. {snap['stale_clipboard_caught']} · mis. {snap['minimap_checks_mismatch']}",
                ),
                "incidents": (
                    f"💀{snap['deaths_revived']} 🛡{snap['escape_menus_closed']} ↻{snap['screen_recoveries']}",
                    f"GoNow:{snap['go_now_clicks']} Exc:{snap['exceptions_caught']} G:{snap['guardian_alerts']}/{snap['guardian_resumes']}",
                ),
                "session": (
                    fmt(snap["uptime_sec"]),
                    f"Hoy:{lt['today_channels']}ch · Fam:{fam_val}",
                ),
            }
            for k, (vt, st) in updates.items():
                if k in self._kpi_labels:
                    self._kpi_labels[k][0].config(text=vt)
                    self._kpi_labels[k][1].config(text=st)
            if hasattr(self, "_metrics_cap_lbl"):
                self._metrics_cap_lbl.config(text=f"Cap. 8m: ~{cap_m} mapas / {cap_ch} ch")
            if hasattr(self, "_metrics_util_lbl"):
                self._metrics_util_lbl.config(
                    text=f"Uso activo: {snap['active_utilization_pct']:.0f}% · Espera: {fmt(snap['total_town_wait_sec'])}"
                )
            if hasattr(self, "_problem_ch_lbl"):
                if snap["top_failed_channels"]:
                    ch_txt = " · ".join(f"CH.{c:02d} ({n})" for c, n in snap["top_failed_channels"])
                    self._problem_ch_lbl.config(text=f"⚠️ Canales con más fallos: {ch_txt}", fg="#FDA4AF")
                else:
                    self._problem_ch_lbl.config(text="✅ Sin fallos de canal registrados en esta sesión.", fg="#34D399")
            target_sec = parse_interval_seconds(getattr(self, "_interval_text_cache", "8:30"), default_sec=510.0)
            self._render_metrics_chart(snap.get("round_history", []), target_sec)
            if hasattr(self, "_metrics_res_rate_lbl"):
                rr = float(snap.get("resolution_rate_pct", 100.0))
                self._metrics_res_rate_lbl.config(
                    text=f"Resolución automática: {rr:.0f}%",
                    fg=("#34D399" if rr >= 75.0 else ("#E8C476" if rr >= 40.0 else "#F87171")),
                )
            self._render_error_breakdown_chart(snap.get("error_breakdown", {}))
            if hasattr(self, "metrics_rules_tree"):
                rules = list(snap.get("learned_rules") or ())
                if hasattr(self, "_metrics_rules_cnt_lbl"):
                    self._metrics_rules_cnt_lbl.config(text=f"{len(rules)} {'regla activa' if len(rules) == 1 else 'reglas activas'}")
                for iid in self.metrics_rules_tree.get_children():
                    self.metrics_rules_tree.delete(iid)
                if not rules:
                    self.metrics_rules_tree.insert(
                        "", "end", iid="r_empty",
                        values=("—", "Sin reglas aún", "Se crean al repetirse un fallo 2+ veces.", "0"),
                        tags=("empty",),
                    )
                else:
                    for idx, lr in enumerate(rules[:30]):
                        self.metrics_rules_tree.insert(
                            "", "end", iid=f"r{idx}",
                            values=(lr.get("target", ""), f"{lr.get('issue', '')} ({lr.get('trigger_count', 0)}×)", lr.get("action_desc", ""), int(lr.get("prevented_count", 0))),
                            tags=("rule",),
                        )
            if hasattr(self, "metrics_events_tree"):
                evs = list(reversed(snap.get("recent_events") or ()))[:40]
                for iid in self.metrics_events_tree.get_children():
                    self.metrics_events_tree.delete(iid)
                if not evs:
                    self.metrics_events_tree.insert(
                        "", "end", iid="e_empty",
                        values=("--:--", "Sin incidentes", "—", "Todo funcionando correctamente.", "OK"),
                        tags=("empty",),
                    )
                else:
                    for idx, ev in enumerate(evs):
                        ts_s = time.strftime("%H:%M:%S", time.localtime(float(ev.get("ts") or 0.0)))
                        where = ev.get("map_label") or "General"
                        if ev.get("channel") is not None:
                            ch_s = f"CH.{int(ev['channel']):02d}" if isinstance(ev["channel"], int) else str(ev["channel"])
                            where = f"{where} · {ch_s}"
                        ok_ev = bool(ev.get("resolved"))
                        self.metrics_events_tree.insert(
                            "", "end", iid=f"ev{idx}",
                            values=(ts_s, ev.get("title", ""), where, ev.get("solution") or ev.get("cause") or "", "OK" if ok_ev else "Pend."),
                            tags=("ok" if ok_ev else "warn",),
                        )
            if hasattr(self, "metrics_tree"):
                for iid in self.metrics_tree.get_children():
                    self.metrics_tree.delete(iid)
                for idx, row in enumerate(snap["per_map_rows"][:50]):
                    tag = "warn" if (row["errors"] > 0 or row["complaints"] > 0) else "ok"
                    self.metrics_tree.insert(
                        "", "end", iid=f"m{idx}",
                        values=(
                            row["label"], row["visits"], row["channels_ok"],
                            f"{row['success_pct']:.0f}%", row["errors"],
                            row["complaints"], row["fsr_count"], f"{row['avg_sec']:.1f}",
                        ),
                        tags=(tag,),
                    )
        except Exception:
            pass

    def _refresh_memory_ui(self):
        rmem = getattr(self, "_route_memory", None)
        brain = getattr(self, "_map_brain", None)
        metrics = getattr(self, "_metrics", None)
        try:
            if hasattr(self, "_mem_kpi_labels"):
                self._mem_kpi_labels["routes"].config(text=str(rmem.count() if rmem is not None else 0))
                self._mem_kpi_labels["visual"].config(text=str(brain.count() if brain is not None else 0))
                if metrics is not None:
                    self._mem_kpi_labels["prevented"].config(text=str(metrics.wrong_map_prevented + metrics.stale_clipboard_caught))
                    self._mem_kpi_labels["ocr_ok"].config(text=str(metrics.minimap_checks_ok))
            if hasattr(self, "memory_tree") and rmem is not None:
                flt = ""
                if hasattr(self, "_memory_filter_var"):
                    flt = (self._memory_filter_var.get() or "").strip().lower()
                rows = rmem.snapshot_rows()
                if flt:
                    rows = [
                        r for r in rows
                        if flt in r["label"].lower()
                        or flt in r["search_term"].lower()
                        or any(flt in a.lower() for a in r["aliases"])
                    ]
                for iid in self.memory_tree.get_children():
                    self.memory_tree.delete(iid)
                for row in rows:
                    tag = "warn" if row["fail"] > 0 else "ok"
                    alias_base = ", ".join(row["aliases"]) if row["aliases"] else "—"
                    alias_txt = f"🤖 {alias_base}" if row.get("ai_learned") else alias_base
                    tp_txt = f"{row['tp_avg']:.1f}" if row["tp_avg"] > 0 else "—"
                    self.memory_tree.insert(
                        "", "end", iid=row["key"],
                        values=(
                            row["label"], row["search_term"] or "—", alias_txt,
                            row["ok"], row["fail"], f"{row['success_pct']:.0f}%", tp_txt,
                        ),
                        tags=(tag,),
                    )
        except Exception:
            pass

    def test_minimap_ocr_now(self):
        def _run():
            self.set_status("🧭 Leyendo nombre del minimapa con OCR rápido...", "#60A5FA")
            t0 = time.time()
            txt = self._read_minimap_map_name_fast()
            ms = int((time.time() - t0) * 1000)
            shown = txt.replace("\n", " / ").strip() if txt else "(sin texto legible)"
            match_txt = ""
            rmem = getattr(self, "_route_memory", None)
            if txt and rmem is not None:
                hit = rmem.lookup_by_name(txt)
                if hit:
                    match_txt = f" -> coincide: {hit[1]}"
            msg = f"OCR ({ms}ms): {shown}{match_txt}"
            self._safe_ui(lambda m=msg: self._mem_ocr_test_lbl.config(text=m, fg="#34D399" if txt else "#FBBF24") if hasattr(self, "_mem_ocr_test_lbl") else None)
            self.set_status(f"🧭 {msg}", "#34D399" if txt else "#FBBF24")

        threading.Thread(target=_run, daemon=True).start()

    def forget_selected_memory_map(self):
        rmem = getattr(self, "_route_memory", None)
        if rmem is None or not hasattr(self, "memory_tree"):
            return
        sel = self.memory_tree.selection()
        if not sel:
            self.set_status("Selecciona un mapa en la tabla de Memoria para olvidarlo.", "#FBBF24")
            return
        key = sel[0]
        rmem.forget(key)
        self._refresh_memory_ui()
        self.update_memory_badge()
        self.set_status(f"🧠 Mapa '{key}' eliminado de la memoria de ruta.", "#60A5FA")

    def clear_route_memory(self):
        rmem = getattr(self, "_route_memory", None)
        if rmem is None:
            return
        if not messagebox.askyesno("Limpiar Memoria", "¿Eliminar todos los mapas y alias recordados en la memoria de ruta?"):
            return
        rmem.clear()
        self._refresh_memory_ui()
        self.update_memory_badge()
        self.set_status("🧠 Memoria de rutas limpiada.", "#60A5FA")

    def export_metrics_csv(self):
        metrics = getattr(self, "_metrics", None)
        if metrics is None:
            return
        try:
            from tkinter import filedialog
            default_name = f"maplecast_metricas_{time.strftime('%Y%m%d_%H%M%S')}.csv"
            path = filedialog.asksaveasfilename(
                parent=self.root,
                title="Exportar métricas a CSV",
                defaultextension=".csv",
                initialfile=default_name,
                filetypes=[("CSV", "*.csv"), ("Todos", "*.*")],
            )
            if not path:
                return
            metrics.export_csv(path)
            self.set_status(f"📄 CSV exportado: {os.path.basename(path)}", "#2DD4BF")
        except Exception as e:
            self.set_status(f"Error exportando CSV: {e}", "#F87171")

    def copy_metrics_report(self):
        metrics = getattr(self, "_metrics", None)
        if metrics is None:
            return
        self._copy_to_clipboard(metrics.format_text_report())
        self.set_status("📋 Resumen de métricas copiado al portapapeles.", "#34D399")

    def reset_session_metrics(self):
        metrics = getattr(self, "_metrics", None)
        if metrics is None:
            return
        metrics.reset()
        self._refresh_metrics_ui()
        self.set_status("🔄 Métricas de sesión reiniciadas.", "#60A5FA")

    def send_metrics_to_discord(self):
        metrics = getattr(self, "_metrics", None)
        if metrics is None:
            return
        target_sec = parse_interval_seconds(getattr(self, "_interval_text_cache", "8:30"), default_sec=510.0)
        chart_png = metrics.render_metrics_chart_png_bytes(target_sec=target_sec)
        self._notify_discord(
            "📊 Métricas Completas de Soni3Laws",
            "Estado real, errores/soluciones y reglas aprendidas de la sesión actual:",
            color=0x38BDF8,
            include_screenshot=False,
            fields=metrics.format_discord_fields(),
            pre_captured_image=chart_png,
        )
        self.set_status("📤 Enviando métricas y gráfico a Discord...", "#A5B4FC")

    # ------------------------------------------------------------------
    # Discord (Webhooks con Foto + Bot Remoto Opcional) & Guardián 24/7
    # ------------------------------------------------------------------
    def _sync_discord_bot_state(self):
        bot = getattr(self, "_discord_bot", None)
        if bot is None:
            return
        try:
            tok = (self.discord_bot_token_var.get() or "").strip()
            cid = (self.discord_channel_id_var.get() or "").strip()
            wh = (self.discord_webhook_var.get() or "").strip()
            bot.reconfigure(tok, cid)
            T = getattr(self, "_ui_colors", UI_THEMES["dark"])
            if hasattr(self, "discord_status_lbl"):
                if tok and cid:
                    txt, fg = "🟢 Bot Discord activo (!estado, !resumen, !chequeo, !actualizar, !metricas, !errores, !terminar, !pausar, !reanudar)", T["OK_FG"]
                elif wh:
                    txt, fg = "🟢 Webhook Discord configurado (alertas con foto activas).", T["OK_FG"]
                else:
                    txt, fg = "Sin configurar. Pega tu Webhook URL o Bot Token para alertas en tu celular.", T["MUTED"]
                self._safe_ui(lambda t=txt, c=fg: self.discord_status_lbl.config(text=t, fg=c))
        except Exception:
            pass

    def _capture_discord_screenshot_bytes(self):
        try:
            img, _ox, _oy = self._grab_full_screen_for_cv()
            w, h = img.size
            if w > 1280:
                nh = max(1, int(round(h * (1280.0 / w))))
                img = img.resize((1280, nh), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=78, optimize=True)
            return buf.getvalue()
        except Exception:
            return None

    def _get_discord_creds(self):
        wh = getattr(self, "_discord_webhook_cache", None)
        if wh is None and hasattr(self, "discord_webhook_var"):
            wh = self.discord_webhook_var.get()
        tok = getattr(self, "_discord_bot_token_cache", None)
        if tok is None and hasattr(self, "discord_bot_token_var"):
            tok = self.discord_bot_token_var.get()
        cid = getattr(self, "_discord_channel_id_cache", None)
        if cid is None and hasattr(self, "discord_channel_id_var"):
            cid = self.discord_channel_id_var.get()
        return (str(wh or "").strip(), str(tok or "").strip(), str(cid or "").strip())

    def _discord_flag(self, cache_attr, var_attr, default=True):
        val = getattr(self, cache_attr, None)
        if val is not None:
            return bool(val)
        var = getattr(self, var_attr, None)
        if var is not None:
            try:
                return bool(var.get())
            except Exception:
                return default
        return default

    def _capture_error_snapshot_and_diag(self):
        """Captura en una sola pasada JPEG de pantalla y diagnóstico OpenCV del estado actual."""
        img_bytes = None
        cv_state = "NO_CV"
        try:
            full_img, _ox, _oy = self._grab_full_screen_for_cv()
            if CV_VISION and vision_cv is not None:
                try:
                    excl = self._get_own_window_rects(_ox, _oy)
                    bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                    diag = vision_cv.diagnose_screen_state_cv(bgr)
                    cv_state = str((diag or {}).get("state") or "UNKNOWN")
                except Exception:
                    cv_state = "ERROR_DIAG"
            w, h = full_img.size
            if w > 1280:
                nh = max(1, int(round(h * (1280.0 / w))))
                full_img = full_img.resize((1280, nh), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            full_img.convert("RGB").save(buf, format="JPEG", quality=78, optimize=True)
            img_bytes = buf.getvalue()
        except Exception:
            pass
        return (img_bytes, cv_state)

    def _notify_discord(self, title, description, color=0x10B981, include_screenshot=False, fields=None, pre_captured_image=None):
        wh, tok, cid = self._get_discord_creds()
        if not wh and not (tok and cid):
            return False

        def _worker():
            img_b = pre_captured_image
            if img_b is None and include_screenshot:
                img_b = self._capture_discord_screenshot_bytes()
            ok, detail = False, ""
            if wh and send_discord_webhook is not None:
                ok, detail = send_discord_webhook(wh, title, description, color=color, fields=fields, image_bytes=img_b)
            elif tok and cid and send_discord_channel_message is not None:
                if build_discord_embed is not None:
                    embed = build_discord_embed(
                        title, description, color=int(color), fields=fields, has_image=bool(img_b),
                    )
                else:
                    embed = {"title": title[:256], "description": description[:4000], "color": int(color)}
                    if fields:
                        embed["fields"] = fields[:25]
                ok, detail = send_discord_channel_message(tok, cid, embed=embed, image_bytes=img_b)
            if ok and getattr(self, "_metrics", None) is not None:
                self._metrics.record_incident("discord")
            if not ok and detail:
                self.log_event(f"⚠️ Discord fallo: {detail}")

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _report_error_to_discord(
        self,
        title,
        reason,
        map_label="",
        target_ch=None,
        action_taken="",
        phase="",
        color=0xEF4444,
        dedup_key=None,
        cooldown_sec=15.0,
        force=False,
    ):
        """Envía a Discord una alerta detallada de error con captura instantánea y estado OpenCV (y siempre registra el evento)."""
        metrics = getattr(self, "_metrics", None)
        ev_kind = "other"
        map_k_ev = str(map_label or getattr(self, "current_map_key", "") or "")
        chub = getattr(self, "_cloud_hub", None)
        chub_on = bool(chub is not None and chub.is_enabled())
        resolved_flag = ("recuper" in str(action_taken or "").lower() or "reanud" in str(action_taken or "").lower())
        clean_title = re.sub(r"^[🚨⚠️🛡️🛡🔌\s]+", "", str(title or "")).strip() or "Error"
        if metrics is not None:
            t_low = f"{title} {phase}".lower()
            if "error de mapa" in t_low or "fallo de mapa" in t_low:
                ev_kind = "map_error"
            elif "canal" in t_low:
                ev_kind = "channel_error"
            elif "fsr" in t_low:
                ev_kind = "fsr_fail"
            elif "guardián" in t_low or "guardian" in t_low or "juego no visible" in t_low:
                ev_kind = "guardian"
            elif "excepción" in t_low or "excepcion" in t_low:
                ev_kind = "exception"
            metrics.record_event(
                ev_kind,
                clean_title,
                str(reason or ""),
                str(action_taken or "Registrado para análisis."),
                map_key=map_k_ev,
                map_label=str(map_label or getattr(self, "current_map_label", "") or ""),
                channel=target_ch,
                resolved=resolved_flag,
                emit_telemetry=not chub_on,
            )

        pre_img_bytes = None
        pre_cv_state = None
        if chub_on:
            try:
                pre_img_bytes, pre_cv_state = self._capture_error_snapshot_and_diag()
                chub.enqueue_event({
                    "kind": ev_kind,
                    "title": clean_title,
                    "cause": str(reason or ""),
                    "solution": str(action_taken or "Registrado para análisis."),
                    "map_key": map_k_ev,
                    "map_label": str(map_label or getattr(self, "current_map_label", "") or ""),
                    "channel": target_ch,
                    "ok": False,
                    "resolved": resolved_flag,
                }, screenshot_bytes=pre_img_bytes)
            except Exception:
                pass

        wh, tok, cid = self._get_discord_creds()
        if not wh and not (tok and cid):
            return False
        if not force and not self._discord_flag("_discord_alert_errors_cache", "discord_alert_errors_var", default=True):
            return False

        now = time.time()
        cd_map = getattr(self, "_discord_err_cooldowns", None)
        if cd_map is None:
            cd_map = {}
            self._discord_err_cooldowns = cd_map
        if len(cd_map) > 40:
            self._discord_err_cooldowns = {k: ts for k, ts in cd_map.items() if (now - ts) < 300.0}
            cd_map = self._discord_err_cooldowns
        if not force and cooldown_sec > 0 and dedup_key:
            last_ts = cd_map.get(dedup_key, 0.0)
            if (now - last_ts) < float(cooldown_sec):
                return False
            cd_map[dedup_key] = now

        if pre_img_bytes is not None or pre_cv_state is not None:
            img_bytes, cv_state = pre_img_bytes, pre_cv_state
        else:
            img_bytes, cv_state = self._capture_error_snapshot_and_diag()
        pc_name = self._get_pc_display_name()
        map_txt = str(map_label or getattr(self, "current_map_label", None) or "Desconocido")
        if target_ch is not None:
            ch_txt = str(target_ch) if isinstance(target_ch, str) else f"CH. {target_ch}"
        elif getattr(self, "current_channel", None) is not None:
            ch_txt = f"CH. {self.current_channel}"
        else:
            ch_txt = "Sin detectar"
        phase_txt = f"Ronda #{getattr(self, 'round_counter', 0)}" + (f" · {phase}" if phase else "")
        fields = [
            {"name": "💻 Equipo", "value": f"{pc_name} (v{APP_VERSION})", "inline": True},
            {"name": "🗺️ Mapa", "value": map_txt, "inline": True},
            {"name": "📺 Canal", "value": ch_txt, "inline": True},
            {"name": "👁️ Pantalla (OpenCV)", "value": cv_state, "inline": True},
            {"name": "🔄 Ronda / Fase", "value": phase_txt, "inline": True},
            {"name": "➡️ Acción tomada", "value": str(action_taken or "Registrado en log."), "inline": True},
        ]
        desc = f"**Motivo:** {str(reason or 'Error no especificado.')}"
        return self._notify_discord(
            title,
            desc,
            color=color,
            include_screenshot=False,
            fields=fields,
            pre_captured_image=img_bytes,
        )

    def test_discord_connection(self):
        self.save_config()
        wh = (self.discord_webhook_var.get() or "").strip()
        tok = (self.discord_bot_token_var.get() or "").strip()
        cid = (self.discord_channel_id_var.get() or "").strip()
        if not wh and not (tok and cid):
            self._safe_ui(lambda: self.discord_status_lbl.config(text="⚠️ Ingresa primero una Webhook URL o Bot Token + Channel ID.", fg="#FBBF24"))
            return
        if wh and not is_valid_discord_webhook(wh):
            self._safe_ui(lambda: self.discord_status_lbl.config(text="⚠️ La Webhook URL no parece válida (debe empezar por https://discord.com/api/webhooks/).", fg="#F87171"))
            return
        self._safe_ui(lambda: self.discord_status_lbl.config(text="📤 Enviando prueba con captura a Discord...", fg="#60A5FA"))

        def _test():
            img_b = self._capture_discord_screenshot_bytes()
            fields = self._metrics.format_discord_fields() if getattr(self, "_metrics", None) is not None else None
            if wh and send_discord_webhook is not None:
                ok, detail = send_discord_webhook(
                    wh, "✅ Prueba Soni3Laws",
                    f"Conexión exitosa desde **Soni3Laws v{APP_VERSION}**.",
                    color=0x10B981, fields=fields, image_bytes=img_b,
                )
            elif tok and cid and send_discord_channel_message is not None:
                embed = {"title": "✅ Prueba Soni3Laws", "description": f"Bot remoto conectado (**v{APP_VERSION}**).", "color": 0x10B981}
                ok, detail = send_discord_channel_message(tok, cid, embed=embed, image_bytes=img_b)
            else:
                ok, detail = False, "Módulo Discord no disponible"
            if ok:
                if getattr(self, "_metrics", None) is not None:
                    self._metrics.record_incident("discord")
                self._safe_ui(lambda: self.discord_status_lbl.config(text=f"✅ Prueba enviada a Discord ({detail}).", fg="#34D399"))
            else:
                self._safe_ui(lambda d=detail: self.discord_status_lbl.config(text=f"❌ Error enviando a Discord: {d}", fg="#F87171"))

        threading.Thread(target=_test, daemon=True).start()

    def _get_pc_display_name(self):
        alias = str(getattr(self, "_pc_alias_cache", "") or "").strip()
        return alias or str(getattr(self, "_pc_name", "PC") or "PC")

    def _watchdog_flag_path(self):
        return os.path.join(DATA_DIR, "watchdog_clean_exit.flag")

    def _mark_watchdog_clean_exit(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(self._watchdog_flag_path(), "w", encoding="utf-8") as f:
                f.write(str(time.time()))
            return True
        except Exception:
            return False

    def _clear_watchdog_clean_exit(self):
        try:
            p = self._watchdog_flag_path()
            if os.path.exists(p):
                os.remove(p)
        except Exception:
            pass

    def _watchdog_script_content(self, pid):
        flag_p = self._watchdog_flag_path().replace("'", "''")
        log_p = os.path.join(DATA_DIR, "watchdog_restarts.log").replace("'", "''")
        cwd_p = (DATA_DIR if getattr(sys, "frozen", False) else APP_DIR).replace("'", "''")
        if getattr(sys, "frozen", False):
            exe_p = sys.executable.replace("'", "''")
            args_ps = "'--watchdog-restarted'"
        else:
            exe_p = sys.executable.replace("'", "''")
            scr_p = os.path.abspath(__file__).replace("'", "''")
            args_ps = f"@('{scr_p}', '--watchdog-restarted')"
        return (
            f"$targetPid = {int(pid)}\n"
            f"$flagPath = '{flag_p}'\n"
            f"$logPath = '{log_p}'\n"
            f"$workDir = '{cwd_p}'\n"
            "try { Wait-Process -Id $targetPid -ErrorAction SilentlyContinue } catch {}\n"
            "Start-Sleep -Seconds 3\n"
            "if (Test-Path $flagPath) { exit 0 }\n"
            "$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()\n"
            "$recent = @()\n"
            "if (Test-Path $logPath) {\n"
            "  $recent = Get-Content $logPath | ForEach-Object { [long]$_ } | Where-Object { ($now - $_) -lt 600 }\n"
            "}\n"
            "if ($recent.Count -ge 3) { exit 0 }\n"
            "$recent = @($recent) + $now\n"
            "$recent | Set-Content -Path $logPath -Encoding ASCII\n"
            f"Start-Process -FilePath '{exe_p}' -ArgumentList {args_ps} -WorkingDirectory $workDir\n"
        )

    def _ensure_watchdog_running(self):
        if not getattr(self, "_watchdog_enabled_cache", False):
            return False
        proc = getattr(self, "_watchdog_proc", None)
        if proc is not None and proc.poll() is None:
            return True
        if os.name != "nt":
            return False
        try:
            import subprocess
            os.makedirs(DATA_DIR, exist_ok=True)
            self._clear_watchdog_clean_exit()
            ps_path = os.path.join(DATA_DIR, "watchdog_guard.ps1")
            with open(ps_path, "w", encoding="utf-8") as f:
                f.write(self._watchdog_script_content(os.getpid()))
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            self._watchdog_proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", ps_path],
                creationflags=cflags,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            self.log_event("🛡️ Watchdog activo: reiniciará Soni3Laws si se cierra por error.")
            return True
        except Exception as e:
            self.log_event(f"⚠️ No se pudo iniciar Watchdog: {e}")
            return False

    def run_preflight_diagnostic(self):
        """Autodiagnóstico rápido de Soni3Laws antes de iniciar rondas."""
        checks = []
        now = time.time()
        last_ts = float(getattr(self, "_bridge_ts", 0.0) or 0.0)
        sver = _parse_bridge_version(getattr(self, "_bridge_script_source", ""))
        ver_str = f"v{sver[0]}.{sver[1]}" if sver != (0, 0) else "sin detectar"
        if last_ts > 0 and (now - last_ts) <= BRIDGE_STALE_SEC:
            wname = getattr(self, "_bridge_worker", "") or "Auto"
            if sver >= (5, 7):
                checks.append({"status": "ok", "name": "Web Bridge & Script", "detail": f"Conectado ({wname}) · Tampermonkey {ver_str} con auto-update"})
            elif sver >= REQUIRED_USERSCRIPT_MIN_VER:
                checks.append({"status": "ok", "name": "Web Bridge & Script", "detail": f"Conectado ({wname}) · {ver_str} (pega v5.7 una vez para auto-update)"})
            else:
                checks.append({"status": "warn", "name": "Web Bridge & Script", "detail": f"Script antiguo ({ver_str}) — pulsa 'Copiar Script' (v5.7)"})
        else:
            checks.append({"status": "warn", "name": "Web Bridge & Script", "detail": "Sin señal reciente de inaribot.io (abre o recarga la pestaña)"})

        try:
            game_ok = (self.detect_game_viewport_live() is not None) or self._is_any_game_surface_visible()
        except Exception:
            game_ok = False
        checks.append({
            "status": "ok" if game_ok else "warn",
            "name": "Juego visible",
            "detail": "MapleStory detectado en pantalla" if game_ok else "No visible ahora (deja la ventana descubierta o usa Auto-Detectar)",
        })

        cal_ok, _cal_txt, cal_miss = self.get_calibration_summary()
        checks.append({
            "status": "ok" if cal_ok else "warn",
            "name": "Calibración",
            "detail": "Completa (Web, Juego, SEARCH y Canales)" if cal_ok else f"Pendiente: {', '.join(cal_miss)}",
        })

        keys_detail = (
            f"Frenzy={self._get_keybind('_frenzy_key_cache', 'space')} · "
            f"FSR={self._get_keybind('_fsr_key_cache', '2')} · "
            f"CH={self.channel_key_var.get().strip() or '|'} · "
            f"Town={self._get_keybind('_town_key_cache', '1')} · "
            f"Fam={self._get_keybind('_familiar_key_cache', 'f7')} · "
            f"F6={self._get_keybind('_town_buff_f6_key_cache', 'f6')} · "
            f"Pasiva={self._get_keybind('_passive_skill_key_cache', '5')}"
        )
        checks.append({"status": "ok", "name": "Teclas del juego", "detail": keys_detail})

        upd = self._import_updater()
        upd_src = ""
        if upd is not None:
            try:
                upd_src = str(upd.load_update_config(DATA_DIR).get("source") or "").strip()
            except Exception:
                upd_src = ""
        checks.append({
            "status": "ok" if upd_src else "warn",
            "name": "Actualizador",
            "detail": f"v{APP_VERSION} · Fuente automática activa" if upd_src else f"v{APP_VERSION} · Sin URL configurada",
        })

        wh, tok, cid = self._get_discord_creds()
        disc_txt = "Bot activo" if (tok and cid) else ("Webhook activo" if wh else "Sin configurar")
        grd_txt = "ON" if getattr(self, "_guardian_enabled_cache", False) else "OFF"
        wd_txt = "ON" if getattr(self, "_watchdog_enabled_cache", False) else "OFF"
        checks.append({
            "status": "ok",
            "name": "Supervisión",
            "detail": f"Equipo: {self._get_pc_display_name()} · Discord: {disc_txt} · Guardián: {grd_txt} · Watchdog: {wd_txt}",
        })
        return checks

    def format_preflight_report(self):
        icons = {"ok": "✅", "warn": "⚠️", "err": "❌"}
        lines = [f"**Chequeo rápido — {self._get_pc_display_name()} (v{APP_VERSION})**"]
        for item in self.run_preflight_diagnostic():
            ic = icons.get(item.get("status"), "•")
            lines.append(f"{ic} **{item['name']}:** {item['detail']}")
        return "\n".join(lines)

    def show_preflight_diagnostic_modal(self):
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        win = tk.Toplevel(self.root)
        win.title(f"Chequeo rápido — {APP_NAME}")
        win.configure(bg=T["BG"])
        win.geometry("540x360")
        win.resizable(False, False)
        win.transient(self.root)

        hdr = tk.Frame(win, bg=T["BG"], padx=16, pady=12)
        hdr.pack(fill="x")
        tk.Label(hdr, text="Chequeo rápido del sistema", font=("Segoe UI", 11, "bold"), fg=T["TEXT"], bg=T["BG"], anchor="w").pack(fill="x")
        tk.Label(hdr, text=f"{self._get_pc_display_name()} · v{APP_VERSION}", font=("Segoe UI", 8), fg=T["MUTED"], bg=T["BG"], anchor="w").pack(fill="x")

        body = tk.Frame(win, bg=T["BG"], padx=16)
        body.pack(fill="both", expand=True)

        def _populate():
            for w in body.winfo_children():
                w.destroy()
            icons = {"ok": ("●", T["OK_FG"]), "warn": ("●", T["WARN_FG"]), "err": ("●", T["ERR_FG"])}
            for item in self.run_preflight_diagnostic():
                dot, fg_c = icons.get(item["status"], ("●", T["MUTED"]))
                row = tk.Frame(body, bg=T["CARD"], highlightbackground=T["BORDER"], highlightthickness=1, padx=10, pady=6)
                row.pack(fill="x", pady=(0, 6))
                tk.Label(row, text=dot, font=("Segoe UI", 10, "bold"), fg=fg_c, bg=T["CARD"]).pack(side="left", padx=(0, 8))
                col = tk.Frame(row, bg=T["CARD"])
                col.pack(side="left", fill="x", expand=True)
                tk.Label(col, text=item["name"], font=("Segoe UI", 8, "bold"), fg=T["TEXT"], bg=T["CARD"], anchor="w").pack(fill="x")
                tk.Label(col, text=item["detail"], font=("Segoe UI", 7), fg=T["SEC"], bg=T["CARD"], anchor="w", wraplength=455, justify="left").pack(fill="x")

        _populate()
        foot = tk.Frame(win, bg=T["BG"], padx=16, pady=12)
        foot.pack(fill="x")
        w_cl, _ = self._make_btn(foot, "Cerrar", win.destroy, bg=T["BTN_BG"], fg=T["BTN_FG"], hover_bg=T["BTN_HOVER"], border=T["BTN_BD"], padx=12, pady=4)
        w_cl.pack(side="right")
        w_re, _ = self._make_btn(foot, "Re-comprobar", _populate, bg=T["BLUE_BG"], fg=T["BLUE_FG"], hover_bg=T["BLUE_HOVER"], border=T["BLUE_BD"], padx=12, pady=4)
        w_re.pack(side="right", padx=(0, 8))

    def _discord_cmd_status(self):
        pc_lbl = self._get_pc_display_name()
        st = "🟢 Ejecutando" if self.is_running else "⏸ En pausa"
        if self.is_running and getattr(self, "_stop_after_round", False):
            st += " · ⏳ Parará al fin de ronda"
        ch = f"CH.{self.current_channel}" if self.current_channel is not None else "--"
        with self._entries_lock:
            nm = len(self.entries)
            done = sum(1 for e in self.entries if e.status == "Casteado")
        return (
            f"**Equipo:** {pc_lbl} (`v{APP_VERSION}`)\n"
            f"**Estado:** {st}\n"
            f"**Ronda:** #{self.round_counter} · **Progreso:** {done}/{nm} mapas\n"
            f"**Ubicación:** {self.current_map_label or 'Desconocido'} ({ch})\n"
            f"**FSR:** {self._last_fsr_pill_text}"
        )

    def _discord_cmd_summary(self):
        pc_lbl = self._get_pc_display_name()
        worker_lbl = getattr(self, "_bridge_worker", "") or getattr(self, "_worker_filter_cache", "Auto") or "Auto"
        st = "🟢 Activo" if self.is_running else "⏸ En pausa"
        if self.is_running and getattr(self, "_stop_after_round", False):
            st += " (fin de ronda)"
        ch = f"CH.{self.current_channel}" if self.current_channel is not None else "--"
        with self._entries_lock:
            nm = len(self.entries)
            done = sum(1 for e in self.entries if e.status == "Casteado")
            errs = sum(1 for e in self.entries if "error" in (e.status or "").lower())
        metrics = getattr(self, "_metrics", None)
        tot_err = (metrics.maps_failed + metrics.channels_failed) if metrics is not None else errs
        sched = ""
        if getattr(self, "_schedule_pause_enabled_cache", False):
            sched = f"\n**Pausa programada:** `{self._schedule_pause_start_cache}`–`{self._schedule_pause_end_cache}`"
        return (
            f"🖥️ **{pc_lbl}** · Cuenta: `{worker_lbl}` · `v{APP_VERSION}`\n"
            f"**Estado:** {st} · **Ronda:** #{self.round_counter} ({done}/{nm} mapas)\n"
            f"**Ubicación:** {self.current_map_label or 'Sin detectar'} ({ch}) · **FSR:** {self._last_fsr_pill_text}\n"
            f"**Errores sesión:** {tot_err}{sched}"
        )

    def _discord_cmd_diagnostic(self):
        return self.format_preflight_report()

    def _discord_cmd_update(self, arg=""):
        upd = self._import_updater()
        if upd is None:
            return "❌ No se encontró el módulo `updater.py`."
        pc_lbl = self._get_pc_display_name()
        res = upd.check_for_update(DATA_DIR, current_version=APP_VERSION, timeout=8)
        status = res.get("status")
        if status == "up_to_date":
            return f"✅ **{pc_lbl}** ya está en la última versión (`v{res.get('local_version', APP_VERSION)}`)."
        if status in ("error", "unconfigured"):
            return f"⚠️ No se pudo comprobar actualización en **{pc_lbl}**: {res.get('error') or 'Fuente no configurada'}"
        rv = res.get("remote_version", "")
        lv = res.get("local_version", APP_VERSION)
        notes = res.get("notes") or "Mejoras y correcciones."
        confirm_tokens = ("si", "sí", "yes", "aplicar", "apply", "confirm", "now")
        if str(arg or "").strip().lower() not in confirm_tokens:
            return (
                f"⬇️ **{pc_lbl}** tiene actualización disponible: `v{lv}` → **`v{rv}`**\n"
                f"**Novedades:** {notes}\n\n"
                "Envía `!actualizar si` para descargar e instalar automáticamente."
            )
        if self.is_running:
            return (
                f"⚠️ **{pc_lbl}** tiene una ronda en curso.\n"
                "Envía `!terminar` (o `!pausar`) primero y luego `!actualizar si`."
            )

        def _do_remote_update():
            ok, msg = upd.apply_update(DATA_DIR, res)
            if ok:
                self._notify_discord(
                    f"✅ Actualización v{rv} instalada ({pc_lbl})",
                    f"{msg}\nReiniciando Soni3Laws automáticamente...",
                    color=0x10B981,
                )
                swap_sc = res.get("_exe_swap_script")
                self._safe_ui(lambda sc=swap_sc: self._restart_application(exe_swap_script=sc))
            else:
                self._notify_discord(
                    f"❌ Error actualizando ({pc_lbl})",
                    str(msg),
                    color=0xEF4444,
                )

        threading.Thread(target=_do_remote_update, daemon=True).start()
        return f"⬇️ Descargando e instalando **`v{rv}`** en **{pc_lbl}**... Te aviso cuando reinicie."

    def _wait_if_scheduled_pause(self):
        """Si está dentro de la ventana de pausa programada, descansa en ciudad hasta salir."""
        if not getattr(self, "_schedule_pause_enabled_cache", False):
            return False
        s_txt = getattr(self, "_schedule_pause_start_cache", "03:00")
        e_txt = getattr(self, "_schedule_pause_end_cache", "03:30")
        start_hm = parse_hhmm(s_txt)
        end_hm = parse_hhmm(e_txt)
        if not start_hm or not end_hm:
            return False
        lt = time.localtime()
        if not is_time_in_pause_window((lt.tm_hour, lt.tm_min), start_hm, end_hm):
            return False
        self.log_event(f"🕒 Pausa programada activa ({s_txt} – {e_txt}) -> esperando en ciudad.")
        self._notify_discord(
            f"🕒 Pausa programada activa ({self._get_pc_display_name()})",
            f"Descansando en ciudad durante la ventana **{s_txt} – {e_txt}**.",
            color=0x38BDF8,
        )
        while self.is_running and not self.stop_requested:
            lt = time.localtime()
            if not is_time_in_pause_window((lt.tm_hour, lt.tm_min), start_hm, end_hm):
                break
            if self._is_familiar_recharge_due():
                self.recharge_familiars_f7(reason="auto")
            if hasattr(self, "_guardian_check_tick"):
                self._guardian_check_tick(in_town_wait=True)
            self.set_status(f"🕒 Pausa programada ({s_txt}–{e_txt}) · esperando reanudar...", "#94A3B8")
            for _ in range(10):
                if self.stop_requested or not self.is_running:
                    break
                time.sleep(0.5)
        if self.is_running and not self.stop_requested:
            self.log_event("▶️ Pausa programada finalizada -> reanudando recorridos.")
            self._notify_discord(
                f"▶️ Pausa programada finalizada ({self._get_pc_display_name()})",
                "Volviendo a ejecutar los recorridos automáticamente.",
                color=0x10B981,
            )
        return True

    def _discord_cmd_metrics(self):
        return self._metrics.format_text_report() if getattr(self, "_metrics", None) is not None else "Métricas no disponibles."

    def _discord_cmd_metrics_rich(self):
        metrics = getattr(self, "_metrics", None)
        if metrics is None:
            return None
        target_sec = parse_interval_seconds(getattr(self, "_interval_text_cache", "8:30"), default_sec=510.0)
        return {
            "title": "📊 Métricas Completas de Soni3Laws",
            "description": "Resumen en vivo, análisis de errores/soluciones y reglas de auto-aprendizaje.",
            "color": 0x38BDF8,
            "fields": metrics.format_discord_fields(),
            "image_bytes": metrics.render_metrics_chart_png_bytes(target_sec=target_sec),
        }

    def _discord_cmd_errors(self):
        metrics = getattr(self, "_metrics", None)
        return metrics.format_errors_report(limit=10) if metrics is not None else "Métricas no disponibles."

    def _discord_cmd_learning(self):
        metrics = getattr(self, "_metrics", None)
        return metrics.format_learning_report(limit=10) if metrics is not None else "Métricas no disponibles."

    def _discord_cmd_pause(self):
        if self.is_running:
            self._stop_after_round = False
            self._safe_ui(self._refresh_stop_after_round_btn)
            self._request_stop("discord", "⏸ Pausa solicitada remotamente desde Discord.", "#FFB74D")
            self.log_event("⏸ Pausa solicitada remotamente desde Discord.")
            return "⏸ Pausa solicitada. Deteniendo al terminar la acción actual."
        return "Ya está en pausa."

    def _discord_cmd_stop_after_round(self):
        if not self.is_running:
            return "La automatización no está ejecutándose actualmente."
        if getattr(self, "_stop_after_round", False):
            return "⏳ Ya está programado detenerse al finalizar la ronda actual."
        self._stop_after_round = True
        self._safe_ui(self._refresh_stop_after_round_btn)
        self.log_event("⏳ Parada al final de ronda solicitada remotamente desde Discord.")
        self.set_status("⏳ Parada limpia programada desde Discord (al finalizar la ronda).", "#E8C476")
        return "⏳ Programado: terminaré la ronda actual, volveré a ciudad y me detendré automáticamente."

    def _discord_cmd_resume(self):
        if not self.is_running:
            self._safe_ui(self.toggle_run)
            self.log_event("▶ Reanudación solicitada remotamente desde Discord.")
            return "▶ Iniciando ronda en Soni3Laws."
        return "Ya está ejecutándose."

    @staticmethod
    def _has_cv_game_hud_surface(bgr):
        """Comprueba señales exclusivas de MapleStory (barra título, W, canales, menú ESC o íconos del HUD)."""
        if bgr is None or not CV_VISION or vision_cv is None:
            return False
        if (
            vision_cv.detect_maple_titlebar_cv(bgr) is not None
            or vision_cv.detect_world_map_search_cv(bgr) is not None
            or vision_cv.detect_channel_dialog_cv(bgr) is not None
            or vision_cv.detect_escape_menu_cv(bgr) is not None
        ):
            return True
        if hasattr(vision_cv, "detect_familiar_icon_cv") and vision_cv.detect_familiar_icon_cv(bgr) is not None:
            return True
        if hasattr(vision_cv, "detect_town_buff_f6_cv") and vision_cv.detect_town_buff_f6_cv(bgr) is not None:
            return True
        if hasattr(vision_cv, "detect_fsr_icon_cv") and vision_cv.detect_fsr_icon_cv(bgr) is not None:
            return True
        return False

    def _is_any_game_surface_visible(self):
        """Comprueba si algún indicador visual del juego (viewport, barra título, W, |, MENU o HUD) sigue visible."""
        if self.detect_game_viewport_live() is not None:
            return True
        if self.detect_active_channel_in_grid() is not None:
            return True
        if self._is_world_map_search_open():
            return True
        if CV_VISION and vision_cv is not None:
            try:
                full_img, ox, oy = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(ox, oy)
                bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                if self._has_cv_game_hud_surface(bgr):
                    return True
            except Exception:
                pass
        return False

    def _guardian_check_tick(self, in_town_wait=False):
        """Supervisión 24/7 con histéresis para evitar falsos positivos (NO_GAME, popup, freeze)."""
        if not getattr(self, "_guardian_enabled_cache", False) or not self.is_running or self.stop_requested:
            return None
        now = time.time()
        prev_ts = getattr(self, "_guardian_last_check_ts", 0.0)
        dt = (now - prev_ts) if prev_ts > 0 else 0.0
        if dt < 4.0 and prev_ts > 0:
            return None
        self._guardian_last_check_ts = now
        if not CV_VISION or vision_cv is None:
            return None
        try:
            full_img, ox, oy = self._grab_full_screen_for_cv()
            excl = self._get_own_window_rects(ox, oy)
            bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
            vp = vision_cv.detect_game_viewport_cv(bgr)
            if vp is None:
                # Si cayó a la pantalla de Login/selección de personaje, volver a entrar automáticamente
                if vision_cv.detect_login_screen_cv(bgr) is not None:
                    extra_lost = float(getattr(self, "_guardian_no_game_streak", 0)) * 4.0
                    self._guardian_no_game_streak = 0
                    self._guardian_popup_streak = 0
                    if self.recover_login_screen_if_present(extra_lost_sec=extra_lost):
                        return "RELOGGED"
                    return None
                # Respaldo: barra de título, World Map, Canales, Menú Escape o íconos HUD prueban que el juego SIGUE abierto
                if self._has_cv_game_hud_surface(bgr):
                    self._guardian_no_game_streak = 0
                    self._guardian_popup_streak = 0
                    return None
                self._guardian_no_game_streak += 1
                if self._guardian_no_game_streak >= 4:
                    if getattr(self, "_guardian_auto_resume_cache", True):
                        return self._wait_for_game_return()
                    return self._trigger_guardian_alert("NO_GAME", "No se detecta MapleStory en pantalla tras 4 comprobaciones (~16s).")
                return None

            self._guardian_no_game_streak = 0
            gx, gy, gw, gh = vp["rect"]
            region = (gx, gy, gx + gw, gy + gh)

            if getattr(self, "_guardian_pause_popup_cache", False):
                modal = vision_cv.detect_unexpected_modal_cv(bgr, region=region)
                if modal is not None:
                    self._guardian_popup_streak = getattr(self, "_guardian_popup_streak", 0) + 1
                    if self._guardian_popup_streak >= 2:
                        if self.dismiss_escape_menu_if_open(context="guardian") or self.dismiss_npc_dialog_if_open(context="guardian"):
                            self._guardian_popup_streak = 0
                            return None
                        if self._ai_is_active():
                            pil_bgr = Image.fromarray(bgr[:, :, ::-1])
                            ai_pop = self._handle_popup_with_ai(pil_bgr, ox, oy, context="guardian")
                            if ai_pop in ("DISMISSED", "DEAD", "GO_NOW"):
                                self._guardian_popup_streak = 0
                                return None
                            if ai_pop in ("ANTI_BOT", "DISCONNECT"):
                                return ai_pop
                        return self._trigger_guardian_alert("UNEXPECTED_POPUP", "Popup inesperado persistente detectado en pantalla.")
                else:
                    self._guardian_popup_streak = 0

            # En ciudad esperando la próxima ronda no aplicar detector de pantalla congelada
            if in_town_wait or self.current_map_key == "town":
                self._guardian_freeze_since = 0.0
                self._guardian_freeze_samples = 0
                self._guardian_last_frame = None
                return None

            if dt > 12.0:
                self._guardian_freeze_since = 0.0
                self._guardian_freeze_samples = 0
                self._guardian_last_frame = bgr.copy()
                return None

            if self._guardian_last_frame is not None:
                diff = vision_cv.compute_gameplay_activity_diff_cv(self._guardian_last_frame, bgr, region=region)
                if diff < 0.30:
                    self._guardian_freeze_samples = getattr(self, "_guardian_freeze_samples", 0) + 1
                    if self._guardian_freeze_since == 0.0:
                        self._guardian_freeze_since = now
                    elif self._guardian_freeze_samples >= 4 and (now - self._guardian_freeze_since) >= 35.0:
                        return self._trigger_guardian_alert(
                            "FROZEN_SCREEN",
                            f"Pantalla congelada por {int(now - self._guardian_freeze_since)}s (posible DC/lag).",
                        )
                else:
                    self._guardian_freeze_since = 0.0
                    self._guardian_freeze_samples = 0
            self._guardian_last_frame = bgr.copy()
        except Exception:
            pass
        return None

    def _wait_for_game_return(self):
        """Espera a que MapleStory vuelva a verse en pantalla y reanuda el recorrido automáticamente."""
        self._unlock_mouse()
        self._guardian_waiting_game = True
        self._play_error_alarm("error")
        if getattr(self, "_metrics", None) is not None:
            self._metrics.record_incident("guardian")
        wait_msg = "🛡 GUARDIÁN: Juego no visible — esperando retorno automático (Tecla 0 para detener)..."
        self.set_status(wait_msg, "#FBBF24")
        self.log_event(wait_msg)
        if self._discord_flag("_discord_alert_security_cache", "discord_alert_security_var", default=True):
            self._report_error_to_discord(
                "🛡 Juego no visible — esperando retorno automático",
                "MapleStory no se detecta en pantalla tras ~16s. El bot quedó en espera y se reanudará solo cuando vuelva a aparecer.",
                map_label=getattr(self, "current_map_label", "") or "Desconocido",
                action_taken="Esperando hasta 30 min antes de detenerse.",
                phase="Guardián 24/7 (Espera)",
                color=0xF59E0B,
                force=True,
                dedup_key="guardian:waiting_game",
            )
        start_wait = time.time()
        seen_streak = 0
        try:
            while not self.stop_requested and (time.time() - start_wait) < GAME_RETURN_MAX_WAIT_SEC:
                if self._is_any_game_surface_visible():
                    seen_streak += 1
                    if seen_streak >= 2:
                        self._guardian_no_game_streak = 0
                        self._guardian_popup_streak = 0
                        self._guardian_freeze_since = 0.0
                        self._guardian_freeze_samples = 0
                        self._guardian_last_frame = None
                        self._guardian_waiting_game = False
                        elapsed_s = int(time.time() - start_wait)
                        if getattr(self, "_metrics", None) is not None:
                            self._metrics.record_incident("guardian_resume")
                        self.log_event(f"✅ Juego detectado de nuevo tras {elapsed_s}s -> reanudando recorrido.")
                        self.set_status(f"✅ Juego detectado tras {elapsed_s}s — reanudando...", "#34D399")
                        if self._discord_flag("_discord_alert_security_cache", "discord_alert_security_var", default=True):
                            self._notify_discord(
                                "✅ Juego detectado de nuevo — reanudando",
                                f"MapleStory volvió a estar visible tras **{elapsed_s}s**. Reanudando el recorrido automáticamente.",
                                color=0x10B981,
                            )
                        self._reset_game_screen_clean(context="guardian_resume")
                        self._passive_skill_done_session = False
                        self.activate_passive_skill_if_needed(reason="game_reopen")
                        return "RESUMED"
                else:
                    seen_streak = 0
                rem_min = max(0, int((GAME_RETURN_MAX_WAIT_SEC - (time.time() - start_wait)) / 60))
                self.set_status(f"🛡 Esperando que vuelva MapleStory... ({rem_min}m rest. · 0 para parar)", "#FBBF24")
                for _ in range(6):
                    if self.stop_requested:
                        return "STOPPED"
                    time.sleep(0.5)
        finally:
            self._guardian_waiting_game = False
        if self.stop_requested:
            return "STOPPED"
        return self._trigger_guardian_alert(
            "NO_GAME",
            f"MapleStory no volvió a detectarse tras {int(GAME_RETURN_MAX_WAIT_SEC // 60)} min de espera.",
        )

    def _get_cloud_hub_pc_state(self):
        try:
            wf = str(getattr(self, "_worker_filter_cache", "") or (self.cfg.get("worker_filter") if isinstance(getattr(self, "cfg", None), dict) else "") or "")
        except Exception:
            wf = ""
        avg_ch_sec = 0.0
        p95_ch_sec = 0.0
        avg_tp_sec = 0.0
        p95_tp_sec = 0.0
        avg_cc_open_ms = 0
        avg_cc_switch_sec = 0.0
        stream_frozen_count = 0
        mt = getattr(self, "_metrics", None)
        if mt is not None:
            try:
                ct = list(getattr(mt, "channel_times", ()) or ())[-20:]
                if ct:
                    avg_ch_sec = round(sum(ct[-10:]) / len(ct[-10:]), 2)
                    p95_ch_sec = round(mt.percentile(ct, 95), 2)
                tt = list(getattr(mt, "teleport_times", ()) or ())[-20:]
                if tt:
                    avg_tp_sec = round(sum(tt[-10:]) / len(tt[-10:]), 2)
                    p95_tp_sec = round(mt.percentile(tt, 95), 2)
                ot = list(getattr(mt, "cc_open_ms_times", ()) or ())[-10:]
                if ot:
                    avg_cc_open_ms = int(round(sum(ot) / len(ot)))
                st = list(getattr(mt, "cc_switch_times", ()) or ())[-10:]
                if st:
                    avg_cc_switch_sec = round(sum(st) / len(st), 2)
                stream_frozen_count = int(getattr(mt, "stream_frozen_count", 0) or 0)
            except Exception:
                pass
        return {
            "pc_name": self._get_pc_display_name(),
            "app_version": APP_VERSION,
            "worker": "" if wf.lower() == "auto" else wf,
            "status": "running" if getattr(self, "is_running", False) else "idle",
            "current_map": str(getattr(self, "current_map_label", "") or ""),
            "current_channel": getattr(self, "current_channel", None),
            "round_num": int(getattr(self, "round_counter", 0) or 0),
            "avg_ch_sec": avg_ch_sec,
            "p95_ch_sec": p95_ch_sec,
            "avg_tp_sec": avg_tp_sec,
            "p95_tp_sec": p95_tp_sec,
            "avg_cc_open_ms": avg_cc_open_ms,
            "avg_cc_switch_sec": avg_cc_switch_sec,
            "stream_frozen_count": stream_frozen_count,
        }

    def _sync_cloud_hub_state(self):
        chub = getattr(self, "_cloud_hub", None)
        if chub is None:
            return
        try:
            chub.pc_name = self._get_pc_display_name()
            chub.configure(
                bool(getattr(self, "_cloud_hub_enabled_cache", False)),
                getattr(self, "_cloud_hub_email_cache", ""),
                getattr(self, "_cloud_hub_password_cache", ""),
            )
        except Exception:
            pass

    def test_cloud_hub_connection(self):
        self.save_config()
        em = (self.cloud_hub_email_var.get() or "").strip()
        pw = self.cloud_hub_password_var.get() or ""
        if not FIREBASE_TELEMETRY_OK or firebase_telemetry is None:
            return

        def _run():
            ok, msg = firebase_telemetry.FirebaseTelemetryClient.test_connection(em, pw)
            def _ui():
                if hasattr(self, "cloud_hub_status_lbl"):
                    self.cloud_hub_status_lbl.config(text=("✅ " if ok else "⚠️ ") + msg, fg="#34D399" if ok else "#FBBF24")
                self.set_status(("✅ " if ok else "⚠️ ") + msg, "#34D399" if ok else "#FBBF24")
            self._safe_ui(_ui)
        threading.Thread(target=_run, daemon=True).start()

    def _sync_voice_agent_state(self):
        bot = getattr(self, "_telegram_voice_bot", None)
        if bot is not None:
            bot.reconfigure(
                enabled=bool(self._voice_enabled_cache),
                bot_token=self._telegram_bot_token_cache,
                allowed_chat_id=self._telegram_chat_id_cache,
                voice_name=self._voice_name_cache or "es-MX-DaliaNeural",
                stt_provider=self._voice_stt_provider_cache or "auto",
                stt_api_key=self._voice_stt_api_key_cache,
            )
        self._update_voice_status_label()

    def _update_voice_status_label(self, override_text=None, color=None):
        if not hasattr(self, "voice_status_lbl"):
            return
        T = getattr(self, "_ui_colors", UI_THEMES["dark"])
        if override_text is not None:
            fg_col = color or T["MUTED"]
            self._safe_ui(lambda: self.voice_status_lbl.config(text=override_text, fg=fg_col) if hasattr(self, "voice_status_lbl") else None)
            return
        if not VOICE_AGENT_OK or voice_agent is None:
            msg, fg_col = "Módulo voice_agent.py no disponible.", "#F87171"
        elif not voice_agent.EDGE_TTS_AVAILABLE:
            msg, fg_col = "⚠️ Falta edge-tts (pip install edge-tts) para generar audio.", T["AMBER_FG"]
        elif not self._voice_enabled_cache:
            msg, fg_col = "⚪ Agente de voz desactivado.", T["MUTED"]
        else:
            ch = []
            if self._telegram_bot_token_cache and self._telegram_chat_id_cache:
                ch.append("Telegram activo")
            if self._discord_webhook_cache or (self._discord_bot_token_cache and self._discord_channel_id_cache):
                ch.append("Discord activo")
            ch_txt = " · ".join(ch) if ch else "sin canal Telegram/Discord"
            msg, fg_col = f"🟢 Voz activa ({self._voice_name_cache}) · {ch_txt}", T["OK_FG"]
        self._safe_ui(lambda: self.voice_status_lbl.config(text=msg, fg=fg_col) if hasattr(self, "voice_status_lbl") else None)

    def test_voice_synthesis_now(self):
        if not VOICE_AGENT_OK or voice_agent is None:
            self.set_status("No se encontró voice_agent.py.", "#F87171")
            return
        self.save_config()
        self._update_voice_status_label("⏳ Generando audio de prueba...", "#00E5FF")

        def _worker():
            try:
                voice_name = self._voice_name_cache or "es-MX-DaliaNeural"
                mp3 = voice_agent.synthesize_speech_mp3(
                    "Hola, soy el agente de voz de Soni3Laws. Todo funciona correctamente.",
                    voice=voice_name,
                )
                self._update_voice_status_label("🔊 Reproduciendo audio de prueba...", "#00E5FF")
                ok_play, play_err = voice_agent.play_mp3_bytes_windows(mp3)
                if ok_play:
                    msg = f"✅ Voz OK y reproducida ({len(mp3) // 1024} KB MP3) · {voice_name}"
                    self._update_voice_status_label(msg, "#69F0AE")
                    self.set_status(f"🎙️ {msg}", "#69F0AE")
                else:
                    msg = f"⚠️ MP3 generado ({len(mp3) // 1024} KB), sin audio local: {play_err}"
                    self._update_voice_status_label(msg, "#FBBF24")
                    self.set_status(f"🎙️ {msg}", "#FBBF24")
            except Exception as ex:
                msg = f"❌ Error TTS: {str(ex)[:120]}"
                self._update_voice_status_label(msg, "#F87171")
                self.set_status(f"🎙️ {msg}", "#F87171")

        threading.Thread(target=_worker, daemon=True).start()

    def _send_voice_alert_async(self, text, title="🎙️ Soni3Laws Agente de Voz"):
        if not VOICE_AGENT_OK or voice_agent is None:
            return
        spoken = voice_agent._clean_text_for_speech(text)
        if not spoken:
            return

        def _worker():
            mp3 = None
            try:
                if voice_agent.EDGE_TTS_AVAILABLE:
                    mp3 = voice_agent.synthesize_speech_mp3(spoken, voice=self._voice_name_cache or "es-MX-DaliaNeural")
            except Exception:
                mp3 = None
            sent_any = []
            tg_bot = getattr(self, "_telegram_voice_bot", None)
            if self._voice_alerts_telegram_cache and tg_bot is not None and tg_bot.is_configured():
                ok_tg, _ = tg_bot.send_voice_note(spoken, caption=f"{title}\n{spoken}"[:900], audio_bytes=mp3)
                if ok_tg:
                    sent_any.append("Telegram")
            if self._voice_alerts_discord_cache:
                wh = self._discord_webhook_cache
                tok = self._discord_bot_token_cache
                cid = self._discord_channel_id_cache
                if wh and is_valid_discord_webhook(wh) and send_discord_webhook is not None:
                    ok_dc, _ = send_discord_webhook(
                        wh, title, spoken, color=0x38BDF8, audio_bytes=mp3, audio_filename="maplecast_voice.mp3",
                    )
                    if ok_dc:
                        sent_any.append("Discord")
                elif tok and cid and send_discord_channel_message is not None:
                    emb = build_discord_embed(title, spoken, color=0x38BDF8) if build_discord_embed else {"title": title, "description": spoken}
                    ok_dc, _ = send_discord_channel_message(
                        tok, cid, embed=emb, audio_bytes=mp3, audio_filename="maplecast_voice.mp3",
                    )
                    if ok_dc:
                        sent_any.append("Discord")
            if sent_any:
                self._update_voice_status_label(f"✅ Audio enviado a: {', '.join(sent_any)}", "#69F0AE")
            else:
                self._update_voice_status_label("ℹ️ Audio listo, pero no hay Telegram ni Discord configurado.", "#FBBF24")

        threading.Thread(target=_worker, daemon=True).start()

    def _voice_cmd_autocalibrate(self):
        self.auto_calibrate_game_and_channels(use_ai_assist=True)
        return "Iniciando autocalibración del juego (IA + OpenCV)."

    def _voice_cmd_reload_familiars(self):
        if self.is_running:
            return "El recorrido está en curso; los familiares se revisan automáticamente según tu intervalo."
        threading.Thread(target=lambda: self.recharge_familiars_f7(reason="voice"), daemon=True).start()
        return "Ejecutando revisión y recarga de familiares."

    def _voice_cmd_return_town(self):
        threading.Thread(target=self.return_to_town_key1, daemon=True).start()
        return "Regresando el personaje a la ciudad."

    def _voice_cmd_list_maps(self):
        with self._entries_lock:
            names = [f"{e.label} ({e.status})" for e in self.entries[:12]]
            total = len(self.entries)
        if not names:
            return "No hay mapas en la cola ahora mismo."
        extra = f" y {total - len(names)} más." if total > len(names) else "."
        return f"Mapas en cola ({total}): " + ", ".join(names) + extra

    def _discord_cmd_voice_audio(self, audio_bytes, filename="voice.ogg", mime_type="audio/ogg"):
        disp = getattr(self, "_voice_dispatcher", None)
        if disp is None or not self._voice_enabled_cache:
            return None
        return disp.handle_audio_bytes(
            audio_bytes,
            filename=filename,
            mime_type=mime_type,
            stt_provider=self._voice_stt_provider_cache or "auto",
            stt_api_key=self._voice_stt_api_key_cache,
            voice_name=self._voice_name_cache or "es-MX-DaliaNeural",
            synthesize_reply=True,
        )

    def _trigger_guardian_alert(self, kind, reason):
        self._play_error_alarm("error")
        if getattr(self, "_metrics", None) is not None:
            self._metrics.record_incident("guardian")
        msg = f"🛡 GUARDIÁN ({kind}): {reason} Bot pausado por seguridad."
        self._request_stop(f"guardian:{kind}", msg, "#F87171")
        self.log_event(msg)
        if self._discord_flag("_discord_alert_security_cache", "discord_alert_security_var", default=True):
            self._report_error_to_discord(
                f"🛡 Alerta de Seguridad: {kind}",
                reason,
                map_label=getattr(self, "current_map_label", "") or "Desconocido",
                action_taken="Bot pausado automáticamente por seguridad.",
                phase="Guardián 24/7",
                color=0xEF4444,
                force=True,
            )
        if getattr(self, "_voice_enabled_cache", False):
            self._send_voice_alert_async(
                f"Alerta de seguridad en Soni3Laws: {kind}. {reason}. El bot se pausó automáticamente.",
                title=f"🛡 Alerta de Voz: {kind}",
            )
        return kind

    def _is_already_in_target_map(self, target_key, display_name):
        """Evita re-buscar el mismo mapa cuando ya estamos dentro (por memoria verificada con OCR o minimapa OpenCV)."""
        if not target_key:
            return False
        if self.current_map_key == target_key:
            rmem = getattr(self, "_route_memory", None)
            if getattr(self, "_verify_minimap_ocr_cache", True) and rmem is not None and CV_VISION and vision_cv is not None:
                try:
                    mm_txt = self._read_minimap_map_name_fast()
                    if mm_txt:
                        with self._entries_lock:
                            known_lbls = [e.label for e in self.entries]
                        verdict, detail, _ok = rmem.verify_name(
                            mm_txt, display_name, map_base_key(display_name),
                            known_labels=known_lbls,
                            town_name=str(self.cfg.get("town_name") or ""),
                        )
                        if verdict == "mismatch":
                            self.log_event(
                                f"🧭 Memoria decía '{display_name}' pero minimapa dice {detail} -> limpiando memoria y viajando."
                            )
                            self.current_map_key = ""
                            self.current_map_label = ""
                            self.update_memory_badge()
                            return False
                except Exception:
                    pass
            return True
        # Si ya conocemos en qué mapa estamos y es DISTINTO al destino, jamás saltar teleport por similitud visual del minimapa
        if self.current_map_key:
            return False
        if CV_VISION and vision_cv is not None and hasattr(self, "_map_brain"):
            try:
                if target_key in self._map_brain.maps:
                    cur_feat = self._capture_minimap_features()
                    ident = self._map_brain.identify(cur_feat, min_score=0.92) if cur_feat is not None else None
                    if ident is not None and ident["key"] == target_key and ident.get("margin", 0.0) >= 0.12:
                        rmem = getattr(self, "_route_memory", None)
                        if getattr(self, "_verify_minimap_ocr_cache", True) and rmem is not None:
                            mm_txt = self._read_minimap_map_name_fast()
                            if mm_txt:
                                with self._entries_lock:
                                    known_lbls = [e.label for e in self.entries]
                                verdict, _detail, _ok = rmem.verify_name(
                                    mm_txt, display_name, map_base_key(display_name),
                                    known_labels=known_lbls,
                                    town_name=str(self.cfg.get("town_name") or ""),
                                )
                                if verdict != "match":
                                    return False
                        self.current_map_key = target_key
                        self.current_map_label = display_name
                        self.update_memory_badge()
                        self.log_event(f"📍 Minimapa confirma que ya estás en '{display_name}' ({ident['score']:.2f}) -> saltando búsqueda.")
                        return True
            except Exception:
                pass
        return False

    # ------------------------------------------------------------------
    # Búsqueda en Juego (Fotos 2 y 3)
    # ------------------------------------------------------------------
    def _get_coords(self, key, fallback):
        val = self.cfg.get(key)
        if val and len(val) == 2:
            return (int(val[0]), int(val[1]))
        return fallback

    def _get_own_hwnd(self):
        try:
            if hasattr(ctypes, "windll") and hasattr(self, "root"):
                user32 = ctypes.windll.user32
                return user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        except Exception:
            pass
        return None

    def _exclude_window_from_capture(self, win):
        """Desactivado por compatibilidad con Windows 10 / Escritorio Remoto:
        WDA_EXCLUDEFROMCAPTURE (0x11) oculta la ventana por completo en Win10 antiguo y
        drivers virtuales/RDP. OpenCV ya enmascara los rectángulos por software con
        _get_own_window_rects() + vision_cv._mask_excluded_rects()."""
        return False

    def _get_own_window_rects(self, origin_x=0, origin_y=0):
        """Devuelve los rectángulos físicos (x0, y0, x1, y1) de MapleCast para enmascararlos siempre en capturas CV."""
        rects = []
        for win in (getattr(self, "root", None), getattr(self, "_radar_win", None)):
            if win is None:
                continue
            try:
                if not win.winfo_exists() or not win.winfo_viewable():
                    continue
                got_win32 = False
                if hasattr(ctypes, "windll"):
                    hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
                    wr = _WIN32_RECT()
                    if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(wr)):
                        x0 = int(wr.left) - int(origin_x)
                        y0 = int(wr.top) - int(origin_y)
                        x1 = int(wr.right) - int(origin_x)
                        y1 = int(wr.bottom) - int(origin_y)
                        got_win32 = True
                if not got_win32:
                    x0 = int(win.winfo_rootx()) - int(origin_x)
                    y0 = int(win.winfo_rooty()) - int(origin_y)
                    x1 = x0 + int(win.winfo_width())
                    y1 = y0 + int(win.winfo_height())
                if x1 > x0 and y1 > y0:
                    rects.append((x0, y0, x1, y1))
            except Exception:
                pass
        return rects

    def _grab_full_screen_for_cv(self):
        """Captura el monitor principal completo y devuelve (PIL.Image RGB, left, top)."""
        with mss.MSS() as sct:
            if len(sct.monitors) > 1:
                mon = dict(sct.monitors[1])
            else:
                sw, sh = pyautogui.size()
                mon = {"left": 0, "top": 0, "width": int(sw), "height": int(sh)}
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return img, int(mon["left"]), int(mon["top"])

    def detect_game_viewport_live(self, save_focus_if_missing=False):
        """Detecta visualmente el viewport de MapleStory en pantalla completa (enmascarando MapleCast)."""
        if not CV_VISION or vision_cv is None:
            return None
        try:
            full_img, ox, oy = self._grab_full_screen_for_cv()
            excl = self._get_own_window_rects(ox, oy)
            vp = vision_cv.detect_game_viewport_cv(full_img, exclude_rect=excl)
            if vp is None:
                return None
            gx, gy, gw, gh = vp["rect"]
            fx, fy = vp["focus"]
            tb_f = vp.get("titlebar_focus")
            hud_f = vp.get("hud_focus")
            mm_f = vp.get("minimap_focus")
            cr_f = vp.get("center_right_focus")
            hp_b = vp.get("hp_bar")
            abs_vp = {
                "left": int(ox + gx),
                "top": int(oy + gy),
                "width": int(gw),
                "height": int(gh),
                "focus": (int(ox + fx), int(oy + fy)),
                "titlebar_focus": (int(ox + tb_f[0]), int(oy + tb_f[1])) if tb_f else None,
                "hud_focus": (int(ox + hud_f[0]), int(oy + hud_f[1])) if hud_f else None,
                "minimap_focus": (int(ox + mm_f[0]), int(oy + mm_f[1])) if mm_f else None,
                "center_right_focus": (int(ox + cr_f[0]), int(oy + cr_f[1])) if cr_f else None,
                "hp_bar": (int(ox + hp_b[0]), int(oy + hp_b[1]), int(hp_b[2]), int(hp_b[3])) if hp_b else None,
            }
            self._cv_game_viewport = abs_vp
            if save_focus_if_missing:
                old_f = self.cfg.get("game_focus_coords")
                old_s = self.cfg.get("search_coords")
                need_save = (not old_f or len(old_f) != 2) or (old_s and _is_game_focus_too_close(old_f, old_s))
                if need_save:
                    self.save_config({"game_focus_coords": [abs_vp["focus"][0], abs_vp["focus"][1]]})
                    self.refresh_calibration_badge()
                    self.log_event(f"🎯 Viewport MapleStory auto-detectado (OpenCV): {abs_vp['rect'] if 'rect' in abs_vp else (abs_vp['left'], abs_vp['top'], abs_vp['width'], abs_vp['height'])}, focus={abs_vp['focus']}")
            return abs_vp
        except Exception:
            return None

    def _close_radar_window(self):
        if self._radar_after_id is not None:
            try:
                self.root.after_cancel(self._radar_after_id)
            except Exception:
                pass
            self._radar_after_id = None
        if self._radar_win is not None:
            try:
                if self._radar_win.winfo_exists():
                    self._radar_win.destroy()
            except Exception:
                pass
            self._radar_win = None

    def _apply_radar_detections(self):
        an = self._radar_last_analysis or {}
        ox, oy = int(an.get("_ox", 0)), int(an.get("_oy", 0))
        updates = {}
        applied = []

        game = an.get("game")
        if game and game.get("focus"):
            fx, fy = int(ox + game["focus"][0]), int(oy + game["focus"][1])
            gx, gy, gw, gh = game["rect"]
            tb_f = game.get("titlebar_focus")
            hud_f = game.get("hud_focus")
            mm_f = game.get("minimap_focus")
            cr_f = game.get("center_right_focus")
            hp_b = game.get("hp_bar")
            self._cv_game_viewport = {
                "left": int(ox + gx), "top": int(oy + gy), "width": int(gw), "height": int(gh),
                "focus": (fx, fy),
                "titlebar_focus": (int(ox + tb_f[0]), int(oy + tb_f[1])) if tb_f else None,
                "hud_focus": (int(ox + hud_f[0]), int(oy + hud_f[1])) if hud_f else None,
                "minimap_focus": (int(ox + mm_f[0]), int(oy + mm_f[1])) if mm_f else None,
                "center_right_focus": (int(ox + cr_f[0]), int(oy + cr_f[1])) if cr_f else None,
                "hp_bar": (int(ox + hp_b[0]), int(oy + hp_b[1]), int(hp_b[2]), int(hp_b[3])) if hp_b else None,
            }
            updates["game_focus_coords"] = [fx, fy]
            applied.append(f"Focus=({fx},{fy})")

        search = an.get("search")
        if search and search.get("search") and search.get("result"):
            sx, sy = int(ox + search["search"][0]), int(oy + search["search"][1])
            rx, ry = int(ox + search["result"][0]), int(oy + search["result"][1])
            updates["search_coords"] = [sx, sy]
            updates["result_coords"] = [rx, ry]
            applied.append(f"SEARCH=({sx},{sy})")

        ch = an.get("channel")
        if ch and ch.get("ch1") and ch.get("ch30"):
            c1 = (int(ox + ch["ch1"][0]), int(oy + ch["ch1"][1]))
            c30 = (int(ox + ch["ch30"][0]), int(oy + ch["ch30"][1]))
            updates["ch1_coords"] = [c1[0], c1[1]]
            updates["ch30_coords"] = [c30[0], c30[1]]
            self._auto_channel_anchors = (c1, c30)
            if ch.get("change_btn"):
                self._last_change_channel_btn = (int(ox + ch["change_btn"][0]), int(oy + ch["change_btn"][1]))
            if ch.get("cancel_btn"):
                self._last_cancel_channel_btn = (int(ox + ch["cancel_btn"][0]), int(oy + ch["cancel_btn"][1]))
            applied.append(f"CH.{ch['ch']:02d}")

        if not updates:
            self.set_status("Radar CV: nada nuevo para aplicar (abre W o | en el juego).", "#FBBF24")
            return
        self.save_config(updates)
        self.refresh_calibration_badge()
        msg = "✅ Radar CV aplicado: " + " · ".join(applied)
        self.set_status(msg, "#34D399")
        self.log_event(msg)

    def install_opencv_and_restart(self):
        """Instala opencv-python y numpy con 1 clic en esta PC y reinicia para activar Radar CV."""
        vcv_path = os.path.join(APP_DIR, "vision_cv.py")
        if not os.path.exists(vcv_path):
            messagebox.showwarning(
                "Falta vision_cv.py",
                "No se encontró vision_cv.py junto a la aplicación.\n\n"
                "Copia vision_cv.py desde MapleCast_Portable a esta carpeta "
                "(o pulsa 'Actualizar') y vuelve a intentarlo.",
            )
            return

        ok_go = messagebox.askyesno(
            "Instalar OpenCV (Radar CV)",
            "Esta PC no tiene instalado opencv-python / numpy en el Python actual.\n\n"
            "¿Deseas instalarlos automáticamente ahora y reiniciar Soni3Laws?",
        )
        if not ok_go:
            return

        if hasattr(self, "btn_radar"):
            self.btn_radar.config(state="disabled", text="Instalando...")
        self.set_status("📦 Instalando OpenCV (opencv-python + numpy)...", "#FBBF24")

        def _worker():
            import subprocess
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "opencv-python", "numpy"],
                    capture_output=True, text=True, timeout=240, creationflags=cflags,
                )
                if proc.returncode == 0:
                    self.set_status("✅ OpenCV instalado. Reiniciando...", "#34D399")
                    self._safe_ui(lambda: (
                        messagebox.showinfo("OpenCV listo", "OpenCV instalado correctamente.\n\nLa aplicación se reiniciará ahora con Radar CV activo."),
                        self._restart_application(),
                    ))
                else:
                    err = (proc.stderr or proc.stdout or f"Código {proc.returncode}").strip()[-350:]
                    self.set_status("❌ Error instalando OpenCV.", "#F87171")
                    self._safe_ui(lambda e=err: (
                        self.btn_radar.config(state="normal", text="Instalar CV") if hasattr(self, "btn_radar") else None,
                        messagebox.showerror("Error instalando OpenCV", f"No se pudo instalar opencv-python:\n\n{e}"),
                    ))
            except Exception as ex:
                err = str(ex)
                self.set_status("❌ Error instalando OpenCV.", "#F87171")
                self._safe_ui(lambda e=err: (
                    self.btn_radar.config(state="normal", text="Instalar CV") if hasattr(self, "btn_radar") else None,
                    messagebox.showerror("Error instalando OpenCV", e),
                ))

        threading.Thread(target=_worker, daemon=True).start()

    def open_cv_radar_window(self):
        """Abre la ventana en vivo 'Radar OpenCV' que muestra lo que la IA ve en tiempo real."""
        if not CV_VISION or vision_cv is None or ImageTk is None:
            messagebox.showwarning("Radar CV", "OpenCV o Pillow ImageTk no están disponibles en este entorno.")
            return
        if self._radar_win is not None:
            try:
                if self._radar_win.winfo_exists():
                    self._radar_win.lift()
                    self._radar_win.focus_force()
                    return
            except Exception:
                self._radar_win = None

        BG = "#0B0D10"
        CARD = "#13161B"
        BORDER = "#21262E"
        TEXT = "#F3F5F8"
        SEC = "#94A0B2"

        win = tk.Toplevel(self.root)
        win.title("MapleCast · Radar OpenCV en Tiempo Real")
        win.geometry("790x545")
        win.minsize(620, 420)
        win.configure(bg=BG)
        self._radar_win = win
        win.protocol("WM_DELETE_WINDOW", self._close_radar_window)

        try:
            if hasattr(ctypes, "windll"):
                hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
                dark = ctypes.c_int(1)
                try:
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
                except Exception:
                    pass
                caption = ctypes.c_int(0x00100D0B)
                try:
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
                except Exception:
                    pass
        except Exception:
            pass

        top_bar = tk.Frame(win, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        top_bar.pack(fill="x", padx=12, pady=(10, 8))

        info_lbl = tk.Label(
            top_bar, text="Escaneando pantalla con OpenCV...",
            font=("Segoe UI", 8, "bold"), fg=SEC, bg=CARD, anchor="w",
        )
        info_lbl.pack(side="left", fill="x", expand=True)

        crop_game_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            top_bar, text="Zoom Juego", variable=crop_game_var,
            bg=CARD, fg=SEC, selectcolor="#1A1E25",
            activebackground=CARD, activeforeground=TEXT,
            font=("Segoe UI", 8), cursor="hand2", bd=0, highlightthickness=0,
        ).pack(side="right", padx=(8, 0))

        btn_apply_w, _ = self._make_btn(
            top_bar, "✓ Aplicar posiciones", self._apply_radar_detections,
            bg="#0E261E", fg="#34D399", hover_bg="#14382C", border="#1B4332",
            font=("Segoe UI", 8, "bold"), padx=10, pady=3,
        )
        btn_apply_w.pack(side="right", padx=(8, 0))

        preview_card = tk.Frame(win, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=6, pady=6)
        preview_card.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        img_lbl = tk.Label(preview_card, bg="#080A0D", text="Capturando...", fg=SEC, font=("Segoe UI", 9))
        img_lbl.pack(fill="both", expand=True)

        win._photo_ref = None

        def _tick():
            if self._radar_win is None:
                return
            try:
                if not win.winfo_exists():
                    self._radar_win = None
                    return
                full_img, ox, oy = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(ox, oy)
                an = vision_cv.analyze_live_frame_cv(full_img, exclude_rect=excl)
                an["_ox"] = ox
                an["_oy"] = oy
                self._radar_last_analysis = an

                display_img = full_img
                display_an = dict(an)
                if crop_game_var.get() and an.get("game") and an["game"].get("rect"):
                    gx, gy, gw, gh = an["game"]["rect"]
                    pad = 36
                    cx0 = max(0, gx - pad)
                    cy0 = max(0, gy - pad)
                    cx1 = min(full_img.size[0], gx + gw + pad)
                    cy1 = min(full_img.size[1], gy + gh + pad)
                    display_img = full_img.crop((cx0, cy0, cx1, cy1))

                    def _shift_pt(pt):
                        return (pt[0] - cx0, pt[1] - cy0) if pt else None

                    def _shift_rect(rc):
                        return (rc[0] - cx0, rc[1] - cy0, rc[2] - cx0, rc[3] - cy0) if rc else None

                    g_copy = dict(an["game"])
                    g_copy["rect"] = (gx - cx0, gy - cy0, gw, gh)
                    g_copy["focus"] = _shift_pt(g_copy.get("focus"))
                    display_an["game"] = g_copy
                    if an.get("search"):
                        s_copy = dict(an["search"])
                        s_copy["search"] = _shift_pt(s_copy.get("search"))
                        s_copy["result"] = _shift_pt(s_copy.get("result"))
                        s_copy["card"] = _shift_rect(s_copy.get("card"))
                        display_an["search"] = s_copy
                    if an.get("channel"):
                        c_copy = dict(an["channel"])
                        c_copy["ch1"] = _shift_pt(c_copy.get("ch1"))
                        c_copy["ch30"] = _shift_pt(c_copy.get("ch30"))
                        c_copy["panel"] = _shift_rect(c_copy.get("panel"))
                        c_copy["change_btn"] = _shift_pt(c_copy.get("change_btn"))
                        display_an["channel"] = c_copy
                    for k in ("go_now", "teleport_confirm", "death", "blocking_popup"):
                        display_an[k] = _shift_pt(an.get(k))

                pw = max(320, preview_card.winfo_width() - 16)
                ph = max(220, preview_card.winfo_height() - 16)
                overlay = vision_cv.render_live_overlay_cv(display_img, display_an, max_w=pw, max_h=ph)
                if overlay is not None:
                    photo = ImageTk.PhotoImage(overlay)
                    win._photo_ref = photo
                    img_lbl.config(image=photo, text="")

                parts = []
                parts.append("Juego: ✓" if an.get("game") else "Juego: —")
                parts.append("SEARCH: ✓" if an.get("search") else "SEARCH: —")
                parts.append(f"CH: {an['channel']['ch']:02d}" if an.get("channel") else "CH: —")
                parts.append(f"Estado: {an.get('state', '?')}")
                parts.append(f"{an.get('elapsed_ms', 0.0):.0f}ms")
                info_lbl.config(text="  ·  ".join(parts), fg="#34D399" if (an.get("game") or an.get("channel") or an.get("search")) else SEC)
            except Exception as ex:
                info_lbl.config(text=f"Error Radar CV: {ex}", fg="#F87171")
            if self._radar_win is not None:
                try:
                    self._radar_after_id = win.after(260, _tick)
                except Exception:
                    self._radar_after_id = None

        self._radar_after_id = win.after(80, _tick)

    def _get_auto_game_window_box(self):
        if self._cv_game_viewport is not None:
            return {
                "left": int(self._cv_game_viewport["left"]),
                "top": int(self._cv_game_viewport["top"]),
                "width": int(self._cv_game_viewport["width"]),
                "height": int(self._cv_game_viewport["height"]),
            }
        bc = self.cfg.get("board_crop")
        board_left = int(bc[0]) if (bc and len(bc) == 4) else None
        rect = find_game_window_rect(exclude_hwnd=self._get_own_hwnd(), board_left=board_left)
        if rect is None:
            return None
        return {"left": rect[0], "top": rect[1], "width": rect[2], "height": rect[3]}

    def _get_safe_game_focus_coords(self):
        focus = self.cfg.get("game_focus_coords")
        search = self.cfg.get("search_coords")
        if focus and len(focus) == 2:
            fp = (int(focus[0]), int(focus[1]))
            if search and len(search) == 2:
                sp = (int(search[0]), int(search[1]))
                if _is_game_focus_too_close(fp, sp):
                    return (max(120, sp[0] - 320), sp[1] + 120)
            return fp
        if search and len(search) == 2:
            sp = (int(search[0]), int(search[1]))
            return (max(120, sp[0] - 320), sp[1] + 120)
        win_box = self._get_auto_game_window_box()
        if win_box is not None:
            return (
                int(win_box["left"] + win_box["width"] * 0.34),
                int(win_box["top"] + win_box["height"] * 0.48),
            )
        return (360, 380)

    def _get_npc_safe_click_focus_coords(self, allow_live_detect=True):
        """Punto unificado de enfoque dentro del cliente de MapleStory/CRD: ligeramente a la derecha del centro (57% ancho, 50% alto).
        Usado igual al iniciar/calibrar y al cambiar de mapa para que ambos clics caigan siempre en el mismo lugar."""
        def _extract_focus_pt(vp_obj):
            if not isinstance(vp_obj, dict):
                return None
            if vp_obj.get("center_right_focus"):
                return (int(vp_obj["center_right_focus"][0]), int(vp_obj["center_right_focus"][1]))
            if vp_obj.get("width", 0) >= 300 and vp_obj.get("height", 0) >= 200:
                return (
                    int(vp_obj["left"] + round(vp_obj["width"] * 0.57)),
                    int(vp_obj["top"] + round(vp_obj["height"] * 0.50)),
                )
            if vp_obj.get("hud_focus"):
                return (int(vp_obj["hud_focus"][0]), int(vp_obj["hud_focus"][1]))
            return None

        pt = _extract_focus_pt(getattr(self, "_cv_game_viewport", None))
        if pt is not None:
            return pt
        if allow_live_detect:
            pt = _extract_focus_pt(self.detect_game_viewport_live())
            if pt is not None:
                return pt
        win_box = self._get_auto_game_window_box()
        if isinstance(win_box, dict) and win_box.get("width", 0) >= 300 and win_box.get("height", 0) >= 200:
            return (
                int(win_box["left"] + round(win_box["width"] * 0.57)),
                int(win_box["top"] + round(win_box["height"] * 0.50)),
            )
        return self._get_safe_game_focus_coords()

    def _click_game_focus_safe(self, relock=False, allow_live_detect=True):
        """Hace clic en un punto libre de NPCs para enfocar MapleStory/CRD y devuelve las coordenadas usadas."""
        fx, fy = self._get_npc_safe_click_focus_coords(allow_live_detect=allow_live_detect)
        if relock:
            self._click_and_relock(fx, fy)
        else:
            pyautogui.click(fx, fy)
        return (fx, fy)

    def _get_minimap_focus_coords(self, allow_live_detect=True):
        """Punto seguro DENTRO del minimapa (arriba a la izquierda del cliente, bajo los botones) para calibrar sin tocar NPCs ni HUD."""
        def _extract_mm_pt(vp_obj):
            if not isinstance(vp_obj, dict):
                return None
            if vp_obj.get("minimap_focus"):
                return (int(vp_obj["minimap_focus"][0]), int(vp_obj["minimap_focus"][1]))
            if vp_obj.get("width", 0) >= 300 and vp_obj.get("height", 0) >= 200:
                s = max(0.75, min(1.8, float(vp_obj["width"]) / 705.0))
                return (
                    int(vp_obj["left"] + round(52 * s)),
                    int(vp_obj["top"] + round(58 * s)),
                )
            return None

        pt = _extract_mm_pt(getattr(self, "_cv_game_viewport", None))
        if pt is not None:
            return pt
        if allow_live_detect:
            pt = _extract_mm_pt(self.detect_game_viewport_live())
            if pt is not None:
                return pt
        win_box = self._get_auto_game_window_box()
        if isinstance(win_box, dict) and win_box.get("width", 0) >= 300 and win_box.get("height", 0) >= 200:
            s = max(0.75, min(1.8, float(win_box["width"]) / 705.0))
            return (
                int(win_box["left"] + round(52 * s)),
                int(win_box["top"] + round(58 * s)),
            )
        return self._get_npc_safe_click_focus_coords(allow_live_detect=False)

    def _click_minimap_focus_safe(self, relock=False, allow_live_detect=True):
        """Enfoca MapleStory clicando dentro del minimapa para no tocar NPCs, notificaciones ni botones del recorrido."""
        mx, my = self._get_minimap_focus_coords(allow_live_detect=allow_live_detect)
        if relock:
            self._click_and_relock(mx, my)
        else:
            pyautogui.moveTo(mx, my, duration=0.04)
            time.sleep(0.03)
            pyautogui.click(mx, my)
        return (mx, my)

    def _detect_npc_dialog_in_game(self):
        if not CV_VISION or vision_cv is None or not hasattr(vision_cv, "detect_npc_dialog_cv"):
            return None
        try:
            box = self._get_game_scan_box()
            if not box or box.get("width", 0) < 300 or box.get("height", 0) < 200:
                return None
            with mss.MSS() as sct:
                shot = sct.grab(box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            info = vision_cv.detect_npc_dialog_cv(game_img)
            if info is None:
                return None
            return (info, box)
        except Exception:
            return None

    def dismiss_npc_dialog_if_open(self, context=""):
        """Detecta y cierra diálogos NPC abiertos (Esc -> Enter -> clic en botón OK)."""
        found = self._detect_npc_dialog_in_game()
        if found is None:
            return False
        info, box = found
        ctx_txt = f" ({context})" if context else ""
        self.log_event(f"🛡️ Diálogo NPC abierto detectado{ctx_txt} -> cerrando...")

        # 1. Intentar cerrar con Esc (protegiendo por si Esc abre el Menú del juego)
        pydirectinput.press("esc")
        time.sleep(0.22)
        if not self.stop_requested:
            self.dismiss_escape_menu_if_open(context=f"{context}_npc_esc")
        if self.stop_requested:
            return True

        # 2. Re-verificar y clicar directamente el botón cian OK / NEXT (SIN pulsar Enter a ciegas para no abrir el chat)
        found2 = self._detect_npc_dialog_in_game()
        if found2 is None:
            return True
        info2, box2 = found2
        btn = info2.get("ok_btn") or info.get("ok_btn")
        b_box = box2 if info2.get("ok_btn") else box
        if btn is not None:
            bx = int(b_box["left"] + btn[0])
            by = int(b_box["top"] + btn[1])
            self._click_and_relock(bx, by)
            time.sleep(0.20)
        return True

    def _dismiss_chat_input_if_stuck(self, context="", relock=False):
        """Sale del cuadro de chat activo en MapleStory haciendo clic seguro en el juego (HUD HP) antes de reintentar | o W."""
        if self.stop_requested:
            return False
        self._click_game_focus_safe(relock=relock)
        time.sleep(0.12)
        if not self.stop_requested:
            self.dismiss_escape_menu_if_open(context=f"{context}_chat_click")
        return True

    def auto_locate_world_map_search(self, save_if_drifted=True, img_override=None):
        """Auto-detecta SEARCH, 1er resultado y foco seguro dentro de la ventana del juego."""
        try:
            if img_override is not None:
                res = auto_detect_world_map_search(img_override)
                if res is None:
                    return None
                fx = max(80, int(res["panel_left"] - 210))
                fy = int(res["search"][1] + 220)
                return (res["search"], res["result"], (fx, fy))

            box = self._get_game_scan_box()
            with mss.MSS() as sct:
                shot = sct.grab(box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            res = auto_detect_world_map_search(game_img)
            scan_left, scan_top, scan_w, scan_h = box["left"], box["top"], box["width"], box["height"]

            # Fallback de pantalla completa OpenCV si el juego se movió fuera del scan box
            if res is None and CV_VISION and vision_cv is not None:
                full_img, fx0, fy0 = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(fx0, fy0)
                bgr_full = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                res = vision_cv.detect_world_map_search_cv(bgr_full)
                if res is not None:
                    scan_left, scan_top = fx0, fy0
                    scan_w, scan_h = full_img.size[0], full_img.size[1]
            if res is None:
                return None

            abs_search = (scan_left + res["search"][0], scan_top + res["search"][1])
            abs_result = (scan_left + res["result"][0], scan_top + res["result"][1])
            raw_fx = scan_left + max(80, int(res["panel_left"] - 210))
            raw_fy = scan_top + int(res["search"][1] + 220)
            abs_focus = (
                max(scan_left + 60, min(scan_left + scan_w - 100, raw_fx)),
                max(scan_top + 80, min(scan_top + scan_h - 80, raw_fy)),
            )

            if save_if_drifted:
                old_s = self.cfg.get("search_coords")
                old_r = self.cfg.get("result_coords")
                old_f = self.cfg.get("game_focus_coords")
                drifted = (
                    not old_s or len(old_s) != 2
                    or abs(int(old_s[0]) - abs_search[0]) > 6
                    or abs(int(old_s[1]) - abs_search[1]) > 3
                    or not old_r or len(old_r) != 2
                    or abs(int(old_r[0]) - abs_result[0]) > 12
                    or abs(int(old_r[1]) - abs_result[1]) > 12
                    or not old_f or len(old_f) != 2
                    or _is_game_focus_too_close(old_f, abs_search)
                )
                if drifted:
                    updates = {
                        "search_coords": [abs_search[0], abs_search[1]],
                        "result_coords": [abs_result[0], abs_result[1]],
                    }
                    if not old_f or len(old_f) != 2 or _is_game_focus_too_close(old_f, abs_search):
                        updates["game_focus_coords"] = [abs_focus[0], abs_focus[1]]
                    self.save_config(updates)
                    self.refresh_calibration_badge()
                    self.log_event(
                        f"🎯 Juego/SEARCH auto-localizado: focus={abs_focus}, search={abs_search}, result={abs_result}"
                    )
            return (abs_search, abs_result, abs_focus)
        except Exception:
            return None

    def _recenter_world_map_search_live(self, search_x, search_y, save_if_drifted=True, img_override=None):
        """Re-centra en vivo (región compacta ~320x240, ~4.5ms) el clic dentro de la banda blanca SEARCH."""
        sx_in, sy_in = int(search_x), int(search_y)
        if not CV_VISION or vision_cv is None:
            return (sx_in, sy_in)
        try:
            left = max(0, sx_in - 160)
            top = max(0, sy_in - 90)
            if img_override is not None:
                iw, ih = img_override.size
                right = min(iw, sx_in + 160)
                bottom = min(ih, sy_in + 150)
                if (right - left) < 100 or (bottom - top) < 120:
                    return (sx_in, sy_in)
                roi = img_override.crop((left, top, right, bottom)).convert("RGB")
            else:
                with mss.MSS() as sct:
                    shot = sct.grab({"left": left, "top": top, "width": 320, "height": 240})
                    roi = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            det = vision_cv.detect_world_map_search_cv(roi)
            if det is None or not det.get("search"):
                return (sx_in, sy_in)
            abs_sx = left + int(det["search"][0])
            abs_sy = top + int(det["search"][1])
            abs_rx = left + int(det["result"][0]) if det.get("result") else abs_sx
            abs_ry = top + int(det["result"][1]) if det.get("result") else (abs_sy + 60)
            if abs(abs_sx - sx_in) > 4 or abs(abs_sy - sy_in) > 2:
                if save_if_drifted:
                    updates = {"search_coords": [abs_sx, abs_sy]}
                    old_r = self.cfg.get("result_coords")
                    need_r = (
                        det.get("has_results")
                        or not old_r
                        or len(old_r) != 2
                        or abs(int(old_r[0]) - abs_rx) > 12
                        or abs(int(old_r[1]) - abs_ry) > 12
                    )
                    if need_r:
                        updates["result_coords"] = [abs_rx, abs_ry]
                    self.save_config(updates)
                    self.refresh_calibration_badge()
                    self.log_event(f"🎯 SEARCH re-centrado en vivo: ({sx_in},{sy_in}) -> ({abs_sx},{abs_sy})")
                return (abs_sx, abs_sy)
            return (sx_in, sy_in)
        except Exception:
            return (sx_in, sy_in)

    def _is_world_map_search_open(self, img_override=None, search_coords_override=None):
        """Detecta si el panel SEARCH del World Map está abierto (firma de 3 bandas inmune a cielos blancos)."""
        sx, sy = search_coords_override if search_coords_override else self._get_coords("search_coords", (645, 140))
        try:
            small_patch = False
            if img_override is not None:
                iw, ih = img_override.size
                if iw > 80 and ih > 120:
                    left = max(0, int(sx - 25))
                    top = max(0, int(sy - 28))
                    right = min(iw, int(sx + 26))
                    bottom = min(ih, int(sy + 104))
                    strip = img_override.crop((left, top, right, bottom)).convert("RGB")
                else:
                    small_patch = True
                    strip = img_override.convert("RGB")
                    top = max(0, int(sy - 6))
            else:
                left = max(0, int(sx - 25))
                top = max(0, int(sy - 28))
                with mss.MSS() as sct:
                    shot = sct.grab({"left": left, "top": top, "width": 51, "height": 132})
                    strip = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

            sw, sh = strip.size
            if sw < 5 or sh < 5:
                return False

            def _band_stats(y_abs0, y_abs1):
                y0 = max(0, int(y_abs0 - top))
                y1 = min(sh, int(y_abs1 - top))
                if y1 <= y0:
                    return None
                sub = strip.crop((0, y0, sw, y1))
                pxs = list(sub.getdata())
                if not pxs:
                    return None
                n = len(pxs)
                avg_lum = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pxs) / n
                white_r = sum(1 for r, g, b in pxs if r > 220 and g > 220 and b > 220) / n
                dark_r = sum(1 for r, g, b in pxs if r < 110 and g < 120 and b < 130 and abs(r - b) < 35) / n
                return (avg_lum, white_r, dark_r)

            if small_patch:
                pxs = list(strip.getdata())
                if not pxs:
                    return False
                avg_lum = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pxs) / len(pxs)
                white_r = sum(1 for r, g, b in pxs if r > 220 and g > 220 and b > 220) / len(pxs)
                return bool(avg_lum >= 195.0 and white_r >= 0.45)

            in_stats = _band_stats(sy - 4, sy + 5)
            hdr_stats = _band_stats(sy - 28, sy - 16)
            bot_stats = _band_stats(sy + 90, sy + 104)
            bot_stats_compact = _band_stats(sy + 68, sy + 86)
            if not in_stats or not hdr_stats or (not bot_stats and not bot_stats_compact):
                return False

            in_ok = (in_stats[0] >= 195.0 and in_stats[1] >= 0.45)
            hdr_ok = (hdr_stats[2] >= 0.30)
            bot_ok = bool(
                (bot_stats and bot_stats[2] >= 0.60 and bot_stats[0] <= 95.0)
                or (bot_stats_compact and bot_stats_compact[2] >= 0.60 and bot_stats_compact[0] <= 95.0)
            )
            if in_ok and hdr_ok and bot_ok:
                return True
            if in_ok and bot_ok and not hdr_ok and CV_VISION and vision_cv is not None:
                # Respaldo compacto OpenCV (~3 ms) cuando la cabecera fina del panel SEARCH
                # queda recortada por cielo brillante (ej. Hotel Arcus) o leve desfase DPI.
                cl = max(0, int(sx - 140))
                ct = max(0, int(sy - 70))
                if img_override is not None:
                    iw, ih = img_override.size
                    cr = min(iw, int(sx + 140))
                    cb = min(ih, int(sy + 150))
                    roi = img_override.crop((cl, ct, cr, cb)).convert("RGB")
                else:
                    with mss.MSS() as sct:
                        shot_cv = sct.grab({"left": cl, "top": ct, "width": 280, "height": 220})
                        roi = Image.frombytes("RGB", shot_cv.size, shot_cv.bgra, "raw", "BGRX")
                det_cv = vision_cv.detect_world_map_search_cv(roi)
                if det_cv is not None and det_cv.get("search"):
                    return True
            return False
        except Exception:
            return False

    def _detect_search_panel_left_edge(self, img_override=None, search_coords_override=None):
        """Ubica el borde izquierdo exacto de la caja blanca SEARCH para no invadir el artwork del World Map."""
        sx, sy = search_coords_override if search_coords_override else self._get_coords("search_coords", (645, 140))
        fallback = max(0, int(sx - 58))
        if img_override is not None and img_override.size[0] <= 250:
            return fallback
        try:
            bx0 = max(0, int(sx - 120))
            by0 = max(0, int(sy - 5))
            bw = max(1, min(125, int(sx + 5) - bx0))
            bh = 11
            if img_override is not None:
                iw, ih = img_override.size
                patch = img_override.crop((bx0, by0, min(iw, bx0 + bw), min(ih, by0 + bh))).convert("RGB")
            else:
                with mss.MSS() as sct:
                    shot = sct.grab({"left": bx0, "top": by0, "width": bw, "height": bh})
                    patch = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

            pw, ph = patch.size
            if pw < 5 or ph < 1:
                return fallback
            px = patch.load()
            start_x = min(pw - 1, max(0, int(sx) - bx0))
            dark_run = 0
            for lx in range(start_x, -1, -1):
                max_lum = 0.0
                for ly in range(ph):
                    r, g, b = px[lx, ly][:3]
                    lum = 0.299 * r + 0.587 * g + 0.114 * b
                    if lum > max_lum:
                        max_lum = lum
                if max_lum < 140.0:
                    dark_run += 1
                    if dark_run >= 3:
                        return bx0 + lx + 3
                else:
                    dark_run = 0
            return fallback
        except Exception:
            return fallback

    def _get_search_result_strip_box(self, rx, ry, height, top_pad=14, img_override=None, width=148):
        if img_override is None or img_override.size[0] > 250:
            panel_left = self._detect_search_panel_left_edge(img_override=img_override)
            left = max(0, int(panel_left - 2))
        else:
            sx, _ = self._get_coords("search_coords", (rx, ry - 65))
            left = max(0, int(sx - 58))
        top = max(0, int(ry - top_pad))
        return (left, top, int(width), int(height))

    def _has_search_result_row(self, base_result_coords=None, img_override=None):
        """Confirma visualmente que apareció un resultado verde (barra lima o ícono verde) debajo de SEARCH."""
        rx, ry = base_result_coords if base_result_coords else self._get_coords("result_coords", (643, 254))
        left, top, width, height = self._get_search_result_strip_box(rx, ry, height=66, top_pad=18, img_override=img_override)
        try:
            if img_override is not None:
                iw, ih = img_override.size
                if iw > 250 and ih > 250:
                    strip = img_override.crop((left, top, min(iw, left + width), min(ih, top + height))).convert("RGB")
                else:
                    strip = img_override.convert("RGB")
            else:
                with mss.MSS() as sct:
                    shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
                    strip = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

            sw, sh = strip.size
            lime_rows = 0
            dot_ys = []
            for y in range(sh):
                lime_cnt = 0
                dot_cnt = 0
                for x in range(sw):
                    r, g, b = strip.getpixel((x, y))[:3]
                    if g > 135 and r > 80 and b < 55 and g > b + 90 and g > r + 15:
                        lime_cnt += 1
                    if x < min(sw, 95) and g > 140 and g > b + 35 and g > r + 15:
                        dot_cnt += 1
                if lime_cnt >= 20:
                    lime_rows += 1
                if dot_cnt >= 3:
                    dot_ys.append(y)

            if lime_rows >= 3:
                return True

            # Verificar al menos 3 filas contiguas con ícono verde de mapa
            run_len = 0
            prev_y = None
            for y in dot_ys:
                if prev_y is not None and y <= prev_y + 1:
                    run_len += 1
                else:
                    run_len = 1
                prev_y = y
                if run_len >= 3:
                    return True
            return False
        except Exception:
            return False

    def _wait_for_search_result_row(self, timeout=1.8, poll_interval=0.14):
        """Comprueba si hay resultado verde en SEARCH haciendo polling hasta timeout."""
        if self._has_search_result_row():
            return True
        deadline = time.time() + max(0.0, float(timeout))
        while time.time() < deadline and not self.stop_requested:
            time.sleep(poll_interval)
            if self._has_search_result_row():
                return True
        return False

    def find_search_result_coords(self, search_term, display_name, base_result_coords=None, img_override=None):
        """Desambigua múltiples resultados verdes en SEARCH (ej. 'B4' debajo de 'Aspire Industries B4'), multi-escala y consciente del hover verde."""
        rx, ry = base_result_coords if base_result_coords else self._get_coords("result_coords", (645, 215))
        try:
            small_override = (img_override is not None and img_override.size[0] <= 250)
            if small_override:
                strip = img_override.convert("RGB")
                left = None
                top = max(0, int(ry - 10))
            else:
                left, top, width, height = self._get_search_result_strip_box(
                    rx, ry, height=230, top_pad=18, img_override=img_override, width=230
                )
                if img_override is not None:
                    iw, ih = img_override.size
                    strip = img_override.crop((left, top, min(iw, left + width), min(ih, top + height))).convert("RGB")
                else:
                    with mss.MSS() as sct:
                        shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
                        strip = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

            sw, sh = strip.size
            try:
                import numpy as np
                rgb = np.array(strip)
                r_ch = rgb[:, :, 0].astype(np.int16)
                g_ch = rgb[:, :, 1].astype(np.int16)
                b_ch = rgb[:, :, 2].astype(np.int16)
                green_mask = (g_ch > 140) & ((g_ch - b_ch) > 35) & ((g_ch - r_ch) > 15)
                left_lim = min(sw, 95)
                first_xs = []
                for y in range(sh):
                    xs = np.flatnonzero(green_mask[y, :left_lim])
                    if len(xs) >= 3:
                        first_xs.append(int(xs[0]))
                if not first_xs:
                    return (rx, ry)
                first_xs.sort()
                dot_x = first_xs[len(first_xs) // 4]

                if not small_override and left is not None:
                    if (left + dot_x + 12) <= rx <= (left + dot_x + 140):
                        click_x = rx
                    else:
                        click_x = left + dot_x + 42
                else:
                    click_x = rx

                dx0 = max(0, dot_x - 3)
                dx1 = min(sw, dot_x + max(12, min(26, int(sw * 0.14))))
                green_ys = [int(y) for y in np.flatnonzero(green_mask[:, dx0:dx1].sum(axis=1) >= 3)]

                groups = []
                for y in green_ys:
                    if not groups or y > groups[-1][-1] + 2:
                        groups.append([y])
                    else:
                        groups[-1].append(y)
                groups = [grp for grp in groups if len(grp) >= 3]
                if not groups:
                    return (click_x, ry)

                sample_h = sorted(len(grp) for grp in groups[:min(len(groups), 6)])
                icon_h = max(7.0, float(sample_h[len(sample_h) // 2]))
                list_groups = []
                prev_ym = None
                for grp in groups:
                    if len(grp) > icon_h * 2.2:
                        if list_groups:
                            break
                        continue
                    ym = (grp[0] + grp[-1]) / 2.0
                    if prev_ym is not None and (ym - prev_ym) > icon_h * 2.6:
                        break
                    list_groups.append((ym, grp))
                    prev_ym = ym
                    if len(list_groups) >= 10:
                        break
                if not list_groups:
                    return (click_x, ry)

                half_h = max(3, int(round(icon_h * 0.45)))
                x0 = min(sw - 2, dot_x + int(round(icon_h * 3.8)))
                x1 = min(sw, dot_x + int(round(icon_h * 11.5)))
                row_infos = []
                for y_mid, _grp in list_groups:
                    ym_i = max(0, min(sh - 1, int(round(y_mid))))
                    y0, y1 = max(0, ym_i - half_h), min(sh, ym_i + half_h + 1)
                    patch = rgb[y0:y1, x0:x1]
                    if patch.size == 0:
                        row_infos.append((y_mid, 0.0))
                        continue
                    pr = patch[:, :, 0].astype(np.int16)
                    pg = patch[:, :, 1].astype(np.int16)
                    pb = patch[:, :, 2].astype(np.int16)
                    hover_bg = (pg > 125) & ((pg - pb) > 55) & (pr < 185)
                    if float(hover_bg.mean()) > 0.35:
                        # Sobre barra verde resaltada (hover), el texto blanco/crema mantiene B>70 incluso con compresión CRD
                        txt_px = (pr > 165) & (pg > 175) & (pb > 70)
                    else:
                        # Sobre fondo oscuro, contar texto amarillo/blanco normal
                        lum = 0.299 * pr + 0.587 * pg + 0.114 * pb
                        txt_px = lum > 95
                    row_infos.append((y_mid, float(txt_px.mean())))
            except ImportError:
                first_xs = []
                for y in range(sh):
                    xs = [
                        x for x in range(min(sw, 95))
                        if strip.getpixel((x, y))[1] > 140
                        and strip.getpixel((x, y))[1] > strip.getpixel((x, y))[2] + 35
                        and strip.getpixel((x, y))[1] > strip.getpixel((x, y))[0] + 15
                    ]
                    if len(xs) >= 3:
                        first_xs.append(xs[0])
                if not first_xs:
                    return (rx, ry)
                first_xs.sort()
                dot_x = first_xs[len(first_xs) // 4]
                if not small_override and left is not None:
                    click_x = rx if (left + dot_x + 12) <= rx <= (left + dot_x + 140) else (left + dot_x + 42)
                else:
                    click_x = rx
                dx0, dx1 = max(0, dot_x - 3), min(sw, dot_x + max(12, min(26, int(sw * 0.14))))
                green_ys = [
                    y for y in range(sh)
                    if sum(
                        1 for x in range(dx0, dx1)
                        if strip.getpixel((x, y))[1] > 140
                        and strip.getpixel((x, y))[1] > strip.getpixel((x, y))[2] + 35
                        and strip.getpixel((x, y))[1] > strip.getpixel((x, y))[0] + 15
                    ) >= 3
                ]
                groups = []
                for y in green_ys:
                    if not groups or y > groups[-1][-1] + 2:
                        groups.append([y])
                    else:
                        groups[-1].append(y)
                groups = [grp for grp in groups if len(grp) >= 3]
                if not groups:
                    return (click_x, ry)
                sample_h = sorted(len(grp) for grp in groups[:min(len(groups), 6)])
                icon_h = max(7.0, float(sample_h[len(sample_h) // 2]))
                half_h = max(3, int(round(icon_h * 0.45)))
                x0 = min(sw - 2, dot_x + int(round(icon_h * 3.8)))
                x1 = min(sw, dot_x + int(round(icon_h * 11.5)))
                row_infos = []
                prev_ym = None
                for grp in groups:
                    if len(grp) > icon_h * 2.2:
                        if row_infos:
                            break
                        continue
                    ym = (grp[0] + grp[-1]) / 2.0
                    if prev_ym is not None and (ym - prev_ym) > icon_h * 2.6:
                        break
                    prev_ym = ym
                    ym_i = max(0, min(sh - 1, int(round(ym))))
                    y0, y1 = max(0, ym_i - half_h), min(sh, ym_i + half_h + 1)
                    total_px = 0
                    hov_px = 0
                    dark_txt = 0
                    hov_txt = 0
                    for yy in range(y0, y1):
                        for xx in range(x0, x1):
                            pr, pg, pb = strip.getpixel((xx, yy))[:3]
                            total_px += 1
                            if pg > 125 and (pg - pb) > 55 and pr < 185:
                                hov_px += 1
                            if pr > 165 and pg > 175 and pb > 70:
                                hov_txt += 1
                            if (0.299 * pr + 0.587 * pg + 0.114 * pb) > 95:
                                dark_txt += 1
                    if total_px <= 0:
                        row_infos.append((ym, 0.0))
                    elif (hov_px / total_px) > 0.35:
                        row_infos.append((ym, hov_txt / total_px))
                    else:
                        row_infos.append((ym, dark_txt / total_px))
                    if len(row_infos) >= 10:
                        break

            if not row_infos:
                return (click_x, ry)
            is_burning = bool(re.search(r'\b(?:burning|burnig|burnlng|burnin)\b', display_name or "", re.IGNORECASE))
            if is_burning and len(row_infos) >= 2:
                return (click_x, int(round(top + row_infos[1][0])))
            if len(search_term) <= 4:
                for y_mid, tail_ratio in row_infos:
                    if tail_ratio < 0.07:
                        return (click_x, int(round(top + y_mid)))
            return (click_x, int(round(top + row_infos[0][0])))
        except Exception:
            return (rx, ry)

    def wait_for_screen_load(self, min_wait=1.0, max_wait=4.0, post_bright_wait=0.18, fast_channel=False, return_saw_dark=False):
        """Espera a que termine la carga del mapa distinguiendo fade negro uniforme de mapas oscuros con textura."""
        start_t = time.time()
        fx, fy = self._get_safe_game_focus_coords()
        pw, ph = 360, 220
        try:
            sw, sh = pyautogui.size()
            left = max(0, min(int(sw) - pw, int(fx - pw // 2))) if sw > pw else 0
            top = max(0, min(int(sh) - ph, int(fy - ph // 2))) if sh > ph else 0
            grab_w = min(pw, int(sw)) if sw > 0 else pw
            grab_h = min(ph, int(sh)) if sh > 0 else ph
        except Exception:
            left, top = max(0, int(fx - pw // 2)), max(0, int(fy - ph // 2))
            grab_w, grab_h = pw, ph
        saw_dark = False
        last_black_fade = False
        try:
            with mss.MSS() as sct:
                if fast_channel:
                    time.sleep(0.40)
                    while (time.time() - start_t) < max_wait and not self.stop_requested:
                        shot = sct.grab({"left": left, "top": top, "width": grab_w, "height": grab_h})
                        patch = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").resize((24, 16))
                        pxs = list(patch.getdata())
                        lums = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pxs]
                        avg_lum = sum(lums) / len(lums)
                        std_lum = (sum((lv - avg_lum) ** 2 for lv in lums) / len(lums)) ** 0.5
                        is_black_fade = (avg_lum < 14.0 and std_lum < 10.0)
                        last_black_fade = is_black_fade
                        if is_black_fade:
                            saw_dark = True
                        elif (saw_dark and not is_black_fade) or ((time.time() - start_t) >= 1.05 and not is_black_fade):
                            time.sleep(post_bright_wait)
                            return (True, saw_dark) if return_saw_dark else True
                        time.sleep(0.07)
                else:
                    time.sleep(0.05)
                    while (time.time() - start_t) < max_wait and not self.stop_requested:
                        shot = sct.grab({"left": left, "top": top, "width": grab_w, "height": grab_h})
                        patch = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").resize((24, 16))
                        pxs = list(patch.getdata())
                        lums = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pxs]
                        avg_lum = sum(lums) / len(lums)
                        std_lum = (sum((lv - avg_lum) ** 2 for lv in lums) / len(lums)) ** 0.5
                        is_black_fade = (avg_lum < 14.0 and std_lum < 10.0)
                        last_black_fade = is_black_fade
                        if is_black_fade:
                            saw_dark = True
                        elif (time.time() - start_t) >= min_wait and not is_black_fade:
                            time.sleep(post_bright_wait)
                            return (True, saw_dark) if return_saw_dark else True
                        time.sleep(0.10)
        except Exception:
            time.sleep(0.30)
        ok = (not last_black_fade) and (not self.stop_requested)
        return (ok, saw_dark) if return_saw_dark else ok

    def wait_for_channel_transition(self, max_wait=3.6, post_bright_wait=0.11):
        """Espera el cambio de canal y devuelve (ok, saw_dark) distinguiendo fade negro uniforme de mapas oscuros."""
        start_t = time.time()
        fx, fy = self._get_safe_game_focus_coords()
        pw, ph = 360, 220
        try:
            sw, sh = pyautogui.size()
            left = max(0, min(int(sw) - pw, int(fx - pw // 2))) if sw > pw else 0
            top = max(0, min(int(sh) - ph, int(fy - ph // 2))) if sh > ph else 0
            grab_w = min(pw, int(sw)) if sw > 0 else pw
            grab_h = min(ph, int(sh)) if sh > 0 else ph
        except Exception:
            left, top = max(0, int(fx - pw // 2)), max(0, int(fy - ph // 2))
            grab_w, grab_h = pw, ph
        saw_dark = False
        last_black_fade = False
        try:
            with mss.MSS() as sct:
                time.sleep(0.06)
                while (time.time() - start_t) < max_wait and not self.stop_requested:
                    shot = sct.grab({"left": left, "top": top, "width": grab_w, "height": grab_h})
                    patch = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").resize((24, 16))
                    pxs = list(patch.getdata())
                    lums = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pxs]
                    avg_lum = sum(lums) / len(lums)
                    var_lum = sum((lv - avg_lum) ** 2 for lv in lums) / len(lums)
                    std_lum = var_lum ** 0.5
                    is_black_fade = (avg_lum < 14.0 and std_lum < 10.0)
                    last_black_fade = is_black_fade
                    if is_black_fade:
                        saw_dark = True
                    elif saw_dark and not is_black_fade:
                        time.sleep(post_bright_wait)
                        return (True, True)
                    elif (time.time() - start_t) >= 0.85 and not saw_dark and not is_black_fade:
                        return (True, False)
                    time.sleep(0.045)
                if last_black_fade and not self.stop_requested and float(max_wait) >= 2.0:
                    grace_max = max(float(max_wait), 5.5)
                    while (time.time() - start_t) < grace_max and not self.stop_requested:
                        shot = sct.grab({"left": left, "top": top, "width": grab_w, "height": grab_h})
                        patch = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").resize((24, 16))
                        pxs = list(patch.getdata())
                        lums = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pxs]
                        avg_lum = sum(lums) / len(lums)
                        var_lum = sum((lv - avg_lum) ** 2 for lv in lums) / len(lums)
                        std_lum = var_lum ** 0.5
                        is_black_fade = (avg_lum < 14.0 and std_lum < 10.0)
                        last_black_fade = is_black_fade
                        if not is_black_fade:
                            time.sleep(post_bright_wait)
                            return (True, True)
                        time.sleep(0.045)
        except Exception:
            time.sleep(0.25)
            return (not self.stop_requested, False)
        if last_black_fade:
            return (False, True)
        return (not self.stop_requested, saw_dark)

    def check_death_dialog_on_screen(self, img_override=None):
        """Devuelve (ok_x, ok_y) absoluto si el aviso de muerte está en pantalla, o None."""
        try:
            if img_override is not None:
                return detect_death_revive_dialog(img_override)
            box = self._get_game_scan_box()
            with mss.MSS() as sct:
                shot = sct.grab(box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            pos = detect_death_revive_dialog(game_img)
            if pos is None:
                return None
            return (box["left"] + pos[0], box["top"] + pos[1])
        except Exception:
            return None

    def check_teleport_confirm_on_screen(self, img_override=None):
        """Devuelve (confirm_x, confirm_y) absoluto si aparece el aviso de teleport, o None."""
        try:
            if img_override is not None:
                return detect_teleport_confirm_dialog(img_override)
            box = self._get_game_scan_box()
            with mss.MSS() as sct:
                shot = sct.grab(box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            pos = detect_teleport_confirm_dialog(game_img)
            if pos is None:
                return None
            return (box["left"] + pos[0], box["top"] + pos[1])
        except Exception:
            return None

    def check_already_in_area_on_screen(self, img_override=None):
        """Devuelve (confirm_x, confirm_y) absoluto si aparece 'The area you are currently in.', o None."""
        try:
            if img_override is not None:
                return detect_already_in_area_dialog(img_override)
            box = self._get_game_scan_box()
            with mss.MSS() as sct:
                shot = sct.grab(box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            pos = detect_already_in_area_dialog(game_img)
            if pos is None:
                return None
            return (box["left"] + pos[0], box["top"] + pos[1])
        except Exception:
            return None

    def check_go_now_button_on_screen(self, img_override=None):
        """Devuelve (go_x, go_y) absoluto si aparece el panel [Stop Route] | [Go Now], o None."""
        try:
            if img_override is not None:
                return detect_go_now_button(img_override)
            box = self._get_game_scan_box()
            top_ext = max(0, int(box["top"] - 110))
            height_ext = int(box["height"] + (box["top"] - top_ext))
            scan_box = {
                "left": int(box["left"]),
                "top": top_ext,
                "width": int(box["width"]),
                "height": max(70, height_ext),
            }
            with mss.MSS() as sct:
                shot = sct.grab(scan_box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            pos = detect_go_now_button(game_img)
            if pos is None:
                return None
            return (scan_box["left"] + pos[0], scan_box["top"] + pos[1])
        except Exception:
            return None

    def click_go_now_if_present(self, display_name="", force_pos=None):
        """Si tras viajar aparece el widget con [Go Now], pulsa el botón verde y confirma el teleport."""
        go_pos = self.check_go_now_button_on_screen() or force_pos
        pre_conf = self.check_teleport_confirm_on_screen()
        if go_pos is None and pre_conf is None:
            return False

        confirmed_transition = False
        for _attempt in range(2):
            if self.stop_requested:
                break
            # Si el modal "Will you teleport to this map?" ya está abierto, confirmarlo directo sin volver a clicar [Go Now]
            cur_conf = self.check_teleport_confirm_on_screen()
            if cur_conf is not None:
                self._confirm_teleport_dialog_fast(cur_conf)
                loaded, saw_dark = self.wait_for_screen_load(min_wait=0.9, max_wait=4.0, post_bright_wait=0.18, return_saw_dark=True)
                if self.check_go_now_button_on_screen() is None and self.check_teleport_confirm_on_screen() is None and (loaded or saw_dark):
                    confirmed_transition = True
                    break
                go_pos = self.check_go_now_button_on_screen()
                continue
            if go_pos is None:
                break
            if self.detect_active_channel_in_grid() is not None:
                self._close_channel_dialog_clean()
            self.log_event(f"🧭 Panel de ruta detectado ({display_name}) -> clic en [Go Now]...")
            self.set_status(f"🧭 Clic en [Go Now] ➔ viajando a {display_name}...", "#FFD54F")
            self._force_next_channel_verify = True
            self._collect_onnx_sample_async("go_now", map_key=re.sub(r"[^a-z0-9]", "", str(display_name or "").lower()))
            if getattr(self, "_metrics", None) is not None:
                self._metrics.record_incident("go_now")
                self._metrics.record_event(
                    "go_now", "Ruta Go Now",
                    "Panel de navegación automática detectado",
                    "Clic automático en [Go Now] y confirmación",
                    map_label=str(display_name or ""),
                    resolved=True,
                )
            pyautogui.moveTo(go_pos[0], go_pos[1], duration=0.07)
            pyautogui.click(go_pos[0], go_pos[1])
            self._park_mouse_away_from_channels()

            did_confirm = False
            poll_end = time.time() + 1.50
            while time.time() < poll_end and not self.stop_requested:
                confirm_pos = self.check_teleport_confirm_on_screen()
                if confirm_pos is not None:
                    self._confirm_teleport_dialog_fast(confirm_pos)
                    did_confirm = True
                    break
                time.sleep(0.05)

            _loaded, saw_dark = self.wait_for_screen_load(min_wait=0.9, max_wait=4.0, post_bright_wait=0.18, return_saw_dark=True)
            go_pos = self.check_go_now_button_on_screen()
            if go_pos is None and self.check_teleport_confirm_on_screen() is None and (did_confirm or saw_dark):
                confirmed_transition = True
                break

        return confirmed_transition

    def dismiss_stale_go_now_if_present(self):
        """Cierra un panel [Go Now] residual de un mapa previo pulsando [Stop Route]."""
        go_pos = self.check_go_now_button_on_screen()
        if go_pos is None:
            return False
        stop_x = max(15, int(go_pos[0] - 62))
        stop_y = int(go_pos[1])
        self.log_event("🧭 Cerrando panel [Go Now] previo (Stop Route) antes de buscar nuevo mapa.")
        pyautogui.moveTo(stop_x, stop_y, duration=0.06)
        pyautogui.click(stop_x, stop_y)
        self._park_mouse_away_from_channels()
        time.sleep(0.15)
        return True

    def check_escape_menu_on_screen(self, img_override=None):
        """Devuelve (x0, y0, x1, y1) absoluto si el menú Escape (MENU) está visible, o None."""
        if not CV_VISION or vision_cv is None:
            return None
        try:
            if img_override is not None:
                return vision_cv.detect_escape_menu_cv(img_override)
            box = self._get_game_scan_box()
            top_ext = max(0, int(box["top"] - 80))
            scan_box = {
                "left": int(box["left"]),
                "top": top_ext,
                "width": int(box["width"]),
                "height": max(220, int(box["height"] + (box["top"] - top_ext))),
            }
            with mss.MSS() as sct:
                shot = sct.grab(scan_box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            rect = vision_cv.detect_escape_menu_cv(game_img)
            if rect is None:
                return None
            return (
                scan_box["left"] + int(rect[0]),
                scan_box["top"] + int(rect[1]),
                scan_box["left"] + int(rect[2]),
                scan_box["top"] + int(rect[3]),
            )
        except Exception:
            return None

    def dismiss_escape_menu_if_open(self, context=""):
        """Si el menú Escape (MENU) está abierto, pulsa Esc para salir limpiamente sin clicar opciones."""
        rect = self.check_escape_menu_on_screen()
        if rect is None:
            return False

        ctx_txt = f" ({context})" if context else ""
        self.log_event(f"🛡️ Menú Escape abierto detectado{ctx_txt} -> pulsando Esc para salir...")
        self.set_status("🛡️ Cerrando Menú Escape (Esc)...", "#FFB74D")
        if getattr(self, "_metrics", None) is not None:
            self._metrics.record_incident("esc_menu")
            self._metrics.record_event(
                "esc_menu", "Menú Escape abierto",
                f"El menú interfirió ({context or 'en recorrido'})",
                "Cerrado automáticamente sin loop",
                map_key=str(getattr(self, "current_map_key", "") or ""),
                map_label=str(getattr(self, "current_map_label", "") or ""),
                resolved=True,
            )

        def _wait_menu_closed(timeout=0.75):
            end_t = time.time() + timeout
            cur_r = self.check_escape_menu_on_screen()
            while cur_r is not None and time.time() < end_t and not self.stop_requested:
                time.sleep(0.08)
                cur_r = self.check_escape_menu_on_screen()
            return cur_r

        for attempt in (1, 2, 3):
            if self.stop_requested or rect is None:
                break
            if attempt == 1:
                pydirectinput.press("esc")
                rect = _wait_menu_closed(0.75)
            elif attempt == 2:
                # Botón [X] blanco en la esquina superior derecha de MENU (nunca pulsa 2.º Esc para no re-abrir)
                close_x = int(rect[2] - 4)
                close_y = max(10, int(rect[1] - 16))
                self._click_and_relock(close_x, close_y)
                rect = _wait_menu_closed(0.75)
            else:
                # Último recurso: clic seguro en la barra gris vacía 'MENU' (nunca en Emoticons/Guides/Exit Game) y Esc
                safe_x = int(rect[0] + 25)
                safe_y = max(10, int(rect[1] - 16))
                self._click_and_relock(safe_x, safe_y)
                time.sleep(0.08)
                pydirectinput.press("esc")
                rect = _wait_menu_closed(0.75)

        if not self._mouse_locked and not self.stop_requested:
            self._park_mouse_away_from_channels()
        return True

    def check_login_screen_on_screen(self):
        """Detecta la pantalla de Login/desconexión con el botón izquierdo [Log In] (enmascarando nuestra ventana)."""
        if not CV_VISION or vision_cv is None:
            return None
        try:
            full_img, ox, oy = self._grab_full_screen_for_cv()
            excl = self._get_own_window_rects(ox, oy)
            bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
            info = vision_cv.detect_login_screen_cv(bgr)
            if info is None:
                try:
                    box = self._get_game_scan_box()
                    if box and box.get("width", 0) >= 360 and box.get("height", 0) >= 220:
                        reg = (
                            int(box["left"]) - int(ox),
                            int(box["top"]) - int(oy),
                            int(box["left"]) + int(box["width"]) - int(ox),
                            int(box["top"]) + int(box["height"]) - int(oy),
                        )
                        info = vision_cv.detect_login_screen_cv(bgr, region=reg)
                except Exception:
                    pass
            if info is None:
                return None
            out = dict(info)
            if out.get("login_btn"):
                lx, ly = out["login_btn"]
                out["login_btn"] = (int(ox + lx), int(oy + ly))
            if out.get("modal_center"):
                mx, my = out["modal_center"]
                out["modal_center"] = (int(ox + mx), int(oy + my))
            return out
        except Exception:
            return None

    def _estimate_map_duration_sec(self, ent):
        """Estima cuánto tarda un mapa (teleport + canales pendientes) con promedios reales de métricas."""
        metrics = getattr(self, "_metrics", None)
        avg_tp = 9.0
        avg_ch = 4.5
        if metrics is not None:
            try:
                tp_list = list(getattr(metrics, "teleport_times", []) or [])
                if len(tp_list) >= 2:
                    avg_tp = max(5.0, min(22.0, sum(tp_list) / float(len(tp_list))))
                ch_list = list(getattr(metrics, "channel_times", []) or [])
                if len(ch_list) >= 2:
                    avg_ch = max(2.5, min(14.0, sum(ch_list) / float(len(ch_list))))
            except Exception:
                pass
        cast_set = getattr(ent, "cast_channels", None) or set()
        pend_chs = [c for c in (getattr(ent, "channels", None) or []) if c not in cast_set]
        if not pend_chs:
            pend_chs = list(getattr(ent, "channels", None) or [])
        return float(avg_tp + max(1, len(pend_chs)) * avg_ch)

    def _handle_relogin_catchup_and_notify(self, lost_sec):
        """Calcula cuántos mapas habría avanzado el bot durante el DC, los delega por Discord y salta al siguiente."""
        lost_val = max(1.0, float(lost_sec or 0.0))
        mins, secs = divmod(int(round(lost_val)), 60)
        lost_txt = f"{mins}m {secs:02d}s" if mins > 0 else f"{secs}s"

        with self._entries_lock:
            pending = [
                e for e in self.entries
                if e.key not in self._active_visited_keys and e.key not in self._active_deferred_keys
            ]
            if not pending:
                self.log_event(f"🔌 Reconectado tras {lost_txt} (sin mapas pendientes por delegar).")
                return []

            handoff = []
            accum = 0.0
            for e in pending:
                est = self._estimate_map_duration_sec(e)
                handoff.append(e)
                accum += est
                if accum >= lost_val:
                    break
            if lost_val < 8.0 and len(pending) > 1:
                # Si la reconexión fue ultra rápida (<8s), igual delegar al menos el mapa interrumpido
                handoff = [pending[0]]

            for e in handoff:
                self._active_visited_keys.add(e.key)
                e.status = "Delegado (DC)"

            next_ent = pending[len(handoff)] if len(handoff) < len(pending) else None

        self._relogin_catchup_ts = time.time()
        self._safe_ui(self.refresh_treeview)

        lines = []
        for e in handoff:
            cast_set = getattr(e, "cast_channels", None) or set()
            pend_chs = [c for c in e.channels if c not in cast_set] or list(e.channels)
            ch_txt = ", ".join(str(c) for c in pend_chs)
            lines.append(f"• **{e.label}** (Ch {ch_txt})")

        first_lbl = handoff[0].label
        last_lbl = handoff[-1].label
        resume_txt = next_ent.label if next_ent is not None else "Fin de ronda (próximo ciclo)"
        msg = (
            f"Se perdió conexión y al volver a entrar pasaron **{lost_txt}**.\n"
            f"Por favor **casteen manualmente desde `{first_lbl}` hasta `{last_lbl}`** para no perder Frenzy:\n"
            + "\n".join(lines)
            + f"\n\n➡️ **El bot continúa automáticamente en:** `{resume_txt}`"
        )
        self.log_event(
            f"🔌 Reconectado ({lost_txt}) -> delegando {len(handoff)} mapa(s) a Discord ({first_lbl} → {last_lbl}); bot sigue en '{resume_txt}'."
        )
        self.set_status(
            f"🔌 DC {lost_txt} -> {first_lbl}..{last_lbl} a Discord · siguiendo en {resume_txt}",
            "#FFB74D",
        )
        if hasattr(self, "_report_error_to_discord"):
            try:
                self._report_error_to_discord(
                    "🔌 Reconexión tras DC — Ayuda de casteo",
                    msg,
                    map_label=f"{first_lbl} → {last_lbl}",
                    action_taken=f"Bot salta al mapa siguiente: {resume_txt}",
                    phase=f"DC ({lost_txt})",
                    color=0xF59E0B,
                    force=True,
                    cooldown_sec=0,
                )
            except Exception:
                pass
        if hasattr(self, "_send_voice_alert_async") and getattr(self, "_voice_enabled_cache", False):
            try:
                spoken = (
                    f"Me desconecté y tardé {lost_txt} en volver. "
                    f"Por favor casteen desde {first_lbl} hasta {last_lbl}. "
                    f"Yo continúo en {resume_txt}."
                )
                self._send_voice_alert_async(spoken, title="🔌 Reconexión tras DC")
            except Exception:
                pass
        return handoff

    def recover_login_screen_if_present(self, force_login_pos=None, has_modal_hint=False, extra_lost_sec=0.0):
        """Cierra el aviso de conexión perdida, pulsa [Log In] izquierdo, espera carga, activa Familiares
        y calcula los mapas perdidos para delegarlos por Discord y continuar después de ese rango."""
        relogin_t0 = time.monotonic()
        info = self.check_login_screen_on_screen()
        if info is None and force_login_pos is None:
            return False

        # Confirmación de 2 frames para descartar falsos positivos transitorios (skills/daño cian+naranja)
        if force_login_pos is None and info is not None and not self.stop_requested:
            time.sleep(0.45)
            info_confirm = self.check_login_screen_on_screen()
            if info_confirm is None:
                self.log_event("🛡️ Falso positivo transitorio de Login descartado (pantalla de juego activa).")
                return False
            info = info_confirm

        login_btn = (info.get("login_btn") if info else None) or force_login_pos
        if login_btn is None:
            return False
        has_modal = bool(info.get("has_modal")) if info is not None else bool(has_modal_hint)
        modal_center = (info.get("modal_center") if info else None) or self._get_safe_game_focus_coords()

        self.log_event("🔌 Desconexión/Login detectado -> cerrando aviso y entrando por [Log In]...")
        self.set_status("🔌 Reconectando por [Log In]...", "#FFB74D")

        # Paso A: cerrar modal central ("Connection with the game server has been lost.")
        if has_modal and not self.stop_requested:
            pyautogui.click(int(modal_center[0]), int(modal_center[1]))
            time.sleep(0.12)
            pydirectinput.press("enter")
            time.sleep(0.65)
            info_after = self.check_login_screen_on_screen()
            if info_after is not None and info_after.get("has_modal") and not self.stop_requested:
                pydirectinput.press("enter")
                time.sleep(0.65)
            if info_after is not None and info_after.get("login_btn"):
                login_btn = info_after["login_btn"]

        if self.stop_requested:
            return False

        # Paso B: pulsar el botón cian [Log In] debajo del personaje (izquierda)
        pyautogui.moveTo(int(login_btn[0]), int(login_btn[1]), duration=0.08)
        pyautogui.click(int(login_btn[0]), int(login_btn[1]))
        self._park_mouse_away_from_channels()
        time.sleep(1.30)

        still_login = self.check_login_screen_on_screen()
        if still_login is not None and not self.stop_requested:
            btn2 = still_login.get("login_btn") or login_btn
            pyautogui.moveTo(int(btn2[0]), int(btn2[1]), duration=0.08)
            pyautogui.click(int(btn2[0]), int(btn2[1]))
            self._park_mouse_away_from_channels()
            time.sleep(1.10)

        # Paso C: esperar carga completa dentro del juego (hasta 25s)
        deadline = time.time() + 25.0
        entered = False
        while time.time() < deadline and not self.stop_requested:
            if (
                self.check_login_screen_on_screen() is None
                and (
                    self.detect_game_viewport_live() is not None
                    or self._locate_familiar_icon_live() is not None
                )
            ):
                entered = True
                break
            time.sleep(0.80)

        if not entered or self.stop_requested:
            self.log_event("⚠️ Reconexión [Log In] no terminó de cargar en 25s.")
            self.set_status("⚠️ No cargó tras [Log In] (reintentará).", "#FBBF24")
            return False

        time.sleep(1.80)

        # Paso D: limpiar ubicación previa y verificar/activar Familiares (sin apagar con F8 si ya están activos)
        self.current_map_key = None
        self.current_map_label = ""
        self.current_channel = None
        self.update_memory_badge()

        fam = self._locate_familiar_icon_live()
        if fam is None and not self.stop_requested:
            time.sleep(0.25)
            fam = self._locate_familiar_icon_live()
        if fam is not None:
            self.log_event("🐾 Familiares ya activos tras reconexión.")
            self.set_status("✅ Reconectado · Familiares activos.", "#34D399")
        else:
            self.log_event("🐾 Familiares inactivos tras reconexión -> recargando/activando...")
            self.recharge_familiars_f7(reason="relogin")

        # Reactivar skill pasiva (tecla 5 por defecto) tras reconexión
        self._passive_skill_done_session = False
        self.activate_passive_skill_if_needed(reason="relogin")

        try:
            self.check_fsr_ready_on_screen(update_ui=True)
        except Exception:
            pass

        lost_sec = max(1.0, (time.monotonic() - relogin_t0) + max(0.0, float(extra_lost_sec or 0.0)))
        self._last_relogin_lost_sec = lost_sec
        if getattr(self, "_metrics", None) is not None:
            self._metrics.record_event(
                "relogin", "Reconexión",
                "Desconexión del servidor detectada",
                f"Reconectado por [Log In], familiares y pasiva activados ({int(lost_sec)}s)",
                resolved=True,
            )
        if getattr(self, "is_running", False) and not self.stop_requested:
            self._handle_relogin_catchup_and_notify(lost_sec)

        return True

    def revive_if_dead(self, force_pos=None, force_revive=False):
        """Detecta si el personaje murió (con confirmación en 2 frames para CV), hace clic en OK primero y espera revive."""
        detected_pos = self.check_death_dialog_on_screen()
        from_ai = False
        if detected_pos is not None:
            # Confirmar persistencia estática en un segundo frame para evitar falsos positivos por skills animadas
            time.sleep(0.18)
            confirm_pos = self.check_death_dialog_on_screen()
            if confirm_pos is None:
                return False
            if abs(int(confirm_pos[0]) - int(detected_pos[0])) > 14 or abs(int(confirm_pos[1]) - int(detected_pos[1])) > 14:
                return False
            ok_pos = confirm_pos
        elif force_pos is not None or force_revive:
            ok_pos = force_pos
            from_ai = True
        else:
            return False

        if from_ai:
            self.log_event("💀 Personaje muerto detectado (IA) -> reviviendo...")
        else:
            self.log_event("💀 Personaje muerto detectado -> pulsando OK para revivir...")
        self.set_status("💀 Muerto -> reviviendo (OK) para recastear el mismo mapa...", "#FF8A80")
        if getattr(self, "_metrics", None) is not None:
            self._metrics.record_incident("death")
            self._metrics.record_event(
                "death", "Muerte detectada",
                "El personaje murió en el mapa",
                "Revivido con OK y recast programado",
                map_key=str(getattr(self, "current_map_key", "") or ""),
                map_label=str(getattr(self, "current_map_label", "") or ""),
                channel=getattr(self, "current_channel", None),
                resolved=True,
            )

        # Hacer clic en OK primero (nunca pulsar Enter a ciegas, pues Enter abre el chat si fue falso positivo)
        if ok_pos is not None:
            pyautogui.click(int(ok_pos[0]), int(ok_pos[1]))
            time.sleep(0.35)
        elif from_ai:
            pydirectinput.press("enter")
            time.sleep(0.35)

        for retry_idx in range(2):
            if self.stop_requested:
                break
            re_pos = self.check_death_dialog_on_screen()
            if re_pos is not None:
                pyautogui.click(int(re_pos[0]), int(re_pos[1]))
                time.sleep(0.10)
                pydirectinput.press("enter")
                time.sleep(0.35)
            elif from_ai and retry_idx == 0 and force_pos is not None:
                pyautogui.click(int(force_pos[0]), int(force_pos[1]))
                time.sleep(0.10)
                pydirectinput.press("enter")
                time.sleep(0.35)
            else:
                break

        self.wait_for_screen_load(min_wait=0.70, max_wait=3.5, post_bright_wait=0.16, fast_channel=True)
        if self._is_world_map_search_open():
            pydirectinput.press("esc")
            time.sleep(0.15)
        self._revive_epoch = int(getattr(self, "_revive_epoch", 0)) + 1
        self.current_map_key = "town"
        self.current_map_label = "Ciudad (Revive)"
        self.current_channel = None
        feat = self._capture_minimap_features()
        if feat is not None:
            self._map_brain.learn("town", "Ciudad (Town)", feat)
        self.update_memory_badge()
        return True

    def _clear_search_box(self, search_x, search_y, thorough=False):
        """Limpia la caja SEARCH clicando SIEMPRE en su centro (sin lupa, delete ni end)."""
        self._suppress_hotkey_until = time.time() + 1.0
        pyautogui.moveTo(search_x, search_y, duration=0.05)
        time.sleep(0.05)
        pyautogui.click(search_x, search_y)
        time.sleep(0.12)
        pydirectinput.keyDown("ctrl")
        time.sleep(0.05)
        pydirectinput.press("a")
        time.sleep(0.05)
        pydirectinput.keyUp("ctrl")
        time.sleep(0.04)
        pydirectinput.press("backspace")
        if thorough:
            time.sleep(0.04)
            pyautogui.moveTo(search_x, search_y, duration=0.03)
            time.sleep(0.03)
            pyautogui.click(search_x, search_y)
            time.sleep(0.06)
            pydirectinput.keyDown("ctrl")
            time.sleep(0.05)
            pydirectinput.press("a")
            time.sleep(0.05)
            pydirectinput.keyUp("ctrl")
            time.sleep(0.04)
            pydirectinput.press("backspace")
            for _ in range(22):
                if self.stop_requested:
                    return
                self._suppress_hotkey_until = time.time() + 0.6
                pydirectinput.press("backspace")
                time.sleep(0.008)
        time.sleep(0.05)

    def _clear_and_paste_search(self, search_x, search_y, text_to_copy=None, thorough_clear=False):
        if not self._is_world_map_search_open(search_coords_override=(search_x, search_y)):
            self.log_event("🛡️ Candado SEARCH: World Map cerrado -> abortando pegado para no activar chat/hotkeys.")
            return
        self._clear_search_box(search_x, search_y, thorough=thorough_clear)
        if text_to_copy is not None:
            self._copy_to_clipboard(text_to_copy)
            time.sleep(0.22)
        pydirectinput.keyDown("ctrl")
        time.sleep(0.08)
        pydirectinput.press("v")
        time.sleep(0.08)
        pydirectinput.keyUp("ctrl")
        time.sleep(0.16)
        pydirectinput.press("enter")
        time.sleep(0.55)

    def _type_search_directinput(self, search_x, search_y, search_term):
        if not self._is_world_map_search_open(search_coords_override=(search_x, search_y)):
            self.log_event("🛡️ Candado SEARCH: World Map cerrado -> abortando escritura directa para no pulsar hotkeys.")
            return
        safe_txt = build_layout_safe_search_text(search_term)
        if not safe_txt:
            return
        self._clear_search_box(search_x, search_y, thorough=True)
        for ch in safe_txt.lower():
            if self.stop_requested:
                return
            self._suppress_hotkey_until = time.time() + 0.6
            pydirectinput.press(ch)
            time.sleep(0.03)
        pydirectinput.press("enter")
        time.sleep(0.55)

    def _prepare_clipboard_for_remote_paste(self, text):
        """Copia al portapapeles local y fuerza un ciclo blur -> focus real en Chrome Remote Desktop para sincronizar siempre."""
        self._copy_to_clipboard(text)
        bounced = False
        try:
            if hasattr(ctypes, "windll"):
                user32 = ctypes.windll.user32
                hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
                if hwnd:
                    user32.SetForegroundWindow(hwnd)
                    self._safe_ui(lambda: self.root.focus_force() if self.root.winfo_viewable() else None)
                    time.sleep(0.06)
                    if user32.GetForegroundWindow() != hwnd and self.root.winfo_viewable() and self.root.winfo_width() >= 220:
                        rx = int(self.root.winfo_rootx())
                        ry = int(self.root.winfo_rooty())
                        # Clic en zona vacía de la barra superior de Soni3Laws para romper el bloqueo de foco de Windows
                        # y forzar blur en CRD (así el siguiente clic en el juego dispara window.focus + sync de portapapeles).
                        pyautogui.click(rx + 90, ry + 14)
                        bounced = True
            else:
                self._safe_ui(lambda: self.root.focus_force() if self.root.winfo_viewable() else None)
        except Exception:
            pass
        time.sleep(0.15 if bounced else 0.10)

    def _capture_minimap_state(self):
        """Captura la pantalla UNA vez (enmascarando nuestras ventanas) y devuelve (feat_visual, nombre_ocr_minimapa)."""
        if not CV_VISION or vision_cv is None:
            return (None, "")
        try:
            full_img, ox, oy = self._grab_full_screen_for_cv()
            excl = self._get_own_window_rects(ox, oy)
            bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
            game_rect = None
            if self._cv_game_viewport is not None:
                game_rect = (
                    int(self._cv_game_viewport["left"] - ox),
                    int(self._cv_game_viewport["top"] - oy),
                    int(self._cv_game_viewport["width"]),
                    int(self._cv_game_viewport["height"]),
                )
            feat = vision_cv.extract_minimap_features_cv(bgr, game_rect=game_rect)
            mm_name = ""
            if getattr(self, "_verify_minimap_ocr_cache", True):
                origin = vision_cv.detect_maple_titlebar_cv(bgr)
                if origin is None and game_rect is not None:
                    gx, gy, gw, _gh = game_rect
                    if gy >= 25 and gw < full_img.size[0] - 100:
                        origin = (gx, gy, gw)
                if origin is not None:
                    masked_pil = Image.fromarray(bgr[:, :, ::-1])
                    mm_name = self._read_minimap_map_name_fast(full_img=masked_pil, ox=ox, oy=oy, origin=origin)
            return (feat, mm_name)
        except Exception:
            return (None, "")

    def _capture_minimap_features(self):
        """Captura y extrae la firma visual del minimapa de MapleStory (título + layout)."""
        if not CV_VISION or vision_cv is None:
            return None
        try:
            full_img, ox, oy = self._grab_full_screen_for_cv()
            excl = self._get_own_window_rects(ox, oy)
            bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
            game_rect = None
            if self._cv_game_viewport is not None:
                game_rect = (
                    int(self._cv_game_viewport["left"] - ox),
                    int(self._cv_game_viewport["top"] - oy),
                    int(self._cv_game_viewport["width"]),
                    int(self._cv_game_viewport["height"]),
                )
            return vision_cv.extract_minimap_features_cv(bgr, game_rect=game_rect)
        except Exception:
            return None

    def _read_minimap_map_name_fast(self, full_img=None, ox=0, oy=0, origin=None):
        """Lee rápidamente con WinOCR (texto blanco invertido + borde blanco) el nombre del mapa en el minimapa izquierdo."""
        if not CV_VISION or vision_cv is None:
            return ""
        try:
            need_mask = (full_img is None)
            if full_img is None:
                full_img, ox, oy = self._grab_full_screen_for_cv()
            if origin is None or need_mask:
                excl = self._get_own_window_rects(ox, oy)
                bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                if need_mask:
                    full_img = Image.fromarray(bgr[:, :, ::-1])
                if origin is None:
                    origin = vision_cv.detect_maple_titlebar_cv(bgr)
                    if origin is None and self._cv_game_viewport is not None:
                        gx = int(self._cv_game_viewport["left"] - ox)
                        gy = int(self._cv_game_viewport["top"] - oy)
                        gw = int(self._cv_game_viewport["width"])
                        if gy >= 25 and gw < full_img.size[0] - 100:
                            origin = (gx, gy, gw)
            if origin is None:
                return ""
            iw, ih = full_img.size
            rect = vision_cv.get_minimap_name_rect(origin, img_w=iw, img_h=ih)
            if rect is None:
                return ""
            crop = full_img.crop(rect)
            # Invertir texto claro sobre fondo oscuro -> negro sobre blanco con margen (máxima precisión WinOCR)
            try:
                from PIL import ImageOps
                gray = crop.convert("L")
                inv = ImageOps.invert(gray)
                inv = ImageOps.autocontrast(inv, cutoff=1)
                up = inv.resize((max(1, inv.width * 3), max(1, inv.height * 3)), Image.Resampling.BICUBIC)
                prepped = ImageOps.expand(up, border=20, fill=255).convert("RGB")
                raw = self._ocr_pil_text(prepped, scale=1.0, enhance=False)
            except Exception:
                raw = self._ocr_pil_text(crop, scale=2.6, enhance=True)
            if not raw:
                return ""
            lines = [ln.strip() for ln in re.split(r"[\r\n]+", raw) if ln.strip()]
            # Filtrar ruido muy corto al principio (ej. ícono de mapa leído como 'o' o '.')
            clean = [ln for ln in lines if len(re.sub(r"[^A-Za-z0-9]", "", ln)) >= 2]
            return "\n".join(clean[:2]) if clean else ""
        except Exception:
            return ""

    def _read_search_input_text_fast(self, search_x, search_y):
        """Lee con WinOCR el texto actual dentro del cuadro blanco SEARCH."""
        try:
            panel_left = self._detect_search_panel_left_edge()
            left = max(0, int(panel_left + 2))
            top = max(0, int(search_y - 11))
            width = 165
            height = 22
            with mss.MSS() as sct:
                shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
                crop = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            return self._ocr_pil_text(crop, scale=2.5, enhance=True).replace("\n", " ").strip()
        except Exception:
            return ""

    def _read_search_result_rows_fast(self, search_term, display_name):
        """Lee las filas visibles de resultados bajo SEARCH -> lista de (texto, y_abs) para desambiguación por nombre."""
        try:
            rx, ry = self._get_coords("result_coords", (645, 215))
            left, top, width, height = self._get_search_result_strip_box(
                rx, ry, height=195, top_pad=18, width=230
            )
            with mss.MSS() as sct:
                shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
                strip = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            sw, sh = strip.size
            if CV_VISION and vision_cv is not None:
                rgb = vision_cv.np.asarray(strip)
                r_ch = rgb[:, :, 0].astype(vision_cv.np.int16)
                g_ch = rgb[:, :, 1].astype(vision_cv.np.int16)
                b_ch = rgb[:, :, 2].astype(vision_cv.np.int16)
                green_mask = (g_ch > 140) & ((g_ch - b_ch) > 35) & ((g_ch - r_ch) > 15)
                left_lim = min(sw, 95)
                first_xs = [int(xs[0]) for y in range(sh) for xs in (vision_cv.np.flatnonzero(green_mask[y, :left_lim]),) if len(xs) >= 3]
                if not first_xs:
                    return []
                first_xs.sort()
                dot_x = first_xs[len(first_xs) // 4]
                dx0, dx1 = max(0, dot_x - 3), min(sw, dot_x + max(12, min(26, int(sw * 0.14))))
                green_ys = [int(y) for y in vision_cv.np.flatnonzero(green_mask[:, dx0:dx1].sum(axis=1) >= 3)]
                groups = []
                for y in green_ys:
                    if not groups or y > groups[-1][-1] + 2:
                        groups.append([y])
                    else:
                        groups[-1].append(y)
                groups = [g for g in groups if len(g) >= 3]
                if not groups:
                    return []
                sample_h = sorted(len(g) for g in groups[:min(len(groups), 6)])
                icon_h = max(7.0, float(sample_h[len(sample_h) // 2]))
                out = []
                prev_ym = None
                for grp in groups:
                    if len(grp) > icon_h * 2.2:
                        if out:
                            break
                        continue
                    ym = (grp[0] + grp[-1]) / 2.0
                    if prev_ym is not None and (ym - prev_ym) > icon_h * 2.6:
                        break
                    prev_ym = ym
                    y0 = max(0, int(round(ym - icon_h * 0.72)))
                    y1 = min(sh, int(round(ym + icon_h * 0.72)))
                    x0 = min(sw - 10, max(0, dot_x + int(round(icon_h * 1.1))))
                    row_crop = strip.crop((x0, y0, sw, y1))
                    txt = self._ocr_pil_text(row_crop, scale=2.5, enhance=True).replace("\n", " ").strip()
                    if txt:
                        out.append((txt, int(round(top + ym))))
                    if len(out) >= 6:
                        break
                return out
            return []
        except Exception:
            return []

    def _reset_game_screen_clean(self, context="recovery"):
        """Limpia modales/paneles colgados tras un error antes de continuar al siguiente mapa."""
        try:
            if getattr(self, "_metrics", None) is not None:
                self._metrics.record_incident("screen_recovery")
            if self.detect_active_channel_in_grid() is not None:
                self._close_channel_dialog_clean()
            if not self.stop_requested:
                self.dismiss_escape_menu_if_open(context=context)
            if not self.stop_requested and self._is_world_map_search_open():
                pydirectinput.press("esc")
                time.sleep(0.35)
            if not self.stop_requested:
                self.dismiss_escape_menu_if_open(context=f"{context}_after_esc")
            if not self.stop_requested:
                self.dismiss_stale_go_now_if_present()
            if not self.stop_requested and CV_VISION and vision_cv is not None:
                self.diagnose_and_recover_screen(context=context, target_label=self.current_map_label or "")
            if not self.stop_requested:
                self.dismiss_npc_dialog_if_open(context=context)
            if not self.stop_requested:
                self._dismiss_chat_input_if_stuck(context=context)
            if not self.stop_requested:
                self._click_game_focus_safe(relock=False)
                time.sleep(0.10)
        except Exception:
            pass

    def _confirm_teleport_dialog_fast(self, initial_pos=None):
        """Confirma 'Will you teleport to this map?' con 1 Enter inicial y clics directos en OK (sin 2.º Enter ciego)."""
        if self.stop_requested:
            return False
        # Breve pausa para que MapleStory transfiera el foco del cuadro SEARCH al modal recién abierto
        time.sleep(0.06)
        pydirectinput.press("enter")
        pos2 = None
        poll_end = time.time() + 0.28
        for _ in range(7):
            time.sleep(0.04)
            if self.stop_requested:
                return False
            pos2 = self.check_teleport_confirm_on_screen()
            if pos2 is None or time.time() >= poll_end:
                break
        if pos2 is None:
            return True
        # Si sigue abierto, clicar directamente OK (evita un 2.º Enter ciego que podría abrir el chat)
        pyautogui.moveTo(pos2[0], pos2[1], duration=0.04)
        time.sleep(0.03)
        pyautogui.click(pos2[0], pos2[1])
        time.sleep(0.24)
        if self.stop_requested:
            return False
        pos3 = self.check_teleport_confirm_on_screen()
        if pos3 is None:
            return True
        # Respaldo con un último clic directo únicamente si el modal sigue visible
        click_pos = pos3 or initial_pos
        if click_pos is not None:
            pyautogui.moveTo(click_pos[0], click_pos[1], duration=0.04)
            time.sleep(0.03)
            pyautogui.click(click_pos[0], click_pos[1])
            time.sleep(0.15)
        return True

    def teleport_to_map(self, search_term, display_name, already_copied_in_remote=False):
        tp_start = time.time()
        self._last_teleport_error = ""
        rmem = getattr(self, "_route_memory", None)
        base_key = map_base_key(display_name)
        effective_term = rmem.best_search_term(base_key, search_term) if rmem is not None else search_term
        used_term = effective_term
        chosen_result_text = ""
        chosen_result_rank = None
        used_direct_type = False
        search_text_verified = False
        already_retry_done = False
        ai_sug_term_conf = 0.0

        # Si cayó a pantalla de Login/desconexión antes de abrir World Map, volver a entrar primero
        if self.recover_login_screen_if_present():
            return False
        # Si ya está muerto antes de abrir World Map, revivir primero
        self.revive_if_dead()
        # Cerrar cualquier panel [Go Now] residual para que no secuestre el nuevo mapa
        self.dismiss_stale_go_now_if_present()
        # Cerrar Menú Escape o CHANNEL CHANGE si quedaron abiertos antes de clicar focus o pulsar W
        self.dismiss_escape_menu_if_open(context="pre_teleport")
        if self.detect_active_channel_in_grid() is not None:
            self._close_channel_dialog_clean()
        before_feat = self._capture_minimap_features()
        focus_x, focus_y = self._get_safe_game_focus_coords()
        search_x, search_y = self._get_coords("search_coords", (645, 140))

        def _is_stale_paste(read_txt, target_term, target_label):
            if not read_txt:
                return False
            non_space = re.sub(r"\s+", "", str(read_txt))
            alnum = re.sub(r"[^A-Za-z0-9]", "", non_space)
            # Basura simbólica OCR (ej. "''-scowtori:") o muy corta -> OCR ilegible, NO pegado viejo
            if len(alnum) < 4 or (len(alnum) / max(1, len(non_space))) < 0.72:
                return False
            if rmem is None:
                return False
            from map_memory import is_name_match, map_suffix, name_similarity

            def _eval_pair(txt_cand):
                st, suft = name_similarity(txt_cand, target_term)
                sl, sufl = name_similarity(txt_cand, target_label)
                return st, suft, sl, sufl

            sc_t, suf_t, sc_l, suf_l = _eval_pair(read_txt)
            # Tolerar cursor parpadeante '|' leído como '1'/'l'/'I' al final (ej. 'E2zone21' vs 'B2Zone2')
            no_cur = re.sub(r"[|lI1]$", "", str(read_txt).strip())
            if no_cur and no_cur != str(read_txt).strip() and len(re.sub(r"[^A-Za-z0-9]", "", no_cur)) >= 4:
                st2, suft2, sl2, sufl2 = _eval_pair(no_cur)
                if (suft2 == "equal" or sufl2 == "equal") and max(st2, sl2) >= 0.80:
                    sc_t, suf_t, sc_l, suf_l = st2, suft2, sl2, sufl2

            if (
                self.current_map_label
                and self.current_map_key not in ("", base_key)
                and is_name_match(read_txt, self.current_map_label, min_score=0.86)
            ):
                return True
            _last_tp_lbl = getattr(self, "_last_teleported_map_label", "")
            _last_tp_key = getattr(self, "_last_teleported_map_key", "")
            if (
                _last_tp_lbl
                and _last_tp_key not in ("", base_key)
                and is_name_match(read_txt, _last_tp_lbl, min_score=0.86)
            ):
                return True
            if suf_t == "different" or suf_l == "different":
                return True
            if map_suffix(target_label) and suf_l == "none" and suf_t == "none" and max(sc_t, sc_l) < 0.96:
                t_alnum = re.sub(r"[^A-Za-z0-9]", "", str(target_term or "")).lower()
                r_alnum = re.sub(r"[^A-Za-z0-9]", "", str(read_txt or "")).lower()
                if len(t_alnum) >= 14 and len(r_alnum) >= 5:
                    pref_t = t_alnum[:min(len(t_alnum), len(r_alnum))]
                    if pref_t[:5] == r_alnum[:5] or difflib.SequenceMatcher(None, r_alnum, pref_t).ratio() >= 0.55:
                        return False
                return True
            if max(sc_t, sc_l) < 0.55:
                return True
            return False

        def _is_confirmed_other_map(read_txt, target_term, target_label):
            if not read_txt or rmem is None:
                return False
            from map_memory import is_name_match, name_similarity
            if (
                self.current_map_label
                and self.current_map_key not in ("", base_key)
                and is_name_match(read_txt, self.current_map_label, min_score=0.86)
            ):
                return True
            _last_tp_lbl = getattr(self, "_last_teleported_map_label", "")
            _last_tp_key = getattr(self, "_last_teleported_map_key", "")
            if (
                _last_tp_lbl
                and _last_tp_key not in ("", base_key)
                and is_name_match(read_txt, _last_tp_lbl, min_score=0.86)
            ):
                return True
            _st, suft = name_similarity(read_txt, target_term)
            _sl, sufl = name_similarity(read_txt, target_label)
            return bool(suft == "different" or sufl == "different")

        def _confirm_stale_with_result_row():
            if rmem is None:
                return False
            try:
                ocr_rows = self._read_search_result_rows_fast(effective_term, display_name)
                if ocr_rows and rmem.pick_result_row(ocr_rows, display_name, base_key) is not None:
                    return True
            except Exception:
                pass
            return False

        noted_stale_this_map = False

        def _note_stale_clipboard():
            nonlocal noted_stale_this_map
            if not noted_stale_this_map:
                noted_stale_this_map = True
                self._consecutive_stale_clipboard = int(getattr(self, "_consecutive_stale_clipboard", 0)) + 1
            # Mantener siempre Ctrl+V primero en cada mapa nuevo (sin bloquear 10 min en escritura directa)
            self._prefer_direct_type_until = 0.0

        # Si viene de la app, copiar al portapapeles y rebotar foco para que Chrome Remote Desktop sincronice
        if not already_copied_in_remote:
            self._prepare_clipboard_for_remote_paste(effective_term)

        # Enfocar MapleStory (dispara window.focus en Chrome Remote Desktop -> sincroniza portapapeles)
        # En ciudad usa espacio vacío visual para no abrir NPCs, portales ni baúl.
        wmap_k = self._get_keybind("_world_map_key_cache", "w")
        if self.current_map_key == "town":
            self._click_town_empty_space_safe(relock=False)
        else:
            self._click_game_focus_safe(relock=False)
        cv_located_wmap = False
        if not self._is_world_map_search_open():
            time.sleep(0.28 if self.current_map_key == "town" else 0.18)
            pydirectinput.press(wmap_k)
            _wmap_end = time.time() + 0.55
            for _ in range(14):
                if self.stop_requested or time.time() >= _wmap_end:
                    break
                if self._is_world_map_search_open():
                    break
                time.sleep(0.04)
            if not self._is_world_map_search_open() and not self.stop_requested:
                located = self.auto_locate_world_map_search(save_if_drifted=True)
                if located is not None:
                    search_x, search_y = located[0]
                    cv_located_wmap = True
                else:
                    pydirectinput.press("esc")
                    time.sleep(0.18)
                    self.dismiss_escape_menu_if_open(context="open_world_map")
                    self.dismiss_npc_dialog_if_open(context="open_world_map")
                    if self.current_map_key == "town":
                        self._click_town_empty_space_safe(relock=False)
                    else:
                        # Re-clicar en el mismo punto unificado (derecha del centro) solo si hay viewport cacheado
                        vp_cached = getattr(self, "_cv_game_viewport", None)
                        safe_pt = None
                        if isinstance(vp_cached, dict):
                            if vp_cached.get("center_right_focus"):
                                safe_pt = (int(vp_cached["center_right_focus"][0]), int(vp_cached["center_right_focus"][1]))
                            elif vp_cached.get("width", 0) >= 300 and vp_cached.get("height", 0) >= 200:
                                safe_pt = (
                                    int(vp_cached["left"] + round(vp_cached["width"] * 0.57)),
                                    int(vp_cached["top"] + round(vp_cached["height"] * 0.50)),
                                )
                            elif vp_cached.get("hud_focus"):
                                safe_pt = (int(vp_cached["hud_focus"][0]), int(vp_cached["hud_focus"][1]))
                        if safe_pt is not None:
                            pyautogui.click(safe_pt[0], safe_pt[1])
                    time.sleep(0.12)
                    pydirectinput.press(wmap_k)
                    _wmap_end2 = time.time() + 0.55
                    for _ in range(14):
                        if self.stop_requested or time.time() >= _wmap_end2:
                            break
                        if self._is_world_map_search_open():
                            break
                        time.sleep(0.04)
                    if not self._is_world_map_search_open() and not self.stop_requested:
                        located = self.auto_locate_world_map_search(save_if_drifted=True)
                        if located is not None:
                            search_x, search_y = located[0]
                            cv_located_wmap = True
        else:
            cv_located_wmap = True
            time.sleep(0.32)
            if "search_coords" not in self.cfg or "result_coords" not in self.cfg:
                located = self.auto_locate_world_map_search(save_if_drifted=True)
                if located is not None:
                    search_x, search_y = located[0]
                    cv_located_wmap = True
        if self.stop_requested:
            return False

        if not cv_located_wmap and not self._is_world_map_search_open(search_coords_override=(search_x, search_y)):
            located_fb = self.auto_locate_world_map_search(save_if_drifted=True)
            if located_fb is not None:
                search_x, search_y = located_fb[0]
                cv_located_wmap = True

        if not cv_located_wmap and not self._is_world_map_search_open(search_coords_override=(search_x, search_y)):
            self._last_teleport_error = f"World Map no se abrió para '{display_name}'."
            self.log_event(f"🛡️ World Map no se abrió para '{display_name}' -> abortando sin escribir en gameplay.")
            return False

        # Re-centrado visual rápido (~4.5ms) para evitar clics bajos/desfasados dentro del cuadro SEARCH
        search_x, search_y = self._recenter_world_map_search_live(search_x, search_y, save_if_drifted=True)

        # Intentar siempre primero el pegado rápido Ctrl+V; escritura directa solo como último recurso en este mapa
        metrics_tp = getattr(self, "_metrics", None)
        if metrics_tp is not None and metrics_tp.has_rule("clipboard_guard_map", map_key=display_name):
            time.sleep(0.15)
            metrics_tp.record_rule_prevented("clipboard_guard_map", map_key=display_name)
        self._prefer_direct_type_until = 0.0
        found = False
        stale_detected = False
        # Etapa 1: pegar con pydirectinput Ctrl+V usando el portapapeles ya sincronizado
        self._clear_and_paste_search(search_x, search_y, text_to_copy=None)
        # Si el banner dorado 'Burning Stage' tapa momentáneamente el 1.º resultado, esperar hasta 1.8s
        found = self._wait_for_search_result_row(timeout=1.8)

        # Verificar rápidamente con OCR que Chrome Remote Desktop NO pegó el mapa anterior
        if found and getattr(self, "_verify_minimap_ocr_cache", True) and not self.stop_requested:
            pasted_txt = self._read_search_input_text_fast(search_x, search_y)
            if _is_stale_paste(pasted_txt, effective_term, display_name) and not _confirm_stale_with_result_row():
                stale_detected = True
                if _is_confirmed_other_map(pasted_txt, effective_term, display_name):
                    _note_stale_clipboard()
                if getattr(self, "_metrics", None) is not None:
                    self._metrics.record_incident("stale_clipboard")
                    self._metrics.record_event(
                        "clipboard", "Portapapeles desfasado",
                        f"Pegó '{pasted_txt}' en vez de '{effective_term}'",
                        "Portapapeles re-sincronizado y reintento automático",
                        map_label=str(display_name or ""),
                        resolved=True,
                    )
                self.log_event(
                    f"⚠️ Portapapeles remoto desfasado (pegó '{pasted_txt}' en vez de '{effective_term}') -> reintentando..."
                )
                found = False
            else:
                if pasted_txt:
                    search_text_verified = True
                self._consecutive_stale_clipboard = 0

        # Etapa 2: si no hubo resultado (o se detectó pegado viejo), volver a sincronizar portapapeles y reintentar Ctrl+V
        if not found and not self.stop_requested:
            self._prepare_clipboard_for_remote_paste(effective_term)
            self._click_game_focus_safe(relock=False)
            time.sleep(0.35)
            if self._is_world_map_search_open(search_coords_override=(search_x, search_y)):
                located2 = self.auto_locate_world_map_search(save_if_drifted=True)
                if located2 is not None:
                    search_x, search_y = located2[0]
            self._clear_and_paste_search(search_x, search_y, text_to_copy=None, thorough_clear=True)
            found = self._wait_for_search_result_row(timeout=1.8)
            if found and getattr(self, "_verify_minimap_ocr_cache", True) and not self.stop_requested:
                pasted_txt2 = self._read_search_input_text_fast(search_x, search_y)
                if _is_stale_paste(pasted_txt2, effective_term, display_name) and not _confirm_stale_with_result_row():
                    if _is_confirmed_other_map(pasted_txt2, effective_term, display_name):
                        _note_stale_clipboard()
                    if getattr(self, "_metrics", None) is not None:
                        self._metrics.record_incident("stale_clipboard")
                    self.log_event(
                        f"⚠️ Portapapeles remoto sigue desfasado ('{pasted_txt2}') -> escribiendo '{effective_term}' por teclado directo..."
                    )
                    stale_detected = True
                    found = False
                else:
                    if pasted_txt2:
                        search_text_verified = True
                    self._consecutive_stale_clipboard = 0

        # Etapa 3: último recurso — escritura directa por teclado si ambos pegados fallaron o siguieron viejos
        if not found and not used_direct_type and not self.stop_requested:
            if not stale_detected:
                self.log_event("SEARCH sin resultado tras Ctrl+V -> escribiendo con teclado directo...")
            self._type_search_directinput(search_x, search_y, effective_term)
            used_direct_type = True
            found = self._wait_for_search_result_row(timeout=1.8)

        if not found and self._ai_is_active() and self._is_world_map_search_open() and not self.stop_requested:
            try:
                fi_ai, ox_ai, oy_ai = self._grab_masked_full_pil()
                pick_ai = self._ai_supervisor.pick_search_result_with_ai(
                    fi_ai, display_name, orig_offset=(ox_ai, oy_ai), bypass_cooldown=False,
                )
                if pick_ai and pick_ai.get("anti_bot"):
                    self._trigger_guardian_alert(
                        "ANTI_BOT",
                        f"🤖 IA detectó posible anti-bot/CAPTCHA ({pick_ai.get('reason') or 'anti_bot_detected'}). Pausado para atención humana.",
                    )
                    return False
                sug = str((pick_ai or {}).get("suggested_search_term") or "").strip()
                sug_conf = float((pick_ai or {}).get("confidence") or 0.0)
                if sug and sug.lower() != str(effective_term or "").lower():
                    ok_q = True
                    if rmem is not None and hasattr(rmem, "learn_from_ai"):
                        ok_q, why_q = rmem.learn_from_ai(
                            base_key, display_name,
                            suggested_search_term=sug,
                            confidence=sug_conf,
                            verified_arrival=False,
                        )
                        if not ok_q:
                            self.log_event(f"🤖 Sugerencia SEARCH '{sug}' rechazada por guardrail ({why_q}).")
                    if ok_q:
                        self.log_event(f"🤖 IA sugirió término SEARCH '{sug}' (conf={sug_conf:.2f}) -> probando...")
                        self._type_search_directinput(search_x, search_y, sug)
                        used_direct_type = True
                        if self._wait_for_search_result_row(timeout=1.8):
                            effective_term = sug
                            used_term = sug
                            ai_sug_term_conf = sug_conf
                            found = True
            except Exception as e:
                self.log_event(f"🤖 Error consultando IA para SEARCH '{display_name}': {e}")

        if not found and effective_term != search_term and search_term and not self.stop_requested:
            # Si el término de memoria/catálogo falló en SEARCH, invalidarlo y reintentar con el nombre real de la web
            if rmem is not None and hasattr(rmem, "invalidate_search_term"):
                rmem.invalidate_search_term(base_key, effective_term)
            self.log_event(
                f"🔄 '{effective_term}' sin resultado -> invalidando memoria y reintentando con término web '{search_term}'..."
            )
            if self._is_world_map_search_open():
                self._prepare_clipboard_for_remote_paste(search_term)
                self._click_game_focus_safe(relock=False)
                time.sleep(0.25)
                self._clear_and_paste_search(search_x, search_y, text_to_copy=None, thorough_clear=True)
                if self._wait_for_search_result_row(timeout=1.8):
                    effective_term = search_term
                    used_term = search_term
                    found = True
                elif not self.stop_requested and self._is_world_map_search_open():
                    self._type_search_directinput(search_x, search_y, search_term)
                    used_direct_type = True
                    if self._wait_for_search_result_row(timeout=1.8):
                        effective_term = search_term
                        used_term = search_term
                        found = True

        if not found:
            self._last_teleport_error = f"No se encontró resultado verde en SEARCH para '{effective_term}' (tras Ctrl+V y escritura directa)."
            if rmem is not None:
                rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=False)
            self.diagnose_and_recover_screen(context="teleport_no_result", target_label=display_name, save_on_unknown=True)
            self.log_event(f"No se encontró resultado verde en SEARCH para {display_name} ({effective_term})")
            if self._is_world_map_search_open():
                pydirectinput.press("esc")
                time.sleep(0.22)
            return False

        if self.stop_requested:
            return False

        # Desplazar mouse al resultado verde (Foto 3) y verificar confirmación de teleport
        teleport_confirmed = False
        used_go_now = False
        attempt = 1
        max_attempts = 3
        while attempt <= max_attempts:
            if self.stop_requested:
                break
            res_x, res_y = self.find_search_result_coords(effective_term, display_name)
            if (
                attempt == 1
                and getattr(self, "_verify_minimap_ocr_cache", True)
                and rmem is not None
                and not self.stop_requested
            ):
                ocr_rows = self._read_search_result_rows_fast(effective_term, display_name)
                if ocr_rows:
                    picked = rmem.pick_result_row(ocr_rows, display_name, base_key)
                    if picked is not None:
                        p_idx, p_txt, _p_sc = picked
                        if 0 <= p_idx < len(ocr_rows):
                            res_y = ocr_rows[p_idx][1]
                            chosen_result_text = p_txt
                            chosen_result_rank = p_idx
                            search_text_verified = True
                    elif not used_direct_type and _is_stale_paste(ocr_rows[0][0], effective_term, display_name):
                        # Evitar doble clic sobre un resultado verde que visiblemente pertenece a otro mapa (ej. último mapa de la ronda anterior)
                        _note_stale_clipboard()
                        self.log_event(
                            f"⚠️ Resultado SEARCH muestra '{ocr_rows[0][0]}' en vez de '{display_name}' -> escribiendo por teclado directo..."
                        )
                        self._type_search_directinput(search_x, search_y, effective_term)
                        used_direct_type = True
                        if not self._wait_for_search_result_row(timeout=1.8):
                            attempt += 1
                            continue
                        res_x, res_y = self.find_search_result_coords(effective_term, display_name)
                        ocr_rows2 = self._read_search_result_rows_fast(effective_term, display_name)
                        if ocr_rows2:
                            picked2 = rmem.pick_result_row(ocr_rows2, display_name, base_key)
                            if picked2 is not None:
                                p_idx2, p_txt2, _p_sc2 = picked2
                                if 0 <= p_idx2 < len(ocr_rows2):
                                    res_y = ocr_rows2[p_idx2][1]
                                    chosen_result_text = p_txt2
                                    chosen_result_rank = p_idx2
                                    search_text_verified = True
            pyautogui.moveTo(res_x, res_y, duration=0.09)
            time.sleep(0.10)
            if attempt == 1:
                pyautogui.doubleClick(res_x, res_y, interval=0.09)
            elif attempt == 2:
                time.sleep(0.08)
                pyautogui.doubleClick(res_x, res_y, interval=0.14)
            else:
                pyautogui.click(res_x, res_y)
                time.sleep(0.22)
                pyautogui.doubleClick(res_x, res_y, interval=0.16)
                if attempt == max_attempts and not self.stop_requested:
                    time.sleep(0.15)
                    if self.check_teleport_confirm_on_screen() is None and self._is_world_map_search_open():
                        pydirectinput.press("enter")

            retrying_after_false_already = False
            poll_end = time.time() + 0.95
            while time.time() < poll_end and not self.stop_requested:
                already_pos = self.check_already_in_area_on_screen()
                if already_pos is not None:
                    pyautogui.moveTo(already_pos[0], already_pos[1], duration=0.05)
                    time.sleep(0.04)
                    pyautogui.click(already_pos[0], already_pos[1])
                    time.sleep(0.20)
                    if not self.stop_requested:
                        already_pos2 = self.check_already_in_area_on_screen()
                        if already_pos2 is not None:
                            pyautogui.click(already_pos2[0], already_pos2[1])
                            time.sleep(0.18)
                    if not self.stop_requested and self._is_world_map_search_open():
                        pydirectinput.press("esc")
                        time.sleep(0.20)

                    # Validar que REALMENTE estamos en el mapa objetivo (no portapapeles viejo)
                    feat_here, mm_here = self._capture_minimap_state()
                    real_match = True
                    mm_verdict = "unknown"
                    mm_detail = ""
                    if getattr(self, "_verify_minimap_ocr_cache", True) and rmem is not None and mm_here:
                        known_lbls = []
                        with self._entries_lock:
                            known_lbls = [e.label for e in self.entries]
                        mm_verdict, mm_detail, _other_k = rmem.verify_name(
                            mm_here, display_name, base_key,
                            known_labels=known_lbls,
                            town_name=str(self.cfg.get("town_name") or ""),
                        )
                        if mm_verdict == "mismatch":
                            real_match = False
                    if real_match and mm_verdict != "match" and self.current_map_key and self.current_map_key not in (base_key, ""):
                        # Si la memoria indica otro mapa y OCR no confirmó coincidencia, sospechar pegado viejo
                        # (pero si ya verificamos que SEARCH/resultado coincide con el objetivo, confiar en MapleStory)
                        if not used_direct_type and not search_text_verified:
                            real_match = False
                            mm_detail = f"memoria dice '{self.current_map_label or self.current_map_key}'"

                    if not real_match:
                        _note_stale_clipboard()
                        if getattr(self, "_metrics", None) is not None:
                            self._metrics.record_incident("stale_clipboard")
                            self._metrics.record_incident("wrong_map")
                        if not used_direct_type and not already_retry_done and not self.stop_requested:
                            already_retry_done = True
                            self.log_event(
                                f"⚠️ 'Already in area' falso ({mm_detail}) para '{display_name}' -> escribiendo mapa por teclado directo..."
                            )
                            wmap_open = self._is_world_map_search_open()
                            for open_try in range(2):
                                if wmap_open or self.stop_requested:
                                    break
                                self._click_game_focus_safe(relock=False)
                                time.sleep(0.15)
                                pydirectinput.press(wmap_k)
                                time.sleep(0.55)
                                wmap_open = self._is_world_map_search_open()
                                if not wmap_open and open_try == 0:
                                    loc_re = self.auto_locate_world_map_search(save_if_drifted=True)
                                    if loc_re is not None:
                                        search_x, search_y = loc_re[0]
                                        wmap_open = True
                            if wmap_open and not self.stop_requested:
                                self._type_search_directinput(search_x, search_y, effective_term)
                                used_direct_type = True
                                if self._wait_for_search_result_row(timeout=1.8):
                                    retrying_after_false_already = True
                                    max_attempts = max(max_attempts, attempt + 1)
                                    break
                                self._last_teleport_error = f"No se encontró resultado verde en SEARCH para '{effective_term}' tras recuperar falso 'Already in area'."
                            else:
                                self._last_teleport_error = f"MapleStory dijo 'Already in area' pero estás en otro mapa ({mm_detail}) y no reabrió World Map para '{display_name}'."
                        else:
                            self._last_teleport_error = f"MapleStory dijo 'Already in area' pero estás en otro mapa ({mm_detail}) en vez de '{display_name}'."
                        if rmem is not None:
                            rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=True)
                        return False

                    target_key = re.sub(r'[^a-z0-9]', '', (display_name or '').lower())
                    if target_key:
                        self.current_map_key = target_key
                        self.current_map_label = display_name
                        self.update_memory_badge()
                    if not used_direct_type:
                        self._consecutive_stale_clipboard = 0
                    if mm_verdict == "match" and getattr(self, "_metrics", None) is not None:
                        self._metrics.record_incident("minimap_ok")
                    self.log_event(
                        f"📍 MapleStory confirma que ya estás en '{display_name}' (\"The area you are currently in.\") -> continuando a canales."
                    )
                    if rmem is not None:
                        rmem.record_success(
                            base_key, display_name,
                            search_term=used_term,
                            result_text=chosen_result_text,
                            result_rank=chosen_result_rank,
                            minimap_name=mm_detail if mm_verdict == "match" else mm_here,
                            tp_sec=time.time() - tp_start,
                        )
                    if not self.stop_requested and CV_VISION and vision_cv is not None and feat_here is not None and target_key:
                        self._map_brain.learn(target_key, display_name, feat_here)
                    if not self.stop_requested:
                        self.current_map_key = base_key
                        self.current_map_label = display_name
                    return not self.stop_requested
                confirm_pos = self.check_teleport_confirm_on_screen()
                if confirm_pos is not None:
                    self._confirm_teleport_dialog_fast(confirm_pos)
                    teleport_confirmed = True
                    break
                if not self._is_world_map_search_open():
                    teleport_confirmed = True
                    break
                if self.check_go_now_button_on_screen() is not None:
                    if self._is_world_map_search_open():
                        pydirectinput.press("esc")
                        time.sleep(0.20)
                    if self.click_go_now_if_present(display_name):
                        teleport_confirmed = True
                        used_go_now = True
                        break
                    self.dismiss_stale_go_now_if_present()
                time.sleep(0.05)

            if teleport_confirmed:
                break
            if retrying_after_false_already:
                attempt += 1
                continue
            self.log_event(f"Intento {attempt}/{max_attempts} sin confirmación de teleport para {display_name} -> reintentando doble clic...")
            attempt += 1

        if self.stop_requested:
            return False
        if not teleport_confirmed:
            if self._is_world_map_search_open():
                pydirectinput.press("esc")
                time.sleep(0.25)
            # Revisar si [Go Now] estaba oculto detrás del World Map para ESTE mapa
            if not self.stop_requested and self.click_go_now_if_present(display_name):
                return not self.stop_requested
            # Respaldo OCR: confirmar si ya estábamos en el mapa objetivo (ej. tras reinicio manual que limpió memoria)
            if not self.stop_requested and rmem is not None and getattr(self, "_verify_minimap_ocr_cache", True):
                try:
                    _fh_fb, mm_here_fb = self._capture_minimap_state()
                    if mm_here_fb:
                        with self._entries_lock:
                            known_lbls_fb = [e.label for e in self.entries]
                        mm_v_fb, mm_d_fb, _other_fb = rmem.verify_name(
                            mm_here_fb, display_name, base_key,
                            known_labels=known_lbls_fb,
                            town_name=str(self.cfg.get("town_name") or ""),
                        )
                        if mm_v_fb == "match":
                            self.current_map_key = base_key
                            self.current_map_label = display_name
                            self.update_memory_badge()
                            self.log_event(
                                f"📍 Minimapa OCR confirma que ya estás en '{display_name}' ({mm_d_fb}) -> continuando a canales."
                            )
                            return not self.stop_requested
                except Exception:
                    pass
            self._last_teleport_error = f"No se abrió confirmación de teleport para '{display_name}' ({effective_term}) tras 3 intentos de doble clic."
            if rmem is not None:
                rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=False)
            self.diagnose_and_recover_screen(context="teleport_no_confirm", target_label=display_name, save_on_unknown=True)
            self.log_event(f"No se abrió confirmación de teleport para {display_name} ({effective_term}) tras 3 intentos.")
            return False

        if used_go_now:
            return not self.stop_requested

        self.set_status(f"Viajando a {display_name} ({effective_term})...", "#FFD54F")
        loaded, saw_dark = self.wait_for_screen_load(min_wait=1.0, max_wait=4.5, post_bright_wait=0.18, return_saw_dark=True)
        if not loaded:
            self._last_teleport_error = f"Tiempo agotado cargando '{display_name}' (pantalla sigue oscura)."
            if rmem is not None:
                rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=False)
            return False
        if self._is_world_map_search_open():
            already_pos = self.check_already_in_area_on_screen()
            if already_pos is not None and not self.stop_requested:
                pyautogui.click(already_pos[0], already_pos[1])
                time.sleep(0.18)
                already_pos2 = self.check_already_in_area_on_screen()
                if already_pos2 is not None:
                    pyautogui.click(already_pos2[0], already_pos2[1])
                    time.sleep(0.18)
                if self._is_world_map_search_open():
                    pydirectinput.press("esc")
                    time.sleep(0.20)
                _fh, mm_here = self._capture_minimap_state()
                if getattr(self, "_verify_minimap_ocr_cache", True) and rmem is not None and mm_here:
                    with self._entries_lock:
                        known_lbls = [e.label for e in self.entries]
                    v_alr, d_alr, _ok_alr = rmem.verify_name(
                        mm_here, display_name, base_key,
                        known_labels=known_lbls,
                        town_name=str(self.cfg.get("town_name") or ""),
                    )
                    if v_alr == "mismatch":
                        if getattr(self, "_metrics", None) is not None:
                            self._metrics.record_incident("stale_clipboard")
                            self._metrics.record_incident("wrong_map")
                        self._last_teleport_error = f"'Already in area' pero minimapa dice {d_alr} en vez de '{display_name}'."
                        rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=True)
                        return False
                self.log_event(
                    f"📍 MapleStory confirma que ya estás en '{display_name}' (\"The area you are currently in.\") -> continuando a canales."
                )
                return not self.stop_requested
            confirm_pos = self.check_teleport_confirm_on_screen()
            if confirm_pos is not None and not self.stop_requested:
                self._confirm_teleport_dialog_fast(confirm_pos)
                loaded, sd2 = self.wait_for_screen_load(min_wait=0.8, max_wait=3.5, post_bright_wait=0.18, return_saw_dark=True)
                saw_dark = saw_dark or sd2
            if self._is_world_map_search_open():
                self._last_teleport_error = f"World Map no se cerró tras confirmar teleport a '{display_name}'."
                if rmem is not None:
                    rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=False)
                self.log_event(f"World Map no se cerró tras confirmar teleport a {display_name} ({effective_term}).")
                pydirectinput.press("esc")
                time.sleep(0.20)
                return False
        if not self.stop_requested:
            time.sleep(0.15)
            if self.revive_if_dead():
                return False
            self.click_go_now_if_present(display_name)
            # Verificación rápida de nombre por OCR del minimapa + memoria visual en una sola captura
            if loaded and CV_VISION and vision_cv is not None:
                target_key = re.sub(r'[^a-z0-9]', '', (display_name or '').lower())
                after_feat, minimap_txt = self._capture_minimap_state()
                ocr_verdict = "unknown"
                ocr_detail = ""
                if getattr(self, "_verify_minimap_ocr_cache", True) and rmem is not None and minimap_txt:
                    with self._entries_lock:
                        known_lbls = [e.label for e in self.entries]
                    town_nm = str(self.cfg.get("town_name") or "")
                    ocr_verdict, ocr_detail, other_key = rmem.verify_name(
                        minimap_txt, display_name, base_key,
                        known_labels=known_lbls, town_name=town_nm,
                    )
                    if ocr_verdict == "match":
                        if getattr(self, "_metrics", None) is not None:
                            self._metrics.record_incident("minimap_ok")
                        self.log_event(f"🧭 Minimapa OCR OK: '{ocr_detail}' == '{display_name}'")
                    elif ocr_verdict == "mismatch":
                        if getattr(self, "_metrics", None) is not None:
                            self._metrics.record_incident("minimap_mismatch")
                            self._metrics.record_incident("wrong_map")
                        if self.click_go_now_if_present(display_name):
                            after_feat, minimap_txt = self._capture_minimap_state()
                            if minimap_txt:
                                ocr_verdict, ocr_detail, other_key = rmem.verify_name(
                                    minimap_txt, display_name, base_key,
                                    known_labels=known_lbls, town_name=town_nm,
                                )
                        if ocr_verdict == "mismatch" and self._ai_is_active():
                            ai_v, ai_d = self._try_ai_verify_and_learn_map(display_name, base_key, used_term)
                            if ai_v == "anti_bot":
                                return False
                            if ai_v == "match":
                                ocr_verdict = "match"
                                ocr_detail = ai_d
                                self.log_event(f"🤖 IA corrigió falso mismatch OCR: '{ai_d}' == '{display_name}'")
                        if ocr_verdict == "mismatch" and saw_dark and other_key and other_key == self.current_map_key and before_feat is not None and after_feat is not None:
                            try:
                                mm_sim = float(vision_cv.compare_minimap_features_cv(before_feat, after_feat))
                            except Exception:
                                mm_sim = 1.0
                            if mm_sim < 0.88:
                                self.log_event(
                                    f"🧭 Falso mismatch OCR ignorado tras transición real ({ocr_detail} vs '{display_name}', sim={mm_sim:.2f})."
                                )
                                ocr_verdict = "unknown"
                        if ocr_verdict == "mismatch":
                            self._last_teleport_error = f"Minimapa dice {ocr_detail}, buscabas '{display_name}'."
                            self.log_event(
                                f"🚫 Minimapa dice {ocr_detail}, buscabas '{display_name}' -> reintentando sin castear."
                            )
                            rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=True)
                            if other_key:
                                row_other = rmem.get(other_key) if rmem is not None else None
                                clean_other_lbl = (row_other["label"] if row_other and row_other.get("label") else "")
                                if not clean_other_lbl:
                                    m_lbl = re.search(r"'([^']+)'", str(ocr_detail or ""))
                                    clean_other_lbl = m_lbl.group(1) if m_lbl else str(ocr_detail or other_key)
                                self.current_map_key = other_key
                                self.current_map_label = clean_other_lbl
                                self.update_memory_badge()
                            return False

                if ocr_verdict != "match" and after_feat is not None and target_key:
                    ident = self._map_brain.identify(after_feat)
                    is_real_mismatch = False
                    if ident is not None and ident["key"] != target_key:
                        if ident["key"] == "town" and ident["score"] >= 0.78:
                            is_real_mismatch = True
                        elif (
                            ident["key"] == self.current_map_key
                            and (not saw_dark)
                            and before_feat is not None
                            and vision_cv.compare_minimap_features_cv(before_feat, after_feat) >= 0.90
                        ):
                            is_real_mismatch = True
                        elif (
                            ident["key"] == getattr(self, "_last_teleported_map_key", "")
                            and ident["key"] not in ("", target_key)
                            and ident["score"] >= 0.80
                            and ident.get("margin", 0.0) >= 0.06
                        ):
                            is_real_mismatch = True
                        elif target_key in self._map_brain.maps and ident["score"] >= 0.86 and ident.get("margin", 0.0) >= 0.08:
                            if saw_dark and ident["key"] == self.current_map_key and before_feat is not None:
                                try:
                                    _mm_s = float(vision_cv.compare_minimap_features_cv(before_feat, after_feat))
                                except Exception:
                                    _mm_s = 1.0
                                if _mm_s >= 0.88:
                                    is_real_mismatch = True
                            else:
                                is_real_mismatch = True
                    if is_real_mismatch:
                        self.log_event(
                            f"🗺️ Verificador de mapa: estás en '{ident['label']}' ({ident['score']:.2f}), "
                            f"ibas a '{display_name}' -> buscando [Go Now] / reintentando..."
                        )
                        if self.click_go_now_if_present(display_name):
                            after_feat = self._capture_minimap_features()
                            ident = self._map_brain.identify(after_feat) if after_feat is not None else None
                        if ident is not None and ident["key"] != target_key:
                            if self._ai_is_active():
                                ai_v, ai_d = self._try_ai_verify_and_learn_map(display_name, base_key, used_term)
                                if ai_v == "anti_bot":
                                    return False
                                if ai_v == "match":
                                    ocr_verdict = "match"
                                    ocr_detail = ai_d
                                    ident = None
                                    self.log_event(f"🤖 IA confirmó llegada pese a sospecha visual: '{ai_d}' == '{display_name}'")
                        if ident is not None and ident["key"] != target_key:
                            self._last_teleport_error = f"Terminaste en '{ident['label']}' en lugar de '{display_name}' (score {ident['score']:.2f})."
                            if rmem is not None:
                                rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=True)
                            self.current_map_key = ident["key"]
                            self.current_map_label = ident["label"]
                            self.update_memory_badge()
                            return False
                    elif (
                        not saw_dark
                        and before_feat is not None
                        and self.current_map_key != target_key
                        and vision_cv.compare_minimap_features_cv(before_feat, after_feat) >= 0.94
                    ):
                        if self.click_go_now_if_present(display_name):
                            after_feat = self._capture_minimap_features()
                        if after_feat is not None and vision_cv.compare_minimap_features_cv(before_feat, after_feat) >= 0.94:
                            self._last_teleport_error = f"El minimapa no cambió tras confirmar teleport a '{display_name}' (posible bloqueo o lag)."
                            if rmem is not None:
                                rmem.record_failure(base_key, display_name, reason=self._last_teleport_error, wrong_map=False)
                            self.log_event(f"🗺️ El minimapa no cambió tras teleport a '{display_name}' -> reintentando...")
                            return False

                if after_feat is not None and target_key:
                    self._map_brain.learn(target_key, display_name, after_feat)
                if rmem is not None and base_key:
                    rmem.record_success(
                        base_key, display_name,
                        search_term=used_term,
                        result_text=chosen_result_text,
                        result_rank=chosen_result_rank,
                        minimap_name=ocr_detail if ocr_verdict == "match" else minimap_txt,
                        tp_sec=time.time() - tp_start,
                    )
                    if ai_sug_term_conf >= 0.80 and hasattr(rmem, "learn_from_ai"):
                        ok_p, why_p = rmem.learn_from_ai(
                            base_key, display_name,
                            suggested_search_term=used_term,
                            observed_minimap=ocr_detail if ocr_verdict == "match" else minimap_txt,
                            confidence=ai_sug_term_conf,
                            verified_arrival=True,
                        )
                        if ok_p and why_p == "learned":
                            self.log_event(f"🤖 Término '{used_term}' promovido a memoria permanente para '{display_name}'.")
                            self._safe_ui(self._refresh_memory_ui)
            if loaded and not self.stop_requested and not used_direct_type:
                self._consecutive_stale_clipboard = 0
            # Buff defensivo opcional en mapas peligrosos de Sacred Power
            def_key = getattr(self, "_defensive_buff_key_cache", "")
            if def_key and CV_VISION and vision_cv is not None and loaded and not self.stop_requested:
                try:
                    fi, ox, oy = self._grab_full_screen_for_cv()
                    excl = self._get_own_window_rects(ox, oy)
                    bgr_sp = vision_cv._mask_excluded_rects(vision_cv.to_bgr(fi), excl)
                    if vision_cv.detect_sacred_power_warning_cv(bgr_sp):
                        pydirectinput.press(def_key)
                        time.sleep(0.12)
                        if getattr(self, "_metrics", None) is not None:
                            self._metrics.record_incident("defensive_buff")
                        self.log_event(f"🛡 Aviso Sacred Power detectado -> buff defensivo ({def_key}) activado.")
                except Exception:
                    pass
        if loaded and not self.stop_requested:
            self._last_teleported_map_key = base_key
            self._last_teleported_map_label = display_name
            self._collect_onnx_sample_async("minimap", map_key=base_key)
        return loaded and not self.stop_requested

    # ------------------------------------------------------------------
    # Navegación de Canales con | + Flechas + Enter + Espacio (Foto 4)
    # ------------------------------------------------------------------
    def get_channel_anchors(self):
        c1 = self.cfg.get("ch1_coords")
        c30 = self.cfg.get("ch30_coords")
        if _are_channel_anchors_valid(c1, c30):
            return ((int(c1[0]), int(c1[1])), (int(c30[0]), int(c30[1])))
        return None

    def get_channel_cell_coords(self, channel_num, anchors_override=None):
        anchors = anchors_override if anchors_override is not None else self.get_channel_anchors()
        (x1, y1), (x30, y30) = anchors if anchors else ((290, 334), (536, 431))
        ch = max(1, min(31, int(channel_num)))
        row, col = (6, 0) if ch == 31 else ((ch - 1) // 5, (ch - 1) % 5)
        x = int(round(x1 + col * (x30 - x1) / 4.0))
        y = int(round(y1 + row * (y30 - y1) / 5.0))
        return (x, y)

    def _get_game_scan_box(self):
        sw, sh = pyautogui.size()
        fx, fy = self._get_safe_game_focus_coords()
        sx, _ = self._get_coords("search_coords", (645, 140))
        left = max(0, min(fx, sx) - 420)
        top = max(0, fy - 280)
        right = min(sw, max(fx + 420, sx + 180))
        bottom = min(sh, fy + 340)
        ch1 = self.cfg.get("ch1_coords")
        if ch1 and len(ch1) == 2:
            left = max(0, min(left, int(ch1[0]) - 280))
            top = max(0, min(top, int(ch1[1]) - 340))
        win_box = self._get_auto_game_window_box()
        if win_box is not None:
            left = min(left, win_box["left"])
            top = min(top, win_box["top"])
            right = max(right, win_box["left"] + win_box["width"])
            bottom = max(bottom, win_box["top"] + win_box["height"])
        bc = self.cfg.get("board_crop")
        if bc and len(bc) == 4 and int(bc[0]) > left + 350:
            right = min(right, int(bc[0]))
        return {
            "left": int(max(0, left)),
            "top": int(max(0, top)),
            "width": max(100, int(min(sw, right) - max(0, left))),
            "height": max(100, int(min(sh, bottom) - max(0, top))),
        }

    def _sample_active_channel_from_anchors(self, grid_img, anchors, ox=0, oy=0):
        best_ch, best_ratio = None, 0.0
        white_cells = 0
        gw_img, gh_img = grid_img.size
        for ch in range(1, 32):
            cx, cy = self.get_channel_cell_coords(ch, anchors_override=anchors)
            lx, ly = cx - ox, cy - oy
            if not (0 <= lx < gw_img and 0 <= ly < gh_img):
                continue
            c_hits = 0
            w_hits = 0
            total = 0
            dx_offsets = (-4, -2, 0, 2, 4) if ch == 31 else (-4, 0, 4, 8, 12)
            for dx in dx_offsets:
                for dy in (-4, -2, 0, 2, 4):
                    px, py = lx + dx, ly + dy
                    if 0 <= px < gw_img and 0 <= py < gh_img:
                        r, g, b = grid_img.getpixel((px, py))[:3]
                        total += 1
                        if b > 165 and g > 135 and r < 110:
                            c_hits += 1
                        elif min(r, g, b) > 175 and (max(r, g, b) - min(r, g, b)) < 35:
                            w_hits += 1
            c_ratio = (c_hits / total) if total else 0.0
            w_ratio = (w_hits / total) if total else 0.0
            if c_ratio > best_ratio:
                best_ratio = c_ratio
                best_ch = ch
            if w_ratio >= 0.45:
                white_cells += 1
        return best_ch if (best_ratio >= 0.28 and white_cells >= 15) else None

    def _grab_anchors_region(self, anchors):
        (x1, y1), (x30, y30) = anchors
        row_h = max(12.0, (y30 - y1) / 5.0)
        col_w = max(20.0, (x30 - x1) / 4.0)
        left = max(0, int(x1 - col_w * 0.6))
        top = max(0, int(y1 - row_h * 0.6))
        right = int(x30 + col_w * 0.6)
        bottom = int(y30 + row_h * 1.7)
        with mss.MSS() as sct:
            shot = sct.grab({"left": left, "top": top, "width": max(10, right - left), "height": max(10, bottom - top)})
            grid_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return grid_img, left, top

    def detect_active_channel_in_grid(self, img_override=None, anchors_override=None, force_auto=False):
        """Detecta qué botón CH. 1..31 está resaltado en cian brillante (con auto-detección de la ventana)."""
        try:
            if img_override is not None:
                if anchors_override is not None:
                    return self._sample_active_channel_from_anchors(img_override, anchors_override, 0, 0)
                auto = auto_detect_channel_dialog(img_override)
                if auto is not None:
                    return auto["ch"]
                w4, h4 = img_override.size
                fallback = ((w4 * 0.10, h4 * (0.5 / 7.0)), (w4 * 0.90, h4 * (5.5 / 7.0)))
                return self._sample_active_channel_from_anchors(img_override, fallback, 0, 0)

            # En pantalla real: si OpenCV está activo y aún no fijamos anchors exactos de esta sesión,
            # ejecutar OpenCV una vez (~14ms) para calibrar CH1/CH30 y [Change Channel] al píxel.
            if not force_auto and (self._auto_channel_anchors is not None or not CV_VISION):
                fast_anchors = self._auto_channel_anchors or self.get_channel_anchors()
                if fast_anchors is not None:
                    grid_img, ox, oy = self._grab_anchors_region(fast_anchors)
                    ch = self._sample_active_channel_from_anchors(grid_img, fast_anchors, ox, oy)
                    if ch is not None:
                        self._auto_channel_anchors = fast_anchors
                        return ch

            # Si no detectó con anchors rápidos, auto-detectar el panel completo (con fallback pantalla completa)
            box = self._get_game_scan_box()
            with mss.MSS() as sct:
                shot = sct.grab(box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            auto = auto_detect_channel_dialog(game_img)
            scan_left, scan_top = box["left"], box["top"]
            if auto is None and CV_VISION and vision_cv is not None:
                full_img, fx0, fy0 = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(fx0, fy0)
                bgr_full = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                auto = vision_cv.detect_channel_dialog_cv(bgr_full)
                if auto is not None:
                    scan_left, scan_top = fx0, fy0
            if auto is not None:
                abs_ch1 = (scan_left + auto["ch1"][0], scan_top + auto["ch1"][1])
                abs_ch30 = (scan_left + auto["ch30"][0], scan_top + auto["ch30"][1])
                ch_cx = (abs_ch1[0] + abs_ch30[0]) / 2.0
                ch_cy = (abs_ch1[1] + abs_ch30[1]) / 2.0
                # Rechazar cualquier falso positivo sobre la ventana de MapleCast, barra de tareas o lejos del juego
                own_rects = self._get_own_window_rects(0, 0)
                if any(rx0 <= ch_cx <= rx1 and ry0 <= ch_cy <= ry1 for rx0, ry0, rx1, ry1 in own_rects):
                    return None
                try:
                    _sw, sh = pyautogui.size()
                    if abs_ch30[1] > int(sh) - 60:
                        return None
                except Exception:
                    pass
                if self._cv_game_viewport is not None:
                    vp_bot = int(self._cv_game_viewport["top"] + self._cv_game_viewport["height"])
                    if ch_cy > vp_bot + 40:
                        return None
                if not force_auto:
                    ref_pt = self.cfg.get("game_focus_coords") or self.cfg.get("search_coords")
                    if ref_pt and len(ref_pt) == 2:
                        if abs(ch_cx - float(ref_pt[0])) > 550.0 or abs(ch_cy - float(ref_pt[1])) > 400.0:
                            return None
                self._auto_channel_anchors = (abs_ch1, abs_ch30)
                if auto.get("change_btn"):
                    cbx, cby = auto["change_btn"]
                    self._last_change_channel_btn = (scan_left + cbx, scan_top + cby)
                if auto.get("cancel_btn"):
                    cnx, cny = auto["cancel_btn"]
                    self._last_cancel_channel_btn = (scan_left + cnx, scan_top + cny)
                old1 = self.cfg.get("ch1_coords")
                old30 = self.cfg.get("ch30_coords")
                drifted = (
                    not _are_channel_anchors_valid(old1, old30)
                    or abs(int(old1[0]) - abs_ch1[0]) > 25
                    or abs(int(old1[1]) - abs_ch1[1]) > 25
                    or abs(int(old30[0]) - abs_ch30[0]) > 25
                    or abs(int(old30[1]) - abs_ch30[1]) > 25
                )
                if drifted:
                    self.save_config({"ch1_coords": [abs_ch1[0], abs_ch1[1]], "ch30_coords": [abs_ch30[0], abs_ch30[1]]})
                    self.refresh_calibration_badge()
                    self.log_event(f"Canales CH.1–CH.31 auto-calibrados: CH.1={abs_ch1} | CH.30={abs_ch30}")
                return auto["ch"]
            return None
        except Exception:
            return None

    def diagnose_and_recover_screen(self, context="channel", target_label="", save_on_unknown=False):
        """
        Doctor de pantalla OpenCV: inspecciona la pantalla del juego en una pasada,
        identifica qué está bloqueando (muerte, Go Now, modal, popup de error, World Map),
        aplica recuperación automática y guarda capturas anotadas en debug_cv/.
        """
        if not CV_VISION or vision_cv is None:
            if self.revive_if_dead():
                return "DEAD"
            if self.click_go_now_if_present(target_label):
                return "RECOVERED_MAP"
            return "GAMEPLAY"

        try:
            box = self._get_game_scan_box()
            top_ext = max(0, int(box["top"] - 110))
            scan_box = {
                "left": int(box["left"]),
                "top": top_ext,
                "width": int(box["width"]),
                "height": max(120, int(box["height"] + (box["top"] - top_ext))),
            }
            with mss.MSS() as sct:
                shot = sct.grab(scan_box)
                game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

            diag = vision_cv.diagnose_screen_state_cv(game_img)
            state = diag.get("state", "GAMEPLAY")
            pos = diag.get("pos")
            ms = diag.get("elapsed_ms", 0.0)
            details = diag.get("details") or {}

            if state != "GAMEPLAY":
                self.log_event(f"👁️ OpenCV ({context}): estado={state} ({ms:.0f}ms)")

            if state == "DEAD":
                self.revive_if_dead()
                return "DEAD"

            if state == "GO_NOW":
                self.click_go_now_if_present(target_label)
                return "RECOVERED_MAP"

            if state == "ALREADY_IN_AREA":
                if pos is not None:
                    abs_x = scan_box["left"] + int(pos[0])
                    abs_y = scan_box["top"] + int(pos[1])
                    self._click_and_relock(abs_x, abs_y)
                    time.sleep(0.18)
                already_pos2 = self.check_already_in_area_on_screen()
                if already_pos2 is not None:
                    self._click_and_relock(already_pos2[0], already_pos2[1])
                    time.sleep(0.18)
                if self._is_world_map_search_open():
                    pydirectinput.press("esc")
                    time.sleep(0.20)
                return "ALREADY_IN_AREA"

            if state == "TELEPORT_CONFIRM":
                abs_pos = (scan_box["left"] + int(pos[0]), scan_box["top"] + int(pos[1])) if pos is not None else None
                self._confirm_teleport_dialog_fast(initial_pos=abs_pos)
                self.wait_for_screen_load(min_wait=0.8, max_wait=3.5, post_bright_wait=0.18)
                return "RECOVERED_CONFIRM"

            if state == "CHANNEL_CHANGE_OPEN":
                cb = details.get("change_btn")
                if cb:
                    self._last_change_channel_btn = (scan_box["left"] + cb[0], scan_box["top"] + cb[1])
                cn = details.get("cancel_btn")
                if cn:
                    self._last_cancel_channel_btn = (scan_box["left"] + cn[0], scan_box["top"] + cn[1])
                return "CHANNEL_OPEN"

            if state == "ESC_MENU_OPEN":
                self.log_event("🛡️ OpenCV: Menú Escape abierto detectado -> cerrando con Esc para evitar clic en 'Guides'.")
                pydirectinput.press("esc")
                time.sleep(0.18)
                return "CLOSED_ESC_MENU"

            if state == "LOGIN_SCREEN":
                if self.recover_login_screen_if_present():
                    return "RELOGGED"
                return "LOGIN_SCREEN"

            if state == "WORLD_MAP_OPEN" and context.startswith("channel"):
                pydirectinput.press("esc")
                time.sleep(0.20)
                return "CLOSED_WORLD_MAP"

            if state == "BLOCKING_POPUP":
                snap = vision_cv.save_diagnostic_snapshot_cv(game_img, diag, f"{context}_popup", DEBUG_CV_DIR)
                if snap:
                    self.log_event(f"📸 Diagnóstico OpenCV guardado: {os.path.basename(snap)}")
                if self._ai_is_active():
                    ai_pop = self._handle_popup_with_ai(
                        game_img, scan_box["left"], scan_box["top"],
                        context=context, target_label=target_label,
                    )
                    if ai_pop == "DISMISSED":
                        return "CLEARED_POPUP"
                    if ai_pop == "DEAD":
                        return "DEAD"
                    if ai_pop == "GO_NOW":
                        return "RECOVERED_MAP"
                    if ai_pop == "RELOGGED":
                        return "RELOGGED"
                    if ai_pop in ("ANTI_BOT", "DISCONNECT", "PAUSE_HUMAN"):
                        return ai_pop
                if pos is not None:
                    abs_x = scan_box["left"] + int(pos[0])
                    abs_y = scan_box["top"] + int(pos[1])
                    self._click_and_relock(abs_x, abs_y)
                    time.sleep(0.25)
                # No pulsar Enter a ciegas en popups desconocidos: podría abrir el chat y bloquear W / | / Espacio
                still_blocking = False
                if self.check_escape_menu_on_screen() is not None:
                    self.dismiss_escape_menu_if_open(context=f"{context}_popup")
                elif CV_VISION and vision_cv is not None:
                    try:
                        with mss.MSS() as sct:
                            shot2 = sct.grab(scan_box)
                            game_img2 = Image.frombytes("RGB", shot2.size, shot2.bgra, "raw", "BGRX")
                        still_blocking = vision_cv.detect_blocking_popup_cv(game_img2) is not None
                    except Exception:
                        still_blocking = False
                if still_blocking and not self.stop_requested:
                    self._dismiss_chat_input_if_stuck(context=f"{context}_popup")
                return "CLEARED_POPUP"

            if state == "GAMEPLAY" and save_on_unknown and context != "channel_open" and self._ai_is_active():
                ai_pop = self._handle_popup_with_ai(
                    game_img, scan_box["left"], scan_box["top"],
                    context=context, target_label=target_label,
                )
                if ai_pop == "DEAD":
                    return "DEAD"
                if ai_pop == "GO_NOW":
                    return "RECOVERED_MAP"
                if ai_pop == "RELOGGED":
                    return "RELOGGED"
                if ai_pop == "DISMISSED":
                    return "CLEARED_POPUP"
                if ai_pop in ("ANTI_BOT", "DISCONNECT"):
                    return ai_pop
                if ai_pop == "NONE":
                    return "GAMEPLAY"

            if save_on_unknown:
                snap = vision_cv.save_diagnostic_snapshot_cv(game_img, diag, f"{context}_fail", DEBUG_CV_DIR)
                if snap:
                    self.log_event(f"📸 Diagnóstico OpenCV guardado: {os.path.basename(snap)}")
            return state
        except Exception:
            return "GAMEPLAY"

    def _get_safe_mouse_park_coords(self):
        """Calcula una coordenada segura lejos de CHANNEL CHANGE y lejos de (0, 0) FailSafe."""
        try:
            anchors = self._auto_channel_anchors or self.get_channel_anchors()
            if anchors:
                (x1, y1), _ = anchors
                park_x = max(35, int(x1 - 160))
                # Aparcar DEBAJO del minimapa superior izquierdo para no tapar nunca el reconocimiento de mapa
                park_y = max(255, int(y1 + 25))
            else:
                park_x, park_y = 60, 290
            sw, sh = pyautogui.size()
            park_x = max(10, min(max(10, int(sw) - 10), park_x))
            park_y = max(10, min(max(10, int(sh) - 10), park_y))
            return (park_x, park_y)
        except Exception:
            return (60, 140)

    def _lock_mouse_in_safe_corner(self):
        """Confina el cursor físico a 1x1 px en la esquina segura usando Win32 ClipCursor (sin bloquear teclado)."""
        try:
            park_x, park_y = self._get_safe_mouse_park_coords()
            if hasattr(ctypes, "windll"):
                user32 = ctypes.windll.user32
                try:
                    user32.SetCursorPos(int(park_x), int(park_y))
                except Exception:
                    pass
                rect = _WIN32_RECT(int(park_x), int(park_y), int(park_x) + 1, int(park_y) + 1)
                user32.ClipCursor(ctypes.byref(rect))
                self._mouse_locked = True
            else:
                pyautogui.moveTo(park_x, park_y)
                self._mouse_locked = False
        except Exception:
            self._mouse_locked = False

    def _unlock_mouse(self):
        """Libera siempre el bloqueo Win32 ClipCursor."""
        try:
            if hasattr(ctypes, "windll"):
                ctypes.windll.user32.ClipCursor(None)
        except Exception:
            pass
        self._mouse_locked = False

    def _click_and_relock(self, x, y, double=False):
        """Desbloquea brevemente para mover con eventos reales (Chrome Remote Desktop),
        clicar (o doble clic) en (x, y), esperar confirmación y re-bloquear en esquina segura."""
        was_locked = bool(self._mouse_locked)
        try:
            if was_locked:
                self._unlock_mouse()
            pyautogui.moveTo(int(x), int(y), duration=0.04)
            time.sleep(0.03)
            if double:
                pyautogui.doubleClick(int(x), int(y), interval=0.055)
            else:
                pyautogui.click(int(x), int(y))
            time.sleep(0.05)
        finally:
            if was_locked and not self.stop_requested:
                self._lock_mouse_in_safe_corner()
            else:
                self._unlock_mouse()
                if not self.stop_requested:
                    self._park_mouse_away_from_channels()

    @contextlib.contextmanager
    def _mouse_lock_guard(self, enabled=None):
        """Bloquea el mouse durante el cambio de canal (reentrante seguro) y garantiza liberación en finally."""
        use_lock = bool(getattr(self, "_lock_mouse_on_cc_cache", True)) if enabled is None else bool(enabled)
        if not use_lock:
            self._park_mouse_away_from_channels()
            yield
            return
        if self._mouse_locked:
            yield
            return
        try:
            self._lock_mouse_in_safe_corner()
            yield
        finally:
            self._unlock_mouse()

    def _park_mouse_away_from_channels(self):
        """Aleja el cursor a una esquina segura fuera de CHANNEL CHANGE para evitar hover/confusión."""
        try:
            if self._mouse_locked:
                self._lock_mouse_in_safe_corner()
                return
            park_x, park_y = self._get_safe_mouse_park_coords()
            cur_x, cur_y = pyautogui.position()
            if abs(cur_x - park_x) > 15 or abs(cur_y - park_y) > 15:
                pyautogui.moveTo(park_x, park_y)
        except Exception:
            pass

    def open_channel_dialog(self):
        """
        Abre la tabla de canales (Foto 4) con la tecla |.
        En teclados español/latinoamericano (ESP LAA), la tecla física | corresponde
        al scancode DirectInput 0x29 (mapeado como '`' en pydirectinput).
        """
        self._park_mouse_away_from_channels()
        key_cfg = (getattr(self, "_channel_key_cache", "|") or "|").strip()
        if key_cfg in ("|", "°", "¬", "`", "tilde", "grave"):
            pydirectinput.press("`")
        else:
            pydirectinput.press(key_cfg.lower())
        time.sleep(0.06)

    def _poll_channel_dialog_open(self, timeout=0.65):
        deadline = time.time() + timeout
        while time.time() < deadline and not self.stop_requested:
            ch = self.detect_active_channel_in_grid()
            if ch is not None:
                return ch
            time.sleep(0.03)
        return None

    def _close_channel_dialog_clean(self):
        # Cierre primario por clic en [Cancel] (puro mouse: NUNCA abre MENU aunque el panel ya se cerrara)
        if self.detect_active_channel_in_grid() is None:
            self.dismiss_escape_menu_if_open(context="close_ch_idle")
            return
        cancel_btn = getattr(self, "_last_cancel_channel_btn", None)
        if cancel_btn is None and CV_VISION:
            self.detect_active_channel_in_grid(force_auto=True)
            cancel_btn = getattr(self, "_last_cancel_channel_btn", None)
        if cancel_btn is not None:
            cnx, cny = cancel_btn
            self._click_and_relock(cnx, cny)
            end_c = time.time() + 0.65
            while time.time() < end_c and not self.stop_requested:
                if self.detect_active_channel_in_grid() is None:
                    break
                time.sleep(0.06)
        if not self.stop_requested and self.detect_active_channel_in_grid() is not None:
            pydirectinput.press("esc")
            end_e = time.time() + 0.55
            while time.time() < end_e and not self.stop_requested:
                if self.detect_active_channel_in_grid() is None:
                    break
                time.sleep(0.06)
        self.dismiss_escape_menu_if_open(context="after_close_ch")

    def _select_channel_in_dialog(self, cur_ch, t_ch):
        """
        Selecciona t_ch en el panel CHANNEL CHANGE abierto:
          1. Método principal (O(1)): clic directo sobre la celda exacta detectada por OpenCV,
             regreso inmediato a la esquina segura + re-bloqueo + verificación cian.
          2. Auto-recalibración si el panel se movió (re-detecta anchors con OpenCV y re-clica).
          3. Respaldo: flechas rápidas (~82ms/paso) si el clic directo no fijó el canal exacto.
        """
        now_ch = cur_ch
        if self._auto_channel_anchors is None and CV_VISION and not self.stop_requested:
            self.detect_active_channel_in_grid(force_auto=True)
        anchors = self._auto_channel_anchors or self.get_channel_anchors()
        if anchors is None and not self.stop_requested:
            self.detect_active_channel_in_grid(force_auto=True)
            anchors = self._auto_channel_anchors or self.get_channel_anchors()

        cx, cy = self.get_channel_cell_coords(t_ch, anchors_override=anchors)
        if self.stop_requested:
            return now_ch
        self._click_and_relock(cx, cy)
        time.sleep(0.16)
        read_ch = self.detect_active_channel_in_grid()
        if read_ch == t_ch:
            return t_ch
        if read_ch is not None:
            now_ch = read_ch

        # Paso B: auto-recalibración por si el panel se movió respecto a los anchors cacheados
        if not self.stop_requested:
            refreshed_ch = self.detect_active_channel_in_grid(force_auto=True)
            if refreshed_ch is None:
                return None
            if refreshed_ch == t_ch:
                return t_ch
            now_ch = refreshed_ch
            if self._auto_channel_anchors is not None:
                cx2, cy2 = self.get_channel_cell_coords(t_ch, anchors_override=self._auto_channel_anchors)
                if abs(cx2 - cx) > 6 or abs(cy2 - cy) > 6:
                    self._click_and_relock(cx2, cy2)
                    time.sleep(0.16)
                    read_ch2 = self.detect_active_channel_in_grid()
                    if read_ch2 == t_ch:
                        return t_ch
                    if read_ch2 is None:
                        refreshed_ch2 = self.detect_active_channel_in_grid(force_auto=True)
                        if refreshed_ch2 is None:
                            return None
                        read_ch2 = refreshed_ch2
                        if read_ch2 == t_ch:
                            return t_ch
                    now_ch = read_ch2

        # Paso C: respaldo con flechas rápidas para micro-ajuste si el clic no bastó
        # Guardia anti-cuerda/gameplay: jamás enviar flechas (en especial 'down'/'up') si CHANNEL CHANGE se cerró.
        if now_ch is not None and now_ch != t_ch and not self.stop_requested:
            for _pass in range(2):
                if self.stop_requested:
                    return now_ch
                if self.detect_active_channel_in_grid() is None:
                    return None
                moves = compute_arrow_path(now_ch, t_ch)
                if not moves:
                    break
                for mk in moves:
                    if self.stop_requested:
                        return now_ch
                    if mk in ("down", "up") and self.detect_active_channel_in_grid() is None:
                        return None
                    pydirectinput.press(mk)
                    time.sleep(0.065)
                time.sleep(0.15)
                read_ch3 = self.detect_active_channel_in_grid()
                if read_ch3 == t_ch:
                    return t_ch
                if read_ch3 is None:
                    return None
                now_ch = read_ch3
        return now_ch

    def _enter_channel_by_double_click(self, cur_ch, t_ch, cc_attempt=1):
        """
        Entra directamente al canal objetivo t_ch con doble clic del mouse sobre su celda exacta:
          - Caso A (rápido): CHANNEL CHANGE se cierra de inmediato tras el doble clic -> listo.
          - Caso B (lag remoto): quedó seleccionado t_ch en cian -> clic en [Change Channel] (o doble clic / Enter).
          - Caso C (desalineado): cayó en otro canal -> re-ancla con OpenCV vía _select_channel_in_dialog,
            verifica compuerta estricta now_ch == t_ch antes de confirmar y si no coincide devuelve (False, now_ch).
        """
        if (self._auto_channel_anchors is None or cc_attempt >= 2) and CV_VISION and not self.stop_requested:
            self.detect_active_channel_in_grid(force_auto=True)
        anchors = self._auto_channel_anchors or self.get_channel_anchors()
        if anchors is None and not self.stop_requested:
            self.detect_active_channel_in_grid(force_auto=True)
            anchors = self._auto_channel_anchors or self.get_channel_anchors()

        cx, cy = self.get_channel_cell_coords(t_ch, anchors_override=anchors)
        if self.stop_requested:
            return (False, cur_ch)

        # Doble clic directo sobre la celda CH. t_ch (entrada en 1 solo movimiento)
        self._click_and_relock(cx, cy, double=True)
        time.sleep(0.22)
        if self.stop_requested:
            return (False, cur_ch)

        still_ch = self.detect_active_channel_in_grid()

        # Caso A: el doble clic cerró CHANNEL CHANGE inmediatamente
        if still_ch is None:
            return (True, None)

        # Caso B: el doble clic dejó seleccionado t_ch pero no cerró (ej. latencia de Chrome Remote Desktop)
        if still_ch == t_ch:
            if self._last_change_channel_btn is None and CV_VISION:
                self.detect_active_channel_in_grid(force_auto=True)
            if self._last_change_channel_btn is not None:
                cbx, cby = self._last_change_channel_btn
                self._click_and_relock(cbx, cby)
                time.sleep(0.20)
            else:
                self._click_and_relock(cx, cy, double=True)
                time.sleep(0.20)
            if not self.stop_requested and self.detect_active_channel_in_grid() is not None:
                if self._last_change_channel_btn is not None:
                    cbx, cby = self._last_change_channel_btn
                    self._click_and_relock(cbx, cby)
                else:
                    self._click_and_relock(cx, cy, double=True)
                time.sleep(0.20)
            return (True, None)

        # Caso C: el doble clic cayó en otro canal (ej. panel movido) -> recuperar con OpenCV + compuerta estricta
        now_ch = self._select_channel_in_dialog(still_ch, t_ch)
        if self.stop_requested:
            return (False, now_ch)
        if now_ch != t_ch:
            return (False, now_ch)

        fresh_anchors = self._auto_channel_anchors or anchors
        cx2, cy2 = self.get_channel_cell_coords(t_ch, anchors_override=fresh_anchors)
        self._click_and_relock(cx2, cy2, double=True)
        time.sleep(0.22)
        if not self.stop_requested and self.detect_active_channel_in_grid() is not None:
            if self._last_change_channel_btn is not None:
                cbx, cby = self._last_change_channel_btn
                self._click_and_relock(cbx, cby)
                time.sleep(0.20)
        if not self.stop_requested and self.detect_active_channel_in_grid() is not None:
            if self._last_change_channel_btn is not None:
                cbx, cby = self._last_change_channel_btn
                self._click_and_relock(cbx, cby)
            else:
                self._click_and_relock(cx2, cy2, double=True)
            time.sleep(0.20)
        return (True, None)

    def verify_current_channel_on_screen(self, expected_ch, force_reopen=False):
        """
        Abre (si hace falta) CHANNEL CHANGE y verifica visualmente el canal real en pantalla.
        Si force_reopen=True, cierra y reabre el panel para evitar leer una selección cian vieja (ej. CH. 11).
        Devuelve (actual_ch, dialog_is_open). Si coincide con expected_ch, cierra el panel y devuelve (ch, False).
        """
        with self._mouse_lock_guard():
            self.dismiss_escape_menu_if_open(context="verify_ch")
            if self._is_world_map_search_open():
                pydirectinput.press("esc")
                time.sleep(0.12)
                self._click_game_focus_safe(relock=True)
                time.sleep(0.06)

            if force_reopen and self.detect_active_channel_in_grid() is not None and not self.stop_requested:
                self._close_channel_dialog_clean()
                time.sleep(0.10)

            actual_ch = self.detect_active_channel_in_grid()
            if actual_ch is None and not self.stop_requested:
                self.open_channel_dialog()
                actual_ch = self._poll_channel_dialog_open(timeout=0.60)

            if actual_ch is None and not self.stop_requested:
                if self.revive_if_dead():
                    return (None, False)
                self._click_game_focus_safe(relock=True)
                time.sleep(0.08)
                self.open_channel_dialog()
                actual_ch = self._poll_channel_dialog_open(timeout=0.60)

            if actual_ch is not None and actual_ch != expected_ch:
                auto_ch = self.detect_active_channel_in_grid(force_auto=True)
                if auto_ch is not None:
                    actual_ch = auto_ch

            if actual_ch == expected_ch:
                self._close_channel_dialog_clean()
                return (actual_ch, False)

            return (actual_ch, actual_ch is not None)

    def navigate_and_cast_channel(self, target_ch, force_strict_verify=False, force_frenzy_confirm=False):
        """Abre |, bloquea el mouse en esquina segura, entra al canal objetivo con doble clic directo sobre su celda
        (respaldo automático con [Change Channel] / OpenCV / flechas) y verifica visualmente antes de Espacio.
        Devuelve True (OK verificado), False (error de canal sin castear) o 'DEAD' (murió y ya se revivió)."""
        t_ch = max(1, min(31, int(target_ch)))
        self._last_channel_error = ""
        force_after_inc = bool(getattr(self, "_force_next_channel_verify", False))
        strict_verify = bool(getattr(self, "_verify_channel_cache", False)) or bool(force_strict_verify) or force_after_inc
        if force_after_inc:
            self._force_next_channel_verify = False
        do_frenzy_confirm = bool(getattr(self, "_confirm_frenzy_cache", False)) or bool(force_frenzy_confirm)
        ch_t0 = time.time()
        revive_epoch_start = int(getattr(self, "_revive_epoch", 0))

        def _revived_or_in_town():
            return (
                getattr(self, "current_map_key", None) == "town"
                or int(getattr(self, "_revive_epoch", 0)) != revive_epoch_start
            )

        if _revived_or_in_town() or self.revive_if_dead():
            return "DEAD"

        self.click_go_now_if_present(self.current_map_label or "")
        if self.stop_requested:
            return False
        if _revived_or_in_town() or self.revive_if_dead():
            return "DEAD"

        verified_ok = False
        skipped_cc = False
        pre_opened_ch = None
        last_seen_ch = None
        cc_open_ms = None
        cc_switch_sec = None
        cc_attempts_used = 0
        saw_dark_flag = None

        with self._mouse_lock_guard():
            # Verificar memoria de canal antes de saltar el cambio de canal
            if self.current_channel == t_ch:
                if not strict_verify:
                    verified_ok = True
                    skipped_cc = True
                else:
                    self.set_status(f"🛡️ Verificando en pantalla Ch {t_ch:02d}...", "#80DEEA")
                    actual_ch, dlg_open = self.verify_current_channel_on_screen(t_ch)
                    if _revived_or_in_town() or self.revive_if_dead():
                        return "DEAD"
                    if actual_ch == t_ch:
                        verified_ok = True
                        skipped_cc = True
                    elif actual_ch is not None:
                        self.log_event(f"⚠️ Memoria decía Ch {t_ch:02d} pero en pantalla estás en Ch {actual_ch:02d} -> corrigiendo...")
                        pre_opened_ch = actual_ch if dlg_open else None
                        last_seen_ch = actual_ch

            # Bucle cerrado de cambio de canal + verificación (hasta 3 intentos)
            if not verified_ok:
                for cc_attempt in (1, 2, 3):
                    if self.stop_requested:
                        return False
                    cc_attempts_used = cc_attempt

                    # Paso 1: asegurar CHANNEL CHANGE abierto y leer canal actual
                    if pre_opened_ch is not None:
                        cur_ch = pre_opened_ch
                        pre_opened_ch = None
                    else:
                        self.set_status(f"Abriendo | -> Ch {t_ch:02d} ({cc_attempt}/3)...", "#00E5FF")
                        self.dismiss_escape_menu_if_open(context="channel_open")
                        if self._is_world_map_search_open():
                            pydirectinput.press("esc")
                            time.sleep(0.12)
                            self._click_game_focus_safe(relock=True)
                            time.sleep(0.06)

                        t_open0 = time.monotonic()
                        self.open_channel_dialog()
                        if self.stop_requested:
                            return False
                        cur_ch = self._poll_channel_dialog_open(timeout=0.60)
                        if cur_ch is None and not self.stop_requested:
                            if self.revive_if_dead():
                                return "DEAD"
                            self._click_game_focus_safe(relock=True)
                            time.sleep(0.08)
                            t_open0 = time.monotonic()
                            self.open_channel_dialog()
                            cur_ch = self._poll_channel_dialog_open(timeout=0.60)
                        if cur_ch is not None:
                            cc_open_ms = int(round((time.monotonic() - t_open0) * 1000.0))

                    if cur_ch is None:
                        diag = self.diagnose_and_recover_screen(
                            context="channel_open", target_label=self.current_map_label or "", save_on_unknown=True,
                        )
                        if diag == "DEAD" or diag == "RELOGGED":
                            return "DEAD"
                        if diag in ("RECOVERED_MAP", "RECOVERED_CONFIRM", "CLOSED_WORLD_MAP", "CLOSED_ESC_MENU", "CLEARED_POPUP") and cc_attempt < 3:
                            continue
                        if diag == "GAMEPLAY" and cc_attempt < 3 and self._is_any_game_surface_visible():
                            self.log_event(
                                f"⏳ Panel CHANNEL CHANGE no abrió aún (posible chat activo o animación de skill/combate, intento {cc_attempt}/3) -> clic seguro en juego y reintentando..."
                            )
                            if getattr(self, "_combat_jump_cc_cache", False) and not self.stop_requested:
                                pydirectinput.press("alt")
                                time.sleep(0.30)
                                if getattr(self, "_metrics", None) is not None:
                                    self._metrics.record_incident("combat_jump")
                            time.sleep(0.65 if cc_attempt == 1 else 0.90)
                            self._dismiss_chat_input_if_stuck(context="channel_open", relock=True)
                            continue
                        if not self._is_any_game_surface_visible():
                            time.sleep(1.5)
                            if not self._is_any_game_surface_visible():
                                self._play_30s_warning_alarm()
                                msg = "⚠️ No se ve MapleStory en pantalla (¿cerrado o tapado por Chrome?). Revisa la ventana del juego."
                                self.log_event(msg)
                                self._request_stop("no_game_cc", msg, "#F8312F")
                                self._report_error_to_discord(
                                    "🚨 Juego no visible en pantalla",
                                    "No se detectó MapleStory/Chrome Remote Desktop al intentar abrir Canales (`|`).",
                                    map_label=getattr(self, "current_map_label", "") or "Desconocido",
                                    target_ch=t_ch,
                                    action_taken="Ronda detenida por seguridad.",
                                    phase="Cambio de Canal",
                                    color=0xEF4444,
                                    force=self._discord_flag("_discord_alert_security_cache", "discord_alert_security_var", default=True),
                                )
                                return False
                            continue
                        self._last_channel_error = f"No se detectó el panel CHANNEL CHANGE tras pulsar '|' buscando CH. {t_ch:02d}."
                        self.log_event("No se detectó CHANNEL CHANGE tras pulsar |")
                        self.set_status("❌ No se detectó CHANNEL CHANGE tras pulsar |.", "#F8312F")
                        if self.detect_active_channel_in_grid() is not None:
                            pydirectinput.press("esc")
                            time.sleep(0.10)
                        return False

                    last_seen_ch = cur_ch

                    # Paso 2: si ya está en el canal correcto, cerrar limpiamente y castear
                    if cur_ch == t_ch:
                        self._close_channel_dialog_clean()
                        verified_ok = True
                        skipped_cc = True
                        break

                    # Paso 3: entrada rápida por doble clic directo sobre la celda del canal (OpenCV + respaldo seguro)
                    t_sw0 = time.monotonic()
                    entered_ok, rem_ch = self._enter_channel_by_double_click(cur_ch, t_ch, cc_attempt=cc_attempt)
                    if self.stop_requested:
                        return False
                    if not entered_ok:
                        self.log_event(
                            f"🛡️ Pre-CC: seleccionado Ch {rem_ch}, objetivo Ch {t_ch:02d} (intento {cc_attempt}/3) -> reintentando..."
                        )
                        if rem_ch is not None and getattr(self, "_combat_jump_cc_cache", False) and not self.stop_requested:
                            pydirectinput.press("alt")
                            time.sleep(0.26)
                            if getattr(self, "_metrics", None) is not None:
                                self._metrics.record_incident("combat_jump")
                        pre_opened_ch = rem_ch
                        continue

                    ok_load, saw_dark = self.wait_for_channel_transition(max_wait=3.6, post_bright_wait=0.11)
                    cc_switch_sec = round(time.monotonic() - t_sw0, 2)
                    saw_dark_flag = bool(saw_dark)
                    if not ok_load or self.stop_requested:
                        if not self.stop_requested:
                            self._last_channel_error = f"Tiempo de espera agotado en la transición a CH. {t_ch:02d}."
                        return False
                    if _revived_or_in_town() or self.revive_if_dead():
                        return "DEAD"

                    # Paso 5: verificación post-CC antes de castear
                    need_post_verify = bool(strict_verify)
                    if not need_post_verify and not saw_dark:
                        # Si NO se vio transición oscura (fade negro), verificar SIEMPRE el canal real en pantalla:
                        # en MapleStory un CC rechazado (combate/hit) cierra CHANNEL CHANGE sin cambiar de canal.
                        # Costo en casteos normales (saw_dark=True): 0 ms.
                        need_post_verify = True
                    if need_post_verify:
                        actual_ch, dlg_open = self.verify_current_channel_on_screen(t_ch, force_reopen=True)
                        if _revived_or_in_town() or self.revive_if_dead():
                            return "DEAD"
                        if actual_ch == t_ch:
                            verified_ok = True
                            break
                        diag_r = self.diagnose_and_recover_screen(
                            context="channel_retry", target_label=self.current_map_label or "",
                            save_on_unknown=(cc_attempt == 3),
                        )
                        if diag_r == "DEAD" or diag_r == "RELOGGED" or _revived_or_in_town():
                            return "DEAD"
                        last_seen_ch = actual_ch
                        self.log_event(
                            f"🛡️ Verificador CH: esperaba Ch {t_ch:02d}, sigue en Ch {actual_ch} (intento {cc_attempt}/3) -> reintentando sin castear..."
                        )
                        self.set_status(
                            f"🛡️ Aún en Ch {actual_ch or '?'} (esperaba Ch {t_ch:02d}) -> reintentando ({cc_attempt}/3)...",
                            "#FFB74D",
                        )
                        if actual_ch is not None and getattr(self, "_combat_jump_cc_cache", False) and cc_attempt < 3 and not self.stop_requested:
                            if dlg_open or self.detect_active_channel_in_grid() is not None:
                                self._close_channel_dialog_clean()
                            pre_opened_ch = None
                            pydirectinput.press("alt")
                            time.sleep(0.26)
                            if getattr(self, "_metrics", None) is not None:
                                self._metrics.record_incident("combat_jump")
                        else:
                            pre_opened_ch = actual_ch if (dlg_open and diag_r not in ("RECOVERED_MAP", "CLEARED_POPUP")) else None
                        time.sleep(0.35)
                        continue
                    else:
                        verified_ok = True
                        break

        if self.stop_requested:
            return False

        if not verified_ok:
            self._close_channel_dialog_clean()
            if last_seen_ch is not None:
                self.current_channel = last_seen_ch
                self.update_memory_badge()
            self._last_channel_error = f"No se pudo verificar CH. {t_ch:02d} tras 3 intentos (quedó en CH. {last_seen_ch or '?'})."
            self._force_next_channel_verify = True
            if getattr(self, "_metrics", None) is not None:
                self._metrics.record_channel(self.current_map_key, self.current_map_label, False, time.time() - ch_t0, channel=t_ch, emit_telemetry=False)
            self.log_event(
                f"❌ No se pudo verificar Ch {t_ch:02d} tras 3 intentos (quedó en Ch {last_seen_ch}) -> canal omitido sin castear."
            )
            self.set_status(f"❌ No verificado Ch {t_ch:02d} (en Ch {last_seen_ch or '?'}).", "#F8312F")
            return False

        if _revived_or_in_town() or self.revive_if_dead():
            self.log_event(f"🛡️ Revive/ciudad detectado antes de castear '{self.current_map_label}' -> volviendo al mapa...")
            return "DEAD"

        # Guardia final de minimapa: nunca castear Frenzy Totem en ciudad si revivió en silencio
        cur_mm_txt = ""
        town_name_cfg = str(self.cfg.get("town_name") or "").strip()
        if (self._map_brain.count() > 0 or town_name_cfg) and CV_VISION and vision_cv is not None:
            cur_feat, cur_mm_txt = self._capture_minimap_state()
            ident = self._map_brain.identify(cur_feat, min_score=0.72) if (cur_feat is not None and self._map_brain.count() > 0) else None
            ocr_is_town = False
            if town_name_cfg and cur_mm_txt:
                t_norm = re.sub(r"[^a-z0-9]", "", town_name_cfg.lower())
                m_norm = re.sub(r"[^a-z0-9]", "", cur_mm_txt.lower())
                if len(t_norm) >= 4 and t_norm in m_norm:
                    ocr_is_town = True
            if (ident is not None and ident["key"] == "town") or ocr_is_town:
                self.log_event(f"🛡️ Detectada ciudad en minimapa antes de castear '{self.current_map_label}' -> volviendo al mapa...")
                self.current_map_key = "town"
                self.current_map_label = "Ciudad (Town)"
                self.update_memory_badge()
                return "DEAD"

        # Guardia pre-casteo: cerrar Menú Escape o diálogo NPC si apareció y confirmar canal antes de pulsar Espacio
        self.dismiss_npc_dialog_if_open(context="pre_cast")
        if self.dismiss_escape_menu_if_open(context="pre_cast") and not self.stop_requested:
            self.log_event(f"🛡️ Menú Escape cerrado antes de castear Ch {t_ch:02d} -> verificando canal y continuando casteo...")
            actual_ch, _dlg = self.verify_current_channel_on_screen(t_ch)
            if _revived_or_in_town() or self.revive_if_dead():
                return "DEAD"
            if actual_ch is not None and actual_ch != t_ch:
                self.log_event(
                    f"🛡️ Tras cerrar Menú Escape estabas en Ch {actual_ch:02d} (esperaba Ch {t_ch:02d}) -> reintentando sin castear."
                )
                return False

        # Castear con tecla Frenzy únicamente tras verificar el canal correcto (mouse ya desbloqueado)
        frenzy_k = self._get_keybind("_frenzy_key_cache", "space")
        frenzy_lbl = "Espacio" if frenzy_k == "space" else frenzy_k.upper()
        settle_wait = 0.35 if skipped_cc else 0.22
        self.set_status(f"✅ Verificado Ch {t_ch:02d} ➔ Casteando ({frenzy_lbl})...", "#00D26A")
        time.sleep(settle_wait)

        pre_cast_img0 = None
        pre_cast_img1 = None
        ambient_diff = 0.0
        amb_center = 0.0
        sacred_warn = False
        has_center_cv = bool(CV_VISION and vision_cv is not None and hasattr(vision_cv, "compute_center_cast_signal_cv"))
        if do_frenzy_confirm and CV_VISION and vision_cv is not None:
            try:
                pre_cast_img0, _, _ = self._grab_full_screen_for_cv()
                time.sleep(0.14)
                pre_cast_img1, _, _ = self._grab_full_screen_for_cv()
                ambient_diff = float(vision_cv.compute_gameplay_activity_diff_cv(pre_cast_img0, pre_cast_img1))
                if has_center_cv:
                    amb_sig = vision_cv.compute_center_cast_signal_cv(pre_cast_img0, pre_cast_img1)
                    amb_center = float(amb_sig.get("center_diff", 0.0))
                sacred_warn = bool(
                    hasattr(vision_cv, "detect_sacred_power_warning_cv")
                    and vision_cv.detect_sacred_power_warning_cv(pre_cast_img1)
                )
            except Exception:
                pre_cast_img0 = None
                pre_cast_img1 = None

        pydirectinput.keyDown(frenzy_k)
        time.sleep(0.09)
        pydirectinput.keyUp(frenzy_k)
        time.sleep(0.36 if has_center_cv else 0.45)

        if self.stop_requested:
            return False
        if _revived_or_in_town() or self.revive_if_dead():
            return "DEAD"

        recast_done = False
        post_cast_img = None
        cast_diff = None
        need_second_cast = True
        center_confirmed = False
        if do_frenzy_confirm and pre_cast_img1 is not None and CV_VISION and vision_cv is not None:
            try:
                post_cast_img, _, _ = self._grab_full_screen_for_cv()
                cast_diff = float(vision_cv.compute_gameplay_activity_diff_cv(pre_cast_img1, post_cast_img))
                no_activity = (cast_diff < 1.2)
                ambiguous_noisy = (ambient_diff >= 1.0 and cast_diff <= max(1.2, ambient_diff * 1.28))
                esc_closed = self.dismiss_escape_menu_if_open(context="frenzy_confirm")
                npc_closed = self.dismiss_npc_dialog_if_open(context="frenzy_confirm")
                if has_center_cv:
                    sig = vision_cv.compute_center_cast_signal_cv(pre_cast_img1, post_cast_img)
                    center_confirmed = (
                        (sig["center_diff"] >= max(2.6, amb_center * 1.65) and sig["center_diff"] >= sig["outer_diff"] * 0.85)
                        or (sig["aura_gain"] >= 0.015 and sig["center_diff"] >= 1.8)
                    )
                if esc_closed or npc_closed:
                    recast_done = True
                    self.log_event(f"🔁 Diálogo/Menú cerrado tras {frenzy_lbl} en Ch {t_ch:02d} -> recasteando Frenzy...")
                elif no_activity:
                    recast_done = True
                    self._click_game_focus_safe(relock=False)
                    time.sleep(0.10)
                    self.log_event(f"🔁 Sin animación tras {frenzy_lbl} en Ch {t_ch:02d} (diff={cast_diff:.2f}) -> recasteando Frenzy...")
                elif ambiguous_noisy:
                    recast_done = True
                    self._click_game_focus_safe(relock=False)
                    time.sleep(0.10)
                    self.log_event(
                        f"🔁 Actividad ambiental alta en Ch {t_ch:02d} (amb={ambient_diff:.2f}, cast={cast_diff:.2f}) -> recasteando Frenzy..."
                    )
                elif sacred_warn:
                    recast_done = True
                    self.log_event(f"🔁 Mapa Sacred Power en Ch {t_ch:02d} -> recasteo preventivo de Frenzy...")
                elif has_center_cv and center_confirmed:
                    need_second_cast = False
                elif has_center_cv:
                    # Respaldo localizado: foco seguro + pausa corta para salir de caída/stun antes del 2.º pulso
                    recast_done = True
                    self._click_game_focus_safe(relock=False)
                    time.sleep(0.25)
            except Exception:
                need_second_cast = True
        else:
            self.dismiss_escape_menu_if_open(context="frenzy_confirm")
            self.dismiss_npc_dialog_if_open(context="frenzy_confirm")

        if self.stop_requested:
            return False

        recast_diff = None
        if need_second_cast:
            # 2.º casteo de respaldo (o siempre cuando no hay confirmación localizada activa)
            time.sleep(0.35 if (has_center_cv and recast_done) else 0.40)
            pydirectinput.keyDown(frenzy_k)
            time.sleep(0.09)
            pydirectinput.keyUp(frenzy_k)
            time.sleep(0.42)

        stream_frozen = bool(do_frenzy_confirm and pre_cast_img0 is not None and pre_cast_img1 is not None and ambient_diff <= 0.01)
        if stream_frozen:
            self._force_next_channel_verify = True
        if need_second_cast and do_frenzy_confirm and post_cast_img is not None and cast_diff is not None and not self.stop_requested and CV_VISION and vision_cv is not None:
            try:
                post_recast_img, _, _ = self._grab_full_screen_for_cv()
                recast_diff = float(vision_cv.compute_gameplay_activity_diff_cv(post_cast_img, post_recast_img))
                if cast_diff < 0.8 and recast_diff < 0.8:
                    if getattr(self, "_metrics", None) is not None:
                        _ch_meta = {
                            "skipped_cc": bool(skipped_cc),
                            "recast_done": True,
                            "sacred_warn": bool(sacred_warn),
                            "ambient_diff": round(float(ambient_diff), 2),
                            "cast_diff": round(float(cast_diff), 2),
                            "recast_diff": round(float(recast_diff), 2),
                            "cc_open_ms": cc_open_ms,
                            "cc_switch_sec": cc_switch_sec,
                            "cc_attempts": cc_attempts_used,
                            "saw_dark": saw_dark_flag,
                            "stream_frozen": stream_frozen,
                            "tp_sec": getattr(self, "_last_map_tp_sec", None),
                            "mm_txt": str(cur_mm_txt or "")[:48],
                        }
                        self._metrics.record_frenzy(recast=True)
                        self._metrics.record_channel(
                            self.current_map_key, self.current_map_label, False, time.time() - ch_t0, channel=t_ch, meta=_ch_meta, emit_telemetry=False
                        )
                    self._last_channel_error = (
                        f"Frenzy sin respuesta visual tras doble casteo en '{self.current_map_label}' (CH. {t_ch:02d})."
                    )
                    self.log_event(
                        f"⚠️ Frenzy sin respuesta visual tras doble casteo en '{self.current_map_label}' (Ch {t_ch:02d}) -> marcando canal con error para reintento."
                    )
                    return False
            except Exception:
                pass
        if getattr(self, "_metrics", None) is not None:
            self._metrics.record_frenzy(recast=recast_done)

        # Guardia post-casteo: si Menú Escape apareció y absorbió Frenzy, cerrarlo y recastear
        if not self.stop_requested and self.dismiss_escape_menu_if_open(context="post_cast"):
            self.log_event(f"🛡️ Menú Escape interfirió al castear '{self.current_map_label}' (Ch {t_ch:02d}) -> recasteando ahora...")
            if _revived_or_in_town() or self.revive_if_dead():
                return "DEAD"
            self.set_status(f"🔁 Recasteando Ch {t_ch:02d} tras cerrar Menú Escape...", "#FFD54F")
            time.sleep(0.10)
            pydirectinput.keyDown(frenzy_k)
            time.sleep(0.08)
            pydirectinput.keyUp(frenzy_k)
            time.sleep(0.28)

        # Comprobar si murió justo antes o durante el casteo para recastear este mismo mapa/canal
        if _revived_or_in_town() or self.revive_if_dead():
            return "DEAD"

        self.current_channel = t_ch
        self.update_memory_badge()
        self._collect_onnx_sample_async("frenzy_cast", img=post_cast_img, map_key=self.current_map_key)
        if getattr(self, "_metrics", None) is not None:
            _ch_meta = {
                "skipped_cc": bool(skipped_cc),
                "recast_done": bool(recast_done),
                "sacred_warn": bool(sacred_warn),
                "ambient_diff": round(float(ambient_diff), 2),
                "cast_diff": round(float(cast_diff), 2) if cast_diff is not None else None,
                "recast_diff": round(float(recast_diff), 2) if recast_diff is not None else None,
                "cc_open_ms": cc_open_ms,
                "cc_switch_sec": cc_switch_sec,
                "cc_attempts": cc_attempts_used,
                "saw_dark": saw_dark_flag,
                "stream_frozen": stream_frozen,
                "tp_sec": getattr(self, "_last_map_tp_sec", None),
                "mm_txt": str(cur_mm_txt or "")[:48],
            }
            self._metrics.record_channel(self.current_map_key, self.current_map_label, True, time.time() - ch_t0, channel=t_ch, meta=_ch_meta)
        return True

    def return_to_town_key1(self):
        """Regresa a la ciudad al finalizar el recorrido pulsando la tecla 1 y Enter (hasta 3 intentos, 0 ms extra si sale bien a la 1ra)."""
        town_k = self._get_keybind("_town_key_cache", "1")
        town_name = str(self.cfg.get("town_name") or "").strip()
        before_feat = None
        for town_attempt in (1, 2, 3):
            if self.stop_requested:
                return False
            if self.revive_if_dead():
                self.log_event("🏠 Ya revivió en ciudad.")
                return True
            if self._is_world_map_search_open():
                pydirectinput.press("esc")
                time.sleep(0.20)
            self.dismiss_escape_menu_if_open(context="return_town")
            self.dismiss_npc_dialog_if_open(context="return_town")
            if town_attempt == 1:
                before_feat = self._capture_minimap_features()
            self._click_game_focus_safe(relock=False)
            time.sleep(0.15)
            suffix = f" ({town_attempt}/3)" if town_attempt > 1 else ""
            self.set_status(f"🏠 Yendo a la ciudad (Tecla {town_k.upper()} ➔ Enter){suffix}...", "#81C784")
            pydirectinput.press(town_k)
            time.sleep(0.45)
            pydirectinput.press("enter")
            time.sleep(0.25)
            loaded, saw_dark = self.wait_for_screen_load(min_wait=1.0, max_wait=3.5, post_bright_wait=0.20, return_saw_dark=True)
            after_feat, town_txt = self._capture_minimap_state()
            arrived = bool(saw_dark)
            if not arrived and town_name and town_txt:
                try:
                    from map_memory import is_name_match
                    if any(is_name_match(ln, town_name, min_score=0.84) for ln in re.split(r"[\r\n]+", town_txt) if ln.strip()):
                        arrived = True
                except Exception:
                    pass
            if not arrived and before_feat is not None and after_feat is not None and CV_VISION and vision_cv is not None:
                if vision_cv.compare_minimap_features_cv(before_feat, after_feat) < 0.85:
                    arrived = True
            if not arrived and after_feat is not None and self._map_brain.count() > 0:
                ident = self._map_brain.identify(after_feat, min_score=0.75)
                if ident is not None and ident["key"] == "town":
                    arrived = True
            if loaded and arrived:
                self.current_map_key = "town"
                self.current_map_label = town_name or "Ciudad (Town)"
                if after_feat is not None:
                    self._map_brain.learn("town", "Ciudad (Town)", after_feat)
                self._collect_onnx_sample_async("minimap", map_key="town")
                self.update_memory_badge()
                self.log_event(
                    f"🏠 Regreso a ciudad ejecutado (Tecla {town_k.upper()} -> Enter"
                    + (f", intento {town_attempt}/3)." if town_attempt > 1 else ").")
                )
                if not self.stop_requested and not saw_dark:
                    self._dismiss_chat_input_if_stuck(context="return_town_instant")
                return True
            if town_attempt < 3 and not self.stop_requested:
                self.log_event(
                    f"⚠️ Intento {town_attempt}/3 de regreso a ciudad (Tecla {town_k.upper()}) sin transición -> limpiando chat/menú y reintentando..."
                )
                self._dismiss_chat_input_if_stuck(context="return_town_retry")
                time.sleep(0.60)
        self.log_event("⚠️ No se confirmó llegada a ciudad (Tecla 1) -> no se sobrescribe memoria de ciudad.")
        if not self.stop_requested:
            self._dismiss_chat_input_if_stuck(context="return_town_fail")
        return False

    def _click_town_empty_space_safe(self, relock=False, avoid_boxes=None):
        """Busca visualmente un espacio vacío en ciudad (lejos de NPCs, portales, baúl y HUD) y hace clic ahí."""
        if CV_VISION and vision_cv is not None and hasattr(vision_cv, "find_empty_game_click_spot_cv"):
            try:
                full_img, fx0, fy0 = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(fx0, fy0)
                bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                vp_rel = None
                vp_cached = getattr(self, "_cv_game_viewport", None)
                if isinstance(vp_cached, dict) and vp_cached.get("width", 0) >= 300 and vp_cached.get("height", 0) >= 200:
                    vp_rel = (
                        int(vp_cached["left"] - fx0),
                        int(vp_cached["top"] - fy0),
                        int(vp_cached["width"]),
                        int(vp_cached["height"]),
                    )
                rel_avoid = []
                for ab in (avoid_boxes or ()):
                    if ab and len(ab) == 4:
                        rel_avoid.append((int(ab[0] - fx0), int(ab[1] - fy0), int(ab[2]), int(ab[3])))
                pt = vision_cv.find_empty_game_click_spot_cv(bgr, viewport_rect=vp_rel, avoid_boxes=rel_avoid or None)
                if pt is not None:
                    sx, sy = int(fx0 + pt[0]), int(fy0 + pt[1])
                    if relock:
                        self._click_and_relock(sx, sy)
                    else:
                        pyautogui.moveTo(sx, sy, duration=0.04)
                        pyautogui.click(sx, sy)
                    return (sx, sy)
            except Exception:
                pass
        return self._click_game_focus_safe(relock=relock)

    def _locate_geardock_icon_live(self):
        """Localiza el icono de Geardock en toda la ventana del juego (posición variable por cuenta)."""
        if not CV_VISION or vision_cv is None or not hasattr(vision_cv, "detect_geardock_icon_cv"):
            return None
        try:
            full_img, fx0, fy0 = self._grab_full_screen_for_cv()
            excl = self._get_own_window_rects(fx0, fy0)
            bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
            info = None
            vp = vision_cv.detect_game_viewport_cv(bgr)
            if vp is not None and vp.get("rect"):
                gx, gy, gw, gh = [int(v) for v in vp["rect"]]
                info = vision_cv.detect_geardock_icon_cv(
                    bgr,
                    region=(max(0, gx - 10), max(0, gy - 10), gx + gw + 10, gy + gh + 10),
                )
            if info is None:
                info = vision_cv.detect_geardock_icon_cv(bgr, region=None)
            if info is not None and info.get("box") and info.get("center"):
                bx, by, bw, bh = [int(v) for v in info["box"]]
                cx, cy = [int(v) for v in info["center"]]
                return {
                    "box": (fx0 + bx, fy0 + by, bw, bh),
                    "center": (fx0 + cx, fy0 + cy),
                    "score": info.get("score", 0.0),
                    "scale": info.get("scale", 1.0),
                }
        except Exception:
            pass
        return None

    def _is_already_in_geardock_live(self):
        """Comprueba por OCR del minimapa si el personaje ya se encuentra en Geardock (Slumbering Kronos)."""
        try:
            _, mm_txt = self._capture_minimap_state()
            txt = str(mm_txt or "").strip()
            if not txt:
                return False
            low = txt.lower()
            if "geardock" in low or "slumbering kronos" in low:
                return True
            from map_memory import is_name_match
            for ln in re.split(r"[\r\n]+", txt):
                s = ln.strip()
                if s and (is_name_match(s, "Geardock", min_score=0.80) or is_name_match(s, "Slumbering Kronos", min_score=0.80)):
                    return True
        except Exception:
            pass
        return False

    def go_to_geardock_rest_town(self, wait_sec=5.0):
        """Tras llegar a la ciudad con tecla 1, espera 5s, busca el icono de Geardock (o pulsa 'U' si no se ve) y hace clic en su centro."""
        if not getattr(self, "_rest_in_geardock_cache", True) or self.stop_requested:
            return False

        if self._is_already_in_geardock_live():
            self.current_map_key = "town"
            self.current_map_label = "Geardock"
            self.log_event("🏙️ Ya está en Geardock (Slumbering Kronos).")
            return True

        wait_total = max(0.0, float(wait_sec or 0.0))
        if wait_total > 0.0:
            self.set_status("⏳ Esperando 5s en ciudad antes de ir a Geardock...", "#94A3B8")
            rem = wait_total
            while rem > 0.0:
                if self.stop_requested:
                    return False
                step = min(0.25, rem)
                time.sleep(step)
                rem -= step

        if self.stop_requested:
            return False

        # Pasada 1: buscar icono en pantalla SIN pulsar 'U'
        pressed_u = False
        info = self._locate_geardock_icon_live()
        if info is None and not self.stop_requested:
            time.sleep(0.25)
            info = self._locate_geardock_icon_live()

        # Pasada 2: SOLO si no se vio en pantalla, pulsar 'U' y volver a buscar
        if info is None and not self.stop_requested:
            pressed_u = True
            guide_k = self._get_keybind("_maple_guide_key_cache", "u")
            self.log_event(f"🧭 Icono de Geardock no visible -> pulsando '{guide_k.upper()}' para mostrarlo...")
            self._click_town_empty_space_safe(relock=False)
            time.sleep(0.12)
            pydirectinput.press(guide_k)
            time.sleep(0.75)
            for attempt in range(2):
                if self.stop_requested:
                    break
                info = self._locate_geardock_icon_live()
                if info is not None:
                    break
                if attempt == 0:
                    time.sleep(0.35)

        if self.stop_requested:
            return False

        if info is None:
            if pressed_u and not self.stop_requested:
                pydirectinput.press("esc")
                time.sleep(0.20)
                self.dismiss_escape_menu_if_open(context="geardock_not_found")
            self.log_event("🏠 No se localizó el icono de Geardock -> esperando en la ciudad de tecla 1.")
            return False

        before_feat = self._capture_minimap_features()
        cx, cy = int(info["center"][0]), int(info["center"][1])
        self.set_status("🏙️ Viajando a Geardock (ciudad de descanso)...", "#38BDF8")
        pyautogui.moveTo(cx, cy, duration=0.05)
        pyautogui.click(cx, cy)

        loaded, saw_dark = self.wait_for_screen_load(min_wait=0.8, max_wait=3.5, post_bright_wait=0.25, return_saw_dark=True)
        after_feat, after_txt = self._capture_minimap_state()
        arrived = bool(saw_dark)
        if not arrived and after_txt:
            low_after = str(after_txt).lower()
            if "geardock" in low_after or "slumbering kronos" in low_after:
                arrived = True
            else:
                try:
                    from map_memory import is_name_match
                    if any(
                        is_name_match(ln.strip(), "Geardock", min_score=0.80)
                        or is_name_match(ln.strip(), "Slumbering Kronos", min_score=0.80)
                        for ln in re.split(r"[\r\n]+", str(after_txt)) if ln.strip()
                    ):
                        arrived = True
                except Exception:
                    pass
        if not arrived and before_feat is not None and after_feat is not None and CV_VISION and vision_cv is not None:
            if vision_cv.compare_minimap_features_cv(before_feat, after_feat) < 0.85:
                arrived = True

        if loaded and arrived:
            self.current_map_key = "town"
            self.current_map_label = "Geardock"
            if after_feat is not None:
                self._map_brain.learn("town", "Geardock", after_feat)
            self.update_memory_badge()
            self.log_event("🏙️ Llegada a Geardock (Slumbering Kronos) confirmada -> esperando próxima ronda.")
            return True

        if pressed_u and not self.stop_requested:
            pydirectinput.press("esc")
            time.sleep(0.20)
            self.dismiss_escape_menu_if_open(context="geardock_click_fail")
        self.log_event("⚠️ Se hizo clic en Geardock pero no se confirmó cambio de mapa -> esperando en ciudad actual.")
        return False

    # ------------------------------------------------------------------
    # Recarga Automática de Familiares (solo temporizador horario persistente)
    # ------------------------------------------------------------------
    def _get_familiar_interval_seconds(self):
        try:
            mins = float(getattr(self, "_familiar_interval_min_cache", 60.0))
            return max(60.0, mins * 60.0)
        except Exception:
            return 3600.0

    def _get_familiar_remaining_seconds(self, now=None):
        last_ts = float(getattr(self, "_last_familiar_recharge_ts", 0.0) or 0.0)
        if last_ts <= 0.0:
            return 0.0
        now_t = time.time() if now is None else float(now)
        return max(0.0, self._get_familiar_interval_seconds() - (now_t - last_ts))

    def _persist_familiar_recharge_ts(self, ts=None):
        ts_val = time.time() if ts is None else float(ts)
        self._last_familiar_recharge_ts = ts_val
        self._familiar_defer_until = 0.0
        if not isinstance(getattr(self, "cfg", None), dict):
            self.cfg = {}
        self.cfg["last_familiar_recharge_ts"] = ts_val
        try:
            self.save_config()
        except Exception:
            pass

    def _init_familiar_timer_from_config(self, now=None):
        """Restaura el temporizador de Familiares si la app se cerró/reinició recientemente; si no, inicia desde ahora."""
        now_t = time.time() if now is None else float(now)
        interval = self._get_familiar_interval_seconds()
        cfg = getattr(self, "cfg", None) or {}
        try:
            saved_ts = float(cfg.get("last_familiar_recharge_ts") or 0.0)
        except Exception:
            saved_ts = 0.0

        if 0.0 < saved_ts <= now_t + 60.0:
            elapsed = now_t - saved_ts
            if elapsed < interval:
                self._last_familiar_recharge_ts = saved_ts
                self._familiar_defer_until = 0.0
                rem_min = max(1, int(round((interval - elapsed) / 60.0)))
                next_hhmm = time.strftime("%H:%M", time.localtime(saved_ts + interval))
                self.log_event(f"🐾 Temporizador Familiares restaurado: próxima recarga en {rem_min}m ({next_hhmm}).")
                return
            if elapsed < interval * 2.0:
                self._last_familiar_recharge_ts = saved_ts
                self._familiar_defer_until = 0.0
                self.log_event("🐾 Temporizador Familiares restaurado: recarga pendiente por iniciar en cuanto sea posible.")
                return

        self._persist_familiar_recharge_ts(now_t)
        next_min = max(1, int(round(interval / 60.0)))
        next_hhmm = time.strftime("%H:%M", time.localtime(now_t + interval))
        self.log_event(f"🐾 Temporizador Familiares iniciado desde ahora: próxima recarga en {next_min}m ({next_hhmm}).")

    def _is_familiar_recharge_due(self):
        if not getattr(self, "_auto_familiar_cache", False):
            return False
        now_t = time.time()
        if now_t < float(getattr(self, "_familiar_defer_until", 0.0) or 0.0):
            return False
        last_ts = float(getattr(self, "_last_familiar_recharge_ts", 0.0) or 0.0)
        if last_ts <= 0.0:
            self._persist_familiar_recharge_ts(now_t)
            return False
        return (now_t - last_ts) >= self._get_familiar_interval_seconds()

    def _locate_familiar_icon_live(self):
        if not CV_VISION or vision_cv is None:
            return None
        try:
            full_img, fx0, fy0 = self._grab_full_screen_for_cv()
            excl = self._get_own_window_rects(fx0, fy0)
            bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
            # 1. Priorizar detección por barra de título (ancho real completo del juego)
            info = vision_cv.detect_familiar_icon_cv(bgr, region=None)
            # 2. Respaldo: viewport detectado
            if info is None:
                vp = vision_cv.detect_game_viewport_cv(bgr)
                if vp is not None and vp.get("rect"):
                    gx, gy, gw, gh = [int(v) for v in vp["rect"]]
                    info = vision_cv.detect_familiar_icon_cv(bgr, region=(gx, gy, gx + gw, gy + gh))
            # 3. Respaldo amplio: toda la franja superior derecha de la pantalla enmascarada
            if info is None:
                ih, iw = bgr.shape[:2]
                info = vision_cv.detect_familiar_icon_cv(bgr, region=(0, 0, iw, max(180, int(ih * 0.35))))
            if info and info.get("box"):
                bx, by, bw, bh = info["box"]
                info["box"] = (int(fx0 + bx), int(fy0 + by), int(bw), int(bh))
            return info
        except Exception:
            return None

    def _ocr_pil_text(self, pil_img, scale=2.5, enhance=False):
        """Ejecuta WinOCR sobre un recorte PIL (idioma cacheado para máxima velocidad)."""
        try:
            import winocr
            lang = getattr(self, "_ocr_lang_cache", None)
            if not lang:
                from winrt.windows.media.ocr import OcrEngine
                langs = OcrEngine.available_recognizer_languages
                if not langs:
                    return ""
                lang = langs[0].language_tag
                self._ocr_lang_cache = lang
            img = pil_img
            if enhance:
                try:
                    from PIL import ImageOps
                    img = ImageOps.autocontrast(pil_img.convert("L"), cutoff=1).convert("RGB")
                except Exception:
                    img = pil_img
            w, h = img.size
            up = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
            ocr_res = asyncio.run(winocr.to_coroutine(winocr.recognize_pil(up, lang)))
            return "\n".join(line.text for line in ocr_res.lines if getattr(line, "text", "").strip())
        except Exception:
            return ""

    def _read_familiar_gauge_via_tooltip(self, fam_box):
        """Posiciona el cursor sobre el ícono de Familiar y lee el tooltip completo (0..2000) sin recortarlo."""
        tip_img = None
        raw_txt = ""
        try:
            bx, by, bw, bh = [int(v) for v in fam_box]
            cx, cy = bx + bw // 2, by + bh // 2
            sw, sh = pyautogui.size()
            game_right = int(sw)
            if self._cv_game_viewport is not None:
                game_right = min(int(sw), int(self._cv_game_viewport["left"] + self._cv_game_viewport["width"]))
            pyautogui.moveTo(cx, cy, duration=0.06)
            time.sleep(0.45)
            # Captura ancha centrada bajo el ícono para NO cortar la mitad derecha del tooltip
            left = max(0, cx - 230)
            right = min(int(sw), max(cx + 210, min(int(sw), game_right + 20)))
            width = max(40, min(460, right - left))
            top = max(0, cy + 2)
            height = max(40, min(240, int(sh) - top))
            with mss.MSS() as sct:
                shot = sct.grab({"left": int(left), "top": int(top), "width": int(width), "height": int(height)})
                tip_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            self._park_mouse_away_from_channels()

            # Enmascarar nuestra propia ventana si llegara a solapar el recorte
            if CV_VISION and vision_cv is not None:
                excl = self._get_own_window_rects(int(left), int(top))
                if excl:
                    bgr_m = vision_cv._mask_excluded_rects(vision_cv.to_bgr(tip_img), excl)
                    tip_img = Image.fromarray(bgr_m[:, :, ::-1])

            # Pasada 1: RGB original escalado
            raw_txt = self._ocr_pil_text(tip_img, scale=2.8, enhance=False)
            val = parse_familiar_gauge_from_text(raw_txt)
            if val is not None:
                return (val, raw_txt, tip_img)

            # Pasada 2: texto claro invertido -> negro sobre blanco con margen
            try:
                from PIL import ImageOps
                g = tip_img.convert("L")
                inv = ImageOps.autocontrast(ImageOps.invert(g), cutoff=1)
                up = inv.resize((max(1, inv.width * 3), max(1, inv.height * 3)), Image.Resampling.BICUBIC)
                pre = ImageOps.expand(up, border=20, fill=255).convert("RGB")
                raw_txt2 = self._ocr_pil_text(pre, scale=1.0, enhance=False)
                val2 = parse_familiar_gauge_from_text(raw_txt2)
                if val2 is not None:
                    return (val2, raw_txt2, tip_img)
                if raw_txt2 and len(raw_txt2) > len(raw_txt):
                    raw_txt = raw_txt2
            except Exception:
                pass

            # Pasada 3: máscara de luminancia alta (preserva texto blanco, amarillo, dorado y cian)
            if CV_VISION and vision_cv is not None:
                import numpy as _np
                arr = _np.asarray(tip_img.convert("RGB"))
                mx = arr.max(axis=2)
                bright_mask = (mx > 135).astype(_np.uint8) * 255
                inv_pil = Image.fromarray(255 - bright_mask).convert("RGB")
                raw_txt3 = self._ocr_pil_text(inv_pil, scale=2.8, enhance=False)
                val3 = parse_familiar_gauge_from_text(raw_txt3)
                if val3 is not None:
                    return (val3, raw_txt3, tip_img)
                if raw_txt3 and len(raw_txt3) > len(raw_txt):
                    raw_txt = raw_txt3
            return (None, raw_txt, tip_img)
        except Exception:
            try:
                self._park_mouse_away_from_channels()
            except Exception:
                pass
            return (None, raw_txt, tip_img)

    def recharge_familiars_f7(self, reason="auto"):
        """Recarga Familiares por temporizador horario (siempre pulsa F7, sin regla de umbral ni lectura de tooltip).
        Conserva la protección anti-apagado de F8: solo pulsa F8 si el ícono NO está activo tras doble verificación."""
        if self.stop_requested:
            return False

        interval_sec = self._get_familiar_interval_seconds()
        next_min = max(1, int(round(interval_sec / 60.0)))

        self.dismiss_escape_menu_if_open(context="familiar_f7")
        if self._is_world_map_search_open():
            pydirectinput.press("esc")
            time.sleep(0.20)
        if self.detect_active_channel_in_grid() is not None:
            self._close_channel_dialog_clean()
        if self.revive_if_dead():
            self.log_event("💀 Revivió antes de recargar Familiares (F7).")

        # Verificar visibilidad del juego antes de pulsar nada
        game_visible = True
        if CV_VISION and vision_cv is not None:
            try:
                full_img, fx0, fy0 = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(fx0, fy0)
                bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                game_visible = (
                    vision_cv.detect_game_viewport_cv(bgr) is not None
                    or vision_cv.detect_maple_titlebar_cv(bgr) is not None
                )
            except Exception:
                game_visible = True
        if not game_visible:
            msg = "🐾 Juego no visible en pantalla -> recarga Familiares diferida 5m."
            self.log_event(msg)
            self.set_status(msg, "#FBBF24")
            if reason == "auto":
                self._familiar_defer_until = time.time() + 300.0
            return False

        fx, fy = self._click_game_focus_safe(relock=False)
        time.sleep(0.16)

        fam_k = self._get_keybind("_familiar_key_cache", "f7")
        fam_lbl = fam_k.upper()
        summon_k = self._get_keybind("_familiar_summon_key_cache", "f8")
        summon_lbl = summon_k.upper()

        fam = self._locate_familiar_icon_live()
        # Doble verificación anti-apagado: si no se vio al primer intento, re-comprobar tras 0.22s antes de asumir apagado
        if fam is None and not self.stop_requested:
            time.sleep(0.22)
            fam = self._locate_familiar_icon_live()

        # Siempre pulsar F7 para recargar (sin leer tooltip ni comprobar umbral)
        self.set_status(f"🐾 Recargando Familiares ({fam_lbl})...", "#E879F9")
        pyautogui.click(fx, fy)
        time.sleep(0.08)
        pydirectinput.press(fam_k)
        time.sleep(0.55)
        if self.stop_requested:
            return False

        # Protección anti-apagado: solo pulsar F8 si NO estaba activo el ícono tras doble verificación
        summon_note = ""
        if fam is None:
            self.set_status(f"🐾 Activando Familiares ({summon_lbl})...", "#E879F9")
            pydirectinput.press(summon_k)
            time.sleep(0.90)
            fam_check = self._locate_familiar_icon_live()
            if fam_check is None and not self.stop_requested:
                # Si estaban en 0, recargar una segunda vez con F7 y activar con F8
                pydirectinput.press(fam_k)
                time.sleep(0.55)
                if self.stop_requested:
                    return False
                pydirectinput.press(summon_k)
                time.sleep(0.90)
                summon_note = f" + {fam_lbl}/{summon_lbl}"
            else:
                summon_note = f" + {summon_lbl}"

        now_done = time.time()
        self._persist_familiar_recharge_ts(now_done)
        if getattr(self, "_metrics", None) is not None:
            self._metrics.record_familiar(gauge_val=2000, recharged=True)

        next_hhmm = time.strftime("%H:%M", time.localtime(now_done + interval_sec))
        msg = f"🐾 Familiares recargados con {fam_lbl}{summon_note} · próxima en {next_min}m ({next_hhmm})"
        self.log_event(msg + (f" [{reason}]" if reason != "auto" else ""))
        self.set_status(msg, "#E879F9")
        return True

    def _locate_town_buff_f6_live(self):
        """Busca el buff de ciudad (F6) SOLO en la barra de buffs superior derecha (nunca en el teclado)."""
        if not CV_VISION or vision_cv is None:
            return None
        try:
            full_img, fx0, fy0 = self._grab_full_screen_for_cv()
            excl = self._get_own_window_rects(fx0, fy0)
            bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
            info = vision_cv.detect_town_buff_f6_cv(bgr, region=None)
            if info is None:
                vp = vision_cv.detect_game_viewport_cv(bgr)
                if vp is not None and vp.get("rect"):
                    gx, gy, gw, gh = [int(v) for v in vp["rect"]]
                    info = vision_cv.detect_town_buff_f6_cv(bgr, region=(gx, gy, gx + gw, gy + gh))
            if info and info.get("box"):
                bx, by, bw, bh = info["box"]
                info["box"] = (int(fx0 + bx), int(fy0 + by), int(bw), int(bh))
            return info
        except Exception:
            return None

    def check_and_activate_town_buff_f6(self):
        """Al llegar a ciudad tras castear, verifica si el buff F6 está activo arriba a la derecha; si no, pulsa F6."""
        if not getattr(self, "_auto_town_buff_f6_cache", True) or self.stop_requested:
            return False

        buff_k = self._get_keybind("_town_buff_f6_key_cache", "f6")
        buff_lbl = buff_k.upper()

        info = self._locate_town_buff_f6_live()
        if info is None and not self.stop_requested:
            time.sleep(0.22)
            info = self._locate_town_buff_f6_live()
        if info is not None:
            self.log_event(f"✨ Buff Ciudad ({buff_lbl}) ya activo arriba a la derecha -> sin pulsar {buff_lbl}.")
            return True

        # Confirmar visibilidad del juego antes de pulsar F6
        game_visible = True
        if CV_VISION and vision_cv is not None:
            try:
                full_img, fx0, fy0 = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(fx0, fy0)
                bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                game_visible = (
                    vision_cv.detect_game_viewport_cv(bgr) is not None
                    or vision_cv.detect_maple_titlebar_cv(bgr) is not None
                )
            except Exception:
                game_visible = True
        if not game_visible:
            self.log_event(f"✨ Juego no visible al comprobar Buff Ciudad ({buff_lbl}) -> omitido.")
            return False

        self.dismiss_escape_menu_if_open(context="town_buff_f6")
        self._click_town_empty_space_safe(relock=False)
        time.sleep(0.10)
        pydirectinput.press(buff_k)
        time.sleep(0.65)
        after = self._locate_town_buff_f6_live()
        if after is not None:
            self.log_event(f"✨ Buff Ciudad ({buff_lbl}) activado y confirmado arriba a la derecha.")
            self.set_status(f"✨ Buff Ciudad ({buff_lbl}) activado.", "#34D399")
            return True
        self.log_event(f"⚠️ Se pulsó {buff_lbl} en ciudad pero no apareció el buff arriba a la derecha.")
        return False

    def trigger_manual_familiar_recharge(self):
        if self.is_running:
            self.set_status("🐾 Recarga manual pausada mientras corre una ronda; se hará automáticamente.", "#FBBF24")
            return
        self.stop_requested = False
        threading.Thread(target=lambda: self.recharge_familiars_f7(reason="manual"), daemon=True).start()

    def _detect_local_maple_pid(self):
        """Devuelve el PID de la ventana local de MapleStory (excluyendo navegadores) o None si no existe."""
        if not sys.platform.startswith("win"):
            return None
        try:
            user32 = ctypes.windll.user32
            found_pid = []
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

            def _cb(hwnd, _lp):
                if not user32.IsWindowVisible(hwnd):
                    return True
                ln = user32.GetWindowTextLengthW(hwnd)
                if ln <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(ln + 1)
                user32.GetWindowTextW(hwnd, buf, ln + 1)
                title = (buf.value or "").strip()
                tl = title.lower()
                if tl.startswith("maplestory") and not any(b in tl for b in ("chrome", "edge", "firefox", "brave", "opera", "discord", "maplecast", "soni3laws")):
                    pid = ctypes.c_ulong(0)
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value:
                        found_pid.append(int(pid.value))
                        return False
                return True

            user32.EnumWindows(WNDENUMPROC(_cb), 0)
            return found_pid[0] if found_pid else None
        except Exception:
            return None

    def _sync_maple_session_pid(self):
        """Si MapleStory se cerró y volvió a abrir (nuevo PID local), reinicia el flag de skill pasiva."""
        pid = self._detect_local_maple_pid()
        if pid is not None:
            prev = getattr(self, "_last_maple_pid", None)
            if prev is not None and pid != prev:
                self._passive_skill_done_session = False
                self.log_event("🔄 Nueva instancia de MapleStory detectada -> Skill pasiva lista para activarse.")
            self._last_maple_pid = pid

    def activate_passive_skill_if_needed(self, reason="auto", force=False):
        """Activa la skill pasiva (tecla 5 por defecto) UNA vez al iniciar el juego y tras cada reconexión/reapertura."""
        self._sync_maple_session_pid()
        if not force:
            if not getattr(self, "_auto_passive_skill_cache", True):
                return False
            if getattr(self, "_passive_skill_done_session", False):
                return False
            if self.stop_requested:
                return False
            if CV_VISION and vision_cv is not None:
                try:
                    full_img, fx0, fy0 = self._grab_full_screen_for_cv()
                    excl = self._get_own_window_rects(fx0, fy0)
                    bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                    game_visible = (
                        vision_cv.detect_game_viewport_cv(bgr) is not None
                        or vision_cv.detect_maple_titlebar_cv(bgr) is not None
                    )
                except Exception:
                    game_visible = True
                if not game_visible:
                    self.log_event("✨ Juego no visible al activar Skill pasiva -> pendiente.")
                    return False

        self.dismiss_escape_menu_if_open(context="passive_skill")
        self._click_game_focus_safe(relock=False)
        time.sleep(0.10)
        k = self._get_keybind("_passive_skill_key_cache", "5")
        pydirectinput.keyDown(k)
        time.sleep(0.08)
        pydirectinput.keyUp(k)
        time.sleep(0.35)
        self._passive_skill_done_session = True
        self.log_event(f"✨ Skill pasiva activada (Tecla {k.upper()}) [{reason}].")
        self.set_status(f"✨ Skill pasiva activada (Tecla {k.upper()}).", "#34D399")
        return True

    def trigger_manual_passive_skill(self):
        if self.is_running:
            self.set_status("✨ Activación manual pausada mientras corre una ronda.", "#FBBF24")
            return
        self.stop_requested = False
        threading.Thread(target=lambda: self.activate_passive_skill_if_needed(reason="manual", force=True), daemon=True).start()

    def _probe_fsr_status_async(self):
        """Comprueba periódicamente en segundo plano el ícono FSR en juego sin bloquear la UI."""
        if not CV_VISION or vision_cv is None:
            return
        if getattr(self, "_fsr_probe_inflight", False):
            return
        now = time.time()
        if (now - float(getattr(self, "_fsr_probe_last_ts", 0.0) or 0.0)) < 12.0:
            return
        self._fsr_probe_inflight = True
        self._fsr_probe_last_ts = now

        def _worker():
            try:
                if (time.time() - float(getattr(self, "_last_fsr_cast_ts", 0.0) or 0.0)) < 30.0:
                    self._record_fsr_cv_state("ON_CD", {"reason": "recent_local_cast"})
                    return
                full_img, ox, oy = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(ox, oy)
                bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                if hasattr(vision_cv, "detect_login_screen_cv") and vision_cv.detect_login_screen_cv(bgr) is not None:
                    return
                vp = vision_cv.detect_game_viewport_cv(bgr)
                region = None
                hint_box = None
                gx = gy = gw = gh = 0
                if vp is not None and vp.get("rect"):
                    gx, gy, gw, gh = [int(v) for v in vp["rect"]]
                    region = (gx, gy, gx + gw, gy + gh)
                    rel_b = getattr(self, "_last_fsr_rel_box", None)
                    if rel_b is not None and len(rel_b) == 4:
                        rx, ry, bw, bh = [int(v) for v in rel_b]
                        hx, hy = gx + rx, gy + ry
                        if hx >= gx and hy >= gy and (hx + bw) <= (gx + gw) and (hy + bh) <= (gy + gh) and bw >= 10 and bh >= 10:
                            hint_box = (hx, hy, bw, bh)
                info = vision_cv.detect_fsr_icon_cv(bgr, region=region, hint_box=hint_box)
                if info is not None:
                    if info.get("ready"):
                        if vp is not None and vp.get("rect") and info.get("box"):
                            fx, fy, fw, fh = [int(v) for v in info["box"]]
                            self._last_fsr_rel_box = (fx - gx, fy - gy, fw, fh)
                        self._record_fsr_cv_state("READY", info)
                    else:
                        self._record_fsr_cv_state("ON_CD", info)
            except Exception:
                pass
            finally:
                self._fsr_probe_inflight = False

        threading.Thread(target=_worker, daemon=True).start()

    def _sync_entry_fsr_from_bridge(self, ent):
        """Actualiza en sitio los campos FSR de ent desde el Web Bridge/alertas activas antes de entrar o dejar un canal."""
        if ent is None or not getattr(ent, "key", None):
            return False
        found = None
        if self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC:
            try:
                _, live_rows = parse_live_bridge_payload(self._bridge_payload, target_worker=self._worker_filter_cache)
                live_match = next((r for r in live_rows if r.get("key") == ent.key), None)
                if live_match is not None:
                    found = {
                        "has_fsr": bool(live_match.get("fsr", False)),
                        "fsr_channels": _normalize_fsr_channels(live_match.get("fsr_channels")),
                        "fsr_requester": str(live_match.get("fsr_requester") or ""),
                    }
            except Exception:
                pass
        if found is None or not found["has_fsr"]:
            for req in list(getattr(self, "_active_fsr_requests", None) or ()):
                if req.get("key") == ent.key:
                    found = {
                        "has_fsr": True,
                        "fsr_channels": _normalize_fsr_channels(req.get("channels")),
                        "fsr_requester": str(req.get("requester") or ""),
                    }
                    break
        if found is None:
            return False
        with self._entries_lock:
            changed = (
                bool(getattr(ent, "has_fsr", False)) != found["has_fsr"]
                or list(getattr(ent, "fsr_channels", None) or ()) != found["fsr_channels"]
            )
            ent.has_fsr = found["has_fsr"]
            ent.fsr_channels = list(found["fsr_channels"])
            ent.fsr_requester = found["fsr_requester"]
        return changed

    def _prune_expired_bridge_commands(self):
        now = time.time()
        expired = []
        with self._bridge_cmd_lock:
            keep = []
            for c in self._bridge_commands:
                if (now - c.get("created_at", 0)) < BRIDGE_CMD_TTL_SEC:
                    keep.append(c)
                else:
                    expired.append(c)
            self._bridge_commands = keep
            if not self._bridge_commands and hasattr(self, "_bridge_cmd_event"):
                self._bridge_cmd_event.clear()
        if not expired:
            return
        sver = _parse_bridge_version(getattr(self, "_bridge_script_source", ""))
        last_ts = float(getattr(self, "_bridge_ts", 0.0) or 0.0)
        for c in expired:
            if c.get("action") != "click_fsr":
                continue
            if sver < REQUIRED_USERSCRIPT_MIN_VER:
                reason = "Tampermonkey tiene una versión antigua del script — pulsa 'Script' en la app y pega v5.6 en Tampermonkey."
            elif last_ts <= 0.0 or (now - last_ts) > 35.0:
                reason = "La pestaña inaribot.io estuvo desconectada o suspendida sin responder al Web Bridge."
            else:
                reason = f"Tampermonkey no confirmó el clic en ✓ +FSR dentro de {int(BRIDGE_CMD_TTL_SEC)}s (verifica permiso @connect 127.0.0.1 o consola F12)."
            msg = f"⚠️ Expiró confirmación ✓ +FSR ({c.get('map')} Ch {c.get('channel')}): {reason}"
            self.log_event(msg)
            self.set_status(msg, "#FBBF24")
            self._report_error_to_discord(
                "⚠️ Confirmación ✓ +FSR expirada",
                reason,
                map_label=str(c.get("map") or ""),
                target_ch=c.get("channel"),
                action_taken="Revisa la pestaña inaribot.io y confirma manualmente si aún aparece el botón.",
                phase="Confirmación FSR Web",
                color=0xF59E0B,
                dedup_key=f"fsr_exp:{c.get('key')}:{c.get('channel')}",
            )

    def queue_web_click_fsr(self, map_label, map_key, channel):
        """Encola un comando para que Tampermonkey pulse ✓ +FSR en la web sin mover el mouse."""
        self._prune_expired_bridge_commands()
        now = time.time()
        ch_int = int(channel) if channel is not None else 0
        with self._bridge_cmd_lock:
            for existing in self._bridge_commands:
                if existing.get("action") == "click_fsr" and existing.get("key") == map_key and int(existing.get("channel") or 0) == ch_int:
                    if hasattr(self, "_bridge_cmd_event"):
                        self._bridge_cmd_event.set()
                    return existing
            self._bridge_cmd_seq += 1
            cmd = {
                "id": f"fsr_{int(now * 1000)}_{self._bridge_cmd_seq}",
                "action": "click_fsr",
                "worker": str(getattr(self, "_bridge_worker", "") or ""),
                "map": str(map_label or ""),
                "key": str(map_key or ""),
                "channel": ch_int,
                "created_at": now,
            }
            self._bridge_commands.append(cmd)
            if hasattr(self, "_bridge_cmd_event"):
                self._bridge_cmd_event.set()
            return cmd

    def _peek_bridge_commands(self):
        self._prune_expired_bridge_commands()
        with self._bridge_cmd_lock:
            return [dict(c) for c in self._bridge_commands]

    def _ack_bridge_command(self, cmd_id, ok=True, detail=""):
        removed = None
        with self._bridge_cmd_lock:
            keep = []
            for c in self._bridge_commands:
                if c.get("id") == cmd_id:
                    removed = c
                else:
                    keep.append(c)
            self._bridge_commands = keep
            if not self._bridge_commands and hasattr(self, "_bridge_cmd_event"):
                self._bridge_cmd_event.clear()
        if removed is not None:
            if ok:
                if getattr(self, "_metrics", None) is not None:
                    self._metrics.record_fsr("web_ack", removed.get("key"), removed.get("map"))
                msg = f"✅ Botón ✓ +FSR confirmado en web: {removed.get('map')} (Ch {removed.get('channel')})."
                self.log_event(msg)
                self.set_status(msg, "#34D399")
            else:
                msg = f"⚠️ No se pudo pulsar ✓ +FSR en web ({removed.get('map')} Ch {removed.get('channel')}): {detail}"
                self.log_event(msg)
                self.set_status(msg, "#FBBF24")
                self._report_error_to_discord(
                    "⚠️ Fallo al confirmar ✓ +FSR en web",
                    f"Tampermonkey no pudo pulsar el botón **✓ +FSR** (detalle: `{detail}`).",
                    map_label=str(removed.get("map") or ""),
                    target_ch=removed.get("channel"),
                    action_taken="Verifica que la pestaña inaribot.io esté visible con script v5.3+.",
                    phase="Confirmación FSR Web",
                    color=0xF59E0B,
                    dedup_key=f"fsr_ack:{removed.get('key')}:{removed.get('channel')}",
                )

    def check_fsr_ready_on_screen(self, update_ui=True, skip_local_grace=False):
        """Comprueba con OpenCV si el ícono FSR (Tecla 2) está disponible o en cooldown (CD).
        Cuando OpenCV está disponible, NUNCA cae a READY_WEB si el juego está visible y no se ve el ícono listo.
        """
        wstat = str(getattr(self, "_worker_fsr_status", "") or "").lower()
        web_says_cd = bool(wstat and ("cd" in wstat or re.search(r"\d", wstat)))
        web_says_ready = bool("available" in wstat and not web_says_cd)

        if not skip_local_grace and (time.time() - float(getattr(self, "_last_fsr_cast_ts", 0.0) or 0.0)) < 30.0:
            if update_ui:
                self._record_fsr_cv_state("ON_CD", {"reason": "recent_local_cast"})
            return ("ON_CD", {"reason": "recent_local_cast"})

        if CV_VISION and vision_cv is not None:
            vp = None
            try:
                full_img, ox, oy = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(ox, oy)
                bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                vp = vision_cv.detect_game_viewport_cv(bgr)
                region = None
                hint_box = None
                gx = gy = gw = gh = 0
                if vp is not None and vp.get("rect"):
                    gx, gy, gw, gh = [int(v) for v in vp["rect"]]
                    region = (gx, gy, gx + gw, gy + gh)
                    rel_b = getattr(self, "_last_fsr_rel_box", None)
                    if rel_b is not None and len(rel_b) == 4:
                        rx, ry, bw, bh = [int(v) for v in rel_b]
                        hx, hy = gx + rx, gy + ry
                        if hx >= gx and hy >= gy and (hx + bw) <= (gx + gw) and (hy + bh) <= (gy + gh) and bw >= 10 and bh >= 10:
                            hint_box = (hx, hy, bw, bh)
                info = vision_cv.detect_fsr_icon_cv(bgr, region=region, hint_box=hint_box)
                if info is not None:
                    if info.get("ready"):
                        if vp is not None and vp.get("rect") and info.get("box"):
                            fx, fy, fw, fh = [int(v) for v in info["box"]]
                            self._last_fsr_rel_box = (fx - gx, fy - gy, fw, fh)
                        if update_ui:
                            self._record_fsr_cv_state("READY", info)
                        return ("READY", info)
                    if update_ui:
                        self._record_fsr_cv_state("ON_CD", info)
                    return ("ON_CD", info)
            except Exception:
                pass
            if web_says_cd:
                return ("ON_CD_WEB", None)
            if vp is not None:
                return ("ON_CD", {"reason": "not_ready_in_visible_game", "game_visible": True})
            return ("UNKNOWN", None)

        if web_says_ready:
            return ("READY_WEB", None)
        if web_says_cd:
            return ("ON_CD_WEB", None)
        return ("UNKNOWN", None)

    @staticmethod
    def _resolve_safe_fsr_channels(ent):
        """Devuelve únicamente el/los canales FSR seguros (nunca adivina el primer canal en mapas multicanal)."""
        fsr_chs = _normalize_fsr_channels(getattr(ent, "fsr_channels", None))
        if fsr_chs:
            return fsr_chs
        chs = _normalize_fsr_channels(getattr(ent, "channels", None))
        if len(chs) == 1:
            return [int(chs[0])]
        return []

    def _should_cast_fsr_here(self, ent, ch):
        if not getattr(self, "_auto_fsr_cache", False):
            return False
        if not getattr(ent, "has_fsr", False):
            return False
        ch_int = int(ch)
        target_chs = self._resolve_safe_fsr_channels(ent)
        if not target_chs or ch_int not in target_chs:
            return False
        return (ent.key, ch_int) not in self._fsr_done_this_round

    def _detect_burning_stage10_banner(self):
        """
        Detecta el banner 'Burning Stage 10: 100% Bonus EXP!' en pantalla (exclusivo para
        confirmar casteo de FSR cuando salta Skip Cooldown).
        Devuelve 'stage10_ocr', 'banner_cv', o None.
        """
        if not CV_VISION or vision_cv is None or not hasattr(vision_cv, "detect_burning_stage_banner_cv"):
            return None
        try:
            game_img = None
            try:
                box = self._get_game_scan_box()
                if box and box.get("width", 0) >= 260 and box.get("height", 0) >= 160:
                    with mss.MSS() as sct:
                        shot = sct.grab(box)
                        game_img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            except Exception:
                game_img = None
            if game_img is None:
                full_img, ox, oy = self._grab_full_screen_for_cv()
                excl = self._get_own_window_rects(ox, oy)
                bgr = vision_cv._mask_excluded_rects(vision_cv.to_bgr(full_img), excl)
                game_img = Image.fromarray(bgr[:, :, ::-1])
            det = vision_cv.detect_burning_stage_banner_cv(game_img)
            if det is None:
                return None
            t_rect = det.get("text_rect") or det.get("rect")
            if t_rect is not None and hasattr(self, "_ocr_pil_text"):
                try:
                    crop = game_img.crop(tuple(int(v) for v in t_rect))
                    txt = str(self._ocr_pil_text(crop, scale=2.0, enhance=True) or "").strip()
                except Exception:
                    txt = ""
                if txt:
                    low = txt.lower()
                    if re.search(r"\b10\b|100\s*%|100", low):
                        return "stage10_ocr"
                    if re.search(r"stage\s*[1-9](?!\d)", low) or re.search(r"\b[1-9]0\s*%", low):
                        return None
            return "banner_cv"
        except Exception:
            return None

    def try_cast_fsr_in_current_map(self, ent, ch, after_frenzy=False):
        """Pulsa la tecla 2 (FSR) solo en el canal exacto y si no está en cooldown; encola clic en ✓ +FSR en la web."""
        if self.stop_requested:
            return "STOPPED"
        cur_ch = getattr(self, "current_channel", None)
        if cur_ch is not None and int(cur_ch) != int(ch):
            self.log_event(
                f"🛡️ Seguridad FSR: estabas en Ch {cur_ch}, solicitud FSR era para Ch {ch} en {ent.label} -> omitiendo tecla 2."
            )
            self._report_error_to_discord(
                "🛡️ FSR bloqueado (canal distinto)",
                f"Estabas en **CH. {cur_ch}** pero la solicitud de FSR era para **CH. {ch}**.",
                map_label=ent.label,
                target_ch=ch,
                action_taken="Tecla 2 omitida por seguridad para no gastarlo en canal equivocado.",
                phase="FSR",
                color=0xF59E0B,
                dedup_key=f"fsr_wrong_ch:{ent.key}:{ch}",
            )
            return "WRONG_CHANNEL"
        if after_frenzy:
            time.sleep(0.55)
        state, info_before = self.check_fsr_ready_on_screen()
        if (
            state == "ON_CD"
            and isinstance(info_before, dict)
            and info_before.get("reason") == "not_ready_in_visible_game"
            and not self.stop_requested
        ):
            time.sleep(0.35)
            state, info_before = self.check_fsr_ready_on_screen()
        if state in ("ON_CD", "ON_CD_WEB"):
            if state == "ON_CD" and isinstance(info_before, dict) and info_before.get("on_cd"):
                self._record_fsr_cv_state("ON_CD", info_before)
            else:
                self._last_fsr_pill_text = "⏳ FSR: en CD"
                self._last_fsr_pill_fg = "#FB923C"
            if getattr(self, "_metrics", None) is not None:
                self._metrics.record_fsr("cd_skip", ent.key, ent.label)
            reason_d = ""
            if isinstance(info_before, dict):
                parts_d = []
                if info_before.get("reason"):
                    parts_d.append(str(info_before["reason"]))
                if info_before.get("v_mean") is not None:
                    parts_d.append(f"v={float(info_before['v_mean']):.0f}")
                if parts_d:
                    reason_d = f" [{', '.join(parts_d)}]"
            self.log_event(f"⏳ FSR en cooldown (CD) — omitiendo tecla 2 en {ent.label} (Ch {ch}).{reason_d}")
            return "ON_CD"
        if (CV_VISION and vision_cv is not None) and state != "READY":
            self.log_event(f"⚠️ Ícono FSR no confirmado como listo en pantalla (estado={state}) — omitiendo tecla 2 por seguridad en {ent.label} (Ch {ch}).")
            return "UNKNOWN"
        if state == "UNKNOWN":
            self.log_event(f"⚠️ Ícono FSR no detectado en pantalla — omitiendo tecla 2 por seguridad en {ent.label} (Ch {ch}).")
            return "UNKNOWN"

        fsr_k = self._get_keybind("_fsr_key_cache", "2")
        fsr_lbl = fsr_k.upper()
        self.set_status(f"🔥 Casteando FSR (Tecla {fsr_lbl}) en {ent.label} (Ch {ch})...", "#FB923C")
        time.sleep(0.10)

        st2 = "READY" if state == "READY" else state
        info2 = None
        confirmed_by_burning10 = False
        b10_before = self._detect_burning_stage10_banner() if state == "READY" else None
        for _attempt in range(3 if state == "READY" else 1):
            if self.stop_requested:
                return "STOPPED"
            pydirectinput.keyDown(fsr_k)
            time.sleep(0.08)
            pydirectinput.keyUp(fsr_k)
            time.sleep(0.85)
            if state != "READY":
                break
            st2, info2 = self.check_fsr_ready_on_screen(update_ui=False, skip_local_grace=True)
            if st2 in ("ON_CD", "ON_CD_WEB"):
                break
            if st2 == "READY":
                # Skip CD: aunque FSR no entre en cooldown, comprobar banner 'Burning Stage 10'
                b10_after = self._detect_burning_stage10_banner()
                if b10_after is not None and (b10_before is None or b10_after == "stage10_ocr"):
                    confirmed_by_burning10 = True
                    break
                continue
            break

        if state == "READY" and st2 not in ("ON_CD", "ON_CD_WEB") and not confirmed_by_burning10:
            self._town_fsr_fail_until[(ent.key, int(ch))] = time.time() + 60.0
            self.log_event(
                f"⚠️ FSR no entró en CD tras pulsar tecla {fsr_lbl} en {ent.label} (Ch {ch}) (post={st2}) -> NO se marcó ✓ +FSR en la web."
            )
            self.set_status(f"⚠️ FSR no entró en CD en {ent.label} (Ch {ch}) — sin confirmar en web", "#FFB74D")
            return "NOT_CAST"

        def _settle_after_fsr_cast():
            # Dar tiempo a que termine la animación de Fire Starter Ring antes del siguiente canal/mapa/ciudad
            time.sleep(0.65)
            if self.stop_requested:
                return
            try:
                self.revive_if_dead()
                self.dismiss_escape_menu_if_open(context="post_fsr")
                self.dismiss_npc_dialog_if_open(context="post_fsr")
            except Exception:
                pass

        if confirmed_by_burning10:
            self._fsr_done_this_round.add((ent.key, int(ch)))
            self.queue_web_click_fsr(ent.label, ent.key, ch)
            ready_info = dict(info2) if isinstance(info2, dict) else {}
            ready_info["ready"] = True
            ready_info["reason"] = "skip_cd_burning_stage10"
            self._record_fsr_cv_state("READY", ready_info)
            if getattr(self, "_metrics", None) is not None:
                self._metrics.record_fsr("cast", ent.key, ent.label)
            if self._discord_flag("_discord_alert_fsr_cache", "discord_alert_fsr_var", default=False):
                self._notify_discord(
                    "🔥 FSR Completado (Skip CD)",
                    f"Casteado FSR (Tecla `{fsr_lbl}`) en **{ent.label}** · **Ch {ch}** (confirmado por *Burning Stage 10*, sin CD).",
                    color=0xFB923C,
                )
            self.log_event(
                f"🔥 FSR confirmado por banner 'Burning Stage 10' (Skip CD) en {ent.label} (Ch {ch}) -> pulsando ✓ +FSR en la web."
            )
            self.set_status(f"🔥 FSR listo (Skip CD) en {ent.label} (Ch {ch}) -> confirmando ✓ +FSR en web...", "#FB923C")
            _settle_after_fsr_cast()
            return "CAST"

        self._last_fsr_cast_ts = time.time()
        self._fsr_done_this_round.add((ent.key, int(ch)))
        self.queue_web_click_fsr(ent.label, ent.key, ch)
        cd_info = dict(info2) if isinstance(info2, dict) else {}
        cd_info.setdefault("on_cd", True)
        cd_info.setdefault("reason", "recent_local_cast")
        self._record_fsr_cv_state("ON_CD", cd_info)
        if getattr(self, "_metrics", None) is not None:
            self._metrics.record_fsr("cast", ent.key, ent.label)
        if self._discord_flag("_discord_alert_fsr_cache", "discord_alert_fsr_var", default=False):
            self._notify_discord("🔥 FSR Completado", f"Casteado FSR (Tecla `{fsr_lbl}`) en **{ent.label}** · **Ch {ch}**.", color=0xFB923C)
        self.log_event(f"🔥 FSR casteado (Tecla {fsr_lbl}) en {ent.label} (Ch {ch}) -> pulsando ✓ +FSR en la web.")
        self.set_status(f"🔥 FSR listo en {ent.label} (Ch {ch}) -> confirmando ✓ +FSR en web...", "#FB923C")
        _settle_after_fsr_cast()
        return "CAST"

    def _run_end_of_round_fsr_pass(self, context="end_of_round", skip_keys=None):
        """Si llegó un FSR para un mapa ya visitado en esta ronda (o estando en ciudad), entra, castea, da FSR (2) y confirma en la web."""
        if not getattr(self, "_auto_fsr_cache", False) or self.stop_requested:
            return 0
        if self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC:
            self.refresh_from_bridge_live(force=True)

        skip_set = set(skip_keys or ())
        pending = []
        with self._entries_lock:
            for ent in self.entries:
                if not getattr(ent, "has_fsr", False):
                    continue
                target_chs = self._resolve_safe_fsr_channels(ent)
                if not target_chs:
                    self.log_event(
                        f"⚠️ FSR en {ent.label} sin canal exacto entre {ent.channels} -> omitido para evitar canal equivocado."
                    )
                    continue
                for ch_v in target_chs:
                    pair = (ent.key, int(ch_v))
                    if pair not in self._fsr_done_this_round and pair not in skip_set:
                        pending.append((ent, int(ch_v)))
        if not pending:
            return 0

        state, _ = self.check_fsr_ready_on_screen()
        allowed = ("READY",) if (CV_VISION and vision_cv is not None) else ("READY", "READY_WEB")
        if state not in allowed:
            if state in ("ON_CD", "ON_CD_WEB"):
                self._last_fsr_pill_text = "⏳ FSR: en CD"
                self._last_fsr_pill_fg = "#FB923C"
                now_cd = time.time()
                for p_ent, p_ch in pending:
                    self._town_fsr_fail_until[(p_ent.key, int(p_ch))] = now_cd + 45.0
            lbl = "desde ciudad" if context == "town_wait" else "al final del recorrido"
            self.log_event(f"⏳ FSR pendiente {lbl} omitido (estado={state}) — sin viajar al mapa.")
            return 0

        handled = 0
        lbl = "desde ciudad" if context == "town_wait" else "al final del recorrido"
        for ent, ch_v in pending:
            if self.stop_requested:
                break
            search_term = getattr(ent, "search_term", "") or build_map_search_term(ent.label)
            self.log_event(f"🔥 FSR pendiente {lbl} -> yendo a {ent.label} (Ch {ch_v})...")
            self.set_status(f"🔥 FSR {lbl}: yendo a {ent.label} (Ch {ch_v})...", "#FB923C")
            if self._is_already_in_target_map(ent.key, ent.label):
                ok_map = True
            else:
                ok_map = self.teleport_to_map(search_term, ent.label, already_copied_in_remote=False)
                if not ok_map and not self.stop_requested:
                    ok_map = self._is_already_in_target_map(ent.key, ent.label) or self.teleport_to_map(search_term, ent.label, already_copied_in_remote=False)
                if ok_map:
                    self.current_map_key = ent.key
                    self.current_map_label = ent.label
                    self.update_memory_badge()
            if not ok_map:
                self._town_fsr_fail_until[(ent.key, ch_v)] = time.time() + 60.0
                self._reset_game_screen_clean(context="fsr_error")
                self._play_error_alarm("map")
                reason_tp = getattr(self, "_last_teleport_error", "") or f"No se pudo completar el teleport ({search_term})."
                self.log_event(f"🚨 No se pudo llegar a {ent.label} para FSR {lbl}.")
                self._report_error_to_discord(
                    f"🚨 Fallo de mapa en FSR ({lbl})",
                    reason_tp,
                    map_label=ent.label,
                    target_ch=ch_v,
                    action_taken="Reintento pausado 60s.",
                    phase=f"FSR {lbl}",
                    dedup_key=f"fsr_tp:{ent.key}:{ch_v}",
                )
                continue

            res_ch = self.navigate_and_cast_channel(ch_v, force_strict_verify=True, force_frenzy_confirm=True)
            if res_ch == "DEAD" and not self.stop_requested:
                if self.teleport_to_map(search_term, ent.label, already_copied_in_remote=False):
                    self.current_map_key = ent.key
                    self.current_map_label = ent.label
                    self.update_memory_badge()
                    res_ch = self.navigate_and_cast_channel(ch_v, force_strict_verify=True, force_frenzy_confirm=True)
            if res_ch is not True:
                self._town_fsr_fail_until[(ent.key, ch_v)] = time.time() + 60.0
                self._reset_game_screen_clean(context="fsr_error")
                self._play_error_alarm("channel")
                reason_ch = getattr(self, "_last_channel_error", "") or f"No se pudo cambiar/castear en CH. {ch_v} (resultado: {res_ch})."
                self.log_event(f"🚨 No se pudo castear {ent.label} (Ch {ch_v}) para FSR {lbl}.")
                self._report_error_to_discord(
                    f"🚨 Fallo de canal en FSR ({lbl})",
                    reason_ch,
                    map_label=ent.label,
                    target_ch=ch_v,
                    action_taken="Tecla 2 omitida; reintento pausado 60s.",
                    phase=f"FSR {lbl}",
                    dedup_key=f"fsr_ch:{ent.key}:{ch_v}",
                )
                continue

            ent.cast_channels.add(ch_v)
            fsr_res = self.try_cast_fsr_in_current_map(ent, ch_v)
            if fsr_res == "CAST":
                handled += 1
                break
            if fsr_res in ("ON_CD", "ON_CD_WEB"):
                now_cd = time.time()
                for p_ent, p_ch in pending:
                    self._town_fsr_fail_until[(p_ent.key, int(p_ch))] = now_cd + 45.0
                break
            if fsr_res in ("NOT_CAST", "UNKNOWN"):
                self._town_fsr_fail_until[(ent.key, int(ch_v))] = time.time() + 60.0
        return handled

    def _check_and_handle_town_fsr(self, rem_sec=999):
        """Estando en ciudad esperando próxima ronda, si aparece un FSR listo va a darlo y regresa a ciudad."""
        if not getattr(self, "_auto_fsr_cache", False) or self.stop_requested or rem_sec <= 25:
            return False

        now = time.time()
        skip_keys = {k for k, ts in self._town_fsr_fail_until.items() if ts > now}
        pending_keys = set()

        for req in list(self._active_fsr_requests or []):
            rk = req.get("key")
            if not rk:
                continue
            rchs = req.get("channels") or []
            if rchs:
                for ch_v in rchs:
                    pair = (rk, int(ch_v))
                    if pair not in self._fsr_done_this_round and pair not in skip_keys:
                        pending_keys.add(pair)
            else:
                with self._entries_lock:
                    ent = self.entries_by_key.get(rk)
                    if ent:
                        for ch_v in self._resolve_safe_fsr_channels(ent):
                            pair = (rk, int(ch_v))
                            if pair not in self._fsr_done_this_round and pair not in skip_keys:
                                pending_keys.add(pair)

        with self._entries_lock:
            for ent in self.entries:
                if not getattr(ent, "has_fsr", False):
                    continue
                for ch_v in self._resolve_safe_fsr_channels(ent):
                    pair = (ent.key, int(ch_v))
                    if pair not in self._fsr_done_this_round and pair not in skip_keys:
                        pending_keys.add(pair)

        if not pending_keys:
            self._last_town_fsr_pending_keys.clear()
            return False

        if pending_keys == self._last_town_fsr_pending_keys and (now - self._last_town_fsr_check_ts) < 15.0:
            return False

        self._last_town_fsr_check_ts = now
        self._last_town_fsr_pending_keys = set(pending_keys)
        was_in_town = (self.current_map_key == "town")

        handled = self._run_end_of_round_fsr_pass(context="town_wait", skip_keys=skip_keys)
        if (handled > 0 or (was_in_town and self.current_map_key != "town")) and not self.stop_requested:
            time.sleep(0.45)
            ok_ret = self.return_to_town_key1()
            if ok_ret and not self.stop_requested and (self.next_cycle_timestamp - time.time()) > 15:
                self.go_to_geardock_rest_town()
            if not ok_ret and not self.stop_requested:
                self._reset_game_screen_clean(context="town_fsr_return_fail")
            self.log_event("🏠 FSR desde ciudad completado -> de vuelta en ciudad esperando próxima ronda.")
            return True
        return False

    # ------------------------------------------------------------------
    # Bucle Principal en Vivo (Web -> W -> | Flechas -> Espacio -> Web)
    # ------------------------------------------------------------------
    def toggle_run(self):
        if not self.is_running:
            self._on_worker_filter_changed(only_if_changed=True)
            self.save_config()
            ok, _txt, missing = self.get_calibration_summary()
            bridge_ready = (self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC)
            blocking = [
                m for m in missing
                if ("muy cerca" in m or "invertidos" in m or (m == "Tabla Web" and not bridge_ready))
            ]
            if blocking:
                proceed = messagebox.askyesno(
                    "Calibración incompleta",
                    "Revisa:\n• " + "\n• ".join(blocking)
                    + "\n\n(Juego/SEARCH y Canales CH.1–31 se auto-detectan en vivo si faltan)\n\n¿Deseas continuar de todas formas?",
                )
                if not proceed:
                    return
            self.is_running = True
            self.stop_requested = False
            self._stop_after_round = False
            self._refresh_stop_after_round_btn()
            self._stop_reason = None
            self._stop_status_msg = ""
            self._guardian_no_game_streak = 0
            self._guardian_popup_streak = 0
            self._guardian_freeze_since = 0.0
            self._guardian_freeze_samples = 0
            self._guardian_last_frame = None
            # Limpiar ubicación previa al iniciar nueva ronda manual (el usuario pudo volver a ciudad)
            self.current_map_key = ""
            self.current_map_label = ""
            self.current_channel = None
            self.update_memory_badge()
            self.round_counter += 1
            self._set_run_button_state(True)
            self.log_event(f"Iniciando ronda #{self.round_counter} (Live Board).")
            threading.Thread(target=self.run_live_board_worker, daemon=True).start()
        else:
            self._request_stop("user_button", "Parada solicitada...", "#FFB74D")

    def test_selected_entry(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Probar Mapa", "Primero lee la tabla web y selecciona un mapa.")
            return
        idx = int(sel[0])
        if not (0 <= idx < len(self.entries)):
            return
        ent = self.entries[idx]

        def _test():
            self.stop_requested = False
            term = getattr(ent, "search_term", "") or build_map_search_term(ent.label)
            self.set_status(f"Probando desde app: '{ent.label}' ({term}) -> W -> Search...", "#FFD54F")
            ok = self.teleport_to_map(term, ent.label, already_copied_in_remote=False)
            if ok:
                self.current_map_key = ent.key
                self.current_map_label = ent.label
                self.update_memory_badge()
            else:
                self._play_error_alarm("map")
            self.set_status(f"{'✅ Teleport OK' if ok else '💀 Falló teleport'} a {ent.label} ({term})", "#00D26A" if ok else "#F8312F")

        threading.Thread(target=_test, daemon=True).start()

    def _click_web_row_and_copy(self, row):
        before = ""
        try:
            before = pyperclip.paste()
        except Exception:
            pass
        pyautogui.click(row["click_x"], row["click_y"])
        time.sleep(0.28)
        after = ""
        try:
            after = pyperclip.paste()
        except Exception:
            pass
        if after and after != before and after != self._internal_clipboard_text and len(after.strip()) <= 55 and "\n" not in after.strip():
            return after.strip()
        base_for_search = re.sub(r'^burning\s+', '', row["label"], flags=re.IGNORECASE)
        return re.sub(r'\s+', '', base_for_search)

    def _execute_live_map_entry(self, ent, is_retry=False, next_map_channels=None):
        """Ejecuta el viaje y casteo de canales para un mapa; devuelve 'OK', 'SKIPPED', 'STOPPED', 'ERROR_MAP' o 'ERROR_CHANNEL'."""
        with self._entries_lock:
            self._current_active_key = ent.key
            skip_removed = False
            if self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC:
                _, chosen_obj = _select_bridge_worker(self._bridge_payload, target_worker=self._worker_filter_cache)
                _, live_rows = parse_live_bridge_payload(self._bridge_payload, target_worker=self._worker_filter_cache)
                if chosen_obj is not None:
                    live_match = next((r for r in live_rows if r["key"] == ent.key), None)
                    if live_match:
                        ent.channels = list(live_match["channels"])
                        ent.has_fsr = bool(live_match.get("fsr", False))
                        ent.fsr_channels = _normalize_fsr_channels(live_match.get("fsr_channels"))
                        ent.fsr_requester = str(live_match.get("fsr_requester") or "")
                        if live_match.get("search"):
                            ent.search_term = str(live_match.get("search") or "").strip()
                    else:
                        ent.status = "Omitido (web)"
                        self._active_visited_keys.add(ent.key)
                        skip_removed = True
            if skip_removed:
                self.log_event(f"⏭️ Mapa '{ent.label}' ya no está en la web -> omitiendo.")
            else:
                pending_chs = [c for c in ent.channels if c not in ent.cast_channels]
                if is_retry and not pending_chs:
                    ent.status = "Casteado"
                    ent.timer_end = ent.timer_end or (time.time() + 600)
                    self._active_visited_keys.add(ent.key)
                    already_done = True
                else:
                    already_done = False
                    if not pending_chs:
                        pending_chs = list(ent.channels)
                    search_term = getattr(ent, "search_term", "") or build_map_search_term(ent.label)
                    ent.status = "Reintentando..." if is_retry else "En curso"

        self._safe_ui(self.refresh_treeview)
        if skip_removed:
            return "SKIPPED"
        if already_done:
            return "OK"

        # Aplicar reglas auto-aprendidas para evitar repetir fallos en este mapa
        metrics_lm = getattr(self, "_metrics", None)
        if metrics_lm is not None and metrics_lm.has_rule("strict_map", map_key=ent.key):
            self.log_event(f"🧠 Regla aprendida (strict_map) en {ent.label}: pausa extra (+0.35s) antes del teleport.")
            time.sleep(0.35)
            metrics_lm.record_rule_prevented("strict_map", map_key=ent.key)

        # 1. Memoria de mapa / minimapa OpenCV: si ya estamos en este mapa, saltar el teleport
        if self._is_already_in_target_map(ent.key, ent.label):
            self.log_event(f"📍 Ya en {ent.label} -> saltando teleport.")
            ok_map = True
        else:
            tp_t0 = time.time()
            if is_retry:
                self.set_status(f"🔁 Reintentando mapa: {ent.label} ({search_term})...", "#FFB74D")
            else:
                self.set_status(f"📋 Copiando desde app: {ent.label} ({search_term})...", "#00E5FF")
            ok_map = self.teleport_to_map(search_term, ent.label, already_copied_in_remote=False)
            if ent.status == "Delegado (DC)" and ent.key in self._active_visited_keys:
                return "RELOGGED"
            if not ok_map and not self.stop_requested:
                if self._is_already_in_target_map(ent.key, ent.label):
                    ok_map = True
                else:
                    self.log_event(f"🔁 Reintentando teleport a {ent.label} ({search_term})...")
                    ok_map = self.teleport_to_map(search_term, ent.label, already_copied_in_remote=False)
                    if ent.status == "Delegado (DC)" and ent.key in self._active_visited_keys:
                        return "RELOGGED"
            tp_elapsed = time.time() - tp_t0
            if ok_map:
                self._last_map_tp_sec = round(tp_elapsed, 2)
            if getattr(self, "_metrics", None) is not None and not self.stop_requested:
                self._metrics.record_teleport(ent.key, ent.label, bool(ok_map), tp_elapsed)
            if ok_map:
                self.current_map_key = ent.key
                self.current_map_label = ent.label
                self.update_memory_badge()

        if not ok_map:
            if self.stop_requested:
                ent.status = "Detenido"
                self._safe_ui(self.refresh_treeview)
                self.log_event(f"Detenido viajando a {ent.label} ({search_term})")
                return "STOPPED"
            self._reset_game_screen_clean(context="after_map_error")
            ent.status = "Error Mapa (fallido)" if is_retry else "Error Mapa (reintentará)"
            if not hasattr(ent, "failed_channels") or ent.failed_channels is None:
                ent.failed_channels = set()
            ent.failed_channels.update(int(c) for c in (pending_chs or ent.channels))
            self._play_error_alarm("map")
            reason_tp = getattr(self, "_last_teleport_error", "") or f"No se pudo entrar al mapa '{ent.label}' ({search_term})."
            if is_retry:
                self.log_event(f"🚨 Error Mapa en reintento: {ent.label} ({search_term}) -> no se pudo castear.")
                self.set_status(f"💀 Error Mapa (fallido): {ent.label}", "#F8312F")
                action_txt = "Mapa marcado en rojo como Error Mapa (fallido) en esta ronda."
            else:
                self.log_event(f"🚨 Error Mapa: {ent.label} ({search_term}) -> siguiendo y volveré al final.")
                self.set_status(f"💀 Error Mapa en {ent.label} -> siguiendo al próximo (reintentará al final)...", "#F8312F")
                action_txt = "Siguiendo al próximo mapa; se reintentará al final."
            self._report_error_to_discord(
                "🚨 Error de Mapa (Reintento Fallido)" if is_retry else "⚠️ Error de Mapa",
                reason_tp,
                map_label=ent.label,
                target_ch=", ".join(str(c) for c in ent.channels),
                action_taken=action_txt,
                phase="Reintento (Pasada 2)" if is_retry else "Pasada 1",
                color=0xEF4444 if is_retry else 0xF59E0B,
                dedup_key=f"err_map:{ent.key}:{'r2' if is_retry else 'r1'}",
            )
            self._arm_channel_watch(ent.key, None, rounds=PRIORITY_WATCH_ROUNDS, mark_armed_this_round=not is_retry)
            with self._entries_lock:
                self._active_visited_keys.add(ent.key)
            self._safe_ui(self.refresh_treeview)
            return "ERROR_MAP"

        # 2. Recorrer canales pendientes encadenando canal actual (inicio) y proximo mapa (final) sin riesgo
        ordered_channels = order_channels_for_chaining(
            pending_chs,
            current_ch=getattr(self, "current_channel", None),
            next_map_chs=next_map_channels,
        )
        if ordered_channels != list(pending_chs):
            self.log_event(
                f"⚡ Encadenado CH en {ent.label}: {list(pending_chs)} -> {ordered_channels}"
            )
        failed_chs = []
        cast_ok_chs = set()
        last_cast_ok_ch = None
        last_cast_ok_ts = 0.0
        death_rewound_chs = set()
        map_ch_consec_fail = 0
        ch_alarm_played = False
        death_retries = 0

        if self.revive_if_dead():
            death_retries += 1
            self.log_event(f"💀 Muerte al llegar a {ent.label} -> volviendo al mismo mapa (intento {death_retries}/2)...")
            if not self.teleport_to_map(search_term, ent.label, already_copied_in_remote=False):
                if self.stop_requested:
                    ent.status = "Detenido"
                    self._safe_ui(self.refresh_treeview)
                    return "STOPPED"
                ent.status = "Error Mapa" if is_retry else "Error Mapa (reintento)"
                if not hasattr(ent, "failed_channels") or ent.failed_channels is None:
                    ent.failed_channels = set()
                ent.failed_channels.update(int(c) for c in (pending_chs or ent.channels))
                self._play_error_alarm("map")
                self._arm_channel_watch(ent.key, None, rounds=PRIORITY_WATCH_ROUNDS, mark_armed_this_round=not is_retry)
                with self._entries_lock:
                    self._active_visited_keys.add(ent.key)
                self._safe_ui(self.refresh_treeview)
                return "ERROR_MAP"
            self.current_map_key = ent.key
            self.current_map_label = ent.label
            self.update_memory_badge()

        # Respaldo para fuentes no-bridge (OCR / tests directos) donde ent.alert_red=True no pasó por _handle_bridge_fsr_update
        self._ensure_priority_watch_state()
        if getattr(ent, "alert_red", False):
            red_chs = [int(c) for c in (getattr(ent, "complaint_channels", None) or []) if isinstance(c, int) and 1 <= c <= 31]
            red_targets = [(ent.key, c) for c in red_chs] if red_chs else [(ent.key, 0)]
            for t in red_targets:
                if t not in self._active_red_watch_targets:
                    self._active_red_watch_targets.add(t)
                    self._arm_channel_watch(ent.key, [t[1]] if t[1] > 0 else None, rounds=PRIORITY_WATCH_ROUNDS)

        if metrics_lm is not None and metrics_lm.has_rule("death_prone_map", map_key=ent.key):
            def_k = self._get_keybind("_defensive_buff_key_cache", "")
            if def_k:
                pydirectinput.press(def_k)
                time.sleep(0.15)
            metrics_lm.record_rule_prevented("death_prone_map", map_key=ent.key)

        ch_idx = 0
        while ch_idx < len(ordered_channels):
            if self.stop_requested:
                break
            ch = ordered_channels[ch_idx]
            self._sync_entry_fsr_from_bridge(ent)
            need_fsr_here = self._should_cast_fsr_here(ent, ch)
            ch_watched = self._is_channel_watched(ent.key, ch)
            learned_strict_ch = bool(metrics_lm is not None and metrics_lm.has_rule("strict_channel", map_key=ent.key, channel=ch))
            learned_death_map = bool(metrics_lm is not None and metrics_lm.has_rule("death_prone_map", map_key=ent.key))
            if learned_strict_ch:
                metrics_lm.record_rule_prevented("strict_channel", map_key=ent.key, channel=ch)
            if ch_watched or need_fsr_here or learned_strict_ch:
                res_ch = self.navigate_and_cast_channel(
                    ch,
                    force_strict_verify=True,
                    force_frenzy_confirm=bool(ch_watched or learned_strict_ch or learned_death_map),
                )
            elif learned_death_map:
                res_ch = self.navigate_and_cast_channel(
                    ch,
                    force_strict_verify=False,
                    force_frenzy_confirm=True,
                )
            else:
                res_ch = self.navigate_and_cast_channel(ch)
            if res_ch == "DEAD":
                if ent.status == "Delegado (DC)" and ent.key in self._active_visited_keys:
                    return "RELOGGED"
                if (
                    last_cast_ok_ch is not None
                    and ch_idx > 0
                    and last_cast_ok_ch not in death_rewound_chs
                    and (time.time() - last_cast_ok_ts) <= 12.0
                ):
                    rewind_ch = last_cast_ok_ch
                    ch_idx -= 1
                    ent.cast_channels.discard(rewind_ch)
                    cast_ok_chs.discard(int(rewind_ch))
                    death_rewound_chs.add(rewind_ch)
                    self.log_event(
                        f"💀 Muerte inmediata tras Ch {rewind_ch:02d} en {ent.label} -> se re-casteará Ch {rewind_ch:02d} al volver."
                    )
                    last_cast_ok_ch = None
                    last_cast_ok_ts = 0.0
                    ch = ordered_channels[ch_idx]
                death_retries += 1
                if death_retries <= 2 and not self.stop_requested:
                    self.log_event(f"💀 Muerte en {ent.label} (Ch {ch}) -> volviendo al mismo mapa para recastear (intento {death_retries}/2)...")
                    self.set_status(f"💀 Revivido -> volviendo a {ent.label} (Ch {ch})...", "#FFD54F")
                    ok_re = self.teleport_to_map(search_term, ent.label, already_copied_in_remote=False)
                    if not ok_re:
                        failed_chs.append(ch)
                        break
                    self.current_map_key = ent.key
                    self.current_map_label = ent.label
                    self.update_memory_badge()
                    continue
                failed_chs.append(ch)
                break
            elif res_ch is True:
                ent.cast_channels.add(ch)
                cast_ok_chs.add(int(ch))
                last_cast_ok_ch = int(ch)
                last_cast_ok_ts = time.time()
                if hasattr(ent, "failed_channels"):
                    ent.failed_channels.discard(int(ch))
                self._consume_channel_watch_round(ent.key, ch, map_label=ent.label, is_retry=is_retry)
                self._sync_entry_fsr_from_bridge(ent)
                if self._should_cast_fsr_here(ent, ch):
                    self.try_cast_fsr_in_current_map(ent, ch, after_frenzy=True)
                map_ch_consec_fail = 0
                ch_idx += 1
            else:
                if self.stop_requested:
                    break
                failed_chs.append(ch)
                if not hasattr(ent, "failed_channels") or ent.failed_channels is None:
                    ent.failed_channels = set()
                ent.failed_channels.add(int(ch))
                self._arm_channel_watch(ent.key, [ch], rounds=PRIORITY_WATCH_ROUNDS, mark_armed_this_round=not is_retry)
                self.log_event(f"⚠️ Verificación estricta activada para {ent.label} CH.{ch} por {PRIORITY_WATCH_ROUNDS} recorridos.")
                map_ch_consec_fail += 1
                self._play_error_alarm("channel")
                ch_alarm_played = True
                if self.detect_active_channel_in_grid() is not None:
                    self._close_channel_dialog_clean()
                self.dismiss_escape_menu_if_open(context="after_ch_error")
                self.log_event(f"🚨 Error Canal en {ent.label} (Ch {ch})")
                ch_idx += 1
                if map_ch_consec_fail >= 2:
                    break

            # Si llegó un canal nuevo en este mismo mapa mientras casteábamos, hacerlo aquí sin teleport extra
            if ch_idx >= len(ordered_channels) and not self.stop_requested and map_ch_consec_fail < 2:
                try:
                    self.refresh_from_bridge_live(force=False)
                except Exception:
                    pass
                with self._entries_lock:
                    extra_chs = [
                        int(c) for c in (ent.channels or ())
                        if int(c) not in ent.cast_channels
                        and int(c) not in cast_ok_chs
                        and int(c) not in failed_chs
                        and int(c) not in ordered_channels
                    ]
                if extra_chs:
                    ordered_channels.extend(extra_chs)
                    self.log_event(f"🆕 Canal(es) nuevo(s) en {ent.label} {extra_chs} -> casteando ahora antes de salir.")

        with self._entries_lock:
            self._active_visited_keys.add(ent.key)

        if self.stop_requested:
            ent.status = "Detenido"
            self._safe_ui(self.refresh_treeview)
            return "STOPPED"

        all_ch_ok = (not failed_chs) and all((int(c) in ent.cast_channels or int(c) in cast_ok_chs) for c in ordered_channels)
        if all_ch_ok:
            ent.status = "Casteado"
            if hasattr(ent, "failed_channels"):
                ent.failed_channels.clear()
            ent.timer_end = time.time() + 600
            self._consume_map_wide_watch_round(ent.key, map_label=ent.label, is_retry=is_retry)
            if is_retry:
                if getattr(self, "_metrics", None) is not None:
                    self._metrics.record_map_recovered(ent.key)
                    self._metrics.record_event(
                        "map_recovered", "Mapa recuperado",
                        "Fallo inicial en Pasada 1",
                        "Casteado correctamente en reintento (Pasada 2)",
                        map_key=ent.key,
                        map_label=ent.label,
                        resolved=True,
                    )
                self.log_event(f"✅ Reintento OK: {ent.label} ({search_term}) -> canales {ordered_channels}")
            else:
                self.log_event(f"OK: {ent.label} ({search_term}) -> canales {ordered_channels}")
            self._safe_ui(self.refresh_treeview)
            return "OK"

        if not ch_alarm_played:
            self._play_error_alarm("channel")
        self._reset_game_screen_clean(context="after_channel_error")
        ent.status = "Error Canal (fallido)" if is_retry else "Error Canal (reintentará)"
        reason_ch = getattr(self, "_last_channel_error", "") or f"Fallo al cambiar o verificar los canales {failed_chs}."
        if is_retry:
            pend = [c for c in ent.channels if c not in ent.cast_channels]
            self.log_event(f"🚨 Error Canal en reintento: {ent.label} (Ch pendientes: {pend})")
            self.set_status(f"🚨 Error Canal (fallido): {ent.label}", "#F8312F")
            action_txt = f"Canales sin castear: {pend or failed_chs}."
        else:
            self.log_event(f"🚨 Error Canal en {ent.label} (Ch fallidos: {failed_chs}) -> siguiendo y volveré al final.")
            self.set_status(f"🚨 Error Canal en {ent.label} -> siguiendo al próximo (reintentará al final)...", "#F8312F")
            action_txt = "Siguiendo al próximo mapa; se reintentarán los canales fallidos al final."
        self._report_error_to_discord(
            "🚨 Error de Canal (Reintento Fallido)" if is_retry else "⚠️ Error de Canal",
            reason_ch,
            map_label=ent.label,
            target_ch=", ".join(str(c) for c in failed_chs) if failed_chs else None,
            action_taken=action_txt,
            phase="Reintento (Pasada 2)" if is_retry else "Pasada 1",
            color=0xEF4444 if is_retry else 0xF59E0B,
            dedup_key=f"err_ch:{ent.key}:{'r2' if is_retry else 'r1'}",
        )
        self._safe_ui(self.refresh_treeview)
        return "ERROR_CHANNEL"

    def _has_time_for_retry_pass(self, min_remaining_sec=RETRY_PASS_MIN_REMAINING_SEC):
        """Indica si a la rotación actual le quedan al menos min_remaining_sec (por defecto 2 min)."""
        interval_sec = parse_interval_seconds(getattr(self, "_interval_text_cache", "8:30"), default_sec=510.0)
        start_ts = float(getattr(self, "round_start_time", None) or time.time())
        elapsed = max(0.0, time.time() - start_ts)
        remaining = float(interval_sec) - elapsed
        return (remaining >= float(min_remaining_sec), remaining)

    def _check_and_finish_current_map_after_menu(self):
        """Si el menú Escape (MENU) estaba abierto entre mapas, lo cierra con Esc y verifica
        si el mapa actual ya fue casteado (si faltan canales, los castea antes de seguir)."""
        if not self.dismiss_escape_menu_if_open(context="between_maps"):
            return False
        if self.stop_requested:
            return True
        cur_feat = self._capture_minimap_features()
        ident = self._map_brain.identify(cur_feat) if cur_feat is not None else None
        here_key = ident["key"] if ident is not None else self.current_map_key
        if not here_key or here_key == "town":
            return True
        with self._entries_lock:
            here_ent = self.entries_by_key.get(here_key)
        if here_ent is None:
            return True
        uncast = [c for c in here_ent.channels if c not in here_ent.cast_channels]
        if uncast or here_ent.status != "Casteado":
            self.log_event(
                f"🛡️ Menú Escape cerrado en '{here_ent.label}' (faltan canales {uncast or here_ent.channels}) -> completando casteo antes de seguir..."
            )
            self.current_map_key = here_ent.key
            self.current_map_label = here_ent.label
            self.update_memory_badge()
            self._execute_live_map_entry(here_ent, is_retry=True)
        else:
            self.log_event(f"✅ Menú Escape cerrado en '{here_ent.label}' -> mapa ya estaba casteado, siguiendo el recorrido.")
        return True

    def run_live_board_worker(self, is_auto_repeat=False):
        auto_repeat_round = bool(is_auto_repeat)
        aborted_by_errors = False
        consecutive_aborted_rounds = 0

        try:
            while self.is_running and not self.stop_requested:
                self.round_start_time = time.time()
                self.next_cycle_timestamp = None
                self._fsr_done_this_round = set()
                self._last_town_fsr_check_ts = 0.0
                self._last_town_fsr_pending_keys = set()
                self._town_fsr_fail_until = {}
                self._watch_armed_this_round = set()
                self._guardian_no_game_streak = 0
                self._guardian_popup_streak = 0
                self._guardian_freeze_since = 0.0
                self._guardian_freeze_samples = 0
                self._guardian_last_frame = None
                round_ch_cast = 0
                if getattr(self, "_metrics", None) is not None:
                    self._metrics.record_round_start()
                    ch_start_snap = self._metrics.channels_ok
                else:
                    ch_start_snap = 0
                with self._entries_lock:
                    self._active_visited_keys = set()
                    self._active_deferred_keys = set()
                    self._current_active_key = None
                consecutive_map_errors = 0
                consecutive_channel_errors = 0
                aborted_by_errors = False
                failed_retry_queue = []
                recovered_count = 0
                still_failed_count = 0

                # Paso A: Usar Web Bridge en tiempo real (<1ms) si está disponible, si no OCR (sin borrar mapas)
                with self._entries_lock:
                    has_pending = any(e.status not in ("Casteado", "Próximo ciclo") for e in self.entries)
                bridge_fresh = (self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC)
                recent_scan = (time.time() - self.last_scan_time) <= 45.0
                if auto_repeat_round:
                    self.scan_full_web_table(preserve_done=False)
                elif bridge_fresh:
                    self.scan_full_web_table(preserve_done=has_pending)
                elif not self.entries or not has_pending:
                    self.scan_full_web_table(preserve_done=False)
                elif not recent_scan:
                    self.scan_full_web_table(preserve_done=True)
                else:
                    self._safe_ui(self.refresh_treeview)

                if self.stop_requested:
                    self._emit_stop_status()
                    break

                with self._entries_lock:
                    if not self.entries:
                        empty_round = True
                    else:
                        empty_round = False
                        for e in self.entries:
                            if e.status == "Casteado" and not any(c not in e.cast_channels for c in e.channels):
                                self._active_visited_keys.add(e.key)
                    self._last_live_merge_ts = time.time()

                if empty_round:
                    self.log_event(f"⚠️ Sin mapas disponibles para iniciar ronda #{self.round_counter}.")
                    self.set_status("⚠️ Sin mapas disponibles para recorrer.", "#FFB74D")
                else:
                    if not self.stop_requested:
                        try:
                            self.detect_game_viewport_live()
                        except Exception:
                            pass
                        self._dismiss_chat_input_if_stuck(context="round_start")
                    if not self.stop_requested:
                        self.activate_passive_skill_if_needed(reason="game_start")
                    if not self.stop_requested and self._is_familiar_recharge_due():
                        self.recharge_familiars_f7(reason="auto")

                # Paso B (Pasada 1): Ejecutar en el orden exacto de la web (actualizando cada 10–15s si hay Web Bridge)
                while not empty_round and not self.stop_requested:
                    if (
                        self._bridge_payload is not None
                        and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC
                        and (time.time() - self._last_live_merge_ts) >= 10.0
                    ):
                        self.refresh_from_bridge_live(force=True)

                    with self._entries_lock:
                        remaining_pending = [
                            e for e in self.entries
                            if e.key not in self._active_visited_keys and e.key not in self._active_deferred_keys
                        ]
                        if not remaining_pending:
                            break
                        pick_i = select_next_map_index(remaining_pending)
                        ent = remaining_pending[pick_i]
                        if pick_i > 0:
                            self.log_event(f"⚡ Prioridad Urgente: '{ent.label}' adelantado por vencimiento próximo.")
                        rest_pending = [x for j, x in enumerate(remaining_pending) if j != pick_i]
                        next_map_chs = list(rest_pending[0].channels) if rest_pending else None

                    self._check_and_finish_current_map_after_menu()
                    if self.stop_requested:
                        break
                    if getattr(self, "_pause_on_sos_cache", False) and getattr(self, "_worker_sos_active", False):
                        self.log_event("⏸ SOS web activo -> pausando recorrido automáticamente.")
                        self._request_stop("sos", "⏸ SOS web activo — recorrido en pausa.", "#FBBF24")
                        break
                    if hasattr(self, "_guardian_check_tick"):
                        self._guardian_check_tick(in_town_wait=False)
                    if self.stop_requested:
                        break

                    try:
                        outcome = self._execute_live_map_entry(ent, is_retry=False, next_map_channels=next_map_chs)
                    except Exception as map_ex:
                        if getattr(self, "_metrics", None) is not None:
                            self._metrics.record_incident("exception")
                        self.log_event(f"🚨 Excepción en mapa '{ent.label}' (Pasada 1): {type(map_ex).__name__}: {map_ex}")
                        ent.status = "Error Mapa (excepción)"
                        if not hasattr(ent, "failed_channels") or ent.failed_channels is None:
                            ent.failed_channels = set()
                        ent.failed_channels.update(int(c) for c in ent.channels)
                        with self._entries_lock:
                            self._active_visited_keys.add(ent.key)
                        self._safe_ui(self.refresh_treeview)
                        self._reset_game_screen_clean(context="map_exception")
                        self._report_error_to_discord(
                            "⚠️ Excepción aislada en mapa",
                            f"`{type(map_ex).__name__}: {map_ex}`",
                            map_label=ent.label,
                            action_taken="Pantalla reiniciada; el bot continúa al siguiente mapa.",
                            phase="Pasada 1",
                            color=0xF59E0B,
                            dedup_key=f"exc_map:{ent.key}:r1",
                        )
                        outcome = "ERROR_MAP"

                    if outcome == "STOPPED":
                        break
                    if outcome == "SKIPPED":
                        continue
                    if outcome == "RELOGGED":
                        consecutive_map_errors = 0
                        consecutive_channel_errors = 0
                        continue
                    if outcome == "OK":
                        consecutive_map_errors = 0
                        consecutive_channel_errors = 0
                        time.sleep(random.uniform(0.15, 0.25))
                    elif outcome == "ERROR_MAP":
                        if ent.key not in failed_retry_queue:
                            if ent.key in getattr(self, "_priority_watch_keys", set()):
                                failed_retry_queue.insert(0, ent.key)
                            else:
                                failed_retry_queue.append(ent.key)
                        consecutive_map_errors += 1
                        if consecutive_map_errors >= 3:
                            self.log_event("Demasiados errores seguidos de mapa (3). Deteniendo pasada.")
                            self._play_error_alarm("error")
                            self._report_error_to_discord(
                                "🚨 Pasada abortada: 3 errores seguidos de mapa",
                                getattr(self, "_last_teleport_error", "") or "Se acumularon 3 errores consecutivos de teleport.",
                                map_label=ent.label,
                                action_taken="Recuperación profunda activada.",
                                phase="Pasada 1 (Abort)",
                                cooldown_sec=0,
                            )
                            aborted_by_errors = True
                            break
                    elif outcome == "ERROR_CHANNEL":
                        if ent.key not in failed_retry_queue:
                            if ent.key in getattr(self, "_priority_watch_keys", set()):
                                failed_retry_queue.insert(0, ent.key)
                            else:
                                failed_retry_queue.append(ent.key)
                        consecutive_channel_errors += 1
                        if consecutive_channel_errors >= 3:
                            self.log_event("Demasiados errores seguidos de canal (3). Deteniendo pasada.")
                            self._play_error_alarm("error")
                            self._report_error_to_discord(
                                "🚨 Pasada abortada: 3 errores seguidos de canal",
                                getattr(self, "_last_channel_error", "") or "Se acumularon 3 errores consecutivos de cambio de canal.",
                                map_label=ent.label,
                                action_taken="Recuperación profunda activada.",
                                phase="Pasada 1 (Abort)",
                                cooldown_sec=0,
                            )
                            aborted_by_errors = True
                            break

                # Paso C (Pasada 2): Volver a los mapas/canales con error solo si quedan >= 2 min en la rotación
                if failed_retry_queue and not self.stop_requested and not aborted_by_errors:
                    can_retry, rem_sec = self._has_time_for_retry_pass()
                    if not can_retry:
                        rem_i = max(0, int(rem_sec))
                        rem_txt = f"{rem_i // 60}m {rem_i % 60:02d}s"
                        still_failed_count += len(failed_retry_queue)
                        self.log_event(
                            f"⏭️ Reintento omitido: quedan {rem_txt} en la rotación (< 2m). "
                            f"{len(failed_retry_queue)} mapa(s) con error ya fueron avisados en Discord."
                        )
                        self.set_status(
                            f"⏭️ Reintento omitido ({rem_txt} rest. < 2m) — pasando a ciudad.",
                            "#FFB74D",
                        )
                    else:
                        rem_i = max(0, int(rem_sec))
                        self.log_event(
                            f"🔁 Volviendo a {len(failed_retry_queue)} mapa(s) con error (quedan {rem_i // 60}m {rem_i % 60:02d}s en la rotación)..."
                        )
                        self.set_status(f"🔁 Reintentando {len(failed_retry_queue)} mapa(s) con error antes de terminar...", "#FFB74D")
                        retry_consec_map_errors = 0
                        retry_consec_ch_errors = 0
                        for idx_r, rkey in enumerate(failed_retry_queue):
                            if self.stop_requested:
                                break
                            can_retry_now, rem_now = self._has_time_for_retry_pass()
                            if not can_retry_now:
                                skipped_n = len(failed_retry_queue) - idx_r
                                still_failed_count += skipped_n
                                rem_n_i = max(0, int(rem_now))
                                self.log_event(
                                    f"⏭️ Reintento detenido: quedan {rem_n_i // 60}m {rem_n_i % 60:02d}s (< 2m). "
                                    f"Se omitieron {skipped_n} mapa(s) restante(s) (ya avisados en Discord)."
                                )
                                break
                            if (
                                self._bridge_payload is not None
                                and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC
                                and (time.time() - self._last_live_merge_ts) >= 10.0
                            ):
                                self.refresh_from_bridge_live(force=True)
                            with self._entries_lock:
                                ent = self.entries_by_key.get(rkey)
                            if ent is None:
                                continue
                            self._check_and_finish_current_map_after_menu()
                            if self.stop_requested:
                                break
                            try:
                                is_retry_eff = ("error" in (ent.status or "").lower()) or bool(getattr(ent, "failed_channels", None))
                                r_outcome = self._execute_live_map_entry(ent, is_retry=is_retry_eff)
                            except Exception as map_ex:
                                if getattr(self, "_metrics", None) is not None:
                                    self._metrics.record_incident("exception")
                                self.log_event(f"🚨 Excepción en mapa '{ent.label}' (Pasada 2): {type(map_ex).__name__}: {map_ex}")
                                ent.status = "Error Mapa (excepción)"
                                if not hasattr(ent, "failed_channels") or ent.failed_channels is None:
                                    ent.failed_channels = set()
                                ent.failed_channels.update(int(c) for c in ent.channels)
                                self._safe_ui(self.refresh_treeview)
                                self._reset_game_screen_clean(context="map_exception_r2")
                                r_outcome = "ERROR_MAP"
                            if r_outcome == "STOPPED":
                                break
                            if r_outcome == "OK":
                                recovered_count += 1
                                retry_consec_map_errors = 0
                                retry_consec_ch_errors = 0
                                time.sleep(random.uniform(0.15, 0.25))
                            elif r_outcome == "ERROR_MAP":
                                still_failed_count += 1
                                retry_consec_map_errors += 1
                                if retry_consec_map_errors >= 3:
                                    self.log_event("Demasiados errores seguidos de mapa en reintento (3). Deteniendo pasada.")
                                    self._play_error_alarm("error")
                                    self._report_error_to_discord(
                                        "🚨 Pasada abortada: 3 errores de mapa en reintento",
                                        getattr(self, "_last_teleport_error", "") or "Fallaron 3 reintentos consecutivos de teleport.",
                                        map_label=ent.label,
                                        action_taken="Recuperación profunda activada.",
                                        phase="Pasada 2 (Abort)",
                                        cooldown_sec=0,
                                    )
                                    aborted_by_errors = True
                                    break
                            elif r_outcome == "ERROR_CHANNEL":
                                still_failed_count += 1
                                retry_consec_ch_errors += 1
                                if retry_consec_ch_errors >= 3:
                                    self.log_event("Demasiados errores seguidos de canal en reintento (3). Deteniendo pasada.")
                                    self._play_error_alarm("error")
                                    self._report_error_to_discord(
                                        "🚨 Pasada abortada: 3 errores de canal en reintento",
                                        getattr(self, "_last_channel_error", "") or "Fallaron 3 reintentos consecutivos de canal.",
                                        map_label=ent.label,
                                        action_taken="Recuperación profunda activada.",
                                        phase="Pasada 2 (Abort)",
                                        cooldown_sec=0,
                                    )
                                    aborted_by_errors = True
                                    break

                dur = int(time.time() - self.round_start_time)
                with self._entries_lock:
                    visited_count = len(self._active_visited_keys)
                    self._current_active_key = None
                if getattr(self, "_metrics", None) is not None:
                    round_ch_cast = max(0, int(self._metrics.channels_ok - ch_start_snap))

                if self.stop_requested:
                    self._emit_stop_status()
                    break

                if aborted_by_errors:
                    consecutive_aborted_rounds += 1
                    if getattr(self, "_metrics", None) is not None:
                        self._metrics.record_round_complete(
                            dur,
                            maps_visited=visited_count,
                            channels_cast=round_ch_cast,
                            errors=max(3, still_failed_count),
                            recovered=recovered_count,
                            aborted=True,
                            round_num=self.round_counter,
                        )
                    if self._auto_repeat_cache and consecutive_aborted_rounds < MAX_CONSECUTIVE_ABORTED_ROUNDS and not self.stop_requested:
                        self.log_event(
                            f"⚠️ Ronda #{self.round_counter} abortada por 3 errores ({consecutive_aborted_rounds}/{MAX_CONSECUTIVE_ABORTED_ROUNDS}) -> recuperación profunda y esperando próxima ronda."
                        )
                        self.set_status(
                            f"⚠️ Ronda #{self.round_counter} abortada ({consecutive_aborted_rounds}/{MAX_CONSECUTIVE_ABORTED_ROUNDS}) — recuperando...",
                            "#FFB74D",
                        )
                        self._reset_game_screen_clean(context="deep_recovery")
                        if self._return_town_cache and not self.stop_requested:
                            if self.return_to_town_key1() and not self.stop_requested:
                                self.go_to_geardock_rest_town()
                    else:
                        self.set_status("⚠️ Ronda detenida tras demasiados errores consecutivos.", "#F8312F")
                        self.log_event(
                            f"Ronda #{self.round_counter} detenida definitivamente ({consecutive_aborted_rounds}/{MAX_CONSECUTIVE_ABORTED_ROUNDS} rondas abortadas)."
                        )
                        break
                else:
                    consecutive_aborted_rounds = 0
                    if not self.stop_requested:
                        fsr_extra = self._run_end_of_round_fsr_pass()
                        if fsr_extra > 0:
                            visited_count += fsr_extra

                    if visited_count > 0 and self._return_town_cache:
                        ok_town = self.return_to_town_key1()
                        if ok_town and not self.stop_requested:
                            self.go_to_geardock_rest_town()
                        if not self.stop_requested:
                            self.check_and_activate_town_buff_f6()
                        try:
                            self.check_fsr_ready_on_screen(update_ui=True)
                        except Exception:
                            pass
                    if not self.stop_requested and self._is_familiar_recharge_due():
                        self.recharge_familiars_f7(reason="auto")
                    if visited_count > 0:
                        if getattr(self, "_metrics", None) is not None:
                            self._metrics.record_round_complete(
                                dur,
                                maps_visited=visited_count,
                                channels_cast=round_ch_cast,
                                errors=still_failed_count,
                                recovered=recovered_count,
                                aborted=False,
                                round_num=self.round_counter,
                            )
                        if self._discord_flag("_discord_send_round_summary_cache", "discord_send_round_summary_var", default=False) and getattr(self, "_metrics", None) is not None:
                            self._notify_discord(
                                f"✅ Ronda #{self.round_counter} completada",
                                f"Duración: **{dur // 60}m {dur % 60:02d}s** · Mapas: **{visited_count}** · Recuperados: **{recovered_count}** · Pendientes err: **{still_failed_count}**",
                                color=0x10B981 if still_failed_count == 0 else 0xF59E0B,
                                fields=self._metrics.format_discord_fields(),
                            )
                        if still_failed_count > 0:
                            self.set_status(
                                f"⚠️ Ronda #{self.round_counter} completada con {still_failed_count} error(es) pendiente(s) ({dur // 60}m {dur % 60:02d}s).",
                                "#FFB74D",
                            )
                            self.log_event(
                                f"Ronda #{self.round_counter} completada en {dur // 60}m {dur % 60:02d}s ({visited_count} mapas, {recovered_count} recuperado(s), {still_failed_count} con error)."
                            )
                        elif recovered_count > 0:
                            self.set_status(
                                f"✅ Ronda #{self.round_counter} completada en {dur // 60}m {dur % 60:02d}s ({visited_count} mapas · {recovered_count} recuperado(s)).",
                                "#00D26A",
                            )
                            self.log_event(
                                f"Ronda #{self.round_counter} completada en {dur // 60}m {dur % 60:02d}s ({visited_count} mapas · {recovered_count} recuperado(s))."
                            )
                        else:
                            self.set_status(f"✅ Ronda #{self.round_counter} completada en {dur // 60}m {dur % 60:02d}s ({visited_count} mapas).", "#00D26A")
                            self.log_event(f"Ronda #{self.round_counter} completada en {dur // 60}m {dur % 60:02d}s ({visited_count} mapas).")

                if getattr(self, "_stop_after_round", False):
                    self._stop_after_round = False
                    self._safe_ui(self._refresh_stop_after_round_btn)
                    self.log_event("✅ Parada limpia completada: ronda finalizada en ciudad.")
                    self.set_status("✅ Detenido limpiamente al finalizar la ronda (en ciudad).", "#34D399")
                    self._notify_discord(
                        "✅ Parada limpia completada",
                        f"Ronda #{self.round_counter} finalizada. De vuelta en ciudad y detenido.",
                        color=0x10B981,
                    )
                    break

                if not self._auto_repeat_cache:
                    break

                if self._wait_if_scheduled_pause():
                    if not self.is_running or self.stop_requested:
                        self._emit_stop_status()
                        break
                    self.round_counter += 1
                    auto_repeat_round = True
                    continue

                # Si la cuenta seleccionada está conectada al Web Bridge pero tiene 0 mapas (ej. SALUS PAUSED),
                # esperar en modo standby revisando cada ~2.5s para arrancar al instante apenas le asignen un mapa.
                if empty_round and self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC:
                    w_lbl = self._bridge_worker or self._worker_filter_cache or "Auto"
                    self.log_event(f"⏳ Cuenta '{w_lbl}' sin mapas asignados -> esperando en standby hasta que aparezcan...")
                    standby_start = time.time()
                    while self.is_running and not self.stop_requested:
                        if self._is_familiar_recharge_due():
                            self.recharge_familiars_f7(reason="auto")
                        if hasattr(self, "_guardian_check_tick"):
                            self._guardian_check_tick(in_town_wait=True)
                        if self.stop_requested:
                            break
                        self.set_status(f"⏳ Esperando mapas asignados a '{w_lbl}'...", "#94A3B8")
                        for _ in range(5):
                            if self.stop_requested:
                                break
                            time.sleep(0.5)
                        if self.stop_requested:
                            break
                        if self._bridge_payload is not None and (time.time() - self._bridge_ts) <= BRIDGE_STALE_SEC:
                            _, new_rows = parse_live_bridge_payload(self._bridge_payload, target_worker=self._worker_filter_cache)
                            if new_rows:
                                self.log_event(f"🔔 Aparecieron {len(new_rows)} mapa(s) para '{self._worker_filter_cache}' -> iniciando recorrido.")
                                break
                    if getattr(self, "_metrics", None) is not None:
                        self._metrics.record_town_wait(time.time() - standby_start)
                    if not self.is_running or self.stop_requested:
                        self._emit_stop_status()
                        break
                    self.round_counter += 1
                    auto_repeat_round = True
                    continue

                interval_sec = parse_interval_seconds(self._interval_text_cache, default_sec=510.0)
                with self._entries_lock:
                    ents_for_anchor = list(self.entries)
                anchor_ts = compute_round_anchor_ts(self.round_start_time, ents_for_anchor)
                effective_dur = max(dur, int(max(0.0, time.time() - anchor_ts)))
                effective_interval = compute_effective_cycle_interval(interval_sec, effective_dur, had_retry_pass=bool(failed_retry_queue))
                if anchor_ts < self.round_start_time - 1.0:
                    offset_s = int(round(self.round_start_time - anchor_ts))
                    self.log_event(
                        f"⏱️ Ancla de ciclo ajustada -{offset_s}s por mapas ya casteados antes de reanudar (dur. ef. {effective_dur}s)."
                    )
                if effective_interval < interval_sec - 1.0:
                    self.log_event(
                        f"⏱️ Ajuste anti-SLA: ronda duró {effective_dur}s -> próximo ciclo en {int(round(effective_interval))}s (base {int(round(interval_sec))}s)."
                    )
                self.next_cycle_timestamp = max(anchor_ts + effective_interval, time.time() + 5.0)
                town_wait_start = time.time()
                last_early_check_ts = 0.0
                alarm_30s_fired = False
                while self.is_running and not self.stop_requested:
                    if self._is_familiar_recharge_due():
                        self.recharge_familiars_f7(reason="auto")
                    if hasattr(self, "_guardian_check_tick"):
                        self._guardian_check_tick(in_town_wait=True)
                    if self.stop_requested:
                        break
                    if self._wait_if_scheduled_pause():
                        break
                    rem = int(max(0, round(self.next_cycle_timestamp - time.time())))
                    if rem <= 0:
                        break
                    now_tw = time.time()
                    if (now_tw - town_wait_start) >= 20.0 and (now_tw - last_early_check_ts) >= 5.0 and rem > 10:
                        last_early_check_ts = now_tw
                        try:
                            self.refresh_from_bridge_live(force=False)
                        except Exception:
                            pass
                        mt_obj = getattr(self, "_metrics", None)
                        tp_est = 6.0
                        ch_est = 5.6
                        if mt_obj is not None:
                            try:
                                if getattr(mt_obj, "tp_times", None):
                                    tp_est = max(2.5, sum(mt_obj.tp_times) / len(mt_obj.tp_times))
                                if getattr(mt_obj, "channel_times", None):
                                    ch_est = max(2.5, sum(mt_obj.channel_times) / len(mt_obj.channel_times))
                            except Exception:
                                pass
                        with self._entries_lock:
                            ents_snap = list(self.entries)
                        go_early, early_reason = should_start_round_early(
                            ents_snap, rem, avg_tp_sec=tp_est, avg_ch_sec=ch_est, now_ts=now_tw
                        )
                        if go_early:
                            self.log_event(f"⚡ Arranque anticipado en ciudad: {early_reason} -> iniciando ronda ahora.")
                            self.set_status("⚡ Arranque anticipado por mapas/canales nuevos...", "#34D399")
                            break
                    self._check_and_handle_town_fsr(rem_sec=rem)
                    if self.stop_requested:
                        break
                    rem = int(max(0, round(self.next_cycle_timestamp - time.time())))
                    if rem <= 0:
                        break
                    if rem <= 30 and not alarm_30s_fired:
                        alarm_30s_fired = True
                        self._play_30s_warning_alarm()
                        self.log_event(f"⏰ Alarma 30s: próximo recorrido (#{self.round_counter + 1}) en {rem}s.")
                    if rem <= 30:
                        self.set_status(f"⏰ ¡Atención! Próxima ronda en {rem:02d}s...", "#FBBF24")
                    else:
                        self.set_status(f"🔄 Próxima ronda en vivo en {rem // 60:02d}:{rem % 60:02d}...", "#00E5FF")
                    time.sleep(0.5)
                if getattr(self, "_metrics", None) is not None:
                    self._metrics.record_town_wait(time.time() - town_wait_start)

                if not self.is_running or self.stop_requested:
                    self._emit_stop_status()
                    break

                self._play_round_start_alarm()
                self.round_counter += 1
                self.log_event(f"🔔 Alarma inicio: comenzando ronda #{self.round_counter} automáticamente.")
                self.set_status(f"🔔 ¡Iniciando ronda #{self.round_counter} ahora!", "#34D399")
                auto_repeat_round = True
        except Exception as ex:
            self.set_status(f"Error: {ex}", "#F8312F")
            self.log_event(f"Excepción en ronda #{self.round_counter}: {ex}")
            self._report_error_to_discord(
                "🚨 Excepción inesperada en el bot",
                f"`{type(ex).__name__}: {ex}`",
                map_label=getattr(self, "current_map_label", "") or "Desconocido",
                action_taken="Ronda interrumpida para evitar acciones erróneas.",
                phase="Excepción Runtime",
                force=self._discord_flag("_discord_alert_errors_cache", "discord_alert_errors_var", default=True),
                cooldown_sec=0,
            )
        finally:
            self._unlock_mouse()
            self.is_running = False
            self._safe_ui(lambda: self._set_run_button_state(False))


def _report_startup_crash(exc_text):
    """Guarda el traceback en startup_crash.log y muestra aviso nativo en modo --windowed."""
    import tempfile
    candidates = [
        os.path.join(DATA_DIR, "startup_crash.log"),
        os.path.join(tempfile.gettempdir(), "soni3laws_startup_crash.log"),
    ]
    saved_path = ""
    for p in candidates:
        try:
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Soni3Laws v{APP_VERSION}\n{exc_text}\n")
            saved_path = p
            break
        except Exception:
            pass
    try:
        if hasattr(ctypes, "windll"):
            detail = exc_text.strip().splitlines()[-1][:220] if exc_text.strip() else "Error desconocido"
            msg = f"No se pudo iniciar Soni3Laws.\n\n{detail}"
            if saved_path:
                msg += f"\n\nRegistro guardado en:\n{saved_path}"
            ctypes.windll.user32.MessageBoxW(0, msg, "Error al iniciar Soni3Laws", 0x10)
    except Exception:
        pass


if __name__ == "__main__":
    import traceback
    try:
        _enable_windows_dpi_awareness()
        root = tk.Tk()
        if license_manager is not None and license_manager.is_license_required():
            _lic = license_manager.check_local_license(DATA_DIR)
            if not _lic.get("valid"):
                root.withdraw()
                _act = license_manager.show_license_activation_dialog(
                    root, DATA_DIR, app_version=APP_VERSION, allow_cancel=False, logo_png=APP_LOGO_PNG
                )
                if not (_act and _act.get("valid")):
                    try:
                        root.destroy()
                    except Exception:
                        pass
                    sys.exit(0)
                root.deiconify()
        app = MapleCastLiveBoardApp(root)
        try:
            root.update_idletasks()
            root.deiconify()
            root.lift()
        except Exception:
            pass
        root.mainloop()
    except SystemExit:
        raise
    except Exception:
        _report_startup_crash(traceback.format_exc())
        sys.exit(1)
