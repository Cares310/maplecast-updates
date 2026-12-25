"""
Agente de Voz Bidireccional para MapleCast Live Board (Etapa 4).

- Síntesis neuronal en español (edge-tts, thread-safe con loop asyncio aislado).
- Transcripción STT multi-proveedor (Groq Whisper / Gemini Audio / OpenAI Whisper).
- Router de intenciones con whitelist estricta: SOLO ejecuta acciones de MapleCast.
- Bot ligero de Telegram (getUpdates / sendAudio / sendPhoto) restringido a un único Chat ID autorizado.

Sin dependencias extra fuera de stdlib + edge-tts (con fallback elegante si falta edge-tts).
"""

import asyncio
import base64
import ctypes
import json
import os
import re
import tempfile
import threading
import urllib.error
import urllib.request
import uuid

try:
    import edge_tts
    EDGE_TTS_AVAILABLE = True
except Exception:
    edge_tts = None
    EDGE_TTS_AVAILABLE = False

try:
    from ai_supervisor import _extract_json_object
except Exception:
    def _extract_json_object(raw_text):
        try:
            obj = json.loads(str(raw_text or "").strip())
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None


MAX_AUDIO_DOWNLOAD_BYTES = 10 * 1024 * 1024

VOICE_PRESETS = [
    ("es-MX-DaliaNeural", "Dalia (México · Femenina)"),
    ("es-MX-JorgeNeural", "Jorge (México · Masculina)"),
    ("es-CO-SalomeNeural", "Salomé (Colombia · Femenina)"),
    ("es-ES-AlvaroNeural", "Álvaro (España · Masculina)"),
    ("es-AR-ElenaNeural", "Elena (Argentina · Femenina)"),
]

STT_PROVIDERS = [
    ("auto", "Auto (según proveedor IA)"),
    ("groq", "Groq Whisper (Gratis / Rápido)"),
    ("gemini", "Google Gemini Audio"),
    ("openai", "OpenAI Whisper"),
]

ALLOWED_VOICE_ACTIONS = frozenset({
    "status",
    "metrics",
    "screenshot",
    "pause",
    "resume",
    "autocalibrate",
    "reload_familiars",
    "return_town",
    "list_maps",
    "help",
    "reject_out_of_scope",
})

VOICE_HELP_TEXT = (
    "Puedo ayudarte con el estado de MapleCast, enviar una foto de la pantalla, "
    "leer las métricas, pausar o reanudar el recorrido, autocalibrar el juego, "
    "recargar familiares, regresar a la ciudad o decirte qué mapas están en la cola."
)

OUT_OF_SCOPE_REPLY = (
    "Solo puedo ejecutar acciones dentro de MapleCast Live Board: estado, foto, métricas, "
    "pausar, reanudar, autocalibrar, recargar familiares, volver a ciudad o listar mapas."
)


def _clean_text_for_speech(text, max_chars=600):
    """Limpia markdown, emojis pesados y URLs para una lectura natural por voz."""
    s = str(text or "")
    s = re.sub(r"https?://\S+", "enlace", s)
    s = re.sub(r"[*_`~#>]+", " ", s)
    # Mantener letras, dígitos, acentos, signos básicos de puntuación y símbolos útiles
    s = re.sub(r"[^\w\s.,:;!?¿¡%()/\-áéíóúüñÁÉÍÓÚÜÑ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_chars:
        s = s[:max_chars].rsplit(" ", 1)[0].strip() + "..."
    return s


def synthesize_speech_mp3(text, voice="es-MX-DaliaNeural", rate="+4%"):
    """Sintetiza texto a MP3 usando edge-tts en un event loop aislado (thread-safe)."""
    if not EDGE_TTS_AVAILABLE or edge_tts is None:
        raise RuntimeError("edge-tts no está instalado (pip install edge-tts).")
    clean = _clean_text_for_speech(text)
    if not clean:
        raise ValueError("Texto vacío para síntesis de voz.")
    selected_voice = str(voice or "es-MX-DaliaNeural").strip() or "es-MX-DaliaNeural"
    selected_rate = str(rate or "+4%").strip() or "+4%"

    async def _run():
        comm = edge_tts.Communicate(clean, voice=selected_voice, rate=selected_rate)
        chunks = []
        async for chunk in comm.stream():
            if isinstance(chunk, dict) and chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
        return b"".join(chunks)

    loop = asyncio.new_event_loop()
    try:
        audio = loop.run_until_complete(_run())
    finally:
        try:
            loop.close()
        except Exception:
            pass
    if not audio:
        raise RuntimeError("edge-tts devolvió audio vacío.")
    return audio


def play_mp3_bytes_windows(mp3_bytes):
    """Reproduce bytes MP3 por los altavoces en Windows usando winmm MCI (sin dependencias externas)."""
    if not mp3_bytes:
        return (False, "Audio MP3 vacío.")
    if os.name != "nt":
        return (False, "Reproducción local MCI solo disponible en Windows.")

    fd, tmp_path = tempfile.mkstemp(prefix="maplecast_voice_", suffix=".mp3")
    alias = f"mc_voice_{uuid.uuid4().hex[:10]}"
    mci = ctypes.windll.winmm.mciSendStringW
    mci_err = ctypes.windll.winmm.mciGetErrorStringW

    def _err_text(code):
        buf = ctypes.create_unicode_buffer(256)
        try:
            mci_err(int(code), buf, 256)
            return buf.value.strip() or f"error MCI {code}"
        except Exception:
            return f"error MCI {code}"

    opened = False
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(mp3_bytes)
        rc = mci(f'open "{tmp_path}" type mpegvideo alias {alias}', None, 0, None)
        if rc != 0:
            return (False, _err_text(rc))
        opened = True
        rc = mci(f"play {alias} wait", None, 0, None)
        if rc != 0:
            return (False, _err_text(rc))
        return (True, "")
    except Exception as ex:
        return (False, str(ex)[:120])
    finally:
        if opened:
            try:
                mci(f"close {alias}", None, 0, None)
            except Exception:
                pass
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def _build_multipart_form(fields=None, files=None):
    """Construye cuerpo multipart/form-data en stdlib puro."""
    boundary = f"----MapleCastVoice{uuid.uuid4().hex}"
    chunks = []
    for k, v in (fields or {}).items():
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(v).encode("utf-8"))
        chunks.append(b"\r\n")
    for field_name, filename, data_bytes, mime_type in (files or []):
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {mime_type}\r\n\r\n".encode("ascii"))
        chunks.append(bytes(data_bytes))
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return (b"".join(chunks), f"multipart/form-data; boundary={boundary}")


def _resolve_stt_config(stt_provider="auto", ai_supervisor=None, stt_api_key="", stt_base_url="", stt_model=""):
    prov = str(stt_provider or "auto").strip().lower()
    ai_prov = str(getattr(ai_supervisor, "provider", "") or "").strip().lower() if ai_supervisor else ""
    ai_key = str(getattr(ai_supervisor, "api_key", "") or "").strip() if ai_supervisor else ""
    ai_base = str(getattr(ai_supervisor, "base_url", "") or "").strip().rstrip("/") if ai_supervisor else ""
    ai_model = str(getattr(ai_supervisor, "model", "") or "").strip() if ai_supervisor else ""

    if prov == "auto":
        if ai_prov == "groq":
            prov = "groq"
        elif ai_prov == "gemini":
            prov = "gemini"
        elif ai_prov == "openai":
            prov = "openai"
        elif ai_key and stt_api_key == "":
            if "groq.com" in ai_base:
                prov = "groq"
            elif "generativelanguage.googleapis.com" in ai_base:
                prov = "gemini"
            else:
                prov = "openai"
        else:
            prov = "groq"

    api_key = str(stt_api_key or "").strip() or (ai_key if (ai_prov == prov or stt_provider == "auto") else "")
    if prov == "groq":
        return {
            "provider": "groq",
            "api_key": api_key,
            "url": str(stt_base_url or "").strip() or "https://api.groq.com/openai/v1/audio/transcriptions",
            "model": str(stt_model or "").strip() or "whisper-large-v3-turbo",
        }
    if prov == "gemini":
        base = str(stt_base_url or "").strip().rstrip("/") or (
            ai_base if "generativelanguage.googleapis.com" in ai_base and not ai_base.endswith("/openai")
            else "https://generativelanguage.googleapis.com/v1beta"
        )
        model = str(stt_model or "").strip() or (ai_model if ai_prov == "gemini" and ai_model else "gemini-flash-lite-latest")
        return {
            "provider": "gemini",
            "api_key": api_key,
            "url": f"{base}/models/{model}:generateContent?key={api_key}",
            "model": model,
        }
    if prov == "openai":
        return {
            "provider": "openai",
            "api_key": api_key,
            "url": str(stt_base_url or "").strip() or "https://api.openai.com/v1/audio/transcriptions",
            "model": str(stt_model or "").strip() or "whisper-1",
        }
    return {
        "provider": prov,
        "api_key": api_key,
        "url": str(stt_base_url or "").strip(),
        "model": str(stt_model or "").strip() or "whisper-1",
    }


def transcribe_audio_bytes(
    audio_bytes,
    filename="voice.ogg",
    mime_type="audio/ogg",
    stt_provider="auto",
    ai_supervisor=None,
    stt_api_key="",
    stt_base_url="",
    stt_model="",
    timeout=25,
):
    """Transcribe audio entrante usando Groq Whisper, Gemini Audio u OpenAI Whisper."""
    if not audio_bytes:
        return (False, "Audio vacío.")
    cfg = _resolve_stt_config(
        stt_provider=stt_provider,
        ai_supervisor=ai_supervisor,
        stt_api_key=stt_api_key,
        stt_base_url=stt_base_url,
        stt_model=stt_model,
    )
    if not cfg["api_key"] and cfg["provider"] in ("groq", "gemini", "openai"):
        return (False, f"Falta API key para STT ({cfg['provider']}).")
    if not cfg["url"]:
        return (False, "Falta URL de transcripción STT.")

    try:
        if cfg["provider"] == "gemini":
            clean_mime = str(mime_type or "audio/ogg").split(";")[0].strip() or "audio/ogg"
            payload = {
                "contents": [{
                    "role": "user",
                    "parts": [
                        {"text": "Transcribe literalmente este audio en español. Devuelve solo la transcripción, sin explicaciones."},
                        {"inline_data": {"mime_type": clean_mime, "data": base64.b64encode(bytes(audio_bytes)).decode("ascii")}},
                    ],
                }],
                "generationConfig": {"temperature": 0.0, "maxOutputTokens": 256},
            }
            req = urllib.request.Request(
                cfg["url"],
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "MapleCastLiveBoard/1.1"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            cands = data.get("candidates") or []
            parts = ((cands[0] or {}).get("content") or {}).get("parts") or [] if cands else []
            text_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
            return (bool(text_out), text_out or "No se pudo entender el audio.")

        body, ctype = _build_multipart_form(
            fields={"model": cfg["model"], "language": "es", "response_format": "json"},
            files=[("file", filename or "voice.ogg", bytes(audio_bytes), mime_type or "audio/ogg")],
        )
        headers = {"Content-Type": ctype, "User-Agent": "MapleCastLiveBoard/1.1"}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        req = urllib.request.Request(cfg["url"], data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        text_out = str(data.get("text") or "").strip()
        return (bool(text_out), text_out or "No se pudo entender el audio.")
    except urllib.error.HTTPError as he:
        return (False, f"STT HTTP {he.code}: {he.reason}")
    except Exception as ex:
        return (False, f"STT error: {str(ex)[:140]}")


def _normalize_intent_text(text):
    t = str(text or "").strip().lower()
    for src, dst in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ü", "u")):
        t = t.replace(src, dst)
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def parse_voice_intent(transcript, ai_supervisor=None):
    """
    Mapea una transcripción a una acción estricta dentro de ALLOWED_VOICE_ACTIONS.
    Capa 1: reglas deterministas rápidas (0 ms).
    Capa 2: IA opcional (solo si está configurada y reglas no coincidieron), validando whitelist en Python.
    """
    norm = _normalize_intent_text(transcript)
    if not norm:
        return {"action": "help", "spoken_reply": "No escuché ningún comando. " + VOICE_HELP_TEXT, "source": "fallback"}

    # Reglas explícitas anti-fuera-de-alcance (ej. CAPTCHA, shell, borrar archivos)
    if any(kw in norm for kw in ("captcha", "lie detector", "violetta", "anti bot", "shell", "cmd", "powershell", "borra archivos")):
        return {"action": "reject_out_of_scope", "spoken_reply": OUT_OF_SCOPE_REPLY, "source": "rules"}

    if any(kw in norm for kw in ("pausa", "pausar", "deten", "detener", "frena", "para el bot", "stop")):
        return {"action": "pause", "spoken_reply": "Pausando MapleCast ahora mismo.", "source": "rules"}
    if any(kw in norm for kw in ("reanuda", "reanudar", "inicia", "iniciar", "empieza", "continua", "seguir", "start", "resume")):
        return {"action": "resume", "spoken_reply": "Iniciando o reanudando el recorrido.", "source": "rules"}
    if any(kw in norm for kw in ("foto", "captura", "pantalla", "screenshot", "muestrame", "imagen")):
        return {"action": "screenshot", "spoken_reply": "Aquí tienes la captura actual de la pantalla.", "source": "rules"}
    if any(kw in norm for kw in ("metrica", "metricas", "estadistica", "estadisticas", "resumen", "cuantos mapas", "racha")):
        return {"action": "metrics", "spoken_reply": "Te leo el resumen de métricas.", "source": "rules"}
    if any(kw in norm for kw in ("autocalibra", "calibra", "calibrar", "detecta el juego", "redetecta")):
        return {"action": "autocalibrate", "spoken_reply": "Iniciando autocalibración del juego.", "source": "rules"}
    if any(kw in norm for kw in ("familiar", "familiares", "f7", "f8", "recarga familiar")):
        return {"action": "reload_familiars", "spoken_reply": "Ejecutando revisión y recarga de familiares.", "source": "rules"}
    if any(kw in norm for kw in ("ciudad", "pueblo", "town", "regresa a ciudad", "ve a ciudad")):
        return {"action": "return_town", "spoken_reply": "Regresando el personaje a la ciudad.", "source": "rules"}
    if any(kw in norm for kw in ("que mapas", "lista de mapas", "mapas en cola", "cola de mapas", "cuales mapas")):
        return {"action": "list_maps", "spoken_reply": "Estos son los mapas actuales en cola.", "source": "rules"}
    if any(kw in norm for kw in ("estado", "status", "como va", "donde esta", "en que mapa", "que canal", "que haces")):
        return {"action": "status", "spoken_reply": "Consultando el estado actual.", "source": "rules"}
    if any(kw in norm for kw in ("ayuda", "help", "que puedes hacer", "comandos")):
        return {"action": "help", "spoken_reply": VOICE_HELP_TEXT, "source": "rules"}

    # Capa 2: IA opcional para frases ambiguas (validación estricta de whitelist en Python)
    if ai_supervisor is not None and hasattr(ai_supervisor, "_call_model"):
        try:
            ok_cfg, _ = ai_supervisor.is_configured()
            if ok_cfg and getattr(ai_supervisor, "enabled", False):
                allowed_list = ", ".join(sorted(ALLOWED_VOICE_ACTIONS))
                prompt = (
                    f"El usuario dijo por voz a MapleCast Live Board: \"{transcript}\".\n"
                    f"Elige EXACTAMENTE UNA acción permitida de esta lista: [{allowed_list}].\n"
                    "Si pide cualquier cosa fuera de lo que hace MapleCast (resolver CAPTCHAs, abrir programas, ejecutar comandos del sistema, etc.), "
                    'usa obligatoriamente "reject_out_of_scope".\n'
                    'Devuelve EXCLUSIVAMENTE JSON: {"action":"...","reply":"frase corta en español"}'
                )
                ok_ai, raw, _ms = ai_supervisor._call_model(prompt, jpeg_b64=None, timeout=12, max_tokens=120, bypass_cooldown=True)
                if ok_ai:
                    obj = _extract_json_object(raw)
                    if obj:
                        act = str(obj.get("action") or "reject_out_of_scope").strip().lower()
                        if act not in ALLOWED_VOICE_ACTIONS:
                            act = "reject_out_of_scope"
                        rep = str(obj.get("reply") or "").strip()[:240]
                        if act == "reject_out_of_scope" and not rep:
                            rep = OUT_OF_SCOPE_REPLY
                        return {"action": act, "spoken_reply": rep, "source": "ai"}
        except Exception:
            pass

    return {"action": "reject_out_of_scope", "spoken_reply": OUT_OF_SCOPE_REPLY, "source": "fallback"}


class VoiceCommandDispatcher:
    """Despacha comandos de voz/texto exclusivamente dentro de ALLOWED_VOICE_ACTIONS."""

    def __init__(self, callbacks=None, ai_supervisor=None):
        self.callbacks = dict(callbacks or {})
        self.ai_supervisor = ai_supervisor

    def handle_transcript(self, transcript):
        intent = parse_voice_intent(transcript, ai_supervisor=self.ai_supervisor)
        action = intent["action"]
        if action not in ALLOWED_VOICE_ACTIONS:
            action = "reject_out_of_scope"

        image_bytes = None
        if action == "reject_out_of_scope":
            text_reply = OUT_OF_SCOPE_REPLY
            speech_text = OUT_OF_SCOPE_REPLY
        elif action == "help":
            text_reply = VOICE_HELP_TEXT
            speech_text = VOICE_HELP_TEXT
        elif action == "screenshot":
            shot_fn = self.callbacks.get("screenshot")
            if shot_fn:
                try:
                    image_bytes = shot_fn()
                except Exception:
                    image_bytes = None
            status_fn = self.callbacks.get("status")
            st_txt = status_fn() if status_fn else "Captura de pantalla actual."
            text_reply = st_txt if image_bytes else f"No se pudo capturar la pantalla. {st_txt}"
            speech_text = "Aquí tienes la captura de pantalla." if image_bytes else "No pude capturar la pantalla."
        else:
            fn = self.callbacks.get(action)
            if fn:
                try:
                    out = fn()
                    text_reply = str(out or intent["spoken_reply"] or "Listo.")
                except Exception as ex:
                    text_reply = f"No se pudo ejecutar la acción ({str(ex)[:100]})."
            else:
                text_reply = "Esa acción no está disponible en este momento."
            speech_text = _clean_text_for_speech(text_reply)

        return {
            "action": action,
            "transcript": str(transcript or ""),
            "text_reply": text_reply,
            "speech_text": speech_text,
            "image_bytes": image_bytes,
            "audio_reply_bytes": None,
        }

    def handle_audio_bytes(
        self,
        audio_bytes,
        filename="voice.ogg",
        mime_type="audio/ogg",
        stt_provider="auto",
        stt_api_key="",
        voice_name="es-MX-DaliaNeural",
        synthesize_reply=True,
    ):
        ok, text_or_err = transcribe_audio_bytes(
            audio_bytes,
            filename=filename,
            mime_type=mime_type,
            stt_provider=stt_provider,
            ai_supervisor=self.ai_supervisor,
            stt_api_key=stt_api_key,
        )
        if not ok:
            res = {
                "action": "error",
                "transcript": "",
                "text_reply": f"No pude transcribir el audio: {text_or_err}",
                "speech_text": "No pude entender tu audio. Revisa la configuración de voz.",
                "image_bytes": None,
                "audio_reply_bytes": None,
            }
        else:
            res = self.handle_transcript(text_or_err)

        if synthesize_reply and EDGE_TTS_AVAILABLE:
            try:
                res["audio_reply_bytes"] = synthesize_speech_mp3(res["speech_text"], voice=voice_name)
            except Exception:
                res["audio_reply_bytes"] = None
        return res


class TelegramVoiceBot:
    """Bot de Telegram ligero por polling REST restringido a un único Chat ID autorizado."""

    def __init__(self, dispatcher, poll_interval=3.0):
        self.dispatcher = dispatcher
        self.poll_interval = max(2.0, float(poll_interval))
        self.bot_token = ""
        self.allowed_chat_id = ""
        self.voice_name = "es-MX-DaliaNeural"
        self.stt_provider = "auto"
        self.stt_api_key = ""
        self.enabled = False
        self._stop_event = threading.Event()
        self._thread = None
        self._offset = 0
        self._initialized = False

    def is_configured(self):
        return bool(self.bot_token and self.allowed_chat_id)

    def _api_base(self):
        return f"https://api.telegram.org/bot{self.bot_token}"

    def reconfigure(
        self,
        enabled=False,
        bot_token="",
        allowed_chat_id="",
        voice_name="es-MX-DaliaNeural",
        stt_provider="auto",
        stt_api_key="",
    ):
        new_tok = str(bot_token or "").strip()
        new_cid = str(allowed_chat_id or "").strip()
        self.voice_name = str(voice_name or "es-MX-DaliaNeural").strip()
        self.stt_provider = str(stt_provider or "auto").strip().lower()
        self.stt_api_key = str(stt_api_key or "").strip()
        should_run = bool(enabled and new_tok and new_cid)

        if new_tok == self.bot_token and new_cid == self.allowed_chat_id and should_run == self.enabled:
            if should_run and (self._thread is None or not self._thread.is_alive()):
                self.start()
            return

        self.stop()
        self.bot_token = new_tok
        self.allowed_chat_id = new_cid
        self.enabled = should_run
        self._offset = 0
        self._initialized = False
        if should_run:
            self.start()

    def start(self):
        if not self.is_configured():
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.5)
        self._thread = None

    def send_text(self, text, timeout=12):
        if not self.is_configured():
            return (False, "Telegram no configurado.")
        try:
            payload = {"chat_id": self.allowed_chat_id, "text": str(text or "")[:4000]}
            req = urllib.request.Request(
                f"{self._api_base()}/sendMessage",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
                return (200 <= getattr(resp, "status", 200) < 300, "OK")
        except Exception as ex:
            return (False, str(ex)[:140])

    def send_voice_note(self, text, caption="", voice=None, audio_bytes=None, timeout=20):
        if not self.is_configured():
            return (False, "Telegram no configurado.")
        mp3 = audio_bytes
        if mp3 is None:
            try:
                mp3 = synthesize_speech_mp3(text, voice=voice or self.voice_name)
            except Exception:
                return self.send_text(caption or text)
        try:
            body, ctype = _build_multipart_form(
                fields={
                    "chat_id": self.allowed_chat_id,
                    "title": "MapleCast Agente",
                    "caption": str(caption or text or "")[:900],
                },
                files=[("audio", "maplecast_voice.mp3", mp3, "audio/mpeg")],
            )
            req = urllib.request.Request(
                f"{self._api_base()}/sendAudio",
                data=body,
                headers={"Content-Type": ctype},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
                return (200 <= getattr(resp, "status", 200) < 300, "OK")
        except Exception:
            return self.send_text(caption or text)

    def send_photo(self, image_bytes, caption="", timeout=20):
        if not self.is_configured() or not image_bytes:
            return (False, "Sin imagen o Telegram no configurado.")
        try:
            body, ctype = _build_multipart_form(
                fields={"chat_id": self.allowed_chat_id, "caption": str(caption or "")[:900]},
                files=[("photo", "screen.jpg", bytes(image_bytes), "image/jpeg")],
            )
            req = urllib.request.Request(
                f"{self._api_base()}/sendPhoto",
                data=body,
                headers={"Content-Type": ctype},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
                return (200 <= getattr(resp, "status", 200) < 300, "OK")
        except Exception as ex:
            return (False, str(ex)[:140])

    def _download_file(self, file_id, timeout=15):
        url_meta = f"{self._api_base()}/getFile?file_id={urllib.request.quote(str(file_id))}"
        with urllib.request.urlopen(url_meta, timeout=float(timeout)) as resp:
            meta = json.loads(resp.read().decode("utf-8", errors="replace"))
        fp = ((meta.get("result") or {}).get("file_path") or "").strip()
        if not fp:
            return (None, "voice.ogg")
        file_url = f"https://api.telegram.org/file/bot{self.bot_token}/{fp}"
        with urllib.request.urlopen(file_url, timeout=float(timeout)) as resp:
            raw = resp.read(MAX_AUDIO_DOWNLOAD_BYTES + 1)
        if len(raw) > MAX_AUDIO_DOWNLOAD_BYTES:
            return (None, fp.split("/")[-1])
        return (raw, fp.split("/")[-1] or "voice.ogg")

    def _fetch_updates(self, timeout=12):
        url = f"{self._api_base()}/getUpdates?limit=10&offset={int(self._offset)}"
        with urllib.request.urlopen(url, timeout=float(timeout)) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return data.get("result") or []

    def _handle_updates(self, updates):
        if not isinstance(updates, list) or not updates:
            return
        max_uid = max((int(u.get("update_id", -1)) for u in updates if isinstance(u, dict)), default=-1)
        if not self._initialized:
            self._offset = max_uid + 1 if max_uid >= 0 else 0
            self._initialized = True
            return

        for upd in updates:
            if not isinstance(upd, dict):
                continue
            uid = int(upd.get("update_id", -1))
            if uid >= self._offset:
                self._offset = uid + 1
            msg = upd.get("message") or {}
            chat_id = str((msg.get("chat") or {}).get("id") or "")
            # Seguridad estricta: ignorar por completo cualquier chat no autorizado
            if not chat_id or chat_id != str(self.allowed_chat_id):
                continue

            audio_obj = msg.get("voice") or msg.get("audio")
            if isinstance(audio_obj, dict) and audio_obj.get("file_id"):
                if int(audio_obj.get("file_size") or 0) > MAX_AUDIO_DOWNLOAD_BYTES:
                    self.send_text("El audio supera el límite de 10 MB.")
                    continue
                raw, fname = self._download_file(audio_obj["file_id"])
                if not raw:
                    self.send_text("No se pudo descargar el audio.")
                    continue
                mime = str(audio_obj.get("mime_type") or "audio/ogg")
                res = self.dispatcher.handle_audio_bytes(
                    raw,
                    filename=fname,
                    mime_type=mime,
                    stt_provider=self.stt_provider,
                    stt_api_key=self.stt_api_key,
                    voice_name=self.voice_name,
                    synthesize_reply=True,
                )
                cap = f"🎙️ \"{res['transcript']}\"\n{res['text_reply']}" if res.get("transcript") else res["text_reply"]
                if res.get("image_bytes"):
                    self.send_photo(res["image_bytes"], caption=cap[:900])
                self.send_voice_note(
                    res["speech_text"],
                    caption=cap[:900],
                    voice=self.voice_name,
                    audio_bytes=res.get("audio_reply_bytes"),
                )
                continue

            text = str(msg.get("text") or "").strip()
            if text:
                res = self.dispatcher.handle_transcript(text)
                if res.get("image_bytes"):
                    self.send_photo(res["image_bytes"], caption=res["text_reply"][:900])
                if EDGE_TTS_AVAILABLE:
                    self.send_voice_note(res["speech_text"], caption=res["text_reply"][:900], voice=self.voice_name)
                else:
                    self.send_text(res["text_reply"])

    def _poll_loop(self):
        while not self._stop_event.is_set() and self.is_configured() and self.enabled:
            try:
                upds = self._fetch_updates(timeout=12)
                self._handle_updates(upds)
            except Exception:
                pass
            self._stop_event.wait(self.poll_interval)
