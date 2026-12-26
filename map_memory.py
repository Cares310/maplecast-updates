"""
Memoria de rutas de mapas para MapleCast Live Board.

- Normaliza y compara nombres de mapa leídos por OCR (minimapa / resultados de SEARCH)
  contra el nombre buscado, exigiendo que el número final coincida (Zone 1 != Zone 2).
- Recuerda, por cada mapa: término de búsqueda que funcionó, texto del resultado correcto,
  nombre(s) que muestra el minimapa (alias aprendidos), éxitos/fallos y tiempos.
- Sin dependencias externas. Thread-safe. Persistencia JSON atómica.
"""

import difflib
import json
import os
import re
import threading
import time

_BURNING_RE = re.compile(r'^\s*(?:burning|burnig|burnlng|burnin|urning)\s+', re.IGNORECASE)

# Confusiones típicas de OCR en dígitos sueltos al final del nombre
_DIGIT_FIX = {"l": "1", "i": "1", "|": "1", "!": "1", "o": "0", "s": "5", "z": "2", "b": "8"}

# Nombres de interfaz/regiones/banners que JAMÁS pueden guardarse como alias de un mapa
_FORBIDDEN_ALIAS_TERMS = {
    "maplecast", "maplestory", "worldmap", "mapinfo", "questhelper",
    "channelchange", "grandis", "arcaneriver", "mapleworld", "burningstage",
    "stoproute", "gonow", "quickmove", "tallahart", "cernium", "burnium",
    "hotelarcs", "odium", "shangrila", "arteria", "carcion", "karote",
    "limina", "labyrinthofsuffering", "moonbridge", "esfera", "morass",
    "arcana", "lachelein", "chuchu", "vanishingjourney", "ludibrium",
    "victoriaisland", "elna", "minarforest",
}
_FORBIDDEN_ALIAS_SUBSTRS = ("maplecast", "maplestory", "worldmap", "questhelper")


def _is_valid_alias_candidate(clean):
    norm = normalize_map_name(clean)
    if len(norm) < 4 or norm.isdigit():
        return False
    if norm in _FORBIDDEN_ALIAS_TERMS:
        return False
    if any(sub in norm for sub in _FORBIDDEN_ALIAS_SUBSTRS):
        return False
    return True


def strip_burning(label):
    return _BURNING_RE.sub("", str(label or "")).strip()


def map_base_key(label):
    """Clave estable de memoria: minúsculas alfanuméricas sin prefijo 'Burning'."""
    return re.sub(r'[^a-z0-9]', '', strip_burning(label).lower())


def _fix_trailing_token(text):
    toks = str(text or "").strip().split()
    if not toks:
        return ""
    last = toks[-1]
    if len(last) == 1 and last.lower() in _DIGIT_FIX:
        toks[-1] = _DIGIT_FIX[last.lower()]
    return " ".join(toks)


def normalize_map_name(text):
    t = _fix_trailing_token(strip_burning(text))
    return re.sub(r'[^a-z0-9]', '', t.lower())


def map_suffix(text):
    t = _fix_trailing_token(strip_burning(text))
    m = re.search(r'(\d+(?:-\d+)?)\s*$', t)
    return m.group(1) if m else ""


def _letters_only(norm):
    return re.sub(r'\d+$', '', norm)


def name_similarity(ocr_text, label):
    """
    Devuelve (score 0..1, suffix_state) entre un texto OCR y un nombre de mapa.
    suffix_state: 'equal' | 'different' | 'none'
    """
    a = normalize_map_name(ocr_text)
    b = normalize_map_name(label)
    if not a or not b:
        return 0.0, "none"
    sa, sb = map_suffix(ocr_text), map_suffix(label)
    if sb and sa:
        suffix_state = "equal" if sa == sb else "different"
    elif sb and not sa:
        # El OCR puede incluir texto extra tras el número; buscar el sufijo exacto dentro
        suffix_state = "equal" if re.search(r'(?<!\d)' + re.escape(sb) + r'(?!\d)', a) else "none"
    else:
        suffix_state = "none"
    if b == a or (len(b) >= 3 and b in a):
        score = 1.0
    else:
        score = difflib.SequenceMatcher(None, a, b).ratio()
        # Comparar también sin números (para detectar 'mismo mapa base, otro número')
        la, lb = _letters_only(a), _letters_only(b)
        if la and lb and len(lb) >= 4 and (lb in la or la in lb):
            score = max(score, 0.9)
    return float(score), suffix_state


def is_name_match(ocr_text, label, min_score=0.82):
    score, suffix_state = name_similarity(ocr_text, label)
    if suffix_state == "different":
        return False
    if map_suffix(label) and suffix_state != "equal":
        return score >= 0.97
    return score >= min_score


def _is_contiguous_search_term(term, label="", minimap="", catalog_term=""):
    """Valida que el término SEARCH sea subcadena contigua (sin espacios) del mapa real o del catálogo."""
    t_cmp = re.sub(r"\s+", "", str(term or "")).strip().lower()
    if len(t_cmp) < 2:
        return False
    for cand in (label, minimap, catalog_term):
        c_cmp = re.sub(r"\s+", "", str(cand or "")).strip().lower()
        if c_cmp and t_cmp in c_cmp:
            return True
    return False


class MapRouteMemory:
    """Memoria persistente de rutas: qué buscar, qué fila elegir y cómo se llama el mapa en el minimapa."""

    MAX_MAPS = 400
    ALIAS_CONFIRMATIONS = 2

    def __init__(self, path, catalog_path=None):
        self.path = path
        self.catalog_path = catalog_path
        self._lock = threading.RLock()
        self.maps = {}
        self.catalog = {}
        self._catalog_alias_index = {}
        if catalog_path:
            self._load_catalog(catalog_path)
        self.load()

    def _load_catalog(self, catalog_path):
        if not catalog_path or not os.path.exists(catalog_path):
            return
        try:
            with open(catalog_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                return
            cat = {}
            alias_idx = {}
            for k, v in raw.items():
                if not isinstance(v, dict):
                    continue
                ck = str(k).strip().lower()
                if not ck:
                    continue
                entry = {
                    "key": ck,
                    "label": str(v.get("label") or ck),
                    "region": str(v.get("region") or ""),
                    "search_term": str(v.get("search_term") or ""),
                    "minimap_names": [str(x) for x in (v.get("minimap_names") or []) if str(x).strip()],
                    "web_aliases": [str(x) for x in (v.get("web_aliases") or []) if str(x).strip()],
                }
                cat[ck] = entry
                alias_idx[ck] = ck
                lk = map_base_key(entry["label"])
                if lk:
                    alias_idx[lk] = ck
                for wa in entry["web_aliases"]:
                    wk = map_base_key(wa)
                    if wk:
                        alias_idx[wk] = ck
                for mn in entry["minimap_names"]:
                    mk = map_base_key(mn)
                    if mk:
                        alias_idx.setdefault(mk, ck)
            with self._lock:
                self.catalog = cat
                self._catalog_alias_index = alias_idx
        except Exception:
            pass

    def catalog_count(self):
        with self._lock:
            return len(self.catalog)

    def catalog_lookup(self, key_or_label):
        raw = str(key_or_label or "").strip()
        if not raw:
            return None
        low = raw.lower()
        bk = map_base_key(raw)
        with self._lock:
            if low in self.catalog:
                return dict(self.catalog[low])
            ck = self._catalog_alias_index.get(low) or self._catalog_alias_index.get(bk)
            if ck and ck in self.catalog:
                return dict(self.catalog[ck])
        return None

    # ------------------------------------------------------------ persistencia
    def load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                with self._lock:
                    self.maps = {str(k): self._sanitize(v) for k, v in data.items() if isinstance(v, dict)}
                if self.sanitize_all():
                    self.save()
        except Exception:
            pass

    def sanitize_all(self):
        """Elimina alias prohibidos (ej. 'MapleCast', nombres de región) o duplicados entre varios mapas."""
        changed = False
        with self._lock:
            owners = {}  # norm -> set of map keys where it appears as alias or pending alias
            for mk, row in self.maps.items():
                # 1. Filtrar prohibidos / inválidos
                new_aliases = [a for a in row["aliases"] if _is_valid_alias_candidate(a)]
                if len(new_aliases) != len(row["aliases"]):
                    row["aliases"] = new_aliases
                    changed = True
                new_pending = {pk: pc for pk, pc in row["pending_aliases"].items() if _is_valid_alias_candidate(pk)}
                if len(new_pending) != len(row["pending_aliases"]):
                    row["pending_aliases"] = new_pending
                    changed = True
                for a in row["aliases"]:
                    owners.setdefault(normalize_map_name(a), set()).add(mk)
                for pk in row["pending_aliases"]:
                    owners.setdefault(normalize_map_name(pk), set()).add(mk)
            # 2. Eliminar alias compartidos por >= 2 mapas distintos (son regiones o UI)
            dup_norms = {n for n, ks in owners.items() if len(ks) >= 2}
            if dup_norms:
                for row in self.maps.values():
                    na = [a for a in row["aliases"] if normalize_map_name(a) not in dup_norms]
                    if len(na) != len(row["aliases"]):
                        row["aliases"] = na
                        changed = True
                    np_dict = {pk: pc for pk, pc in row["pending_aliases"].items() if normalize_map_name(pk) not in dup_norms}
                    if len(np_dict) != len(row["pending_aliases"]):
                        row["pending_aliases"] = np_dict
                        changed = True
        return changed

    @staticmethod
    def _sanitize(v):
        return {
            "label": str(v.get("label") or ""),
            "search_term": str(v.get("search_term") or ""),
            "result_text": str(v.get("result_text") or ""),
            "result_rank": int(v.get("result_rank") or 0),
            "aliases": [str(a) for a in (v.get("aliases") or []) if str(a).strip()][:6],
            "pending_aliases": {str(k): int(c) for k, c in (v.get("pending_aliases") or {}).items()},
            "ok": int(v.get("ok") or 0),
            "fail": int(v.get("fail") or 0),
            "wrong_map": int(v.get("wrong_map") or 0),
            "tp_avg": float(v.get("tp_avg") or 0.0),
            "last_ok_ts": float(v.get("last_ok_ts") or 0.0),
            "last_fail_ts": float(v.get("last_fail_ts") or 0.0),
            "last_error": str(v.get("last_error") or ""),
            "ai_learned": bool(v.get("ai_learned", False)),
            "ai_pending": dict(v.get("ai_pending") or {}) if isinstance(v.get("ai_pending"), dict) else {},
        }

    def save(self):
        if not self.path:
            return
        try:
            with self._lock:
                out = json.dumps(self.maps, indent=2, ensure_ascii=False)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(out)
            os.replace(tmp, self.path)
        except Exception:
            pass

    # ------------------------------------------------------------ acceso
    def _row_locked(self, key, label=""):
        k = str(key or "").strip().lower()
        if not k:
            return None
        row = self.maps.get(k)
        if row is None:
            if len(self.maps) >= self.MAX_MAPS:
                oldest = min(self.maps, key=lambda mk: (self.maps[mk]["ok"], self.maps[mk]["last_ok_ts"]))
                del self.maps[oldest]
            row = self._sanitize({"label": label or k})
            self.maps[k] = row
        elif label and not row["label"]:
            row["label"] = str(label)
        return row

    def get(self, key):
        with self._lock:
            row = self.maps.get(str(key or "").lower())
            return dict(row) if row else None

    def count(self):
        with self._lock:
            return len(self.maps)

    def best_search_term(self, key, default):
        k = str(key or "").lower()
        cat = self.catalog_lookup(k)
        cat_term = str((cat or {}).get("search_term") or "").strip()
        with self._lock:
            row = self.maps.get(k)
            if row and row["search_term"]:
                st = str(row["search_term"]).strip()
                lbl = str(row.get("label") or default or "")
                valid_st = (
                    st.lower() == str(default or "").strip().lower()
                    or _is_contiguous_search_term(st, lbl, catalog_term=cat_term)
                )
                if valid_st:
                    if row["ok"] >= 1 and row["ok"] >= row["fail"]:
                        return st
                    if row.get("ai_learned") and row["fail"] == 0:
                        return st
        if cat_term:
            return cat_term
        return default

    def invalidate_search_term(self, key, bad_term=""):
        """Limpia un search_term guardado que falló en SEARCH para volver al término real/catálogo."""
        k = str(key or "").strip().lower()
        bad_low = str(bad_term or "").strip().lower()
        changed = False
        with self._lock:
            row = self.maps.get(k)
            if row and row.get("search_term"):
                cur_low = str(row["search_term"]).strip().lower()
                if not bad_low or cur_low == bad_low:
                    row["search_term"] = ""
                    row["ai_learned"] = False
                    changed = True
        if changed:
            self.save()
        return changed

    def expected_names(self, key, label):
        names = [strip_burning(label)]
        k = str(key or "").lower()
        with self._lock:
            row = self.maps.get(k)
            if row:
                names.extend(row["aliases"])
        cat = self.catalog_lookup(k) or self.catalog_lookup(label)
        if cat:
            names.extend(cat.get("minimap_names") or [])
        dedup = []
        seen = set()
        for n in names:
            nn = normalize_map_name(n)
            if n and nn and nn not in seen:
                seen.add(nn)
                dedup.append(n)
        return dedup

    def learn_from_ai(
        self,
        key,
        label,
        suggested_search_term="",
        observed_minimap="",
        confidence=0.0,
        verified_arrival=False,
    ):
        """
        Autoaprendizaje IA protegido por 5 guardrails estrictos:
          1. Confianza mínima >= 0.80.
          2. Rechaza términos de UI / nombres de región prohibidos.
          3. Bloquea cualquier discrepancia de sufijo numérico (ej. Night Road 1 != 3).
          4. Rechaza colisiones exactas con otro mapa conocido en memoria o catálogo.
          5. Cuarentena: si verified_arrival=False, guarda en ai_pending sin tocar la ruta activa.
        Devuelve (accepted: bool, reason: str).
        """
        # Guardrail 1: confianza mínima
        try:
            conf = float(confidence)
        except Exception:
            conf = 0.0
        if conf < 0.80:
            return (False, "low_confidence")

        k = str(key or "").strip().lower()
        if not k:
            return (False, "empty_key")

        obs_raw = str(observed_minimap or "").strip()
        obs = re.sub(r"\s+", " ", obs_raw).strip()[:48] if obs_raw else ""
        clean_term = re.sub(r"\s+", "", str(suggested_search_term or "")).strip()[-20:]

        # Guardrail 2: filtro anti-UI / anti-región
        if obs and not _is_valid_alias_candidate(obs):
            obs = ""
            if not clean_term:
                return (False, "forbidden_term")

        if not obs and not clean_term:
            return (False, "empty")

        # Guardrail 3: bloqueo estricto de sufijo numérico
        tgt_suf = map_suffix(label)
        if tgt_suf:
            if obs:
                obs_suf = map_suffix(obs)
                if obs_suf and obs_suf != tgt_suf:
                    return (False, "suffix_mismatch")
            if clean_term:
                term_suf = map_suffix(clean_term)
                if term_suf and term_suf != tgt_suf:
                    return (False, "suffix_mismatch")

        # Guardrail 2b: MapleStory SEARCH exige subcadena contigua (rechaza abreviaturas inventadas como 'Library4')
        cat_entry = self.catalog_lookup(k) or self.catalog_lookup(label)
        cat_term = str((cat_entry or {}).get("search_term") or "").strip()
        if clean_term and not _is_contiguous_search_term(clean_term, label, obs, cat_term):
            clean_term = ""
            if not obs:
                return (False, "non_contiguous_term")

        with self._lock:
            # Guardrail 4: colisión cruzada con otro mapa conocido (memoria o catálogo)
            if obs:
                obs_norm = normalize_map_name(obs)
                for other_k, other_row in self.maps.items():
                    if other_k == k:
                        continue
                    known_others = [other_row["label"]] + list(other_row["aliases"])
                    if any(normalize_map_name(nm) == obs_norm for nm in known_others if nm):
                        return (False, "cross_map_collision")
                self_cat_k = self._catalog_alias_index.get(k) or self._catalog_alias_index.get(map_base_key(label))
                for cat_k, cat_row in self.catalog.items():
                    if cat_k == k or (self_cat_k and cat_k == self_cat_k):
                        continue
                    cat_names = [cat_row["label"]] + list(cat_row["minimap_names"]) + list(cat_row["web_aliases"])
                    if any(normalize_map_name(nm) == obs_norm for nm in cat_names if nm):
                        return (False, "cross_map_collision")

            row = self._row_locked(k, label)
            if row is None:
                return (False, "empty_key")

            # Guardrail 5: cuarentena hasta llegada verificada
            if not verified_arrival:
                row["ai_pending"] = {
                    "search_term": clean_term,
                    "alias": obs,
                    "confidence": round(conf, 3),
                    "ts": time.time(),
                }
                status = "quarantined"
            else:
                changed = False
                if clean_term:
                    row["search_term"] = clean_term
                    changed = True
                if obs and not is_name_match(obs, label):
                    obs_norm = normalize_map_name(obs)
                    if not any(normalize_map_name(a) == obs_norm for a in row["aliases"]):
                        row["aliases"].append(obs)
                        row["aliases"] = row["aliases"][-6:]
                    changed = True
                if changed:
                    row["ai_learned"] = True
                row["ai_pending"] = {}
                status = "learned"
        self.save()
        return (True, status)

    # ------------------------------------------------------------ aprendizaje
    def record_success(self, key, label, search_term="", result_text="", result_rank=None, minimap_name="", tp_sec=0.0):
        with self._lock:
            row = self._row_locked(key, label)
            if row is None:
                return
            row["label"] = str(label or row["label"])
            row["ok"] += 1
            row["last_ok_ts"] = time.time()
            if search_term:
                row["search_term"] = str(search_term)
            if result_text:
                row["result_text"] = str(result_text)[:60]
            if result_rank is not None:
                row["result_rank"] = int(result_rank)
            if tp_sec and tp_sec > 0.2:
                n = max(1, min(row["ok"], 20))
                row["tp_avg"] = row["tp_avg"] + (float(tp_sec) - row["tp_avg"]) / n if row["tp_avg"] else float(tp_sec)
            if minimap_name and not is_name_match(minimap_name, label):
                self._observe_alias_locked(row, minimap_name)
        self.save()

    def record_failure(self, key, label, reason="", wrong_map=False):
        with self._lock:
            row = self._row_locked(key, label)
            if row is None:
                return
            row["fail"] += 1
            row["last_fail_ts"] = time.time()
            row["last_error"] = str(reason or "")[:140]
            if wrong_map:
                row["wrong_map"] += 1
        self.save()

    def _observe_alias_locked(self, row, name):
        lines = [ln.strip() for ln in re.split(r'[\r\n]+', str(name or "")) if ln.strip()]
        raw = lines[-1] if lines else ""
        clean = re.sub(r'\s+', ' ', raw).strip()[:48]
        if not _is_valid_alias_candidate(clean):
            return
        norm = normalize_map_name(clean)
        if any(normalize_map_name(a) == norm for a in row["aliases"]):
            return
        # Guardia cruzada: si este texto ya apareció en OTRO mapa, es UI/región compartida -> purgar y rechazar
        shared_found = False
        for other_row in self.maps.values():
            if other_row is row:
                continue
            if any(normalize_map_name(a) == norm for a in other_row["aliases"]) or any(
                normalize_map_name(pk) == norm for pk in other_row["pending_aliases"]
            ):
                shared_found = True
                other_row["aliases"] = [a for a in other_row["aliases"] if normalize_map_name(a) != norm]
                other_row["pending_aliases"] = {
                    pk: pc for pk, pc in other_row["pending_aliases"].items() if normalize_map_name(pk) != norm
                }
        if shared_found:
            row["pending_aliases"].pop(clean, None)
            return
        cnt = row["pending_aliases"].get(clean, 0) + 1
        if cnt >= self.ALIAS_CONFIRMATIONS:
            row["aliases"].append(clean)
            row["aliases"] = row["aliases"][-6:]
            row["pending_aliases"].pop(clean, None)
        else:
            row["pending_aliases"][clean] = cnt
            if len(row["pending_aliases"]) > 6:
                for k in list(row["pending_aliases"])[:-6]:
                    row["pending_aliases"].pop(k, None)

    def observe_minimap_name(self, key, label, name):
        with self._lock:
            row = self._row_locked(key, label)
            if row is not None:
                self._observe_alias_locked(row, name)
        self.save()

    def forget(self, key):
        with self._lock:
            self.maps.pop(str(key or "").lower(), None)
        self.save()

    def clear(self):
        with self._lock:
            self.maps = {}
        self.save()

    # ------------------------------------------------------------ verificación
    def lookup_by_name(self, ocr_text, exclude_key=None):
        """Busca qué mapa conocido corresponde a un texto OCR (por nombre o alias)."""
        best = None
        with self._lock:
            items = list(self.maps.items())
        for k, row in items:
            if exclude_key and k == exclude_key:
                continue
            for nm in [row["label"]] + [a for a in row["aliases"] if _is_valid_alias_candidate(a)]:
                if nm and is_name_match(ocr_text, nm, min_score=0.88):
                    sc, _ = name_similarity(ocr_text, nm)
                    if best is None or sc > best[0]:
                        best = (sc, k, row["label"] or k)
        return (best[1], best[2]) if best else None

    def verify_name(self, ocr_text, target_label, target_key, known_labels=None, town_name=""):
        """
        Compara lo que dice el minimapa con el mapa objetivo.
        Devuelve (verdict, detail, other_key) con verdict en 'match' | 'mismatch' | 'unknown'.
        Solo devuelve 'mismatch' cuando hay evidencia fuerte (otro mapa conocido, ciudad o mismo
        mapa base con otro número) para no frenar el recorrido por ruido de OCR.
        """
        txt = str(ocr_text or "").strip()
        if len(normalize_map_name(txt)) < 2:
            return "unknown", "sin texto legible", None
        lines = [ln for ln in re.split(r'[\r\n]+', txt) if ln.strip()] or [txt]
        candidates = lines + ([" ".join(lines)] if len(lines) > 1 else [])

        for nm in self.expected_names(target_key, target_label):
            for cand in candidates:
                if is_name_match(cand, nm):
                    return "match", cand.strip(), None

        if town_name:
            for cand in candidates:
                if is_name_match(cand, town_name, min_score=0.86):
                    return "mismatch", f"ciudad '{cand.strip()}'", "town"

        target_base = strip_burning(target_label)
        for cand in candidates:
            sc, suffix_state = name_similarity(cand, target_base)
            if suffix_state == "different" and sc >= 0.85:
                return "mismatch", f"mismo mapa base pero otro número: '{cand.strip()}'", map_base_key(cand)

        for lbl in (known_labels or []):
            if not lbl or map_base_key(lbl) == target_key:
                continue
            for cand in candidates:
                if is_name_match(cand, lbl, min_score=0.9):
                    return "mismatch", f"estás en '{strip_burning(lbl)}'", map_base_key(lbl)

        for cand in candidates:
            hit = self.lookup_by_name(cand, exclude_key=target_key)
            if hit is not None:
                return "mismatch", f"estás en '{hit[1]}'", hit[0]

        return "unknown", txt.replace("\n", " / ")[:60], None

    def pick_result_row(self, rows, target_label, target_key):
        """
        rows: lista de (texto, y_abs) leídos por OCR en la lista de SEARCH (de arriba a abajo).
        Devuelve (index, texto, score) de la fila que corresponde al mapa, o None.
        """
        if not rows:
            return None
        names = self.expected_names(target_key, target_label)
        with self._lock:
            row = self.maps.get(str(target_key or "").lower())
            remembered = row["result_text"] if row else ""
        if remembered:
            names.append(remembered)
        best = None
        for idx, (txt, _y) in enumerate(rows):
            for nm in names:
                sc, suffix_state = name_similarity(txt, nm)
                if suffix_state == "different":
                    continue
                exact = normalize_map_name(txt) == normalize_map_name(nm)
                if not (exact or is_name_match(txt, nm, min_score=0.8)):
                    continue
                # Preferir coincidencias exactas (ej. 'B4' sobre 'Aspire Industries B4')
                rank = sc + (0.5 if exact else 0.0) - (0.002 * idx)
                if best is None or rank > best[0]:
                    best = (rank, idx, txt, sc)
        if best is None:
            return None
        return best[1], best[2], best[3]

    def snapshot_rows(self):
        with self._lock:
            out = []
            for k, r in self.maps.items():
                tot = r["ok"] + r["fail"]
                out.append({
                    "key": k,
                    "label": r["label"] or k,
                    "search_term": r["search_term"],
                    "result_text": r["result_text"],
                    "aliases": list(r["aliases"]),
                    "ok": r["ok"],
                    "fail": r["fail"],
                    "wrong_map": r["wrong_map"],
                    "success_pct": (100.0 * r["ok"] / tot) if tot else 0.0,
                    "tp_avg": r["tp_avg"],
                    "last_ok_ts": r["last_ok_ts"],
                    "last_error": r["last_error"],
                    "ai_learned": bool(r.get("ai_learned", False)),
                })
        out.sort(key=lambda x: (-x["fail"], x["label"].lower()))
        return out
