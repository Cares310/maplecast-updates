"""
Módulo de métricas reales de sesión, registro de errores/soluciones, auto-aprendizaje,
gráficos PNG para Discord y estimador de carga en vivo para Soni3Laws.
Thread-safe, sin dependencias obligatorias externas.
"""

import collections
import csv
import io
import json
import os
import re
import threading
import time

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:
    Image = None
    ImageDraw = None
    ImageFont = None


ERROR_KIND_LABELS = {
    "map_error": "Error de mapa",
    "channel_error": "Error de canal",
    "minimap_mismatch": "Mapa incorrecto",
    "clipboard": "Portapapeles",
    "death": "Muerte",
    "esc_menu": "Menú Escape",
    "go_now": "Ruta (Go Now)",
    "relogin": "Reconexión",
    "fsr_fail": "FSR",
    "guardian": "Guardián",
    "map_recovered": "Recuperado",
    "exception": "Excepción",
    "other": "Incidente",
}


class SessionMetricsTracker:
    """Registra métricas reales de ejecución, rendimiento por mapa, rachas, percentiles e historial diario."""

    DEFAULT_TP_SEC = 3.2
    DEFAULT_CH_SEC = 5.8

    def __init__(self, history_path=None):
        self._lock = threading.RLock()
        self.history_path = history_path
        self.lifetime = self._empty_lifetime()
        self._persisted_events = []
        self.learned_rules = {}
        self._telemetry_sink = None
        self._load_history()
        self.reset()

    def set_telemetry_sink(self, sink):
        self._telemetry_sink = sink

    def _emit_telemetry(self, payload):
        sink = getattr(self, "_telemetry_sink", None)
        if sink is not None:
            try:
                sink(payload)
            except Exception:
                pass

    @staticmethod
    def _today_str():
        return time.strftime("%Y-%m-%d")

    @classmethod
    def _empty_lifetime(cls):
        return {
            "today_date": cls._today_str(),
            "today_rounds": 0,
            "today_channels": 0,
            "today_fsr": 0,
            "total_rounds": 0,
            "total_channels": 0,
            "total_fsr": 0,
            "best_clean_streak": 0,
        }

    def _roll_day_locked(self):
        today = self._today_str()
        if self.lifetime.get("today_date") != today:
            self.lifetime["today_date"] = today
            self.lifetime["today_rounds"] = 0
            self.lifetime["today_channels"] = 0
            self.lifetime["today_fsr"] = 0

    def _load_history(self):
        if not self.history_path or not os.path.exists(self.history_path):
            return
        try:
            with open(self.history_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                with self._lock:
                    base = self._empty_lifetime()
                    for k in base:
                        if k == "today_date":
                            base[k] = str(data.get(k) or base[k])
                        else:
                            try:
                                base[k] = max(0, int(data.get(k) or 0))
                            except (TypeError, ValueError):
                                base[k] = 0
                    self.lifetime = base
                    self._roll_day_locked()
                    ev_raw = data.get("recent_events")
                    if isinstance(ev_raw, list):
                        self._persisted_events = [e for e in ev_raw if isinstance(e, dict)][-40:]
                    lr_raw = data.get("learned_rules")
                    if isinstance(lr_raw, dict):
                        self.learned_rules = {
                            str(k): dict(v) for k, v in lr_raw.items() if isinstance(v, dict)
                        }
        except Exception:
            pass

    def _save_history_locked(self):
        if not self.history_path:
            return
        try:
            save_obj = dict(self.lifetime)
            if hasattr(self, "recent_events"):
                save_obj["recent_events"] = list(self.recent_events)[-40:]
            else:
                save_obj["recent_events"] = list(self._persisted_events)[-40:]
            save_obj["learned_rules"] = dict(getattr(self, "learned_rules", None) or {})
            payload = json.dumps(save_obj, indent=2, ensure_ascii=False)
            tmp = self.history_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
            os.replace(tmp, self.history_path)
        except Exception:
            pass

    def reset(self):
        with self._lock:
            self.session_start_ts = time.time()
            self.rounds_started = 0
            self.rounds_completed = 0
            self.round_durations = []
            self.round_history = collections.deque(maxlen=30)
            self.maps_ok = 0
            self.maps_failed = 0
            self.maps_recovered = 0
            self.channels_ok = 0
            self.channels_failed = 0
            self.channel_errors_by_ch = {}

            self.fsr_detected = 0
            self.fsr_cast_ok = 0
            self.fsr_skipped_cd = 0
            self.fsr_web_confirmed = 0

            self.frenzy_casts = 0
            self.frenzy_recasts = 0
            self.combat_jumps = 0
            self.defensive_buffs = 0
            self.deaths_revived = 0
            self.escape_menus_closed = 0
            self.go_now_clicks = 0
            self.guardian_alerts = 0
            self.guardian_resumes = 0
            self.discord_sent = 0

            self.stale_clipboard_caught = 0
            self.wrong_map_prevented = 0
            self.minimap_checks_ok = 0
            self.minimap_checks_mismatch = 0
            self.screen_recoveries = 0
            self.exceptions_caught = 0

            self.current_clean_streak = 0
            self.best_clean_streak = int(self.lifetime.get("best_clean_streak") or 0)
            self.total_town_wait_sec = 0.0

            self.familiar_f7_recharges = 0
            self.last_familiar_gauge = None
            self.last_familiar_ts = 0.0

            self.teleport_times = collections.deque(maxlen=80)
            self.channel_times = collections.deque(maxlen=80)
            self.cc_open_ms_times = collections.deque(maxlen=80)
            self.cc_switch_times = collections.deque(maxlen=80)
            self.stream_frozen_count = 0
            self.per_map = {}
            self.recent_events = collections.deque(list(getattr(self, "_persisted_events", ()) or ()), maxlen=100)
            self.error_breakdown = {}
            self._error_counts = {}

    def _ensure_map_locked(self, map_key, label=None):
        k = str(map_key or "").strip().lower()
        if not k:
            return None
        row = self.per_map.get(k)
        if row is None:
            row = {
                "key": k,
                "label": str(label or k),
                "visits": 0,
                "channels_ok": 0,
                "errors": 0,
                "complaints": 0,
                "fsr_count": 0,
                "total_sec": 0.0,
                "last_status": "Pendiente",
            }
            self.per_map[k] = row
        elif label:
            row["label"] = str(label)
        return row

    def record_round_start(self):
        with self._lock:
            self.rounds_started += 1

    def record_round_complete(
        self,
        duration_sec,
        maps_visited=0,
        channels_cast=0,
        errors=0,
        recovered=0,
        aborted=False,
        round_num=None,
    ):
        with self._lock:
            dur = max(0.0, float(duration_sec or 0.0))
            err_n = max(0, int(errors or 0))
            rec_n = max(0, int(recovered or 0))
            is_aborted = bool(aborted)
            if not is_aborted:
                self.rounds_completed += 1
                self.round_durations.append(dur)
            if err_n == 0 and not is_aborted:
                self.current_clean_streak += 1
                if self.current_clean_streak > self.best_clean_streak:
                    self.best_clean_streak = self.current_clean_streak
                if self.best_clean_streak > self.lifetime.get("best_clean_streak", 0):
                    self.lifetime["best_clean_streak"] = self.best_clean_streak
            else:
                self.current_clean_streak = 0

            self.round_history.append({
                "round": int(round_num) if round_num is not None else max(1, self.rounds_started),
                "ts": time.time(),
                "duration_sec": dur,
                "maps": max(0, int(maps_visited or 0)),
                "channels": max(0, int(channels_cast or 0)),
                "errors": err_n,
                "recovered": rec_n,
                "aborted": is_aborted,
            })

            if not is_aborted:
                self._roll_day_locked()
                self.lifetime["today_rounds"] += 1
                self.lifetime["total_rounds"] += 1
            self._save_history_locked()
            round_ev = {
                "kind": "round_end",
                "title": f"Ronda #{int(round_num) if round_num is not None else max(1, self.rounds_started)}",
                "duration_sec": dur,
                "ok": not is_aborted,
                "resolved": not is_aborted,
            }
        self._emit_telemetry(round_ev)

    def record_town_wait(self, seconds):
        with self._lock:
            self.total_town_wait_sec += max(0.0, float(seconds or 0.0))

    def record_teleport(self, map_key, label, ok, elapsed_sec=0.0):
        with self._lock:
            dur = max(0.0, float(elapsed_sec or 0.0))
            row = self._ensure_map_locked(map_key, label)
            if ok:
                self.maps_ok += 1
                if dur > 0.2:
                    self.teleport_times.append(dur)
                if row is not None:
                    row["visits"] += 1
                    row["total_sec"] += dur
                    row["last_status"] = "OK"
            else:
                self.maps_failed += 1
                if row is not None:
                    row["errors"] += 1
                    row["total_sec"] += dur
                    row["last_status"] = "Error Mapa"

    @staticmethod
    def percentile(vals, p):
        arr = sorted(float(x) for x in (vals or ()) if x is not None and float(x) > 0)
        if not arr:
            return 0.0
        idx = int(round((max(0.0, min(100.0, float(p))) / 100.0) * (len(arr) - 1)))
        return arr[idx]

    def record_channel(self, map_key, label, ok, elapsed_sec=0.0, channel=None, meta=None, emit_telemetry=True):
        with self._lock:
            dur = max(0.0, float(elapsed_sec or 0.0))
            row = self._ensure_map_locked(map_key, label)
            if ok:
                self.channels_ok += 1
                if dur > 0.2:
                    self.channel_times.append(dur)
                if row is not None:
                    row["channels_ok"] += 1
                    row["total_sec"] += dur
                self._roll_day_locked()
                self.lifetime["today_channels"] += 1
                self.lifetime["total_channels"] += 1
            else:
                self.channels_failed += 1
                if channel is not None:
                    try:
                        ch_int = int(channel)
                        if 1 <= ch_int <= 31:
                            self.channel_errors_by_ch[ch_int] = self.channel_errors_by_ch.get(ch_int, 0) + 1
                    except (TypeError, ValueError):
                        pass
                if row is not None:
                    row["errors"] += 1
                    row["total_sec"] += dur
                    row["last_status"] = "Error Canal"
            ch_ev = {
                "kind": "channel_ok" if ok else "channel_error",
                "title": f"{label or map_key} CH.{channel if channel is not None else '?'}",
                "map_key": self._norm_key(map_key or label),
                "map_label": str(label or ""),
                "channel": channel,
                "duration_sec": dur,
                "ok": bool(ok),
                "resolved": bool(ok),
            }
            if isinstance(meta, dict):
                clean_meta = {k: v for k, v in meta.items() if v is not None}
                if clean_meta:
                    ch_ev["verify_meta"] = clean_meta
                if clean_meta.get("cc_open_ms") is not None and float(clean_meta["cc_open_ms"]) > 0:
                    self.cc_open_ms_times.append(float(clean_meta["cc_open_ms"]))
                if clean_meta.get("cc_switch_sec") is not None and float(clean_meta["cc_switch_sec"]) > 0:
                    self.cc_switch_times.append(float(clean_meta["cc_switch_sec"]))
                if clean_meta.get("stream_frozen") is True:
                    self.stream_frozen_count += 1
        if emit_telemetry:
            self._emit_telemetry(ch_ev)

    def record_map_recovered(self, map_key):
        with self._lock:
            self.maps_recovered += 1
            row = self._ensure_map_locked(map_key)
            if row is not None:
                row["last_status"] = "Recuperado"

    def record_complaint(self, map_key, label):
        with self._lock:
            row = self._ensure_map_locked(map_key, label)
            if row is not None:
                row["complaints"] += 1
                row["last_status"] = "Alerta Web"

    def record_fsr(self, event_kind, map_key=None, label=None):
        with self._lock:
            if event_kind == "detected":
                self.fsr_detected += 1
            elif event_kind == "cast":
                self.fsr_cast_ok += 1
                row = self._ensure_map_locked(map_key, label)
                if row is not None:
                    row["fsr_count"] += 1
                self._roll_day_locked()
                self.lifetime["today_fsr"] += 1
                self.lifetime["total_fsr"] += 1
            elif event_kind == "cd_skip":
                self.fsr_skipped_cd += 1
            elif event_kind == "web_ack":
                self.fsr_web_confirmed += 1
        if event_kind == "cast":
            self._emit_telemetry({
                "kind": "fsr_ok",
                "title": f"FSR {label or map_key or ''}".strip(),
                "map_key": self._norm_key(map_key or label),
                "map_label": str(label or ""),
                "ok": True,
                "resolved": True,
            })

    def record_frenzy(self, recast=False):
        with self._lock:
            self.frenzy_casts += 1
            if recast:
                self.frenzy_recasts += 1

    def record_incident(self, kind):
        with self._lock:
            if kind == "death":
                self.deaths_revived += 1
            elif kind == "esc_menu":
                self.escape_menus_closed += 1
            elif kind == "go_now":
                self.go_now_clicks += 1
            elif kind == "combat_jump":
                self.combat_jumps += 1
            elif kind == "defensive_buff":
                self.defensive_buffs += 1
            elif kind == "guardian":
                self.guardian_alerts += 1
            elif kind == "guardian_resume":
                self.guardian_resumes += 1
            elif kind == "discord":
                self.discord_sent += 1
            elif kind == "stale_clipboard":
                self.stale_clipboard_caught += 1
            elif kind == "wrong_map":
                self.wrong_map_prevented += 1
            elif kind == "minimap_ok":
                self.minimap_checks_ok += 1
            elif kind == "minimap_mismatch":
                self.minimap_checks_mismatch += 1
            elif kind == "screen_recovery":
                self.screen_recoveries += 1
            elif kind == "exception":
                self.exceptions_caught += 1

    @staticmethod
    def _norm_key(val):
        return re.sub(r"[^a-z0-9]", "", str(val or "").lower())

    @staticmethod
    def _rule_id(rule_type, map_key="", channel=None):
        mk = re.sub(r"[^a-z0-9]", "", str(map_key or "").lower()) or "global"
        if rule_type == "strict_channel" and channel is not None:
            try:
                return f"{rule_type}:{mk}:{int(channel)}"
            except (TypeError, ValueError):
                return f"{rule_type}:{mk}:0"
        return f"{rule_type}:{mk}"

    def _evaluate_learning_locked(self, kind, map_key="", map_label="", channel=None):
        """Genera o refuerza reglas persistentes cuando un error se repite >= 2 veces."""
        mk = self._norm_key(map_key or map_label)
        if not mk:
            return ""
        ch_int = None
        if channel is not None:
            try:
                ch_int = int(channel)
                if not (1 <= ch_int <= 31):
                    ch_int = None
            except (TypeError, ValueError):
                ch_int = None

        target_pair = (mk, ch_int) if (kind == "channel_error" and ch_int is not None) else (mk, 0)
        ck = (kind, target_pair)
        self._error_counts[ck] = int(self._error_counts.get(ck, 0)) + 1
        cnt = self._error_counts[ck]
        if cnt < 2:
            return ""

        label_disp = str(map_label or mk)
        rule_spec = None
        if kind in ("map_error", "minimap_mismatch"):
            rule_spec = (
                "strict_map",
                mk,
                None,
                label_disp,
                "Error de mapa" if kind == "map_error" else "Minimapa",
                "Pausa extra (+0.35s) al hacer teleport.",
            )
        elif kind == "channel_error" and ch_int is not None:
            rule_spec = (
                "strict_channel",
                mk,
                ch_int,
                f"{label_disp} · CH.{ch_int:02d}",
                "Error de canal",
                "Verificación estricta + confirmar Frenzy.",
            )
        elif kind == "death":
            rule_spec = (
                "death_prone_map",
                mk,
                None,
                label_disp,
                "Muertes",
                "Buff defensivo + confirmar Frenzy.",
            )
        elif kind == "clipboard":
            rule_spec = (
                "clipboard_guard_map",
                mk,
                None,
                label_disp,
                "Portapapeles",
                "Limpieza extra de portapapeles al pegar.",
            )

        if rule_spec is None:
            return ""
        rtype, r_mk, r_ch, t_disp, issue_lbl, action_desc = rule_spec
        rid = self._rule_id(rtype, r_mk, r_ch)
        now = time.time()
        existing = self.learned_rules.get(rid)
        if existing is None:
            self.learned_rules[rid] = {
                "id": rid,
                "rule_type": rtype,
                "map_key": r_mk,
                "channel": r_ch,
                "target": t_disp,
                "issue": issue_lbl,
                "action_desc": action_desc,
                "trigger_count": cnt,
                "prevented_count": 0,
                "created_at": now,
                "updated_at": now,
            }
        else:
            existing["target"] = t_disp
            existing["trigger_count"] = max(int(existing.get("trigger_count", 0)), cnt)
            existing["updated_at"] = now
        return rid

    def record_event(
        self,
        kind,
        title,
        cause,
        solution,
        map_key="",
        map_label="",
        channel=None,
        resolved=True,
        rule_learned="",
        emit_telemetry=True,
    ):
        """Registra un incidente con su causa, solución aplicada y evalúa auto-aprendizaje."""
        with self._lock:
            k_norm = str(kind or "other").strip().lower()
            if k_norm not in ERROR_KIND_LABELS:
                k_norm = "other"
            mk = self._norm_key(map_key or map_label)
            ch_val = None
            if channel is not None:
                try:
                    c_i = int(channel)
                    if 1 <= c_i <= 31:
                        ch_val = c_i
                except (TypeError, ValueError):
                    ch_val = str(channel).strip()[:16] or None

            learned_id = rule_learned
            if not learned_id and k_norm != "map_recovered":
                learned_id = self._evaluate_learning_locked(
                    k_norm, map_key=mk, map_label=map_label, channel=ch_val
                )

            ev = {
                "ts": time.time(),
                "kind": k_norm,
                "title": str(title or ERROR_KIND_LABELS[k_norm])[:80],
                "cause": str(cause or "")[:180],
                "solution": str(solution or "")[:180],
                "map_key": mk,
                "map_label": str(map_label or "")[:64],
                "channel": ch_val,
                "resolved": bool(resolved),
                "rule_learned": str(learned_id or ""),
            }
            self.recent_events.append(ev)
            self._persisted_events = list(self.recent_events)[-40:]

            if k_norm != "map_recovered":
                bd = self.error_breakdown.get(k_norm)
                if bd is None:
                    bd = {"count": 0, "resolved": 0}
                    self.error_breakdown[k_norm] = bd
                bd["count"] += 1
                if resolved:
                    bd["resolved"] += 1
            self._save_history_locked()
        if emit_telemetry:
            self._emit_telemetry({
                "kind": ev["kind"],
                "title": ev["title"],
                "cause": ev["cause"],
                "solution": ev["solution"],
                "map_key": ev["map_key"],
                "map_label": ev["map_label"],
                "channel": ev["channel"],
                "ok": True if ev["kind"] == "map_recovered" else False,
                "resolved": ev["resolved"],
                "ts": ev["ts"],
            })
        return ev

    def has_rule(self, rule_type, map_key="", channel=None):
        with self._lock:
            rid = self._rule_id(rule_type, map_key, channel)
            return rid in self.learned_rules

    def record_rule_prevented(self, rule_type, map_key="", channel=None):
        with self._lock:
            rid = self._rule_id(rule_type, map_key, channel)
            rule = self.learned_rules.get(rid)
            if rule is None:
                return False
            rule["prevented_count"] = int(rule.get("prevented_count", 0)) + 1
            rule["updated_at"] = time.time()
            self._save_history_locked()
            return True

    def get_learned_rules(self):
        with self._lock:
            items = [dict(v) for v in self.learned_rules.values()]
            items.sort(key=lambda r: (-int(r.get("trigger_count", 0)), -int(r.get("prevented_count", 0)), str(r.get("target", ""))))
            return items

    def clear_learned_rules(self):
        with self._lock:
            self.learned_rules = {}
            self._error_counts = {}
            self._save_history_locked()

    def clear_strict_channel_rules(self, map_key, channels=None):
        """Elimina reglas strict_channel (y contadores de channel_error) para un mapa o canales que salieron de la web."""
        mk = self._norm_key(map_key)
        if not mk:
            return False
        removed = False
        with self._lock:
            if channels is None:
                for rid in [
                    k for k, v in self.learned_rules.items()
                    if v.get("rule_type") == "strict_channel" and self._norm_key(v.get("map_key")) == mk
                ]:
                    self.learned_rules.pop(rid, None)
                    removed = True
                for ck in [
                    k for k in self._error_counts.keys()
                    if isinstance(k, tuple) and len(k) == 2 and k[0] == "channel_error"
                    and isinstance(k[1], tuple) and len(k[1]) == 2 and k[1][0] == mk
                ]:
                    self._error_counts.pop(ck, None)
                    removed = True
            else:
                for ch in channels:
                    try:
                        ch_int = int(ch)
                    except (TypeError, ValueError):
                        continue
                    if not (1 <= ch_int <= 31):
                        continue
                    rid = self._rule_id("strict_channel", mk, ch_int)
                    if rid in self.learned_rules:
                        self.learned_rules.pop(rid, None)
                        removed = True
                    ck = ("channel_error", (mk, ch_int))
                    if ck in self._error_counts:
                        self._error_counts.pop(ck, None)
                        removed = True
            if removed:
                self._save_history_locked()
        return removed

    def record_familiar(self, gauge_val=None, recharged=False):
        with self._lock:
            if gauge_val is not None:
                self.last_familiar_gauge = int(gauge_val)
            self.last_familiar_ts = time.time()
            if recharged:
                self.familiar_f7_recharges += 1

    @staticmethod
    def _percentile(values, pct):
        if not values:
            return 0.0
        s = sorted(float(v) for v in values)
        if len(s) == 1:
            return s[0]
        idx = (max(0.0, min(100.0, float(pct))) / 100.0) * (len(s) - 1)
        lo = int(idx)
        hi = min(len(s) - 1, lo + 1)
        frac = idx - lo
        return s[lo] + (s[hi] - s[lo]) * frac

    def _avg_tp_locked(self):
        if len(self.teleport_times) >= 3:
            return sum(self.teleport_times) / len(self.teleport_times)
        return self.DEFAULT_TP_SEC

    def _avg_ch_locked(self):
        if len(self.channel_times) >= 3:
            return sum(self.channel_times) / len(self.channel_times)
        return self.DEFAULT_CH_SEC

    def estimate_cycle_seconds(self, num_maps, num_channels):
        """Estima segundos totales para recorrer la tabla actual según promedios reales."""
        with self._lock:
            n_maps = max(0, int(num_maps or 0))
            n_ch = max(0, int(num_channels or 0))
            if n_maps == 0 and n_ch == 0:
                return 0.0
            avg_tp = self._avg_tp_locked()
            avg_ch = self._avg_ch_locked()
            return (n_maps * avg_tp) + (n_ch * avg_ch) + (4.0 if n_maps > 0 else 0.0)

    def estimate_8min_capacity(self):
        """Estima (mapas, canales) posibles en 480s usando velocidad real (o default)."""
        with self._lock:
            avg_tp = self._avg_tp_locked()
            avg_ch = self._avg_ch_locked()
            ratio = 1.6
            if self.maps_ok >= 3 and self.channels_ok >= 3:
                ratio = max(1.0, min(5.0, self.channels_ok / float(self.maps_ok)))
            cost_per_map = avg_tp + (ratio * avg_ch)
            if cost_per_map <= 0.1:
                return (0, 0)
            maps_cap = max(1, int(476.0 / cost_per_map))
            ch_cap = max(1, int(round(maps_cap * ratio)))
            return (maps_cap, ch_cap)

    def get_snapshot(self):
        with self._lock:
            self._roll_day_locked()
            uptime = max(0.0, time.time() - self.session_start_ts)
            total_ch = self.channels_ok + self.channels_failed
            success_pct = (100.0 * self.channels_ok / total_ch) if total_ch > 0 else 100.0

            total_maps = self.maps_ok + self.maps_failed
            map_success_pct = (100.0 * self.maps_ok / total_maps) if total_maps > 0 else 100.0
            first_try_ok = max(0, self.maps_ok - self.maps_recovered)
            first_try_map_pct = (100.0 * first_try_ok / total_maps) if total_maps > 0 else 100.0

            uptime_min = max(1.0 / 60.0, uptime / 60.0)
            ch_per_min = self.channels_ok / uptime_min
            avg_round = (sum(self.round_durations) / len(self.round_durations)) if self.round_durations else 0.0
            last_round = self.round_durations[-1] if self.round_durations else 0.0
            fastest_round = min(self.round_durations) if self.round_durations else 0.0
            slowest_round = max(self.round_durations) if self.round_durations else 0.0

            active_round_sec = sum(self.round_durations)
            tracked_sec = active_round_sec + self.total_town_wait_sec
            active_util_pct = (100.0 * active_round_sec / tracked_sec) if tracked_sec > 0.5 else 0.0

            avg_tp = self._avg_tp_locked()
            avg_ch = self._avg_ch_locked()
            tp_p50 = self._percentile(self.teleport_times, 50) if self.teleport_times else avg_tp
            tp_p95 = self._percentile(self.teleport_times, 95) if self.teleport_times else avg_tp
            ch_p50 = self._percentile(self.channel_times, 50) if self.channel_times else avg_ch
            ch_p95 = self._percentile(self.channel_times, 95) if self.channel_times else avg_ch

            top_failed_channels = sorted(
                self.channel_errors_by_ch.items(),
                key=lambda kv: (-kv[1], kv[0]),
            )[:8]

            per_map_rows = []
            for row in self.per_map.values():
                denom = max(1, row["visits"])
                avg_sec = row["total_sec"] / denom if row["visits"] > 0 else row["total_sec"]
                attempts = row["channels_ok"] + row["errors"]
                m_pct = (100.0 * row["channels_ok"] / attempts) if attempts > 0 else (100.0 if row["visits"] > 0 else 0.0)
                per_map_rows.append({
                    "key": row["key"],
                    "label": row["label"],
                    "visits": int(row["visits"]),
                    "channels_ok": int(row["channels_ok"]),
                    "errors": int(row["errors"]),
                    "complaints": int(row["complaints"]),
                    "fsr_count": int(row["fsr_count"]),
                    "total_sec": float(row["total_sec"]),
                    "avg_sec": float(avg_sec),
                    "success_pct": float(m_pct),
                    "last_status": str(row["last_status"]),
                })
            per_map_rows.sort(key=lambda r: (-r["errors"], -r["complaints"], -r["avg_sec"], r["label"].lower()))

            ev_list = list(self.recent_events)
            ev_total = sum(int(v.get("count", 0)) for v in self.error_breakdown.values())
            ev_resolved = sum(int(v.get("resolved", 0)) for v in self.error_breakdown.values())
            res_rate = (100.0 * ev_resolved / ev_total) if ev_total > 0 else 100.0
            rules_sorted = sorted(
                [dict(v) for v in self.learned_rules.values()],
                key=lambda r: (-int(r.get("trigger_count", 0)), -int(r.get("prevented_count", 0)), str(r.get("target", ""))),
            )

            return {
                "uptime_sec": uptime,
                "rounds_started": self.rounds_started,
                "rounds_completed": self.rounds_completed,
                "avg_round_sec": avg_round,
                "last_round_sec": last_round,
                "fastest_round_sec": fastest_round,
                "slowest_round_sec": slowest_round,
                "total_town_wait_sec": self.total_town_wait_sec,
                "active_utilization_pct": active_util_pct,
                "current_clean_streak": self.current_clean_streak,
                "best_clean_streak": self.best_clean_streak,
                "maps_ok": self.maps_ok,
                "maps_failed": self.maps_failed,
                "maps_recovered": self.maps_recovered,
                "map_success_rate_pct": map_success_pct,
                "first_try_map_rate_pct": first_try_map_pct,
                "channels_ok": self.channels_ok,
                "channels_failed": self.channels_failed,
                "success_rate_pct": success_pct,
                "channels_per_min": ch_per_min,
                "avg_teleport_sec": avg_tp,
                "avg_channel_sec": avg_ch,
                "tp_p50_sec": tp_p50,
                "tp_p95_sec": tp_p95,
                "ch_p50_sec": ch_p50,
                "ch_p95_sec": ch_p95,
                "fsr_detected": self.fsr_detected,
                "fsr_cast_ok": self.fsr_cast_ok,
                "fsr_skipped_cd": self.fsr_skipped_cd,
                "fsr_web_confirmed": self.fsr_web_confirmed,
                "frenzy_casts": self.frenzy_casts,
                "frenzy_recasts": self.frenzy_recasts,
                "combat_jumps": self.combat_jumps,
                "defensive_buffs": self.defensive_buffs,
                "deaths_revived": self.deaths_revived,
                "escape_menus_closed": self.escape_menus_closed,
                "go_now_clicks": self.go_now_clicks,
                "guardian_alerts": self.guardian_alerts,
                "guardian_resumes": self.guardian_resumes,
                "discord_sent": self.discord_sent,
                "stale_clipboard_caught": self.stale_clipboard_caught,
                "wrong_map_prevented": self.wrong_map_prevented,
                "minimap_checks_ok": self.minimap_checks_ok,
                "minimap_checks_mismatch": self.minimap_checks_mismatch,
                "screen_recoveries": self.screen_recoveries,
                "exceptions_caught": self.exceptions_caught,
                "familiar_f7_recharges": self.familiar_f7_recharges,
                "last_familiar_gauge": self.last_familiar_gauge,
                "last_familiar_ts": self.last_familiar_ts,
                "top_failed_channels": top_failed_channels,
                "round_history": list(self.round_history),
                "lifetime": dict(self.lifetime),
                "per_map_rows": per_map_rows,
                "recent_events": ev_list[-60:],
                "error_breakdown": {k: dict(v) for k, v in self.error_breakdown.items()},
                "learned_rules": rules_sorted,
                "events_total": ev_total,
                "events_resolved": ev_resolved,
                "resolution_rate_pct": res_rate,
            }

    def export_csv(self, filepath):
        """Exporta resumen de sesión, desglose por mapa e historial de rondas en CSV UTF-8 con BOM."""
        snap = self.get_snapshot()
        with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["=== RESUMEN DE SESION ==="])
            writer.writerow(["Metrica", "Valor"])
            writer.writerow(["Tiempo activo", self._fmt_dur(snap["uptime_sec"])])
            writer.writerow(["Rondas completadas / iniciadas", f"{snap['rounds_completed']} / {snap['rounds_started']}"])
            writer.writerow(["Racha limpia actual / mejor", f"{snap['current_clean_streak']} / {snap['best_clean_streak']}"])
            writer.writerow(["Duracion ronda prom / min / max", f"{snap['avg_round_sec']:.1f}s / {snap['fastest_round_sec']:.1f}s / {snap['slowest_round_sec']:.1f}s"])
            writer.writerow(["Utilizacion activa (%)", f"{snap['active_utilization_pct']:.1f}"])
            writer.writerow(["Mapas OK / err / recup", f"{snap['maps_ok']} / {snap['maps_failed']} / {snap['maps_recovered']}"])
            writer.writerow(["Exito mapas / 1er intento (%)", f"{snap['map_success_rate_pct']:.1f} / {snap['first_try_map_rate_pct']:.1f}"])
            writer.writerow(["Canales OK / err / exito (%)", f"{snap['channels_ok']} / {snap['channels_failed']} / {snap['success_rate_pct']:.1f}"])
            writer.writerow(["Canales por minuto", f"{snap['channels_per_min']:.2f}"])
            writer.writerow(["TP P50 / P95 (s)", f"{snap['tp_p50_sec']:.2f} / {snap['tp_p95_sec']:.2f}"])
            writer.writerow(["CH P50 / P95 (s)", f"{snap['ch_p50_sec']:.2f} / {snap['ch_p95_sec']:.2f}"])
            writer.writerow(["FSR det / cast / cd / web_ok", f"{snap['fsr_detected']} / {snap['fsr_cast_ok']} / {snap['fsr_skipped_cd']} / {snap['fsr_web_confirmed']}"])
            writer.writerow(["Frenzy cast / recast", f"{snap['frenzy_casts']} / {snap['frenzy_recasts']}"])
            writer.writerow(["OCR minimapa OK / mismatch", f"{snap['minimap_checks_ok']} / {snap['minimap_checks_mismatch']}"])
            writer.writerow(["Portapapeles viejos / mapas equiv evitados", f"{snap['stale_clipboard_caught']} / {snap['wrong_map_prevented']}"])
            writer.writerow(["Recuperaciones pantalla / excepciones", f"{snap['screen_recoveries']} / {snap['exceptions_caught']}"])
            writer.writerow(["Muertes / MENU / GoNow / Guardian / Reanudaciones", f"{snap['deaths_revived']} / {snap['escape_menus_closed']} / {snap['go_now_clicks']} / {snap['guardian_alerts']} / {snap['guardian_resumes']}"])
            lt = snap["lifetime"]
            writer.writerow(["Hoy (rondas / canales / FSR)", f"{lt['today_rounds']} / {lt['today_channels']} / {lt['today_fsr']}"])
            writer.writerow(["Total historico (rondas / canales / FSR)", f"{lt['total_rounds']} / {lt['total_channels']} / {lt['total_fsr']}"])

            writer.writerow([])
            writer.writerow(["=== CANALES CON MAS FALLOS ==="])
            writer.writerow(["Canal", "Fallos"])
            for ch, cnt in snap["top_failed_channels"]:
                writer.writerow([f"CH.{ch:02d}", cnt])

            writer.writerow([])
            writer.writerow(["=== RENDIMIENTO POR MAPA ==="])
            writer.writerow(["Mapa", "Visitas", "CH OK", "Exito %", "Errores", "Alertas Web", "FSR", "Tiempo Total (s)", "Promedio (s)", "Ultimo Estado"])
            for r in snap["per_map_rows"]:
                writer.writerow([
                    r["label"],
                    r["visits"],
                    r["channels_ok"],
                    f"{r['success_pct']:.1f}",
                    r["errors"],
                    r["complaints"],
                    r["fsr_count"],
                    f"{r['total_sec']:.1f}",
                    f"{r['avg_sec']:.1f}",
                    r["last_status"],
                ])

            writer.writerow([])
            writer.writerow(["=== HISTORIAL DE RONDAS ==="])
            writer.writerow(["Ronda", "Fecha/Hora", "Duracion (s)", "Mapas", "Canales", "Errores", "Recuperados", "Abortada"])
            for rh in snap["round_history"]:
                ts_txt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(rh["ts"]))
                writer.writerow([
                    rh["round"],
                    ts_txt,
                    f"{rh['duration_sec']:.1f}",
                    rh["maps"],
                    rh["channels"],
                    rh["errors"],
                    rh["recovered"],
                    "Si" if rh["aborted"] else "No",
                ])
        return filepath

    @staticmethod
    def _fmt_dur(sec):
        s = int(max(0, round(sec)))
        h, rem = divmod(s, 3600)
        m, ss = divmod(rem, 60)
        if h > 0:
            return f"{h}h {m:02d}m {ss:02d}s"
        return f"{m}m {ss:02d}s"

    def format_discord_fields(self):
        snap = self.get_snapshot()
        lt = snap["lifetime"]
        fam_txt = f"{snap['last_familiar_gauge']}/2000" if snap["last_familiar_gauge"] is not None else "Sin leer"
        cap_m, cap_ch = self.estimate_8min_capacity()
        fail_ch_txt = ", ".join(f"CH.{c} ({n})" for c, n in snap["top_failed_channels"][:4]) or "Ninguno"
        return [
            {
                "name": "Rondas & Racha",
                "value": f"{snap['rounds_completed']}/{snap['rounds_started']} (prom. {self._fmt_dur(snap['avg_round_sec'])})\nRacha limpia: **{snap['current_clean_streak']}** (mejor {snap['best_clean_streak']})",
                "inline": True,
            },
            {
                "name": "Mapas & Canales",
                "value": f"Mapas: **{snap['map_success_rate_pct']:.1f}%** (1.º {snap['first_try_map_rate_pct']:.1f}%)\nCH: {snap['channels_ok']} OK · {snap['channels_failed']} err (**{snap['success_rate_pct']:.1f}%**)",
                "inline": True,
            },
            {
                "name": "Velocidad Real",
                "value": f"TP P50/P95: {snap['tp_p50_sec']:.1f}s / {snap['tp_p95_sec']:.1f}s\nCH P50/P95: {snap['ch_p50_sec']:.1f}s / {snap['ch_p95_sec']:.1f}s\nCap. 8m: ~{cap_m}m/{cap_ch}ch",
                "inline": True,
            },
            {
                "name": "FSR & Frenzy",
                "value": f"FSR: {snap['fsr_cast_ok']} dados · {snap['fsr_skipped_cd']} CD · {snap['fsr_web_confirmed']} web ✓\nFrenzy: {snap['frenzy_casts']} ({snap['frenzy_recasts']} rec.)",
                "inline": True,
            },
            {
                "name": "Protección OCR",
                "value": f"Minimapa OK: {snap['minimap_checks_ok']} · Evitados: {snap['wrong_map_prevented']}\nPortapapeles viejos: {snap['stale_clipboard_caught']}",
                "inline": True,
            },
            {
                "name": "Incidentes",
                "value": f"💀 {snap['deaths_revived']} · MENU {snap['escape_menus_closed']} · GoNow {snap['go_now_clicks']}\nRecup: {snap['screen_recoveries']} · Guard: {snap['guardian_alerts']}/{snap['guardian_resumes']}↻",
                "inline": True,
            },
            {
                "name": "Canales c/ Fallos",
                "value": fail_ch_txt,
                "inline": True,
            },
            {
                "name": "Familiares & Uso",
                "value": f"{fam_txt} ({snap['familiar_f7_recharges']} F7)\nSesión: {self._fmt_dur(snap['uptime_sec'])} ({snap['active_utilization_pct']:.0f}% activo)",
                "inline": True,
            },
            {
                "name": "Hoy / Histórico",
                "value": f"Hoy: {lt['today_rounds']}r · {lt['today_channels']}ch · {lt['today_fsr']} FSR\nTotal: {lt['total_rounds']}r · {lt['total_channels']}ch · {lt['total_fsr']} FSR",
                "inline": True,
            },
            {
                "name": "Errores y Soluciones",
                "value": (
                    f"Incidentes: **{snap['events_total']}** · Resueltos: **{snap['resolution_rate_pct']:.0f}%**\n"
                    + (
                        ", ".join(
                            f"{ERROR_KIND_LABELS.get(k, k)} ({v['count']})"
                            for k, v in sorted(snap["error_breakdown"].items(), key=lambda kv: -kv[1]["count"])[:2]
                        )
                        if snap["error_breakdown"] else "Sin errores registrados"
                    )
                ),
                "inline": True,
            },
            {
                "name": "Auto-Aprendizaje",
                "value": (
                    f"Reglas activas: **{len(snap['learned_rules'])}**\n"
                    + (
                        "\n".join(
                            f"• **{r['target']}**: {r['issue']}"
                            for r in snap["learned_rules"][:2]
                        )
                        if snap["learned_rules"] else "Sin reglas activas aún"
                    )
                )[:1024],
                "inline": True,
            },
        ]

    def format_errors_report(self, limit=10):
        snap = self.get_snapshot()
        evs = list(reversed(snap.get("recent_events") or ()))[:max(1, int(limit))]
        if not evs:
            return "✅ **Sin errores registrados.** Soni3Laws no ha detectado incidentes recientes."
        lines = [f"**Últimos {len(evs)} incidentes y soluciones** (Resolución auto: **{snap['resolution_rate_pct']:.0f}%**):"]
        for ev in evs:
            ts_txt = time.strftime("%H:%M:%S", time.localtime(float(ev.get("ts") or 0.0)))
            st_icon = "✅" if ev.get("resolved") else "⚠️"
            where = ev.get("map_label") or "General"
            if ev.get("channel") is not None:
                ch_s = f"CH.{int(ev['channel']):02d}" if isinstance(ev["channel"], int) else str(ev["channel"])
                where = f"{where} · {ch_s}"
            lines.append(
                f"{st_icon} `{ts_txt}` **{ev.get('title')}** ({where})\n"
                f"   └ *Causa:* {ev.get('cause') or 'N/D'} · *Solución:* {ev.get('solution') or 'Registrado'}"
            )
        return "\n".join(lines)[:3900]

    def format_learning_report(self, limit=10):
        rules = self.get_learned_rules()[:max(1, int(limit))]
        if not rules:
            return "🧠 **Auto-Aprendizaje:** Sin reglas activas aún. Cuando un error se repita 2+ veces en un mismo mapa o canal, Soni3Laws creará una regla preventiva automáticamente."
        lines = [f"🧠 **Reglas aprendidas activas ({len(rules)}):**"]
        for r in rules:
            lines.append(
                f"• **{r['target']}** — *{r['issue']}* ({r.get('trigger_count', 0)}×)\n"
                f"   └ Acción: {r['action_desc']} · Evitados: **{r.get('prevented_count', 0)}**"
            )
        return "\n".join(lines)[:3900]

    def render_metrics_chart_png_bytes(self, target_sec=510.0):
        """Genera un gráfico PNG Obsidian Gold (760×360) con rondas y errores/soluciones para Discord."""
        if Image is None or ImageDraw is None or ImageFont is None:
            return None
        try:
            snap = self.get_snapshot()
            W, H = 760, 360
            im = Image.new("RGB", (W, H), "#0B0E14")
            draw = ImageDraw.Draw(im)

            def _font(sz, bold=False):
                candidates = (
                    ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
                    if bold else
                    ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"]
                )
                for fn in candidates:
                    try:
                        return ImageFont.truetype(fn, sz)
                    except Exception:
                        pass
                return ImageFont.load_default()

            f_title = _font(18, bold=True)
            f_sub = _font(12, bold=False)
            f_hdr = _font(12, bold=True)
            f_sm = _font(10, bold=False)
            f_sm_b = _font(10, bold=True)

            # Header bar
            draw.rounded_rectangle((14, 12, W - 14, 62), radius=8, fill="#121620", outline="#222B3B", width=1)
            draw.text((28, 22), "Soni3Laws · Metricas de Sesion", fill="#E8C476", font=f_title)
            kpi_txt = (
                f"Rondas: {snap['rounds_completed']}/{snap['rounds_started']}   "
                f"CH: {snap['success_rate_pct']:.1f}%   "
                f"Mapas: {snap['map_success_rate_pct']:.1f}%   "
                f"Resueltos: {snap['resolution_rate_pct']:.0f}%   "
                f"Reglas: {len(snap['learned_rules'])}"
            )
            draw.text((315, 31), kpi_txt, fill="#CBD5E1", font=f_sub)

            # Left panel: Round durations
            lx0, ly0, lx1, ly1 = 14, 76, 372, H - 16
            draw.rounded_rectangle((lx0, ly0, lx1, ly1), radius=8, fill="#121620", outline="#222B3B", width=1)
            draw.text((lx0 + 14, ly0 + 12), "Historial de rondas", fill="#F1F5F9", font=f_hdr)
            px0, py0, px1, py1 = lx0 + 44, ly0 + 42, lx1 - 16, ly1 - 38
            draw.line((px0, py1, px1, py1), fill="#283447", width=1)

            rows = list(snap.get("round_history") or ())[-15:]
            if not rows:
                draw.text(((px0 + px1) // 2 - 68, (py0 + py1) // 2 - 6), "Sin rondas registradas", fill="#64748B", font=f_sub)
            else:
                max_val = max(float(target_sec or 60.0) * 1.15, max(float(r["duration_sec"]) for r in rows) * 1.15, 30.0)
                if target_sec and target_sec > 0:
                    ty = int(py1 - (py1 - py0) * min(1.0, float(target_sec) / max_val))
                    for dx in range(px0, px1, 10):
                        draw.line((dx, ty, min(px1, dx + 6), ty), fill="#60A5FA", width=1)
                    tm, ts = divmod(int(round(target_sec)), 60)
                    draw.text((lx0 + 8, ty - 6), f"{tm}:{ts:02d}", fill="#60A5FA", font=f_sm_b)
                slot_w = (px1 - px0) / max(1, len(rows))
                bw = max(8, min(22, int(slot_w * 0.66)))
                for idx, r in enumerate(rows):
                    dur = max(0.0, float(r["duration_sec"]))
                    bh = max(3, int((py1 - py0) * min(1.0, dur / max_val)))
                    cx = int(px0 + idx * slot_w + slot_w / 2.0)
                    col = "#EF4444" if r.get("aborted") else ("#F59E0B" if (r.get("errors", 0) > 0 or r.get("recovered", 0) > 0) else "#16A368")
                    draw.rectangle((cx - bw // 2, py1 - bh, cx + bw // 2, py1), fill=col)
                    draw.text((cx - 7, py1 + 6), f"#{r.get('round', idx + 1)}", fill="#64748B", font=f_sm)

            draw.text((lx0 + 14, ly1 - 20), "Limpia", fill="#34D399", font=f_sm)
            draw.text((lx0 + 70, ly1 - 20), "Recup./Err", fill="#F59E0B", font=f_sm)
            draw.text((lx0 + 150, ly1 - 20), "Abortada", fill="#F87171", font=f_sm)
            draw.text((lx0 + 220, ly1 - 20), "Meta ciclo", fill="#60A5FA", font=f_sm)

            # Right panel: Error types vs auto-resolved
            rx0, ry0, rx1, ry1 = 388, 76, W - 14, H - 16
            draw.rounded_rectangle((rx0, ry0, rx1, ry1), radius=8, fill="#121620", outline="#222B3B", width=1)
            draw.text((rx0 + 14, ry0 + 12), "Errores vs Soluciones auto", fill="#F1F5F9", font=f_hdr)
            draw.text((rx1 - 88, ry0 + 13), f"{snap['resolution_rate_pct']:.0f}% ok", fill="#34D399", font=f_sm_b)

            bd_items = sorted(
                snap.get("error_breakdown", {}).items(),
                key=lambda kv: (-int(kv[1].get("count", 0)), kv[0]),
            )[:7]
            if not bd_items:
                draw.text((rx0 + 110, (ry0 + ry1) // 2 - 6), "Sin errores registrados", fill="#34D399", font=f_sub)
            else:
                max_c = max(1, max(int(v.get("count", 0)) for _, v in bd_items))
                bx0, bx1 = rx0 + 118, rx1 - 54
                y_cur = ry0 + 46
                row_h = 30
                for kind, info in bd_items:
                    cnt = int(info.get("count", 0))
                    res = int(info.get("resolved", 0))
                    lbl = ERROR_KIND_LABELS.get(kind, kind)[:15]
                    draw.text((rx0 + 14, y_cur + 2), lbl, fill="#CBD5E1", font=f_sm_b)
                    draw.rounded_rectangle((bx0, y_cur + 3, bx1, y_cur + 17), radius=3, fill="#1A2232")
                    tw = max(4, int((bx1 - bx0) * (cnt / float(max_c))))
                    draw.rounded_rectangle((bx0, y_cur + 3, bx0 + tw, y_cur + 17), radius=3, fill="#F59E0B")
                    if res > 0:
                        rw = max(4, int((bx1 - bx0) * (min(cnt, res) / float(max_c))))
                        draw.rounded_rectangle((bx0, y_cur + 3, bx0 + rw, y_cur + 17), radius=3, fill="#16A368")
                    draw.text((bx1 + 8, y_cur + 2), f"{res}/{cnt}", fill="#9AA6B8", font=f_sm_b)
                    y_cur += row_h

            draw.text((rx0 + 14, ry1 - 20), "Verde: resuelto auto", fill="#34D399", font=f_sm)
            draw.text((rx0 + 142, ry1 - 20), "Ambar: pendiente/alerta", fill="#F59E0B", font=f_sm)

            buf = io.BytesIO()
            im.save(buf, format="PNG", optimize=True)
            return buf.getvalue()
        except Exception:
            return None

    def format_text_report(self):
        snap = self.get_snapshot()
        lt = snap["lifetime"]
        cap_m, cap_ch = self.estimate_8min_capacity()
        fam_txt = f"{snap['last_familiar_gauge']}/2000" if snap["last_familiar_gauge"] is not None else "Sin leer"
        lines = [
            "=== Soni3Laws — Métricas de Sesión ===",
            f"Tiempo activo: {self._fmt_dur(snap['uptime_sec'])} (utilización activa: {snap['active_utilization_pct']:.1f}%, espera ciudad: {self._fmt_dur(snap['total_town_wait_sec'])})",
            f"Rondas: {snap['rounds_completed']} completadas / {snap['rounds_started']} iniciadas (últ.: {self._fmt_dur(snap['last_round_sec'])}, prom.: {self._fmt_dur(snap['avg_round_sec'])}, mín.: {self._fmt_dur(snap['fastest_round_sec'])}, máx.: {self._fmt_dur(snap['slowest_round_sec'])})",
            f"Racha limpia: {snap['current_clean_streak']} actual · {snap['best_clean_streak']} mejor",
            f"Mapas: {snap['maps_ok']} OK · {snap['maps_failed']} err · {snap['maps_recovered']} recuperados ({snap['map_success_rate_pct']:.1f}% éxito · {snap['first_try_map_rate_pct']:.1f}% 1.º intento)",
            f"Canales: {snap['channels_ok']} OK · {snap['channels_failed']} err ({snap['success_rate_pct']:.1f}% éxito · {snap['channels_per_min']:.1f} ch/min)",
            f"Velocidad real: TP P50 {snap['tp_p50_sec']:.1f}s / P95 {snap['tp_p95_sec']:.1f}s · CH P50 {snap['ch_p50_sec']:.1f}s / P95 {snap['ch_p95_sec']:.1f}s | Cap. 8m: ~{cap_m} mapas / {cap_ch} ch",
            f"FSR: {snap['fsr_detected']} detectados · {snap['fsr_cast_ok']} dados · {snap['fsr_skipped_cd']} omitidos (CD) · {snap['fsr_web_confirmed']} web ✓",
            f"Frenzy: {snap['frenzy_casts']} casteos ({snap['frenzy_recasts']} recasteos automáticos)",
            f"Protección OCR/Memoria: minimapa OK={snap['minimap_checks_ok']} · mismatch={snap['minimap_checks_mismatch']} · mapas equiv. evitados={snap['wrong_map_prevented']} · portapapeles viejos={snap['stale_clipboard_caught']}",
            f"Incidentes: muertes={snap['deaths_revived']} · menu_esc={snap['escape_menus_closed']} · go_now={snap['go_now_clicks']} · recup_pantalla={snap['screen_recoveries']} · excepciones={snap['exceptions_caught']} · guardian={snap['guardian_alerts']} (reanudados={snap['guardian_resumes']})",
            f"Familiares: {fam_txt} ({snap['familiar_f7_recharges']} recargas F7)",
            f"Hoy: {lt['today_rounds']} rondas · {lt['today_channels']} ch · {lt['today_fsr']} FSR | Histórico: {lt['total_rounds']} rondas · {lt['total_channels']} ch · {lt['total_fsr']} FSR",
        ]
        if snap["top_failed_channels"]:
            ch_str = ", ".join(f"CH.{c:02d} ({n})" for c, n in snap["top_failed_channels"])
            lines.append(f"Canales con más fallos: {ch_str}")
        if snap["per_map_rows"]:
            lines.append("--- Top Mapas (errores / alertas / tiempo) ---")
            for r in snap["per_map_rows"][:12]:
                lines.append(
                    f"  {r['label']}: visitas={r['visits']} ch={r['channels_ok']} ({r['success_pct']:.0f}%) err={r['errors']} quejas={r['complaints']} fsr={r['fsr_count']} prom={r['avg_sec']:.1f}s"
                )
        if snap["learned_rules"]:
            lines.append("--- Reglas Aprendidas ---")
            for lr in snap["learned_rules"][:10]:
                lines.append(
                    f"  {lr['target']}: {lr['issue']} ({lr['trigger_count']}x) -> {lr['action_desc']} [evitados={lr.get('prevented_count', 0)}]"
                )
        if snap["recent_events"]:
            lines.append("--- Últimos Errores y Soluciones ---")
            for ev in list(reversed(snap["recent_events"]))[:8]:
                st_lbl = "OK" if ev.get("resolved") else "PEND"
                lines.append(
                    f"  [{st_lbl}] {ev.get('title')} ({ev.get('map_label') or 'General'}): {ev.get('cause')} -> {ev.get('solution')}"
                )
        return "\n".join(lines)
