/* SafePulse - frontend <-> backend glue. Har page ye file load karta hai. */
(function () {
  const API = location.origin;
  const page = location.pathname;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  async function api(path, method = 'GET', body) {
    const res = await fetch(API + path, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) throw new Error((await res.text()) || res.status);
    return res.json();
  }
  const getAlertId = () => sessionStorage.getItem('alertId');
  const setAlertId = (id) => sessionStorage.setItem('alertId', id);
  const go = (folder) => (location.href = '../' + folder + '/code.html');

  function replaceText(from, to) {
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (w.nextNode()) {
      if (w.currentNode.nodeValue.trim() === from)
        w.currentNode.nodeValue = w.currentNode.nodeValue.replace(from, to);
    }
  }

  // Alert shuru karke countdown page par jao
  async function startAlert(kind) {
    try {
      const a = kind
        ? await api('/api/demo/' + kind, 'POST')
        : await api('/api/sos/trigger', 'POST', { emergencyType: 'sos', triggerSource: 'manual_sos' });
      setAlertId(a.alertId);
      go('active_alert_15s_countdown');
    } catch (e) { alert('Backend se connect nahi hua: ' + e.message); }
  }

  // Toggles ko backend se sync karna (visual state ko pehle se bani script handle karti hai)
  function syncToggles(buttons, keys, getState, setState) {
    getState().then((st) => {
      buttons.forEach((b, i) => {
        const want = !!st[keys[i]];
        if ((b.getAttribute('aria-checked') === 'true') !== want) b.click();
      });
      buttons.forEach((b, i) =>
        b.addEventListener('click', () =>
          setTimeout(() => setState(keys[i], b.getAttribute('aria-checked') === 'true').catch(() => {}), 0)));
    }).catch(() => {});
  }

  // ---------- ASLI GPS + BATTERY (har page par) ----------
  if (navigator.geolocation) {
    let locNode = null;
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (w.nextNode()) if (w.currentNode.nodeValue.trim() === 'Sector F-7/2, Islamabad') locNode = w.currentNode;
    navigator.geolocation.watchPosition((p) => {
      const loc = { lat: p.coords.latitude, lng: p.coords.longitude,
                    accuracy_m: Math.round(p.coords.accuracy),
                    label: p.coords.latitude.toFixed(4) + ', ' + p.coords.longitude.toFixed(4) };
      api('/api/location', 'PUT', loc).catch(() => {});
      if (locNode) locNode.nodeValue = loc.label + ' (±' + loc.accuracy_m + ' m)';
    }, (err) => console.warn('GPS error:', err.message),
    { enableHighAccuracy: true, maximumAge: 5000 });
  }
  if (navigator.getBattery) navigator.getBattery().then((b) =>
    api('/api/location', 'PUT', { battery_pct: Math.round(b.level * 100) }).catch(() => {}));

  // ---------- HOME ----------
  if (page.includes('home_protection_dashboard')) {
    const sos = $('#sos-trigger-btn');
    if (sos) sos.addEventListener('click', (e) => { e.preventDefault(); startAlert(); });
    syncToggles($$('.sensor-toggle'), ['accident', 'earthquake', 'voice_shake', 'anti_snatch'],
      () => api('/api/dashboard').then((d) => d.sensors),
      (k, v) => api('/api/sensors/' + k + '?enabled=' + v, 'PUT'));
  }

  // ---------- COUNTDOWN ----------
  if (page.includes('active_alert_15s_countdown')) {
    const secs = $('#countdown-seconds'), ring = $('#countdown-ring'), badge = $('#event-badge-text');
    const cancelBtn = $('a[role="button"]');
    let id = getAlertId();
    const poll = async () => {
      try {
        if (!id) { const a = await api('/api/sos/trigger', 'POST', { emergencyType: 'accident', triggerSource: 'shake' }); id = a.alertId; setAlertId(id); }
        const a = await api('/api/alerts/' + id);
        if (badge) badge.textContent = a.title;
        if (a.status === 'countdown') {
          if (secs) secs.textContent = a.remainingSeconds + 's';
          if (ring) ring.style.strokeDashoffset = 502.65 * (1 - a.remainingSeconds / 15);
        } else if (a.status === 'active') {
          if (secs) secs.textContent = '0s';
          clearInterval(t); setTimeout(() => go('live_tracking_responder_map'), 1500);
        } else { clearInterval(t); go('home_protection_dashboard'); }
      } catch (e) { console.error(e); }
    };
    const t = setInterval(poll, 500); poll();
    if (cancelBtn) cancelBtn.addEventListener('click', async (e) => {
      e.preventDefault();
      try { await api('/api/alerts/' + id + '/cancel', 'POST'); } catch (err) {}
      go('home_protection_dashboard');
    });
  }

  // ---------- LIVE MAP ----------
  if (page.includes('live_tracking_responder_map')) {
    const id = getAlertId();
    const safeBtn = $('a[role="button"]');
    if (safeBtn) safeBtn.addEventListener('click', async (e) => {
      e.preventDefault();
      if (id) { try { await api('/api/alerts/' + id + '/safe', 'POST'); } catch (err) {} }
      go('home_protection_dashboard');
    });
    const mapSec = $('section[aria-label="Live Responder Vector Map"]');
    if (mapSec && id) {
      const f = document.createElement('iframe');
      f.src = '/track/' + id + '?embed=1';
      f.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;border:0;z-index:5';
      mapSec.appendChild(f);
      const share = document.createElement('button');
      share.textContent = 'Share live link';
      share.style.cssText = 'position:absolute;right:10px;bottom:10px;z-index:6;background:#2563eb;color:#fff;border:0;border-radius:8px;padding:8px 12px;font-size:13px';
      share.onclick = () => {
        const link = location.origin + '/track/' + id;
        (navigator.clipboard ? navigator.clipboard.writeText(link) : Promise.reject()).then(
          () => alert('Link copy ho gaya:\n' + link), () => prompt('Link copy karein:', link));
      };
      mapSec.appendChild(share);
    }
    if (id) api('/api/alerts/' + id + '/tracking').then((t) => {
      if (t.timeline[1]) replaceText('09:42:10', t.timeline[1].time);
      if (t.timeline[2]) replaceText('09:42:14', t.timeline[2].time);
      replaceText('84%', t.batteryPct + '%');
      replaceText('O+', t.bloodType);
    }).catch(() => {});
  }

  // ---------- CONTACTS + MEDICAL ID ----------
  if (page.includes('emergency_contacts_medical_id')) {
    const list = $('article').parentElement;
    const tpl = $('article').cloneNode(true);
    async function renderContacts() {
      const contacts = await api('/api/contacts');
      $$('article', list).forEach((a) => a.remove());
      contacts.forEach((c) => {
        const el = tpl.cloneNode(true);
        $('h3', el).textContent = c.name;
        $('.font-mono', el).textContent = c.phone;
        const spans = $$('.flex-col > span', el);
        spans[0].textContent = c.channel; spans[1].textContent = 'Priority ' + c.priority;
        $('.rounded-full', el).textContent = c.name.split(' ').map((w) => w[0]).slice(0, 2).join('').toUpperCase();
        el.style.cursor = 'pointer'; el.title = 'Delete karne ke liye click karein';
        el.addEventListener('click', async () => {
          if (confirm(c.name + ' ko delete karein?')) { await api('/api/contacts/' + c.id, 'DELETE'); renderContacts(); }
        });
        list.appendChild(el);
      });
    }
    renderContacts().catch(() => {});
    const addBtn = $$('button').find((b) => b.textContent.includes('Add Contact'));
    if (addBtn) addBtn.addEventListener('click', async () => {
      const name = prompt('Contact ka naam:'); if (!name) return;
      const phone = prompt('Phone (+92...):'); if (!phone) return;
      const n = $$('article', list).length + 1;
      await api('/api/contacts', 'POST', { name, phone, channel: 'SMS', priority: n });
      renderContacts();
    });
    // Medical ID: value par click karke edit
    api('/api/medical-id').then((m) => {
      const spans = $$('section[aria-label="Medical ID Summary"] span.font-headline, section[aria-label="Medical ID Summary"] span.font-title');
      const notes = $('section[aria-label="Medical ID Summary"] p');
      const fields = [[spans[0], 'blood_type', 'Blood Type'], [spans[1], 'allergies', 'Allergies'], [notes, 'notes', 'Emergency Notes']];
      fields.forEach(([el, key, label]) => {
        if (!el) return;
        el.textContent = m[key]; el.style.cursor = 'pointer'; el.title = 'Edit karne ke liye click karein';
        el.addEventListener('click', async () => {
          const v = prompt(label + ':', el.textContent.trim()); if (v === null) return;
          const r = await api('/api/medical-id', 'PUT', { [key]: v }); el.textContent = r[key];
        });
      });
    }).catch(() => {});
  }

  // ---------- SHIELD ----------
  if (page.includes('anti_snatch_power_off_shield')) {
    syncToggles($$('.shield-toggle'), ['snatch_jerk', 'bluetooth_alert', 'fake_poweroff', 'last_gasp'],
      () => api('/api/shield'),
      (k, v) => api('/api/shield/' + k + '?enabled=' + v, 'PUT'));
  }

  // ---------- SETTINGS + DEMO ----------
  if (page.includes('settings_earthquake_center')) {
    api('/api/settings').then((s) => {
      const b = $$('.sens-btn').find((x) => x.dataset.sens === s.sensitivity);
      if (b) b.click();
    }).catch(() => {});
    $$('.sens-btn').forEach((b) => b.addEventListener('click', () =>
      api('/api/settings?sensitivity=' + b.dataset.sens, 'PUT').catch(() => {})));
    $$('.theme-choice').forEach((b) => b.addEventListener('click', () =>
      api('/api/settings?theme=' + (b.dataset.themeChoice[0].toUpperCase() + b.dataset.themeChoice.slice(1)), 'PUT').catch(() => {})));
    const demos = { 'Simulate Accident Impact': 'accident', 'Simulate Earthquake': 'earthquake', 'Simulate Snatch Jerk': 'snatch' };
    $$('a[href*="active_alert"]').forEach((a) => {
      const key = Object.keys(demos).find((k) => a.parentElement.textContent.includes(k));
      if (key) a.addEventListener('click', (e) => { e.preventDefault(); startAlert(demos[key]); });
    });
  }
})();
