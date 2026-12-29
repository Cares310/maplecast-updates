"""
Cliente de telemetría no bloqueante y tolerante a desconexión para Soni3Laws.
Encola eventos en memoria + disco (telemetry_outbox.jsonl) y los envía por lotes
al Soni3Laws Telemetry Hub (LAN, Tailscale o túnel HTTPS) en un hilo secundario.
"""

import base64
import json
import os
import threading
import time

try:
    import requests
except Exception:
    requests = None

MAX_OUTBOX_BYTES = 5_000_000  # 5 MB
MAX_OUTBOX_LINES = 5000
MAX_BATCH_SIZE = 30


class TelemetryClient:
    def __init__(self, outbox_path, pc_id, pc_name, app_version="", get_state_fn=None):
        self.outbox_path = os.path.abspath(outbox_path)
        self.pc_id = str(pc_id or pc_name or "pc").strip()[:80]
        self.pc_name = str(pc_name or self.pc_id).strip()[:64]
        self.app_version = str(app_version or "")[:24]
        self.get_state_fn = get_state_fn
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._enabled = False
        self._hub_url = ""
        self._hub_token = ""
        self._thread = None
        self._last_heartbeat_ts = 0.0
        self._last_status = "Desactivado"
        self._last_error = ""
        self._backoff_sec = 3.0
        os.makedirs(os.path.dirname(self.outbox_path), exist_ok=True)

    def configure(self, enabled, hub_url, hub_token):
        url = str(hub_url or "").strip().rstrip("/")
        tok = str(hub_token or "").strip()
        en = bool(enabled and url)
        with self._lock:
            self._enabled = en
            self._hub_url = url
            self._hub_token = tok
            self._backoff_sec = 3.0
            if not en:
                self._last_status = "Desactivado"
            else:
                self._last_status = "Configurado"
        if en:
            self.start()
            self._wake.set()

    def is_enabled(self):
        with self._lock:
            return bool(self._enabled and self._hub_url and requests is not None)

    def status_summary(self):
        with self._lock:
            return {"enabled": self._enabled, "status": self._last_status, "error": self._last_error, "url": self._hub_url}

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._worker_loop, name="Soni3LawsTelemetry", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def _build_pc_info(self):
        info = {
            "pc_id": self.pc_id,
            "pc_name": self.pc_name,
            "app_version": self.app_version,
            "worker": "",
            "status": "idle",
            "current_map": "",
            "current_channel": None,
            "round_num": 0,
        }
        if callable(self.get_state_fn):
            try:
                extra = self.get_state_fn()
                if isinstance(extra, dict):
                    info.update(extra)
            except Exception:
                pass
        return info

    def enqueue_event(self, event_dict, screenshot_bytes=None):
        """Nunca bloquea ni lanza excepciones hacia el hilo de casteo."""
        try:
            if not isinstance(event_dict, dict):
                return False
            ev = dict(event_dict)
            ev.setdefault("ts", time.time())
            ev.setdefault("pc_id", self.pc_id)
            ev.setdefault("pc_name", self.pc_name)
            if screenshot_bytes:
                try:
                    ev["screenshot_b64"] = base64.b64encode(bytes(screenshot_bytes)).decode("ascii")
                except Exception:
                    pass
            if not self.is_enabled():
                return False
            line = json.dumps(ev, ensure_ascii=False)
            with self._lock:
                self._append_outbox_locked(line)
            self._wake.set()
            return True
        except Exception:
            return False

    def _append_outbox_locked(self, line):
        try:
            if os.path.exists(self.outbox_path) and os.path.getsize(self.outbox_path) > MAX_OUTBOX_BYTES:
                self._trim_outbox_locked()
            with open(self.outbox_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def _trim_outbox_locked(self):
        try:
            with open(self.outbox_path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
            keep = lines[-(MAX_OUTBOX_LINES // 2):]
            with open(self.outbox_path, "w", encoding="utf-8") as f:
                f.writelines(keep)
        except Exception:
            pass

    def _read_outbox_lines(self):
        with self._lock:
            if not os.path.exists(self.outbox_path):
                return []
            try:
                with open(self.outbox_path, "r", encoding="utf-8", errors="ignore") as f:
                    return [ln.strip() for ln in f if ln.strip()]
            except Exception:
                return []

    def _write_outbox_lines(self, lines):
        with self._lock:
            try:
                if not lines:
                    if os.path.exists(self.outbox_path):
                        os.remove(self.outbox_path)
                    return
                with open(self.outbox_path, "w", encoding="utf-8") as f:
                    for ln in lines[-MAX_OUTBOX_LINES:]:
                        f.write(ln + "\n")
            except Exception:
                pass

    def flush_once(self):
        """Envía hasta MAX_BATCH_SIZE eventos (o un heartbeat si no hay cola). Devuelve True si el Hub respondió OK."""
        with self._lock:
            enabled = self._enabled
            url = self._hub_url
            token = self._hub_token
        if not enabled or not url or requests is None:
            return False

        raw_lines = self._read_outbox_lines()
        batch_lines = raw_lines[:MAX_BATCH_SIZE]
        events = []
        for ln in batch_lines:
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    events.append(obj)
            except Exception:
                continue

        now = time.time()
        if not events and (now - self._last_heartbeat_ts) < 15.0:
            return True

        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Hub-Token"] = token
        payload = {"pc": self._build_pc_info(), "events": events}
        try:
            resp = requests.post(
                f"{url}/api/telemetry/batch",
                json=payload,
                headers=headers,
                timeout=6.0,
            )
            if resp.status_code == 200:
                self._last_heartbeat_ts = time.time()
                if batch_lines:
                    # Conservar cualquier línea añadida mientras se enviaba el lote
                    cur_lines = self._read_outbox_lines()
                    remaining = cur_lines[len(batch_lines):]
                    self._write_outbox_lines(remaining)
                with self._lock:
                    self._last_status = "En línea"
                    self._last_error = ""
                    self._backoff_sec = 3.0
                return True
            with self._lock:
                self._last_status = f"Error HTTP {resp.status_code}"
                self._last_error = resp.text[:160]
            return False
        except Exception as exc:
            with self._lock:
                self._last_status = "Sin conexión"
                self._last_error = str(exc)[:160]
            return False

    def _worker_loop(self):
        while not self._stop.is_set():
            ok = False
            if self.is_enabled():
                ok = self.flush_once()
                if not ok:
                    with self._lock:
                        wait_s = min(30.0, self._backoff_sec)
                        self._backoff_sec = min(30.0, self._backoff_sec * 1.7)
                else:
                    # Si quedan más eventos en cola, vaciar rápido
                    wait_s = 0.4 if self._read_outbox_lines() else 3.0
            else:
                wait_s = 4.0
            self._wake.wait(timeout=wait_s)
            self._wake.clear()

    @staticmethod
    def test_connection(hub_url, hub_token="", timeout=5.0):
        if requests is None:
            return (False, "Falta la librería requests.")
        url = str(hub_url or "").strip().rstrip("/")
        if not url:
            return (False, "Ingresa la URL del Telemetry Hub.")
        headers = {}
        if hub_token:
            headers["X-Hub-Token"] = str(hub_token).strip()
        try:
            resp = requests.get(f"{url}/api/health", headers=headers, timeout=timeout)
            if resp.status_code == 200:
                j = resp.json()
                return (True, f"Conectado al Hub v{j.get('version', '?')} ({url})")
            return (False, f"HTTP {resp.status_code}: {resp.text[:120]}")
        except Exception as exc:
            return (False, f"No se pudo conectar: {exc}")
