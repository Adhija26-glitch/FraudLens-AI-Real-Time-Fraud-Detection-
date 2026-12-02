'use strict';
/* FraudLens UI: dependency-free single-page app (hash router, SVG charts, canvas network graph). */
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = n => (n == null || isNaN(n)) ? '–' : Number(n).toLocaleString('en-IN');
const inr = n => n == null ? '–' : '₹' + fmt(Math.round(n));
const pct = (x, d = 1) => x == null ? '–' : (x * 100).toFixed(d) + '%';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const DEC = { ALLOW: 'Approved', STEP_UP: 'Step-up', BLOCK: 'Blocked' };
const DICON = { ALLOW: '✅', STEP_UP: '🛡️', BLOCK: '⛔' };
const SCN = { account_takeover: 'Account takeover', app_scam: 'Scam payment', mule_collection: 'Mule collection', mule_forward: 'Mule pass-through', velocity_burst: 'Velocity burst', impossible_travel: 'Impossible travel', collect_request_scam: 'Collect-request scam', card_testing: 'Card testing', unknown_dispute: 'Disputed', mule_ring: 'Mule ring', collect_request: 'Collect-request scam' };
window.S = {}; const S = window.S; Object.assign(S, { feed: [], feedDirty: false, cfg: null, timers: [], onlyFlagged: false, sys: null, ws: null, wsOk: false, kpi: null, openCases: 0 });

let toastN = 0;
function toast(msg, kind = '') { const d = document.createElement('div'); d.className = kind; d.textContent = msg; $('#toast').appendChild(d); setTimeout(() => d.remove(), 4200); }
async function api(path, opts = {}) {
  const o = { method: opts.method || 'GET', headers: { 'Content-Type': 'application/json' } };
  if (opts.body !== undefined) o.body = JSON.stringify(opts.body);
  let r;
  try { r = await fetch(path, o); } catch (e) { toast('Cannot reach the FraudLens server. Is it running?', 'err'); throw e; }
  if (!r.ok) {
    let m = r.statusText; try { const j = await r.json(); m = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail || j); } catch { }
    if (!opts.quiet) toast(m, 'err'); throw new Error(m);
  }
  return r.json();
}
const every = (fn, ms) => { S.timers.push(setInterval(fn, ms)); };
const clearTimers = () => { S.timers.forEach(clearInterval); S.timers = []; };

/* ------------------------------------------------------------------ SVG helpers */
function gauge(score, t1 = 8, t2 = 55) {
  const R = 78, cx = 100, cy = 98, pt = v => { const a = Math.PI * (1 - Math.min(Math.max(v, 0), 100) / 100); return [cx + R * Math.cos(a), cy - R * Math.sin(a)]; };
  const arc = (a, b, c) => { const [x1, y1] = pt(a), [x2, y2] = pt(b); return `<path d="M${x1.toFixed(1)} ${y1.toFixed(1)} A${R} ${R} 0 0 1 ${x2.toFixed(1)} ${y2.toFixed(1)}" stroke="${c}" stroke-width="13" fill="none" opacity=".9"/>`; };
  const [nx, ny] = pt(score), col = score >= t2 ? 'var(--bad)' : score >= t1 ? 'var(--warn)' : 'var(--ok)';
  return `<svg viewBox="0 0 200 128" style="width:100%;max-width:260px"><g>${arc(0, t1, '#34d399')}${arc(t1, t2, '#fbbf24')}${arc(t2, 100, '#f87171')}</g>
  <line x1="${cx}" y1="${cy}" x2="${(cx + (nx - cx) * .88).toFixed(1)}" y2="${(cy + (ny - cy) * .88).toFixed(1)}" stroke="${col}" stroke-width="3.5" stroke-linecap="round" style="transition:all .9s cubic-bezier(.2,.9,.2,1)"/>
  <circle cx="${cx}" cy="${cy}" r="7" fill="${col}"/><text x="${cx}" y="${cy + 24}" text-anchor="middle" style="font-size:26px;font-weight:800;fill:${col}">${Number(score).toFixed(score < 10 ? 1 : 0)}</text><text x="${cx}" y="${cy + 36}" text-anchor="middle">risk score / 100</text></svg>`;
}
function stackedBars(series, h = 130) {
  const n = series.length, W = 600, bw = W / n, mx = Math.max(6, ...series.map(s => s.allow + s.step + s.block));
  let out = `<svg viewBox="0 0 ${W} ${h + 16}" style="width:100%"><line x1="0" y1="${h}" x2="${W}" y2="${h}" stroke="#232f52"/>`;
  series.forEach((s, i) => {
    let y = h; const x = i * bw + 1;
    for (const [v, c] of [[s.allow, '#2dd4a0aa'], [s.step, '#fbbf24'], [s.block, '#f87171']]) { if (!v) continue; const hh = v / mx * (h - 6); y -= hh; out += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${(bw - 2).toFixed(1)}" height="${hh.toFixed(1)}" fill="${c}" rx="1.5"/>`; }
  });
  return out + `<text x="2" y="10">${mx}/s</text><text x="${W - 60}" y="${h + 12}">last 90 s</text></svg>`;
}
function donut(vals, cols, labels) {
  const tot = vals.reduce((a, b) => a + b, 0) || 1, R = 44, C = 2 * Math.PI * R; let off = 0, out = '<svg viewBox="0 0 120 120" style="width:130px;height:130px"><g transform="rotate(-90 60 60)">';
  vals.forEach((v, i) => { const l = v / tot * C; out += `<circle cx="60" cy="60" r="${R}" fill="none" stroke="${cols[i]}" stroke-width="14" stroke-dasharray="${l} ${C - l}" stroke-dashoffset="${-off}"/>`; off += l; });
  return out + `</g><text x="60" y="58" text-anchor="middle" style="font-size:15px;font-weight:700;fill:#e8edf9">${fmt(tot === 1 && !vals.some(Boolean) ? 0 : tot)}</text><text x="60" y="72" text-anchor="middle">decisions</text></svg>`;
}
function curve(xs, ys, o = {}) {
  const W = 300, H = 220, p = 28, X = x => p + x * (W - p - 8), Y = y => H - p - y * (H - p - 8);
  let d = xs.map((x, i) => (i ? 'L' : 'M') + X(x).toFixed(1) + ' ' + Y(ys[i]).toFixed(1)).join(' ');
  let g = ''; for (let i = 0; i <= 4; i++) { const v = i / 4; g += `<line x1="${p}" x2="${W - 8}" y1="${Y(v)}" y2="${Y(v)}" stroke="#1d2850"/><text x="2" y="${Y(v) + 3}">${(v * 100) | 0}</text><text x="${X(v) - 6}" y="${H - 12}">${(v * 100) | 0}</text>`; }
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%">${g}<path d="${d}L${X(xs[xs.length - 1])} ${Y(0)}L${X(xs[0])} ${Y(0)}Z" fill="${o.fill || 'rgba(94,234,212,.10)'}"/><path d="${d}" fill="none" stroke="${o.color || '#5eead4'}" stroke-width="2.2"/>
  ${o.mark ? `<circle cx="${X(o.mark[0])}" cy="${Y(o.mark[1])}" r="4.5" fill="#fbbf24"/>` : ''}<text x="${W / 2 - 20}" y="${H - 1}">${o.xl || ''}</text><text x="4" y="10">${o.yl || ''}</text></svg>`;
}
const reasonRows = (list, cls, mx) => list.map(r => `<div class="reason ${cls}"><div class="t">${esc(r.text)}</div><div class="bar"><i style="width:${Math.max(6, Math.min(100, Math.abs(r.impact) / mx * 100))}%"></i></div></div>`).join('');
const chip = d => `<span class="chip ${d}">${DEC[d] || d}</span>`;
const scnTag = s => s ? `<span class="chip gt" title="Simulation ground truth">🚩 ${esc(SCN[s] || s)}</span>` : '';

/* ------------------------------------------------------------------ drawer */
function openDrawer(html) { $('#drawer').innerHTML = html; $('#drawer').classList.add('open'); $('#scrim').classList.add('open'); $('#drawer').scrollTop = 0; }
function closeDrawer() { $('#drawer').classList.remove('open'); $('#scrim').classList.remove('open'); S.drawerCase = null; }
$('#scrim').addEventListener('click', closeDrawer);
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') closeDrawer();
  if (S.drawerCase && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
    const k = e.key.toLowerCase(); if (k === 'f') caseAct('confirm_fraud'); if (k === 'l') caseAct('false_positive'); if (k === 'e') caseAct('escalate');
  }
});

async function openTxn(id) {
  openDrawer('<div class="skeleton" style="height:30px;width:60%"></div><br><div class="skeleton" style="height:180px"></div>');
  try {
    const d = await api('/v1/decisions/' + encodeURIComponent(id)); const m = d.meta || {}, r = d.reasons || { risk: [], protective: [] };
    const mx = Math.max(.5, ...r.risk.map(x => Math.abs(x.impact)), ...r.protective.map(x => Math.abs(x.impact)));
    openDrawer(`<div class="row"><h2 style="margin:0">Transaction ${esc(id)}</h2><span class="sp"></span><button class="btn sm" onclick="closeDrawer()">✕</button></div>
    <div class="row" style="margin:10px 0">${chip(m.decision || 'ALLOW')} ${scnTag(m.scenario)} <span class="mut">${esc(m.sim_ts || '')}</span></div>
    <div class="grid g2"><div class="card" style="text-align:center">${gauge(m.score || 0, (S.cfg?.step_up || .08) * 100, (S.cfg?.block || .55) * 100)}</div>
    <div class="card"><div class="kv"><div>Sender</div><div class="mono">${esc(m.sender)}</div><div>Payee</div><div class="mono">${esc(m.payee)}</div><div>Amount</div><div><b>${inr(m.amount)}</b></div><div>Pattern</div><div>${esc(d.pattern || '–')}</div><div>Ground truth</div><div>${m.truth == null ? '<span class="dim">unknown</span>' : m.truth ? '🚩 fraud' : 'genuine'}</div></div></div></div>
    <div class="card" style="margin-top:14px"><h3>Why this score</h3>${r.risk.length ? reasonRows(r.risk, 'pos', mx) : '<div class="mut">No risk-raising signals.</div>'}${r.protective.length ? '<h3 style="margin-top:14px">Reassuring signals</h3>' + reasonRows(r.protective, 'neg', mx) : ''}</div>
    <div class="card" style="margin-top:14px"><h3>Recommended handling</h3><div>${esc(d.advice || '')}</div></div>
    <details class="card" style="margin-top:14px"><summary class="mut" style="cursor:pointer">All model inputs (${Object.keys(d.features || {}).length})</summary><div class="kv" style="margin-top:10px">${Object.entries(d.features || {}).map(([k, v]) => `<div>${esc(k)}</div><div class="mono">${v == null ? '–' : esc(v)}</div>`).join('')}</div></details>`);
  } catch (e) { openDrawer(`<div class="empty">Details are no longer cached for this transaction.<br><button class="btn" onclick="closeDrawer()" style="margin-top:12px">Close</button></div>`); }
}
window.openTxn = openTxn; window.closeDrawer = closeDrawer;

async function openCase(id) {
  S.drawerCase = id; openDrawer('<div class="skeleton" style="height:30px;width:60%"></div><br><div class="skeleton" style="height:200px"></div>');
  try {
    const c = await api('/v1/cases/' + encodeURIComponent(id)); S.caseData = c; const r = c.reasons || { risk: [], protective: [] };
    const mx = Math.max(.5, ...r.risk.map(x => Math.abs(x.impact)), ...r.protective.map(x => Math.abs(x.impact))); const closed = c.status !== 'OPEN';
    openDrawer(`<div class="row"><h2 style="margin:0">Case ${esc(id)}</h2><span class="sp"></span><button class="btn sm" onclick="closeDrawer()">✕</button></div>
    <div class="row" style="margin:10px 0"><span class="chip ${c.priority}">${c.priority}</span> ${chip(c.decision)} <span class="chip tag">${esc(c.pattern)}</span> ${scnTag(c.truth ? c.scenario : null)} <span class="chip tag">${esc(c.status.replace('_', ' '))}</span></div>
    <div class="grid g2"><div class="card" style="text-align:center">${gauge(c.score, (S.cfg?.step_up || .08) * 100, (S.cfg?.block || .55) * 100)}<div class="mut" style="margin-top:4px">${esc(c.sim_ts)}</div></div>
    <div class="card"><div class="kv"><div>Amount</div><div><b>${inr(c.amount)}</b></div><div>Sender</div><div class="mono">${esc(c.sender)}</div><div>Segment</div><div>${esc(c.sender_profile?.segment || '–')} · ${esc(c.sender_profile?.home_city || '')}</div><div>Usual payment</div><div>${inr(c.sender_profile?.avg_payment)}</div><div>Payee</div><div class="mono">${esc(c.payee_profile?.name || c.payee)}</div><div>Payee type</div><div>${esc(c.payee_profile?.kind || '–')} · ${c.payee_profile?.age_days ?? '–'} d old</div><div>Fraud reports</div><div>${c.payee_profile?.reports ?? 0}</div></div></div></div>
    <div class="card" style="margin-top:14px"><h3>Analyst summary <span class="r"><button class="btn sm ghost" id="llmBtn">✨ Rewrite with LLaMA 3</button></span></h3><div id="narr">${esc(c.narrative)}</div><div class="dim" style="margin-top:6px;font-size:11.5px" id="narrSrc">source: ${esc(c.narrative_source)}</div></div>
    <div class="card" style="margin-top:14px"><h3>Why it was flagged</h3>${reasonRows(r.risk, 'pos', mx) || ''}${r.protective.length ? '<h3 style="margin-top:14px">Reassuring signals</h3>' + reasonRows(r.protective, 'neg', mx) : ''}
    ${(c.rules || []).length ? '<h3 style="margin-top:14px">Policy rules fired</h3>' + c.rules.map(x => `<div class="row"><span class="chip ${x.min_action}">${x.min_action}</span> ${esc(x.name)}</div>`).join('') : ''}</div>
    <div class="card" style="margin-top:14px"><h3>Recommended action</h3>${esc(c.advice)}</div>
    <div class="card" style="margin-top:14px"><h3>Recent activity from this customer</h3><table><tr><th>Time</th><th>Payee</th><th class="right">Amount</th><th>Decision</th></tr>${(c.sender_recent || []).map(x => `<tr class="click" onclick="openTxn('${esc(x.txn_id)}')"><td class="mono">${esc((x.sim_ts || '').slice(5, 16))}</td><td class="mono">${esc(x.payee)}</td><td class="right">${inr(x.amount)}</td><td>${chip(x.decision)}</td></tr>`).join('') || '<tr><td colspan="4" class="mut">No other activity recorded.</td></tr>'}</table></div>
    <div class="card" style="margin-top:14px"><h3>Decision</h3>${closed ? `<div class="mut">Closed as <b>${esc(c.analyst_label)}</b> by ${esc(c.assigned || 'analyst')}. ${esc(c.notes || '')}</div>` : `<textarea id="notes" rows="2" placeholder="Notes (optional)"></textarea><div class="row" style="margin-top:10px"><button class="btn dng" onclick="caseAct('confirm_fraud')">🚩 Confirm fraud <span class="dim">F</span></button><button class="btn good" onclick="caseAct('false_positive')">✓ Legitimate <span class="dim">L</span></button><button class="btn" onclick="caseAct('escalate')">↑ Escalate <span class="dim">E</span></button></div><div class="dim" style="margin-top:8px;font-size:12px">Confirming fraud reports the payee instantly, so later payments to it are scored higher.</div>`}</div>
    <details class="card" style="margin-top:14px"><summary class="mut" style="cursor:pointer">All model inputs</summary><div class="kv" style="margin-top:10px">${Object.entries(c.features || {}).map(([k, v]) => `<div>${esc(k)}</div><div class="mono">${v == null ? '–' : esc(v)}</div>`).join('')}</div></details>`);
    $('#llmBtn')?.addEventListener('click', async () => { $('#llmBtn').disabled = true; $('#llmBtn').textContent = 'Thinking…'; try { const r2 = await api('/v1/cases/' + encodeURIComponent(id) + '/narrative', { method: 'POST' }); $('#narr').textContent = r2.narrative; $('#narrSrc').textContent = 'source: ' + r2.source + (r2.note ? ' · ' + r2.note : ''); } finally { $('#llmBtn').disabled = false; $('#llmBtn').textContent = '✨ Rewrite with LLaMA 3'; } });
  } catch (e) { closeDrawer(); }
}
window.openCase = openCase;
async function caseAct(action) {
  if (!S.drawerCase || S.caseData?.status !== 'OPEN') return;
  const id = S.drawerCase; try { await api(`/v1/cases/${encodeURIComponent(id)}/action`, { method: 'POST', body: { action, notes: $('#notes')?.value || '', analyst: 'you' } }); toast({ confirm_fraud: 'Marked as fraud. Payee reported.', false_positive: 'Marked legitimate.', escalate: 'Escalated.' }[action], 'ok'); await openCase(id); if (S.page === 'cases') loadCases(); refreshBadge(); } catch (e) { }
}
window.caseAct = caseAct;

/* ------------------------------------------------------------------ app state, theme, helpers */
Object.assign(S, { st: null, mode: null, spark: { tps: [], p95: [], rec: [], prev: [], fpr: [], open: [] }, alerts: [], unread: 0, auto: [], pulses: [], sound: false, raf: null, geo: {} });
const store = { get(k, d) { try { const v = localStorage.getItem('fl_' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } }, set(k, v) { try { localStorage.setItem('fl_' + k, JSON.stringify(v)); } catch (e) { } } };
function applyTheme(t) { document.documentElement.dataset.theme = t; store.set('theme', t); }
const CITY = { Mumbai: [19.076, 72.8777], Delhi: [28.6139, 77.209], Bengaluru: [12.9716, 77.5946], Hyderabad: [17.385, 78.4867], Chennai: [13.0827, 80.2707], Kolkata: [22.5726, 88.3639], Pune: [18.5204, 73.8567], Ahmedabad: [23.0225, 72.5714], Jaipur: [26.9124, 75.7873], Lucknow: [26.8467, 80.9462], Surat: [21.1702, 72.8311], Nagpur: [21.1458, 79.0882], Indore: [22.7196, 75.8577], Bhopal: [23.2599, 77.4126], Patna: [25.5941, 85.1376], Chandigarh: [30.7333, 76.7794], Kochi: [9.9312, 76.2673], Coimbatore: [11.0168, 76.9558], Visakhapatnam: [17.6868, 83.2185], Nashik: [19.9975, 73.7898] };
function spark(arr, color = 'var(--acc)', w = 120, h = 30) {
  if (!arr || arr.length < 2) return `<svg class="spark" viewBox="0 0 ${w} ${h}"></svg>`; const mx = Math.max(...arr), mn = Math.min(...arr), r = (mx - mn) || 1;
  const pts = arr.map((v, i) => `${(i / (arr.length - 1) * w).toFixed(1)},${(h - 3 - (v - mn) / r * (h - 6)).toFixed(1)}`).join(' ');
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linejoin="round"/><polyline points="0,${h} ${pts} ${w},${h}" fill="${color}" opacity=".12" stroke="none"/></svg>`;
}
function setNum(el, v, f = x => fmt(Math.round(x))) {
  if (!el) return; if (v == null || isNaN(v)) { el.textContent = '–'; el._v = null; return; }
  const from = el._v == null ? v : el._v, t0 = performance.now(); el._v = v; if (el._anim) cancelAnimationFrame(el._anim);
  const step = t => { const k = Math.min(1, (t - t0) / 450), e = 1 - Math.pow(1 - k, 3); el.textContent = f(from + (v - from) * e); if (k < 1) el._anim = requestAnimationFrame(step); }; step(t0);
}
function beep() { if (!S.sound) return; try { const A = window.AudioContext || window.webkitAudioContext; const ctx = S.audio || (S.audio = new A()); [0, .18].forEach(d => { const o = ctx.createOscillator(), g = ctx.createGain(); o.frequency.value = 880; o.connect(g); g.connect(ctx.destination); g.gain.setValueAtTime(.08, ctx.currentTime + d); g.gain.exponentialRampToValueAtTime(.0001, ctx.currentTime + d + .15); o.start(ctx.currentTime + d); o.stop(ctx.currentTime + d + .16); }); } catch (e) { } }

/* ------------------------------------------------------------------ router + shell */
const PAGES = {};
const NAV = [['Monitor', [['live', '📡', 'Command Center'], ['investigate', '🔎', 'Investigate']]], ['Simulate', [['pay', '💳', 'Customer Pay'], ['lab', '🎯', 'Attack Lab']]], ['Operate', [['cases', '🗂️', 'Case Workbench'], ['network', '🕸️', 'Network'], ['automation', '🤖', 'Automation']]],
  ['Intelligence', [['model', '📈', 'Model Lab'], ['scanner', '🛡️', 'Scam Scanner'], ['integrations', '🔌', 'Integrations']]], ['Learn', [['awareness', '🎓', 'Awareness Hub']]], ['System', [['settings', '⚙️', 'Settings & API']]]];
$('#nav').innerHTML = NAV.map(([g, items]) => `<div class="ngrp">${g}</div>` + items.map(([k, i, t]) => `<a href="#/${k}" data-k="${k}"><span class="ic">${i}</span><span class="t">${t}</span>${k === 'cases' ? '<span class="badge hide" id="badge">0</span>' : ''}</a>`).join('')).join('');
async function route() {
  const k = (location.hash.replace('#/', '') || 'live').split('?')[0]; const p = PAGES[k] || PAGES.live;
  clearTimers(); if (S.raf) cancelAnimationFrame(S.raf); S.raf = null; S.page = k; closeDrawer(); window.netStop && window.netStop();
  $$('#nav a').forEach(a => a.classList.toggle('on', a.dataset.k === k));
  $('#title').textContent = p.title; $('#subtitle').textContent = p.sub; $('#page').innerHTML = p.html(); document.title = p.title + ' · FraudLens'; $('#page').scrollTop = 0; window.scrollTo(0, 0);
  try { await p.mount(); } catch (e) { console.error(e); }
}
window.addEventListener('hashchange', route);
function refreshBadge() { const b = $('#badge'); if (b) { b.textContent = S.open > 999 ? '999+' : S.open; b.classList.toggle('hide', !S.open); } const o = $('#kOpen'); if (o) o.textContent = fmt(S.open); }
function renderMode() {
  const m = S.mode; if (!m) return; $$('#modeSeg button').forEach(b => b.classList.toggle('on', b.dataset.m === m.mode));
  const live = m.mode === 'live', rp = m.replay || {}; const tip = live ? `Live · ${m.rate} tx/s · clock ×${m.scale}` : m.mode === 'replay' ? `Benchmark replay · ${rp.speed} tx/s` : 'Paused';
  $('#pills').innerHTML = `<span class="pill"><span class="dot ${m.mode === 'off' ? 'warn' : 'live'}"></span>${tip}</span><span class="pill" title="Simulated clock">🕒 ${esc(((live ? m.sim_time : rp.sim_time) || '').slice(0, 16))}</span><span class="pill"><span class="dot ${S.wsOk ? 'live' : 'off'}"></span>${S.wsOk ? 'Synced' : 'Reconnecting…'}</span>` + (S.sys ? `<span class="pill">${S.sys.kafka.enabled ? '🟢 Kafka' : '⚪ Kafka off'}</span><span class="pill">${S.sys.llm.available ? '🟢 LLaMA 3' : '⚪ LLM off'}</span>` : '');
}
async function refreshSys() { try { S.sys = await api('/v1/system', { quiet: true }); renderMode(); } catch (e) { } }
async function setMode(mode, extra = {}) { try { await api('/v1/mode', { method: 'POST', body: Object.assign({ mode }, extra) }); S.feed = []; S.feedDirty = true; S.pulses = []; Object.keys(S.spark).forEach(k => S.spark[k] = []); } catch (e) { } }
$$('#modeSeg button').forEach(b => b.onclick = () => setMode(b.dataset.m));

/* ------------------------------------------------------------------ websocket: everything the UI shows is pushed, so every open tab stays in sync */
function pushAlert(a) { S.alerts.unshift(Object.assign({ t: Date.now() }, a)); if (S.alerts.length > 40) S.alerts.length = 40; S.unread++; $('#bellN').textContent = S.unread; $('#bellN').classList.remove('hide'); beep(); renderBell(); if (a.amount >= 50000) toast(`🚨 Blocked ${inr(a.amount)}: ${a.pattern}`, 'err'); }
function renderBell() {
  $('#bellPanel').innerHTML = `<div class="row" style="margin-bottom:8px"><b>Alerts</b><span class="sp"></span><button class="btn sm ghost" id="bellClear">Clear</button></div>` + (S.alerts.length ? S.alerts.slice(0, 14).map(a => `<div class="bitem" onclick="openCase('${esc(a.id)}')"><div class="row"><span class="chip BLOCK">BLOCK</span><b>${inr(a.amount)}</b><span class="sp"></span><span class="dim">${new Date(a.t).toLocaleTimeString()}</span></div><div class="mut" style="font-size:12px">${esc(a.pattern)} · ${esc(a.sender)} → ${esc(a.payee)}${a.delivered ? ' · sent to channel' : ''}</div></div>`).join('') : '<div class="empty" style="padding:18px">No alerts yet. Large blocks appear here instantly.</div>');
  const c = $('#bellClear'); if (c) c.onclick = () => { S.alerts = []; S.unread = 0; $('#bellN').classList.add('hide'); renderBell(); };
}
function applyStats(d) {
  S.st = d.k; S.mode = d.mode; S.open = d.open; S.geo = d.k.geo || {}; if (S.cfg) { S.cfg.step_up = d.t1; S.cfg.block = d.t2; }
  const k = d.k, sp = S.spark, push = (a, v) => { a.push(v == null ? 0 : v); if (a.length > 60) a.shift(); };
  push(sp.tps, k.tps); push(sp.p95, k.p95); push(sp.rec, k.recall); push(sp.prev, k.prevented); push(sp.fpr, k.false_positive_rate); push(sp.open, d.open);
  S.series = d.series; renderMode(); refreshBadge(); if (S.page === 'live' && PAGES.live.update) PAGES.live.update(d);
}
function connectWS() {
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`); S.ws = ws;
  ws.onopen = () => { S.wsOk = true; renderMode(); }; ws.onclose = () => { S.wsOk = false; renderMode(); setTimeout(connectWS, 1500); }; ws.onerror = () => ws.close();
  ws.onmessage = e => {
    let batch; try { batch = JSON.parse(e.data); } catch { return; }
    for (const m of batch) {
      if (m.k === 'txn') { S.feed.unshift(m.d); S.feedDirty = true; S.pulses.push({ c: m.d.c, d: m.d.d, a: m.d.a, t: performance.now() }); if (S.pulses.length > 90) S.pulses.shift(); }
      else if (m.k === 'stats') applyStats(m.d); else if (m.k === 'alert') pushAlert(m.d);
      else if (m.k === 'auto') { S.auto.unshift(m.d); if (S.auto.length > 100) S.auto.length = 100; if (S.page === 'automation' && PAGES.automation.renderLog) PAGES.automation.renderLog(); if (S.page === 'live' && PAGES.live.renderAuto) PAGES.live.renderAuto(); }
      else if (m.k === 'mode') { S.mode = m.d; renderMode(); }
    }
    if (S.feed.length > 120) S.feed.length = 120;
  };
}

/* ------------------------------------------------------------------ command palette, tour, bell */
const ACTIONS = [['⚡ Switch to live stream', () => setMode('live')], ['⏪ Switch to benchmark replay', () => setMode('replay')], ['⏸ Pause traffic', () => setMode('off')], ['🌗 Toggle light / dark theme', () => applyTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light')], ['🎬 Start the guided tour', () => startTour()], ['📘 Open API docs (Swagger)', () => window.open('/docs', '_blank')], ['⬇ Download decisions CSV', () => window.open('/v1/export/decisions.csv', '_blank')]];
async function openPalette() {
  const P = $('#palette'); P.classList.remove('hide'); P.innerHTML = `<div class="pbox"><input id="pq" placeholder="Jump to a page, run an action, or search a customer / payee / transaction…" autocomplete="off"><div id="pl"></div><div class="dim" style="padding:8px 14px;font-size:11.5px">↑ ↓ to move · Enter to open · Esc to close</div></div>`;
  let items = [], sel = 0; const input = $('#pq'); input.focus();
  const draw = () => { $('#pl').innerHTML = items.map((x, i) => `<div class="pit ${i === sel ? 'on' : ''}" data-i="${i}"><span>${esc(x.label)}</span><span class="dim">${esc(x.hint || '')}</span></div>`).join('') || '<div class="empty" style="padding:16px">No matches</div>'; $$('#pl .pit').forEach(e => { e.onmousemove = () => { sel = +e.dataset.i; $$('#pl .pit').forEach((n, j) => n.classList.toggle('on', j === sel)); }; e.onclick = go; }); };
  const go = () => { const x = items[sel]; closePalette(); if (x) x.run(); };
  let tm; const build = async () => {
    const q = input.value.trim().toLowerCase(); const pages = NAV.flatMap(([g, it]) => it.map(([k, i, t]) => ({ label: `${i}  ${t}`, hint: 'page', run: () => { location.hash = '#/' + k; } })));
    const acts = ACTIONS.map(([l, f]) => ({ label: l, hint: 'action', run: f })); let res = [...pages, ...acts].filter(x => !q || x.label.toLowerCase().includes(q));
    if (q.length >= 2) { try { const r = await api('/v1/search?q=' + encodeURIComponent(input.value.trim()), { quiet: true }); res = res.concat(r.users.map(u => ({ label: '👤  ' + u.id, hint: u.segment + ' · ' + u.home_city, run: () => { S.inv = { type: 'user', id: u.id }; location.hash = '#/investigate'; if (S.page === 'investigate') route(); } })), r.payees.map(p => ({ label: '🏷️  ' + p.name, hint: p.id, run: () => { S.inv = { type: 'payee', id: p.id }; location.hash = '#/investigate'; if (S.page === 'investigate') route(); } })), r.transactions.map(t => ({ label: '🧾  ' + t.id, hint: t.decision + ' · ' + inr(t.amount), run: () => openTxn(t.id) }))); } catch (e) { } }
    items = res.slice(0, 12); sel = 0; draw();
  };
  input.oninput = () => { clearTimeout(tm); tm = setTimeout(build, 140); }; input.onkeydown = e => { if (e.key === 'ArrowDown') { sel = Math.min(sel + 1, items.length - 1); draw(); e.preventDefault(); } else if (e.key === 'ArrowUp') { sel = Math.max(sel - 1, 0); draw(); e.preventDefault(); } else if (e.key === 'Enter') go(); else if (e.key === 'Escape') closePalette(); };
  $('#palette').onclick = e => { if (e.target.id === 'palette') closePalette(); }; await build();
}
function closePalette() { $('#palette').classList.add('hide'); $('#palette').innerHTML = ''; }
const TOUR = [['live', 'Command Center', 'Every payment is scored before money moves, in about a millisecond. The cards, stream, radar and charts are pushed over a WebSocket, so every open tab is identical.'], ['live', 'Live geo radar', 'Each pulse is a payment, coloured by decision. City dots grow with volume and turn red as the share of flagged payments rises.'],
  ['pay', 'Customer Pay', 'Pretend to be a customer. Load “Scam caller” or “Stolen phone”, press Pay, and read why the system approves, challenges or blocks.'], ['lab', 'Attack Lab', 'Launch account takeovers, mule rings and scams the model has never seen and watch the decisions arrive step by step.'],
  ['cases', 'Case Workbench', 'Analysts see flagged payments with plain-language reasons. Confirm fraud and the payee’s reputation rises instantly.'], ['network', 'Network', 'Collector accounts, forwarding legs and shared devices appear as rings, found automatically from the payment graph.'],
  ['automation', 'Automation Center', 'Six policies run without an analyst: auto-clear verified step-ups, SLA escalation, alerts, mule-hub reporting, drift guard and digests. Every action is logged here.'], ['integrations', 'Free-API integrations', 'IFSC bank directory, IP intelligence, phishing feed, FX rates and Telegram / webhook alerts. All optional; everything degrades gracefully offline.'], ['awareness', 'Awareness Hub', 'Learn the scams behind the numbers, take the spot-the-scam quiz, and see where to report fraud in India.']];
function startTour(i = 0) {
  const T = $('#tour'); if (i >= TOUR.length) { T.classList.add('hide'); $$('#nav a').forEach(a => a.classList.remove('hl')); return; }
  const [page, title, text] = TOUR[i]; if (location.hash !== '#/' + page) location.hash = '#/' + page; $$('#nav a').forEach(a => a.classList.toggle('hl', a.dataset.k === page));
  T.classList.remove('hide'); T.innerHTML = `<div class="dim" style="font-size:11.5px">Step ${i + 1} of ${TOUR.length}</div><h3 style="margin:4px 0 6px;font-size:16px;text-transform:none;letter-spacing:0;color:var(--tx)">${esc(title)}</h3><div class="mut" style="line-height:1.55">${esc(text)}</div><div class="row" style="margin-top:12px"><button class="btn sm ghost" id="tx">Skip</button><span class="sp"></span>${i ? '<button class="btn sm" id="tb">Back</button>' : ''}<button class="btn sm pri" id="tn">${i === TOUR.length - 1 ? 'Finish' : 'Next'}</button></div>`;
  $('#tx').onclick = () => startTour(99); $('#tn').onclick = () => startTour(i + 1); const b = $('#tb'); if (b) b.onclick = () => startTour(i - 1);
}
window.startTour = startTour;
$('#bell').onclick = e => { e.stopPropagation(); S.unread = 0; $('#bellN').classList.add('hide'); renderBell(); $('#bellPanel').classList.toggle('hide'); };
document.addEventListener('click', e => { if (!e.target.closest('#bellPanel') && !e.target.closest('#bell')) $('#bellPanel').classList.add('hide'); });
$('#theme').onclick = () => applyTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
$('#snd').onclick = () => { S.sound = !S.sound; store.set('sound', S.sound); $('#snd').textContent = S.sound ? '🔊' : '🔇'; if (S.sound) beep(); };
$('#kbtn').onclick = openPalette; $('#tourBtn').onclick = () => startTour(0);
document.addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); } else if (e.key === 'Escape') closePalette(); });

/* ------------------------------------------------------------------ PAGE: Command Center */
PAGES.live = {
  title: 'Command Center', sub: 'Every payment is scored before money moves. Pushed live over WebSocket, so all tabs stay in sync.',
  html: () => `<div class="hero card"><div><div class="mut" style="font-size:12px;letter-spacing:.8px;text-transform:uppercase">Protected so far</div><div class="row" style="align-items:baseline;gap:18px"><span class="big" id="hTot">0</span><span class="mut">payments scored</span><span class="big" style="color:var(--ok)" id="hSaved">₹0</span><span class="mut">fraud stopped</span></div></div><div class="sp"></div><div id="hMode" class="mut" style="text-align:right"></div></div>
  <div class="grid g6" id="kpis" style="margin-top:16px">${[['kTps', 'Throughput (tx/s)', 'acc', 'tps'], ['kLat', 'p95 decision latency', '', 'p95'], ['kRec', 'Fraud caught', 'ok', 'rec'], ['kPrev', 'Money protected', 'ok', 'prev'], ['kFpr', 'Genuine customers flagged', 'warn', 'fpr'], ['kOpen', 'Open cases', 'bad', 'open']].map(([id, l, c, sp]) => `<div class="card kpi ${c}"><div class="v" id="${id}">–</div><div class="l">${l}</div><div class="s" id="${id}s">&nbsp;</div><div id="${id}sp" data-sp="${sp}"></div></div>`).join('')}</div>
  <div class="card" style="margin-top:16px"><div class="row"><span class="mut">Traffic</span><div class="seg" id="seg2"><button data-m="live">● Live</button><button data-m="replay">⏪ Benchmark</button><button data-m="off">⏸ Pause</button></div><span class="mut" style="margin-left:10px" id="rateL">Rate</span><input type="range" id="rate" min="1" max="120" step="1" value="8" style="width:170px"><b id="rateV">8 tx/s</b><span class="mut" style="margin-left:10px">Attacks / min</span><input type="range" id="atk" min="0" max="30" step="1" value="2" style="width:120px"><b id="atkV">2</b><span class="sp"></span><label class="toggle" id="onlyF"><input type="checkbox" style="width:auto"> Only flagged</label></div></div>
  <div class="grid g21" style="margin-top:16px"><div class="card"><h3>Live decision stream <span class="r mut" id="feedN"></span></h3><div class="feed" id="feed"><div class="empty">Waiting for events…</div></div></div>
  <div class="grid" style="align-content:start"><div class="card"><h3>Live geo radar <span class="r mut">pulse = payment</span></h3><canvas id="radar" style="width:100%;height:300px;display:block"></canvas></div><div class="card"><h3>Decisions per second</h3><div id="chart"></div><div class="legend"><span><i style="background:#2dd4a0"></i>approved</span><span><i style="background:#fbbf24"></i>step-up</span><span><i style="background:#f87171"></i>blocked</span></div></div></div></div>
  <div class="grid g3" style="margin-top:16px"><div class="card"><h3>Decision mix</h3><div class="row"><div id="donut"></div><div id="mix" class="sp"></div></div></div><div class="card"><h3>Detection by fraud type <span class="r mut">simulation truth</span></h3><div id="byScn"><div class="mut">Appears as fraud events stream in.</div></div></div><div class="card"><h3>Automation activity <span class="r"><a href="#/automation">open</a></span></h3><div id="autoMini"><div class="mut">Policies run every few seconds.</div></div></div></div>
  <div class="card" style="margin-top:16px"><h3>When is risk highest? <span class="r mut">flagged share by weekday × hour (simulated clock)</span></h3><div id="heat"></div></div>`,
  renderFeed() {
    if (!S.feedDirty || S.page !== 'live') return; S.feedDirty = false; const rows = (S.onlyFlagged ? S.feed.filter(x => x.d !== 'ALLOW') : S.feed).slice(0, 45); if (!$('#feed')) return;
    $('#feed').innerHTML = rows.map(x => `<div class="fi ${x.d}" onclick="${x.case ? `openCase('${x.id}')` : `openTxn('${x.id}')`}"><span class="mono dim">${esc(x.t)}</span>${chip(x.d)}<div class="who"><div><b>${esc(x.u)}</b> → ${esc(x.p)} ${x.tr ? scnTag(x.sc || 'fraud') : ''}</div><div class="why">${x.c ? esc(x.c) + ' · ' : ''}${x.why ? esc(x.why) : x.src === 'lab' ? 'attack lab' : ''}</div></div><span class="right">${inr(x.a)}</span><span class="right mono" style="color:${x.d === 'BLOCK' ? 'var(--bad)' : x.d === 'STEP_UP' ? 'var(--warn)' : 'var(--ok)'}">${x.s}</span></div>`).join('') || '<div class="empty">No events yet.</div>';
  },
  renderAuto() { const e = $('#autoMini'); if (!e) return; e.innerHTML = S.auto.slice(0, 5).map(a => `<div style="margin:6px 0;font-size:12.5px"><span class="dim">${new Date(a.t * 1000).toLocaleTimeString()}</span> · ${esc(a.text)}</div>`).join('') || '<div class="mut">No automated actions yet.</div>'; },
  update(d) {
    const k = d.k, sp = S.spark, set = (id, v, s, f) => { const e = $('#' + id); if (!e) return; if (f) setNum(e, v, f); else e.textContent = v; const t = $('#' + id + 's'); if (t && s !== undefined) t.textContent = s; };
    set('kTps', k.tps, fmt(k.total) + ' payments scored', x => x.toFixed(1)); set('kLat', k.p95 + ' ms', `p50 ${k.p50} · p99 ${k.p99}`); set('kRec', k.recall == null ? '–' : pct(k.recall), `${fmt(k.fraud_caught)} of ${fmt(k.fraud_seen)} fraud attempts`);
    set('kPrev', inr(k.prevented), k.fraud_amount ? `of ${inr(k.fraud_amount)} attempted` : ''); set('kFpr', k.false_positive_rate == null ? '–' : pct(k.false_positive_rate, 2), `${fmt(k.genuine_blocked)} blocked · ${fmt(k.genuine_stepped)} challenged`); set('kOpen', fmt(d.open), 'awaiting an analyst');
    $$('[data-sp]').forEach(e => { const c = { tps: 'var(--acc)', p95: 'var(--info)', rec: 'var(--ok)', prev: 'var(--ok)', fpr: 'var(--warn)', open: 'var(--bad)' }[e.dataset.sp]; e.innerHTML = spark(sp[e.dataset.sp], c); });
    setNum($('#hTot'), k.total); setNum($('#hSaved'), k.prevented, inr); const m = d.mode; $('#hMode').innerHTML = m.mode === 'live' ? `<b style="color:var(--ok)">● LIVE</b> · simulated clock runs ×${m.scale} so customers behave at realistic frequency<br><span class="dim">${esc((m.sim_time || '').slice(0, 19))}</span>` : m.mode === 'replay' ? `<b>⏪ Benchmark</b> · 9 held-out days · ${m.replay.progress != null ? pct(m.replay.progress, 0) : ''} done` : '<b style="color:var(--warn)">⏸ Paused</b>';
    $$('#seg2 button').forEach(b => b.classList.toggle('on', b.dataset.m === m.mode)); if (!S.rateTouched) { const v = m.mode === 'replay' ? m.replay.speed : m.rate; $('#rate').value = v; $('#rateV').textContent = v + ' tx/s'; $('#rateL').textContent = m.mode === 'replay' ? 'Replay speed' : 'Rate'; $('#atk').value = m.attacks_per_min; $('#atkV').textContent = m.attacks_per_min; }
    if ($('#chart')) $('#chart').innerHTML = stackedBars(d.series); $('#donut').innerHTML = donut([k.allow, k.step_up, k.block], ['#2dd4a0', '#fbbf24', '#f87171']);
    const tot = Math.max(k.total, 1); $('#mix').innerHTML = [['Approved', k.allow, 'g'], ['Step-up', k.step_up, ''], ['Blocked', k.block, 'r']].map(([l, v, c]) => `<div style="margin:7px 0"><div class="row"><span>${l}</span><span class="sp"></span><b>${fmt(v)}</b><span class="mut">${pct(v / tot)}</span></div><div class="bar ${c}"><i style="width:${v / tot * 100}%"></i></div></div>`).join('');
    const bs = Object.entries(k.by_scenario || {}).sort((a, b) => b[1].n - a[1].n); if (bs.length) $('#byScn').innerHTML = bs.map(([n, v]) => `<div style="margin:8px 0"><div class="row"><span>${esc(SCN[n] || n)}</span><span class="sp"></span><span class="mut">${v.flagged}/${v.n}</span><b>${pct(v.flagged / v.n, 0)}</b></div><div class="bar g"><i style="width:${v.flagged / v.n * 100}%"></i></div></div>`).join('');
  },
  async mount() {
    S.rateTouched = false; PAGES.live.renderAuto(); S.feedDirty = true;
    const seg = e => setMode(e.target.dataset.m); $$('#seg2 button').forEach(b => b.onclick = seg);
    const sendRate = async () => { const v = +$('#rate').value; if (S.mode && S.mode.mode === 'replay') await api('/v1/replay/speed', { method: 'POST', body: { speed: v } }); else await setMode('live', { rate: v, attacks_per_min: +$('#atk').value }); S.rateTouched = false; };
    $('#rate').oninput = e => { S.rateTouched = true; $('#rateV').textContent = e.target.value + ' tx/s'; }; $('#rate').onchange = sendRate; $('#atk').oninput = e => { S.rateTouched = true; $('#atkV').textContent = e.target.value; }; $('#atk').onchange = sendRate;
    $('#onlyF input').onchange = e => { S.onlyFlagged = e.target.checked; $('#onlyF').classList.toggle('on', S.onlyFlagged); S.feedDirty = true; PAGES.live.renderFeed(); };
    if (S.st && S.mode) PAGES.live.update({ k: S.st, mode: S.mode, open: S.open, series: S.series || [] });
    every(PAGES.live.renderFeed, 300); every(PAGES.live.renderAuto, 2000);
    const heat = async () => { try { const h = await api('/v1/heatmap', { quiet: true }); const mx = Math.max(1, ...h.cells.map(c => c.total)); const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']; let o = '<svg viewBox="0 0 640 118" style="width:100%"><g>'; h.cells.forEach(c => { const sh = c.total ? c.flagged / c.total : 0, op = .08 + .92 * Math.min(1, c.total / mx); o += `<rect x="${34 + c.hour * 24}" y="${4 + c.dow * 15}" width="22" height="13" rx="3" fill="${sh > .12 ? '#f87171' : sh > .05 ? '#fbbf24' : '#34d399'}" opacity="${c.total ? op : .06}"><title>${days[c.dow]} ${c.hour}:00 · ${c.total} payments · ${c.flagged} flagged</title></rect>`; }); days.forEach((d, i) => o += `<text x="2" y="${14 + i * 15}">${d}</text>`); for (let hr = 0; hr < 24; hr += 3) o += `<text x="${36 + hr * 24}" y="116">${hr}h</text>`; $('#heat').innerHTML = o + '</g></svg>'; } catch (e) { } };
    heat(); every(heat, 10000);
    // geo radar
    const cv = $('#radar'); const draw = () => {
      S.raf = requestAnimationFrame(draw); const ctx = cv.getContext && cv.getContext('2d'); if (!ctx) return; const dpr = window.devicePixelRatio || 1, r = cv.getBoundingClientRect(); if (cv.width !== Math.round(r.width * dpr)) { cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr); }
      const W = r.width, H = r.height; ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H); const X = lon => 16 + (lon - 67) / 31 * (W - 32), Y = lat => 12 + (37.5 - lat) / 30 * (H - 24), now = performance.now();
      const cs = getComputedStyle(document.documentElement); ctx.strokeStyle = cs.getPropertyValue('--line'); ctx.lineWidth = 1; for (let lo = 68; lo <= 98; lo += 5) { ctx.beginPath(); ctx.moveTo(X(lo), 8); ctx.lineTo(X(lo), H - 8); ctx.stroke(); } for (let la = 10; la <= 36; la += 5) { ctx.beginPath(); ctx.moveTo(10, Y(la)); ctx.lineTo(W - 10, Y(la)); ctx.stroke(); }
      const ang = now / 2400 % (2 * Math.PI), cx = W / 2, cy = H / 2, rr = Math.max(W, H); const g = ctx.createConicGradient ? ctx.createConicGradient(ang, cx, cy) : null; if (g) { g.addColorStop(0, 'rgba(94,234,212,.16)'); g.addColorStop(.12, 'rgba(94,234,212,0)'); g.addColorStop(1, 'rgba(94,234,212,0)'); ctx.fillStyle = g; ctx.fillRect(0, 0, W, H); }
      const mxc = Math.max(1, ...Object.values(S.geo || {}).map(v => v[0]));
      for (const [c, [lat, lon]] of Object.entries(CITY)) { const v = (S.geo || {})[c] || [0, 0], sh = v[0] ? v[1] / v[0] : 0, rad = 3 + Math.sqrt(v[0] / mxc) * 11; ctx.beginPath(); ctx.arc(X(lon), Y(lat), rad, 0, 7); ctx.fillStyle = sh > .12 ? 'rgba(248,113,113,.55)' : sh > .05 ? 'rgba(251,191,36,.5)' : 'rgba(94,234,212,.38)'; ctx.fill(); if (rad > 7) { ctx.fillStyle = cs.getPropertyValue('--mut'); ctx.font = '10px system-ui'; ctx.fillText(c, X(lon) + rad + 3, Y(lat) + 3); } }
      S.pulses = S.pulses.filter(p => now - p.t < 1600); for (const p of S.pulses) { const q = CITY[p.c]; if (!q) continue; const k = (now - p.t) / 1600, col = p.d === 'BLOCK' ? '248,113,113' : p.d === 'STEP_UP' ? '251,191,36' : '52,211,153'; ctx.beginPath(); ctx.arc(X(q[1]), Y(q[0]), 4 + k * (p.d === 'ALLOW' ? 16 : 34), 0, 7); ctx.strokeStyle = `rgba(${col},${(1 - k) * (p.d === 'ALLOW' ? .5 : .95)})`; ctx.lineWidth = p.d === 'ALLOW' ? 1 : 2; ctx.stroke(); }
    }; if (cv) draw();
  }
};

/* ------------------------------------------------------------------ PAGE: Customer Pay */
function enrichCard(en) {
  if (!en || !Object.keys(en).length) return ''; const rows = [];
  if (en.ifsc) rows.push(`<div class="row"><span class="chip ${en.ifsc.found ? 'ALLOW' : en.ifsc.found === false || en.ifsc.valid_format === false ? 'BLOCK' : 'STEP_UP'}">IFSC</span><span>${en.ifsc.found ? esc(`${en.ifsc.bank} · ${en.ifsc.branch}, ${en.ifsc.city}`) : esc(en.ifsc.reason || en.ifsc.error || 'not verified')}</span><span class="dim">${esc(en.ifsc.source || '')}</span></div>`);
  (en.links || []).forEach(l => rows.push(`<div class="row"><span class="chip ${l.verdict === 'no red flags' ? 'ALLOW' : l.verdict === 'suspicious' ? 'STEP_UP' : 'BLOCK'}">LINK</span><span class="mono">${esc(l.host || l.url)}</span><span>${esc(l.verdict)}</span><span class="dim">${esc((l.reasons || []).slice(0, 2).join('; '))}</span></div>`));
  if (en.ip) rows.push(en.ip.ok ? `<div class="row"><span class="chip ${en.ip.proxy || en.ip.hosting ? 'STEP_UP' : 'ALLOW'}">IP</span><span>${esc(en.ip.city || '')}, ${esc(en.ip.country || '')} · ${esc(en.ip.isp || '')}${en.ip.proxy ? ' · proxy/VPN' : ''}${en.ip.hosting ? ' · data-centre' : ''}${en.ip.assumed_server_ip ? ' <span class="dim">(server public IP: you are on localhost)</span>' : ''}</span></div>` : `<div class="row"><span class="chip STEP_UP">IP</span><span class="mut">lookup unavailable: ${esc(en.ip.error || '')}</span></div>`);
  if (en.fx) rows.push(`<div class="row"><span class="chip tag">FX</span><span>${esc(en.fx.original_amount)} ${esc(en.fx.currency)} × ${esc(en.fx.rate)} = ${inr(en.fx.original_amount * en.fx.rate)}</span><span class="dim">${esc(en.fx.source || '')}</span></div>`);
  return rows.length ? `<div class="card" style="margin-top:16px"><h3>Live checks <span class="r mut">free APIs</span></h3><div style="display:grid;gap:8px">${rows.join('')}</div></div>` : '';
}
const PAY = { user: null, info: null, presets: [], payee: null, ctx: {}, result: null, pendingId: null };
const CTX = [['screen_share', '🖥️ Screen-sharing app on'], ['vpn', '🕵️ VPN'], ['sim_swap', '📶 SIM changed today'], ['pin_reset', '🔑 PIN reset today'], ['far_location', '🌍 Far from home'], ['night', '🌙 At 3 am'], ['collect_request', '📩 Collect request']];
PAGES.pay = {
  title: 'Customer Pay', sub: 'Try a payment as a customer. The pre-authorisation check runs before any money moves.',
  html: () => `<div class="grid g2" style="align-items:start"><div><div class="phone">
    <div class="row"><b style="font-size:17px">FraudLens Pay</b><span class="sp"></span><span class="chip tag" id="uSeg">–</span></div>
    <div class="card" style="margin:12px 0;padding:12px"><div class="row"><div><div class="mut" style="font-size:11.5px">Paying as</div><b id="uId" class="mono">–</b></div><span class="sp"></span><div class="right"><div class="mut" style="font-size:11.5px">Available balance</div><b id="uBal">–</b></div></div>
    <div class="row" style="margin-top:8px"><span class="mut" style="font-size:12px" id="uInfo"></span><span class="sp"></span><button class="btn sm ghost" id="shuffle">🔀 New customer</button></div></div>
    <label class="f" style="margin-top:0">Pay to</label><div class="pp" id="presets"></div><input id="payeeCustom" placeholder="…or type a payee ID, e.g. PX000123">
    <div class="row" style="margin-top:6px"><div style="flex:1"><label class="f">Amount (₹)</label><input id="amt" type="number" min="1" value="500"></div><div style="flex:1"><label class="f">Channel</label><select id="chn"><option>UPI</option><option>CARD</option><option>NET_BANKING</option><option>WALLET</option></select></div></div>
    <label class="f">Note</label><input id="rmk" placeholder="Optional message to the payee" maxlength="80">
    <div class="row" style="margin-top:6px"><div style="flex:1"><label class="f">Payee IFSC (optional)</label><input id="ifsc" placeholder="e.g. HDFC0000001" maxlength="11" style="text-transform:uppercase"></div><div style="width:118px"><label class="f">Currency</label><select id="cur"><option>INR</option><option>USD</option><option>EUR</option><option>GBP</option><option>AED</option><option>SGD</option></select></div></div>
    <label class="f">What the bank can see about this session</label><div class="row" style="gap:7px"><select id="dev" style="width:auto"><option value="usual">📱 Usual phone</option><option value="new">📱 Brand-new phone</option><option value="emulator">🧪 Emulator / rooted</option></select><select id="pins" style="width:auto"><option value="0">0 wrong PINs</option><option value="1">1 wrong PIN</option><option value="3">3 wrong PINs</option><option value="5">5 wrong PINs</option></select></div>
    <div class="row" style="gap:7px;margin-top:8px" id="ctx">${CTX.map(([k, l]) => `<div class="toggle" data-k="${k}">${l}</div>`).join('')}<div class="toggle" id="realip" title="Looks up your real IP with ip-api.com (free) and feeds proxy / location signals into the score">🌐 My real IP intelligence</div></div>
    <button class="btn pri" id="payBtn" style="width:100%;margin-top:16px;padding:13px;font-size:15px">Pay</button></div>
    <div class="card" style="margin-top:16px"><h3>Quick scenarios</h3><div class="row"><button class="btn sm" data-p="coffee">☕ Everyday payment</button><button class="btn sm" data-p="scam">📞 Scam caller</button><button class="btn sm" data-p="stolen">📱 Stolen phone</button><button class="btn sm" data-p="prize">🎁 Prize collect request</button></div></div></div>
    <div id="result"><div class="card"><h3>How it works</h3><div class="mut" style="line-height:1.7">1. You press <b>Pay</b>. The request goes to <span class="mono">/v1/pay</span> → <span class="mono">/v1/score</span>.<br>2. The engine reads this customer's recent history (velocity, payee fan-in, usual amount, device, location).<br>3. The gradient-boosted model returns a risk score in a few milliseconds and policy rules add safety nets.<br>4. You get one of three outcomes: <span class="chip ALLOW">Approved</span> <span class="chip STEP_UP">Step-up</span> <span class="chip BLOCK">Blocked</span>, with plain-language reasons.<br><br>Pick a quick scenario on the left, or build your own situation.</div></div></div></div>`,
  async mount() {
    PAY.ctx = {}; PAY.result = null;
    const pickUser = async id => {
      PAY.user = id; const u = await api('/v1/users/' + id); PAY.info = u; $('#uId').textContent = id; $('#uSeg').textContent = u.segment; $('#uBal').textContent = inr(u.balance);
      $('#uInfo').textContent = `${u.home_city} · usually pays ${inr(u.avg_payment)}`; PAY.presets = await api('/v1/payee-presets?user=' + id); PAY.payee = PAY.presets[0] || null; renderPresets();
    };
    const renderPresets = () => { $('#presets').innerHTML = PAY.presets.map((p, i) => `<div class="pc ${PAY.payee && PAY.payee.id === p.id ? 'on' : ''}" data-i="${i}"><b>${esc((p.name || p.id).slice(0, 22))}</b><small>${esc(p.label)}</small><br><small>${p.age_days != null ? p.age_days + ' days old' : ''}</small></div>`).join(''); $$('#presets .pc').forEach(e => e.onclick = () => { PAY.payee = PAY.presets[+e.dataset.i]; $('#payeeCustom').value = ''; renderPresets(); }); };
    const shuffle = async () => { const us = await api('/v1/users?random_pick=true&limit=1'); await pickUser(us[0].id); };
    $('#shuffle').onclick = shuffle;
    PAY.realip = false; $('#realip').onclick = () => { PAY.realip = !PAY.realip; $('#realip').classList.toggle('on', PAY.realip); };
    $$('#ctx .toggle[data-k]').forEach(t => t.onclick = () => { const k = t.dataset.k; PAY.ctx[k] = !PAY.ctx[k]; t.classList.toggle('on', !!PAY.ctx[k]); });
    const setCtx = (o) => { PAY.ctx = {}; $$('#ctx .toggle[data-k]').forEach(t => { const on = !!o[t.dataset.k]; if (on) PAY.ctx[t.dataset.k] = true; t.classList.toggle('on', on); }); $('#dev').value = o.device || 'usual'; $('#pins').value = String(o.pins || 0); };
    const presetOf = lbl => PAY.presets.find(p => p.label.startsWith(lbl)) || PAY.presets[0];
    $$('[data-p]').forEach(b => b.onclick = () => {
      const avg = PAY.info.avg_payment, p = b.dataset.p;
      if (p === 'coffee') { PAY.payee = presetOf('Saved') || presetOf('Verified'); $('#amt').value = Math.max(50, Math.round(avg * 0.6 / 10) * 10); $('#rmk').value = ''; setCtx({}); }
      if (p === 'scam') { PAY.payee = presetOf('New person'); $('#amt').value = Math.round(avg * 9 / 100) * 100; $('#rmk').value = 'safe account transfer'; setCtx({ screen_share: true }); }
      if (p === 'stolen') { PAY.payee = presetOf('Young'); $('#amt').value = Math.round(Math.min(PAY.info.balance * 0.6, 80000) / 100) * 100; $('#rmk').value = ''; setCtx({ device: 'new', sim_swap: true, night: true, far_location: true, pins: 3 }); }
      if (p === 'prize') { PAY.payee = presetOf('New person'); $('#amt').value = Math.max(500, Math.round(avg * 2.5 / 100) * 100); $('#rmk').value = 'refund'; setCtx({ collect_request: true }); }
      $('#payeeCustom').value = ''; renderPresets(); toast('Scenario loaded. Press Pay.', 'ok');
    });
    $('#payBtn').onclick = async () => {
      const custom = $('#payeeCustom').value.trim(); const pe = custom ? { id: custom, saved: false } : PAY.payee; if (!pe) return toast('Choose a payee', 'err');
      const amount = +$('#amt').value; if (!(amount > 0)) return toast('Enter an amount', 'err');
      $('#payBtn').disabled = true; $('#payBtn').textContent = 'Checking…';
      try {
        const ctx = Object.assign({}, PAY.ctx, { device: $('#dev').value, failed_pins: +$('#pins').value });
        const out = await api('/v1/pay', { method: 'POST', body: { user_id: PAY.user, payee_id: pe.id, amount, remark: $('#rmk').value, channel: $('#chn').value, payee_saved: !!pe.saved, payee_name: pe.name, ifsc: $('#ifsc').value.trim() || null, currency: $('#cur').value, use_real_ip: !!PAY.realip, context: ctx } });
        PAY.result = out; renderResult(out); const u = await api('/v1/users/' + PAY.user, { quiet: true }); $('#uBal').textContent = inr(u.balance);
      } catch (e) { } finally { $('#payBtn').disabled = false; $('#payBtn').textContent = 'Pay'; }
    };
    const renderResult = out => {
      const r = Object.assign({}, out.reasons || { risk: [] }); if (out.decision === 'ALLOW') r.risk = (r.risk || []).filter(x => x.impact >= .5); const mx = Math.max(.5, ...(r.risk || []).map(x => Math.abs(x.impact)));
      $('#result').innerHTML = `<div class="card"><div class="banner ${out.decision}"><span class="big">${DICON[out.decision]}</span><div><div style="font-size:17px">${esc(out.customer_message)}</div><div class="mut" style="font-weight:400;font-size:12.5px">${inr(out.amount)} to ${esc(out.payee.name)} · decided in ${out.latency_ms} ms</div></div></div>
      <div class="grid g2" style="margin-top:14px"><div style="text-align:center">${gauge(out.risk_score, out.thresholds.step_up * 100, out.thresholds.block * 100)}<div class="mut" style="font-size:12px">step-up at ${(out.thresholds.step_up * 100).toFixed(0)} · block at ${(out.thresholds.block * 100).toFixed(0)}</div></div>
      <div><h3 style="margin:0 0 8px;font-size:12.5px;color:var(--mut);text-transform:uppercase;letter-spacing:.9px">What we noticed</h3>${(r.risk || []).length ? reasonRows(r.risk.slice(0, 5), 'pos', mx) : '<div class="mut">Nothing unusual about this payment. It matches this customer\'s normal behaviour.</div>'}${(out.rules_fired || []).map(x => `<div class="row" style="margin-top:6px"><span class="chip ${x.min_action}">rule</span><span style="font-size:12.5px">${esc(x.name)}</span></div>`).join('')}</div></div>
      ${out.pattern ? `<div class="mut" style="margin-top:10px">Likely pattern: <b style="color:var(--tx)">${esc(out.pattern)}</b></div>` : ''}</div>
      ${enrichCard(out.enrichment)}
      ${out.decision === 'STEP_UP' ? `<div class="card" id="chal" style="margin-top:16px"><h3>🛡️ Verify it's you</h3><p style="margin-top:0">We sent a 6-digit code to your registered number. <b>Are you being guided by someone on a call to make this payment?</b> If so, cancel now.</p><input id="otp" maxlength="6" placeholder="Enter any 6 digits" style="max-width:220px"><div class="row" style="margin-top:12px"><button class="btn good" id="vOk">Confirm payment</button><button class="btn dng" id="vNo">Cancel, this feels like a scam</button></div></div>` : ''}
      ${out.decision === 'BLOCK' ? `<div class="card" style="margin-top:16px"><h3>What happens next</h3><div class="mut">The payment did not leave the account. A case was opened for the fraud team (${esc(out.case_id)}). In the <a href="#/cases">Case Workbench</a> you can review it, confirm fraud or mark it legitimate.</div></div>` : ''}
      ${out.decision === 'ALLOW' ? `<div class="card" style="margin-top:16px"><div class="mut">Payment executed${out.status !== 'SUCCESS' ? ` (status: ${esc(out.status)})` : ''}. Your balance has been updated and this payment now counts toward your spending pattern.</div></div>` : ''}`;
      const fin = async v => { const o2 = await api('/v1/stepup/verify', { method: 'POST', body: { txn_id: out.txn_id, verified: v, reason: v ? 'otp' : 'customer_cancelled' } }); $('#chal').innerHTML = `<h3>${v ? '✅ Verified' : '🛑 Cancelled'}</h3><div>${v ? 'Payment executed after verification.' : 'Payment cancelled. Thank you for being careful.'} <span class="mut">(${esc(o2.status)})</span></div>`; const u = await api('/v1/users/' + PAY.user, { quiet: true }); $('#uBal').textContent = inr(u.balance); };
      $('#vOk')?.addEventListener('click', () => { if (($('#otp').value || '').replace(/\D/g, '').length < 4) return toast('Enter the code we sent you', 'err'); fin(true); }); $('#vNo')?.addEventListener('click', () => fin(false));
    };
    if (S.payUser) { const u = S.payUser; S.payUser = null; await pickUser(u); } else await shuffle();
  }
};

/* ------------------------------------------------------------------ PAGE: Attack Lab */
PAGES.lab = {
  title: 'Attack Lab', sub: 'Launch fresh fraud episodes the model has never seen and watch them get caught (or missed) live',
  html: () => `<div class="grid g4" id="scn"></div><div class="row" style="margin:16px 0"><button class="btn pri" id="runAll">▶ Run every scenario once</button><span class="mut">Events flow through the same pipeline as real payments: they appear in the Command Center and open cases.</span></div><div id="labOut"></div>`,
  async mount() {
    const sc = await api('/v1/lab/scenarios');
    $('#scn').innerHTML = Object.entries(sc).map(([k, v]) => `<div class="card scn"><div class="ico">${v.icon}</div><b>${esc(v.name)}</b><p>${esc(v.desc)}</p><div class="row"><select data-r="${k}" style="width:76px"><option>1</option><option>3</option><option>5</option></select><button class="btn sm" data-k="${k}">Launch</button></div></div>`).join('');
    const showRun = res => {
      const s = res.summary; $('#labOut').innerHTML = `<div class="card"><h3>${esc(res.meta.icon)} ${esc(res.meta.name)} <span class="r">${res.steps.length} events</span></h3><div class="grid g4" style="margin-bottom:14px">
      <div class="kpi"><div class="v ${s.detection_rate >= .8 ? 'ok' : 'warn'}" style="color:${s.detection_rate >= .8 ? 'var(--ok)' : 'var(--warn)'}">${s.detected}/${s.fraud_steps}</div><div class="l">fraud steps flagged</div></div><div class="kpi"><div class="v">${s.first_flag_at_step ?? '–'}</div><div class="l">first flagged at step</div></div><div class="kpi"><div class="v">${inr(s.amount_at_risk)}</div><div class="l">money at risk</div></div><div class="kpi"><div class="v" style="color:var(--ok)">${inr(s.amount_stopped)}</div><div class="l">money stopped</div></div></div>
      <div class="tl">${res.steps.map(x => `<div class="st ${x.decision}" style="cursor:pointer" onclick="${x.case ? `openCase('${x.txn_id}')` : `openTxn('${x.txn_id}')`}"><div class="row"><b>${x.step}. ${esc(x.label)}</b>${chip(x.decision)}<span class="mono" style="color:${x.decision === 'BLOCK' ? 'var(--bad)' : x.decision === 'STEP_UP' ? 'var(--warn)' : 'var(--ok)'}">${x.score}</span><span class="sp"></span><span>${inr(x.amount)}</span><span class="dim">${esc(x.when)}</span>${x.truth ? '' : '<span class="chip tag">genuine</span>'}</div>${x.why ? `<div class="why dim" style="font-size:12px">${esc(x.why)}</div>` : ''}</div>`).join('')}</div></div>`;
    };
    const run = async (k, rep) => { const b = $(`[data-k="${k}"]`); if (b) { b.disabled = true; b.textContent = 'Running…'; } try { const r = await api('/v1/lab/attack', { method: 'POST', body: { scenario: k, repeat: rep } }); showRun(r); refreshBadge(); return r; } finally { if (b) { b.disabled = false; b.textContent = 'Launch'; } } };
    $$('[data-k]').forEach(b => b.onclick = () => run(b.dataset.k, +$(`[data-r="${b.dataset.k}"]`).value));
    $('#runAll').onclick = async () => {
      $('#runAll').disabled = true; const rows = []; let tf = 0, td = 0;
      for (const k of Object.keys(sc)) { $('#runAll').textContent = `Running ${sc[k].name}…`; const r = await api('/v1/lab/attack', { method: 'POST', body: { scenario: k, repeat: 3 } }); rows.push(r); tf += r.summary.fraud_steps; td += r.summary.detected; }
      $('#runAll').disabled = false; $('#runAll').textContent = '▶ Run every scenario once'; refreshBadge();
      $('#labOut').innerHTML = `<div class="card"><h3>Full sweep · 3 episodes per scenario</h3><div class="kpi acc" style="margin-bottom:12px"><div class="v">${pct(td / tf, 1)}</div><div class="l">of ${tf} fraud steps flagged (step-up or block) · fresh episodes, never seen in training</div></div><table><tr><th>Scenario</th><th class="right">Fraud steps</th><th class="right">Flagged</th><th class="right">Blocked</th><th>Detection</th><th class="right">₹ stopped / at risk</th></tr>${rows.map(r => `<tr><td>${r.meta.icon} ${esc(r.meta.name)}</td><td class="right">${r.summary.fraud_steps}</td><td class="right">${r.summary.detected}</td><td class="right">${r.summary.blocked}</td><td style="width:200px"><div class="bar g"><i style="width:${r.summary.detection_rate * 100}%"></i></div></td><td class="right">${inr(r.summary.amount_stopped)} / ${inr(r.summary.amount_at_risk)}</td></tr>`).join('')}</table></div>`;
    };
  }
};

/* ------------------------------------------------------------------ PAGE: Case Workbench */
S.cf = { status: 'OPEN', decision: '', q: '', sort: 'recent', offset: 0, items: [], total: 0 };
async function loadCases(more = false) {
  const f = S.cf; if (!more) f.offset = 0; const q = new URLSearchParams({ status: f.status, decision: f.decision, q: f.q, sort: f.sort, limit: 50, offset: f.offset });
  const d = await api('/v1/cases?' + q, { quiet: true }); f.items = more ? f.items.concat(d.items) : d.items; f.total = d.total; renderCases();
}
function renderCases() {
  const f = S.cf, t = $('#ctable'); if (!t) return;
  t.innerHTML = `<tr><th>Priority</th><th>Case</th><th>Pattern</th><th>Customer → Payee</th><th class="right">Amount</th><th class="right">Score</th><th>Decision</th><th>Status</th></tr>` + (f.items.map(c => `<tr class="click" onclick="openCase('${esc(c.txn_id)}')"><td><span class="chip ${c.priority}">${c.priority}</span></td><td class="mono">${esc(c.txn_id)}</td><td>${esc(c.pattern)} ${c.truth ? '<span class="chip gt" title="Simulation ground truth: fraud">🚩</span>' : ''}</td><td class="mono">${esc(c.sender)} → ${esc(c.payee)}</td><td class="right">${inr(c.amount)}</td><td class="right mono">${c.score}</td><td>${chip(c.decision)}</td><td class="mut">${esc(c.status.replace('_', ' '))}</td></tr>`).join('') || `<tr><td colspan="8" class="empty">No cases here. Start the replay or launch an attack.</td></tr>`);
  $('#cmore').classList.toggle('hide', f.items.length >= f.total); $('#ccount').textContent = `${fmt(f.items.length)} of ${fmt(f.total)}`;
}
PAGES.cases = {
  title: 'Case Workbench', sub: 'Review flagged payments, see why, and teach the system with one click',
  html: () => `<div class="grid g4" id="csum"></div><div class="card" style="margin-top:16px"><div class="row"><div class="tabs" id="ctabs">${['OPEN', 'ESCALATED', 'CLOSED', 'ALL'].map(s => `<div class="tab ${S.cf.status === s ? 'on' : ''}" data-s="${s}">${s[0] + s.slice(1).toLowerCase()}</div>`).join('')}</div><select id="cdec" style="width:140px"><option value="">All decisions</option><option value="BLOCK">Blocked</option><option value="STEP_UP">Step-up</option></select><select id="csort" style="width:150px"><option value="recent">Most recent</option><option value="score">Highest risk</option><option value="amount">Largest amount</option></select><input id="cq" placeholder="Search id, customer, payee, pattern" style="max-width:300px"><span class="sp"></span><span class="mut" id="ccount"></span></div>
  <div style="overflow:auto;margin-top:12px"><table id="ctable"></table></div><div class="row" style="justify-content:center;margin-top:12px"><button class="btn hide" id="cmore">Load more</button></div></div>
  <div class="dim" style="margin-top:10px;font-size:12px">Shortcuts in a case: <b>F</b> confirm fraud · <b>L</b> legitimate · <b>E</b> escalate · <b>Esc</b> close</div>`,
  async mount() {
    $('#cdec').value = S.cf.decision; $('#csort').value = S.cf.sort; $('#cq').value = S.cf.q;
    $$('#ctabs .tab').forEach(t => t.onclick = () => { S.cf.status = t.dataset.s; $$('#ctabs .tab').forEach(x => x.classList.toggle('on', x === t)); loadCases(); });
    $('#cdec').onchange = e => { S.cf.decision = e.target.value; loadCases(); }; $('#csort').onchange = e => { S.cf.sort = e.target.value; loadCases(); };
    let tm; $('#cq').oninput = e => { clearTimeout(tm); tm = setTimeout(() => { S.cf.q = e.target.value; loadCases(); }, 300); };
    $('#cmore').onclick = () => { S.cf.offset += 50; loadCases(true); };
    const sum = async () => { const s = await api('/v1/cases/summary', { quiet: true }); const o = n => (s.by_status.find(x => x.status === n) || { n: 0, amount: 0 }); const pr = n => (s.open_by_priority.find(x => x.priority === n) || { n: 0 }).n; const closed = ['CLOSED_FRAUD', 'CLOSED_LEGIT'].reduce((a, k) => a + o(k).n, 0);
      $('#csum').innerHTML = [['Open · critical', pr('CRITICAL'), 'bad'], ['Open · high', pr('HIGH'), 'warn'], ['Open · medium', pr('MEDIUM'), ''], ['Closed by analysts', closed, 'ok']].map(([l, v, c]) => `<div class="card kpi ${c}"><div class="v">${fmt(v)}</div><div class="l">${l}</div><div class="s">${l.startsWith('Closed') ? `${fmt(s.feedback?.fraud || 0)} confirmed fraud` : '&nbsp;'}</div></div>`).join(''); };
    await Promise.all([loadCases(), sum()]); every(() => { if (!S.drawerCase) { loadCases(); sum(); } }, 5000);
  }
};

/* ------------------------------------------------------------------ PAGE: Network */
const NET = { nodes: [], edges: [], raf: null, hover: null, sel: null, drag: null, alpha: 1, focus: null, W: 800, H: 600, idx: new Map() };
const NCOL = { account: '#60a5fa', payee: '#a78bfa', merchant: '#5eead4', device: '#fb923c' };
window.netStop = () => { if (NET.raf) cancelAnimationFrame(NET.raf); NET.raf = null; };
function netLoad(g) {
  const old = new Map(NET.nodes.map(n => [n.id, n])); const { W, H } = NET;
  NET.nodes = g.nodes.map(n => { const o = old.get(n.id); return Object.assign({ x: o ? o.x : W / 2 + (Math.random() - .5) * W * .6, y: o ? o.y : H / 2 + (Math.random() - .5) * H * .6, vx: 0, vy: 0 }, n); });
  NET.idx = new Map(NET.nodes.map((n, i) => [n.id, i])); NET.edges = g.edges.filter(e => NET.idx.has(e.s) && NET.idx.has(e.t)).map(e => Object.assign({ a: NET.idx.get(e.s), b: NET.idx.get(e.t) }, e)); NET.alpha = Math.max(NET.alpha, .5);
}
function netStep() {
  const N = NET.nodes, a = NET.alpha; if (!N.length) return;
  for (let i = 0; i < N.length; i++) for (let j = i + 1; j < N.length; j++) { let dx = N[i].x - N[j].x, dy = N[i].y - N[j].y, d2 = dx * dx + dy * dy + 30; const f = Math.min(2200 / d2, 6); const d = Math.sqrt(d2); dx /= d; dy /= d; N[i].vx += dx * f; N[i].vy += dy * f; N[j].vx -= dx * f; N[j].vy -= dy * f; }
  for (const e of NET.edges) { const A = N[e.a], B = N[e.b]; let dx = B.x - A.x, dy = B.y - A.y; const d = Math.sqrt(dx * dx + dy * dy) + .01, k = (d - (e.kind === 'device' ? 55 : 85)) * .018; dx /= d; dy /= d; A.vx += dx * k; A.vy += dy * k; B.vx -= dx * k; B.vy -= dy * k; }
  for (const n of N) { n.vx += (NET.W / 2 - n.x) * .004; n.vy += (NET.H / 2 - n.y) * .004; if (NET.drag !== n) { n.x += n.vx * a; n.y += n.vy * a; } n.vx *= .82; n.vy *= .82; n.x = Math.min(NET.W - 14, Math.max(14, n.x)); n.y = Math.min(NET.H - 14, Math.max(14, n.y)); }
  NET.alpha *= .992; if (NET.alpha < .02) NET.alpha = .02;
}
function netDraw() {
  const c = $('#net'); if (!c) return; const ctx = c.getContext && c.getContext('2d'); if (!ctx) return; const dpr = window.devicePixelRatio || 1;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, NET.W, NET.H); const N = NET.nodes, f = NET.focus;
  for (const e of NET.edges) { const A = N[e.a], B = N[e.b]; const dim = f && !(f.has(A.id) && f.has(B.id)); ctx.globalAlpha = dim ? .06 : e.kind === 'device' ? .5 : .75; ctx.strokeStyle = e.kind === 'device' ? '#fb923c' : e.decision === 'BLOCK' ? '#f87171' : e.decision === 'STEP_UP' ? '#fbbf24' : '#4b5b8c'; ctx.lineWidth = e.kind === 'device' ? 1 : Math.min(1 + Math.log10(1 + e.amount) / 1.4, 5); ctx.setLineDash(e.kind === 'device' ? [3, 3] : []);
    ctx.beginPath(); ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); ctx.stroke(); if (e.kind === 'pay') { const ang = Math.atan2(B.y - A.y, B.x - A.x), rr = 9 + Math.min(Math.sqrt(B.amount || 0) / 90, 8); const px = B.x - Math.cos(ang) * rr, py = B.y - Math.sin(ang) * rr; ctx.setLineDash([]); ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(px - Math.cos(ang - .5) * 7, py - Math.sin(ang - .5) * 7); ctx.lineTo(px - Math.cos(ang + .5) * 7, py - Math.sin(ang + .5) * 7); ctx.closePath(); ctx.fillStyle = ctx.strokeStyle; ctx.fill(); } }
  ctx.setLineDash([]);
  for (const n of N) {
    const dim = f && !f.has(n.id); const r = 5 + Math.min(Math.sqrt(n.amount || 0) / 90, 9); ctx.globalAlpha = dim ? .15 : 1;
    if (n.in_ring) { ctx.beginPath(); ctx.arc(n.x, n.y, r + 5, 0, 7); ctx.fillStyle = 'rgba(248,113,113,.22)'; ctx.fill(); }
    ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, 7); ctx.fillStyle = NCOL[n.kind] || '#999'; ctx.fill(); ctx.lineWidth = n === NET.sel || n === NET.hover ? 3 : 1.5; ctx.strokeStyle = n.risk >= 55 ? '#f87171' : n.risk >= 8 ? '#fbbf24' : '#0a0f1e'; ctx.stroke();
    if (n.in_ring || n === NET.hover || n === NET.sel) { ctx.globalAlpha = dim ? .2 : 1; ctx.fillStyle = '#e8edf9'; ctx.font = '11px system-ui'; ctx.fillText(String(n.label).slice(0, 18), n.x + r + 4, n.y + 4); }
  }
  ctx.globalAlpha = 1;
}
function netLoop() { netStep(); netDraw(); NET.raf = requestAnimationFrame(netLoop); }
PAGES.network = {
  title: 'Network', sub: 'Who pays whom: collector accounts, pass-through legs and shared devices of flagged payments',
  html: () => `<div class="grid g21"><div class="card"><div class="row"><div class="legend"><span><i style="background:#60a5fa"></i>sender account</span><span><i style="background:#a78bfa"></i>payee / mule</span><span><i style="background:#5eead4"></i>merchant</span><span><i style="background:#fb923c"></i>shared device</span><span><i style="background:#f87171"></i>ring member</span></div><span class="sp"></span><button class="btn sm" id="netRef">↻ Refresh</button></div><div class="netwrap" style="margin-top:10px"><canvas id="net"></canvas><div class="netinfo" id="netinfo">Hover a node. Drag to move. Run the <a href="#/lab">Attack Lab</a> “Mule ring” scenario to see a ring appear.</div></div></div>
  <div class="card"><h3>Candidate rings & clusters</h3><div id="rings"><div class="empty">Looking for structure…</div></div></div></div>`,
  async mount() {
    const c = $('#net'); const resize = () => { const r = c.parentElement.getBoundingClientRect(), dpr = window.devicePixelRatio || 1; NET.W = r.width; NET.H = r.height; c.width = r.width * dpr; c.height = r.height * dpr; }; resize(); window.onresize = resize;
    const pos = e => { const r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    const hit = (x, y) => NET.nodes.find(n => Math.hypot(n.x - x, n.y - y) < 12 + Math.min(Math.sqrt(n.amount || 0) / 90, 9));
    const info = n => { $('#netinfo').innerHTML = n ? `<b>${esc(n.label)}</b> <span class="chip tag">${esc(n.kind)}</span>${n.in_ring ? ' <span class="chip BLOCK">ring</span>' : ''}<div class="mut" style="margin-top:4px">risk ${n.risk} · ${n.count} flagged event(s) · ${inr(n.amount)}</div><div class="mono dim">${esc(n.id)}</div>` : 'Hover a node. Drag to move.'; };
    c.onmousemove = e => { const [x, y] = pos(e); if (NET.drag) { NET.drag.x = x; NET.drag.y = y; NET.alpha = .3; return; } NET.hover = hit(x, y) || null; c.style.cursor = NET.hover ? 'pointer' : 'default'; if (!NET.sel) info(NET.hover); };
    c.onmousedown = e => { const [x, y] = pos(e); NET.drag = hit(x, y) || null; }; window.onmouseup = () => { NET.drag = null; }; c.onclick = e => { const [x, y] = pos(e); NET.sel = hit(x, y) || null; info(NET.sel); };
    const load = async () => {
      const g = await api('/v1/graph', { quiet: true }); netLoad(g);
      $('#rings').innerHTML = g.rings.length ? g.rings.map(r => `<div class="card" style="padding:12px;margin-bottom:10px;cursor:pointer;background:var(--inp)" data-r="${r.id}"><div class="row"><b>${esc(r.kind)}</b><span class="sp"></span><span class="chip BLOCK">risk ${r.risk}</span></div><div class="mut" style="margin-top:4px">${r.size} nodes · ${inr(r.amount)} moved${r.forwarding ? ' · <b style="color:var(--bad)">pass-through</b>' : ''}${r.shared_devices ? ' · ' + r.shared_devices + ' shared device(s)' : ''}</div><div class="dim mono" style="font-size:11px;margin-top:4px">hubs: ${r.hubs.map(esc).join(', ') || '–'}</div></div>`).join('') + '<div class="dim" style="font-size:12px">Click a ring to focus it. Click empty space to clear.</div>' : '<div class="empty">No rings yet. Flagged payments that share a payee or device will show up here.</div>';
      $$('#rings [data-r]').forEach(el => el.onclick = () => { const r = g.rings.find(x => x.id === el.dataset.r); NET.focus = new Set(r.nodes); });
      if (!g.nodes.length) $('#netinfo').innerHTML = 'No flagged payments yet. Start the replay or launch an attack in the <a href="#/lab">Attack Lab</a>.';
    };
    c.ondblclick = () => { NET.focus = null; NET.sel = null; info(null); };
    $('#netRef').onclick = load; await load(); netStop(); netLoop(); every(load, 6000);
  }
};

/* ------------------------------------------------------------------ PAGE: Model Lab */
PAGES.model = {
  title: 'Model Lab', sub: 'Held-out test performance, threshold what-if analysis, feature importance and live drift',
  html: () => `<div class="grid g4" id="mk"></div><div class="grid g3" style="margin-top:16px"><div class="card"><h3>Precision-recall <span class="r mut">test period</span></h3><div id="prc"></div></div><div class="card"><h3>ROC <span class="r mut">test period</span></h3><div id="roc"></div></div><div class="card"><h3>Recall by fraud type <span class="r mut">at live thresholds</span></h3><div id="scn"></div></div></div>
  <div class="grid g2" style="margin-top:16px"><div class="card"><h3>Threshold explorer <span class="r mut">what-if on held-out data</span></h3><label class="f" style="margin-top:0">Step-up at risk ≥ <b id="t1v"></b></label><input type="range" id="t1" min="0" max="60" step="0.5"><label class="f">Block at risk ≥ <b id="t2v"></b></label><input type="range" id="t2" min="0" max="100" step="1"><div id="tex" style="margin-top:12px"></div><div class="row" style="margin-top:12px"><button class="btn pri sm" id="apply">Apply to live system</button><button class="btn sm" id="optim">Reset to cost-optimal</button></div></div>
  <div class="card"><h3>What drives the score <span class="r mut">gain share</span></h3><div id="imp"></div></div></div>
  <div class="grid g2" style="margin-top:16px"><div class="card"><h3>Drift monitor <span class="r mut">live window vs training (PSI)</span></h3><div id="drift"><div class="mut">Needs a few hundred live events.</div></div></div><div class="card"><h3>Policy rules &amp; text models</h3><div id="rules"></div></div></div>
  <div class="card" style="margin-top:16px"><h3>Training &amp; evaluation protocol</h3><div id="proto" class="mut" style="line-height:1.7"></div></div>`,
  async mount() {
    const m = await api('/v1/model/metrics'); const T = m.test, sp = m.splits, th = m.thresholds_live, opt = m.thresholds;
    $('#mk').innerHTML = [['Test PR-AUC', m.test_pr_auc.toFixed(3), 'acc', `vs ground truth ${m.test_pr_auc_vs_ground_truth.toFixed(3)}`], ['Test ROC-AUC', m.test_roc_auc.toFixed(3), '', 'untouched final 9 days'], ['Recall @ 1% false alarms', pct(m.test_recall_at_1pct_fpr), 'ok', 'single fixed operating point'], ['Alert precision', pct(T.precision_flagged), 'warn', `at step-up ${(opt.step_up * 100).toFixed(1)}% / block ${(opt.block * 100).toFixed(0)}%`]].map(([l, v, c, s]) => `<div class="card kpi ${c}"><div class="v">${v}</div><div class="l">${l}</div><div class="s">${s}</div></div>`).join('');
    $('#prc').innerHTML = curve(m.pr_curve.recall, m.pr_curve.precision, { xl: 'recall %', yl: 'precision %', mark: [T.recall_flagged, T.precision_flagged] }); $('#roc').innerHTML = curve(m.roc_curve.fpr.map(x => Math.sqrt(x)), m.roc_curve.tpr, { xl: 'false positive rate % (sqrt scale)', yl: 'recall %', color: '#8b7cff', fill: 'rgba(139,124,255,.10)' });
    $('#scn').innerHTML = Object.entries(m.per_scenario).sort((a, b) => b[1].n - a[1].n).map(([k, v]) => `<div style="margin:7px 0"><div class="row"><span>${esc(SCN[k] || k)}</span><span class="sp"></span><span class="mut">n=${v.n}</span><b>${pct(v.flagged, 0)}</b></div><div class="bar g"><i style="width:${v.flagged * 100}%"></i></div></div>`).join('');
    const mx = m.importance[0].share; $('#imp').innerHTML = m.importance.slice(0, 14).map(x => `<div class="row" style="margin:5px 0"><span style="width:215px" class="mono">${esc(x.feature)}</span><div class="bar sp"><i style="width:${x.share / mx * 100}%"></i></div><span class="mut" style="width:46px;text-align:right">${pct(x.share, 1)}</span></div>`).join('');
    const ex = async () => { const t1 = +$('#t1').value / 100, t2 = Math.max(+$('#t2').value / 100, t1); $('#t1v').textContent = (t1 * 100).toFixed(1) + '%'; $('#t2v').textContent = (t2 * 100).toFixed(0) + '%'; const s = await api(`/v1/model/threshold?t1=${t1}&t2=${t2}`, { quiet: true }); const per = x => (x / s.n * 10000).toFixed(0);
      $('#tex').innerHTML = `<table>${[['Fraud flagged (step-up or block)', pct(s.recall_flagged)], ['Fraud blocked outright', pct(s.recall_blocked)], ['Alert precision', pct(s.precision_flagged)], ['Genuine customers flagged', pct(s.false_positive_rate, 2)], ['Step-ups / blocks per 10,000 payments', `${per(s.stepped_up)} / ${per(s.blocked)}`], ['Fraud ₹ prevented', inr(s.fraud_amount_prevented) + ` of ${inr(s.fraud_amount_total)}`], ['Fraud ₹ missed', inr(s.fraud_amount_missed)], ['Net cost per 1,000 payments', inr(s.cost_per_1000)]].map(([a, b]) => `<tr><td class="mut">${a}</td><td class="right"><b>${b}</b></td></tr>`).join('')}</table>`; };
    $('#t1').value = th.step_up * 100; $('#t2').value = th.block * 100; let tm; const dbn = () => { clearTimeout(tm); tm = setTimeout(ex, 120); }; $('#t1').oninput = dbn; $('#t2').oninput = dbn; ex();
    $('#optim').onclick = () => { $('#t1').value = opt.step_up * 100; $('#t2').value = opt.block * 100; ex(); };
    $('#apply').onclick = async () => { const t1 = +$('#t1').value / 100, t2 = Math.max(+$('#t2').value / 100, t1); S.cfg = await api('/v1/config', { method: 'PUT', body: { step_up: t1, block: t2 } }); toast(`Live thresholds updated: step-up ${(t1 * 100).toFixed(1)}%, block ${(t2 * 100).toFixed(0)}%`, 'ok'); };
    $('#rules').innerHTML = `<table><tr><th>Rule</th><th>Action</th><th class="right">Hits (test)</th><th class="right">Precision</th></tr>${m.rules.map(r => `<tr><td>${esc(r.name)}</td><td><span class="chip ${r.min_action}">${r.min_action}</span></td><td class="right">${fmt(r.hits)}</td><td class="right">${r.precision == null ? '–' : pct(r.precision, 0)}</td></tr>`).join('')}</table>
      <div class="mut" style="margin-top:12px">Scam-message scanner (unseen template families): accuracy <b>${pct(m.scanner.test_accuracy, 0)}</b>, hard-negative false alarms <b>${pct(m.scanner.hard_negative_false_positive_rate, 0)}</b>. Trained on a small template corpus, so treat it as a demo; more varied training text would improve it.</div>`;
    $('#proto').innerHTML = `Dataset: <b>${fmt(m.dataset.rows)}</b> events, ${fmt(m.dataset.scored)} scored payments, fraud rate ${pct(m.dataset.fraud_rate, 2)}. Time split: train <b>${fmt(sp.train)}</b> (${fmt(sp.train_fraud)} fraud) · validation <b>${fmt(sp.val)}</b> · test <b>${fmt(sp.test)}</b> (${fmt(sp.test_fraud)} fraud).<br>Features (${m.features.length}) come from one streaming engine that is replayed in time order for training and runs unchanged in production, so there is no training/serving skew. Remark-risk is out-of-fold on training rows. LightGBM, early stopping on validation PR-AUC (${m.best_iteration} trees). Step-up and block thresholds are chosen on validation by expected cost, then reported once on the test period. Labels are the <i>observed</i> ones (about 3% of fraud never reported), which caps measurable precision; against simulator ground truth PR-AUC is ${m.test_pr_auc_vs_ground_truth.toFixed(3)}.`;
    const dr = async () => { const d = await api('/v1/model/drift', { quiet: true }); if (!d.ready) return; $('#drift').innerHTML = d.features.slice(0, 10).map(f => `<div class="row" style="margin:5px 0"><span style="width:190px" class="mono">${esc(f.feature)}</span><div class="bar sp ${f.status === 'drift' ? 'r' : f.status === 'watch' ? '' : 'g'}"><i style="width:${Math.min(100, f.psi / .4 * 100)}%"></i></div><span style="width:78px;text-align:right" class="mut">${f.psi.toFixed(3)} · ${f.status}</span></div>`).join('') + `<div class="dim" style="font-size:12px;margin-top:8px">PSI &lt; 0.1 stable · 0.1 to 0.25 watch · &gt; 0.25 drift. Window: last ${d.n} live events.</div>`; };
    await dr(); every(dr, 5000);
  }
};

/* ------------------------------------------------------------------ PAGE: Scam Scanner */
const SAMPLES = [['Fake KYC', 'Dear customer your SBI account will be blocked today. Update KYC immediately at bit.ly/kyc8821 or pay Rs 999 verification fee.'], ['Prize fee', 'Congratulations! You won Rs 49999 in the Flipkart lucky draw. Pay Rs 499 processing fee to claim your prize.'], ['Digital arrest', 'This is Cyber Cell. A parcel in your name contains illegal items. Transfer Rs 80000 to a safe account for verification and stay on the call.'], ['Hinglish', 'Bhai main Rohit bol raha hoon, naya number hai. Emergency hai, Rs 6000 abhi bhej do.'], ['Bank alert (genuine)', 'Rs 450 debited from HDFC a/c XX1234 on UPI to Swiggy. If not you, call the number on your card.'], ['Urgent but genuine', 'URGENT: rent of Rs 15000 is due today, please pay immediately to the landlord, Amit.'], ['Friend (genuine)', 'Hey Sneha, sending Rs 800 for dinner last night, thanks!']];
PAGES.scanner = {
  title: 'Scam Scanner', sub: 'Paste an SMS or chat message. The text model estimates how scam-like it is and shows which words drove the verdict',
  html: () => `<div class="grid g2" style="align-items:start"><div class="card"><h3>Message</h3><textarea id="stxt" rows="6" placeholder="Paste a suspicious message here…"></textarea><div class="row" style="margin-top:10px"><button class="btn pri" id="scan">Analyse</button><span class="sp"></span></div><div class="row" style="margin-top:12px">${SAMPLES.map(([l, t], i) => `<button class="btn sm ghost" data-i="${i}">${l}</button>`).join('')}</div></div><div class="card" id="sres"><div class="empty">Results appear here.</div></div></div>`,
  async mount() {
    $$('[data-i]').forEach(b => b.onclick = () => { $('#stxt').value = SAMPLES[+b.dataset.i][1]; run(); });
    const run = async () => {
      const t = $('#stxt').value.trim(); if (!t) return toast('Paste a message first', 'err'); $('#scan').disabled = true;
      try {
        const r = await api('/v1/scan-text', { method: 'POST', body: { text: t } }); const col = r.scam_probability >= .7 ? 'var(--bad)' : r.scam_probability >= .4 ? 'var(--warn)' : 'var(--ok)';
        const pos = new Set(r.terms.filter(x => x.weight > 0).flatMap(x => x.term.split(' '))), neg = new Set(r.terms.filter(x => x.weight < 0).flatMap(x => x.term.split(' ')));
        const html = t.split(/(\W+)/).map(w => { const l = w.toLowerCase(); return pos.has(l) ? `<span class="hl">${esc(w)}</span>` : neg.has(l) ? `<span style="background:rgba(52,211,153,.22);border-radius:4px;padding:0 2px">${esc(w)}</span>` : esc(w); }).join('');
        $('#sres').innerHTML = `<h3>Verdict</h3><div class="row"><div style="text-align:center">${gauge(r.scam_probability * 100, 40, 70)}</div><div class="sp"><div style="font-size:22px;font-weight:800;color:${col}">${r.verdict}</div><div class="mut">${(r.scam_probability * 100).toFixed(0)}% scam probability</div></div></div><div style="margin:14px 0;line-height:1.8">${html}</div>
        <h3>Words that mattered</h3>${r.terms.map(x => `<div class="row" style="margin:4px 0"><span style="width:160px" class="mono">${esc(x.term)}</span><div class="bar sp ${x.weight > 0 ? 'r' : 'g'}"><i style="width:${Math.min(100, Math.abs(x.weight) * 40)}%"></i></div><span class="mut" style="width:50px;text-align:right">${x.weight > 0 ? '+' : ''}${x.weight}</span></div>`).join('')}
        <div class="dim" style="font-size:12px;margin-top:10px">Prototype text model: ${pct(r.model_metrics.test_accuracy, 0)} accuracy on unseen template families; it over-warns on urgent-sounding genuine messages (${pct(r.model_metrics.hard_negative_false_positive_rate, 0)} of those). Never share OTP or PIN, whatever the verdict.</div>`;
      } finally { $('#scan').disabled = false; }
    };
    $('#scan').onclick = run;
  }
};

/* ------------------------------------------------------------------ PAGE: Settings & API */
PAGES.settings = {
  title: 'Settings & API', sub: 'Operating thresholds, cost model, integration guide and system status',
  html: () => `<div class="grid g2" style="align-items:start"><div class="card"><h3>Decision thresholds</h3><label class="f" style="margin-top:0">Step-up at risk ≥ <b id="s1v"></b></label><input type="range" id="s1" min="0" max="60" step="0.5"><label class="f">Block at risk ≥ <b id="s2v"></b></label><input type="range" id="s2" min="0" max="100" step="1"><div class="row" style="margin-top:12px"><button class="btn pri sm" id="sApply">Save</button><button class="btn sm" id="sDef">Cost-optimal defaults</button></div>
  <h3 style="margin-top:20px">Cost model (₹) used by the Model Lab</h3><div class="grid g2" id="costs"></div></div>
  <div class="card"><h3>System status</h3><div id="sys" class="kv"></div></div></div>
  <div class="grid g2" style="margin-top:16px"><div class="card"><h3>Integrate: pre-authorisation API <span class="r"><a href="/docs" target="_blank">Swagger UI ↗</a></span></h3><div class="code" id="curl1"></div><div class="mut" style="margin:10px 0 6px">Response (abridged)</div><div class="code">{ "decision": "STEP_UP", "risk_score": 41.3, "probability": 0.413, "latency_ms": 1.9,
  "reasons": { "risk": [ { "text": "First-time payee, not a saved beneficiary", "impact": 1.12 }, … ] },
  "rules_fired": [], "case_id": "LIVE00000042" }
→ then POST /v1/stepup/verify { "txn_id": "...", "verified": true }</div></div>
  <div class="card"><h3>Event backbone: Apache Kafka (optional)</h3><div class="mut" style="line-height:1.7">By default events flow through an in-process bus, so everything works with one command. To publish to Kafka as in the architecture, start a broker (<span class="mono">docker compose --profile kafka up -d</span>) and set <span class="mono">KAFKA_BOOTSTRAP=kafka:9092</span> (inside compose) or <span class="mono">localhost:9094</span> (app on your machine). Topics are keyed by sender account so per-account ordering is preserved:</div><div class="code" style="margin-top:10px">fraud.decisions   every scored payment
fraud.alerts      step-up / block with reasons
analyst.feedback  case outcomes (labels)
</div><div class="mut" style="margin-top:10px">Run <span class="mono">python scripts/kafka_consumer_demo.py --bootstrap localhost:9094</span> to watch the topics.</div></div></div>`,
  async mount() {
    const cfg = await api('/v1/config'); S.cfg = cfg; const sy = await api('/v1/system');
    const upd = () => { $('#s1v').textContent = (+$('#s1').value).toFixed(1) + '%'; $('#s2v').textContent = (+$('#s2').value).toFixed(0) + '%'; };
    $('#s1').value = cfg.step_up * 100; $('#s2').value = cfg.block * 100; $('#s1').oninput = upd; $('#s2').oninput = upd; upd();
    const cost = cfg.cost; $('#costs').innerHTML = [['fn_handling', 'Missed fraud: handling'], ['fp_block', 'Genuine blocked'], ['step_up', 'Step-up friction'], ['step_up_catch', 'Step-up stops fraud (0 to 1)']].map(([k, l]) => `<div><label class="f" style="margin-top:0">${l}</label><input data-c="${k}" type="number" step="any" value="${cost[k]}"></div>`).join('');
    const save = async () => { const co = {}; $$('[data-c]').forEach(i => co[i.dataset.c] = +i.value); const t1 = +$('#s1').value / 100, t2 = Math.max(+$('#s2').value / 100, t1); S.cfg = await api('/v1/config', { method: 'PUT', body: { step_up: t1, block: t2, cost: co } }); toast('Saved. New decisions use these thresholds immediately.', 'ok'); };
    $('#sApply').onclick = save; $('#sDef').onclick = () => { $('#s1').value = cfg.defaults.step_up * 100; $('#s2').value = cfg.defaults.block * 100; upd(); };
    $('#sys').innerHTML = [['Model', sy.model], ['Features', sy.features], ['Engine clock', sy.engine_clock], ['Decisions stored', fmt(sy.db.d)], ['Cases', fmt(sy.db.c)], ['Analyst labels', fmt(sy.db.f)], ['Kafka', sy.kafka.enabled ? 'connected · ' + sy.kafka.sent + ' msgs' : sy.kafka.note], ['LLM (Ollama)', sy.llm.available ? 'available' : 'not running (templates used)'], ['Database', sy.db_path], ['Training rows', fmt(sy.dataset.rows)]].map(([a, b]) => `<div>${a}</div><div class="mono" style="word-break:break-all">${esc(b)}</div>`).join('');
    $('#curl1').textContent = `curl -X POST ${location.origin}/v1/score -H 'Content-Type: application/json' -d '{
  "sender_user_id": "U000123", "payee_id": "PX000045", "amount": 25000,
  "remark": "safe account transfer", "remote_access_app_active": 1,
  "is_new_device": 1, "device_age_days": 0, "explain": true }'`;
  }
};

