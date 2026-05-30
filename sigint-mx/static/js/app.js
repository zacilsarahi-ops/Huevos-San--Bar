/* ═══════════════════════════════════════════════════════
   SIGINT-MX // Frontend Intelligence Engine
   ═══════════════════════════════════════════════════════ */

const API = {
  dashboard: '/api/dashboard',
  news: '/api/news',
  cni: '/api/cni',
  sources: '/api/sources',
  refresh: '/api/refresh',
  status: '/api/status',
};

let newsState = { page: 1, q: '', category: '', impact: '', source: '' };
let nextUpdateTimer = null;
let nextUpdateSeconds = 3600;
let dashboardData = null;

// ── Utilities ──────────────────────────────────────────────────────────────

function fmtDate(iso) {
  if (!iso) return '--';
  const d = new Date(iso);
  if (isNaN(d)) return '--';
  return d.toLocaleString('es-MX', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function fmtRelative(iso) {
  if (!iso) return '--';
  const d = new Date(iso);
  if (isNaN(d)) return '--';
  const diff = Math.floor((Date.now() - d) / 1000);
  if (diff < 60) return `hace ${diff}s`;
  if (diff < 3600) return `hace ${Math.floor(diff/60)}min`;
  if (diff < 86400) return `hace ${Math.floor(diff/3600)}h`;
  return `hace ${Math.floor(diff/86400)}d`;
}

function esc(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// ── Clock ──────────────────────────────────────────────────────────────────

function updateClock() {
  const now = new Date();
  document.getElementById('clock').textContent =
    now.toLocaleTimeString('es-MX', { hour12: false });
  document.getElementById('date-display').textContent =
    now.toLocaleDateString('es-MX', { day: '2-digit', month: '2-digit', year: 'numeric' });
}
setInterval(updateClock, 1000);
updateClock();

// ── Countdown timer ────────────────────────────────────────────────────────

function startCountdown(seconds) {
  clearInterval(nextUpdateTimer);
  nextUpdateSeconds = seconds;
  nextUpdateTimer = setInterval(() => {
    nextUpdateSeconds--;
    if (nextUpdateSeconds <= 0) nextUpdateSeconds = 3600;
    const m = Math.floor(nextUpdateSeconds / 60);
    const s = nextUpdateSeconds % 60;
    document.getElementById('next-update').textContent =
      `Próxima actualización: ${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
  }, 1000);
}

// ── Tabs ───────────────────────────────────────────────────────────────────

document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    const tab = btn.dataset.tab;
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('tab-' + tab).classList.add('active');
    if (tab === 'noticias') loadNews();
    if (tab === 'cni') loadCNI();
    if (tab === 'fuentes') loadSources();
  });
});

// ── Threat Canvas ──────────────────────────────────────────────────────────

function drawThreatRadar(scores) {
  const canvas = document.getElementById('threat-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);

  const cx = W / 2, cy = H / 2;
  const R = Math.min(W, H) * 0.38;
  const cats = Object.keys(scores);
  const N = cats.length;
  const angleStep = (Math.PI * 2) / N;

  // Grid rings
  for (let i = 1; i <= 5; i++) {
    const r = (R / 5) * i;
    ctx.beginPath();
    for (let j = 0; j < N; j++) {
      const a = -Math.PI / 2 + angleStep * j;
      const x = cx + r * Math.cos(a);
      const y = cy + r * Math.sin(a);
      j === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
    }
    ctx.closePath();
    ctx.strokeStyle = i === 5 ? 'rgba(0,180,255,0.25)' : 'rgba(26,45,66,0.6)';
    ctx.lineWidth = i === 5 ? 1.5 : 0.8;
    ctx.stroke();
  }

  // Spokes
  for (let j = 0; j < N; j++) {
    const a = -Math.PI / 2 + angleStep * j;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(cx + R * Math.cos(a), cy + R * Math.sin(a));
    ctx.strokeStyle = 'rgba(26,45,66,0.6)';
    ctx.lineWidth = 0.8;
    ctx.stroke();
  }

  // Data polygon
  ctx.beginPath();
  cats.forEach((cat, j) => {
    const val = (scores[cat].score / 100) * R;
    const a = -Math.PI / 2 + angleStep * j;
    const x = cx + val * Math.cos(a);
    const y = cy + val * Math.sin(a);
    j === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
  });
  ctx.closePath();
  ctx.fillStyle = 'rgba(0,180,255,0.12)';
  ctx.fill();
  ctx.strokeStyle = 'rgba(0,180,255,0.7)';
  ctx.lineWidth = 2;
  ctx.stroke();

  // Points
  cats.forEach((cat, j) => {
    const val = (scores[cat].score / 100) * R;
    const a = -Math.PI / 2 + angleStep * j;
    const x = cx + val * Math.cos(a);
    const y = cy + val * Math.sin(a);
    ctx.beginPath();
    ctx.arc(x, y, 4, 0, Math.PI * 2);
    const s = scores[cat].score;
    ctx.fillStyle = s >= 85 ? '#ff1a40' : s >= 65 ? '#ff6600' : s >= 40 ? '#ffd700' : '#00cc66';
    ctx.fill();
  });

  // Labels
  cats.forEach((cat, j) => {
    const a = -Math.PI / 2 + angleStep * j;
    const labelR = R + 36;
    const x = cx + labelR * Math.cos(a);
    const y = cy + labelR * Math.sin(a);
    const shortLabels = {
      'Crimen Organizado': 'CRIMEN',
      'Violencia Política': 'VIOLENCIA',
      'Seguridad Fronteriza': 'FRONTERA',
      'Ciberseguridad': 'CIBER',
      'Diplomacia EUA-México': 'DIPLOMACIA',
      'Economía & Seguridad': 'ECONOMÍA',
    };
    ctx.font = '9px Share Tech Mono';
    ctx.fillStyle = 'rgba(200,216,232,0.7)';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(shortLabels[cat] || cat, x, y);
    ctx.font = 'bold 11px Orbitron';
    ctx.fillStyle = scores[cat].score >= 85 ? '#ff1a40' : scores[cat].score >= 65 ? '#ff6600' : '#ffd700';
    ctx.fillText(scores[cat].score, x, y + 13);
  });
}

// ── Dashboard ──────────────────────────────────────────────────────────────

async function loadDashboard() {
  try {
    const [dash, news] = await Promise.all([
      fetch(API.dashboard).then(r => r.json()),
      fetch(API.news + '?per_page=5').then(r => r.json()),
    ]);

    dashboardData = dash;

    // Stats
    document.getElementById('stat-total').textContent = dash.total_articles || 0;
    document.getElementById('stat-critical').textContent = dash.critical_count || 0;
    document.getElementById('stat-cni').textContent = dash.cni_count || 0;
    document.getElementById('cni-badge').textContent = dash.cni_count || 0;

    // Status bar
    document.getElementById('status-text').textContent =
      `SISTEMA ACTIVO // ${dash.total_articles} SEÑALES // ULT. ACT: ${fmtRelative(dash.last_update)}`;

    if (dash.last_update) {
      document.getElementById('last-update-bar').textContent =
        'ÚLTIMA ACTUALIZACIÓN: ' + fmtDate(dash.last_update);
    }

    // Risk ranking
    renderRiskRanking(dash.risk_scores);

    // Radar
    drawThreatRadar(dash.risk_scores);

    // Recent alerts
    renderRecentAlerts(news.articles || []);

    startCountdown(3600);
  } catch (e) {
    console.error('Dashboard error:', e);
    document.getElementById('risk-ranking').innerHTML =
      '<div class="loading-block"><span style="color:#ff3355">ERROR DE CONEXIÓN AL BACKEND</span></div>';
  }
}

function renderRiskRanking(scores) {
  if (!scores || Object.keys(scores).length === 0) {
    document.getElementById('risk-ranking').innerHTML =
      '<div class="loading-block"><div class="spinner"></div><span>Calculando...</span></div>';
    return;
  }
  const entries = Object.entries(scores);
  let html = '';
  entries.forEach(([cat, data], i) => {
    html += `
      <div class="risk-item">
        <div class="risk-rank"><strong>#${i+1}</strong> ${esc(cat)}</div>
        <div class="risk-bar-wrap">
          <div class="risk-bar bar-${esc(data.level)}" style="width:${data.score}%"></div>
        </div>
        <div class="risk-score" style="color:${scoreColor(data.score)}">${data.score}</div>
        <div class="risk-level level-${esc(data.level)}">${esc(data.level)}</div>
      </div>`;
  });
  document.getElementById('risk-ranking').innerHTML = html;
}

function scoreColor(s) {
  if (s >= 85) return 'var(--critical-color)';
  if (s >= 65) return 'var(--orange)';
  if (s >= 40) return 'var(--yellow)';
  return 'var(--bajo-color)';
}

function renderRecentAlerts(articles) {
  const critical = articles.filter(a => a.impact === 'CRÍTICO' || a.impact === 'ALTO').slice(0, 6);
  if (critical.length === 0) {
    document.getElementById('recent-alerts').innerHTML =
      '<div style="color:var(--text-dim);font-family:var(--mono);font-size:10px;padding:16px">Sin alertas críticas recientes</div>';
    return;
  }
  let html = '';
  critical.forEach(a => {
    html += `
      <div class="alert-item impact-${esc(a.impact)}">
        <div class="alert-title"><a href="${esc(a.link)}" target="_blank" rel="noopener">${esc(a.title)}</a></div>
        <div class="alert-meta">${esc(a.source)} // ${fmtRelative(a.published)} // <span style="color:${impactColor(a.impact)}">${esc(a.impact)}</span></div>
      </div>`;
  });
  document.getElementById('recent-alerts').innerHTML = html;
}

function impactColor(imp) {
  const map = { CRÍTICO: 'var(--critical-color)', ALTO: 'var(--orange)', MEDIO: 'var(--yellow)', BAJO: 'var(--bajo-color)' };
  return map[imp] || 'var(--text-dim)';
}

// ── News ───────────────────────────────────────────────────────────────────

async function loadNews(page) {
  if (page) newsState.page = page;
  const params = new URLSearchParams({
    q: newsState.q,
    category: newsState.category,
    impact: newsState.impact,
    source: newsState.source,
    page: newsState.page,
    per_page: 20,
  });

  document.getElementById('news-list').innerHTML =
    '<div class="loading-block"><div class="spinner"></div><span>Interceptando señales...</span></div>';

  try {
    const data = await fetch(API.news + '?' + params).then(r => r.json());
    document.getElementById('news-meta').innerHTML =
      `<span>${data.total} señales encontradas // Página ${data.page} de ${data.pages || 1}</span>`;
    renderNewsList(data.articles);
    renderPagination(data.page, data.pages);
  } catch (e) {
    document.getElementById('news-list').innerHTML =
      '<div class="loading-block"><span style="color:var(--red)">ERROR AL CARGAR SEÑALES</span></div>';
  }
}

function renderNewsList(articles) {
  if (!articles || articles.length === 0) {
    document.getElementById('news-list').innerHTML =
      '<div class="loading-block"><span>Sin resultados para los filtros aplicados</span></div>';
    return;
  }
  let html = '';
  articles.forEach(a => {
    const cats = (a.categories || []).map(c => `<span class="news-cat">${esc(c)}</span>`).join('');
    const summary = a.summary ? `<div class="news-summary">${esc(a.summary.substring(0, 200))}${a.summary.length > 200 ? '…' : ''}</div>` : '';
    html += `
      <div class="news-card impact-${esc(a.impact)}">
        <div class="news-card-header">
          <div class="news-title"><a href="${esc(a.link)}" target="_blank" rel="noopener">${esc(a.title)}</a></div>
          <span class="impact-badge badge-${esc(a.impact)}">${esc(a.impact)}</span>
        </div>
        ${summary}
        <div class="news-footer">
          <span class="news-source">${esc(a.source)}</span>
          <span class="news-date">${fmtRelative(a.published)}</span>
          <div class="news-cats">${cats}</div>
        </div>
      </div>`;
  });
  document.getElementById('news-list').innerHTML = html;
}

function renderPagination(current, total) {
  if (total <= 1) { document.getElementById('pagination').innerHTML = ''; return; }
  let html = '';
  const start = Math.max(1, current - 2);
  const end = Math.min(total, current + 2);
  if (start > 1) html += `<button class="page-btn" onclick="loadNews(1)">«</button>`;
  for (let i = start; i <= end; i++) {
    html += `<button class="page-btn ${i === current ? 'active' : ''}" onclick="loadNews(${i})">${i}</button>`;
  }
  if (end < total) html += `<button class="page-btn" onclick="loadNews(${total})">»</button>`;
  document.getElementById('pagination').innerHTML = html;
}

// Filter controls
document.getElementById('btn-search').addEventListener('click', () => {
  newsState.q = document.getElementById('search-input').value.trim();
  newsState.category = document.getElementById('filter-cat').value;
  newsState.impact = document.getElementById('filter-impact').value;
  newsState.source = document.getElementById('filter-source').value;
  newsState.page = 1;
  loadNews();
});

document.getElementById('search-input').addEventListener('keydown', e => {
  if (e.key === 'Enter') document.getElementById('btn-search').click();
});

// ── CNI ────────────────────────────────────────────────────────────────────

async function loadCNI() {
  document.getElementById('cni-list').innerHTML =
    '<div class="loading-block"><div class="spinner"></div><span>Escaneando menciones CNI...</span></div>';
  try {
    const data = await fetch(API.cni).then(r => r.json());
    const mentions = data.mentions || [];

    document.getElementById('cni-total').textContent = data.total || 0;
    document.getElementById('cni-badge').textContent = data.total || 0;

    const sources = [...new Set(mentions.map(m => m.source))];
    document.getElementById('cni-sources').textContent = sources.length;

    const last = mentions[0];
    document.getElementById('cni-last').textContent = last ? fmtRelative(last.published) : '--';

    if (mentions.length > 0) {
      document.getElementById('cni-alert-banner').style.display = 'flex';
      document.getElementById('cni-alert-text').textContent =
        `ALERTA: Se detectaron ${mentions.length} menciones del CNI en medios. Última: ${last ? esc(last.source) : '--'}`;
    }

    if (mentions.length === 0) {
      document.getElementById('cni-list').innerHTML =
        '<div class="loading-block"><span>No se detectaron menciones del CNI en el período de monitoreo</span></div>';
      return;
    }

    let html = '';
    mentions.forEach(m => {
      const ctx = m.cni?.context || '';
      const kw = m.cni?.keyword || '';
      const highlightedCtx = esc(ctx).replace(
        new RegExp(esc(kw), 'gi'),
        match => `<mark>${match}</mark>`
      );
      html += `
        <div class="cni-card">
          <div class="cni-card-header">
            <div class="cni-card-title"><a href="${esc(m.link)}" target="_blank" rel="noopener">${esc(m.title)}</a></div>
            <span class="cni-detected-badge">⚠ CNI DETECTADO</span>
          </div>
          ${ctx ? `<div class="cni-context">...${highlightedCtx}...</div>` : ''}
          <div class="cni-card-footer">
            <span class="cni-source">${esc(m.source)}</span>
            <span class="cni-date">${fmtDate(m.published)}</span>
            <span class="cni-keyword">Término: "${esc(kw)}"</span>
          </div>
        </div>`;
    });
    document.getElementById('cni-list').innerHTML = html;
  } catch (e) {
    document.getElementById('cni-list').innerHTML =
      '<div class="loading-block"><span style="color:var(--red)">ERROR AL CARGAR MENCIONES CNI</span></div>';
  }
}

// ── Sources ────────────────────────────────────────────────────────────────

async function loadSources() {
  try {
    const data = await fetch(API.sources).then(r => r.json());
    const sources = data.sources || {};
    let html = '';
    Object.entries(sources).forEach(([name, info]) => {
      html += `
        <div class="source-card">
          <div class="source-card-header">
            <div class="source-dot ${info.ok ? 'ok' : 'fail'}"></div>
            <div class="source-name">${esc(name)}</div>
            <span class="source-type">${esc(info.type || 'RSS')}</span>
          </div>
          <div class="source-count">${info.count || 0}</div>
          <div class="source-stats">
            artículos recopilados<br>
            Estado: <span style="color:${info.ok ? 'var(--green)' : 'var(--red)'}">
              ${info.ok ? 'CONECTADO' : 'ERROR DE CONEXIÓN'}
            </span>
          </div>
        </div>`;
    });
    if (!html) html = '<div class="loading-block"><span>Sin datos de fuentes todavía</span></div>';
    document.getElementById('sources-grid').innerHTML = html;
  } catch (e) {
    document.getElementById('sources-grid').innerHTML =
      '<div class="loading-block"><span style="color:var(--red)">ERROR AL CARGAR FUENTES</span></div>';
  }
}

// ── Refresh button ─────────────────────────────────────────────────────────

document.getElementById('btn-refresh').addEventListener('click', async () => {
  const btn = document.getElementById('btn-refresh');
  btn.classList.add('spinning');
  btn.disabled = true;
  document.getElementById('status-text').textContent = 'ACTUALIZANDO SEÑALES...';
  try {
    await fetch(API.refresh, { method: 'POST' });
    // Poll status for up to 30s
    let attempts = 0;
    const poll = setInterval(async () => {
      attempts++;
      try {
        const st = await fetch(API.status).then(r => r.json());
        if (st.last_update && (attempts > 3)) {
          clearInterval(poll);
          btn.classList.remove('spinning');
          btn.disabled = false;
          loadDashboard();
          const activeTab = document.querySelector('.tab-btn.active')?.dataset?.tab;
          if (activeTab === 'noticias') loadNews();
          if (activeTab === 'cni') loadCNI();
          if (activeTab === 'fuentes') loadSources();
          startCountdown(3600);
        }
      } catch {}
      if (attempts >= 30) {
        clearInterval(poll);
        btn.classList.remove('spinning');
        btn.disabled = false;
        loadDashboard();
      }
    }, 1000);
  } catch (e) {
    btn.classList.remove('spinning');
    btn.disabled = false;
  }
});

// ── Auto-refresh every 60 min ──────────────────────────────────────────────

setInterval(() => {
  loadDashboard();
  const activeTab = document.querySelector('.tab-btn.active')?.dataset?.tab;
  if (activeTab === 'noticias') loadNews();
  if (activeTab === 'cni') loadCNI();
  if (activeTab === 'fuentes') loadSources();
}, 60 * 60 * 1000);

// ── Init ───────────────────────────────────────────────────────────────────

loadDashboard();
startCountdown(3600);

// Redraw canvas on resize
window.addEventListener('resize', () => {
  if (dashboardData?.risk_scores) drawThreatRadar(dashboardData.risk_scores);
});
