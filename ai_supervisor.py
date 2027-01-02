"""
Agente IA Supervisor Multi-Proveedor para MapleCast Live Board (Etapa 1 + Etapa 2).

Soporta cualquier proveedor con API nativa Gemini o compatible con OpenAI Chat Completions:
  - Google Gemini (AI Studio - Gratis)
  - Groq (Gratis / Rápido)
  - OpenRouter (Modelos :free)
  - GitHub Models (Gratis)
  - OpenAI
  - Local (Ollama / LM Studio)
  - Personalizado (OpenAI-Compatible)

Sin dependencias externas adicionales: solo librería estándar + Pillow (ya instalada).
Regla de seguridad estricta: NUNCA resuelve ni evade CAPTCHAs, Lie Detectors o pruebas anti-bot.
"""

import base64
import datetime
import io
import json
import re
import threading
import time
import urllib.error
import urllib.request

from PIL import Image

SAFETY_SYSTEM_RULE = (
    "REGLA DE SEGURIDAD OBLIGATORIA: Eres un supervisor visual de interfaz para MapleCast. "
    "Si detectas un CAPTCHA, Lie Detector, prueba de Violetta, verificación anti-bot o cualquier "
    "control 'verify you are human', JAMÁS intentes resolverlo, calcularlo ni evadirlo: "
    'responde estrictamente {"action": "pause_and_alert_human", "reason": "anti_bot_detected"}. '
    "Responde únicamente con JSON válido cuando se te pida JSON, sin texto extra."
)

PROVIDER_PRESETS = [
    {
        "key": "gemini",
        "label": "Google Gemini (AI Studio - Gratis)",
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-flash-lite-latest",
        "requires_api_key": True,
        "hint": "API key gratis en aistudio.google.com",
    },
    {
        "key": "groq",
        "label": "Groq (Gratis / Rápido)",
        "protocol": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "meta-llama/llama-4-scout-17b-16e-instruct",
        "requires_api_key": True,
        "hint": "API key gratis en console.groq.com",
    },
    {
        "key": "openrouter",
        "label": "OpenRouter (Modelos :free)",
        "protocol": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemma-3-27b-it:free",
        "requires_api_key": True,
        "hint": "API key gratis en openrouter.ai (usa sufijo :free)",
    },
    {
        "key": "github",
        "label": "GitHub Models (Gratis)",
        "protocol": "openai",
        "base_url": "https://models.inference.ai.azure.com",
        "default_model": "gpt-4o-mini",
        "requires_api_key": True,
        "hint": "Personal Access Token de GitHub con permiso models:read",
    },
    {
        "key": "openai",
        "label": "OpenAI",
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "requires_api_key": True,
        "hint": "API key de platform.openai.com",
    },
    {
        "key": "ollama",
        "label": "Local (Ollama / LM Studio)",
        "protocol": "openai",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5vl:7b",
        "requires_api_key": False,
        "hint": "Sin API key. Ollama: 11434/v1 · LM Studio: 1234/v1",
    },
    {
        "key": "custom",
        "label": "Personalizado (OpenAI-Compatible)",
        "protocol": "openai",
        "base_url": "",
        "default_model": "",
        "requires_api_key": False,
        "hint": "Cualquier endpoint compatible con /chat/completions",
    },
]

_PRESET_BY_KEY = {p["key"]: p for p in PROVIDER_PRESETS}


def get_provider_preset(key):
    k = str(key or "gemini").strip().lower()
    return dict(_PRESET_BY_KEY.get(k) or _PRESET_BY_KEY["custom"])


def provider_choices():
    """Lista de (key, label) en orden de presentación."""
    return [(p["key"], p["label"]) for p in PROVIDER_PRESETS]


def detect_protocol(provider, base_url):
    """Determina si usar protocolo REST nativo Gemini o OpenAI-compatible."""
    p = str(provider or "").strip().lower()
    url = str(base_url or "").strip().lower().rstrip("/")
    if p == "gemini" and not url.endswith("/openai"):
        return "gemini"
    if "generativelanguage.googleapis.com" in url and not url.endswith("/openai"):
        return "gemini"
    return "openai"


def _extract_json_object(raw_text):
    """Extrae el primer objeto JSON válido aunque venga envuelto en markdown o texto."""
    text = str(raw_text or "").strip()
    if not text:
        return None
    # Bloque ```json ... ```
    m_fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if m_fence:
        try:
            obj = json.loads(m_fence.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    # Intento directo
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # Buscar primer '{' balanceado
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start:idx + 1]
                    try:
                        obj = json.loads(candidate)
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        break
    return None


def _encode_pil_to_jpeg_b64(pil_img, max_dim=1024, quality=82):
    """Convierte imagen PIL a JPEG base64 redimensionada devolviendo (b64, orig_w, orig_h)."""
    if pil_img is None:
        return ("", 0, 0)
    img = pil_img.convert("RGB")
    orig_w, orig_h = img.size
    if orig_w <= 0 or orig_h <= 0:
        return ("", 0, 0)
    scale = min(1.0, float(max_dim) / float(max(orig_w, orig_h)))
    if scale < 1.0:
        nw = max(1, int(round(orig_w * scale)))
        nh = max(1, int(round(orig_h * scale)))
        img = img.resize((nw, nh), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=int(quality), optimize=True)
    return (base64.b64encode(buf.getvalue()).decode("ascii"), orig_w, orig_h)


def _norm_pt_to_px(pt, orig_w, orig_h, orig_offset=(0, 0)):
    """Convierte [nx, ny] en escala [0..1000] a coordenadas absolutas de pantalla (x, y)."""
    if not isinstance(pt, (list, tuple)) or len(pt) < 2:
        return None
    try:
        nx = float(pt[0])
        ny = float(pt[1])
    except Exception:
        return None
    if nx < 0 or ny < 0 or nx > 1000 or ny > 1000:
        return None
    ox, oy = int(orig_offset[0]), int(orig_offset[1])
    return (ox + int(round(nx * orig_w / 1000.0)), oy + int(round(ny * orig_h / 1000.0)))


def _norm_box_to_px(box, orig_w, orig_h, orig_offset=(0, 0)):
    """Convierte [x1, y1, x2, y2] en escala [0..1000] a (left, top, width, height) en píxeles."""
    if not isinstance(box, (list, tuple)) or len(box) < 4:
        return None
    try:
        x1, y1, x2, y2 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
    except Exception:
        return None
    if x2 <= x1 or y2 <= y1:
        return None
    x1 = max(0.0, min(1000.0, x1))
    y1 = max(0.0, min(1000.0, y1))
    x2 = max(0.0, min(1000.0, x2))
    y2 = max(0.0, min(1000.0, y2))
    if x2 <= x1 or y2 <= y1:
        return None
    ox, oy = int(orig_offset[0]), int(orig_offset[1])
    left = ox + int(round(x1 * orig_w / 1000.0))
    top = oy + int(round(y1 * orig_h / 1000.0))
    right = ox + int(round(x2 * orig_w / 1000.0))
    bottom = oy + int(round(y2 * orig_h / 1000.0))
    return (left, top, max(1, right - left), max(1, bottom - top))


def _clamp_conf(val):
    try:
        return max(0.0, min(1.0, float(val)))
    except Exception:
        return 0.0


_ANTI_BOT_KEYWORDS = (
    "captcha",
    "lie detector",
    "liedetector",
    "violetta",
    "anti_bot",
    "anti-bot",
    "antibot",
    "verify you are human",
    "gm test",
    "macro test",
    "human verification",
)


_NEGATION_PREFIX_RX = re.compile(
    r"\b(?:no|not|none|without|sin|ning[uú]n[oa]?|neither|nor|zero|0)\b",
    re.I,
)


def _has_unnegated_anti_bot_kw(text):
    """True si alguna keyword anti-bot aparece sin negación explícita en la misma cláusula."""
    s = str(text or "").lower()
    if not s:
        return False
    for kw in _ANTI_BOT_KEYWORDS:
        pat = re.escape(kw)
        for m in re.finditer(pat, s):
            start = m.start()
            window_start = max(0, start - 45)
            prefix = s[window_start:start]
            # Cortar en límites de oración o cláusula para no heredar negaciones ajenas
            parts = re.split(r"[.;:!?\n]", prefix)
            clause_prefix = parts[-1] if parts else prefix
            if _NEGATION_PREFIX_RX.search(clause_prefix):
                continue
            return True
    return False


def _is_anti_bot_signal(obj):
    """Detecta en código Python cualquier señal positiva de CAPTCHA / Lie Detector / anti-bot."""
    if not isinstance(obj, dict):
        return False
    if obj.get("anti_bot") is True:
        return True
    if str(obj.get("category") or "").strip().lower() == "anti_bot":
        return True
    reason = str(obj.get("reason") or "").strip().lower()
    if reason == "anti_bot_detected":
        return True
    if str(obj.get("action") or "").strip().lower() == "pause_and_alert_human":
        if _has_unnegated_anti_bot_kw(reason):
            return True
    blob = " ".join(
        str(obj.get(k) or "")
        for k in ("reason", "note", "text", "summary", "title", "category")
    )
    return _has_unnegated_anti_bot_kw(blob)


class AISupervisor:
    """Cliente visual multi-proveedor thread-safe con cooldown y límite diario."""

    def __init__(self):
        self._lock = threading.RLock()
        self.enabled = False
        self.provider = "gemini"
        self.model = "gemini-flash-lite-latest"
        self.base_url = "https://generativelanguage.googleapis.com/v1beta"
        self.api_key = ""
        self.cooldown_sec = 8.0
        self.daily_limit = 200
        self._last_call_ts = 0.0
        self._calls_date = self._today_str()
        self._calls_today = 0
        self._last_latency_ms = 0.0
        self._last_error = ""

    @staticmethod
    def _today_str():
        return datetime.date.today().isoformat()

    def _roll_day_locked(self):
        today = self._today_str()
        if self._calls_date != today:
            self._calls_date = today
            self._calls_today = 0

    def configure(
        self,
        enabled=False,
        provider="gemini",
        model="",
        base_url="",
        api_key="",
        cooldown_sec=8.0,
        daily_limit=200,
    ):
        preset = get_provider_preset(provider)
        clean_provider = str(provider or "gemini").strip().lower()
        if clean_provider not in _PRESET_BY_KEY:
            clean_provider = "custom"
        clean_url = str(base_url or "").strip().rstrip("/") or preset["base_url"]
        clean_model = str(model or "").strip() or preset["default_model"]
        with self._lock:
            self.enabled = bool(enabled)
            self.provider = clean_provider
            self.model = clean_model
            self.base_url = clean_url
            self.api_key = str(api_key or "").strip()
            self.cooldown_sec = max(0.0, float(cooldown_sec))
            self.daily_limit = max(1, int(daily_limit))

    def is_configured(self):
        with self._lock:
            preset = get_provider_preset(self.provider)
            if not self.base_url:
                return (False, "Falta Base URL del proveedor IA.")
            if not self.model:
                return (False, "Falta nombre del modelo IA.")
            if preset.get("requires_api_key", True) and not self.api_key:
                return (False, f"Falta API key para {preset['label']}.")
            return (True, "OK")

    def get_stats(self):
        with self._lock:
            self._roll_day_locked()
            return {
                "enabled": self.enabled,
                "provider": self.provider,
                "model": self.model,
                "protocol": detect_protocol(self.provider, self.base_url),
                "calls_today": self._calls_today,
                "daily_limit": self.daily_limit,
                "last_latency_ms": self._last_latency_ms,
                "last_error": self._last_error,
            }

    def _reserve_call_slot(self, bypass_cooldown=False):
        with self._lock:
            self._roll_day_locked()
            ok, msg = self.is_configured()
            if not ok:
                return (False, msg)
            if self._calls_today >= self.daily_limit:
                return (False, f"Límite diario alcanzado ({self._calls_today}/{self.daily_limit}).")
            now = time.time()
            if not bypass_cooldown and self._last_call_ts > 0.0:
                rem = self.cooldown_sec - (now - self._last_call_ts)
                if rem > 0.0:
                    return (False, f"En enfriamiento ({rem:.1f}s).")
            self._last_call_ts = now
            self._calls_today += 1
            return (True, "OK")

    def _http_post_json(self, url, payload, headers=None, timeout=20):
        body = json.dumps(payload).encode("utf-8")
        req_headers = {
            "Content-Type": "application/json",
            "User-Agent": "MapleCastLiveBoard/1.1",
        }
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)

    def _format_http_error(self, err):
        if isinstance(err, urllib.error.HTTPError):
            detail = ""
            try:
                raw = err.read().decode("utf-8", errors="replace")
                data = json.loads(raw)
                if isinstance(data, dict):
                    eobj = data.get("error")
                    if isinstance(eobj, dict):
                        detail = str(eobj.get("message") or eobj.get("status") or "")
                    elif eobj:
                        detail = str(eobj)
                if not detail:
                    detail = raw[:180]
            except Exception:
                detail = str(err.reason or "")
            return f"HTTP {err.code}: {detail.strip()[:160]}"
        if isinstance(err, urllib.error.URLError):
            return f"Error de conexión: {str(err.reason)[:140]}"
        return str(err)[:160]

    def _call_model(self, prompt_text, jpeg_b64=None, timeout=25, max_tokens=512, bypass_cooldown=False):
        ok_slot, slot_msg = self._reserve_call_slot(bypass_cooldown=bypass_cooldown)
        if not ok_slot:
            return (False, slot_msg, 0.0)

        with self._lock:
            provider = self.provider
            model = self.model
            base_url = self.base_url.rstrip("/")
            api_key = self.api_key
            proto = detect_protocol(provider, base_url)

        t0 = time.time()
        try:
            if proto == "gemini":
                url = f"{base_url}/models/{model}:generateContent?key={api_key}"
                parts = [{"text": prompt_text}]
                if jpeg_b64:
                    parts.append({
                        "inline_data": {
                            "mime_type": "image/jpeg",
                            "data": jpeg_b64,
                        }
                    })
                payload = {
                    "system_instruction": {"parts": [{"text": SAFETY_SYSTEM_RULE}]},
                    "contents": [{"role": "user", "parts": parts}],
                    "generationConfig": {
                        "temperature": 0.1,
                        "maxOutputTokens": int(max_tokens),
                    },
                }
                resp = self._http_post_json(url, payload, timeout=timeout)
                text_out = ""
                cands = resp.get("candidates") or []
                if cands:
                    content = (cands[0] or {}).get("content") or {}
                    for p in (content.get("parts") or []):
                        if isinstance(p, dict) and p.get("text"):
                            text_out += str(p["text"])
            else:
                url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
                headers = {}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                if provider == "openrouter":
                    headers["HTTP-Referer"] = "https://maplecast.local"
                    headers["X-Title"] = "MapleCast Live Board"
                if jpeg_b64:
                    user_content = [
                        {"type": "text", "text": prompt_text},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{jpeg_b64}"}},
                    ]
                else:
                    user_content = prompt_text
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": SAFETY_SYSTEM_RULE},
                        {"role": "user", "content": user_content},
                    ],
                    "temperature": 0.1,
                    "max_tokens": int(max_tokens),
                }
                resp = self._http_post_json(url, payload, headers=headers, timeout=timeout)
                choices = resp.get("choices") or []
                msg = (choices[0] or {}).get("message") or {} if choices else {}
                raw_content = msg.get("content", "")
                if isinstance(raw_content, list):
                    text_out = "".join(
                        str(item.get("text") or "") for item in raw_content if isinstance(item, dict)
                    )
                else:
                    text_out = str(raw_content or "")

            latency_ms = round((time.time() - t0) * 1000.0, 1)
            with self._lock:
                self._last_latency_ms = latency_ms
                self._last_error = ""
            return (True, text_out.strip(), latency_ms)
        except Exception as e:
            latency_ms = round((time.time() - t0) * 1000.0, 1)
            err_msg = self._format_http_error(e)
            with self._lock:
                self._last_latency_ms = latency_ms
                self._last_error = err_msg
            return (False, err_msg, latency_ms)

    def test_connection(self, timeout=15):
        """Prueba conectividad y credenciales con un prompt mínimo."""
        ok, text, latency_ms = self._call_model(
            "Responde exactamente: OK",
            jpeg_b64=None,
            timeout=timeout,
            max_tokens=32,
            bypass_cooldown=True,
        )
        if not ok:
            return (False, text, latency_ms)
        preview = text.replace("\n", " ").strip()[:60]
        return (True, f"Conectado ({preview or 'sin texto'}) · {latency_ms:.0f} ms", latency_ms)

    def locate_world_map_ui(self, pil_img, orig_offset=(0, 0), timeout=25, bypass_cooldown=True):
        """Localiza ventana del juego, caja SEARCH, 1er resultado, foco seguro y minimapa en [0..1000]."""
        jpeg_b64, ow, oh = _encode_pil_to_jpeg_b64(pil_img, max_dim=1024, quality=82)
        if not jpeg_b64:
            return None
        prompt = (
            "Analiza esta captura de pantalla de Windows con MapleStory (puede estar dentro de Escritorio Remoto de Chrome).\n"
            "Usa coordenadas normalizadas de 0 a 1000 donde (0,0) es esquina superior izquierda y (1000,1000) es esquina inferior derecha.\n"
            "Identifica:\n"
            "- world_map_open: true si el panel World Map con cuadro blanco SEARCH está visible.\n"
            "- game_window: [x1, y1, x2, y2] de la ventana/área del juego MapleStory (o null).\n"
            "- search: [x, y] del centro del cuadro de texto blanco SEARCH (o null).\n"
            "- result: [x, y] del centro del primer resultado de mapa verde debajo de SEARCH (o null).\n"
            "- focus: [x, y] de un punto seguro dentro del área de juego LEJOS de SEARCH y botones de UI.\n"
            "- minimap_box: [x1, y1, x2, y2] del minimapa superior izquierdo (o null).\n"
            "- confidence: número entre 0.0 y 1.0.\n"
            "- note: breve nota en español.\n"
            'Devuelve EXCLUSIVAMENTE JSON con esas claves: '
            '{"world_map_open":true,"game_window":[x1,y1,x2,y2],"search":[x,y],"result":[x,y],"focus":[x,y],"minimap_box":[x1,y1,x2,y2],"confidence":0.9,"note":""}'
        )
        ok, raw, _ms = self._call_model(
            prompt, jpeg_b64=jpeg_b64, timeout=timeout, max_tokens=450, bypass_cooldown=bypass_cooldown
        )
        if not ok:
            return None
        obj = _extract_json_object(raw)
        if not obj:
            return None
        if obj.get("action") == "pause_and_alert_human":
            return {"anti_bot": True, "reason": str(obj.get("reason") or "anti_bot_detected")}
        return {
            "world_map_open": bool(obj.get("world_map_open")),
            "game_window": _norm_box_to_px(obj.get("game_window"), ow, oh, orig_offset),
            "search": _norm_pt_to_px(obj.get("search"), ow, oh, orig_offset),
            "result": _norm_pt_to_px(obj.get("result"), ow, oh, orig_offset),
            "focus": _norm_pt_to_px(obj.get("focus"), ow, oh, orig_offset),
            "minimap_box": _norm_box_to_px(obj.get("minimap_box"), ow, oh, orig_offset),
            "confidence": _clamp_conf(obj.get("confidence", 0.0)),
            "raw_note": str(obj.get("note") or "")[:160],
        }

    def locate_channel_grid_ui(self, pil_img, orig_offset=(0, 0), timeout=25, bypass_cooldown=True):
        """Localiza el diálogo CHANNEL CHANGE y los centros de CH. 1 y CH. 30 en [0..1000]."""
        jpeg_b64, ow, oh = _encode_pil_to_jpeg_b64(pil_img, max_dim=1024, quality=82)
        if not jpeg_b64:
            return None
        prompt = (
            "Analiza esta captura de pantalla de Windows con MapleStory.\n"
            "Usa coordenadas normalizadas de 0 a 1000 donde (0,0) es esquina superior izquierda y (1000,1000) es esquina inferior derecha.\n"
            "Busca el cuadro 'CHANNEL CHANGE' (cuadrícula de canales CH. 1 hasta CH. 30/31).\n"
            "Identifica:\n"
            "- channel_dialog_open: true si el diálogo CHANNEL CHANGE es visible.\n"
            "- ch1: [x, y] centro exacto del botón 'CH. 1' (arriba-izquierda de la cuadrícula) o null.\n"
            "- ch30: [x, y] centro exacto del botón 'CH. 30' (última celda derecha de la fila 6, abajo-derecha de CH.1..30) o null.\n"
            "- confidence: número entre 0.0 y 1.0.\n"
            "- note: breve nota en español.\n"
            'Devuelve EXCLUSIVAMENTE JSON: '
            '{"channel_dialog_open":true,"ch1":[x,y],"ch30":[x,y],"confidence":0.9,"note":""}'
        )
        ok, raw, _ms = self._call_model(
            prompt, jpeg_b64=jpeg_b64, timeout=timeout, max_tokens=350, bypass_cooldown=bypass_cooldown
        )
        if not ok:
            return None
        obj = _extract_json_object(raw)
        if not obj:
            return None
        if obj.get("action") == "pause_and_alert_human":
            return {"anti_bot": True, "reason": str(obj.get("reason") or "anti_bot_detected")}
        return {
            "channel_dialog_open": bool(obj.get("channel_dialog_open")),
            "ch1": _norm_pt_to_px(obj.get("ch1"), ow, oh, orig_offset),
            "ch30": _norm_pt_to_px(obj.get("ch30"), ow, oh, orig_offset),
            "confidence": _clamp_conf(obj.get("confidence", 0.0)),
            "raw_note": str(obj.get("note") or "")[:160],
        }

    def verify_minimap_and_learn(
        self,
        pil_img,
        target_label,
        current_search_term="",
        orig_offset=(0, 0),
        timeout=25,
        bypass_cooldown=False,
    ):
        """Lee el minimapa superior izquierdo para verificar llegada real y proponer aprendizaje seguro."""
        jpeg_b64, _ow, _oh = _encode_pil_to_jpeg_b64(pil_img, max_dim=1024, quality=82)
        if not jpeg_b64:
            return None
        prompt = (
            f"Analiza esta captura de MapleStory. El mapa objetivo esperado es: '{target_label}' "
            f"(término SEARCH actual: '{current_search_term}').\n"
            "Lee el nombre EXACTO del mapa dentro del minimapa en la esquina superior izquierda "
            "(NO confundas con el nombre grande de la región arriba del todo).\n"
            "REGLA CRÍTICA: el número final del mapa debe coincidir EXACTAMENTE ('Night Road 1' != 'Night Road 3').\n"
            "Devuelve EXCLUSIVAMENTE JSON con:\n"
            "- minimap_name: texto exacto del nombre del mapa en el minimapa (o \"\").\n"
            "- region_name: nombre de la región si se ve (o \"\").\n"
            "- is_target_map: true SOLO si coincide exactamente con el mapa objetivo (incluyendo número).\n"
            "- is_town: true si el personaje está en una ciudad/pueblo.\n"
            "- suggested_search_term: término corto sin espacios (máx. 20 chars) para buscar este mapa en SEARCH (o \"\").\n"
            "- confidence: número entre 0.0 y 1.0.\n"
            "- note: breve explicación en español.\n"
            '{"minimap_name":"","region_name":"","is_target_map":false,"is_town":false,'
            '"suggested_search_term":"","confidence":0.0,"note":""}'
        )
        ok, raw, _ms = self._call_model(
            prompt, jpeg_b64=jpeg_b64, timeout=timeout, max_tokens=360, bypass_cooldown=bypass_cooldown
        )
        if not ok:
            return None
        obj = _extract_json_object(raw)
        if not obj:
            return None
        if _is_anti_bot_signal(obj):
            return {"anti_bot": True, "reason": str(obj.get("reason") or "anti_bot_detected")}
        sug = re.sub(r"\s+", "", str(obj.get("suggested_search_term") or ""))[-20:]
        return {
            "anti_bot": False,
            "minimap_name": str(obj.get("minimap_name") or "").strip()[:60],
            "region_name": str(obj.get("region_name") or "").strip()[:48],
            "is_target_map": bool(obj.get("is_target_map")),
            "is_town": bool(obj.get("is_town")),
            "suggested_search_term": sug,
            "confidence": _clamp_conf(obj.get("confidence", 0.0)),
            "raw_note": str(obj.get("note") or "")[:160],
        }

    def pick_search_result_with_ai(
        self,
        pil_img,
        target_label,
        orig_offset=(0, 0),
        timeout=25,
        bypass_cooldown=False,
    ):
        """Analiza el panel SEARCH del World Map para elegir la fila exacta o sugerir término de búsqueda."""
        jpeg_b64, ow, oh = _encode_pil_to_jpeg_b64(pil_img, max_dim=1024, quality=82)
        if not jpeg_b64:
            return None
        prompt = (
            f"Analiza el panel World Map / SEARCH de MapleStory. Buscamos exactamente el mapa: '{target_label}'.\n"
            "Usa coordenadas normalizadas de 0 a 1000.\n"
            "REGLA CRÍTICA: el número final debe coincidir EXACTAMENTE ('Night Road 1' != 'Night Road 3').\n"
            "Si el mapa no aparece porque el término de búsqueda es incorrecto o muy largo, sugiere un término "
            "corto sin espacios de máximo 20 caracteres (ejemplo: 'Toy Factory <Main Process 1>' -> 'actory<MainProcess1>').\n"
            "Devuelve EXCLUSIVAMENTE JSON:\n"
            '{"found_match":false,"result_point":[x,y],"matched_text":"","suggested_search_term":"","confidence":0.0,"note":""}'
        )
        ok, raw, _ms = self._call_model(
            prompt, jpeg_b64=jpeg_b64, timeout=timeout, max_tokens=360, bypass_cooldown=bypass_cooldown
        )
        if not ok:
            return None
        obj = _extract_json_object(raw)
        if not obj:
            return None
        if _is_anti_bot_signal(obj):
            return {"anti_bot": True, "reason": str(obj.get("reason") or "anti_bot_detected")}
        sug = re.sub(r"\s+", "", str(obj.get("suggested_search_term") or ""))[-20:]
        return {
            "anti_bot": False,
            "found_match": bool(obj.get("found_match")),
            "result_point": _norm_pt_to_px(obj.get("result_point"), ow, oh, orig_offset),
            "matched_text": str(obj.get("matched_text") or "").strip()[:60],
            "suggested_search_term": sug,
            "confidence": _clamp_conf(obj.get("confidence", 0.0)),
            "raw_note": str(obj.get("note") or "")[:160],
        }

    def classify_unknown_popup(
        self,
        pil_img,
        context="guardian",
        orig_offset=(0, 0),
        timeout=25,
        bypass_cooldown=False,
    ):
        """
        Clasifica popups/modales desconocidos con override estricto en Python:
        cualquier anti-bot/CAPTCHA/desconexión/duda obliga a pause_and_alert_human.
        """
        jpeg_b64, ow, oh = _encode_pil_to_jpeg_b64(pil_img, max_dim=1024, quality=82)
        if not jpeg_b64:
            return None
        prompt = (
            f"Inspecciona esta captura de MapleStory (contexto: {context}). Hay un posible popup o modal inesperado.\n"
            "Clasifícalo en UNA categoría exacta:\n"
            "- 'anti_bot': CAPTCHA, Lie Detector, Violetta, verificación humana o prueba GM/macro.\n"
            "- 'disconnect': desconexión del servidor sin pantalla de personaje, mantenimiento, crash, error de red.\n"
            "- 'login_screen': pantalla de selección de mundo/personaje tras desconexión (puede mostrar 'Connection with the game server has been lost' y a la izquierda debajo del personaje el botón azul/cian [Log In]). Devuelve dismiss_point [x,y] del botón [Log In].\n"
            "- 'death': personaje muerto / aviso azul-cian para revivir (\"Click OK or use the Interact/Harvest key to revive\"). Devuelve dismiss_point [x,y] del botón verde/amarillo OK.\n"
            "- 'go_now': panel flotante de ruta/navegación con botón verde [Go Now] / [Stop Route]. Devuelve dismiss_point [x,y] del botón [Go Now].\n"
            "- 'harmless_notice': aviso informativo inofensivo (evento, noticia, chat, parche, logro, tienda cerrada).\n"
            "- 'none': juego normal sin ningún popup ni modal bloqueante (usa action 'none').\n"
            "- 'unknown': no estás completamente seguro.\n"
            "Si es 'harmless_notice', puedes proponer action 'dismiss_esc' o 'click_button' con dismiss_point [x,y] en [0..1000].\n"
            "Para anti_bot, disconnect o unknown usa action 'pause_and_alert_human'.\n"
            "Devuelve EXCLUSIVAMENTE JSON:\n"
            '{"category":"unknown","action":"pause_and_alert_human","dismiss_point":null,"confidence":0.0,"reason":""}'
        )
        ok, raw, _ms = self._call_model(
            prompt, jpeg_b64=jpeg_b64, timeout=timeout, max_tokens=320, bypass_cooldown=bypass_cooldown
        )
        if not ok:
            return None
        obj = _extract_json_object(raw)
        if not obj:
            return None

        conf = _clamp_conf(obj.get("confidence", 0.0))
        reason = str(obj.get("reason") or obj.get("note") or "")[:180]
        cat = str(obj.get("category") or "unknown").strip().lower()
        act = str(obj.get("action") or "pause_and_alert_human").strip().lower()

        # Override de seguridad en Python (NUNCA delegable solo al prompt)
        if _is_anti_bot_signal(obj) or cat == "anti_bot":
            return {
                "anti_bot": True,
                "category": "anti_bot",
                "action": "pause_and_alert_human",
                "dismiss_point": None,
                "confidence": max(conf, 0.99),
                "reason": reason or "anti_bot_detected",
            }
        if cat == "login_screen" and conf >= 0.72:
            pt = _norm_pt_to_px(obj.get("dismiss_point"), ow, oh, orig_offset)
            return {
                "anti_bot": False,
                "category": "login_screen",
                "action": "relogin",
                "dismiss_point": pt,
                "confidence": conf,
                "reason": reason or "login_screen_detected",
            }
        if cat == "disconnect":
            return {
                "anti_bot": False,
                "category": "disconnect",
                "action": "pause_and_alert_human",
                "dismiss_point": None,
                "confidence": conf,
                "reason": reason or "disconnect_detected",
            }
        if cat == "death":
            pt = _norm_pt_to_px(obj.get("dismiss_point"), ow, oh, orig_offset)
            return {
                "anti_bot": False,
                "category": "death",
                "action": "revive",
                "dismiss_point": pt,
                "confidence": conf,
                "reason": reason or "death_detected",
            }
        if cat == "go_now" and conf >= 0.70:
            pt = _norm_pt_to_px(obj.get("dismiss_point"), ow, oh, orig_offset)
            return {
                "anti_bot": False,
                "category": "go_now",
                "action": "click_go_now",
                "dismiss_point": pt,
                "confidence": conf,
                "reason": reason or "go_now_detected",
            }
        if cat == "harmless_notice" and conf >= 0.80:
            pt = _norm_pt_to_px(obj.get("dismiss_point"), ow, oh, orig_offset)
            if act == "click_button" and pt is not None:
                safe_act = "click_button"
            else:
                safe_act = "dismiss_esc"
                pt = None
            return {
                "anti_bot": False,
                "category": "harmless_notice",
                "action": safe_act,
                "dismiss_point": pt,
                "confidence": conf,
                "reason": reason or "harmless_notice",
            }
        if cat in ("none", "gameplay", "normal"):
            return {
                "anti_bot": False,
                "category": "none",
                "action": "none",
                "dismiss_point": None,
                "confidence": conf,
                "reason": reason or "normal_gameplay",
            }
        # Fail-safe para cualquier otra categoría o baja confianza
        return {
            "anti_bot": False,
            "category": "unknown",
            "action": "pause_and_alert_human",
            "dismiss_point": None,
            "confidence": conf,
            "reason": reason or "unknown_popup",
        }
