// ==UserScript==
// @name         InariBot to Soni3Laws Live Bridge
// @namespace    http://tampermonkey.net/
// @version      5.15
// @description  Extrae en tiempo real regiones, mapas (incl. Burning y etiquetas <Main Process 1> sin escapar), canales (CH.1-31), solicitudes FSR (priorizando ChXX explícito), alertas rojas/quejas, SOS y separación estricta por cuenta/worker (incl. workers vacíos/PAUSED como SALUS 0 maps · 0 ch) desde inaribot.io/worker y pulsa automáticamente ✓ +FSR (.fsr-row .fa) de forma instantánea (long-poll) SOLO dentro de la sección del worker correspondiente.
// @author       MaxiV Studio
// @updateURL    https://raw.githubusercontent.com/Cares310/maplecast-updates/main/inaribot_sync.user.js
// @downloadURL  https://raw.githubusercontent.com/Cares310/maplecast-updates/main/inaribot_sync.user.js
// @match        https://inaribot.io/*
// @match        http://inaribot.io/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        unsafeWindow
// @connect      127.0.0.1
// @connect      localhost
// @connect      identitytoolkit.googleapis.com
// @connect      securetoken.googleapis.com
// @connect      firestore.googleapis.com
// @run-at       document-start
// ==/UserScript==

(function() {
    'use strict';

    const LIVE_BOARD_URL = "http://127.0.0.1:8766/api/live-board";
    const COMMANDS_URL = "http://127.0.0.1:8766/api/live-board/commands";
    const COMMAND_ACK_URL = "http://127.0.0.1:8766/api/live-board/command-ack";
    const LEGACY_SYNC_URL = "http://127.0.0.1:8765/api/sync";
    const FB_PROJECT_ID = "carlos-binance-bot";
    const FB_API_KEY = "AIzaSyBTeZ5VuXSVYIDwClaRWRug1GhSAW57AEM";
    const FB_FS_BASE = `https://firestore.googleapis.com/v1/projects/${FB_PROJECT_ID}/databases/(default)/documents`;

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
            source: "inaribot_dom_v5.15",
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

    function startAdminCloudHubBridge() {
        let fbToken = "";
        let fbRefresh = "";
        let fbExp = 0;
        let fbCachedEmail = "";
        let fbAuthInFlight = false;
        let fbWaiters = [];
        let fbAuthBackoffUntil = 0;
        let lastSig = "";
        let lastSentAt = 0;

        function loadTokenCache(email) {
            try {
                const raw = typeof GM_getValue === "function" ? GM_getValue("s3l_fb_token_cache", "") : "";
                if (!raw) return;
                const obj = JSON.parse(raw);
                if (obj && obj.email === email) {
                    fbCachedEmail = email;
                    fbToken = String(obj.idToken || "");
                    fbRefresh = String(obj.refreshToken || "");
                    fbExp = Number(obj.exp || 0);
                }
            } catch (_e) {}
        }
        function saveTokenCache(email) {
            try {
                if (typeof GM_setValue === "function") {
                    GM_setValue("s3l_fb_token_cache", JSON.stringify({
                        email,
                        idToken: fbToken,
                        refreshToken: fbRefresh,
                        exp: fbExp,
                    }));
                }
            } catch (_e) {}
        }
        function clearTokenCache() {
            fbToken = ""; fbRefresh = ""; fbExp = 0; fbCachedEmail = "";
            fbAuthBackoffUntil = 0;
            try {
                if (typeof GM_setValue === "function") GM_setValue("s3l_fb_token_cache", "");
            } catch (_e) {}
        }

        function toFsVal(v) {
            if (v === null || v === undefined) return { nullValue: null };
            if (typeof v === "boolean") return { booleanValue: v };
            if (typeof v === "number") return Number.isInteger(v) ? { integerValue: String(v) } : { doubleValue: isFinite(v) ? v : 0 };
            if (typeof v === "string") return { stringValue: v.slice(0, 2000) };
            if (Array.isArray(v)) return { arrayValue: { values: v.slice(0, 60).map(toFsVal) } };
            if (typeof v === "object") {
                const fields = {};
                Object.keys(v).slice(0, 40).forEach(k => { fields[String(k)] = toFsVal(v[k]); });
                return { mapValue: { fields } };
            }
            return { stringValue: String(v) };
        }
        function toFsFields(obj) {
            const fields = {};
            Object.keys(obj).forEach(k => { fields[String(k)] = toFsVal(obj[k]); });
            return fields;
        }

        function getCreds() {
            return {
                email: (typeof GM_getValue === "function" ? GM_getValue("s3l_fb_email", "") : "") || "",
                password: (typeof GM_getValue === "function" ? GM_getValue("s3l_fb_pass", "") : "") || "",
            };
        }

        function showAdminBadge(msg, color, clickable) {
            showBadge(msg, color);
            const b = document.getElementById("maplecast-live-badge");
            if (b && clickable) {
                b.style.pointerEvents = "auto";
                b.style.cursor = "pointer";
                b.onclick = () => {
                    const cur = getCreds();
                    const em = window.prompt("Soni3Laws Cloud Hub — Email Firebase:", cur.email || "");
                    if (!em) return;
                    const pw = window.prompt("Soni3Laws Cloud Hub — Contraseña Firebase:", cur.password || "");
                    if (!pw) return;
                    if (typeof GM_setValue === "function") {
                        GM_setValue("s3l_fb_email", em.trim());
                        GM_setValue("s3l_fb_pass", pw);
                    }
                    clearTokenCache();
                    scrapeAndPush(true);
                };
            }
        }

        function ensureFbToken(cb) {
            const creds = getCreds();
            if (!creds.email || !creds.password) {
                showAdminBadge("⚙️ Clic aquí para configurar Cloud Hub", "#FFD54F", true);
                return;
            }
            if (fbCachedEmail !== creds.email) {
                loadTokenCache(creds.email);
            }
            const nowSec = Date.now() / 1000;
            if (fbToken && nowSec < fbExp - 180) {
                cb(fbToken);
                return;
            }
            if (Date.now() < fbAuthBackoffUntil) {
                return;
            }
            fbWaiters.push(cb);
            if (fbAuthInFlight) {
                return;
            }
            fbAuthInFlight = true;

            const isRef = Boolean(fbRefresh);
            const url = isRef
                ? `https://securetoken.googleapis.com/v1/token?key=${FB_API_KEY}`
                : `https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=${FB_API_KEY}`;

            const flushWaiters = (tok) => {
                const queue = fbWaiters.splice(0, fbWaiters.length);
                fbAuthInFlight = false;
                if (tok) queue.forEach(fn => { try { fn(tok); } catch (_e) {} });
            };

            GM_xmlhttpRequest({
                method: "POST",
                url,
                headers: { "Content-Type": isRef ? "application/x-www-form-urlencoded" : "application/json" },
                data: isRef
                    ? `grant_type=refresh_token&refresh_token=${encodeURIComponent(fbRefresh)}`
                    : JSON.stringify({ email: creds.email, password: creds.password, returnSecureToken: true }),
                onload: res => {
                    try {
                        const j = JSON.parse(res.responseText || "{}");
                        const tok = isRef ? j.id_token : j.idToken;
                        const rt = isRef ? (j.refresh_token || fbRefresh) : j.refreshToken;
                        const exp = parseInt((isRef ? j.expires_in : j.expiresIn) || "3600", 10);
                        if (res.status === 200 && tok) {
                            fbCachedEmail = creds.email;
                            fbToken = tok;
                            fbRefresh = rt || "";
                            fbExp = Date.now() / 1000 + exp;
                            fbAuthBackoffUntil = 0;
                            saveTokenCache(creds.email);
                            flushWaiters(fbToken);
                        } else {
                            const errTxt = String(res.responseText || "");
                            const isQuota = res.status === 429 || /QUOTA_EXCEEDED|TOO_MANY_ATTEMPTS/i.test(errTxt);
                            if (isRef && res.status === 400 && !isQuota) {
                                fbRefresh = "";
                                saveTokenCache(creds.email);
                            }
                            fbAuthBackoffUntil = Date.now() + (isQuota ? 180000 : 60000);
                            showAdminBadge(isQuota ? "⏳ Límite Auth Firebase (espera 3m)" : "⚠️ Error login Cloud Hub (clic p/editar)", "#F87171", true);
                            flushWaiters("");
                        }
                    } catch (_e) {
                        fbAuthBackoffUntil = Date.now() + 60000;
                        showAdminBadge("⚠️ Error auth Cloud Hub", "#F87171", true);
                        flushWaiters("");
                    }
                },
                onerror: () => {
                    fbAuthBackoffUntil = Date.now() + 30000;
                    showAdminBadge("⚠️ Sin conexión Firebase", "#F87171", true);
                    flushWaiters("");
                },
            });
        }

        function fsPatch(col, docId, data, onOk) {
            ensureFbToken(tok => {
                GM_xmlhttpRequest({
                    method: "PATCH",
                    url: `${FB_FS_BASE}/${col}/${encodeURIComponent(docId)}`,
                    headers: { "Content-Type": "application/json", "Authorization": `Bearer ${tok}` },
                    data: JSON.stringify({ fields: toFsFields(data) }),
                    onload: r => { if (r.status >= 200 && r.status < 300 && onOk) onOk(); },
                    onerror: () => {},
                });
            });
        }

        function detectSection() {
            const active = document.querySelector("nav a.active, aside a.active, [aria-current='page'], button.active");
            const t = (active && active.textContent ? active.textContent : "").trim();
            if (t) return t.slice(0, 48);
            const h = document.querySelector("main h1, main h2, h1, h2");
            return (h && h.textContent ? h.textContent.trim().slice(0, 48) : "admin");
        }
        function detectWorker() {
            for (const b of document.querySelectorAll("button, [role='tab']")) {
                const t = (b.textContent || "").trim();
                if ((t === "Inti" || t === "Salus") && (b.getAttribute("aria-pressed") === "true" || /active|selected|bg-indigo|border-indigo/i.test(String(b.className || "")))) {
                    return t;
                }
            }
            for (const h of document.querySelectorAll("main h1, main h2, main h3, h1, h2, h3")) {
                const ht = (h.textContent || "").trim();
                const m = ht.match(/\b(Inti|Salus)\s*(?:—|-|·)/i);
                if (m) return m[1][0].toUpperCase() + m[1].slice(1).toLowerCase();
            }
            return "";
        }
        function makeId(prefix, str) {
            let h = 2166136261;
            for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
            return `${prefix}_${(h >>> 0).toString(16)}`;
        }
        function classifyShiftLocal(tsSec) {
            const d = new Date(tsSec * 1000), m = d.getHours() * 60 + d.getMinutes();
            if (m >= 360 && m < 720) return "Morning";
            if (m >= 720 && m < 960) return "Afternoon";
            if (m >= 960 && m < 1410) return "Evening";
            if (m >= 1410 || m < 150) return "Late night";
            return "Overnight";
        }

        function isAggregateShiftSummaryRow(text) {
            const s = String(text || "");
            if (/\/day\b|cashier marks|\bbefore\)|%\s*\(was\b|\bworst day\b|\bbest day\b/i.test(s)) return true;
            if (/^(?:morning|afternoon|evening|late\s*night|overnight)\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*[–—-]/i.test(s.trim())) return true;
            return false;
        }
        function isAggregateShiftTable(headers) {
            const hs = (headers || []).join(" ");
            return /\bshift\b/.test(hs) && /(mistakes|complained|worst day|best day|retaps|time)/.test(hs);
        }
        function isWorkerRosterRow(mapLabel, detail, channel) {
            const ml = String(mapLabel || "");
            const s = String(detail || "");
            const ch = String(channel || "").trim();
            if (ml.split(",").length >= 3) return true;
            if (/^w\d+\s*\|/i.test(s.trim()) && !/(retap|recast|mistake|cashier|missed|error|fail|report|\bch\.?\s*\d)/i.test(s)) return true;
            if (!ch && (s.match(/,/g) || []).length >= 3 && !/(retap|recast|mistake|cashier|missed|error|fail|report)/i.test(s)) return true;
            return false;
        }
        function extractExplicitChannel(dedicatedCell, fullText) {
            if (dedicatedCell) {
                const m1 = String(dedicatedCell).match(/(?:ch\.?\s*)?(\d{1,2})\b/i);
                if (m1 && Number(m1[1]) >= 1 && Number(m1[1]) <= 31) return m1[1];
            }
            const m2 = String(fullText || "").match(/\bch\.?\s*(\d{1,2})\b/i);
            if (m2 && Number(m2[1]) >= 1 && Number(m2[1]) <= 31) return m2[1];
            return "";
        }

        let lastDetailedMistakePushAt = 0;

        function pushMistakesFromRecords(list, workerFallback, pageLabel) {
            list.slice(0, 60).forEach(rec => {
                const detail = String(rec.detail || "").slice(0, 280);
                if (isAggregateShiftSummaryRow(detail)) return;
                const hasRealTs = Boolean(rec.hasRealTs && Number(rec.ts) > 0);
                if (!hasRealTs) return; // Nunca estampar "ahora" en filas/eventos sin hora real
                const ts = Number(rec.ts);
                const kind = String(rec.kind || "").slice(0, 32);
                if (kind !== "retap" || isNonRetapText(detail)) return;
                const w = String(rec.worker || workerFallback || "").slice(0, 48);
                const ml = String(rec.map_label || "").slice(0, 80);
                const mk = ml.toLowerCase().replace(/[^a-z0-9]/g, "");
                const ch = String(rec.channel || "").slice(0, 16);
                if (isWorkerRosterRow(ml, detail, ch)) return;
                const hasNumericApiId = Boolean(rec.id && /^\d+$/.test(String(rec.id)));
                if (!/(retap|recast)/i.test(detail) && !hasNumericApiId && !(ch || ml)) return;
                const embTs = parseInariDateTs(detail);
                if (embTs !== null && Math.abs(ts - embTs) > 3600) return;
                if (ch || ml || detail) lastDetailedMistakePushAt = Date.now();
                const customer = String(rec.customer || "").slice(0, 64);
                const docId = rec.id
                    ? `inari_${String(rec.id).replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 90)}`
                    : makeId("retap", `${w}|${Math.floor(ts / 60)}|${mk}|${ch}|${detail.slice(0, 60)}`);
                fsPatch("s3l_inari_mistakes", docId, {
                    ts, worker: w, kind: "retap", shift: classifyShiftLocal(ts),
                    map_key: mk, map_label: ml, channel: ch,
                    customer,
                    detail,
                });
            });
        }

        function checkRetapsTodayDelta(afk_cards, worker, unlinkedCount) {
            try {
                const rawVal = afk_cards && afk_cards["Retaps today"];
                if (rawVal === undefined || rawVal === null || rawVal === "") return;
                const count = parseInt(String(rawVal).replace(/[^\d]/g, ""), 10);
                if (!Number.isFinite(count) || count < 0) return;
                const d = new Date();
                const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
                let prev = null;
                try {
                    const saved = typeof GM_getValue === "function" ? GM_getValue("s3l_retaps_today_state", "") : "";
                    if (saved) prev = JSON.parse(saved);
                } catch (_e) { prev = null; }
                const sameDay = Boolean(prev && prev.date === today && typeof prev.count === "number");
                if (sameDay && count > prev.count && (Date.now() - lastDetailedMistakePushAt) > 45000) {
                    const ts = Date.now() / 1000;
                    const w = String(worker || "").slice(0, 48);
                    const delta = Math.max(1, count - prev.count);
                    const unlinked = Boolean(!w && Number(unlinkedCount || 0) > 0);
                    const detail = `Retap detectado en Inari Admin (Retaps today: ${prev.count} → ${count}). Abre Audit/Session Log o pulsa Refresh para mapa y canal.`;
                    const docId = makeId("retap_cnt", `${today}|${w}|${count}`);
                    fsPatch("s3l_inari_mistakes", docId, {
                        ts, worker: w, kind: "retap", shift: classifyShiftLocal(ts),
                        map_key: "", map_label: "", channel: "", customer: "",
                        delta, prev_count: prev.count, new_count: count, unlinked,
                        detail,
                    });
                }
                if (typeof GM_setValue === "function") {
                    GM_setValue("s3l_retaps_today_state", JSON.stringify({ date: today, count }));
                }
            } catch (_e) {}
        }

        function scrapeAndPush(force) {
            const page = detectSection();
            const worker = detectWorker();
            const afk_cards = {};
            document.querySelectorAll("div").forEach(el => {
                const kids = el.children;
                if (!kids || kids.length < 2 || kids.length > 3) return;
                const t0 = (kids[0].textContent || "").trim();
                const t1 = (kids[1].textContent || "").trim();
                if (/^(AFK today|24h AFK|AFK sessions|Retaps today|24h retaps)$/i.test(t0) && t1 && t1.length <= 24) {
                    afk_cards[t0] = t1;
                }
            });

            const parsedRows = [];
            const shift_summary = [];
            document.querySelectorAll("table").forEach(tbl => {
                const headers = Array.from(tbl.querySelectorAll("thead th, tr:first-child th")).map(th => (th.textContent || "").trim().toLowerCase());
                const aggTable = isAggregateShiftTable(headers);
                Array.from(tbl.querySelectorAll("tbody tr")).slice(0, 80).forEach(tr => {
                    const cells = Array.from(tr.querySelectorAll("td")).map(td => (td.textContent || "").replace(/\s+/g, " ").trim());
                    if (!cells.length) return;
                    const joined = cells.join(" | ");
                    if (aggTable || isAggregateShiftSummaryRow(joined)) {
                        if (shift_summary.length < 10) {
                            shift_summary.push(joined.slice(0, 220));
                        }
                        return;
                    }
                    const jl = joined.toLowerCase();
                    if (!/(retap|recast)/i.test(joined)) return; // Nunca asumir retap por defecto en Deposits/Badges/Logins/Maps
                    if (isNonRetapText(joined) || /cashier|missed|checked out/.test(jl)) return;
                    const tsRow = parseRowTs(cells, joined);
                    if (tsRow === null) return; // Sin fecha/hora real en la fila, no publicar
                    const mapIdx = headers.findIndex(h => /(map|area|location)/.test(h));
                    const chIdx = headers.findIndex(h => /\b(ch|channel)\b/.test(h));
                    const wIdx = headers.findIndex(h => /(worker|caster)/.test(h));
                    const cIdx = headers.findIndex(h => /(customer|client|user|ign)/.test(h));
                    const mapVal = mapIdx >= 0 ? cells[mapIdx] : "";
                    const chVal = extractExplicitChannel(chIdx >= 0 ? cells[chIdx] : "", joined);
                    if (isWorkerRosterRow(mapVal, joined, chVal)) return;
                    parsedRows.push({
                        ts: tsRow,
                        hasRealTs: true,
                        worker: (wIdx >= 0 ? cells[wIdx] : "") || worker,
                        map_label: mapVal,
                        channel: chVal,
                        customer: cIdx >= 0 ? cells[cIdx] : "",
                        kind: "retap",
                        detail: joined,
                    });
                });
            });

            let unlinked_retaps = 0;
            try {
                const bodyTxt = String((document.body && (document.body.innerText || document.body.textContent)) || "");
                const mUnl = bodyTxt.match(/\+\s*(\d+)\s+retaps?\s+not\s+linked\s+to\s+a\s+worker/i);
                if (mUnl) {
                    const uVal = parseInt(mUnl[1], 10);
                    if (Number.isFinite(uVal) && uVal > 0 && uVal < 10000) unlinked_retaps = uVal;
                }
            } catch (_e) {}

            const retap_series = Array.isArray(window.__s3lRetapSeries)
                ? window.__s3lRetapSeries.slice(0, 200)
                : [];
            const seriesSum = retap_series.reduce((acc, p) => acc + (Number(p && p.count) || 0), 0);

            const sig = JSON.stringify({
                page, worker, afk_cards, ss: shift_summary,
                n: parsedRows.length, h: parsedRows.slice(0, 5).map(r => r.detail),
                unl: unlinked_retaps, rsLen: retap_series.length, rsSum: seriesSum,
            });
            const now = Date.now();
            const minIdleMs = document.hidden ? 300000 : 120000;
            if (!force && sig === lastSig && (now - lastSentAt) < minIdleMs) return;
            lastSig = sig; lastSentAt = now;
            const snapId = `snap_${page.toLowerCase().replace(/[^a-z0-9]/g, "_") || "admin"}_${worker.toLowerCase() || "all"}`;
            const snapData = {
                ts: Date.now() / 1000, page, worker, afk_cards,
                endpoint: String(window.location.pathname || "/admin").slice(0, 120),
            };
            if (shift_summary.length) snapData.shift_summary = shift_summary;
            if (unlinked_retaps > 0) snapData.unlinked_retaps = unlinked_retaps;
            if (retap_series.length) snapData.retap_series = retap_series;
            fsPatch("s3l_inari_snapshots", snapId, snapData, () => {
                showAdminBadge(`🟢 Cloud Hub en vivo (${page})`, "#69F0AE", true);
            });
            checkRetapsTodayDelta(afk_cards, worker, unlinked_retaps);
            if (parsedRows.length) pushMistakesFromRecords(parsedRows, worker, page);
        }

        function isInterestingUrl(u) {
            return /(admin|worker|afk|retap|recast|mistake|shift|audit|report|session)/i.test(String(u || "")) && !/googleapis\.com|127\.0\.0\.1|localhost/i.test(String(u || ""));
        }
        function isAggregateSummaryObj(data) {
            const keys = Object.keys(data || {}).map(k => k.toLowerCase());
            return keys.some(k => ["worst_day", "worstday", "best_day", "bestday", "complained_pct", "complainedpct", "shift_summary", "shiftsummary", "cashier_marks", "cashiermarks", "total_mistakes"].includes(k));
        }
        function walkJson(data, workerFb, out, depth) {
            if (!data || depth > 5 || out.length >= 60) return;
            if (Array.isArray(data)) { data.forEach(x => walkJson(x, workerFb, out, depth + 1)); return; }
            if (typeof data !== "object") return;
            if (isAggregateSummaryObj(data)) return;
            const blob = (Object.keys(data).join(" ") + " " + Object.values(data).filter(v => typeof v === "string").join(" ")).toLowerCase();
            if (/(retap|recast|mistake|cashier|missed|complain|report|audit)/.test(blob)) {
                const ml = String(data.map_name || data.mapName || data.map || data.area || "").trim();
                const chRaw = String(data.channel || data.ch || data.channel_num || "");
                const cm = chRaw.match(/(\d{1,2})/);
                const chVal = cm && Number(cm[1]) >= 1 && Number(cm[1]) <= 31 ? cm[1] : "";
                const tsRaw = data.ts || data.timestamp || data.created_at || data.createdAt || data.time;
                let ts = Date.now() / 1000;
                let hasRealTs = false;
                if (typeof tsRaw === "number" && tsRaw > 1e9) { ts = tsRaw > 1e12 ? tsRaw / 1000 : tsRaw; hasRealTs = true; }
                else if (typeof tsRaw === "string" && !isNaN(Date.parse(tsRaw))) { ts = Date.parse(tsRaw) / 1000; hasRealTs = true; }
                const detail = String(data.detail || data.reason || data.message || data.note || data.action || "").trim();
                if (!isAggregateShiftSummaryRow(detail) && (hasRealTs || data.id) && (ml || chVal || detail)) {
                    out.push({
                        id: data.id, ts, hasRealTs,
                        worker: data.worker || data.worker_name || data.workerName || workerFb,
                        map_label: ml, channel: chVal,
                        customer: data.customer || data.user || data.username || data.ign || "",
                        kind: /cashier|missed/.test(blob) ? "cashier_mark" : (/report/.test(blob) ? "report" : (/audit/.test(blob) ? "audit" : "retap")),
                        detail,
                    });
                    return;
                }
            }
            Object.values(data).forEach(v => { if (v && typeof v === "object") walkJson(v, workerFb, out, depth + 1); });
        }

        if (Array.isArray(window.__s3lPendingApiRecords) && window.__s3lPendingApiRecords.length) {
            const queued = window.__s3lPendingApiRecords.splice(0, window.__s3lPendingApiRecords.length);
            pushMistakesFromRecords(queued, detectWorker(), detectSection());
        }
        window.__s3lAdminPushMistakes = (recs) => pushMistakesFromRecords(recs, detectWorker(), detectSection());
        window.__s3lAdminDetectWorker = detectWorker;
        window.__s3lAdminIsWorkerRosterRow = isWorkerRosterRow;
        window.__s3lAdminIsAggregateShiftSummaryRow = isAggregateShiftSummaryRow;

        showAdminBadge("🟡 Cloud Hub iniciando (clic p/config)", "#FFD54F", true);
        setTimeout(() => scrapeAndPush(true), 2000);
        setInterval(() => scrapeAndPush(false), 30000);
        console.log("[Soni3Laws Live Bridge v5.15] Modo Admin Firebase activo ->", FB_PROJECT_ID);
    }

    const INARI_MONTHS = {
        ene: 0, enero: 0, jan: 0, january: 0,
        feb: 1, febrero: 1, february: 1,
        mar: 2, marzo: 2, march: 2,
        abr: 3, abril: 3, apr: 3, april: 3,
        may: 4, mayo: 4,
        jun: 5, junio: 5, june: 5,
        jul: 6, julio: 6, july: 6,
        ago: 7, agosto: 7, aug: 7, august: 7,
        sep: 8, sept: 8, septiembre: 8, september: 8,
        oct: 9, octubre: 9, october: 9,
        nov: 10, noviembre: 10, november: 10,
        dic: 11, diciembre: 11, dec: 11, december: 11,
    };
    const NON_RETAP_RX = /deposits on record|\badmin-adj\b|\bdeduction\b|\bmove_requested\b|\bmove requested\b|\bsession_checked_out\b|\bsession_force_deleted\b|✨\s*feature\b|\bbounty awarded\b/i;

    function isNonRetapText(text) {
        return NON_RETAP_RX.test(String(text || ""));
    }

    function parseInariDateTs(text) {
        const s = String(text || "").trim();
        if (!s) return null;
        let m = s.match(/(\d{1,2})\s+([a-záéíóú]{3,12})\.?\s+(\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*([ap])\.?\s*m\.?)?/i);
        if (m) {
            const key = String(m[2]).toLowerCase();
            const mon = INARI_MONTHS[key] !== undefined ? INARI_MONTHS[key] : INARI_MONTHS[key.slice(0, 3)];
            if (mon !== undefined) {
                let h = Number(m[4]);
                const min = Number(m[5]), sec = Number(m[6] || 0), d = Number(m[1]), y = Number(m[3]);
                if (m[7]) { if (h < 1 || h > 12) return null; h = (h % 12) + (m[7].toLowerCase() === "p" ? 12 : 0); }
                if (d >= 1 && d <= 31 && h >= 0 && h <= 23 && min >= 0 && min <= 59) {
                    const dt = new Date(y, mon, d, h, min, sec, 0);
                    return isNaN(dt.getTime()) ? null : dt.getTime() / 1000;
                }
                return null;
            }
        }
        m = s.match(/\b(20\d{2})-(\d{2})-(\d{2})[T\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?/);
        if (m) {
            const isoLike = `${m[1]}-${m[2]}-${m[3]}T${String(m[4]).padStart(2, "0")}:${m[5]}:${m[6] || "00"}`;
            const tz = s.match(/(Z|[+-]\d{2}:?\d{2})\s*$/);
            if (tz) { const p = Date.parse(isoLike + (tz[1] === "Z" ? "Z" : tz[1])); if (!isNaN(p)) return p / 1000; }
            const dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]), Number(m[6] || 0), 0);
            return isNaN(dt.getTime()) ? null : dt.getTime() / 1000;
        }
        m = s.match(/\b(\d{1,2})[\/-](\d{1,2})[\/-](20\d{2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*([ap])\.?\s*m\.?)?/i);
        if (m) {
            let h = Number(m[4]);
            const min = Number(m[5]), sec = Number(m[6] || 0), d = Number(m[1]), mon = Number(m[2]) - 1, y = Number(m[3]);
            if (m[7]) { if (h < 1 || h > 12) return null; h = (h % 12) + (m[7].toLowerCase() === "p" ? 12 : 0); }
            if (d >= 1 && d <= 31 && mon >= 0 && mon <= 11 && h >= 0 && h <= 23 && min >= 0 && min <= 59) {
                const dt = new Date(y, mon, d, h, min, sec, 0);
                return isNaN(dt.getTime()) ? null : dt.getTime() / 1000;
            }
        }
        return null;
    }

    function parseRowTs(cells, joined) {
        const cs = Array.isArray(cells) ? cells : [];
        for (const c of cs) {
            const t = parseInariDateTs(c);
            if (t !== null) return t;
        }
        const dateCell = cs.find(c => /^\s*(\d{1,2}\s+[a-záéíóú]{3,12}\.?\s+\d{4}|20\d{2}-\d{2}-\d{2}|\d{1,2}[\/-]\d{1,2}[\/-]\d{4})\s*$/i.test(c));
        const timeCell = cs.find(c => /^\s*\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?\s*m\.?)?\s*$/i.test(c));
        if (dateCell && timeCell) {
            const t = parseInariDateTs(`${dateCell} ${timeCell}`);
            if (t !== null) return t;
        }
        if (/(retap|recast)/i.test(String(joined || ""))) {
            const m = String(joined || "").match(/\b(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(?:([ap])\.?\s*m\.?)?/i);
            if (m) {
                let h = Number(m[1]);
                const min = Number(m[2]), sec = Number(m[3] || 0);
                if (m[4]) { if (h < 1 || h > 12) return null; h = (h % 12) + (m[4].toLowerCase() === "p" ? 12 : 0); }
                if (h >= 0 && h <= 23 && min >= 0 && min <= 59) {
                    const now = new Date();
                    const dt = new Date(now.getFullYear(), now.getMonth(), now.getDate(), h, min, sec, 0);
                    if (dt.getTime() > Date.now() + 300000) dt.setDate(dt.getDate() - 1);
                    return dt.getTime() / 1000;
                }
            }
        }
        return null;
    }

    function classifyApiRetapKind(obj, detail, pKey) {
        const ownType = [obj && obj.kind, obj && obj.type, obj && obj.action, obj && obj.event, obj && obj.event_type, obj && obj.category]
            .filter(v => typeof v === "string" && v).join(" ");
        const s = `${String(detail || "")} ${ownType}`.toLowerCase();
        if (isNonRetapText(s)) return "";
        const pk = String(pKey || "").toLowerCase();
        if (isNonRetapText(pk)) return "";
        if (/(cashier|checked out|deposit|bounty|move_requested|feature)/.test(s) && !/(retap|recast)/.test(s)) return "";
        if (/(retap|recast)/.test(s)) return "retap";
        if (/(retap|recast)/.test(pk) && !/(setting|config)/.test(pk)) return "retap";
        return "";
    }

    function isInterestingAdminUrl(u) {
        return /(admin|worker|afk|retap|recast|mistake|shift|audit|report|session|log|timeline|stats|analytics|dashboard|volume|history|series)/i.test(String(u || "")) && !/googleapis\.com|127\.0\.0\.1|localhost/i.test(String(u || ""));
    }
    function parseAnyAdminTs(tsRaw) {
        if (typeof tsRaw === "number" && isFinite(tsRaw) && tsRaw > 1e9) {
            return tsRaw > 1e12 ? tsRaw / 1000 : tsRaw;
        }
        if (typeof tsRaw === "string" && tsRaw.trim()) {
            const sTs = tsRaw.trim();
            if (/^\d{10}(\.\d+)?$/.test(sTs) || /^\d{13}$/.test(sTs)) {
                const n = Number(sTs);
                return isFinite(n) && n > 1e9 ? (n > 1e12 ? n / 1000 : n) : null;
            }
            const p = parseInariDateTs(sTs) || (isNaN(Date.parse(sTs)) ? null : Date.parse(sTs) / 1000);
            if (p !== null && isFinite(p) && p > 1e9) return p;
        }
        return null;
    }
    function _addSeriesBucket(outMap, tsSec, countVal, workerName) {
        if (!isFinite(tsSec) || tsSec <= 1e9) return;
        const c = Math.round(Number(countVal));
        if (!Number.isFinite(c) || c <= 0 || c >= 10000) return;
        const bucketTs = Math.floor(tsSec / 3600) * 3600;
        const w = String(workerName || "").trim().slice(0, 48);
        const key = `${bucketTs}|${w.toLowerCase()}`;
        const prev = outMap.get(key);
        if (!prev) outMap.set(key, { ts: bucketTs, count: c, worker: w });
        else prev.count = Math.max(prev.count, c);
    }
    function extractRetapSeriesAdmin(data, workerFb, outMap, depth, parentKey, rawTsMap) {
        if (data === null || data === undefined || depth > 7) return;
        if (!rawTsMap) rawTsMap = new Map();
        const pKey = String(parentKey || "").toLowerCase();
        const badKeyRx = /(deposit|cashier|revenue|income|payout|customer|session_check|shift_summary|afk_window|afkwindow|downtime)/i;
        const retapKeyRx = /(retap|recast)/i;
        const seriesKeyRx = /(series|timeline|volume|bucket|hourly|history|points|chart)/i;
        if (badKeyRx.test(pKey) && !retapKeyRx.test(pKey)) return;

        if (Array.isArray(data)) {
            const isRetapArr = retapKeyRx.test(pKey);
            data.forEach(x => {
                if (isRetapArr && (typeof x === "number" || typeof x === "string")) {
                    const t = parseAnyAdminTs(x);
                    if (t !== null) {
                        const bTs = Math.floor(t / 3600) * 3600;
                        const w = String(workerFb || "").trim().slice(0, 48);
                        const k = `${bTs}|${w.toLowerCase()}`;
                        const cur = rawTsMap.get(k);
                        if (!cur) rawTsMap.set(k, { ts: bTs, count: 1, worker: w });
                        else cur.count += 1;
                    }
                    return;
                }
                extractRetapSeriesAdmin(x, workerFb, outMap, depth + 1, parentKey, rawTsMap);
            });
            if (depth === 0) {
                rawTsMap.forEach((val, key) => {
                    const prev = outMap.get(key);
                    if (!prev || val.count > prev.count) outMap.set(key, val);
                });
            }
            return;
        }
        if (typeof data !== "object") return;

        const ownWorker = (typeof data.worker === "string" && data.worker.trim() && data.worker.trim().length <= 32)
            ? data.worker.trim()
            : ((typeof data.worker_name === "string" && data.worker_name.trim() && data.worker_name.trim().length <= 32)
                ? data.worker_name.trim()
                : ((typeof data.workerName === "string" && data.workerName.trim() && data.workerName.trim().length <= 32)
                    ? data.workerName.trim()
                    : ((typeof data.name === "string" && data.name.trim() && data.name.trim().length <= 32 && (seriesKeyRx.test(pKey) || retapKeyRx.test(pKey) || pKey === "workers"))
                        ? data.name.trim()
                        : workerFb)));

        const keysLower = Object.keys(data).map(k => k.toLowerCase());
        const tsCand = data.ts ?? data.at ?? data.time ?? data.hour ?? data.bucket ?? data.start ?? data.window_start ?? data.date ?? data.created_at ?? data.createdAt;
        const cntCand = data.count ?? data.retaps ?? data.retap_count ?? data.retapCount ?? data.value ?? data.total;
        const hasRetapHint = retapKeyRx.test(pKey) || keysLower.some(k => retapKeyRx.test(k));
        const hasSeriesHint = seriesKeyRx.test(pKey) || keysLower.some(k => ["bucket", "hour", "window_start"].includes(k));

        if (tsCand !== undefined && tsCand !== null && !Array.isArray(tsCand) && typeof tsCand !== "object") {
            const tsVal = parseAnyAdminTs(tsCand);
            if (tsVal !== null) {
                if (typeof cntCand === "number" || (typeof cntCand === "string" && /^\d+$/.test(cntCand.trim()))) {
                    const numCnt = Number(cntCand);
                    if (isFinite(numCnt) && numCnt > 0 && numCnt < 10000 && (hasRetapHint || (hasSeriesHint && !badKeyRx.test(pKey)))) {
                        _addSeriesBucket(outMap, tsVal, numCnt, ownWorker);
                        return;
                    }
                } else if (retapKeyRx.test(pKey) && !data.map && !data.map_name && !data.mapName && !data.channel && !data.ch && !data.detail && !data.id) {
                    const bTs = Math.floor(tsVal / 3600) * 3600;
                    const w = String(ownWorker || "").trim().slice(0, 48);
                    const k = `${bTs}|${w.toLowerCase()}`;
                    const cur = rawTsMap.get(k);
                    if (!cur) rawTsMap.set(k, { ts: bTs, count: 1, worker: w });
                    else cur.count += 1;
                    return;
                }
            }
        }

        Object.keys(data).forEach(k => {
            const v = data[k];
            if (v && typeof v === "object") {
                extractRetapSeriesAdmin(v, ownWorker, outMap, depth + 1, k, rawTsMap);
            }
        });
        if (depth === 0) {
            rawTsMap.forEach((val, key) => {
                const prev = outMap.get(key);
                if (!prev || val.count > prev.count) outMap.set(key, val);
            });
        }
    }
    function mergeRetapSeriesIntoWindow(newBuckets) {
        if (!newBuckets || !newBuckets.size) return;
        const cutoff = (Date.now() / 1000) - (48 * 3600);
        const merged = new Map();
        const existing = Array.isArray(window.__s3lRetapSeries) ? window.__s3lRetapSeries : [];
        existing.forEach(p => {
            if (!p || !(Number(p.ts) >= cutoff) || !(Number(p.count) > 0)) return;
            const w = String(p.worker || "").trim().slice(0, 48);
            const k = `${Math.floor(Number(p.ts) / 3600) * 3600}|${w.toLowerCase()}`;
            merged.set(k, { ts: Math.floor(Number(p.ts) / 3600) * 3600, count: Math.round(Number(p.count)), worker: w });
        });
        newBuckets.forEach((val, key) => {
            if (!(val.ts >= cutoff) || !(val.count > 0)) return;
            const prev = merged.get(key);
            if (!prev || val.count >= prev.count) merged.set(key, val);
        });
        window.__s3lRetapSeries = Array.from(merged.values())
            .sort((a, b) => a.ts - b.ts)
            .slice(-200);
    }
    function isAggregateSummaryObjEarly(data) {
        const keys = Object.keys(data || {}).map(k => k.toLowerCase());
        return keys.some(k => ["worst_day", "worstday", "best_day", "bestday", "complained_pct", "complainedpct", "shift_summary", "shiftsummary", "cashier_marks", "cashiermarks", "total_mistakes"].includes(k));
    }
    function walkJsonAdmin(data, workerFb, out, depth, parentKey) {
        if (!data || depth > 6 || out.length >= 60) return;
        if (Array.isArray(data)) {
            data.forEach(x => walkJsonAdmin(x, workerFb, out, depth + 1, parentKey));
            return;
        }
        if (typeof data !== "object") return;
        if (isAggregateSummaryObjEarly(data)) return;
        const pKey = String(parentKey || "").toLowerCase();
        const kwRx = /(retap|recast|mistake|cashier|missed|complain|report|audit)/;
        const blob = (Object.keys(data).join(" ") + " " + Object.values(data).filter(v => typeof v === "string").join(" ")).toLowerCase();
        const nextWorkerFb = (typeof data.worker === "string" && data.worker.trim() && data.worker.trim().length <= 32)
            ? data.worker.trim()
            : ((typeof data.worker_name === "string" && data.worker_name.trim() && data.worker_name.trim().length <= 32)
                ? data.worker_name.trim()
                : ((typeof data.workerName === "string" && data.workerName.trim() && data.workerName.trim().length <= 32)
                    ? data.workerName.trim()
                    : ((typeof data.name === "string" && data.name.trim() && data.name.trim().length <= 32 && pKey === "workers")
                        ? data.name.trim()
                        : workerFb)));
        if (kwRx.test(blob) || kwRx.test(pKey)) {
            const ml = String(data.map_name || data.mapName || data.map || data.area || data.location || "").trim();
            const chRaw = String(data.channel || data.ch || data.channel_num || data.channelNumber || "");
            const cm = chRaw.match(/(\d{1,2})/);
            const chVal = cm && Number(cm[1]) >= 1 && Number(cm[1]) <= 31 ? cm[1] : "";
            const tsRaw = data.at || data.ts || data.timestamp || data.created_at || data.createdAt || data.time || data.date;
            let ts = 0;
            let hasRealTs = false;
            const parsedTs = parseAnyAdminTs(tsRaw);
            if (parsedTs !== null) { ts = parsedTs; hasRealTs = true; }
            const detail = String(data.detail || data.reason || data.message || data.note || data.action || "").trim();
            const kind = classifyApiRetapKind(data, detail, pKey);
            const isAgg = typeof window.__s3lAdminIsAggregateShiftSummaryRow === "function"
                ? window.__s3lAdminIsAggregateShiftSummaryRow(detail)
                : /\/day\b|cashier marks|\bbefore\)|%\s*\(was\b|\bworst day\b|\bbest day\b/i.test(detail);
            const isRoster = typeof window.__s3lAdminIsWorkerRosterRow === "function"
                ? window.__s3lAdminIsWorkerRosterRow(ml, detail, chVal)
                : (ml.split(",").length >= 3);
            if (!isAgg && !isRoster && hasRealTs && kind === "retap" && (ml || chVal || detail || data.id)) {
                out.push({
                    id: data.id, ts, hasRealTs,
                    worker: data.worker || data.worker_name || data.workerName || data.caster || nextWorkerFb,
                    map_label: ml, channel: chVal,
                    customer: data.customer || data.client || data.user || data.username || data.ign || "",
                    kind: "retap",
                    detail: detail || (ml ? `${ml}${chVal ? ` CH.${chVal}` : ""}` : ""),
                });
                return;
            }
        }
        Object.keys(data).forEach(k => {
            const v = data[k];
            if (v && typeof v === "object") walkJsonAdmin(v, nextWorkerFb, out, depth + 1, k);
        });
    }

    function installEarlyAdminNetworkHooks() {
        const pageWin = (typeof unsafeWindow !== "undefined" ? unsafeWindow : window);
        if (pageWin.__s3lAdminHooksInstalled) return;
        pageWin.__s3lAdminHooksInstalled = true;
        window.__s3lPendingApiRecords = window.__s3lPendingApiRecords || [];

        const handleJson = (data) => {
            try {
                const workerFb = typeof window.__s3lAdminDetectWorker === "function" ? window.__s3lAdminDetectWorker() : "";
                const seriesMap = new Map();
                extractRetapSeriesAdmin(data, workerFb, seriesMap, 0, "");
                if (seriesMap.size) mergeRetapSeriesIntoWindow(seriesMap);
                const out = [];
                walkJsonAdmin(data, workerFb, out, 0, "");
                if (!out.length) return;
                if (typeof window.__s3lAdminPushMistakes === "function") {
                    window.__s3lAdminPushMistakes(out);
                } else {
                    window.__s3lPendingApiRecords.push(...out.slice(0, 60));
                }
            } catch (_e) {}
        };

        try {
            const origFetch = pageWin.fetch;
            if (typeof origFetch === "function") {
                pageWin.fetch = function() {
                    const reqUrl = typeof arguments[0] === "string" ? arguments[0] : (arguments[0]?.url || "");
                    return origFetch.apply(this, arguments).then(resp => {
                        try {
                            if (resp && resp.ok && isInterestingAdminUrl(reqUrl) && String(resp.headers.get("content-type") || "").includes("json")) {
                                resp.clone().json().then(handleJson).catch(() => {});
                            }
                        } catch (_e) {}
                        return resp;
                    });
                };
            }
        } catch (_e) {}

        try {
            const origOpen = pageWin.XMLHttpRequest && pageWin.XMLHttpRequest.prototype.open;
            const origSend = pageWin.XMLHttpRequest && pageWin.XMLHttpRequest.prototype.send;
            if (typeof origOpen === "function" && typeof origSend === "function") {
                pageWin.XMLHttpRequest.prototype.open = function(method, url) {
                    this.__s3lUrl = url;
                    return origOpen.apply(this, arguments);
                };
                pageWin.XMLHttpRequest.prototype.send = function() {
                    this.addEventListener("load", function() {
                        try {
                            const url = this.__s3lUrl || "";
                            const ct = String(this.getResponseHeader && this.getResponseHeader("content-type") || "");
                            if (this.status >= 200 && this.status < 300 && isInterestingAdminUrl(url) && ct.includes("json") && this.responseText) {
                                handleJson(JSON.parse(this.responseText));
                            }
                        } catch (_e) {}
                    });
                    return origSend.apply(this, arguments);
                };
            }
        } catch (_e) {}
    }

    function onDomReady(fn) {
        if (document.readyState !== "loading" && document.body) {
            fn();
        } else {
            window.addEventListener("DOMContentLoaded", fn, { once: true });
        }
    }

    if (isAdminPage()) {
        installEarlyAdminNetworkHooks();
        onDomReady(() => startAdminCloudHubBridge());
    } else {
        onDomReady(() => {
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
            console.log("[Soni3Laws Live Bridge v5.15] Listo en inaribot.io/worker -> 127.0.0.1:8766 (long-poll instantáneo + FSR .fsr-row .fa)");
        });
    }
})();
