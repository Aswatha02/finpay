// FinPay Microservices Frontend
// API routes now split across services via Nginx gateway

const API = '/api';  // Nginx gateway handles routing

// ── Token management ──────────────────────────────────────────────────────────
function getToken()  { return localStorage.getItem('fp_token'); }
function getUser()   { try { return JSON.parse(localStorage.getItem('fp_user') || 'null'); } catch { return null; } }
function setTokens(access, refresh) {
  localStorage.setItem('fp_token', access);
  localStorage.setItem('fp_refresh', refresh);
}

// ── API fetch with auto-refresh ───────────────────────────────────────────────
async function apiFetch(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  const token = getToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;

  // Don't force Content-Type for FormData
  if (!(opts.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
  }

  const res = await fetch(API + path, { ...opts, headers });

  if (res.status === 401) {
    const refreshed = await tryRefresh();
    if (refreshed) {
      headers['Authorization'] = `Bearer ${getToken()}`;
      const retry = await fetch(API + path, { ...opts, headers });
      if (!retry.ok) { handleAuthError(); return null; }
      return retry.json().catch(() => null);
    } else {
      handleAuthError();
      return null;
    }
  }

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Request failed' }));
    throw new Error(err.detail || 'Request failed');
  }
  return res.json().catch(() => null);
}

// ── API fetch for blob data (images) ─────────────────────────────────────────────
async function apiFetchBlob(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  const token = getToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;

  const res = await fetch(API + path, { ...opts, headers });

  if (res.status === 401) {
    const refreshed = await tryRefresh();
    if (refreshed) {
      headers['Authorization'] = `Bearer ${getToken()}`;
      const retry = await fetch(API + path, { ...opts, headers });
      if (!retry.ok) { handleAuthError(); return null; }
      return retry.blob();
    } else {
      handleAuthError();
      return null;
    }
  }

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Request failed' }));
    throw new Error(err.detail || 'Request failed');
  }
  return res.blob();
}

async function tryRefresh() {
  const rt = localStorage.getItem('fp_refresh');
  if (!rt) return false;
  try {
    const res = await fetch(API + '/auth/refresh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: rt })
    });
    if (!res.ok) return false;
    const data = await res.json();
    setTokens(data.access_token, data.refresh_token);
    return true;
  } catch { return false; }
}

function handleAuthError() {
  localStorage.clear();
  window.location.href = '/login.html';
}

// ── Auth guards ───────────────────────────────────────────────────────────────
function requireAuth()  { if (!getToken()) { window.location.href = '/login.html'; return false; } return true; }
function requireAdmin() {
  const u = getUser();
  if (!u || u.role !== 'admin') { window.location.href = '/dashboard.html'; return false; }
  return true;
}
function requireGuest() { if (getToken()) window.location.href = '/dashboard.html'; }

// ── Toast ─────────────────────────────────────────────────────────────────────
function toast(msg, type = 'info', title = null) {
  let c = document.getElementById('toast-container');
  if (!c) {
    c = document.createElement('div');
    c.id = 'toast-container';
    c.className = 'toast-container';
    document.body.appendChild(c);
  }
  const icons = { success: '✅', error: '❌', warning: '⚠️', info: 'ℹ️' };
  const t = document.createElement('div');
  t.className = `toast ${type}`;
  t.innerHTML = `<div class="toast-icon">${icons[type]||'ℹ️'}</div>
    <div class="toast-body">${title ? `<div class="toast-title">${title}</div>` : ''}
    <div class="toast-msg">${msg}</div></div>`;
  c.appendChild(t);
  setTimeout(() => { t.style.cssText = 'opacity:0;transform:translateX(100%);transition:0.3s'; setTimeout(() => t.remove(), 300); }, 4000);
}

// ── Formatters ────────────────────────────────────────────────────────────────
function fmtMoney(n)    { return '₹' + Number(n||0).toLocaleString('en-IN', {minimumFractionDigits:2, maximumFractionDigits:2}); }
function fmtDate(d)     { return d ? new Date(d).toLocaleDateString('en-IN', {day:'2-digit',month:'short',year:'numeric'}) : '—'; }
function fmtDateTime(d) { return d ? new Date(d).toLocaleString('en-IN', {day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'}) : '—'; }
function timeAgo(d) {
  if (!d) return '—';
  const diff = Date.now() - new Date(d).getTime();
  const m = Math.floor(diff/60000);
  if (m < 1) return 'just now';
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m/60);
  if (h < 24) return `${h}h ago`;
  return fmtDate(d);
}
function txnTypeLabel(t) { return {deposit:'Deposit',withdrawal:'Withdrawal',transfer_sent:'Sent',transfer_received:'Received',refund:'Refund'}[t]||t; }
function txnSign(t)  { return ['deposit','transfer_received','refund'].includes(t) ? '+' : '-'; }
function txnClass(t) { return ['deposit','transfer_received','refund'].includes(t) ? 'credit' : 'debit'; }
function statusBadge(s) {
  const m = {completed:'badge-success',approved:'badge-success',verified:'badge-success',pending:'badge-warning',
    under_review:'badge-warning',processing:'badge-info',failed:'badge-danger',rejected:'badge-danger',
    held:'badge-danger',reversed:'badge-neutral',open:'badge-danger',reviewing:'badge-warning',
    resolved:'badge-success',false_positive:'badge-neutral',not_submitted:'badge-neutral',
    none:'badge-neutral',basic:'badge-info',full:'badge-success',user:'badge-neutral',admin:'badge-info'};
  return `<span class="badge ${m[s]||'badge-neutral'}">${(s||'').replace(/_/g,' ')}</span>`;
}

// ── PIN input ─────────────────────────────────────────────────────────────────
function initPinInputs(sel) {
  const inputs = document.querySelectorAll(`${sel} .pin-input`);
  inputs.forEach((inp, i) => {
    inp.addEventListener('input', () => {
      inp.value = inp.value.replace(/\D/g,'').slice(0,1);
      if (inp.value && i < inputs.length-1) inputs[i+1].focus();
    });
    inp.addEventListener('keydown', e => {
      if (e.key === 'Backspace' && !inp.value && i > 0) inputs[i-1].focus();
    });
  });
}
function getPinValue(sel) { return [...document.querySelectorAll(`${sel} .pin-input`)].map(i=>i.value).join(''); }

// ── Sidebar ───────────────────────────────────────────────────────────────────
function renderSidebar() {
  const user = getUser();
  const isAdmin = user && user.role === 'admin';
  return `
    <aside class="sidebar" id="sidebar">
      <div class="sidebar-logo">
        <div class="logo-mark">
          <div class="logo-icon">F</div>
          <span class="logo-text">FinPay</span>
        </div>
      </div>
      <nav class="sidebar-nav">
        <div class="nav-section-label">Menu</div>
        <a href="/dashboard.html"      class="nav-item" data-page="dashboard">    <span class="nav-icon">🏠</span> Dashboard</a>
        <a href="/transactions.html"   class="nav-item" data-page="transactions"> <span class="nav-icon">↕️</span> Transactions</a>
        <a href="/kyc.html"            class="nav-item" data-page="kyc">          <span class="nav-icon">🪪</span> KYC</a>
        <a href="/beneficiaries.html"  class="nav-item" data-page="beneficiaries"><span class="nav-icon">👥</span> Beneficiaries</a>
        <a href="/profile.html"        class="nav-item" data-page="profile">      <span class="nav-icon">⚙️</span> Settings</a>
        ${isAdmin ? `
        <div class="nav-section-label">Admin</div>
        <a href="/admin.html" class="nav-item" data-page="admin"><span class="nav-icon">🛡️</span> Admin Panel</a>` : ''}
      </nav>
      <div class="sidebar-footer">
        <div class="user-pill" onclick="logout()">
          <div class="user-avatar" id="sidebar-avatar">U</div>
          <div class="user-info">
            <div class="user-name" id="sidebar-user-name">Loading...</div>
            <div class="user-role" id="sidebar-user-role">User</div>
          </div>
          <span style="font-size:0.9rem;color:var(--text3)">↩</span>
        </div>
      </div>
    </aside>
    <div class="sidebar-overlay" id="sidebar-overlay"></div>`;
}

function renderTopbar(title) {
  return `<header class="topbar">
    <button class="mobile-menu-btn" id="mobile-menu-btn">☰</button>
    <span class="topbar-title">${title}</span>
    <div class="topbar-actions">
    </div>
  </header>`;
}

function populateSidebarUser() {
  const u = getUser();
  if (!u) return;
  const el = id => document.getElementById(id);
  if (el('sidebar-user-name')) el('sidebar-user-name').textContent = u.full_name || u.username || '';
  if (el('sidebar-user-role')) el('sidebar-user-role').textContent = u.role === 'admin' ? 'Admin' : 'User';
  if (el('sidebar-avatar'))    el('sidebar-avatar').textContent = (u.full_name || u.username || 'U')[0].toUpperCase();
}

function setActiveNav() {
  const page = window.location.pathname.split('/').pop().replace('.html','') || 'dashboard';
  document.querySelectorAll('.nav-item').forEach(el => {
    el.classList.toggle('active', el.dataset.page === page);
  });
}

function initMobileSidebar() {
  const sidebar = document.querySelector('.sidebar');
  const overlay = document.getElementById('sidebar-overlay');
  document.getElementById('mobile-menu-btn')?.addEventListener('click', () => {
    sidebar?.classList.toggle('open');
    overlay?.classList.toggle('open');
  });
  overlay?.addEventListener('click', () => {
    sidebar?.classList.remove('open');
    overlay?.classList.remove('open');
  });
}

async function loadNotifBadge() {
  try {
    const data = await apiFetch('/notifications/unread-count');
    const dot = document.getElementById('notif-dot');
    if (data && data.count > 0 && dot) dot.style.display = 'block';
  } catch {}
}

function initPage(pageKey, topbarTitle) {
  requireAuth();
  const sidebarRoot = document.getElementById('sidebar-root');
  const topbarRoot  = document.getElementById('topbar-root');
  if (sidebarRoot) sidebarRoot.innerHTML = renderSidebar();
  if (topbarRoot)  topbarRoot.innerHTML  = renderTopbar(topbarTitle);
  setActiveNav();
  populateSidebarUser();
  initMobileSidebar();
  loadNotifBadge();
}

function logout() {
  const rt = localStorage.getItem('fp_refresh');
  if (rt) apiFetch('/auth/logout', { method: 'POST', body: JSON.stringify({ refresh_token: rt }) }).catch(() => {});
  localStorage.clear();
  window.location.href = '/login.html';
}
