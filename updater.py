"""
MapleCast Live Board - Auto-Updater (std-lib only)
Soporta actualizaciones desde:
  1. URL HTTPS / HTTP (ej. GitHub Raw: https://raw.githubusercontent.com/usuario/repo/main/)
  2. Carpeta local o compartida en red (ej. OneDrive, Google Drive o \\\\PC\\MapleCast_Updates)

Nunca sobrescribe archivos personales de cada PC:
  live_board_config.json, sync_config.json, update_config.json, live_board.log
"""

import hashlib
import importlib.util
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PROTECTED_FILES = {
    "live_board_config.json",
    "sync_config.json",
    "update_config.json",
    "publish_config.json",
    "learned_maps.json",
    "map_route_memory.json",
    "metrics_history.json",
    "live_board.log",
    "license.key",
    "license_state.json",
}

DEFAULT_UPDATE_SOURCE = "https://raw.githubusercontent.com/Cares310/maplecast-updates/main/"

DEFAULT_UPDATE_CONFIG = {
    "source": DEFAULT_UPDATE_SOURCE,
    "auto_check_on_start": True,
}


def parse_version(version_str):
    parts = re.findall(r"\d+", str(version_str or "0"))
    nums = [int(p) for p in parts[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _update_cfg_path(app_dir):
    return os.path.join(app_dir, "update_config.json")


def _version_path(app_dir):
    return os.path.join(app_dir, "version.json")


def load_update_config(app_dir):
    cfg = dict(DEFAULT_UPDATE_CONFIG)
    path = _update_cfg_path(app_dir)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass
    if not str(cfg.get("source") or "").strip():
        cfg["source"] = DEFAULT_UPDATE_SOURCE
    return cfg


def save_update_config(app_dir, cfg):
    path = _update_cfg_path(app_dir)
    data = dict(DEFAULT_UPDATE_CONFIG)
    if isinstance(cfg, dict):
        data.update(cfg)
    data["source"] = str(data.get("source") or "").strip()
    data["auto_check_on_start"] = bool(data.get("auto_check_on_start", True))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return data


def get_local_version(app_dir, fallback="1.1.0"):
    path = _version_path(app_dir)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            ver = str(data.get("version") or "").strip()
            if ver:
                return ver
        except Exception:
            pass
    return fallback


def _is_http_source(source):
    low = str(source or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def normalize_github_source(source):
    """Convierte URLs normales de GitHub (github.com/user/repo) a GitHub Raw HTTPS automáticamente."""
    src = str(source or "").strip()
    if not src or not _is_http_source(src):
        return src
    m_tree = re.match(
        r"^https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/tree/([^/?#]+)(?:/(.*))?$",
        src,
        re.IGNORECASE,
    )
    if m_tree:
        sub = (m_tree.group(4) or "").strip("/")
        suffix = f"{sub}/" if sub else ""
        return f"https://raw.githubusercontent.com/{m_tree.group(1)}/{m_tree.group(2)}/{m_tree.group(3)}/{suffix}"
    m_repo = re.match(
        r"^https?://github\.com/([^/]+)/([^/?#]+?)(?:\.git)?/?$",
        src,
        re.IGNORECASE,
    )
    if m_repo:
        return f"https://raw.githubusercontent.com/{m_repo.group(1)}/{m_repo.group(2)}/main/"
    return src


def _resolve_manifest_and_base(source):
    src = normalize_github_source(source)
    if _is_http_source(src):
        if src.lower().endswith("version.json"):
            manifest_url = src
            base = src.rsplit("/", 1)[0] + "/"
        else:
            base = src if src.endswith("/") else (src + "/")
            manifest_url = urllib.parse.urljoin(base, "version.json")
        return (True, manifest_url, base)

    # Carpeta local o ruta UNC de red (\\PC\carpeta)
    expanded = os.path.expandvars(os.path.expanduser(src))
    if expanded.lower().endswith("version.json"):
        manifest_path = expanded
        base = os.path.dirname(expanded)
    else:
        base = expanded
        manifest_path = os.path.join(base, "version.json")
    return (False, manifest_path, base)


def _read_bytes(location, is_http, timeout=8):
    if is_http:
        sep = "&" if "?" in location else "?"
        bust_url = f"{location}{sep}_ts={int(time.time())}"
        req = urllib.request.Request(
            bust_url,
            headers={"User-Agent": "MapleCast-Updater/1.0", "Cache-Control": "no-cache", "Pragma": "no-cache"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    with open(location, "rb") as f:
        return f.read()


def check_for_update(app_dir, current_version="1.1.0", timeout=8):
    local_ver = get_local_version(app_dir, fallback=current_version)
    # Respetar la versión más alta entre código y version.json si ambos existen
    if parse_version(current_version) > parse_version(local_ver):
        local_ver = current_version

    cfg = load_update_config(app_dir)
    source = str(cfg.get("source") or "").strip()
    if not source:
        return {
            "status": "unconfigured",
            "local_version": local_ver,
            "remote_version": None,
            "notes": "",
            "manifest": None,
            "base_source": "",
            "is_http": False,
        }

    is_http, manifest_loc, base_source = _resolve_manifest_and_base(source)
    try:
        raw = _read_bytes(manifest_loc, is_http=is_http, timeout=timeout)
        manifest = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(manifest, dict) or not manifest.get("version"):
            return {
                "status": "error",
                "local_version": local_ver,
                "error": "El archivo version.json remoto no es válido.",
            }
        remote_ver = str(manifest["version"]).strip()
        notes = str(manifest.get("notes") or "").strip()
        status = "available" if parse_version(remote_ver) > parse_version(local_ver) else "up_to_date"
        return {
            "status": status,
            "local_version": local_ver,
            "remote_version": remote_ver,
            "notes": notes,
            "manifest": manifest,
            "base_source": base_source,
            "is_http": is_http,
            "timeout": timeout,
        }
    except urllib.error.URLError as e:
        return {
            "status": "error",
            "local_version": local_ver,
            "error": f"No se pudo conectar con la fuente de actualización: {e.reason}",
        }
    except FileNotFoundError:
        return {
            "status": "error",
            "local_version": local_ver,
            "error": f"No se encontró version.json en: {manifest_loc}",
        }
    except Exception as e:
        return {
            "status": "error",
            "local_version": local_ver,
            "error": str(e),
        }


def _safe_rel_filename(name):
    clean = str(name or "").replace("\\", "/").lstrip("/")
    if not clean or ".." in clean.split("/") or os.path.isabs(name):
        raise ValueError(f"Nombre de archivo inválido en manifiesto: {name}")
    return clean


def _download_exe_stream(location, dest_path, is_http, timeout=60, progress_cb=None, version_label=""):
    """Descarga/copia un .exe por bloques de 256 KB con validación MZ, SHA-256 al vuelo y progreso."""
    chunk_size = 262144
    dl_timeout = max(60, int(timeout or 60))
    sha = hashlib.sha256()
    total_bytes = 0
    done_bytes = 0
    first_chunk = True
    last_report = 0.0
    ver_lbl = f" v{version_label}" if version_label else ""

    def _report(force=False):
        nonlocal last_report
        if not progress_cb:
            return
        now = time.monotonic()
        if not force and (now - last_report) < 0.25:
            return
        last_report = now
        done_mb = done_bytes / (1024 * 1024)
        if total_bytes > 0:
            total_mb = total_bytes / (1024 * 1024)
            pct = min(100, int((done_bytes * 100) / total_bytes))
            progress_cb(f"Descargando{ver_lbl}: {done_mb:.1f} / {total_mb:.1f} MB ({pct}%)")
        else:
            progress_cb(f"Descargando{ver_lbl}: {done_mb:.1f} MB...")

    if is_http:
        req = urllib.request.Request(
            location,
            headers={"User-Agent": "MapleCast-Updater/1.1"},
        )
        with urllib.request.urlopen(req, timeout=dl_timeout) as resp:
            try:
                cl = resp.headers.get("Content-Length")
                total_bytes = int(cl) if cl else 0
            except Exception:
                total_bytes = 0
            with open(dest_path, "wb") as out:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    if first_chunk:
                        if len(chunk) < 2 or chunk[:2] != b"MZ":
                            raise ValueError("El archivo descargado no es un ejecutable Windows válido (cabecera MZ inválida).")
                        first_chunk = False
                    out.write(chunk)
                    sha.update(chunk)
                    done_bytes += len(chunk)
                    _report()
    else:
        try:
            total_bytes = os.path.getsize(location)
        except Exception:
            total_bytes = 0
        with open(location, "rb") as src, open(dest_path, "wb") as out:
            while True:
                chunk = src.read(chunk_size)
                if not chunk:
                    break
                if first_chunk:
                    if len(chunk) < 2 or chunk[:2] != b"MZ":
                        raise ValueError("El archivo descargado no es un ejecutable Windows válido (cabecera MZ inválida).")
                    first_chunk = False
                out.write(chunk)
                sha.update(chunk)
                done_bytes += len(chunk)
                _report()

    if first_chunk or done_bytes < 2:
        raise ValueError("El archivo descargado no es un ejecutable Windows válido (cabecera MZ inválida).")
    _report(force=True)
    return sha.hexdigest().lower(), done_bytes


def apply_exe_update(app_dir, check_result, progress_cb=None, exe_path=None):
    """
    Descarga y verifica un ejecutable compilado (.exe) y prepara un script .bat
    temporal para reemplazarlo tras cerrar el proceso actual.
    """
    manifest = check_result.get("manifest") or {}
    base_source = check_result.get("base_source") or ""
    is_http = bool(check_result.get("is_http", False))
    # Ignorar timeouts cortos (ej. 8s) heredados de check_for_update para descargas grandes de .exe
    dl_timeout = max(60, int(check_result.get("timeout", 60)))
    remote_ver = str(manifest.get("version") or "").strip()

    if is_http:
        exe_ref = str(manifest.get("exe_url") or manifest.get("exe_file") or "").strip()
    else:
        exe_ref = str(manifest.get("exe_file") or manifest.get("exe_url") or "").strip()
    if not exe_ref:
        return (False, "El manifiesto version.json no incluye 'exe_url' para actualizar el .exe.")

    target_exe = os.path.abspath(exe_path or sys.executable)
    new_exe = target_exe + ".new"
    new_ver_path = os.path.join(app_dir, "version.json.new")
    ver_dest = _version_path(app_dir)

    try:
        os.makedirs(app_dir, exist_ok=True)
        if progress_cb:
            progress_cb(f"Descargando ejecutable v{remote_ver}...")
        if is_http or _is_http_source(exe_ref):
            file_url = exe_ref if _is_http_source(exe_ref) else urllib.parse.urljoin(base_source, exe_ref.replace("\\", "/"))
            actual_sha, _size = _download_exe_stream(
                file_url, new_exe, is_http=True, timeout=dl_timeout,
                progress_cb=progress_cb, version_label=remote_ver,
            )
        else:
            src_path = exe_ref if os.path.isabs(exe_ref) else os.path.join(base_source, exe_ref)
            actual_sha, _size = _download_exe_stream(
                src_path, new_exe, is_http=False, timeout=dl_timeout,
                progress_cb=progress_cb, version_label=remote_ver,
            )

        expected_sha = str(manifest.get("exe_sha256") or "").strip().lower()
        if expected_sha and actual_sha != expected_sha:
            try:
                if os.path.exists(new_exe):
                    os.remove(new_exe)
            except Exception:
                pass
            return (False, "La verificación SHA-256 del ejecutable falló (archivo corrupto o alterado).")

        with open(new_ver_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

        pid = os.getpid()
        bat_path = os.path.join(app_dir, "_apply_exe_update.bat")
        bak_exe = target_exe + ".bak"
        bat_content = (
            "@echo off\r\n"
            f"set \"PID={pid}\"\r\n"
            "set /a TRIES=0\r\n"
            ":WAITLOOP\r\n"
            "tasklist /FI \"PID eq %PID%\" 2>NUL | find \"%PID%\" >NUL\r\n"
            "if not errorlevel 1 (\r\n"
            "  set /a TRIES+=1\r\n"
            "  if %TRIES% GEQ 25 goto INIT_SWAP\r\n"
            "  ping -n 2 127.0.0.1 >NUL\r\n"
            "  goto WAITLOOP\r\n"
            ")\r\n"
            ":INIT_SWAP\r\n"
            "REM Pausa extra para que el bootloader padre de PyInstaller libere el .exe\r\n"
            "ping -n 2 127.0.0.1 >NUL\r\n"
            "set /a SWAP_TRIES=0\r\n"
            ":SWAP\r\n"
            f"if exist \"{bak_exe}\" del /F /Q \"{bak_exe}\" >NUL 2>NUL\r\n"
            f"if exist \"{target_exe}\" move /Y \"{target_exe}\" \"{bak_exe}\" >NUL 2>NUL\r\n"
            f"move /Y \"{new_exe}\" \"{target_exe}\" >NUL 2>NUL\r\n"
            f"if exist \"{new_exe}\" (\r\n"
            "  set /a SWAP_TRIES+=1\r\n"
            "  if %SWAP_TRIES% LSS 30 (\r\n"
            "    ping -n 2 127.0.0.1 >NUL\r\n"
            "    goto SWAP\r\n"
            "  )\r\n"
            ")\r\n"
            f"if not exist \"{new_exe}\" (\r\n"
            f"  if exist \"{new_ver_path}\" move /Y \"{new_ver_path}\" \"{ver_dest}\" >NUL 2>NUL\r\n"
            ")\r\n"
            "set \"_MEIPASS2=\"\r\n"
            "set \"_PYI_APPLICATION_HOME_DIR=\"\r\n"
            "set \"_PYI_PARENT_PROCESS_LEVEL=\"\r\n"
            f"cd /d \"{app_dir}\"\r\n"
            f"start \"\" \"{target_exe}\"\r\n"
            "del \"%~f0\"\r\n"
        )
        try:
            with open(bat_path, "w", encoding="mbcs", errors="strict") as f:
                f.write(bat_content)
        except Exception:
            with open(bat_path, "w", encoding="utf-8") as f:
                f.write(bat_content)

        check_result["_exe_swap_script"] = bat_path
        return (True, f"Ejecutable v{remote_ver} descargado y verificado. Listo para reiniciar.")
    except ValueError as e:
        for p in (new_exe, new_ver_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        return (False, str(e))
    except Exception as e:
        for p in (new_exe, new_ver_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        return (False, f"Error descargando actualización .exe: {e}")


def launch_exe_swap_script(bat_path):
    """Lanza el script .bat temporal en proceso independiente con entorno limpio de PyInstaller."""
    if not bat_path or not os.path.exists(bat_path):
        return False
    try:
        clean_env = dict(os.environ)
        for k in ("_MEIPASS2", "_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL"):
            clean_env.pop(k, None)
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            ["cmd.exe", "/c", bat_path],
            creationflags=cflags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=clean_env,
            close_fds=True,
        )
        return True
    except Exception:
        return False


def apply_update(app_dir, check_result, progress_cb=None, exe_path=None):
    """
    Descarga/copia los archivos a .tmp, valida sintaxis de todos los .py con py_compile,
    crea respaldo .bak y reemplaza atómicamente sin tocar la configuración de la PC.
    En modo .exe (frozen) o si se pasa exe_path, descarga y prepara el reemplazo del .exe.
    """
    if not isinstance(check_result, dict) or check_result.get("status") != "available":
        return (False, "No hay actualización pendiente para aplicar.")

    if exe_path or getattr(sys, "frozen", False):
        return apply_exe_update(app_dir, check_result, progress_cb=progress_cb, exe_path=exe_path)

    manifest = check_result.get("manifest") or {}
    base_source = check_result.get("base_source") or ""
    is_http = bool(check_result.get("is_http", False))
    timeout = int(check_result.get("timeout", 12))
    remote_ver = str(manifest.get("version") or "").strip()

    raw_files = manifest.get("files") or ["app_live_board.py"]
    if isinstance(raw_files, list):
        file_map = {str(fn): str(fn) for fn in raw_files}
    elif isinstance(raw_files, dict):
        file_map = {str(k): str(v) for k, v in raw_files.items()}
    else:
        return (False, "Lista de archivos inválida en version.json.")

    staged = []  # (rel_name, tmp_path, dest_path)
    try:
        items = [(k, v) for k, v in file_map.items() if os.path.basename(k) not in PROTECTED_FILES]
        for idx, (rel_name, src_ref) in enumerate(items, 1):
            safe_rel = _safe_rel_filename(rel_name)
            if progress_cb:
                progress_cb(f"Descargando {safe_rel} ({idx}/{len(items)})...")

            if is_http:
                if _is_http_source(src_ref):
                    file_url = src_ref
                else:
                    file_url = urllib.parse.urljoin(base_source, src_ref.replace("\\", "/"))
                data = _read_bytes(file_url, is_http=True, timeout=timeout)
            else:
                src_path = src_ref if os.path.isabs(src_ref) else os.path.join(base_source, src_ref)
                data = _read_bytes(src_path, is_http=False, timeout=timeout)

            dest_path = os.path.join(app_dir, safe_rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(dest_path) or app_dir, exist_ok=True)
            tmp_path = dest_path + ".tmp"
            with open(tmp_path, "wb") as f:
                f.write(data)
            staged.append((safe_rel, tmp_path, dest_path))

        # Compuerta de seguridad: validar sintaxis Python ANTES de reemplazar nada
        for safe_rel, tmp_path, _dest_path in staged:
            if safe_rel.lower().endswith(".py"):
                if progress_cb:
                    progress_cb(f"Verificando {safe_rel}...")
                py_compile.compile(tmp_path, doraise=True)

        # Respaldo .bak y reemplazo atómico
        for _safe_rel, tmp_path, dest_path in staged:
            if os.path.exists(dest_path):
                shutil.copy2(dest_path, dest_path + ".bak")
            os.replace(tmp_path, dest_path)

        # Guardar nuevo version.json local
        with open(_version_path(app_dir), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

        # Instalar automáticamente dependencias nuevas (ej. opencv-python) si faltan en esta PC
        req_path = os.path.join(app_dir, "requirements.txt")
        if os.path.exists(req_path) and importlib.util.find_spec("cv2") is None:
            try:
                if progress_cb:
                    progress_cb("Instalando dependencias nuevas (OpenCV)...")
                cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-q", "-r", req_path],
                    capture_output=True, text=True, timeout=180, creationflags=cflags,
                )
            except Exception:
                pass

        return (True, f"Actualizado a v{remote_ver} ({len(staged)} archivos).")
    except Exception as e:
        for _safe_rel, tmp_path, _dest_path in staged:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
        return (False, f"Error aplicando actualización: {e}")


def _cli_main():
    app_dir = os.path.dirname(os.path.abspath(__file__))
    local_ver = get_local_version(app_dir)
    print(f"=== MapleCast Live Board Auto-Updater (actual: v{local_ver}) ===")
    res = check_for_update(app_dir, current_version=local_ver)
    status = res.get("status")

    if status == "unconfigured":
        print("Aun no hay fuente de actualizacion configurada en update_config.json.")
        new_src = input("Pega URL de GitHub Raw o ruta de carpeta compartida (Enter para salir): ").strip()
        if not new_src:
            return
        save_update_config(app_dir, {"source": new_src, "auto_check_on_start": True})
        res = check_for_update(app_dir, current_version=local_ver)
        status = res.get("status")

    if status == "error":
        print(f"ERROR: {res.get('error')}")
        sys.exit(1)
    if status == "up_to_date":
        print(f"Ya tienes la ultima version instalada (v{res.get('local_version')}).")
        return
    if status == "available":
        print(f"Nueva version disponible: v{res.get('remote_version')}")
        if res.get("notes"):
            print(f"Novedades: {res['notes']}")
        ok, msg = apply_update(app_dir, res, progress_cb=print)
        print(("OK: " if ok else "ERROR: ") + msg)
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    _cli_main()
