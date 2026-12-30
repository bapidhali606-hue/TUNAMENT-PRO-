
function playZxAlertBeep(type = "default") {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const tones = type === "room" ? [880, 1100, 1320] : type === "admin" ? [740, 980] : [660, 880];
    tones.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.12, ctx.currentTime + idx * 0.14);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + idx * 0.14 + 0.13);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(ctx.currentTime + idx * 0.14);
      osc.stop(ctx.currentTime + idx * 0.14 + 0.14);
    });
  } catch (e) {}
}

let zxRoomTimerInt = null;
function startRoomPopupTimer(elId, seconds = 600) {
  if (zxRoomTimerInt) clearInterval(zxRoomTimerInt);
  let rem = seconds;
  const tick = () => {
    const el = document.getElementById(elId);
    if (!el) { clearInterval(zxRoomTimerInt); return; }
    const m = String(Math.floor(rem / 60)).padStart(2, "0");
    const s = String(rem % 60).padStart(2, "0");
    el.textContent = `${m}:${s}`;
    if (rem <= 0) {
      el.textContent = "LIVE NOW";
      clearInterval(zxRoomTimerInt);
      return;
    }
    rem--;
  };
  tick();
  zxRoomTimerInt = setInterval(tick, 1000);
}

(function() {
  const saved = localStorage.getItem("zx_om_ff_theme") || "dark";
  document.documentElement.setAttribute("data-theme", saved);

  const loader = document.getElementById("zxLoader");
  if (loader && !sessionStorage.getItem("zx_loaded_once")) {
    loader.classList.add("show");
    sessionStorage.setItem("zx_loaded_once", "1");
    setTimeout(() => {
      loader.classList.add("hide");
      setTimeout(() => loader.remove(), 360);
    }, 820);
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js?v=20261230", { scope: "/" }).catch(() => {});
  }
})();

function escapeHtml(str) {
  return String(str == null ? "" : str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || "dark";
  const next = cur === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  localStorage.setItem("zx_om_ff_theme", next);
  showToast(next === "dark" ? "Dark theme enabled" : "Light theme enabled");
}

function getCsrf() {
  const el = document.querySelector('meta[name="csrf-token"]');
  return el ? el.getAttribute("content") : "";
}

function showToast(msg, isError = false) {
  const t = document.getElementById("toast");
  if (!t) return alert(msg);
  t.textContent = msg;
  t.style.borderColor = isError ? "var(--danger)" : "var(--success)";
  t.style.display = "block";
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => { t.style.display = "none"; }, 3600);
}

function triggerVibrate(pattern = [250, 100, 250]) {
  try {
    if (navigator && typeof navigator.vibrate === "function") {
      navigator.vibrate(pattern);
    }
  } catch (_) {}
}

function playAlertChime() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!window.__zxAudioCtx) window.__zxAudioCtx = new AudioCtx();
    const ctx = window.__zxAudioCtx;
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(740, now);
    osc.frequency.setValueAtTime(980, now + 0.11);
    gain.gain.setValueAtTime(0.08, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.35);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.36);
  } catch (_) {}
}

function refreshBellButtons() {
  const granted = ("Notification" in window && Notification.permission === "granted") ||
                  localStorage.getItem("zx_alerts_enabled") === "1";
  document.querySelectorAll(".alert-bell-btn").forEach(btn => {
    btn.classList.toggle("alert-on", granted);
  });
}

async function enableAlertsAndVibrate(showConfirm = true) {
  localStorage.setItem("zx_alerts_enabled", "1");
  playAlertChime();
  triggerVibrate([150, 60, 150]);
  if ("Notification" in window && Notification.permission === "default") {
    try {
      await Notification.requestPermission();
    } catch (_) {}
  }
  refreshBellButtons();
  if (showConfirm) {
    const status = ("Notification" in window && Notification.permission === "granted")
      ? "Notifications & vibration enabled!"
      : "Vibration & popup alerts enabled!";
    showToast(status);
  }
}

async function sendPhoneNotification(title, body, targetUrl = "/", vibPattern = [260, 100, 260, 100, 420]) {
  triggerVibrate(vibPattern);
  playAlertChime();
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const opts = {
    body: body,
    icon: "/static/images/zx-icon-192.png?v=20261230",
    badge: "/static/images/zx-icon-monochrome.png?v=20261230",
    vibrate: vibPattern,
    tag: "zx-" + title.slice(0, 24),
    renotify: true,
    data: { url: targetUrl }
  };
  try {
    if ("serviceWorker" in navigator) {
      const reg = await navigator.serviceWorker.getRegistration("/");
      if (reg && typeof reg.showNotification === "function") {
        await reg.showNotification(title, opts);
        return;
      }
    }
    const n = new Notification(title, { body: body, icon: "/static/images/zx-icon-192.png?v=20261230" });
    n.onclick = () => { window.focus(); window.location.href = targetUrl; };
  } catch (_) {}
}

async function apiPost(url, data = {}) {
  const res = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Accept": "application/json",
      "X-CSRF-Token": getCsrf(),
      "X-Current-Path": window.location.pathname
    },
    body: JSON.stringify(data)
  });

  const ctype = (res.headers.get("content-type") || "").toLowerCase();
  if (res.redirected && res.url && res.url.includes("/login")) {
    const data401 = {
      ok: false,
      login_required: true,
      error: "Please login first to continue.",
      redirect: "/login?next=" + encodeURIComponent(window.location.pathname)
    };
    const err = new Error(data401.error);
    err.data = data401;
    throw err;
  }

  let json = null;
  if (ctype.includes("application/json")) {
    json = await res.json().catch(() => null);
  }
  if (!json) {
    const fallbackMsg = res.status === 401
      ? "Please login first to continue."
      : `Server error (${res.status}). Please refresh and try again.`;
    json = { ok: false, login_required: res.status === 401, error: fallbackMsg };
  }
  if (!res.ok || !json.ok) {
    const err = new Error(json.error || "Request failed");
    err.data = json;
    throw err;
  }
  return json;
}

async function apiPostFormData(url, formData) {
  const res = await fetch(url, {
    method: "POST",
    headers: {
      "Accept": "application/json",
      "X-CSRF-Token": getCsrf(),
      "X-Current-Path": window.location.pathname
    },
    body: formData
  });
  const ctype = (res.headers.get("content-type") || "").toLowerCase();
  let json = null;
  if (ctype.includes("application/json")) {
    json = await res.json().catch(() => null);
  }
  if (!json) {
    json = {
      ok: false,
      login_required: res.status === 401,
      error: res.status === 401 ? "Please login first to continue." : `Server error (${res.status}).`
    };
  }
  if (!res.ok || !json.ok) {
    const err = new Error(json.error || "Request failed");
    err.data = json;
    throw err;
  }
  return json;
}

function copyText(txt, label = "Copied") {
  const val = String(txt == null ? "" : txt);
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(val).then(() => showToast(label)).catch(() => fallbackCopy(val, label));
  } else {
    fallbackCopy(val, label);
  }
}

function fallbackCopy(val, label) {
  const ta = document.createElement("textarea");
  ta.value = val;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.focus();
  ta.select();
  try {
    document.execCommand("copy");
    showToast(label);
  } catch (_) {
    showToast("Copy failed", true);
  }
  document.body.removeChild(ta);
}

function closeZxModal(forceClose = false) {
  if (window.__zxModalLocked && !forceClose) return;
  window.__zxModalLocked = false;
  const m = document.getElementById("zxModalBg");
  if (m) m.classList.remove("open");
}

function openZxModal(html) {
  const bg = document.getElementById("zxModalBg");
  const box = document.getElementById("zxModalBox");
  if (!bg || !box) return;
  box.innerHTML = html;
  bg.classList.add("open");
  box.querySelectorAll("[data-copy]").forEach(btn => {
    btn.addEventListener("click", () => copyText(btn.dataset.copy, btn.dataset.label || "Copied"));
  });
}

function _isSafeLink(url) {
  const u = String(url || "").trim();
  return u.startsWith("https://") || u.startsWith("http://");
}

function showUpdateModal(upd, isPreview = false) {
  if (!upd) return;
  const locked = Boolean(upd.force && !isPreview);
  window.__zxModalLocked = locked;

  const badgeText = locked ? `UPDATE REQUIRED · v${upd.version || "1.0"}` : `UPDATE · v${upd.version || "1.0"}`;
  const badgeClass = locked ? "badge badge-live" : "badge";
  let btnsHtml = "";

  if (_isSafeLink(upd.primary_url)) {
    btnsHtml += `<a href="${escapeHtml(upd.primary_url)}" target="_blank" rel="noopener noreferrer" class="btn btn-primary">Update Now</a>`;
  }

  const list = Array.isArray(upd.buttons) ? upd.buttons : [];
  for (const b of list) {
    if (!_isSafeLink(b.url)) continue;
    const styleCls = b.style === "success" ? "btn-success" : (b.style === "outline" ? "btn-outline" : "btn-primary");
    btnsHtml += `<a href="${escapeHtml(b.url)}" target="_blank" rel="noopener noreferrer" class="btn ${styleCls}">${escapeHtml(b.label)}</a>`;
  }

  if (!locked) {
    btnsHtml += `<button type="button" class="btn btn-outline" onclick="closeZxModal(true)">Later</button>`;
  }

  openZxModal(`
    <div class="meta-row">
      <span class="${badgeClass}">${escapeHtml(badgeText)}</span>
      ${locked ? "" : '<button type="button" class="icon-btn" onclick="closeZxModal(true)" aria-label="Close">✕</button>'}
    </div>
    <h3>${escapeHtml(upd.title || "Update Available")}</h3>
    ${upd.message ? `<p class="muted" style="font-size:0.8rem;margin:6px 0 4px;white-space:pre-line;">${escapeHtml(upd.message)}</p>` : ""}
    <div class="update-btn-stack">${btnsHtml}</div>
  `);
}

async function openUpdateNow() {
  try {
    const res = await fetch("/api/update/info");
    if (!res.ok) return showToast("Could not check updates.", true);
    const data = await res.json();
    if (data.ok && data.update) {
      showUpdateModal(data.update, true);
    } else {
      showToast("No new update available right now.");
    }
  } catch (_) {
    showToast("Could not check updates.", true);
  }
}

function updateCountdowns() {
  const now = Date.now();
  document.querySelectorAll("[data-countdown]").forEach(el => {
    const raw = (el.getAttribute("data-countdown") || "").trim();
    if (!raw) return;
    const target = new Date(raw.replace(" ", "T")).getTime();
    if (Number.isNaN(target)) {
      el.textContent = raw;
      return;
    }
    const diff = target - now;
    if (diff <= 0) {
      el.textContent = "LIVE NOW";
      el.style.color = "var(--danger)";
    } else {
      const d = Math.floor(diff / 86400000);
      const h = Math.floor((diff % 86400000) / 3600000);
      const m = Math.floor((diff % 3600000) / 60000);
      const s = Math.floor((diff % 60000) / 1000);
      el.textContent = d > 0 ? `${d}d ${h}h ${m}m` : `${h}h ${m}m ${s}s`;
    }
  });
}

setInterval(updateCountdowns, 1000);

document.addEventListener("DOMContentLoaded", () => {
  updateCountdowns();
  refreshBellButtons();

  const modalBg = document.getElementById("zxModalBg");
  if (modalBg) {
    modalBg.addEventListener("click", (e) => {
      if (e.target === modalBg) closeZxModal();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeZxModal();
  });

  const path = window.location.pathname;
  if (path.startsWith("/admin")) {
    if (path !== "/admin/login") {
      checkAdminAlerts();
      setInterval(checkAdminAlerts, 6000);
    }
  } else {
    checkLiveAlerts();
    setInterval(checkLiveAlerts, 6000);
  }
});

// PLAYER LIVE ALERTS: Room ID & Password + Vibrate + Phone Notification + Prize Updates + Updates
async function checkLiveAlerts() {
  try {
    const wParam = (new URLSearchParams(location.search).get("welcome") === "1" || sessionStorage.getItem("zx_just_registered") === "1") ? "?welcome=1" : "";
    if (wParam) sessionStorage.removeItem("zx_just_registered");
    const res = await fetch("/api/alerts/check" + wParam, { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    if (!data.ok) return;

    const upd = data.update_alert;
    if (upd && upd.force) {
      showUpdateModal(upd, false);
      return;
    }


    if (data.welcome_popup) {
    const wp = data.welcome_popup;
    const ver = encodeURIComponent(String(wp.version || wp.name || "1"));
    const doneKey = `zx_welcome_done_${ver}`;
    const stepKey = `zx_welcome_step_${ver}`;
    /* show welcome steps on new signup */

    const tgUrl = escapeHtml(wp.telegram_url || "https://t.me/Zx_OM_FF_07");
    const waUrl = escapeHtml(wp.whatsapp_url || "https://wa.me/19289142507");
    const playerName = escapeHtml(wp.name || "Player");

    const steps = [
      {
        badge: "/static/images/logo.png?v=3",
        title: `Welcome, ${playerName}!`,
        desc: "Quick setup for instant Room ID alerts, giveaway codes, and live match updates.",
        body: `<button type="button" class="btn btn-primary btn-block" style="background:linear-gradient(135deg,#00ff66,#00d4ff);color:#041018;font-weight:800;border:0;box-shadow:0 0 16px rgba(0,255,102,.35);" onclick="window.__zxNextWelcomeStep(1)">Next →</button>`
      },
      {
        badge: "/static/images/logo.png?v=3",
        title: "Join Telegram Channel",
        desc: "Official drops, Room IDs, and tournament updates.",
        body: `<div style="display:flex;flex-direction:column;gap:8px;"><a href="${tgUrl}" target="_blank" rel="noopener" class="btn btn-primary btn-block" style="background:linear-gradient(135deg,#0088cc,#38bdf8);border:0;box-shadow:0 0 14px rgba(56,189,248,.35);">Join Telegram Channel</a><button type="button" class="btn btn-outline btn-block" onclick="window.__zxNextWelcomeStep(2)">Next →</button></div>`
      },
      {
        badge: "/static/images/logo.png?v=3",
        title: "Join WhatsApp Channel",
        desc: "Fast prize reminders and squad announcements.",
        body: `<div style="display:flex;flex-direction:column;gap:8px;"><a href="${waUrl}" target="_blank" rel="noopener" class="btn btn-success btn-block" style="background:linear-gradient(135deg,#16a34a,#22c55e);border:0;box-shadow:0 0 14px rgba(34,197,94,.35);">Join WhatsApp Channel</a><button type="button" class="btn btn-outline btn-block" onclick="window.__zxNextWelcomeStep(3)">Next →</button></div>`
      },
      {
        badge: "/static/images/logo.png?v=3",
        title: "Allow Notifications",
        desc: "Enable alerts so you never miss a Room ID.",
        body: `<div style="display:flex;flex-direction:column;gap:8px;"><button type="button" class="btn btn-primary btn-block" style="background:linear-gradient(135deg,#00ff66,#22c55e);color:#041018;font-weight:800;border:0;box-shadow:0 0 16px rgba(0,255,102,.35);" onclick="window.__zxAllowWelcomeNotif()">Allow Notifications</button><button type="button" class="btn btn-outline btn-block" onclick="window.__zxFinishWelcome(true)">Continue to Website</button></div>`
      }
    ];

    window.__zxFinishWelcome = (forceSkip = false) => {
      const granted = ("Notification" in window && Notification.permission === "granted");
      if (granted) {
        localStorage.setItem(doneKey, "1");
        localStorage.removeItem(stepKey);
        closeZxModal(true);
        if (window.__zxPendingRefPopup) {
          const rp = window.__zxPendingRefPopup;
          window.__zxPendingRefPopup = null;
          setTimeout(() => window.__zxShowReferralPopup(rp), 250);
        }
        return;
      }
      localStorage.setItem(stepKey, "3");
      closeZxModal(true);
      if (forceSkip) {
        setTimeout(() => {
          if (localStorage.getItem(doneKey) !== "1") window.__zxNextWelcomeStep(3);
        }, 4000);
      }
    };

    window.__zxAllowWelcomeNotif = async () => {
      let perm = ("Notification" in window) ? Notification.permission : "unsupported";
      try {
        if ("Notification" in window && Notification.permission === "default") {
          perm = await Notification.requestPermission();
        }
      } catch (e) {}
      if (perm === "granted") {
        localStorage.setItem(doneKey, "1");
        localStorage.removeItem(stepKey);
        closeZxModal(true);
      } else {
        localStorage.setItem(stepKey, "3");
        window.__zxNextWelcomeStep(3);
      }
    };

    window.__zxNextWelcomeStep = (idx) => {
      const i = Math.max(0, Math.min(steps.length - 1, idx));
      localStorage.setItem(stepKey, String(i));
      const s = steps[i];
      const bars = steps.map((_, k) => `<span style="flex:1;height:4px;border-radius:999px;background:${k <= i ? "linear-gradient(90deg,#00ff66,#38bdf8)" : "rgba(148,163,184,.25)"};"></span>`).join("");
      playZxAlertBeep("default");
      if (navigator.vibrate) navigator.vibrate([90, 50, 120]);
      openZxModal(`
        <div style="border:1px solid rgba(0,255,102,.35);border-radius:16px;padding:14px;background:linear-gradient(160deg,rgba(15,23,42,.96),rgba(4,10,22,.98));box-shadow:0 0 24px rgba(0,255,102,.14);">
          <div style="display:flex;gap:5px;margin-bottom:10px;">${bars}</div>
          <div class="meta-row">
            <span class="badge badge-ok" style="background:rgba(0,255,102,.14);color:#00ff66;border:1px solid rgba(0,255,102,.35);">${s.badge}</span>
            <button type="button" class="icon-btn" onclick="window.__zxFinishWelcome(true)">✕</button>
          </div>
          <h3 style="margin-top:8px;">${s.title}</h3>
          <p class="muted" style="font-size:0.82rem;margin:6px 0 12px;">${s.desc}</p>
          ${s.body}
        </div>
      `);
    };

    const savedStep = parseInt(localStorage.getItem(stepKey) || "0", 10) || 0;
    window.__zxNextWelcomeStep(savedStep);
    return;
  }
    if (data.room_alerts && data.room_alerts.length > 0) {
      for (const r of data.room_alerts) {
        const key = `zx_room_seen_${r.id}_v${r.room_version || 1}_${r.room_id}`;
        if (!localStorage.getItem(key)) {
          localStorage.setItem(key, "1");
          playZxAlertBeep("room");
          sendPhoneNotification(
            `Room Ready: ${r.title}`,
            `Room ID: ${r.room_id} | Password: ${r.room_password}`,
            `/tournament/${r.id}`,
            [300, 100, 300, 100, 500]
          );
          openZxModal(`
            <div class="meta-row">
              <span class="badge badge-live">ROOM READY</span>
              <button type="button" class="icon-btn" onclick="closeZxModal(true)">✕</button>
            </div>
            <h3>${escapeHtml(r.title)}</h3>
            <div style="background:rgba(239,68,68,0.14);border:1px solid rgba(239,68,68,0.4);border-radius:10px;padding:9px 11px;margin:8px 0;font-size:0.78rem;color:#fca5a5;">
              <strong>⚠️ NOTE:</strong> Your match join fast! <strong>10 minutes</strong> match start time.
              <div style="margin-top:4px;font-family:monospace;font-size:0.95rem;color:#38bdf8;font-weight:800;">⏱ Starts in: <span id="zxRoomCountdown">10:00</span></div>
            </div>
            <div class="room-box">
              <span>Room ID: <strong>${escapeHtml(r.room_id)}</strong></span>
              <button type="button" class="btn btn-primary btn-sm" data-copy="${escapeHtml(r.room_id)}" data-label="Room ID copied">Copy</button>
            </div>
            <div class="room-box">
              <span>Password: <strong>${escapeHtml(r.room_password)}</strong></span>
              <button type="button" class="btn btn-outline btn-sm" data-copy="${escapeHtml(r.room_password)}" data-label="Password copied">Copy</button>
            </div>
            <div style="display:flex;gap:8px;margin-top:8px;">
              <a href="/tournament/${encodeURIComponent(r.id)}" class="btn btn-outline" style="flex:1;">Open Match</a>
              <button type="button" class="btn btn-primary" style="flex:1;" onclick="closeZxModal(true)">Got It</button>
            </div>
          `);
          startRoomPopupTimer("zxRoomCountdown", 600);
          return;
        }
      }
    }

    if (data.claim_updates && data.claim_updates.length > 0) {
      for (const c of data.claim_updates) {
        const cKey = `zx_claim_seen_${c.id}_${c.status}_${c.updated_at}`;
        if (!localStorage.getItem(cKey)) {
          localStorage.setItem(cKey, "1");
          const isOk = c.status === "approved";
          sendPhoneNotification(
            isOk ? "Prize Credited!" : "Prize Claim Update",
            isOk ? `₹${c.approved_amount} credited for ${c.tournament_title}` : `Claim rejected for ${c.tournament_title}`,
            `/tournament/${c.tournament_id}`,
            [200, 100, 200]
          );
          showToast(isOk ? `₹${c.approved_amount} prize credited!` : `Prize claim rejected.`, !isOk);
          return;
        }
      }
    }

    if (upd && !upd.force) {
      const uKey = `zx_update_seen_${upd.revision}`;
      if (!localStorage.getItem(uKey)) {
        localStorage.setItem(uKey, "1");
        showUpdateModal(upd, false);
        return;
      }
    }

    const bn = data.broadcast_notif;
    if (bn && bn.id) {
      const bKey = `zx_bnotif_seen_${bn.id}_${bn.created_at || ""}`;
      if (!localStorage.getItem(bKey)) {
        localStorage.setItem(bKey, "1");
        playZxAlertBeep("default");
        sendPhoneNotification(bn.title || "Notification", bn.message || "", "/dashboard", [220, 90, 220]);
        showToast(`${bn.title}: ${bn.message}`);
        openZxModal(`
          <div class="meta-row">
            <span class="badge badge-ok">📢 NOTICE</span>
            <button type="button" class="icon-btn" onclick="closeZxModal(true)">✕</button>
          </div>
          <h3>${escapeHtml(bn.title || "Notification")}</h3>
          <p class="muted" style="font-size:0.84rem;margin:8px 0 14px;white-space:pre-line;">${escapeHtml(bn.message || "")}</p>
          <button type="button" class="btn btn-primary btn-block" onclick="closeZxModal(true)">OK</button>
        `);
      }
    }

    const nt = data.new_tournament;
    if (nt) {
      const nKey = `zx_tour_seen_${nt.id}_${nt.rev || 1}`;
      const isUpdated = nt.action === 'updated';
      if (!localStorage.getItem(nKey)) {
        localStorage.setItem(nKey, "1");
        playZxAlertBeep("default");
        sendPhoneNotification(
          `${isUpdated ? '📢 Match Updated' : '🔥 New Tournament'}: ${nt.title}`,
          `Entry ₹${nt.entry_fee} | Prize ₹${nt.prize_pool} | ${nt.start_datetime}`,
          `/tournament/${nt.id}`,
          [250, 100, 250, 100, 350]
        );
        openZxModal(`
          <div class="meta-row">
            <span class="badge badge-live">${isUpdated ? "📢 MATCH UPDATED" : "🔥 NEW TOURNAMENT"}</span>
            <button type="button" class="icon-btn" onclick="closeZxModal(true)">✕</button>
          </div>
          <h3>${escapeHtml(nt.title)}</h3>
          <p class="muted" style="font-size:0.78rem;margin:5px 0 8px;">${escapeHtml(nt.game)} · ${escapeHtml(nt.mode)} · ${escapeHtml(nt.start_datetime)}</p>
          <div class="prize-row" style="margin-bottom:14px;">
            <span>Entry ₹${escapeHtml(nt.entry_fee)}</span>
            <span class="kill-chip">Kill ₹${escapeHtml(nt.per_kill_reward || 0)}</span>
            <span class="text-success">Prize ₹${escapeHtml(nt.prize_pool)}</span>
          </div>
          <div style="display:flex;gap:8px;">
            <a href="/tournament/${encodeURIComponent(nt.id)}" class="btn btn-primary" style="flex:1;">View Match</a>
            <button type="button" class="btn btn-outline" onclick="closeZxModal(true)">Later</button>
          </div>
        `);
      }
    }
  } catch (_) {}
}

// ADMIN LIVE ALERTS: New Match Join Popup + Vibrate + New Prize Claim Popup
async function checkAdminAlerts() {
  try {
    const res = await fetch("/api/admin/alerts/check", { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    if (!data.ok) return;

    // Update menu badge for pending prize claims
    const claimBadge = document.getElementById("adminClaimsBadge");
    if (claimBadge && data.counts) {
      const n = data.counts.pending_claims || 0;
      claimBadge.textContent = String(n);
      claimBadge.style.display = n > 0 ? "inline-block" : "none";
    }

    // 1. Check new Match Join
    const joins = data.latest_joins || [];
    if (joins.length > 0) {
      const maxJoinId = Math.max(...joins.map(j => j.id));
      const storedJoinRaw = localStorage.getItem("zx_admin_last_join_id");
      if (storedJoinRaw === null) {
        localStorage.setItem("zx_admin_last_join_id", String(maxJoinId));
      } else {
        const lastJoinId = parseInt(storedJoinRaw, 10) || 0;
        const freshJoin = joins.find(j => j.id > lastJoinId);
        if (freshJoin) {
          localStorage.setItem("zx_admin_last_join_id", String(maxJoinId));
          const summary = `${freshJoin.player_name} (${freshJoin.game_name} · UID ${freshJoin.game_uid}) paid ₹${freshJoin.entry_paid} for ${freshJoin.tournament_title}`;
          playZxAlertBeep("admin");
          sendPhoneNotification(
            "New Match Join!",
            summary,
            `/admin/participants?tid=${freshJoin.tournament_id}`,
            [250, 100, 250, 100, 400]
          );
          openZxModal(`
            <div class="meta-row">
              <span class="badge badge-ok">NEW MATCH JOIN</span>
              <button type="button" class="icon-btn" onclick="closeZxModal(true)">✕</button>
            </div>
            <h3>${escapeHtml(freshJoin.tournament_title)}</h3>
            <div class="room-box" style="flex-direction:column;align-items:flex-start;gap:3px;">
              <div><strong>Player:</strong> ${escapeHtml(freshJoin.player_name)}</div>
              <div style="display:flex;align-items:center;gap:6px;"><strong>Game UID:</strong> <code>${escapeHtml(freshJoin.game_uid || "-")}</code> <button type="button" class="btn btn-outline btn-sm" style="padding:2px 7px;font-size:.7rem;" data-copy="${escapeHtml(freshJoin.game_uid || "")}" data-label="Game UID copied">Copy</button></div>
              <div><strong>Game Name:</strong> ${escapeHtml(freshJoin.game_name || "-")}</div>
              <div><strong>Paid:</strong> <span class="text-success">₹${escapeHtml(freshJoin.entry_paid)}</span> · <span class="subtle">${escapeHtml(freshJoin.joined_at)}</span></div>
            </div>
            <div style="display:flex;gap:8px;margin-top:8px;">
              <a href="/admin/participants?tid=${encodeURIComponent(freshJoin.tournament_id)}" class="btn btn-primary" style="flex:1;">View Players</a>
              <button type="button" class="btn btn-outline" onclick="closeZxModal(true)">OK</button>
            </div>
          `);
          return;
        }
      }
    }

    // 2. Check new Pending Prize Claim screenshot
    const claims = data.latest_claims || [];
    if (claims.length > 0) {
      const maxClaimId = Math.max(...claims.map(c => c.id));
      const storedClaimRaw = localStorage.getItem("zx_admin_last_claim_id");
      if (storedClaimRaw === null) {
        localStorage.setItem("zx_admin_last_claim_id", String(maxClaimId));
      } else {
        const lastClaimId = parseInt(storedClaimRaw, 10) || 0;
        const freshClaim = claims.find(c => c.id > lastClaimId);
        if (freshClaim) {
          localStorage.setItem("zx_admin_last_claim_id", String(maxClaimId));
          sendPhoneNotification(
            "New Prize Claim!",
            `${freshClaim.player_name} uploaded screenshot for ${freshClaim.tournament_title} (#${freshClaim.rank_pos}, ${freshClaim.kills} kills)`,
            "/admin/claims",
            [200, 100, 300]
          );
          openZxModal(`
            <div class="meta-row">
              <span class="badge badge-warn">PRIZE CLAIM</span>
              <button type="button" class="icon-btn" onclick="closeZxModal(true)">✕</button>
            </div>
            <h3>${escapeHtml(freshClaim.tournament_title)}</h3>
            <div class="room-box" style="flex-direction:column;align-items:flex-start;gap:3px;">
              <div><strong>Player:</strong> ${escapeHtml(freshClaim.player_name)} (${escapeHtml(freshClaim.game_name)})</div>
              <div><strong>UID:</strong> <code>${escapeHtml(freshClaim.game_uid)}</code></div>
              <div><strong>Rank / Kills:</strong> #${escapeHtml(freshClaim.rank_pos)} · ${escapeHtml(freshClaim.kills)} Kills</div>
              <div><strong>Suggested Kill Prize:</strong> <span class="text-success">₹${escapeHtml(freshClaim.suggested_amount)}</span></div>
            </div>
            <div style="display:flex;gap:8px;margin-top:8px;">
              <a href="/admin/claims" class="btn btn-primary" style="flex:1;">Review Screenshot</a>
              <button type="button" class="btn btn-outline" onclick="closeZxModal(true)">Later</button>
            </div>
          `);
        }
      }
    }
  } catch (_) {}
}

function togglePassword(id) {
  const inp = document.getElementById(id);
  if (inp) inp.type = inp.type === "password" ? "text" : "password";
}

async function logoutUser() {
  try {
    const res = await apiPost("/api/logout", {});
    window.location.href = res.redirect || "/";
  } catch (e) { showToast(e.message, true); }
}


async function pollZxNotifications() {
  if (!document.querySelector(".alert-bell-btn")) return;
  if (!document.querySelector('a[href="/profile"]')) return;
  try {
    const response = await fetch("/api/notifications/latest", {headers: {"Accept":"application/json"}});
    if (response.status === 401 || !response.ok) return;
    const payload = await response.json();
    if (!payload.ok || !Array.isArray(payload.notifications)) return;
    const newest = payload.notifications[0];
    if (!newest) return;
    const key = "zx_last_notification_id";
    const previous = Number(localStorage.getItem(key) || 0);
    if (!previous) { localStorage.setItem(key, String(newest.id)); return; }
    const fresh = payload.notifications.filter(item => Number(item.id) > previous).reverse();
    fresh.forEach(item => {
      showToast("🔔 " + item.title + ": " + item.message);
      if ("Notification" in window && Notification.permission === "granted") {
        sendPhoneNotification(item.title, item.message, "/profile");
      }
    });
    if (Number(newest.id) > previous) localStorage.setItem(key, String(newest.id));
  } catch (_) {}
}
if (document.querySelector(".alert-bell-btn") && document.querySelector('a[href="/profile"]')) {
  setTimeout(pollZxNotifications, 1800);
  setInterval(pollZxNotifications, 30000);
}


// ===== Web push (FCM): register this device so alerts arrive when the site is closed =====
const ZX_VAPID_KEY = "BCh4_YT3YoOBf6_DYM2s4FAzWwjFsd_G01rDCQwqVKPUO_r74I8DOXAjvaGr1y6f1bWRcSIzWUSXLPtWGXwA9nY";

async function zxRegisterPush() {
  if (!("Notification" in window) || !("serviceWorker" in navigator)) return;
  if (Notification.permission !== "granted") return;
  try {
    const { app } = await import("/static/js/firebase-config.js");
    const { getMessaging, getToken, isSupported } = await import("https://www.gstatic.com/firebasejs/10.14.1/firebase-messaging.js");
    if (!(await isSupported())) return;
    await navigator.serviceWorker.register("/sw.js?v=20261230", { scope: "/" });
    const registration = await navigator.serviceWorker.ready;
    const token = await getToken(getMessaging(app), {
      vapidKey: ZX_VAPID_KEY,
      serviceWorkerRegistration: registration
    });
    if (token) await apiPost("/api/push/register", { token });
  } catch (err) {
    console.warn("Push registration failed:", err);
  }
}

zxRegisterPush();
if (navigator.permissions) {
  navigator.permissions.query({ name: "notifications" })
    .then(status => { status.onchange = zxRegisterPush; })
    .catch(() => {});
}
