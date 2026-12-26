"""
MapleCast Live Board - Gestor de Licencias (HWID + Vencimiento)
Funciona offline hoy (firma HMAC-SHA256) sin costo de servidor, y deja
un gancho opcional `ONLINE_VERIFY_URL` para revocación remota cuando
configures Cloudflare Workers / Supabase / servidor propio.
"""

import base64
import datetime
import hashlib
import hmac
import json
import os
import sys
import tkinter as tk
import urllib.error
import urllib.request
import uuid

try:
    import winreg
except Exception:
    winreg = None

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None

LICENSE_FILE = "license.key"
STATE_FILE = "license_state.json"
LICENSE_PREFIX = "MC1"

# Gancho opcional para validación/revocación online futura (vacío = solo offline)
ONLINE_VERIFY_URL = ""

# Secreto interno de firma (cambiar antes de compilar el primer .exe comercial)
_SIGNING_PARTS = (b"m2{ED8E32J=", b"5!UwwMt77G", b"L3sheyh2$T3", b"{)8L9/83d7[", b"S*2<_xMU49~g", b"&:K>17KQ}t4A")
_SIGNING_SECRET = hashlib.sha256(b"::".join(_SIGNING_PARTS)).digest()


def _b64url_encode(raw_bytes):
    return base64.urlsafe_b64encode(raw_bytes).rstrip(b"=").decode("ascii")


def _b64url_decode(b64_str):
    s = str(b64_str or "").strip()
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii"))


def get_machine_hwid():
    """Genera un identificador estable de PC con formato MC-XXXX-XXXX-XXXX."""
    guid = ""
    if winreg is not None:
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
            ) as k:
                val, _ = winreg.QueryValueEx(k, "MachineGuid")
                guid = str(val or "").strip()
        except Exception:
            guid = ""
    proc_id = os.environ.get("PROCESSOR_IDENTIFIER", "").strip()
    seed = f"{guid}|{proc_id}" if (guid or proc_id) else str(uuid.getnode())
    digest = hashlib.sha256(seed.encode("utf-8", errors="ignore")).hexdigest()[:12].upper()
    return f"MC-{digest[0:4]}-{digest[4:8]}-{digest[8:12]}"


def sign_license(user, hwid, exp, plan="standard", iat=None):
    """Firma una licencia HMAC-SHA256 con formato MC1.<payload>.<sig>."""
    today_utc = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    payload = {
        "u": str(user or "").strip() or "Cliente",
        "h": str(hwid or "*").strip().upper(),
        "exp": str(exp or "LIFETIME").strip().upper(),
        "plan": str(plan or "standard").strip().lower(),
        "iat": str(iat or today_utc).strip(),
    }
    raw_json = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    b64_payload = _b64url_encode(raw_json)
    sig = hmac.new(_SIGNING_SECRET, b64_payload.encode("ascii"), hashlib.sha256).digest()[:18]
    b64_sig = _b64url_encode(sig)
    return f"{LICENSE_PREFIX}.{b64_payload}.{b64_sig}"


def _state_path(data_dir):
    return os.path.join(data_dir, STATE_FILE)


def _read_last_seen_ts(data_dir):
    if not data_dir:
        return 0.0
    p = _state_path(data_dir)
    if not os.path.exists(p):
        return 0.0
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return float(data.get("last_seen_ts") or 0.0)
    except Exception:
        return 0.0


def _write_last_seen_ts(data_dir, ts):
    if not data_dir:
        return
    try:
        os.makedirs(data_dir, exist_ok=True)
        p = _state_path(data_dir)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"last_seen_ts": float(ts)}, f)
        os.replace(tmp, p)
    except Exception:
        pass


def _check_online_revocation(key_str, hwid):
    """Gancho opcional de verificación remota. Tolera fallos temporales de red."""
    url = str(ONLINE_VERIFY_URL or "").strip()
    if not url:
        return None
    try:
        body = json.dumps({"key": key_str, "hwid": hwid}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "MapleCast-License/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("valid") is False:
            return {
                "valid": False,
                "code": str(data.get("code") or "REVOKED"),
                "reason": str(data.get("reason") or "Licencia revocada por el servidor."),
            }
    except Exception:
        return None
    return None


def verify_license_key(key_str, current_hwid=None, now_utc=None, data_dir=None):
    """Valida firma HMAC, HWID, anti-retroceso de reloj y fecha de vencimiento."""
    clean = str(key_str or "").strip()
    if not clean:
        return {"valid": False, "code": "MISSING", "reason": "No se ingresó ninguna clave de licencia.", "payload": None, "days_left": None}

    parts = clean.split(".")
    if len(parts) != 3 or parts[0] != LICENSE_PREFIX:
        return {"valid": False, "code": "INVALID_FORMAT", "reason": "Formato de licencia inválido (debe iniciar con MC1.).", "payload": None, "days_left": None}

    _prefix, b64_payload, b64_sig = parts
    expected_sig = _b64url_encode(
        hmac.new(_SIGNING_SECRET, b64_payload.encode("ascii"), hashlib.sha256).digest()[:18]
    )
    if not hmac.compare_digest(b64_sig, expected_sig):
        return {"valid": False, "code": "INVALID_SIG", "reason": "Firma inválida o clave alterada.", "payload": None, "days_left": None}

    try:
        payload = json.loads(_b64url_decode(b64_payload).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("payload not dict")
    except Exception:
        return {"valid": False, "code": "INVALID_FORMAT", "reason": "No se pudo decodificar la licencia.", "payload": None, "days_left": None}

    target_hwid = str(current_hwid or get_machine_hwid()).strip().upper()
    bound_hwid = str(payload.get("h") or "").strip().upper()
    if bound_hwid != "*" and bound_hwid != target_hwid:
        return {
            "valid": False,
            "code": "WRONG_HWID",
            "reason": f"Esta clave pertenece a otra PC ({bound_hwid}). Tu ID es {target_hwid}.",
            "payload": payload,
            "days_left": None,
        }

    now_dt = now_utc if isinstance(now_utc, datetime.datetime) else datetime.datetime.now(datetime.timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=datetime.timezone.utc)
    now_ts = now_dt.timestamp()

    last_seen = _read_last_seen_ts(data_dir)
    if last_seen > 0.0 and now_ts < (last_seen - 86400.0):
        return {
            "valid": False,
            "code": "CLOCK_TAMPER",
            "reason": "Se detectó retroceso de fecha/reloj del sistema. Corrige la hora de Windows.",
            "payload": payload,
            "days_left": None,
        }

    exp_str = str(payload.get("exp") or "").strip().upper()
    days_left = None
    if exp_str == "LIFETIME":
        days_left = None
    else:
        try:
            exp_date = datetime.date.fromisoformat(exp_str)
        except Exception:
            return {"valid": False, "code": "INVALID_FORMAT", "reason": "Fecha de expiración inválida en la clave.", "payload": payload, "days_left": None}
        today = now_dt.date()
        days_left = (exp_date - today).days
        if today > exp_date:
            return {
                "valid": False,
                "code": "EXPIRED",
                "reason": f"Tu licencia venció el {exp_date.isoformat()}.",
                "payload": payload,
                "days_left": days_left,
            }

    online_res = _check_online_revocation(clean, target_hwid)
    if online_res is not None:
        return {**online_res, "payload": payload, "days_left": days_left}

    if data_dir and now_ts >= last_seen:
        _write_last_seen_ts(data_dir, now_ts)

    return {
        "valid": True,
        "code": "OK",
        "reason": "Licencia válida y activa.",
        "payload": payload,
        "days_left": days_left,
    }


def load_saved_license(data_dir):
    if not data_dir:
        return ""
    p = os.path.join(data_dir, LICENSE_FILE)
    if not os.path.exists(p):
        return ""
    try:
        with open(p, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def save_license_key(data_dir, key_str):
    os.makedirs(data_dir, exist_ok=True)
    p = os.path.join(data_dir, LICENSE_FILE)
    with open(p, "w", encoding="utf-8") as f:
        f.write(str(key_str or "").strip() + "\n")
    return p


def check_local_license(data_dir, current_hwid=None):
    key = load_saved_license(data_dir)
    if not key:
        return {"valid": False, "code": "MISSING", "reason": "Aún no has activado ninguna licencia en esta PC.", "payload": None, "days_left": None}
    return verify_license_key(key, current_hwid=current_hwid, data_dir=data_dir)


def is_license_required():
    if getattr(sys, "frozen", False):
        return True
    return os.environ.get("MAPLECAST_REQUIRE_LICENSE", "").strip().lower() in ("1", "true", "yes")


def _draw_maxiv_credit_tk(parent, variant="dark"):
    is_dark = (variant == "dark")
    pill_bg = "#1D2430" if is_dark else "#FFFFFF"
    pill_bd = "#2D3748" if is_dark else "#E2E8F0"
    muted_fg = "#94A3B8" if is_dark else "#64748B"
    brand_fg = "#FFFFFF" if is_dark else "#1D1D1F"

    pill = tk.Frame(parent, bg=pill_bg, highlightbackground=pill_bd, highlightthickness=1, padx=9, pady=3)
    tk.Label(pill, text="Desarrollado por", font=("Segoe UI", 7), fg=muted_fg, bg=pill_bg).pack(side="left", padx=(0, 5))

    cv = tk.Canvas(pill, width=16, height=16, bg=pill_bg, highlightthickness=0, bd=0)
    cv.pack(side="left", padx=(0, 4))
    cv.create_rectangle(1, 1, 15, 15, fill="#161618", outline="#4B5563", width=1)
    cv.create_line(4, 11, 4, 4.5, 8, 7.8, 12, 4.5, 12, 11, fill="#F5F5F7", width=1.6, capstyle="round", joinstyle="round")
    cv.create_line(5.7, 8, 8, 11.2, 10.3, 8, fill="#2997FF", width=1.5, capstyle="round", joinstyle="round")

    tk.Label(pill, text="Maxi", font=("Segoe UI", 7, "bold"), fg=brand_fg, bg=pill_bg, padx=0).pack(side="left")
    tk.Label(pill, text="V", font=("Segoe UI", 7, "bold"), fg="#0071E3", bg=pill_bg, padx=0).pack(side="left")
    tk.Label(pill, text=" Studio", font=("Segoe UI", 7, "bold"), fg=brand_fg, bg=pill_bg, padx=0).pack(side="left")
    return pill


def show_license_activation_dialog(parent, data_dir, app_version="1.1.0", theme="dark", allow_cancel=False, logo_png=None):
    """Diálogo modal de activación de licencia adaptado a modo oscuro/claro."""
    is_dark = (str(theme).lower() != "light")
    BG = "#0B0E14" if is_dark else "#F5F6FA"
    CARD = "#121620" if is_dark else "#FFFFFF"
    BORDER = "#222B3B" if is_dark else "#DFE4EE"
    INPUT_BG = "#0E121A" if is_dark else "#FFFFFF"
    INPUT_BD = "#293447" if is_dark else "#D5DCE8"
    TEXT = "#F1F5F9" if is_dark else "#0F172A"
    SEC = "#9AA6B8" if is_dark else "#475569"
    BRAND = "#E8C476" if is_dark else "#9A6B16"
    BTN_BG = "#19202D" if is_dark else "#F3F5F9"
    BTN_FG = "#E2E8F0" if is_dark else "#1E293B"
    OK_FG = "#34D399" if is_dark else "#047857"
    ERR_FG = "#F87171" if is_dark else "#B91C1C"

    hwid = get_machine_hwid()
    cur_res = check_local_license(data_dir, current_hwid=hwid)
    result_holder = {"res": None}

    win = tk.Toplevel(parent)
    win.title("Activación de Licencia · Soni3Laws")
    try:
        sw = int(win.winfo_screenwidth())
        sh = int(win.winfo_screenheight())
        px = max(0, (sw - 490) // 2)
        py = max(0, (sh - 345) // 2)
        win.geometry(f"490x345+{px}+{py}")
    except Exception:
        win.geometry("490x345")
    win.resizable(False, False)
    win.configure(bg=BG)
    # Solo usar transient() si el parent está visible; en Windows un Toplevel
    # transient de un root con withdraw() queda oculto (withdrawn).
    try:
        if parent.winfo_viewable():
            win.transient(parent)
        else:
            win.deiconify()
            win.lift()
    except Exception:
        win.deiconify()
        win.lift()
    win.grab_set()
    try:
        win.focus_force()
    except Exception:
        pass

    logo_ref = {"photo": None}
    hdr = tk.Frame(win, bg=BG)
    hdr.pack(fill="x", padx=18, pady=(16, 10))
    if logo_png and ImageTk is not None and Image is not None and os.path.exists(logo_png):
        try:
            im = Image.open(logo_png).convert("RGBA").resize((28, 28), Image.Resampling.LANCZOS)
            logo_ref["photo"] = ImageTk.PhotoImage(im)
            tk.Label(hdr, image=logo_ref["photo"], bg=BG, bd=0).pack(side="left", padx=(0, 8))
        except Exception:
            pass
    tk.Label(hdr, text="Activación de Licencia", font=("Segoe UI", 12, "bold"), fg=BRAND, bg=BG).pack(side="left")
    tk.Label(hdr, text=f"v{app_version}", font=("Segoe UI", 7, "bold"), fg=SEC, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=6, pady=2).pack(side="left", padx=(8, 0))

    card = tk.Frame(win, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
    card.pack(fill="x", padx=18)

    status_var = tk.StringVar(value=cur_res.get("reason") or "Ingresa tu clave para activar Soni3Laws.")
    status_lbl = tk.Label(card, textvariable=status_var, font=("Segoe UI", 8), fg=(OK_FG if cur_res.get("valid") else SEC), bg=CARD, anchor="w", justify="left", wraplength=420)
    status_lbl.pack(fill="x", pady=(0, 10))

    tk.Label(card, text="ID de esta PC", font=("Segoe UI", 7, "bold"), fg=SEC, bg=CARD, anchor="w").pack(fill="x")
    hw_row = tk.Frame(card, bg=CARD)
    hw_row.pack(fill="x", pady=(3, 10))
    hw_entry = tk.Entry(
        hw_row, font=("Consolas", 10, "bold"), bg=INPUT_BG, fg=TEXT,
        bd=0, relief="flat", highlightbackground=INPUT_BD, highlightthickness=1,
        readonlybackground=INPUT_BG,
    )
    hw_entry.insert(0, hwid)
    hw_entry.config(state="readonly")
    hw_entry.pack(side="left", fill="x", expand=True, ipady=4)

    def _copy_hwid():
        try:
            win.clipboard_clear()
            win.clipboard_append(hwid)
            status_var.set("ID de PC copiado al portapapeles.")
            status_lbl.config(fg=OK_FG)
        except Exception:
            pass

    tk.Button(
        hw_row, text="Copiar HWID", command=_copy_hwid,
        bg=BTN_BG, fg=BTN_FG, relief="flat", bd=0, cursor="hand2",
        font=("Segoe UI", 8, "bold"), padx=10, pady=4,
    ).pack(side="right", padx=(8, 0))

    tk.Label(card, text="Clave de Licencia", font=("Segoe UI", 7, "bold"), fg=SEC, bg=CARD, anchor="w").pack(fill="x")
    key_var = tk.StringVar(value=load_saved_license(data_dir))
    key_entry = tk.Entry(
        card, textvariable=key_var, font=("Consolas", 8), bg=INPUT_BG, fg=TEXT,
        insertbackground=TEXT, bd=0, relief="flat",
        highlightbackground=INPUT_BD, highlightcolor=BRAND, highlightthickness=1,
    )
    key_entry.pack(fill="x", pady=(3, 12), ipady=5)
    key_entry.focus_set()

    btn_row = tk.Frame(card, bg=CARD)
    btn_row.pack(fill="x")

    def _activate():
        raw_k = key_var.get().strip()
        vr = verify_license_key(raw_k, current_hwid=hwid, data_dir=data_dir)
        if vr.get("valid"):
            save_license_key(data_dir, raw_k)
            result_holder["res"] = vr
            win.destroy()
        else:
            status_var.set(vr.get("reason") or "Licencia inválida.")
            status_lbl.config(fg=ERR_FG)

    def _cancel():
        result_holder["res"] = None
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", _cancel)
    if allow_cancel:
        tk.Button(
            btn_row, text="Cerrar", command=_cancel,
            bg=BTN_BG, fg=BTN_FG, relief="flat", bd=0, cursor="hand2",
            font=("Segoe UI", 8, "bold"), padx=12, pady=5,
        ).pack(side="right", padx=(8, 0))
    tk.Button(
        btn_row, text="Activar Licencia", command=_activate,
        bg="#16A368", fg="#FFFFFF", activebackground="#1DB878", activeforeground="#FFFFFF",
        relief="flat", bd=0, cursor="hand2",
        font=("Segoe UI", 8, "bold"), padx=14, pady=5,
    ).pack(side="right")

    ftr = tk.Frame(win, bg=BG)
    ftr.pack(fill="x", padx=18, pady=(14, 12))
    _draw_maxiv_credit_tk(ftr, variant=("dark" if is_dark else "light")).pack(side="right")

    parent.wait_window(win)
    return result_holder["res"]
