"""
Soni3Laws - Utilidades de soporte, sanitización y parseo de horarios/keybinds.
Módulo cohesivo sin dependencias de UI ni de OpenCV.
"""

import json
import os
import platform
import re
import sys
import tempfile
import time
import zipfile


def _normalize_keybind(raw, default):
    val = str(raw or "").strip().lower()
    if val in ("",):
        return default
    aliases = {
        "espacio": "space",
        "spacebar": "space",
        "intro": "enter",
        "return": "enter",
        "escape": "esc",
    }
    return aliases.get(val, val)


def _sanitize_support_config(raw_cfg):
    """Enmascara tokens, webhooks y claves sensibles dejando intactos los keybinds de juego."""
    if not isinstance(raw_cfg, dict):
        return {}
    explicit_secret_keys = {
        "discord_webhook",
        "discord_bot_token",
        "discord_channel_id",
        "license_key",
        "ai_api_key",
        "telegram_bot_token",
        "telegram_chat_id",
        "voice_stt_api_key",
    }
    secret_tokens = ("token", "secret", "webhook", "password", "api_key", "apikey")
    out = {}
    for k, v in raw_cfg.items():
        kl = str(k).lower()
        is_secret = (kl in explicit_secret_keys) or any(t in kl for t in secret_tokens)
        out[k] = "[REDACTED]" if (is_secret and v not in ("", None)) else v
    return out


def build_support_bundle_zip(data_dir, output_zip_path, app_version="1.1.0", hwid="", theme="dark", cv_ok=False):
    """Empaqueta logs, diagnósticos recientes y config sanitizada en un .zip sin secretos ni licencias."""
    os.makedirs(os.path.dirname(os.path.abspath(output_zip_path)) or ".", exist_ok=True)
    added = []
    with zipfile.ZipFile(output_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        sys_info = {
            "app_version": app_version,
            "frozen": bool(getattr(sys, "frozen", False)),
            "python": sys.version.split()[0],
            "os": platform.platform(),
            "cv_available": bool(cv_ok),
            "theme": str(theme or "dark"),
            "hwid": str(hwid or ""),
            "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        zf.writestr("system_info.json", json.dumps(sys_info, indent=2, ensure_ascii=False))
        added.append("system_info.json")

        cfg_path = os.path.join(data_dir, "live_board_config.json")
        if os.path.exists(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    raw_cfg = json.load(f)
                zf.writestr(
                    "live_board_config_sanitized.json",
                    json.dumps(_sanitize_support_config(raw_cfg), indent=2, ensure_ascii=False),
                )
                added.append("live_board_config_sanitized.json")
            except Exception as e:
                zf.writestr("live_board_config_sanitized.json", json.dumps({"error": str(e)}))

        log_path = os.path.join(data_dir, "live_board.log")
        if os.path.exists(log_path):
            try:
                with open(log_path, "rb") as f:
                    data = f.read()
                if len(data) > 256000:
                    data = data[-256000:]
                zf.writestr("live_board.log", data)
                added.append("live_board.log")
            except Exception:
                pass

        for fname in ("map_route_memory.json", "metrics_history.json"):
            fpath = os.path.join(data_dir, fname)
            if os.path.exists(fpath):
                try:
                    zf.write(fpath, arcname=fname)
                    added.append(fname)
                except Exception:
                    pass

        dbg_dir = os.path.join(data_dir, "debug_cv")
        if os.path.isdir(dbg_dir):
            imgs = [
                os.path.join(dbg_dir, fn)
                for fn in os.listdir(dbg_dir)
                if fn.lower().endswith((".jpg", ".jpeg", ".png"))
            ]
            imgs.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            for img_p in imgs[:6]:
                try:
                    arc = f"debug_cv/{os.path.basename(img_p)}"
                    zf.write(img_p, arcname=arc)
                    added.append(arc)
                except Exception:
                    pass
    return added


def build_support_zip_bytes(data_dir, app_version="1.2.2", hwid="", theme="dark", cv_ok=False):
    """Genera el paquete de soporte sanitizado en memoria y devuelve (zip_bytes, filename, added_files)."""
    filename = f"soporte_soni3laws_{time.strftime('%Y%m%d_%H%M%S')}.zip"
    fd, tmp_path = tempfile.mkstemp(prefix="s3l_sup_", suffix=".zip")
    os.close(fd)
    try:
        added = build_support_bundle_zip(
            data_dir, tmp_path, app_version=app_version, hwid=hwid, theme=theme, cv_ok=cv_ok
        )
        with open(tmp_path, "rb") as f:
            zip_bytes = f.read()
        return (zip_bytes, filename, added)
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def send_support_bundle_to_discord(
    data_dir,
    pc_name="PC",
    app_version="1.2.2",
    hwid="",
    theme="dark",
    cv_ok=False,
    webhook_url="",
    bot_token="",
    channel_id="",
    note="",
):
    """Empaqueta el soporte sanitizado (.zip) y lo envía a Discord en 1 clic (Webhook o Bot Token)."""
    import discord_bridge

    wh = str(webhook_url or "").strip()
    tok = str(bot_token or "").strip()
    cid = str(channel_id or "").strip()
    if not wh and not (tok and cid):
        return (False, "Configura Webhook URL o Bot Token + Channel ID en Discord primero.", [])

    zip_bytes, filename, added = build_support_zip_bytes(
        data_dir, app_version=app_version, hwid=hwid, theme=theme, cv_ok=cv_ok
    )
    size_kb = max(1, int(round(len(zip_bytes) / 1024.0)))
    desc_lines = [
        f"Paquete de diagnóstico sanitizado adjunto (`{filename}`, **{size_kb} KB**).",
        "Webhooks, tokens, API keys y licencia fueron omitidos por seguridad.",
    ]
    if note:
        desc_lines.append(f"**Nota:** {str(note).strip()[:300]}")
    fields = [
        {"name": "💻 Equipo", "value": f"{pc_name} (v{app_version})", "inline": True},
        {"name": "🔑 HWID", "value": hwid or "N/D", "inline": True},
        {"name": "📁 Archivos", "value": ", ".join(added[:8]) or "system_info.json", "inline": False},
    ]
    title = f"📦 Reporte de soporte — {pc_name}"

    if wh and discord_bridge.is_valid_discord_webhook(wh):
        ok, detail = discord_bridge.send_discord_webhook(
            wh,
            title,
            "\n".join(desc_lines),
            color=0x38BDF8,
            fields=fields,
            file_bytes=zip_bytes,
            file_name=filename,
            file_content_type="application/zip",
        )
        return (ok, detail, added)
    if tok and cid:
        embed = discord_bridge.build_discord_embed(
            title, "\n".join(desc_lines), color=0x38BDF8, fields=fields
        )
        ok, detail = discord_bridge.send_discord_channel_message(
            tok,
            cid,
            embed=embed,
            file_bytes=zip_bytes,
            file_name=filename,
            file_content_type="application/zip",
        )
        return (ok, detail, added)
    return (False, "URL de Webhook Discord inválida.", added)


def _parse_bridge_version(source_str):
    m = re.search(r"v(\d+)(?:\.(\d+))?", str(source_str or ""), re.IGNORECASE)
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(2) or 0))


def parse_interval_seconds(raw_text, default_sec=510.0):
    """Parsea un intervalo en formato 'MM:SS' (ej. '8:30') o minutos decimales ('8.5' / '8,5' / '9')."""
    txt = str(raw_text or "").strip().replace(",", ".")
    if not txt:
        return float(default_sec)
    try:
        if ":" in txt:
            parts = txt.split(":")
            if len(parts) != 2:
                return float(default_sec)
            mins = int(parts[0].strip())
            secs = int(parts[1].strip())
            if mins < 0 or secs < 0 or secs >= 60:
                return float(default_sec)
            total = mins * 60.0 + secs
        else:
            total = float(txt) * 60.0
        if total <= 0:
            return float(default_sec)
        return float(max(15.0, min(3600.0, total)))
    except (TypeError, ValueError):
        return float(default_sec)


def parse_hhmm(raw_text):
    """Parsea una hora en formato 'HH:MM' (24h) y devuelve (hour, minute) o None."""
    txt = str(raw_text or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", txt)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return (hh, mm)


def is_time_in_pause_window(now_hm, start_hm, end_hm):
    """Indica si now_hm=(h,m) cae dentro de [start_hm, end_hm), soportando cruce de medianoche."""
    if not now_hm or not start_hm or not end_hm:
        return False
    cur = int(now_hm[0]) * 60 + int(now_hm[1])
    ini = int(start_hm[0]) * 60 + int(start_hm[1])
    fin = int(end_hm[0]) * 60 + int(end_hm[1])
    if ini == fin:
        return False
    if ini < fin:
        return ini <= cur < fin
    return cur >= ini or cur < fin
