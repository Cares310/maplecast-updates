"""
Cliente Firebase Cloud Hub (Firestore + Firebase Auth REST) puro en Python.
No requiere instalar nada extra en CocoaPC: solo usa `requests` (y `PIL` opcional
para comprimir capturas de error a JPEG <= 85 KB).

Envía eventos y heartbeats en un hilo secundario con cola offline persistente
(`firebase_outbox.jsonl`), sin bloquear nunca el bucle de casteo.
"""

import base64
import io
import json
import os
import re
import threading
import time

try:
    import requests
except Exception:
    requests = None

try:
    from PIL import Image
except Exception:
    Image = None

DEFAULT_FIREBASE_PROJECT_ID = "carlos-binance-bot"
DEFAULT_FIREBASE_API_KEY = "AIzaSyBTeZ5VuXSVYIDwClaRWRug1GhSAW57AEM"

COL_PCS = "s3l_pcs"
COL_APP_EVENTS = "s3l_app_events"

MAX_OUTBOX_BYTES = 4_000_000
MAX_OUTBOX_LINES = 3000
MAX_BATCH_SIZE = 15
MAX_SCREENSHOT_BYTES = 85_000
MAX_SCREENSHOT_DATA_URL_LEN = 155_000


def _sanitize_doc_id(raw, fallback="pc"):
    s = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw or "").strip())
    s = re.sub(r"_+", "_", s).strip("_")[:100]
    return s or fallback


def _to_firestore_value(v):
    """Convierte tipos Python a valores Firestore REST API."""
    if v is None:
        return {"nullValue": None}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return {"doubleValue": 0.0}
        return {"doubleValue": v}
    if isinstance(v, str):
        return {"stringValue": v}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [_to_firestore_value(x) for x in v]}}
    if isinstance(v, dict):
        return {"mapValue": {"fields": {str(k): _to_firestore_value(val) for k, val in v.items()}}}
    return {"stringValue": str(v)}


def to_firestore_fields(data_dict):
    return {str(k): _to_firestore_value(v) for k, v in data_dict.items()}


def compress_screenshot_to_data_url(raw_bytes, max_width=960, max_bytes=MAX_SCREENSHOT_BYTES):
    """Comprime PNG/JPEG a JPEG data URL <= ~155k chars para guardarlo dentro de Firestore."""
    if not raw_bytes:
        return ""
    blob = bytes(raw_bytes)
    if Image is not None:
        try:
            with Image.open(io.BytesIO(blob)) as im:
                im = im.convert("RGB")
                for w_cap in (max_width, 800, 640):
                    work = im
                    if im.width > w_cap:
                        nh = max(1, int(round(im.height * (w_cap / float(im.width)))))
                        work = im.resize((w_cap, nh), Image.LANCZOS)
                    for q in (60, 48, 38, 28):
                        buf = io.BytesIO()
                        work.save(buf, format="JPEG", quality=q, optimize=True)
                        cand = buf.getvalue()
                        if len(cand) <= max_bytes:
                            url = "data:image/jpeg;base64," + base64.b64encode(cand).decode("ascii")
                            if len(url) <= MAX_SCREENSHOT_DATA_URL_LEN:
                                return url
        except Exception:
            pass
    if len(blob) <= max_bytes:
        mime = "image/png" if blob[:4] == b"\x89PNG" else "image/jpeg"
        url = f"data:{mime};base64," + base64.b64encode(blob).decode("ascii")
        if len(url) <= MAX_SCREENSHOT_DATA_URL_LEN:
            return url
    return ""


class FirebaseTelemetryClient:
    def __init__(
        self,
        outbox_path,
        pc_id,
        pc_name,
        app_version="",
        get_state_fn=None,
        project_id=DEFAULT_FIREBASE_PROJECT_ID,
        api_key=DEFAULT_FIREBASE_API_KEY,
    ):
        self.outbox_path = os.path.abspath(outbox_path)
        self.pc_id = _sanitize_doc_id(pc_id or pc_name or "pc", fallback="pc")
        self.pc_name = str(pc_name or self.pc_id).strip()[:80]
        self.app_version = str(app_version or "")[:24]
        self.get_state_fn = get_state_fn
        self.project_id = str(project_id or DEFAULT_FIREBASE_PROJECT_ID).strip()
        self.api_key = str(api_key or DEFAULT_FIREBASE_API_KEY).strip()

        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._enabled = False
        self._email = ""
        self._password = ""
        self._id_token = ""
        self._refresh_token = ""
        self._token_expires_at = 0.0
        self._thread = None
        self._last_heartbeat_ts = 0.0
        self._last_status = "Desactivado"
        self._last_error = ""
        self._backoff_sec = 3.0
        os.makedirs(os.path.dirname(self.outbox_path), exist_ok=True)

    @property
    def _firestore_base(self):
        return f"https://firestore.googleapis.com/v1/projects/{self.project_id}/databases/(default)/documents"

    def configure(self, enabled, email, password, project_id=None, api_key=None):
        em = str(email or "").strip()
        pw = str(password or "")
        en = bool(enabled and em and pw)
        with self._lock:
            creds_changed = (em != self._email or pw != self._password)
            if project_id:
                self.project_id = str(project_id).strip()
            if api_key:
                self.api_key = str(api_key).strip()
            self._enabled = en
            self._email = em
            self._password = pw
            self._backoff_sec = 3.0
            if creds_changed:
                self._id_token = ""
                self._refresh_token = ""
                self._token_expires_at = 0.0
            self._last_status = "Configurado" if en else "Desactivado"
        if en:
            self.start()
            self._wake.set()

    def is_enabled(self):
        with self._lock:
            return bool(self._enabled and self._email and self._password and requests is not None)

    def status_summary(self):
        with self._lock:
            return {
                "enabled": self._enabled,
                "status": self._last_status,
                "error": self._last_error,
                "project_id": self.project_id,
                "email": self._email,
            }

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._worker_loop, name="Soni3LawsCloudHub", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def _ensure_auth_token(self, timeout=8.0):
        """Obtiene o renueva el idToken JWT de Firebase Auth."""
        if requests is None:
            return ""
        now = time.time()
        with self._lock:
            if self._id_token and now < (self._token_expires_at - 300.0):
                return self._id_token
            rt = self._refresh_token
            em = self._email
            pw = self._password
            api_key = self.api_key

        if rt:
            try:
                r = requests.post(
                    f"https://securetoken.googleapis.com/v1/token?key={api_key}",
                    data={"grant_type": "refresh_token", "refresh_token": rt},
                    timeout=timeout,
                )
                if r.status_code == 200:
                    j = r.json()
                    tok = str(j.get("id_token") or "")
                    new_rt = str(j.get("refresh_token") or rt)
                    exp = int(j.get("expires_in") or 3600)
                    if tok:
                        with self._lock:
                            self._id_token = tok
                            self._refresh_token = new_rt
                            self._token_expires_at = time.time() + exp
                        return tok
            except Exception:
                pass

        if not em or not pw:
            return ""
        r = requests.post(
            f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={api_key}",
            json={"email": em, "password": pw, "returnSecureToken": True},
            timeout=timeout,
        )
        if r.status_code != 200:
            err_msg = ""
            try:
                err_msg = r.json().get("error", {}).get("message", "")
            except Exception:
                err_msg = r.text[:120]
            raise RuntimeError(f"Auth Firebase ({r.status_code}): {err_msg}")
        j = r.json()
        tok = str(j.get("idToken") or "")
        new_rt = str(j.get("refreshToken") or "")
        exp = int(j.get("expiresIn") or 3600)
        with self._lock:
            self._id_token = tok
            self._refresh_token = new_rt
            self._token_expires_at = time.time() + exp
        return tok

    def _build_pc_info(self):
        info = {
            "pc_id": self.pc_id,
            "pc_name": str(self.pc_name)[:80],
            "app_version": str(self.app_version)[:24],
            "worker": "",
            "status": "idle",
            "current_map": "",
            "current_channel": 0,
            "round_num": 0,
            "last_seen_ts": time.time(),
        }
        if callable(self.get_state_fn):
            try:
                extra = self.get_state_fn()
                if isinstance(extra, dict):
                    for k, v in extra.items():
                        if k == "pc_name" and v:
                            info["pc_name"] = str(v)[:80]
                        elif k == "current_channel":
                            try:
                                info["current_channel"] = int(v) if v not in (None, "", "None") else 0
                            except (TypeError, ValueError):
                                info["current_channel"] = 0
                        elif k == "round_num":
                            try:
                                info["round_num"] = int(v or 0)
                            except (TypeError, ValueError):
                                info["round_num"] = 0
                        elif v is not None:
                            info[k] = v
            except Exception:
                pass
        info["last_seen_ts"] = float(time.time())
        return info

    def enqueue_event(self, event_dict, screenshot_bytes=None):
        """Nunca bloquea ni lanza excepciones hacia el hilo de casteo."""
        try:
            if not isinstance(event_dict, dict) or not self.is_enabled():
                return False
            ev = {
                "pc_id": self.pc_id,
                "pc_name": str(self.pc_name)[:80],
                "worker": str(event_dict.get("worker") or "")[:48],
                "ts": float(event_dict.get("ts") or time.time()),
                "kind": str(event_dict.get("kind") or "other")[:48],
                "title": str(event_dict.get("title") or event_dict.get("kind") or "evento")[:100],
                "cause": str(event_dict.get("cause") or "")[:300],
                "solution": str(event_dict.get("solution") or "")[:300],
                "map_key": re.sub(r"[^a-z0-9]", "", str(event_dict.get("map_key") or event_dict.get("map_label") or "").lower())[:80],
                "map_label": str(event_dict.get("map_label") or "")[:80],
                "channel": "" if event_dict.get("channel") is None else str(event_dict.get("channel")).strip()[:16],
                "duration_sec": float(event_dict.get("duration_sec") or 0.0),
                "ok": bool(event_dict.get("ok", False)),
                "resolved": bool(event_dict.get("resolved", False)),
                "app_version": str(self.app_version)[:24],
            }
            if screenshot_bytes:
                data_url = compress_screenshot_to_data_url(screenshot_bytes)
                if data_url:
                    ev["screenshot_data_url"] = data_url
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
        """Sube heartbeat en s3l_pcs + hasta MAX_BATCH_SIZE eventos en s3l_app_events."""
        if not self.is_enabled():
            return False
        raw_lines = self._read_outbox_lines()
        batch_lines = raw_lines[:MAX_BATCH_SIZE]
        now = time.time()
        need_hb = (now - self._last_heartbeat_ts) >= 25.0
        if not batch_lines and not need_hb:
            return True
        try:
            tok = self._ensure_auth_token()
            if not tok:
                return False
            headers = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
            pc_info = self._build_pc_info()
            if need_hb or batch_lines:
                r_pc = requests.patch(
                    f"{self._firestore_base}/{COL_PCS}/{self.pc_id}",
                    json={"fields": to_firestore_fields(pc_info)},
                    headers=headers,
                    timeout=8.0,
                )
                if r_pc.status_code not in (200, 201):
                    with self._lock:
                        self._last_status = f"Error Firestore {r_pc.status_code}"
                        self._last_error = r_pc.text[:160]
                    return False
                self._last_heartbeat_ts = time.time()

            sent_count = 0
            for ln in batch_lines:
                try:
                    ev = json.loads(ln)
                    if not isinstance(ev, dict):
                        sent_count += 1
                        continue
                except Exception:
                    sent_count += 1
                    continue
                if not ev.get("worker") and pc_info.get("worker"):
                    ev["worker"] = str(pc_info["worker"])[:48]
                r_ev = requests.post(
                    f"{self._firestore_base}/{COL_APP_EVENTS}",
                    json={"fields": to_firestore_fields(ev)},
                    headers=headers,
                    timeout=8.0,
                )
                if r_ev.status_code in (200, 201):
                    sent_count += 1
                else:
                    with self._lock:
                        self._last_status = f"Error evento {r_ev.status_code}"
                        self._last_error = r_ev.text[:160]
                    break

            if sent_count > 0:
                cur_lines = self._read_outbox_lines()
                self._write_outbox_lines(cur_lines[sent_count:])
            if sent_count == len(batch_lines):
                with self._lock:
                    self._last_status = "En línea (Firebase)"
                    self._last_error = ""
                    self._backoff_sec = 3.0
                return True
            return False
        except Exception as exc:
            with self._lock:
                self._last_status = "Sin conexión"
                self._last_error = str(exc)[:160]
            return False

    def _worker_loop(self):
        while not self._stop.is_set():
            if self.is_enabled():
                ok = self.flush_once()
                if not ok:
                    with self._lock:
                        wait_s = min(45.0, self._backoff_sec)
                        self._backoff_sec = min(45.0, self._backoff_sec * 1.7)
                else:
                    wait_s = 0.6 if self._read_outbox_lines() else 5.0
            else:
                wait_s = 5.0
            self._wake.wait(timeout=wait_s)
            self._wake.clear()

    @staticmethod
    def test_connection(
        email,
        password,
        project_id=DEFAULT_FIREBASE_PROJECT_ID,
        api_key=DEFAULT_FIREBASE_API_KEY,
        timeout=8.0,
    ):
        if requests is None:
            return (False, "Falta la librería requests.")
        em = str(email or "").strip()
        pw = str(password or "")
        if not em or not pw:
            return (False, "Ingresa el correo y contraseña de tu Cloud Hub.")
        try:
            r = requests.post(
                f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={api_key}",
                json={"email": em, "password": pw, "returnSecureToken": True},
                timeout=timeout,
            )
            if r.status_code != 200:
                msg = ""
                try:
                    msg = r.json().get("error", {}).get("message", "")
                except Exception:
                    msg = r.text[:120]
                return (False, f"Error de acceso ({r.status_code}): {msg}")
            tok = r.json().get("idToken", "")
            r_fs = requests.get(
                f"https://firestore.googleapis.com/v1/projects/{project_id}/databases/(default)/documents/{COL_PCS}?pageSize=1",
                headers={"Authorization": f"Bearer {tok}"},
                timeout=timeout,
            )
            if r_fs.status_code == 200:
                return (True, f"Conectado a Firebase ({project_id})")
            return (False, f"Auth OK, pero Firestore devolvió HTTP {r_fs.status_code}: {r_fs.text[:120]}")
        except Exception as exc:
            return (False, f"No se pudo conectar: {exc}")
