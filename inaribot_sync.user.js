// ==UserScript==
// @name         InariBot to Soni3Laws Live Bridge
// @namespace    http://tampermonkey.net/
// @version      5.9
// @description  Extrae en tiempo real regiones, mapas (incl. Burning y etiquetas <Main Process 1> sin escapar), canales (CH.1-31), solicitudes FSR (priorizando ChXX explícito), alertas rojas/quejas, SOS y separación estricta por cuenta/worker (incl. workers vacíos/PAUSED como SALUS 0 maps · 0 ch) desde inaribot.io/worker y pulsa automáticamente ✓ +FSR (.fsr-row .fa) de forma instantánea (long-poll) SOLO dentro de la sección del worker correspondiente.
// @author       MaxiV Studio
// @updateURL    https://raw.githubusercontent.com/Cares310/maplecast-updates/main/inaribot_sync.user.js
// @downloadURL  https://raw.githubusercontent.com/Cares310/maplecast-updates/main/inaribot_sync.user.js
// @match        https://inaribot.io/*
// @match        http://inaribot.io/*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @connect      localhost
// @run-at       document-idle
// ==/UserScript==

(function() {
    'use strict';

    const LIVE_BOARD_URL = "http://127.0.0.1:8766/api/live-board";
    const COMMANDS_URL = "http://127.0.0.1:8766/api/live-board/commands";
    const COMMAND_ACK_URL = "http://127.0.0.1:8766/api/live-board/command-ack";
    const LEGACY_SYNC_URL = "http://127.0.0.1:8765/api/sync";
    const HUB_INARI_URL = "http://127.0.0.1:8770/api/inari/ingest";

    function isAdminPage() {
        try {
            return String(window.location.pathname || "").toLowerCase().startsWith("/admin");
        } catch (_e) {
            return false;
        }
    }

    let lastSig = "";
    let lastSentAt = 0;
    let lastCmdPollAt = 0;
    let debounceTimer = null;
    const handledCmdIds = new Set();
    const cmdAttempts = new Map();
    let longPollActive = false;

    function isBtnActionable(el) {
        if (!el || el.nodeType !== 1 || el.disabled === true) return false;
        try {
            const st = window.getComputedStyle(el);
            if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") <= 0.05) {
                return false;
            }
            return true;
        } catch (_e) {
            return true;
        }
    }

    function isClickableVisible(el) {
        if (!isBtnActionable(el)) return false;
        try {
            const rect = el.getBoundingClientRect();
            return (rect.width > 0 && rect.height > 0) || el.offsetWidth > 0 || (el.children && el.children.length > 0);
        } catch (_e) {
            return true;
        }
    }

    function triggerRealClick(el) {
        const isFa = Boolean(el && el.classList && el.classList.contains('fa'));
        const btn = isFa
            ? el
            : ((el && el.closest && el.closest('button, a, [role="button"], input[type="button"]')) || el);
        try {
            if (btn.scrollIntoView) btn.scrollIntoView({ block: "nearest", inline: "nearest" });
        } catch (_e) {}
        try {
            if (btn.focus) btn.focus({ preventScroll: true });
        } catch (_e) {}
        const evtOpts = { bubbles: true, cancelable: true, view: window };
        try {
            if (typeof PointerEvent !== "undefined") {
                btn.dispatchEvent(new PointerEvent("pointerdown", evtOpts));
            }
            btn.dispatchEvent(new MouseEvent("mousedown", evtOpts));
            if (typeof PointerEvent !== "undefined") {
                btn.dispatchEvent(new PointerEvent("pointerup", evtOpts));
            }
            btn.dispatchEvent(new MouseEvent("mouseup", evtOpts));
        } catch (_e) {}
        btn.click();
    }

    function isVisible(el) {
        if (!el || el.nodeType !== 1) return false;
        try {
            const st = window.getComputedStyle(el);
            if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") <= 0.05) {
                return false;
            }
            const rect = el.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
        } catch (_e) {
            return true;
        }
    }

    function isReddishColor(cssColor) {
        if (!cssColor) return false;
        const m = String(cssColor).match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)/i);
        if (!m) return false;
        const r = parseInt(m[1], 10);
        const g = parseInt(m[2], 10);
        const b = parseInt(m[3], 10);
        const a = m[4] !== undefined ? parseFloat(m[4]) : 1.0;
        if (a <= 0.2) return false;
        return r >= 175 && g <= 130 && b <= 130 && (r - g) >= 45;
    }

    function getVisibleTextExcludingLoc(rootEl) {
        if (!rootEl) return "";
        const parts = [];
        const walker = document.createTreeWalker(rootEl, NodeFilter.SHOW_TEXT, null);
        let node = walker.nextNode();
        while (node) {
            const parent = node.parentElement;
            if (parent && !parent.closest('.po-loc') && isVisible(parent)) {
                const txt = (node.nodeValue || "").trim();
                if (txt) parts.push(txt);
            }
            node = walker.nextNode();
        }
        return parts.join(" ").replace(/\s+/g, " ").trim();
    }

    function collectRowScopes(lineEl) {
        const scopes = [lineEl];
        let next = lineEl.nextElementSibling;
        let hops = 0;
        while (next && hops < 3 && !next.classList.contains('po-line') && !(next.querySelector && next.querySelector('.po-line'))) {
            if (isBtnActionable(next)) {
                const isFsrRow = Boolean(next.classList && next.classList.contains('fsr-row'));
                const t = (next.innerText || next.textContent || "");
                if (isFsrRow || /\bFSR\b|\+FSR|🔥/i.test(t)) {
                    scopes.push(next);
                }
            }
            next = next.nextElementSibling;
            hops++;
        }
        const parent = lineEl.parentElement;
        if (parent && !parent.classList.contains('rg') && !parent.classList.contains('ws')) {
            const nestedLines = parent.querySelectorAll('.po-line');
            if (nestedLines.length === 1) {
                for (const child of parent.children) {
                    if (child === lineEl || scopes.includes(child) || child.classList.contains('po-line')) continue;
                    if (!isBtnActionable(child)) continue;
                    const isFsrRow = Boolean(child.classList && child.classList.contains('fsr-row'));
                    const t = (child.innerText || child.textContent || "");
                    if (isFsrRow || /\bFSR\b|\+FSR|🔥/i.test(t)) {
                        scopes.push(child);
                    }
                }
            }
        }
        return scopes;
    }

    const STANDARD_INLINE_TAGS = new Set([
        "SPAN", "DIV", "P", "A", "B", "STRONG", "EM", "I", "U", "SMALL", "LABEL", "BR", "FONT", "MARK", "CODE", "SUP", "SUB",
    ]);
    const BADGE_SKIP_TAGS = new Set(["BUTTON", "SVG", "PATH", "IMG", "INPUT", "SELECT", "TEXTAREA"]);

    function titleCaseToken(tok) {
        const s = String(tok || "").trim();
        if (!s) return "";
        if (/^\d+$/.test(s)) return s;
        return s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();
    }

    function cleanMapNameText(raw) {
        let txt = String(raw || "")
            .replace(/[🆘🔥⚠❗]+/g, " ")
            .replace(/\b(?:SOS|FSR)\b/gi, " ")
            .replace(/\s*:\s*\d+(?:\s*,\s*\d+)*\s*$/g, "")
            .replace(/\s*:\s*$/g, "")
            .replace(/\s+/g, " ")
            .trim();
        return txt;
    }

    function isBadgeNode(el) {
        if (!el || el.nodeType !== 1) return false;
        const tag = (el.tagName || "").toUpperCase();
        if (BADGE_SKIP_TAGS.has(tag)) return true;
        if (el.classList && (el.classList.contains("po-nums") || el.classList.contains("cn") || el.classList.contains("fsr-row") || el.classList.contains("fa"))) {
            return true;
        }
        const cls = String(el.className || "").toLowerCase();
        if (/\b(?:sos|fsr|badge|btn|pill)\b/.test(cls)) return true;
        return false;
    }

    function reconstructSwallowedAngleTag(el) {
        const tag = (el.tagName || "").toUpperCase();
        const parts = [titleCaseToken(tag)];
        if (el.attributes) {
            for (const attr of el.attributes) {
                const an = (attr.name || "").trim();
                if (!an) continue;
                const al = an.toLowerCase();
                if (al === "class" || al === "id" || al === "style" || al === "title" || al.startsWith("data-") || al.startsWith("aria-")) continue;
                parts.push(titleCaseToken(an));
                const av = String(attr.value || "").trim();
                if (av) parts.push(av);
            }
        }
        let out = "<" + parts.filter(Boolean).join(" ") + ">";
        // Conservar texto posterior que haya quedado dentro de la etiqueta sin cerrar, antes de ':' o canales/SOS
        let trailing = "";
        let stop = false;
        for (const ch of (el.childNodes || [])) {
            if (stop) break;
            if (ch.nodeType === 3) {
                let t = ch.nodeValue || "";
                const cut = t.search(/\s*:\s*\d|\s*:\s*$|🆘|\bSOS\b|\bFSR\b/i);
                if (cut >= 0) {
                    t = t.slice(0, cut);
                    stop = true;
                }
                trailing += t;
            } else if (ch.nodeType === 1) {
                if (isBadgeNode(ch)) {
                    stop = true;
                } else {
                    const sub = reconstructLocNodes(ch);
                    if (sub.stop) {
                        trailing += sub.text;
                        stop = true;
                    } else {
                        trailing += sub.text;
                    }
                }
            }
        }
        trailing = trailing.replace(/\s+/g, " ").trim();
        if (trailing) out += " " + trailing;
        return { text: out, stop: true };
    }

    function reconstructLocNodes(container) {
        let out = "";
        let stop = false;
        for (const node of (container.childNodes || [])) {
            if (stop) break;
            if (node.nodeType === 3) {
                let t = node.nodeValue || "";
                const cut = t.search(/\s*:\s*\d|\s*:\s*$|🆘|\bSOS\b|\bFSR\b/i);
                if (cut >= 0) {
                    t = t.slice(0, cut);
                    stop = true;
                }
                out += t;
            } else if (node.nodeType === 1) {
                if (isBadgeNode(node)) {
                    stop = true;
                    break;
                }
                const tag = (node.tagName || "").toUpperCase();
                const hasClass = Boolean(node.className && String(node.className).trim());
                if (!STANDARD_INLINE_TAGS.has(tag) && !hasClass) {
                    const rec = reconstructSwallowedAngleTag(node);
                    out += (out && !out.endsWith(" ") ? " " : "") + rec.text;
                    stop = true;
                } else {
                    const sub = reconstructLocNodes(node);
                    out += sub.text;
                    if (sub.stop) stop = true;
                }
            }
        }
        return { text: out, stop: stop };
    }

    function extractCleanMapNameAndSearch(locEl, lineEl) {
        const attrCandidates = [
            locEl.getAttribute && locEl.getAttribute("data-map"),
            locEl.getAttribute && locEl.getAttribute("data-name"),
            locEl.getAttribute && locEl.getAttribute("title"),
            lineEl.getAttribute && lineEl.getAttribute("data-map"),
            lineEl.getAttribute && lineEl.getAttribute("data-name"),
        ].filter(Boolean).map(cleanMapNameText).filter(s => s.length >= 2);
        let name = "";
        if (attrCandidates.length > 0 && /<[^>]+>/.test(attrCandidates[0])) {
            name = attrCandidates[0];
        } else {
            const rec = reconstructLocNodes(locEl);
            name = cleanMapNameText(rec.text);
        }
        if (!name || name.length < 2) {
            name = cleanMapNameText(locEl.innerText || locEl.textContent || "");
        }
        const rawSearchAttr = (lineEl.getAttribute && (lineEl.getAttribute("data-search") || lineEl.getAttribute("data-copy")))
            || (locEl.getAttribute && (locEl.getAttribute("data-search") || locEl.getAttribute("data-copy")))
            || "";
        const _toSearch = (s) => {
            let c = String(s || "").replace(/^burning\s+/i, "").replace(/\s+/g, "");
            if (c.length > 20 && c.includes("-")) {
                const afterDash = c.slice(c.indexOf("-") + 1);
                if (afterDash.length >= 8 && afterDash.length <= 20) c = afterDash;
            }
            return c.slice(-20).replace(/^[^A-Za-z0-9<]+/, "");
        };
        const searchClean = _toSearch(cleanMapNameText(rawSearchAttr));
        const search = searchClean || _toSearch(name);
        return { name, search };
    }

    function parseLineRow(lineEl, regionName) {
        const locEl = lineEl.querySelector('.po-loc');
        if (!locEl) return null;
        const { name, search } = extractCleanMapNameAndSearch(locEl, lineEl);
        if (!name || name.length < 2) return null;

        const chEls = lineEl.querySelectorAll('.po-nums .cn');
        const channels = [];
        const seen = new Set();
        const chElByNum = new Map();
        for (const el of chEls) {
            const raw = (el.textContent || "").trim();
            const num = parseInt(raw, 10);
            if (!Number.isNaN(num) && String(num) === raw && num >= 1 && num <= 31 && !seen.has(num)) {
                seen.add(num);
                channels.push(num);
                chElByNum.set(num, el);
            }
        }
        if (channels.length === 0) return null;

        // Detección FSR (Firestarter Ring) en la fila o su contenedor inmediato
        const scopes = collectRowScopes(lineEl);
        const scopeText = scopes.map(s => getVisibleTextExcludingLoc(s)).filter(Boolean).join(" ").trim();
        const hasPlusFsr = /\+FSR\b/i.test(scopeText);
        const hasFireFsr = /🔥\s*FSR\b|\bFSR\b/i.test(scopeText);
        const hasFsrDom = Boolean(lineEl.querySelector && lineEl.querySelector('.fsr-row, .fa'))
            || scopes.some(s => s !== lineEl && s.classList && s.classList.contains('fsr-row'));

        // Detección de alerta de borde rojo de fila (para evitar falsos positivos en pills)
        let lineRedBorder = Boolean(
            lineEl.classList && (
                lineEl.classList.contains('alerted')
                || lineEl.classList.contains('crash')
                || lineEl.classList.contains('sos-blink')
            )
        );
        try {
            const lst = window.getComputedStyle(lineEl);
            const locSt = window.getComputedStyle(locEl);
            if (isReddishColor(lst.borderColor) || isReddishColor(lst.borderLeftColor) || isReddishColor(locSt.color)) {
                lineRedBorder = true;
            }
        } catch (_e) {}

        // Prioridad estricta para fsrChannels (evita confundir un canal rojo de queja con el canal FSR):
        // 1) Texto explícito 'ChXX' (autoritativo)
        // 2) Atributo/clase explícita 'fsr' en pill .cn
        // 3) Mapa de 1 solo canal con badge FSR
        // 4) Exactamente 1 pill roja sin marca de queja (!/💀) en fila sin borde rojo
        const fsrChannels = [];
        const seenFsr = new Set();
        const addFsrCh = (num) => {
            if (!Number.isNaN(num) && num >= 1 && num <= 31 && !seenFsr.has(num)) {
                seenFsr.add(num);
                fsrChannels.push(num);
            }
        };

        // Prioridad 1: texto explícito ChXX junto a 🔥 / · / +FSR o general en scopeText
        if (hasPlusFsr || hasFireFsr || /🔥/.test(scopeText)) {
            const explicitMatches = [];
            const strongRx = /(?:🔥\s*Ch\.?\s*(\d{1,2})|\bCh\.?\s*(\d{1,2})\s*(?:[·•\-:]|\+FSR))/gi;
            let sm;
            while ((sm = strongRx.exec(scopeText)) !== null) {
                const n = parseInt(sm[1] || sm[2], 10);
                if (!Number.isNaN(n) && n >= 1 && n <= 31 && !explicitMatches.includes(n)) {
                    explicitMatches.push(n);
                }
            }
            if (explicitMatches.length === 0) {
                const chRx = /\bCh\.?\s*(\d{1,2})\b/gi;
                let m;
                while ((m = chRx.exec(scopeText)) !== null) {
                    const n = parseInt(m[1], 10);
                    if (!Number.isNaN(n) && n >= 1 && n <= 31 && !explicitMatches.includes(n)) {
                        explicitMatches.push(n);
                    }
                }
            }
            const inRow = explicitMatches.filter(n => channels.includes(n));
            for (const n of (inRow.length > 0 ? inRow : explicitMatches)) {
                addFsrCh(n);
            }
        }

        // Prioridad 2: clase o atributo explícito 'fsr' en pill .cn
        let hasPillFsrFlag = false;
        if (fsrChannels.length === 0) {
            for (const [num, el] of chElByNum.entries()) {
                const meta = `${el.className || ""} ${el.getAttribute("title") || ""} ${el.getAttribute("aria-label") || ""} ${(el.dataset && el.dataset.fsr) || ""}`;
                if (/fsr/i.test(meta)) {
                    hasPillFsrFlag = true;
                    addFsrCh(num);
                }
            }
        }

        const fsrActive = Boolean(fsrChannels.length > 0 || hasPlusFsr || hasFireFsr || hasPillFsrFlag || hasFsrDom);

        // Prioridad 3: mapa con 1 solo canal
        if (fsrActive && fsrChannels.length === 0 && channels.length === 1) {
            addFsrCh(channels[0]);
        }

        // Prioridad 4: fallback ambiguo solo si hay exactamente 1 pill roja sin marca !/💀 y la fila no es alerta roja
        if (fsrActive && fsrChannels.length === 0 && channels.length > 1 && !lineRedBorder) {
            const redCandidates = [];
            for (const [num, el] of chElByNum.entries()) {
                const ptxt = (el.textContent || "") + " " + ((el.nextSibling && el.nextSibling.textContent) || "");
                if (/[!💀☠]/.test(ptxt)) continue;
                try {
                    const st = window.getComputedStyle(el);
                    if (isReddishColor(st.borderColor) || isReddishColor(st.borderTopColor) || isReddishColor(st.color)) {
                        redCandidates.push(num);
                    }
                } catch (_e) {}
            }
            if (redCandidates.length === 1) {
                addFsrCh(redCandidates[0]);
            }
        }

        const reqNames = [];
        if (fsrActive && scopeText) {
            const reqRx = /\bCh\.?\s*\d{1,2}\s*[·•]\s*([^\n\r✓+×]+)/gi;
            let rm;
            while ((rm = reqRx.exec(scopeText)) !== null) {
                let who = (rm[1] || "")
                    .replace(/\b(?:CD|FSR)\b.*$/i, "")
                    .replace(/[⏱✓+×🔥]+/g, "")
                    .replace(/\s+/g, " ")
                    .trim();
                if (who && !reqNames.includes(who)) {
                    reqNames.push(who);
                }
            }
        }

        // Detección de alerta roja / quejas (sin confundir con un simple badge FSR)
        const complaintChannels = [];
        const addComplaintCh = (num) => {
            if (!Number.isNaN(num) && num >= 1 && num <= 31 && !complaintChannels.includes(num)) {
                complaintChannels.push(num);
            }
        };
        for (const [num, el] of chElByNum.entries()) {
            const ptxt = (el.textContent || "") + " " + ((el.nextSibling && el.nextSibling.textContent) || "");
            const hasBangOrSkull = /[!💀☠]/.test(ptxt);
            let pillRed = Boolean(el.classList && el.classList.contains('red'));
            try {
                const pst = window.getComputedStyle(el);
                pillRed = pillRed || (isReddishColor(pst.borderColor) || isReddishColor(pst.color));
            } catch (_e) {}
            if (hasBangOrSkull || (pillRed && !fsrChannels.includes(num))) {
                addComplaintCh(num);
            }
        }
        const alertRed = Boolean(lineRedBorder || complaintChannels.length > 0);

        return {
            region: regionName || "",
            name: name,
            search: search,
            channels: channels,
            fsr: fsrActive,
            fsr_channels: fsrChannels,
            fsr_requester: reqNames.join(", "),
            alert_red: alertRed,
            complaint_channels: complaintChannels,
        };
    }

    function extractWorkerHeaderAlerts(ws) {
        let sosActive = false;
        let sosText = "";
        let complaintsText = "";
        const els = ws.querySelectorAll('span, div, button, label');
        for (const el of els) {
            if (el.closest('.po-line')) continue;
            if (el.children && el.children.length > 3) continue;
            if (!isVisible(el)) continue;
            const txt = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
            if (!txt || txt.length > 64) continue;
            if (!sosText && /\bSOS\s*\d+\s*\/\s*\d+/i.test(txt)) {
                sosText = txt;
                if (/\bSOS\s*[1-9]\d*\s*\/\s*\d+/i.test(txt)) sosActive = true;
            }
            if (!complaintsText && /(since last complaint|in last hour)/i.test(txt)) {
                complaintsText = txt;
            }
        }
        return { sos_active: sosActive, sos_text: sosText, complaints_text: complaintsText };
    }

    function extractWorkerFsrStatus(ws) {
        const candidates = ws.querySelectorAll('span, div, button, a, label');
        for (const el of candidates) {
            if (el.closest('.po-line')) continue;
            if (el.children && el.children.length > 3) continue;
            if (!isVisible(el)) continue;
            const txt = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
            if (!txt || txt.length > 40) continue;
            if (/^🔥?\s*FSR\b/i.test(txt)) {
                return txt.replace(/^🔥\s*/, "").trim();
            }
        }
        return "";
    }

    function extractWorkerMeta(ws) {
        let rawName = "";
        const wNameEl = ws.querySelector && ws.querySelector('.wname');
        if (wNameEl) {
            rawName = (wNameEl.innerText || wNameEl.textContent || "");
        } else if (ws.children) {
            for (const ch of ws.children) {
                if (ch.classList && (ch.classList.contains('rg') || ch.classList.contains('po-line'))) break;
                const t = (ch.innerText || ch.textContent || "").replace(/\s+/g, " ").trim();
                if (t && /\bmaps?\b/i.test(t)) {
                    rawName = t;
                    break;
                }
            }
        }
        let cleanName = String(rawName || "")
            .replace(/\s+[0-9Oo]+\s*maps?\b.*$/i, "")
            .replace(/[·•].*$/g, "")
            .replace(/\b(?:PAUSED|NO NEW JOBS|COPY|QUICK START|RESUME|PAUSE|START)\b.*$/i, "")
            .replace(/\s+/g, " ")
            .trim();
        if (!cleanName) cleanName = "Auto";

        let headerText = "";
        if (ws.querySelectorAll) {
            const els = ws.querySelectorAll('span, div, button, label');
            const parts = [];
            for (const el of els) {
                if (el.closest && el.closest('.po-line')) continue;
                if (el.children && el.children.length > 3) continue;
                const t = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
                if (t && t.length <= 64) parts.push(t);
            }
            headerText = parts.join(" ");
        }
        const paused = /\bPAUSED\b/i.test(headerText);
        return { name: cleanName, paused };
    }

    function extractBoardPayload() {
        const sections = document.querySelectorAll('.ws');
        if (!sections || sections.length === 0) return null;

        const workers = [];
        for (const ws of sections) {
            const meta = extractWorkerMeta(ws);
            const wName = meta.name;
            const maps = [];
            const seenLines = new Set();

            const groups = ws.querySelectorAll('.rg');
            for (const rg of groups) {
                const rgNameEl = rg.querySelector('.rg-nm');
                const rgName = rgNameEl ? (rgNameEl.innerText || rgNameEl.textContent || "").trim() : "";
                const lines = rg.querySelectorAll('.po-line');
                for (const line of lines) {
                    seenLines.add(line);
                    const row = parseLineRow(line, rgName);
                    if (row) maps.push(row);
                }
            }

            // Respaldo por si hay filas .po-line fuera de .rg
            const allLines = ws.querySelectorAll('.po-line');
            for (const line of allLines) {
                if (seenLines.has(line)) continue;
                const row = parseLineRow(line, "");
                if (row) maps.push(row);
            }

            const fsrStatus = extractWorkerFsrStatus(ws);
            const hdrAlerts = extractWorkerHeaderAlerts(ws);
            const fsrRequests = maps
                .filter(m => m.fsr)
                .map(m => ({
                    map: m.name,
                    region: m.region,
                    channels: m.fsr_channels,
                    requester: m.fsr_requester,
                }));

            workers.push({
                name: wName || "Auto",
                paused: Boolean(meta.paused),
                maps: maps,
                fsr_status: fsrStatus,
                fsr_requests: fsrRequests,
                sos_active: hdrAlerts.sos_active,
                sos_text: hdrAlerts.sos_text,
                complaints_text: hdrAlerts.complaints_text,
            });
        }

        if (workers.length === 0) return null;
        const primary = workers.find(w => w.maps.length > 0) || workers[0];

        return {
            source: "inaribot_dom_v5.9",
            timestamp: Date.now(),
            worker: primary.name,
            maps: primary.maps,
            fsr_status: primary.fsr_status || "",
            fsr_requests: primary.fsr_requests || [],
            sos_active: Boolean(primary.sos_active),
            sos_text: primary.sos_text || "",
            complaints_text: primary.complaints_text || "",
            workers: workers,
        };
    }

    function postJson(url, dataStr, onOk, onErr) {
        if (typeof GM_xmlhttpRequest !== "undefined") {
            GM_xmlhttpRequest({
                method: "POST",
                url: url,
                headers: { "Content-Type": "application/json" },
                data: dataStr,
                timeout: 3000,
                onload: function(res) {
                    if (res.status >= 200 && res.status < 300) {
                        if (onOk) onOk(res);
                    } else if (onErr) {
                        onErr();
                    }
                },
                onerror: function() { if (onErr) onErr(); },
                ontimeout: function() { if (onErr) onErr(); },
            });
        } else {
            fetch(url, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: dataStr,
            }).then(r => {
                if (r.ok && onOk) onOk(r);
                else if (!r.ok && onErr) onErr();
            }).catch(() => { if (onErr) onErr(); });
        }
    }

    function getJson(url, onOk, onErr) {
        if (typeof GM_xmlhttpRequest !== "undefined") {
            GM_xmlhttpRequest({
                method: "GET",
                url: url,
                timeout: 2500,
                onload: function(res) {
                    if (res.status >= 200 && res.status < 300) {
                        try {
                            const data = JSON.parse(res.responseText || "{}");
                            if (onOk) onOk(data);
                        } catch (_e) {
                            if (onErr) onErr();
                        }
                    } else if (onErr) {
                        onErr();
                    }
                },
                onerror: function() { if (onErr) onErr(); },
                ontimeout: function() { if (onErr) onErr(); },
            });
        } else {
            fetch(url, { method: "GET" })
                .then(r => r.ok ? r.json() : Promise.reject())
                .then(data => { if (onOk) onOk(data); })
                .catch(() => { if (onErr) onErr(); });
        }
    }

    function normalizeMapKey(str) {
        return String(str || "").toLowerCase().replace(/[^a-z0-9]/g, "");
    }

    function findOwningLine(el) {
        if (!el) return null;
        if (el.closest) {
            const direct = el.closest('.po-line');
            if (direct) return direct;
        }
        const row = (el.closest && el.closest('.fsr-row')) || el;
        let prev = row.previousElementSibling;
        let hops = 0;
        while (prev && hops < 3) {
            if (prev.classList && prev.classList.contains('po-line')) return prev;
            if (prev.querySelector) {
                const nested = prev.querySelector('.po-line');
                if (nested) return nested;
            }
            prev = prev.previousElementSibling;
            hops++;
        }
        const parent = row.parentElement;
        if (parent && parent.querySelectorAll) {
            const lines = parent.querySelectorAll('.po-line');
            if (lines.length === 1) return lines[0];
        }
        return null;
    }

    function findAndClickFsrConfirm(cmd) {
        const targetKey = normalizeMapKey(cmd.key || cmd.map || "");
        const targetCh = parseInt(cmd.channel, 10);
        const targetWorkerRaw = String(cmd.worker || "").trim().toLowerCase();
        const isSpecificWorker = Boolean(targetWorkerRaw && targetWorkerRaw !== "auto");
        if (!targetKey) return { ok: false, detail: "missing_map_key" };

        const wsSections = Array.from(document.querySelectorAll('.ws'));
        let matchedWs = null;
        if (isSpecificWorker) {
            const slotMatch = targetWorkerRaw.match(/^#\s*(\d+)\b/);
            if (slotMatch) {
                const slotIdx = parseInt(slotMatch[1], 10) - 1;
                matchedWs = (slotIdx >= 0 && slotIdx < wsSections.length) ? wsSections[slotIdx] : null;
            } else {
                matchedWs = wsSections.find(ws => extractWorkerMeta(ws).name.toLowerCase() === targetWorkerRaw)
                    || wsSections.find(ws => {
                        const wn = extractWorkerMeta(ws).name.toLowerCase();
                        return wn.includes(targetWorkerRaw) || targetWorkerRaw.includes(wn);
                    })
                    || null;
            }
            if (!matchedWs) {
                return { ok: false, detail: `worker_not_found_${targetWorkerRaw}` };
            }
        }
        const scopeRoot = matchedWs || document;

        // Etapa 0: selector nativo de inaribot.io/worker (.fsr-row .fa / button.fa / .fa) acotado al worker
        const s0Candidates = [];
        const seenFa = new Set();
        const faNodes = Array.from(scopeRoot.querySelectorAll('.fsr-row .fa, button.fa, .fa'));
        for (const faBtn of faNodes) {
            if (seenFa.has(faBtn)) continue;
            seenFa.add(faBtn);
            if (!isBtnActionable(faBtn)) continue;
            const inWorker = matchedWs && matchedWs.contains(faBtn) ? 200 : 0;
            const ownLine = findOwningLine(faBtn);
            let mapBoost = 0;
            if (ownLine && ownLine.querySelector) {
                const loc = ownLine.querySelector('.po-loc');
                if (loc) {
                    const lk = normalizeMapKey(loc.innerText || loc.textContent || "");
                    if (lk === targetKey) mapBoost = 350;
                    else if (lk && (lk.includes(targetKey) || targetKey.includes(lk))) mapBoost = 300;
                }
            }
            const fsrRow = (faBtn.closest && faBtn.closest('.fsr-row')) || faBtn.parentElement;
            const rowTxt = String((fsrRow && (fsrRow.innerText || fsrRow.textContent)) || "");
            let chBoost = 0;
            if (!Number.isNaN(targetCh) && targetCh >= 1 && targetCh <= 31) {
                if (new RegExp("\\bCh\\.?\\s*" + targetCh + "\\b", "i").test(rowTxt)) chBoost = 150;
            }
            const btnTxt = String(faBtn.innerText || faBtn.textContent || "").replace(/\s+/g, " ").trim();
            const txtBoost = /\+FSR|[✓✔☑]|FSR/i.test(btnTxt) ? 50 : 0;
            s0Candidates.push({
                el: faBtn,
                score: 500 + inWorker + mapBoost + chBoost + txtBoost,
                mapBoost,
                chBoost,
                inWorker,
                stage: "s0fa",
            });
        }
        const s0Strong = s0Candidates.filter(c => c.mapBoost > 0 || c.chBoost > 0);
        const s0Scoped = matchedWs ? s0Candidates.filter(c => c.inWorker > 0) : s0Candidates;
        let chosenS0 = null;
        if (s0Strong.length > 0) {
            s0Strong.sort((a, b) => b.score - a.score);
            chosenS0 = s0Strong[0];
        } else if (s0Scoped.length === 1) {
            chosenS0 = s0Scoped[0];
        }
        if (chosenS0) {
            try {
                triggerRealClick(chosenS0.el);
                Promise.resolve().then(() => sendSync(true));
                setTimeout(() => sendSync(true), 450);
                return { ok: true, detail: `clicked_${chosenS0.stage}_${cmd.map || targetKey}_ch${targetCh || 0}` };
            } catch (err) {
                return { ok: false, detail: String(err) };
            }
        }

        const scoreButton = (el, inWorkerBoost, stage1Boost) => {
            const txt = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
            if (!txt || txt.length > 24) return null;
            if (!/\+FSR/i.test(txt) && !/[✓✔☑]\s*FSR/i.test(txt)) return null;
            const isFa = Boolean(el.classList && el.classList.contains('fa'));
            const resolved = isFa
                ? el
                : ((el.closest && el.closest('button, a, [role="button"], input[type="button"]')) || el);
            const isBtn = isFa || (resolved.tagName === "BUTTON" || resolved.tagName === "A" || resolved.tagName === "INPUT" || resolved.getAttribute("role") === "button");
            const exact = /^\s*[✓✔☑]?\s*\+FSR\s*$/i.test(txt);

            let mapBoost = 0;
            let chBoost = 0;
            let anc = el;
            for (let d = 0; d < 4 && anc; d++, anc = anc.parentElement) {
                const atxt = String(anc.innerText || anc.textContent || "");
                if (mapBoost === 0 && normalizeMapKey(atxt).includes(targetKey)) mapBoost = 150;
                if (chBoost === 0 && !Number.isNaN(targetCh) && targetCh >= 1 && targetCh <= 31) {
                    if (new RegExp("\\bCh\\.?\\s*" + targetCh + "\\b", "i").test(atxt)) chBoost = 100;
                }
            }
            return {
                el: resolved,
                score: stage1Boost + inWorkerBoost + mapBoost + chBoost + (exact ? 40 : 0) + (isBtn ? 25 : 0) - txt.length,
                mapBoost,
            };
        };

        // Etapa 1: buscar dentro de las filas .po-line del worker correspondiente
        const allLines = Array.from(scopeRoot.querySelectorAll('.po-line'));
        const matchingLines = allLines.filter(line => {
            const loc = line.querySelector('.po-loc');
            if (!loc) return false;
            const lk = normalizeMapKey(loc.innerText || loc.textContent || "");
            return lk === targetKey || (lk && (lk.includes(targetKey) || targetKey.includes(lk)));
        });

        const candidates = [];
        const seenBtn = new Set();
        for (const line of matchingLines) {
            const inWorker = matchedWs && matchedWs.contains(line) ? 200 : 0;
            const exactLoc = normalizeMapKey((line.querySelector('.po-loc').innerText || line.querySelector('.po-loc').textContent || "")) === targetKey ? 50 : 0;
            const scopes = collectRowScopes(line);
            for (const sc of scopes) {
                const nodes = [sc, ...Array.from(sc.querySelectorAll('button, a, [role="button"], input[type="button"], .fa, span, div'))];
                for (const el of nodes) {
                    const isExplicitBtn = (el.tagName === "BUTTON" || (el.classList && el.classList.contains('fa')));
                    if (isExplicitBtn ? !isBtnActionable(el) : !isClickableVisible(el)) continue;
                    const scored = scoreButton(el, inWorker + exactLoc, 300);
                    if (!scored || seenBtn.has(scored.el)) continue;
                    seenBtn.add(scored.el);
                    candidates.push({ ...scored, stage: "s1" });
                }
            }
        }

        // Etapa 2: respaldo en toda la sección del worker (si es específico, NUNCA salir al resto del documento)
        if (candidates.length === 0) {
            const roots = matchedWs ? [matchedWs] : [document];
            for (const rt of roots) {
                const nodes = rt.querySelectorAll('button, a, [role="button"], input[type="button"], .fa, span, div');
                const pool = [];
                for (const el of nodes) {
                    const isExplicitBtn = (el.tagName === "BUTTON" || (el.classList && el.classList.contains('fa')));
                    if (isExplicitBtn ? !isBtnActionable(el) : !isClickableVisible(el)) continue;
                    const inW = matchedWs && matchedWs.contains(el) ? 200 : 0;
                    const scored = scoreButton(el, inW, 0);
                    if (!scored || seenBtn.has(scored.el)) continue;
                    seenBtn.add(scored.el);
                    pool.push({ ...scored, stage: rt === document ? "s2doc" : "s2ws" });
                }
                if (pool.length === 1) {
                    candidates.push(pool[0]);
                    break;
                }
                const strong = pool.filter(c => c.score >= 100);
                if (strong.length > 0) {
                    candidates.push(...strong);
                    break;
                }
            }
        }

        if (candidates.length === 0) {
            return { ok: false, detail: `button_not_found_${targetKey}_ch${targetCh || 0}_rows${matchingLines.length}_fa${faNodes.length}` };
        }
        candidates.sort((a, b) => b.score - a.score);
        const chosen = candidates[0];
        try {
            triggerRealClick(chosen.el);
            Promise.resolve().then(() => sendSync(true));
            setTimeout(() => sendSync(true), 450);
            return { ok: true, detail: `clicked_${chosen.stage}_${cmd.map || targetKey}_ch${targetCh || 0}` };
        } catch (err) {
            return { ok: false, detail: String(err) };
        }
    }

    function handleBridgeCommands(commands) {
        if (!Array.isArray(commands) || commands.length === 0) return;
        for (const cmd of commands) {
            if (!cmd || !cmd.id || handledCmdIds.has(cmd.id)) continue;
            let res = { ok: false, detail: "unknown_action" };
            if (cmd.action === "click_fsr") {
                res = findAndClickFsrConfirm(cmd);
                if (res.ok) {
                    handledCmdIds.add(cmd.id);
                    cmdAttempts.delete(cmd.id);
                    showBadge(`✅ +FSR confirmado en web (${cmd.map || cmd.key} · Ch ${cmd.channel || "?"})`, "#34D399");
                    postJson(
                        COMMAND_ACK_URL,
                        JSON.stringify({ id: cmd.id, ok: true, detail: String(res.detail || "") }),
                        null,
                        null
                    );
                } else {
                    const n = (cmdAttempts.get(cmd.id) || 0) + 1;
                    cmdAttempts.set(cmd.id, n);
                    if (n >= 8) {
                        handledCmdIds.add(cmd.id);
                        cmdAttempts.delete(cmd.id);
                        postJson(
                            COMMAND_ACK_URL,
                            JSON.stringify({ id: cmd.id, ok: false, detail: String(res.detail || "") }),
                            null,
                            null
                        );
                    } else if (n === 1) {
                        Promise.resolve().then(() => pollBridgeCommands());
                    }
                }
            } else {
                handledCmdIds.add(cmd.id);
                postJson(
                    COMMAND_ACK_URL,
                    JSON.stringify({ id: cmd.id, ok: false, detail: "unknown_action" }),
                    null,
                    null
                );
            }
        }
    }

    function pollBridgeCommands() {
        getJson(COMMANDS_URL, (data) => {
            if (data && Array.isArray(data.commands) && data.commands.length > 0) {
                handleBridgeCommands(data.commands);
            }
        }, null);
    }

    function startCommandLongPoll() {
        if (longPollActive) return;
        longPollActive = true;
        const runLongPoll = () => {
            const t0 = Date.now();
            const lpUrl = `${COMMANDS_URL}?wait=20`;
            const scheduleNext = (hadCmds, ok) => {
                const elapsed = Date.now() - t0;
                if (!ok) {
                    setTimeout(runLongPoll, 2000);
                    return;
                }
                if (hadCmds || elapsed >= 1000) {
                    Promise.resolve().then(runLongPoll);
                } else {
                    setTimeout(runLongPoll, 1000);
                }
            };
            if (typeof GM_xmlhttpRequest !== "undefined") {
                GM_xmlhttpRequest({
                    method: "GET",
                    url: lpUrl,
                    timeout: 26000,
                    onload: function(res) {
                        if (res.status >= 200 && res.status < 300) {
                            let hadCmds = false;
                            try {
                                const data = JSON.parse(res.responseText || "{}");
                                if (data && Array.isArray(data.commands) && data.commands.length > 0) {
                                    hadCmds = true;
                                    handleBridgeCommands(data.commands);
                                }
                            } catch (_e) {}
                            scheduleNext(hadCmds, true);
                        } else {
                            scheduleNext(false, false);
                        }
                    },
                    onerror: function() { scheduleNext(false, false); },
                    ontimeout: function() { scheduleNext(false, true); },
                });
            } else {
                fetch(lpUrl, { method: "GET" })
                    .then(r => r.ok ? r.json() : Promise.reject())
                    .then(data => {
                        let hadCmds = false;
                        if (data && Array.isArray(data.commands) && data.commands.length > 0) {
                            hadCmds = true;
                            handleBridgeCommands(data.commands);
                        }
                        scheduleNext(hadCmds, true);
                    })
                    .catch(() => scheduleNext(false, false));
            }
        };
        runLongPoll();
    }

    function pollBridgeCommandsThrottled() {
        const now = Date.now();
        if (now - lastCmdPollAt >= 1200) {
            lastCmdPollAt = now;
            pollBridgeCommands();
        }
    }

    function showBadge(msg, color) {
        let badge = document.getElementById("maplecast-live-badge");
        if (!badge) {
            badge = document.createElement("div");
            badge.id = "maplecast-live-badge";
            badge.style.position = "fixed";
            badge.style.bottom = "12px";
            badge.style.right = "12px";
            badge.style.backgroundColor = "rgba(18, 20, 23, 0.94)";
            badge.style.padding = "6px 12px";
            badge.style.borderRadius = "8px";
            badge.style.fontSize = "11px";
            badge.style.fontWeight = "bold";
            badge.style.fontFamily = "'DM Sans', system-ui, sans-serif";
            badge.style.zIndex = "999999";
            badge.style.border = "1px solid #37474F";
            badge.style.boxShadow = "0 2px 10px rgba(0,0,0,0.45)";
            badge.style.pointerEvents = "none";
            document.body.appendChild(badge);
        }
        badge.style.color = color || "#00E5FF";
        badge.textContent = msg;
    }

    function sendSync(force) {
        const payload = extractBoardPayload();
        if (!payload) return;

        const sig = JSON.stringify({ w: payload.workers });
        const now = Date.now();
        if (!force && sig === lastSig && (now - lastSentAt) < 15000) return;

        const body = JSON.stringify(payload);
        const totalCh = payload.maps.reduce((acc, m) => acc + m.channels.length, 0);
        const fsrCount = (payload.fsr_requests || []).length;

        postJson(
            LIVE_BOARD_URL,
            body,
            function(res) {
                lastSig = sig;
                lastSentAt = Date.now();
                try {
                    const j = JSON.parse(res.responseText || "{}");
                    if (j && Array.isArray(j.commands)) handleBridgeCommands(j.commands);
                } catch (_e) {}
                if (fsrCount > 0) {
                    showBadge(`🔥 Live Board (${payload.worker}: ${payload.maps.length} mapas · ${totalCh} ch · ${fsrCount} FSR)`, "#FB923C");
                } else {
                    showBadge(`🟢 Live Board en vivo (${payload.worker}: ${payload.maps.length} mapas · ${totalCh} ch)`, "#69F0AE");
                }
            },
            function() {
                showBadge("🟡 Live Board desconectado (Abre Soni3Laws)", "#FFD54F");
            }
        );

        // Enviar también al servidor legado app.py si estuviera abierto (silencioso)
        postJson(LEGACY_SYNC_URL, body, null, null);
    }

    function scheduleSync() {
        if (debounceTimer) clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => sendSync(false), 250);
    }

    function startAdminTelemetryBridge() {
        let lastAdminSig = "";
        let lastAdminSentAt = 0;

        function postAdmin(payload) {
            postJson(
                HUB_INARI_URL,
                JSON.stringify(payload),
                function() {
                    showBadge("🟢 Soni3Laws Hub conectado (Inari Admin)", "#69F0AE");
                },
                function() {
                    showBadge("🟡 Soni3Laws Hub apagado (abre iniciar_telemetry_hub.bat)", "#FFD54F");
                }
            );
        }

        function detectAdminSection() {
            const active = document.querySelector("nav a.active, aside a.active, [aria-current='page'], button.active");
            const txt = (active && active.textContent ? active.textContent : "").trim();
            if (txt) return txt.slice(0, 48);
            const h = document.querySelector("main h1, main h2, h1, h2");
            return (h && h.textContent ? h.textContent.trim().slice(0, 48) : "admin");
        }

        function detectActiveWorkerFilter() {
            const btns = Array.from(document.querySelectorAll("button, [role='tab']"));
            for (const b of btns) {
                const t = (b.textContent || "").trim();
                if ((t === "Inti" || t === "Salus") && (b.getAttribute("aria-pressed") === "true" || /active|selected|bg-indigo|border-indigo/i.test(String(b.className || "")))) {
                    return t;
                }
            }
            return "";
        }

        function scrapeAdminDom() {
            const page = detectAdminSection();
            const worker = detectActiveWorkerFilter();
            const afk_cards = {};
            const cardEls = Array.from(document.querySelectorAll("div")).filter(el => {
                const kids = el.children;
                if (!kids || kids.length < 2 || kids.length > 3) return false;
                const t0 = (kids[0].textContent || "").trim();
                const t1 = (kids[1].textContent || "").trim();
                return /^(AFK today|24h AFK|AFK sessions|Retaps today|24h retaps)$/i.test(t0) && t1.length > 0 && t1.length <= 24;
            });
            for (const c of cardEls) {
                const k = (c.children[0].textContent || "").trim();
                const v = (c.children[1].textContent || "").trim();
                afk_cards[k] = v;
            }

            const shift_rows = [];
            const table_rows = [];
            const tables = Array.from(document.querySelectorAll("table"));
            for (const tbl of tables) {
                const headers = Array.from(tbl.querySelectorAll("thead th, tr:first-child th")).map(th => (th.textContent || "").replace(/\s+/g, " ").trim());
                const trs = Array.from(tbl.querySelectorAll("tbody tr")).slice(0, 120);
                for (const tr of trs) {
                    const cells = Array.from(tr.querySelectorAll("td")).map(td => (td.textContent || "").replace(/\s+/g, " ").trim());
                    if (!cells.length) continue;
                    const firstLow = (cells[0] || "").toLowerCase();
                    if (/^(morning|afternoon|evening|late night|overnight)\b/.test(firstLow)) {
                        shift_rows.push({ headers, cells });
                    } else {
                        table_rows.push({ headers, cells });
                    }
                }
            }

            const payload = {
                page,
                worker,
                endpoint: window.location.href,
                source: "inaribot_admin_dom_v5.9",
                afk_cards,
                shift_rows,
                table_rows,
                ts: Date.now() / 1000,
            };
            const sig = JSON.stringify({ page, worker, afk_cards, sr: shift_rows.length, tr: table_rows.slice(0, 20) });
            const now = Date.now();
            if (sig !== lastAdminSig || (now - lastAdminSentAt) >= 20000) {
                lastAdminSig = sig;
                lastAdminSentAt = now;
                postAdmin(payload);
            }
        }

        function isInterestingAdminUrl(url) {
            const u = String(url || "").toLowerCase();
            return /(admin|worker|afk|retap|recast|mistake|shift|audit|report|session|log|stat)/.test(u) && !/127\.0\.0\.1|localhost/.test(u);
        }

        // Interceptación pasiva de solo lectura sobre fetch()
        try {
            const origFetch = window.fetch;
            if (typeof origFetch === "function") {
                window.fetch = function() {
                    const args = arguments;
                    const reqUrl = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url ? args[0].url : "");
                    return origFetch.apply(this, args).then(resp => {
                        try {
                            if (resp && resp.ok && isInterestingAdminUrl(reqUrl)) {
                                const ct = String(resp.headers.get("content-type") || "");
                                if (ct.includes("application/json")) {
                                    resp.clone().json().then(data => {
                                        postAdmin({
                                            page: detectAdminSection(),
                                            worker: detectActiveWorkerFilter(),
                                            endpoint: reqUrl,
                                            source: "inaribot_admin_fetch_v5.9",
                                            raw_json: data,
                                            ts: Date.now() / 1000,
                                        });
                                    }).catch(() => {});
                                }
                            }
                        } catch (_e) {}
                        return resp;
                    });
                };
            }
        } catch (_e) {}

        // Interceptación pasiva de solo lectura sobre XMLHttpRequest
        try {
            const origOpen = XMLHttpRequest.prototype.open;
            const origSend = XMLHttpRequest.prototype.send;
            XMLHttpRequest.prototype.open = function(method, url) {
                this.__s3lUrl = url;
                return origOpen.apply(this, arguments);
            };
            XMLHttpRequest.prototype.send = function() {
                this.addEventListener("load", () => {
                    try {
                        if (this.status >= 200 && this.status < 300 && isInterestingAdminUrl(this.__s3lUrl)) {
                            const ct = String(this.getResponseHeader("content-type") || "");
                            if (ct.includes("application/json") && this.responseText) {
                                const data = JSON.parse(this.responseText);
                                postAdmin({
                                    page: detectAdminSection(),
                                    worker: detectActiveWorkerFilter(),
                                    endpoint: String(this.__s3lUrl || ""),
                                    source: "inaribot_admin_xhr_v5.9",
                                    raw_json: data,
                                    ts: Date.now() / 1000,
                                });
                            }
                        }
                    } catch (_e) {}
                });
                return origSend.apply(this, arguments);
            };
        } catch (_e) {}

        setTimeout(scrapeAdminDom, 1500);
        setInterval(scrapeAdminDom, 8000);
        console.log("[Soni3Laws Live Bridge v5.9] Modo Admin activo -> 127.0.0.1:8770/api/inari/ingest");
    }

    if (isAdminPage()) {
        startAdminTelemetryBridge();
    } else {
        const observer = new MutationObserver(() => {
            scheduleSync();
            pollBridgeCommandsThrottled();
        });
        observer.observe(document.body, {
            childList: true,
            subtree: true,
            characterData: true,
            attributes: true,
            attributeFilter: ["class", "style"],
        });

        if (typeof document.addEventListener === "function") {
            document.addEventListener("visibilitychange", () => {
                if (!document.hidden) pollBridgeCommands();
            });
        }
        if (typeof window.addEventListener === "function") {
            window.addEventListener("focus", () => pollBridgeCommands());
        }

        setInterval(() => sendSync(false), 2500);
        setInterval(pollBridgeCommands, 1500);
        startCommandLongPoll();
        setTimeout(() => sendSync(true), 800);
        console.log("[Soni3Laws Live Bridge v5.9] Listo en inaribot.io/worker -> 127.0.0.1:8766 (long-poll instantáneo + FSR .fsr-row .fa)");
    }
})();
