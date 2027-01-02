"""
Soni3Laws - Parser del Web Bridge (inaribot.io), modelo LiveMapEntry y planificación de ruta.
Módulo puro sin dependencias de UI ni de OpenCV.
"""

import re


def sort_channels_nearest(channels, current_channel):
    """Ordena los canales por menor distancia Manhattan en la cuadrícula 5x7 desde current_channel."""
    dedup = []
    for c in channels:
        try:
            v = int(c)
        except (TypeError, ValueError):
            continue
        if 1 <= v <= 31 and v not in dedup:
            dedup.append(v)
    if current_channel is None or len(dedup) <= 1:
        return dedup

    def _ch_rc(ch):
        return (6, 0) if ch == 31 else ((ch - 1) // 5, (ch - 1) % 5)

    remaining = list(dedup)
    ordered = []
    cur = max(1, min(31, int(current_channel)))
    while remaining:
        r1, c1 = _ch_rc(cur)
        best_idx = min(
            range(len(remaining)),
            key=lambda i: abs(r1 - _ch_rc(remaining[i])[0]) + abs(c1 - _ch_rc(remaining[i])[1]),
        )
        nxt = remaining.pop(best_idx)
        ordered.append(nxt)
        cur = nxt
    return ordered


def _normalize_fsr_channels(raw_chs):
    out = []
    for c in (raw_chs or []):
        try:
            cv = int(c)
        except (TypeError, ValueError):
            continue
        if 1 <= cv <= 31 and cv not in out:
            out.append(cv)
    return out


class LiveMapEntry:
    def __init__(self, key, label, channels, click_x=0, click_y=0, region="", has_fsr=False, fsr_channels=None, fsr_requester="", alert_red=False, complaint_channels=None, search_term=""):
        self.key = key
        self.label = label
        self.channels = list(channels)
        self.click_x = click_x
        self.click_y = click_y
        self.region = region or ""
        self.has_fsr = bool(has_fsr)
        self.fsr_channels = _normalize_fsr_channels(fsr_channels)
        self.fsr_requester = str(fsr_requester or "")
        self.alert_red = bool(alert_red)
        self.complaint_channels = _normalize_fsr_channels(complaint_channels)
        self.search_term = str(search_term or "").strip()
        self.cast_channels = set()
        self.failed_channels = set()
        self.status = "Pendiente"
        self.timer_end = None


def _clean_bridge_map_name(raw_name):
    """Limpia restos de badges SOS/FSR o canales pegados por etiquetas HTML sin escapar (ej. 'Toy Factory : 7 🆘 SOS')."""
    txt = str(raw_name or "")
    txt = re.sub(r'[🆘🔥⚠❗]+', ' ', txt)
    txt = re.sub(r'\b(?:SOS|FSR)\b', ' ', txt, flags=re.IGNORECASE)
    txt = re.sub(r'\s*:\s*\d+(?:\s*,\s*\d+)*\s*$', '', txt)
    txt = re.sub(r'\s*:\s*$', '', txt)
    return re.sub(r'\s+', ' ', txt).strip()


def build_map_search_term(label):
    """Convierte el nombre de mapa al término exacto para SEARCH (máx. 20 chars, sin '-'/' ' inicial, conserva <...> y número final)."""
    cleaned = _clean_bridge_map_name(label)
    base = re.sub(r'^(?:burning|burnig|burnlng|burnin|urning)\s+', '', cleaned, flags=re.IGNORECASE)
    compact = re.sub(r'\s+', '', base)
    if len(compact) > 20 and '-' in compact:
        after_dash = compact.split('-', 1)[1].strip()
        if 8 <= len(after_dash) <= 20:
            compact = after_dash
    tail = compact[-20:] if len(compact) > 20 else compact
    return re.sub(r'^[^A-Za-z0-9<]+', '', tail)


def plan_ordered_route(entries, current_map_key=None, current_channel=None):
    """
    Ordena las entradas agrupadas por región, empezando por la región/mapa donde
    está el personaje y encadenando mapas con canal compartido o más cercano.
    """
    if not entries:
        return []

    def _ch_rc(ch):
        v = max(1, min(31, int(ch)))
        return (6, 0) if v == 31 else ((v - 1) // 5, (v - 1) % 5)

    def _min_dist(from_ch, ch_list):
        if from_ch is None or not ch_list:
            return 999
        r1, c1 = _ch_rc(from_ch)
        return min(abs(r1 - _ch_rc(c)[0]) + abs(c1 - _ch_rc(c)[1]) for c in ch_list)

    region_order = []
    buckets = {}
    for ent in entries:
        reg = getattr(ent, "region", "") or "Otros"
        if reg not in buckets:
            region_order.append(reg)
            buckets[reg] = []
        buckets[reg].append(ent)

    if current_map_key:
        for idx, reg in enumerate(region_order):
            if any(e.key == current_map_key for e in buckets[reg]):
                if idx > 0:
                    region_order.insert(0, region_order.pop(idx))
                break

    ordered = []
    sim_ch = int(current_channel) if current_channel is not None else None
    for reg in region_order:
        remaining = list(buckets[reg])
        while remaining:
            pick_idx = 0
            if current_map_key:
                cur_matches = [i for i, e in enumerate(remaining) if e.key == current_map_key]
                if cur_matches:
                    pick_idx = cur_matches[0]
                elif sim_ch is not None:
                    shared = [i for i, e in enumerate(remaining) if sim_ch in e.channels]
                    if shared:
                        pick_idx = shared[0]
                    else:
                        pick_idx = min(range(len(remaining)), key=lambda i: (_min_dist(sim_ch, remaining[i].channels), i))
            elif sim_ch is not None:
                shared = [i for i, e in enumerate(remaining) if sim_ch in e.channels]
                if shared:
                    pick_idx = shared[0]
                else:
                    pick_idx = min(range(len(remaining)), key=lambda i: (_min_dist(sim_ch, remaining[i].channels), i))

            chosen = remaining.pop(pick_idx)
            ordered.append(chosen)
            sim_order = sort_channels_nearest(chosen.channels, sim_ch)
            if sim_order:
                sim_ch = sim_order[-1]
    return ordered


def _parse_worker_slot(target_worker):
    """Detecta selectores por posición '#1', '#2', '#2 (nombre)' -> entero 1-based o None."""
    m = re.match(r'^\s*#\s*(\d+)\b', str(target_worker or ""))
    if not m:
        return None
    slot = int(m.group(1))
    return slot if slot >= 1 else None


def _list_bridge_worker_names(payload):
    """Devuelve la lista ordenada y sin duplicados de nombres de cuentas/workers presentes en el payload."""
    if not isinstance(payload, dict):
        return []
    workers = payload.get("workers")
    names = []
    seen = set()
    if isinstance(workers, list) and workers:
        for w in workers:
            if not isinstance(w, dict):
                continue
            nm = re.sub(r'\s+', ' ', str(w.get("name") or "")).strip()
            if nm and nm.lower() not in seen:
                seen.add(nm.lower())
                names.append(nm)
    elif payload.get("worker"):
        nm = re.sub(r'\s+', ' ', str(payload.get("worker") or "")).strip()
        if nm:
            names.append(nm)
    return names


def _select_bridge_worker(payload, target_worker="auto"):
    """
    Selecciona ESTRICTAMENTE el worker objetivo dentro del payload del Web Bridge.
    - En 'Auto': devuelve el primer worker con mapas (o el primero disponible si todos tienen 0).
    - Con cuenta específica (ej. 'SALUS' o 'Inti'): coincidencia exacta o por subcadena, INCLUSO si
      tiene 0 mapas asignados. JAMÁS hace fallback a otra cuenta.
    """
    if not isinstance(payload, dict):
        return (None, None)
    target_low = (target_worker or "auto").strip().lower()
    is_auto = target_low in ("", "auto")
    workers = payload.get("workers")
    if isinstance(workers, list) and workers:
        valid_workers = [w for w in workers if isinstance(w, dict)]
        if not valid_workers:
            return (None, None)
        slot = _parse_worker_slot(target_worker)
        if slot is not None:
            if slot <= len(valid_workers):
                chosen = valid_workers[slot - 1]
                return (str(chosen.get("name") or f"#{slot}").strip(), chosen)
            return (None, None)
        if is_auto:
            chosen = next((w for w in valid_workers if w.get("maps")), None) or valid_workers[0]
            return (str(chosen.get("name") or "Auto").strip(), chosen)
        chosen = next(
            (w for w in valid_workers if str(w.get("name") or "").strip().lower() == target_low),
            None,
        )
        if chosen is None:
            chosen = next(
                (
                    w for w in valid_workers
                    if str(w.get("name") or "").strip()
                    and (
                        target_low in str(w.get("name") or "").strip().lower()
                        or str(w.get("name") or "").strip().lower() in target_low
                    )
                ),
                None,
            )
        if chosen is None:
            return (None, None)
        return (str(chosen.get("name") or "Auto").strip(), chosen)
    legacy_name = str(payload.get("worker") or "Auto").strip()
    if not is_auto and legacy_name.lower() != target_low and target_low not in legacy_name.lower():
        return (None, None)
    return (legacy_name, payload)


def parse_live_bridge_payload(payload, target_worker="auto"):
    """Parsea el JSON en tiempo real enviado por inaribot_sync.user.js v4.x–v5.x (incl. FSR)."""
    if not isinstance(payload, dict):
        return (None, [])

    selected_name, chosen_obj = _select_bridge_worker(payload, target_worker=target_worker)
    raw_maps = list(chosen_obj.get("maps") or []) if isinstance(chosen_obj, dict) else []

    rows = []
    seen = {}
    for item in raw_maps:
        if not isinstance(item, dict):
            continue
        region = str(item.get("region") or "").strip()
        raw_name = str(item.get("name") or "").strip()
        if not raw_name:
            continue
        label = _clean_bridge_map_name(raw_name)
        if not label:
            continue
        raw_search = _clean_bridge_map_name(str(item.get("search") or ""))
        raw_search = re.sub(r'\s+', '', raw_search)[-20:] if raw_search else ""
        dedup_chs = _normalize_fsr_channels(item.get("channels"))
        if not dedup_chs:
            continue
        key = re.sub(r'[^a-z0-9]', '', label.lower())
        if not key:
            continue
        fsr_chs = _normalize_fsr_channels(item.get("fsr_channels"))
        fsr_active = bool(item.get("fsr")) or bool(fsr_chs)
        if fsr_active and not fsr_chs and len(dedup_chs) == 1:
            fsr_chs = [dedup_chs[0]]
        fsr_req = re.sub(r'\s+', ' ', str(item.get("fsr_requester") or "")).strip()
        complaint_chs = _normalize_fsr_channels(item.get("complaint_channels"))
        alert_red = bool(item.get("alert_red")) or bool(complaint_chs)
        if key in seen:
            for cv in dedup_chs:
                if cv not in seen[key]["channels"]:
                    seen[key]["channels"].append(cv)
            if fsr_active:
                seen[key]["fsr"] = True
                for fv in fsr_chs:
                    if fv not in seen[key]["fsr_channels"]:
                        seen[key]["fsr_channels"].append(fv)
                if fsr_req:
                    existing_reqs = [x.strip() for x in seen[key]["fsr_requester"].split(",") if x.strip()]
                    for rq in [x.strip() for x in fsr_req.split(",") if x.strip()]:
                        if rq not in existing_reqs:
                            existing_reqs.append(rq)
                    seen[key]["fsr_requester"] = ", ".join(existing_reqs)
            if alert_red:
                seen[key]["alert_red"] = True
                for cc in complaint_chs:
                    if cc not in seen[key]["complaint_channels"]:
                        seen[key]["complaint_channels"].append(cc)
        else:
            row = {
                "key": key,
                "label": label,
                "region": region,
                "channels": dedup_chs,
                "click_x": 0,
                "click_y": 0,
                "fsr": fsr_active,
                "fsr_channels": fsr_chs,
                "fsr_requester": fsr_req,
                "alert_red": alert_red,
                "complaint_channels": complaint_chs,
                "search": raw_search,
            }
            rows.append(row)
            seen[key] = row

    return (selected_name, rows)


def extract_fsr_summary_from_payload(payload, target_worker="auto"):
    """Extrae estado FSR del worker y la lista normalizada de solicitudes FSR activas."""
    selected_name, chosen_obj = _select_bridge_worker(payload, target_worker=target_worker)
    worker_fsr_status = ""
    if isinstance(chosen_obj, dict):
        worker_fsr_status = re.sub(r'\s+', ' ', str(chosen_obj.get("fsr_status") or "")).strip()
        if not worker_fsr_status and chosen_obj is payload:
            worker_fsr_status = re.sub(r'\s+', ' ', str(payload.get("fsr_status") or "")).strip()

    _, rows = parse_live_bridge_payload(payload, target_worker=target_worker)
    requests = []
    for r in rows:
        if r.get("fsr"):
            requests.append({
                "key": r["key"],
                "map": r["label"],
                "region": r.get("region", ""),
                "channels": list(r.get("fsr_channels") or []),
                "requester": str(r.get("fsr_requester") or ""),
            })
    return {
        "worker": selected_name,
        "worker_fsr_status": worker_fsr_status,
        "requests": requests,
    }


def merge_live_rows_ordered(
    current_entries,
    new_rows,
    visited_keys=None,
    deferred_keys=None,
    current_active_key=None,
    preserve_done=True,
):
    """
    Combina filas en vivo preservando el orden EXACTO de la web:
    - Mapas nuevos ANTES o EN el mapa actual (ya recorridos) -> 'Próximo ciclo' (se difieren).
    - Mapas nuevos DESPUÉS del mapa actual (aún no recorridos) -> 'Pendiente' (se hacen en este ciclo).
    """
    if not preserve_done:
        fresh = [
            LiveMapEntry(
                r["key"], r["label"], r["channels"],
                r.get("click_x", 0), r.get("click_y", 0),
                region=r.get("region", ""),
                has_fsr=bool(r.get("fsr", False)),
                fsr_channels=r.get("fsr_channels"),
                fsr_requester=r.get("fsr_requester", ""),
                alert_red=bool(r.get("alert_red", False)),
                complaint_channels=r.get("complaint_channels"),
                search_term=r.get("search", ""),
            )
            for r in new_rows
        ]
        return (fresh, set(), [], [])

    visited = set(visited_keys or ())
    deferred = set(deferred_keys or ())

    frontier_idx = -1
    if current_active_key:
        for i, r in enumerate(new_rows):
            if r["key"] == current_active_key:
                frontier_idx = i
                break
    if frontier_idx < 0:
        frontier_idx = max([i for i, r in enumerate(new_rows) if r["key"] in visited], default=-1)

    by_key = {e.key: e for e in current_entries}
    merged = []
    new_deferred = set()
    added_upcoming = []
    added_deferred = []

    for i, r in enumerate(new_rows):
        k = r["key"]
        if k in by_key:
            ent = by_key[k]
            ent.label = r["label"]
            ent.region = r.get("region", ent.region)
            old_set = {int(c) for c in (ent.channels or ())}
            new_set = {int(c) for c in (r["channels"] or ())}
            removed_chs = old_set - new_set
            added_chs = new_set - old_set
            ent.channels = list(r["channels"])
            if removed_chs:
                ent.cast_channels.difference_update(removed_chs)
                if hasattr(ent, "failed_channels"):
                    ent.failed_channels.difference_update(removed_chs)
            ent.has_fsr = bool(r.get("fsr", False))
            ent.fsr_channels = _normalize_fsr_channels(r.get("fsr_channels"))
            ent.fsr_requester = str(r.get("fsr_requester") or "")
            ent.alert_red = bool(r.get("alert_red", False))
            ent.complaint_channels = _normalize_fsr_channels(r.get("complaint_channels"))
            if r.get("search"):
                ent.search_term = str(r.get("search") or "").strip()
            if r.get("click_x") or r.get("click_y"):
                ent.click_x = r["click_x"]
                ent.click_y = r["click_y"]
            is_err = ("error" in (ent.status or "").lower())
            has_remaining_fail = bool(getattr(ent, "failed_channels", None))
            if k in deferred:
                ent.status = "Próximo ciclo"
                new_deferred.add(k)
            elif is_err and (removed_chs or added_chs) and not has_remaining_fail:
                if ent.channels and all(c in ent.cast_channels for c in ent.channels):
                    ent.status = "Casteado"
                else:
                    ent.status = "Pendiente"
            elif ent.status == "Casteado" and any(ch_v not in ent.cast_channels for ch_v in ent.channels):
                ent.status = "Pendiente" if (frontier_idx < 0 or i > frontier_idx) else "Nuevo CH"
            elif ent.status == "Nuevo CH" and ent.channels and all(ch_v in ent.cast_channels for ch_v in ent.channels):
                ent.status = "Casteado"
        else:
            ent = LiveMapEntry(
                k, r["label"], r["channels"],
                r.get("click_x", 0), r.get("click_y", 0),
                region=r.get("region", ""),
                has_fsr=bool(r.get("fsr", False)),
                fsr_channels=r.get("fsr_channels"),
                fsr_requester=r.get("fsr_requester", ""),
                alert_red=bool(r.get("alert_red", False)),
                complaint_channels=r.get("complaint_channels"),
                search_term=r.get("search", ""),
            )
            if frontier_idx >= 0 and i <= frontier_idx:
                ent.status = "Próximo ciclo"
                new_deferred.add(k)
                added_deferred.append(ent.label)
            else:
                ent.status = "Pendiente"
                added_upcoming.append(ent.label)
        merged.append(ent)

    return (merged, new_deferred, added_upcoming, added_deferred)
