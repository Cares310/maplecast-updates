"""
Puente Discord (Webhooks con capturas + Bot remoto opcional) para MapleCast Live Board v2.0.0.
Solo stdlib de Python (sin dependencias pip extra). Exclusivo para Discord.
"""

import json
import threading
import time
import urllib.error
import urllib.request
import uuid

DISCORD_API_BASE = "https://discord.com/api/v10"
USER_AGENT = "MapleCastLiveBoard/1.0.1 (MaxiV Studio)"


def is_valid_discord_webhook(url):
    u = str(url or "").strip()
    return u.startswith("https://discord.com/api/webhooks/") or u.startswith("https://discordapp.com/api/webhooks/")


def _build_multipart_payload(
    payload_dict,
    image_bytes=None,
    filename="screen.jpg",
    audio_bytes=None,
    audio_filename="maplecast_voice.mp3",
    file_bytes=None,
    file_name="soporte.zip",
    file_content_type="application/zip",
):
    """Construye cuerpo multipart/form-data válido para Discord (payload_json + imagen/audio/archivo)."""
    boundary = f"----MapleCastBoundary{uuid.uuid4().hex}"
    chunks = []
    json_bytes = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
    chunks.append(f"--{boundary}\r\n".encode("ascii"))
    chunks.append(b'Content-Disposition: form-data; name="payload_json"\r\n')
    chunks.append(b"Content-Type: application/json\r\n\r\n")
    chunks.append(json_bytes)
    chunks.append(b"\r\n")

    file_idx = 0
    if image_bytes:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="files[{file_idx}]"; filename="{filename}"\r\n'.encode("utf-8"))
        chunks.append(b"Content-Type: image/jpeg\r\n\r\n")
        chunks.append(bytes(image_bytes))
        chunks.append(b"\r\n")
        file_idx += 1

    if audio_bytes:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="files[{file_idx}]"; filename="{audio_filename}"\r\n'.encode("utf-8"))
        chunks.append(b"Content-Type: audio/mpeg\r\n\r\n")
        chunks.append(bytes(audio_bytes))
        chunks.append(b"\r\n")
        file_idx += 1

    if file_bytes:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="files[{file_idx}]"; filename="{file_name}"\r\n'.encode("utf-8"))
        chunks.append(f"Content-Type: {file_content_type}\r\n\r\n".encode("ascii"))
        chunks.append(bytes(file_bytes))
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return (b"".join(chunks), f"multipart/form-data; boundary={boundary}")


def build_discord_embed(title, description, color=0x10B981, fields=None, footer="Soni3Laws · MaxiV Studio", has_image=False):
    """Construye un embed uniforme de Discord (compartido por Webhook y Bot Token)."""
    return _build_embed(title, description, color=color, fields=fields, footer=footer, has_image=has_image)


def _build_embed(title, description, color=0x10B981, fields=None, footer="Soni3Laws · MaxiV Studio", has_image=False):
    embed = {
        "title": str(title or "Soni3Laws")[:256],
        "description": str(description or "")[:4000],
        "color": int(color),
        "footer": {"text": str(footer)[:200]},
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if fields:
        embed["fields"] = [
            {
                "name": str(f.get("name", ""))[:256],
                "value": str(f.get("value", ""))[:1024] or "-",
                "inline": bool(f.get("inline", True)),
            }
            for f in list(fields)[:25]
        ]
    if has_image:
        embed["image"] = {"url": "attachment://screen.jpg"}
    return embed


def send_discord_webhook(
    webhook_url,
    title,
    description,
    color=0x10B981,
    fields=None,
    image_bytes=None,
    audio_bytes=None,
    audio_filename="maplecast_voice.mp3",
    file_bytes=None,
    file_name="soporte.zip",
    file_content_type="application/zip",
    footer="Soni3Laws · MaxiV Studio",
    timeout=10,
):
    """Envía una alerta/embed (con captura JPEG, audio MP3 y/o archivo adjunto opcional) a un Discord Webhook."""
    url = str(webhook_url or "").strip()
    if not is_valid_discord_webhook(url):
        return (False, "URL de Webhook Discord inválida")

    embed = _build_embed(title, description, color=color, fields=fields, footer=footer, has_image=bool(image_bytes))
    payload = {"username": "Soni3Laws", "embeds": [embed]}

    try:
        if image_bytes or audio_bytes or file_bytes:
            body, ctype = _build_multipart_payload(
                payload,
                image_bytes=image_bytes,
                filename="screen.jpg",
                audio_bytes=audio_bytes,
                audio_filename=audio_filename,
                file_bytes=file_bytes,
                file_name=file_name,
                file_content_type=file_content_type,
            )
        else:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            ctype = "application/json"

        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": ctype, "User-Agent": USER_AGENT},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if 200 <= status < 300:
                return (True, f"HTTP {status}")
            return (False, f"HTTP {status}")
    except urllib.error.HTTPError as he:
        return (False, f"HTTP {he.code}: {he.reason}")
    except Exception as ex:
        return (False, str(ex))


def send_discord_channel_message(
    bot_token,
    channel_id,
    content="",
    embed=None,
    image_bytes=None,
    audio_bytes=None,
    audio_filename="maplecast_voice.mp3",
    file_bytes=None,
    file_name="soporte.zip",
    file_content_type="application/zip",
    timeout=10,
):
    """Envía un mensaje (con embed, foto JPEG, audio MP3 y/o archivo adjunto) usando Discord Bot REST API v10."""
    token = str(bot_token or "").strip()
    cid = str(channel_id or "").strip()
    if not token or not cid:
        return (False, "Token o Channel ID faltante")

    url = f"{DISCORD_API_BASE}/channels/{cid}/messages"
    payload = {}
    if content:
        payload["content"] = str(content)[:2000]
    if embed is not None:
        if image_bytes:
            embed = dict(embed)
            embed["image"] = {"url": "attachment://screen.jpg"}
        payload["embeds"] = [embed]

    headers = {"Authorization": f"Bot {token}", "User-Agent": USER_AGENT}
    try:
        if image_bytes or audio_bytes or file_bytes:
            body, ctype = _build_multipart_payload(
                payload,
                image_bytes=image_bytes,
                filename="screen.jpg",
                audio_bytes=audio_bytes,
                audio_filename=audio_filename,
                file_bytes=file_bytes,
                file_name=file_name,
                file_content_type=file_content_type,
            )
        else:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            ctype = "application/json"
        headers["Content-Type"] = ctype
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            return (200 <= status < 300, f"HTTP {status}")
    except urllib.error.HTTPError as he:
        return (False, f"HTTP {he.code}: {he.reason}")
    except Exception as ex:
        return (False, str(ex))


class DiscordRemoteBot:
    """Bot remoto ligero por polling REST v10 para controlar MapleCast desde Discord."""

    COMMANDS_HELP = (
        "**Comandos disponibles:**\n"
        "`!estado` — Estado en vivo (mapa, canal, FSR, ronda)\n"
        "`!resumen` — Tarjeta compacta multi-PC (equipo, cuenta, ronda, FSR)\n"
        "`!foto` — Captura actual del juego/pantalla\n"
        "`!chequeo` — Autodiagnóstico rápido (puente web, juego, calibración, teclas)\n"
        "`!metricas` — Métricas completas con gráfico, errores y reglas aprendidas\n"
        "`!errores` — Últimos errores detectados y soluciones aplicadas\n"
        "`!aprendizaje` — Reglas aprendidas para evitar repetir fallos\n"
        "`!actualizar` — Comprobar nueva versión (`!actualizar si` para instalar)\n"
        "`!pausar` — Detiene el bot de forma segura\n"
        "`!terminar` — Termina la ronda actual, vuelve a ciudad y se detiene\n"
        "`!reanudar` — Inicia / reanuda el recorrido\n"
        "`!ayuda` — Muestra esta lista"
    )

    def __init__(self, callbacks=None, poll_interval=5.0):
        self.callbacks = dict(callbacks or {})
        self.poll_interval = max(2.5, float(poll_interval))
        self.bot_token = ""
        self.channel_id = ""
        self._stop_event = threading.Event()
        self._thread = None
        self._last_msg_id = None
        self._initialized = False

    def is_configured(self):
        return bool(self.bot_token and self.channel_id)

    def reconfigure(self, bot_token, channel_id):
        new_tok = str(bot_token or "").strip()
        new_cid = str(channel_id or "").strip()
        if new_tok == self.bot_token and new_cid == self.channel_id:
            if self.is_configured() and (self._thread is None or not self._thread.is_alive()):
                self.start()
            return
        self.stop()
        self.bot_token = new_tok
        self.channel_id = new_cid
        self._last_msg_id = None
        self._initialized = False
        if self.is_configured():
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

    def _fetch_recent_messages(self, limit=5):
        url = f"{DISCORD_API_BASE}/channels/{self.channel_id}/messages?limit={int(limit)}"
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bot {self.bot_token}", "User-Agent": USER_AGENT},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def process_message_text(self, text):
        """Procesa un texto de comando Discord y devuelve (reply_text, include_photo)."""
        parts = str(text or "").strip().split()
        cmd = parts[0].lower() if parts else ""
        arg = " ".join(parts[1:]).strip().lower() if len(parts) > 1 else ""
        if cmd in ("!estado", "!status"):
            fn = self.callbacks.get("status")
            return (fn() if fn else "Sin datos de estado.", False)
        if cmd in ("!resumen", "!summary"):
            fn = self.callbacks.get("summary")
            return (fn() if fn else "Sin resumen disponible.", False)
        if cmd in ("!chequeo", "!diag", "!diagnostico"):
            fn = self.callbacks.get("diagnostic")
            return (fn() if fn else "Autodiagnóstico no disponible.", False)
        if cmd in ("!actualizar", "!update"):
            fn = self.callbacks.get("update")
            if not fn:
                return ("Actualizador no disponible.", False)
            try:
                return (fn(arg), False)
            except TypeError:
                return (fn(), False)
        if cmd in ("!foto", "!screen"):
            fn = self.callbacks.get("status")
            return (fn() if fn else "Captura actual:", True)
        if cmd in ("!metricas", "!stats"):
            fn = self.callbacks.get("metrics")
            return (fn() if fn else "Sin métricas disponibles.", False)
        if cmd in ("!errores", "!errors"):
            fn = self.callbacks.get("errors")
            return (fn() if fn else "Sin errores registrados.", False)
        if cmd in ("!aprendizaje", "!reglas"):
            fn = self.callbacks.get("learning")
            return (fn() if fn else "Sin reglas aprendidas aún.", False)
        if cmd in ("!pausar", "!stop"):
            fn = self.callbacks.get("pause")
            return (fn() if fn else "Pausa solicitada.", False)
        if cmd in ("!terminar", "!finronda", "!stopround"):
            fn = self.callbacks.get("stop_after_round")
            return (fn() if fn else "Parada al final de ronda solicitada.", False)
        if cmd in ("!reanudar", "!start"):
            fn = self.callbacks.get("resume")
            return (fn() if fn else "Reanudación solicitada.", False)
        if cmd in ("!ayuda", "!help"):
            return (self.COMMANDS_HELP, False)
        return (None, False)

    def _handle_messages(self, messages):
        if not isinstance(messages, list) or not messages:
            return
        # Discord devuelve más reciente primero -> ordenar ascendente por ID numérico
        valid = [m for m in messages if isinstance(m, dict) and str(m.get("id", "")).isdigit()]
        if not valid:
            return
        valid.sort(key=lambda m: int(m["id"]))

        if not self._initialized:
            self._last_msg_id = int(valid[-1]["id"])
            self._initialized = True
            return

        for msg in valid:
            mid = int(msg["id"])
            if self._last_msg_id is not None and mid <= self._last_msg_id:
                continue
            self._last_msg_id = mid
            author = msg.get("author") or {}
            if author.get("bot"):
                continue

            # Notas de voz / adjuntos de audio entrantes
            voice_cb = self.callbacks.get("voice_audio")
            attachments = msg.get("attachments") or []
            if voice_cb and isinstance(attachments, list):
                audio_att = None
                for att in attachments:
                    if not isinstance(att, dict):
                        continue
                    ct = str(att.get("content_type") or "").lower()
                    fn = str(att.get("filename") or "").lower()
                    sz = int(att.get("size") or 0)
                    is_audio = ct.startswith("audio/") or fn.endswith((".ogg", ".mp3", ".wav", ".m4a", ".webm"))
                    if is_audio and att.get("url") and sz <= 10 * 1024 * 1024:
                        audio_att = att
                        break
                if audio_att is not None:
                    try:
                        req_a = urllib.request.Request(audio_att["url"], headers={"User-Agent": USER_AGENT})
                        with urllib.request.urlopen(req_a, timeout=15) as resp_a:
                            a_bytes = resp_a.read(10 * 1024 * 1024 + 1)
                        if len(a_bytes) <= 10 * 1024 * 1024:
                            res_v = voice_cb(
                                a_bytes,
                                str(audio_att.get("filename") or "voice.ogg"),
                                str(audio_att.get("content_type") or "audio/ogg"),
                            )
                            if isinstance(res_v, dict):
                                rep_txt = str(res_v.get("text_reply") or "Listo.")
                                if res_v.get("transcript"):
                                    rep_txt = f"🎙️ *\"{res_v['transcript']}\"*\n{rep_txt}"
                                emb_v = _build_embed(
                                    "Soni3Laws Agente de Voz",
                                    rep_txt,
                                    color=0x38BDF8 if res_v.get("image_bytes") else 0x10B981,
                                    has_image=bool(res_v.get("image_bytes")),
                                )
                                send_discord_channel_message(
                                    self.bot_token,
                                    self.channel_id,
                                    embed=emb_v,
                                    image_bytes=res_v.get("image_bytes"),
                                    audio_bytes=res_v.get("audio_reply_bytes"),
                                )
                    except Exception:
                        pass
                    continue

            content = str(msg.get("content") or "").strip()
            if not content.startswith("!"):
                continue
            cmd_tok = content.lower().split()[0] if content.split() else ""
            if cmd_tok in ("!metricas", "!stats") and self.callbacks.get("metrics_rich"):
                try:
                    rich = self.callbacks["metrics_rich"]()
                    if isinstance(rich, dict):
                        img_b = rich.get("image_bytes")
                        embed = _build_embed(
                            rich.get("title") or "📊 Métricas de Soni3Laws",
                            rich.get("description") or "",
                            color=int(rich.get("color", 0x38BDF8)),
                            fields=rich.get("fields"),
                            has_image=bool(img_b),
                        )
                        send_discord_channel_message(self.bot_token, self.channel_id, embed=embed, image_bytes=img_b)
                        continue
                except Exception:
                    pass
            reply_text, want_photo = self.process_message_text(content)
            if reply_text is None:
                continue
            img_bytes = None
            if want_photo:
                shot_fn = self.callbacks.get("screenshot")
                if shot_fn:
                    try:
                        img_bytes = shot_fn()
                    except Exception:
                        img_bytes = None
            embed = _build_embed(
                "Soni3Laws",
                reply_text,
                color=0x38BDF8 if want_photo else 0x10B981,
                has_image=bool(img_bytes),
            )
            send_discord_channel_message(self.bot_token, self.channel_id, embed=embed, image_bytes=img_bytes)

    def _poll_loop(self):
        while not self._stop_event.is_set() and self.is_configured():
            try:
                msgs = self._fetch_recent_messages(limit=5)
                self._handle_messages(msgs)
            except Exception:
                pass
            self._stop_event.wait(self.poll_interval)
