(() => {
  let currency = window.PRINTFLOW_CURRENCY || '₹';

  const panelMeta = {
    queue: ['Live Print Queue', 'Monitor incoming jobs, preview PDFs, and trigger printing on this computer.'],
    qr: ['QR Code & Counter Poster', 'Generate a scannable QR code linked straight to your 4-step mobile print portal.'],
    pricing: ['Pricing & Shop Settings', 'Configure shop branding, print rates, finishing fees, and preview sample totals live.'],
    printer: ['Printer Setup & Security', 'Choose the connected printer, toggle auto-print, and manage Admin PIN protection.'],
    history: ['Print History & Storage', 'Review confirmed print logs, view saved output files, and manage disk cleanup.'],
    analytics: ['Analytics & Reports', 'Visual revenue breakdown, order distribution, and one-click CSV export.'],
  };

  const toastEl = document.getElementById('toast');
  let toastTimer = null;
  function toast(msg, kind = 'success') {
    toastEl.textContent = msg;
    toastEl.className = `toast show ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastEl.className = 'toast'; }, 2800);
  }

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // Sidebar panel switching
  function switchPanel(name) {
    if (!panelMeta[name]) return;
    document.querySelectorAll('.sb-link[data-panel]').forEach((el) => {
      el.classList.toggle('active', el.dataset.panel === name);
    });
    document.querySelectorAll('.panel').forEach((el) => {
      el.classList.toggle('active', el.id === `panel-${name}`);
    });
    document.getElementById('pageTitle').textContent = panelMeta[name][0];
    document.getElementById('pageSub').textContent = panelMeta[name][1];
    if (name === 'history') {
      loadStorage();
      loadHistory();
      loadBackups();
      loadCoupons();
    }
    if (name === 'analytics') {
      loadAnalytics();
    }
    try { localStorage.setItem('printflow_admin_tab', name); } catch (_e) {}
  }

  document.querySelectorAll('.sb-link[data-panel]').forEach((btn) => {
    btn.addEventListener('click', () => switchPanel(btn.dataset.panel));
  });
  document.querySelectorAll('[data-goto]').forEach((btn) => {
    btn.addEventListener('click', () => switchPanel(btn.dataset.goto));
  });

  // Restore last active tab
  try {
    const lastTab = localStorage.getItem('printflow_admin_tab');
    if (lastTab && panelMeta[lastTab]) switchPanel(lastTab);
  } catch (_e) {}

  // QR generator
  const qrBaseUrl = document.getElementById('qrBaseUrl');
  const qrStation = document.getElementById('qrStation');
  const qrTargetUrl = document.getElementById('qrTargetUrl');
  const qrImage = document.getElementById('qrImage');
  const qrStationBadge = document.getElementById('qrStationBadge');
  const downloadQrBtn = document.getElementById('downloadQrBtn');
  const copyUrlBtn = document.getElementById('copyUrlBtn');
  const printPosterBtn = document.getElementById('printPosterBtn');
  const posterQrImg = document.getElementById('posterQrImg');
  const posterStation = document.getElementById('posterStation');
  const posterUrl = document.getElementById('posterUrl');

  function updateQr() {
    const base = (qrBaseUrl.value || '').trim().replace(/\/+$/, '');
    const station = (qrStation.value || '').trim() || 'Counter 1';
    const target = `${base}/print?station=${encodeURIComponent(station)}`;
    qrTargetUrl.value = target;
    qrImage.src = `/api/qr?url=${encodeURIComponent(target)}&size=10`;
    qrStationBadge.textContent = station;
    downloadQrBtn.href = `/api/qr?url=${encodeURIComponent(target)}&size=14&download=1`;
    posterQrImg.src = `/api/qr?url=${encodeURIComponent(target)}&size=14`;
    posterStation.textContent = station;
    posterUrl.textContent = target;
  }

  qrBaseUrl.addEventListener('input', updateQr);
  qrStation.addEventListener('input', updateQr);

  copyUrlBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(qrTargetUrl.value);
      toast('QR link copied to clipboard');
    } catch (_e) {
      qrTargetUrl.select();
      document.execCommand('copy');
      toast('QR link copied');
    }
  });

  printPosterBtn.addEventListener('click', () => {
    // Dark / Light mode toggle (Admin)
  const adminThemeBtn = document.getElementById('adminThemeBtn');
  function applyAdminTheme(mode) {
    document.documentElement.classList.toggle('dark', mode === 'dark');
    if (adminThemeBtn) adminThemeBtn.textContent = mode === 'dark' ? '☀ Light' : '☾ Dark';
  }
  try { applyAdminTheme(localStorage.getItem('printflow_theme') || 'light'); } catch (_e) {}
  if (adminThemeBtn) {
    adminThemeBtn.addEventListener('click', () => {
      const next = document.documentElement.classList.contains('dark') ? 'light' : 'dark';
      try { localStorage.setItem('printflow_theme', next); } catch (_e) {}
      applyAdminTheme(next);
    });
  }

  // Analytics & Reports (offline CSS bar charts)
  function renderBarChart(containerId, items, formatter) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!items.length) {
      el.innerHTML = '<div class="hint" style="padding:0.5rem 0;">No data yet.</div>';
      return;
    }
    const maxVal = Math.max(1, ...items.map((x) => x.value));
    el.innerHTML = items.map((item) => {
      const pct = Math.max(2, Math.round((item.value / maxVal) * 100));
      return `
        <div class="chart-bar-row">
          <span style="font-weight:700;text-transform:capitalize;">${escapeHtml(item.label)}</span>
          <div class="chart-bar-track"><div class="chart-bar-fill" style="width:${pct}%;"></div></div>
          <strong class="tabular" style="text-align:right;">${escapeHtml(formatter(item.value))}</strong>
        </div>
      `;
    }).join('');
  }

  async function loadAnalytics() {
    try {
      const [repRes, rzRes] = await Promise.all([
        fetch('/api/admin/reports'),
        fetch('/api/payments/razorpay/status'),
      ]);
      if (repRes.ok) {
        const r = await repRes.json();
        document.getElementById('anTotalOrders').textContent = r.total_orders || 0;
        document.getElementById('anTotalPages').textContent = r.total_pages_printed || 0;
        document.getElementById('anRevenue').textContent = `${currency}${Number(r.total_revenue || 0).toFixed(2)}`;
        document.getElementById('anAvgOrder').textContent = `${currency}${Number(r.average_order_value || 0).toFixed(2)}`;

        renderBarChart('anColorChart', [
          { label: 'B&W', value: Number(r.bw_revenue || 0) },
          { label: 'Color', value: Number(r.color_revenue || 0) },
        ], (v) => `${currency}${v.toFixed(2)}`);

        renderBarChart(
          'anStatusChart',
          Object.entries(r.by_status || {}).map(([label, value]) => ({ label, value })),
          (v) => `${v}`,
        );
        renderBarChart(
          'anPaperChart',
          Object.entries(r.by_paper_size || {}).map(([label, value]) => ({ label, value })),
          (v) => `${v}`,
        );
      }
      if (rzRes.ok) {
        const rz = await rzRes.json();
        const rzEl = document.getElementById('anRazorpayStatus');
        if (rzEl) {
          rzEl.textContent = rz.configured
            ? `Razorpay: ${rz.mode.toUpperCase()} ready`
            : 'Razorpay: not configured (.env)';
        }
      }
    } catch (_e) {}
  }
  const anRefreshBtn = document.getElementById('anRefreshBtn');
  if (anRefreshBtn) anRefreshBtn.addEventListener('click', loadAnalytics);

  // Database Backup & Restore
  async function loadBackups() {
    const sel = document.getElementById('backupSelect');
    if (!sel) return;
    try {
      const r = await fetch('/api/storage/backups');
      if (!r.ok) return;
      const d = await r.json();
      sel.innerHTML = (d.backups || []).length
        ? d.backups.map((b) => `<option value="${escapeHtml(b.filename)}">${escapeHtml(b.filename)} (${fmtBytes(b.bytes)})</option>`).join('')
        : '<option value="">No backups yet</option>';
    } catch (_e) {}
  }

  const backupNowBtn = document.getElementById('backupNowBtn');
  if (backupNowBtn) {
    backupNowBtn.addEventListener('click', async () => {
      const r = await fetch('/api/storage/backup', { method: 'POST' });
      const d = await r.json();
      if (r.ok) {
        toast(`Backup created: ${d.backup_file}`);
        loadBackups();
        loadHistory();
      } else {
        toast(d.error || 'Backup failed', 'error');
      }
    });
  }

  const restoreBackupBtn = document.getElementById('restoreBackupBtn');
  if (restoreBackupBtn) {
    restoreBackupBtn.addEventListener('click', async () => {
      const fname = document.getElementById('backupSelect')?.value || '';
      if (!fname) { toast('Select a backup first', 'error'); return; }
      if (!confirm(`Restore database from ${fname}? A safety backup of the current DB will be taken first.`)) return;
      const r = await fetch('/api/storage/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filename: fname }),
      });
      const d = await r.json();
      if (r.ok) {
        toast(`Restored ${d.restored}`);
        loadQueue(); loadHistory(); loadStorage(); loadBackups();
      } else {
        toast(d.error || 'Restore failed', 'error');
      }
    });
  }

  // Coupon / Promo Code Manager
  async function loadCoupons() {
    const body = document.getElementById('couponsBody');
    if (!body) return;
    try {
      const r = await fetch('/api/coupons');
      if (!r.ok) return;
      const d = await r.json();
      body.innerHTML = (d.coupons || []).length
        ? d.coupons.map((c) => `
          <tr>
            <td><span class="token-chip">${escapeHtml(c.code)}</span></td>
            <td>${c.discount_percent > 0 ? c.discount_percent + '%' : ''}${c.discount_percent > 0 && c.discount_fixed > 0 ? ' + ' : ''}${c.discount_fixed > 0 ? currency + c.discount_fixed : ''}</td>
            <td class="tabular">${c.usage_count || 0}</td>
            <td><button type="button" class="btn btn-danger btn-sm del-coupon-btn" data-code="${escapeHtml(c.code)}">Delete</button></td>
          </tr>`).join('')
        : '<tr><td colspan="4" class="hint" style="padding:0.9rem;text-align:center;">No coupons yet.</td></tr>';
      body.querySelectorAll('.del-coupon-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          await fetch(`/api/coupons/${encodeURIComponent(btn.dataset.code)}`, { method: 'DELETE' });
          toast(`Deleted coupon ${btn.dataset.code}`);
          loadCoupons();
        });
      });
    } catch (_e) {}
  }

  const addCouponBtn = document.getElementById('addCouponBtn');
  if (addCouponBtn) {
    addCouponBtn.addEventListener('click', async () => {
      const code = (document.getElementById('couponCodeInput')?.value || '').trim().toUpperCase();
      const pct = Number(document.getElementById('couponPctInput')?.value || 0);
      const fixed = Number(document.getElementById('couponFixedInput')?.value || 0);
      const r = await fetch('/api/coupons', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code, discount_percent: pct, discount_fixed: fixed }),
      });
      const d = await r.json();
      if (r.ok) {
        document.getElementById('couponCodeInput').value = '';
        toast(`Saved coupon ${d.code}`);
        loadCoupons();
      } else {
        toast(d.error || 'Could not save coupon', 'error');
      }
    });
  }

  // Real-time Server-Sent Events (SSE) auto-push for instant queue refresh
  if (typeof EventSource !== 'undefined') {
    let lastSseSig = null;
    try {
      const es = new EventSource('/api/events');
      es.onmessage = (ev) => {
        try {
          const d = JSON.parse(ev.data);
          const sig = `${d.total}:${d.queued}:${d.printing}:${d.ready}:${d.paid}`;
          if (lastSseSig !== null && sig !== lastSseSig) {
            loadQueue();
          }
          lastSseSig = sig;
        } catch (_e) {}
      };
    } catch (_e) {}
  }

  updateQr();
    window.print();
  });

  // Pricing Simulator & Settings
  const settingsForm = document.getElementById('settingsForm');
  function numVal(id, fallback = 0) {
    const n = parseFloat(document.getElementById(id).value);
    return Number.isFinite(n) ? n : fallback;
  }

  function updatePriceSimulator() {
    const cur = (document.getElementById('setCurrency').value || '₹').trim() || '₹';
    document.querySelectorAll('.cur-sym').forEach((el) => { el.textContent = cur; });

    const bwS = numVal('setBwSingle');
    const bwD = numVal('setBwDuplex');
    const colS = numVal('setColorSingle');
    const staple = numVal('setStaple');
    const spiral = numVal('setSpiral');
    const a3 = numVal('setA3Mult', 2);

    document.getElementById('sim1Bw').textContent = `${cur}${bwS.toFixed(2)}`;
    document.getElementById('sim10Bw').textContent = `${cur}${(bwS * 10).toFixed(2)}`;
    document.getElementById('sim10BwDup').textContent = `${cur}${(bwD * 5).toFixed(2)}`;
    document.getElementById('sim5Col').textContent = `${cur}${(colS * 5).toFixed(2)}`;
    document.getElementById('sim10Staple').textContent = `${cur}${(bwS * 10 + staple).toFixed(2)}`;
    document.getElementById('sim20Spiral').textContent = `${cur}${(bwS * 20 + spiral).toFixed(2)}`;
    document.getElementById('sim2A3').textContent = `${cur}${(colS * 2 * a3).toFixed(2)}`;
  }

  settingsForm.querySelectorAll('input').forEach((inp) => {
    inp.addEventListener('input', updatePriceSimulator);
  });

  settingsForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const payload = {};
    new FormData(settingsForm).forEach((v, k) => { payload[k] = v; });

    try {
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        toast(data.error || 'Could not save settings', 'error');
        return;
      }
      currency = data.currency || currency;
      document.getElementById('sbShopName').textContent = data.shop_name;
      document.getElementById('posterShopName').textContent = data.shop_name;
      updatePriceSimulator();
      loadQueue();
      toast('All pricing & shop settings saved');
    } catch (_e) {
      toast('Network error saving settings', 'error');
    }
  });

  // Printer setup
  const selectedPrinter = document.getElementById('selectedPrinter');
  const autoPrintToggle = document.getElementById('autoPrintToggle');
  const savePrinterBtn = document.getElementById('savePrinterBtn');
  const refreshPrintersBtn = document.getElementById('refreshPrintersBtn');
  const printerEngineBadge = document.getElementById('printerEngineBadge');
  const autoPrintPill = document.getElementById('autoPrintPill');
  const printerHealthPill = document.getElementById('printerHealthPill');
  const soundToggleBtn = document.getElementById('soundToggleBtn');
  const pauseQueueBtn = document.getElementById('pauseQueueBtn');
  let queuePaused = false;
  let knownJobTokens = null;
  let knownErrorTokens = new Set();
  let soundEnabled = true;
  try {
    const savedSound = localStorage.getItem('printflow_sound');
    if (savedSound === '0') soundEnabled = false;
  } catch (_e) {}

  function updateSoundBtn() {
    if (!soundToggleBtn) return;
    soundToggleBtn.textContent = soundEnabled ? 'Alerts: ON' : 'Alerts: OFF';
    soundToggleBtn.style.color = soundEnabled ? '#166534' : '#64748b';
    soundToggleBtn.style.background = soundEnabled ? '#f0fdf4' : '';
    soundToggleBtn.style.borderColor = soundEnabled ? '#86efac' : '';
  }

  function playAlertTone(kind = 'new') {
    if (!soundEnabled) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = kind === 'error' ? 'sawtooth' : 'sine';
      osc.frequency.setValueAtTime(kind === 'error' ? 280 : 660, ctx.currentTime);
      if (kind === 'new') {
        osc.frequency.setValueAtTime(880, ctx.currentTime + 0.09);
      }
      gain.gain.setValueAtTime(0.08, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + (kind === 'error' ? 0.35 : 0.25));
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + (kind === 'error' ? 0.36 : 0.26));
    } catch (_e) {}
  }

  function updateHealthPill(health) {
    if (!printerHealthPill || !health) return;
    const label = health.label || 'Unknown';
    printerHealthPill.textContent = `Printer: ${label}`;
    if (health.state === 'online') {
      printerHealthPill.style.background = '#f0fdf4';
      printerHealthPill.style.borderColor = '#86efac';
      printerHealthPill.style.color = '#166534';
    } else if (health.state === 'busy') {
      printerHealthPill.style.background = '#eff6ff';
      printerHealthPill.style.borderColor = '#93c5fd';
      printerHealthPill.style.color = '#1d4ed8';
    } else if (health.state === 'warning') {
      printerHealthPill.style.background = '#fffbeb';
      printerHealthPill.style.borderColor = '#fcd34d';
      printerHealthPill.style.color = '#92400e';
    } else {
      printerHealthPill.style.background = '#fef2f2';
      printerHealthPill.style.borderColor = '#fca5a5';
      printerHealthPill.style.color = '#991b1b';
    }
  }

  updateSoundBtn();
  if (soundToggleBtn) {
    soundToggleBtn.addEventListener('click', () => {
      soundEnabled = !soundEnabled;
      try { localStorage.setItem('printflow_sound', soundEnabled ? '1' : '0'); } catch (_e) {}
      updateSoundBtn();
      if (soundEnabled) playAlertTone('new');
      toast(soundEnabled ? 'Sound alerts enabled' : 'Sound alerts muted');
    });
  }

  function updatePauseBtn(paused) {
    queuePaused = Boolean(paused);
    if (!pauseQueueBtn) return;
    pauseQueueBtn.textContent = queuePaused ? 'Resume Queue' : 'Pause Queue';
    pauseQueueBtn.style.borderColor = queuePaused ? '#f59e0b' : '';
    pauseQueueBtn.style.color = queuePaused ? '#92400e' : '';
    pauseQueueBtn.style.background = queuePaused ? '#fffbeb' : '';
  }

  if (pauseQueueBtn) {
    pauseQueueBtn.addEventListener('click', async () => {
      try {
        const res = await fetch('/api/queue/pause', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ paused: !queuePaused }),
        });
        if (!res.ok) {
          toast('Could not toggle queue pause', 'error');
          return;
        }
        const data = await res.json();
        updatePauseBtn(data.queue_paused);
        toast(data.queue_paused ? 'Queue paused' : 'Queue resumed');
        loadQueue();
      } catch (_e) {
        toast('Network error toggling pause', 'error');
      }
    });
  }

  function updateAutoPrintPill(isOn) {
    if (!autoPrintPill) return;
    autoPrintPill.textContent = isOn ? 'Auto-Print: ON' : 'Auto-Print: OFF';
    autoPrintPill.style.borderColor = isOn ? '#86efac' : '#fca5a5';
    autoPrintPill.style.color = isOn ? '#166534' : '#991b1b';
    autoPrintPill.style.background = isOn ? '#f0fdf4' : '#fef2f2';
  }

  async function loadPrinters() {
    try {
      const res = await fetch('/api/printers');
      if (!res.ok) return;
      const data = await res.json();
      const defaultLabel = data.default_printer ? `System Default (${data.default_printer})` : 'System Default Printer';
      selectedPrinter.innerHTML = `<option value="">${escapeHtml(defaultLabel)}</option>` +
        (data.printers || []).map((p) => `<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join('');
      selectedPrinter.value = data.selected_printer || '';
      autoPrintToggle.checked = Boolean(data.auto_print);
      const openOutputToggle = document.getElementById('openOutputToggle');
      if (openOutputToggle) openOutputToggle.checked = Boolean(data.open_output_after_print);
      updateAutoPrintPill(Boolean(data.auto_print));
      updatePauseBtn(Boolean(data.queue_paused));
      if (data.health) updateHealthPill(data.health);
      const shopOpenToggle = document.getElementById('shopOpenToggle');
      const shopClosedMsg = document.getElementById('shopClosedMessage');
      if (shopOpenToggle) shopOpenToggle.checked = Boolean(data.shop_open);
      if (shopClosedMsg && data.shop_closed_message !== undefined) shopClosedMsg.value = data.shop_closed_message;
      const printModeSel = document.getElementById('printMode');
      if (printModeSel) printModeSel.value = data.print_mode || 'server';
      const agentHint = document.getElementById('agentStatusHint');
      if (agentHint && data.print_mode === 'agent') {
        agentHint.innerHTML = data.agent_last_seen
          ? `Remote agent <strong>${escapeHtml(data.agent_name || 'Print Station')}</strong> last seen ${escapeHtml(new Date(data.agent_last_seen).toLocaleTimeString())}.`
          : 'Waiting for remote agent to connect via <code>python print_agent.py --server …</code>';
      }
      printerEngineBadge.textContent = data.sumatra_installed
        ? 'SumatraPDF (Silent)'
        : data.qt_pdf_available
          ? 'QtPdf Direct Print (Silent)'
          : 'No Silent Engine';
      const engBanner = document.getElementById('engineWarningBanner');
      const engText = document.getElementById('engineWarningText');
      if (engBanner && engText) {
        if (data.print_engine_ready === false && data.print_engine_warning) {
          engText.textContent = data.print_engine_warning;
          engBanner.style.display = 'block';
        } else {
          engBanner.style.display = 'none';
        }
      }
    } catch (_e) {
      printerEngineBadge.textContent = 'Unavailable';
    }
  }

  savePrinterBtn.addEventListener('click', async () => {
    try {
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          selected_printer: selectedPrinter.value,
          print_mode: document.getElementById('printMode')?.value || 'server',
          auto_print: autoPrintToggle.checked ? '1' : '0',
          open_output_after_print: document.getElementById('openOutputToggle')?.checked ? '1' : '0',
          est_base_seconds: document.getElementById('estBaseSeconds').value,
          est_seconds_per_sheet: document.getElementById('estSecondsPerSheet').value,
        }),
      });
      if (!res.ok) {
        toast('Could not save printer settings', 'error');
        return;
      }
      updateAutoPrintPill(autoPrintToggle.checked);
      toast(`Saved · Auto-print ${autoPrintToggle.checked ? 'ON' : 'OFF'}`);
      loadQueue();
    } catch (_e) {
      toast('Network error saving printer', 'error');
    }
  });

  refreshPrintersBtn.addEventListener('click', async () => {
    await loadPrinters();
    toast('Printers refreshed');
  });

  // Queue
  const queueBody = document.getElementById('queueBody');
  const queueSearch = document.getElementById('queueSearch');
  const refreshBtn = document.getElementById('refreshBtn');
  let currentStatus = 'all';

  document.querySelectorAll('#statusTabs .tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('#statusTabs .tab-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      currentStatus = btn.dataset.status;
      loadQueue();
    });
  });

  queueSearch.addEventListener('input', loadQueue);
  refreshBtn.addEventListener('click', () => {
    loadQueue();
    toast('Queue refreshed');
  });

  function sidesShort(s) {
    if (s === 'duplex-long') return 'Duplex-L';
    if (s === 'duplex-short') return 'Duplex-S';
    return 'Single';
  }

  async function loadQueue() {
    const params = new URLSearchParams();
    if (currentStatus && currentStatus !== 'all') params.set('status', currentStatus);
    if (queueSearch.value.trim()) params.set('q', queueSearch.value.trim());

    try {
      const res = await fetch(`/api/jobs?${params.toString()}`);
      if (!res.ok) return;
      const data = await res.json();

      document.getElementById('statQueued').textContent = data.counts.queued || 0;
      document.getElementById('statPrinting').textContent = data.counts.printing || 0;
      document.getElementById('statReady').textContent = data.counts.ready || 0;
      document.getElementById('statRevenue').textContent = `${currency}${Number(data.revenue || 0).toFixed(2)}`;
      document.getElementById('sbQueueBadge').textContent = (data.counts.queued || 0) + (data.counts.printing || 0);
      updatePauseBtn(Boolean(data.queue_paused));
      if (data.printer_health) updateHealthPill(data.printer_health);

      // Detect new incoming jobs and newly failed jobs for sound alerts (only on unfiltered view)
      if (!currentStatus || currentStatus === 'all') {
        const currentTokens = new Set((data.jobs || []).map((j) => j.token));
        const currentErrors = new Set((data.jobs || []).filter((j) => j.print_error).map((j) => j.token));
        if (knownJobTokens !== null) {
          let newFound = 0;
          currentTokens.forEach((t) => { if (!knownJobTokens.has(t)) newFound += 1; });
          let errFound = 0;
          currentErrors.forEach((t) => { if (!knownErrorTokens.has(t)) errFound += 1; });
          if (errFound > 0) {
            playAlertTone('error');
            toast(`${errFound} print job error(s) — check queue`, 'error');
          } else if (newFound > 0) {
            playAlertTone('new');
            toast(`${newFound} new print job(s) received`);
          }
        }
        knownJobTokens = currentTokens;
        knownErrorTokens = currentErrors;
      }

      const banner = document.getElementById('activePrinterBanner');
      if (data.queue_paused) {
        banner.style.display = 'flex';
        banner.style.background = '#fffbeb';
        banner.style.borderColor = '#fde68a';
        banner.style.color = '#92400e';
        document.getElementById('activePrinterText').textContent = 'Queue is PAUSED — no new jobs will start until resumed.';
        document.getElementById('activePrinterEta').textContent = '';
      } else if (data.active_job) {
        banner.style.display = 'flex';
        banner.style.background = '';
        banner.style.borderColor = '';
        banner.style.color = '';
        document.getElementById('activePrinterText').textContent = `Printer busy: printing ${data.active_job.token} (${data.active_job.customer_name})`;
        document.getElementById('activePrinterEta').textContent = data.active_job.eta_label ? `~${data.active_job.eta_label} remaining` : '';
      } else {
        banner.style.display = 'none';
      }

      if (!data.jobs.length) {
        queueBody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-soft);padding:2.4rem;">No print jobs match this view.</td></tr>';
        return;
      }

      queueBody.innerHTML = data.jobs.map((job) => `
        <tr>
          <td>
            <span class="token-chip">${escapeHtml(job.token)}</span>
            ${job.priority > 0 ? '<span class="badge badge-printing" style="margin-left:0.25rem;">URGENT</span>' : ''}
            <div class="hint">${escapeHtml(job.station)}</div>
          </td>
          <td>
            <div style="font-weight:700;">${escapeHtml(job.customer_name)}</div>
            <div class="hint">${escapeHtml(job.customer_phone || job.customer_email || '—')}</div>
            ${job.notes ? `<div class="hint" style="color:var(--warning);margin-top:0.15rem;">Note: ${escapeHtml(job.notes)}</div>` : ''}
          </td>
          <td>
            <div style="font-weight:600;max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${escapeHtml(job.original_filename)}">${escapeHtml(job.original_filename)}</div>
            <div class="hint">${job.selected_pages}/${job.total_pages} pages (${escapeHtml(job.page_range)})</div>
          </td>
          <td>
            <div>${job.color_mode === 'color' ? 'Color' : 'B&W'} · ${job.copies}× · ${escapeHtml(job.paper_size)}</div>
            <div class="hint">${sidesShort(job.sides)} · ${escapeHtml(job.orientation)}${job.finishing !== 'none' ? ' · ' + escapeHtml(job.finishing) : ''}</div>
          </td>
          <td class="tabular" style="font-weight:700;">
            ${currency}${Number(job.estimated_cost).toFixed(2)}
            <div class="hint" style="margin-top:0.15rem;color:${job.payment_status === 'paid' ? 'var(--success)' : 'var(--warning)'};font-weight:700;text-transform:uppercase;">${escapeHtml(job.payment_status || 'unpaid')}</div>
          </td>
          <td>
            <span class="badge badge-${escapeHtml(job.status)}">${escapeHtml(job.status)}</span>
            ${job.status === 'queued' && job.queue_position ? `<div class="hint" style="color:var(--warning);font-weight:700;margin-top:0.2rem;">#${job.queue_position} · ~${escapeHtml(job.eta_label)}</div>` : ''}
            ${job.status === 'printing' && job.eta_label ? `<div class="hint" style="color:var(--info);font-weight:700;margin-top:0.2rem;">~${escapeHtml(job.eta_label)} left</div>` : ''}
            ${job.printed_to ? `<div class="hint" style="margin-top:0.15rem;" title="${escapeHtml(job.print_method || '')}">→ ${escapeHtml(job.printed_to)}</div>` : ''}
            ${job.print_error ? `<div class="hint" style="color:var(--danger);font-weight:600;margin-top:0.15rem;max-width:190px;" title="${escapeHtml(job.print_error)}">⚠ ${escapeHtml(job.print_error.slice(0, 60))}${job.print_error.length > 60 ? '…' : ''}</div>` : ''}
            <div style="margin-top:0.32rem;">
              <select class="status-select" data-token="${escapeHtml(job.token)}" style="padding:0.25rem 0.42rem;font-size:0.77rem;">
                ${['queued', 'printing', 'ready', 'completed', 'cancelled']
                  .map((s) => `<option value="${s}" ${job.status === s ? 'selected' : ''}>${s[0].toUpperCase() + s.slice(1)}</option>`)
                  .join('')}
              </select>
            </div>
          </td>
          <td>
            <div class="job-actions">
              <button type="button" class="btn btn-primary btn-sm print-now-btn" data-token="${escapeHtml(job.token)}">Print</button>
              ${job.payment_status !== 'paid' && job.status !== 'cancelled' ? `<button type="button" class="btn btn-secondary btn-sm mark-paid-btn" data-token="${escapeHtml(job.token)}" style="border-color:#86efac;color:#166534;background:#f0fdf4;">Mark Paid</button>` : ''}
              ${job.print_error ? `<button type="button" class="btn btn-secondary btn-sm retry-job-btn" data-token="${escapeHtml(job.token)}">Retry</button>` : ''}
              ${job.status === 'queued' ? `<button type="button" class="btn btn-secondary btn-sm priority-job-btn" data-token="${escapeHtml(job.token)}" title="Bump to front of queue">↑ First</button>` : ''}
              ${['ready', 'completed', 'cancelled'].includes(job.status) ? `<button type="button" class="btn btn-secondary btn-sm reprint-job-btn" data-token="${escapeHtml(job.token)}" title="Clone &amp; reprint this job">Reprint</button>` : ''}
              ${job.output_url ? `<a class="btn btn-secondary btn-sm" href="${escapeHtml(job.output_url)}?download=1" title="Download saved printer output PDF">Output</a>` : ''}
              <button type="button" class="btn btn-secondary btn-sm preview-job-btn" data-url="${escapeHtml(job.preview_url)}" data-dl="${escapeHtml(job.download_url)}" data-title="${escapeHtml(job.token + ' — ' + job.original_filename)}">Preview</button>
              <a class="btn btn-secondary btn-sm" href="${escapeHtml(job.download_url)}">PDF</a>
              <button type="button" class="btn btn-danger btn-sm delete-job-btn" data-token="${escapeHtml(job.token)}">Delete</button>
            </div>
          </td>
        </tr>
      `).join('');

      queueBody.querySelectorAll('.status-select').forEach((sel) => {
        sel.addEventListener('change', async () => {
          await fetch(`/api/jobs/${encodeURIComponent(sel.dataset.token)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status: sel.value }),
          });
          toast(`${sel.dataset.token} marked ${sel.value}`);
          loadQueue();
        });
      });

      queueBody.querySelectorAll('.print-now-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const tok = btn.dataset.token;
          btn.disabled = true;
          btn.textContent = 'Sending…';
          try {
            const r = await fetch(`/api/jobs/${encodeURIComponent(tok)}/print`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ printer: selectedPrinter.value }),
            });
            const d = await r.json();
            if (!r.ok) {
              if (d.fallback === 'browser_print' && d.preview_url) {
                adminPreviewTitle.textContent = `${tok} — Print Dialog`;
                adminPreviewFrame.src = d.preview_url;
                adminDownloadPdf.href = `${d.preview_url}?download=1`;
                adminPreviewModal.classList.add('open');
                toast(d.error || 'Opened browser print preview', 'error');
              } else {
                toast(d.error || 'Print trigger failed', 'error');
              }
            } else {
              toast(`Sent ${tok} to ${d.print_dispatch.printer}`);
              loadQueue();
            }
          } catch (_e) {
            toast('Network error sending print', 'error');
          } finally {
            btn.disabled = false;
            btn.textContent = 'Print';
          }
        });
      });

      queueBody.querySelectorAll('.preview-job-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          adminPreviewTitle.textContent = btn.dataset.title;
          adminPreviewFrame.src = btn.dataset.url;
          adminDownloadPdf.href = btn.dataset.dl;
          adminPreviewModal.classList.add('open');
        });
      });

      queueBody.querySelectorAll('.delete-job-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          if (!confirm(`Delete print job ${btn.dataset.token}?`)) return;
          await fetch(`/api/jobs/${encodeURIComponent(btn.dataset.token)}`, { method: 'DELETE' });
          toast(`Deleted ${btn.dataset.token}`);
          loadQueue();
        });
      });

      queueBody.querySelectorAll('.retry-job-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const tok = btn.dataset.token;
          const r = await fetch(`/api/jobs/${encodeURIComponent(tok)}/retry`, { method: 'POST' });
          if (r.ok) {
            toast(`Retrying ${tok}`);
            loadQueue();
          } else {
            toast('Could not retry job', 'error');
          }
        });
      });

      queueBody.querySelectorAll('.priority-job-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const tok = btn.dataset.token;
          const r = await fetch(`/api/jobs/${encodeURIComponent(tok)}/priority`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({}),
          });
          if (r.ok) {
            toast(`${tok} bumped to front of queue`);
            loadQueue();
          }
        });
      });

      queueBody.querySelectorAll('.reprint-job-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const tok = btn.dataset.token;
          const r = await fetch(`/api/jobs/${encodeURIComponent(tok)}/reprint`, { method: 'POST' });
          const d = await r.json();
          if (r.ok) {
            toast(`Reprint queued as ${d.job.token}`);
            loadQueue();
          } else {
            toast(d.error || 'Could not reprint job', 'error');
          }
        });
      });

      queueBody.querySelectorAll('.mark-paid-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const tok = btn.dataset.token;
          const r = await fetch(`/api/jobs/${encodeURIComponent(tok)}/mark-paid`, { method: 'POST' });
          if (r.ok) {
            toast(`${tok} marked PAID — print automation notified`);
            loadQueue();
          } else {
            toast('Could not mark paid', 'error');
          }
        });
      });
    } catch (_e) {}
  }

  // Modal
  const adminPreviewModal = document.getElementById('adminPreviewModal');
  const adminPreviewTitle = document.getElementById('adminPreviewTitle');
  const adminPreviewFrame = document.getElementById('adminPreviewFrame');
  const adminDownloadPdf = document.getElementById('adminDownloadPdf');
  const adminPrintPdfBtn = document.getElementById('adminPrintPdfBtn');
  const adminCloseModalBtn = document.getElementById('adminCloseModalBtn');

  adminCloseModalBtn.addEventListener('click', () => {
    adminPreviewModal.classList.remove('open');
    adminPreviewFrame.src = '';
  });
  adminPreviewModal.addEventListener('click', (e) => {
    if (e.target === adminPreviewModal) {
      adminPreviewModal.classList.remove('open');
      adminPreviewFrame.src = '';
    }
  });
  adminPrintPdfBtn.addEventListener('click', () => {
    if (adminPreviewFrame.contentWindow) {
      adminPreviewFrame.contentWindow.focus();
      adminPreviewFrame.contentWindow.print();
    }
  });

  // UPI Payment & Hold-until-Paid Settings
  const saveUpiBtn = document.getElementById('saveUpiBtn');
  if (saveUpiBtn) {
    saveUpiBtn.addEventListener('click', async () => {
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          upi_id: (document.getElementById('upiIdInput')?.value || '').trim(),
          upi_name: (document.getElementById('upiNameInput')?.value || '').trim(),
          require_payment_before_print: document.getElementById('requirePayToggle')?.checked ? '1' : '0',
        }),
      });
      if (res.ok) toast('UPI payment settings saved');
      else toast('Could not save UPI settings', 'error');
    });
  }

  // Shop Open / Closed Toggle
  const saveShopStatusBtn = document.getElementById('saveShopStatusBtn');
  if (saveShopStatusBtn) {
    saveShopStatusBtn.addEventListener('click', async () => {
      const open = document.getElementById('shopOpenToggle').checked;
      const msg = (document.getElementById('shopClosedMessage').value || '').trim();
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          shop_open: open ? '1' : '0',
          shop_closed_message: msg || 'We are currently closed. Please check back shortly.',
        }),
      });
      if (res.ok) {
        toast(open ? 'Shop is now OPEN for orders' : 'Shop is now CLOSED to new orders');
      } else {
        toast('Could not update shop status', 'error');
      }
    });
  }

  // Admin PIN security
  const savePinBtn = document.getElementById('savePinBtn');
  const disablePinBtn = document.getElementById('disablePinBtn');
  const newAdminPin = document.getElementById('newAdminPin');
  const pinStatusBadge = document.getElementById('pinStatusBadge');

  if (savePinBtn) {
    savePinBtn.addEventListener('click', async () => {
      const pin = (newAdminPin.value || '').trim();
      if (pin.length < 4) {
        toast('PIN must be at least 4 characters', 'error');
        return;
      }
      const res = await fetch('/api/admin/pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin }),
      });
      const d = await res.json();
      if (!res.ok) {
        toast(d.error || 'Could not save PIN', 'error');
        return;
      }
      newAdminPin.value = '';
      if (pinStatusBadge) {
        pinStatusBadge.textContent = 'PIN Enabled';
        pinStatusBadge.className = 'badge badge-ready';
      }
      toast('Admin PIN enabled — reload to see Lock button');
    });
  }

  if (disablePinBtn) {
    disablePinBtn.addEventListener('click', async () => {
      if (!confirm('Disable Admin PIN protection?')) return;
      const res = await fetch('/api/admin/pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin: '' }),
      });
      if (res.ok) {
        if (pinStatusBadge) {
          pinStatusBadge.textContent = 'No PIN';
          pinStatusBadge.className = 'badge badge-queued';
        }
        toast('Admin PIN disabled');
      }
    });
  }

  // History & Storage Manager
  function fmtBytes(b) {
    const n = Number(b || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / 1048576).toFixed(2)} MB`;
  }

  async function loadStorage() {
    try {
      const res = await fetch('/api/storage');
      if (!res.ok) return;
      const s = await res.json();
      document.getElementById('stUploadsSize').textContent = fmtBytes(s.uploads.bytes);
      document.getElementById('stUploadsCount').textContent = `${s.uploads.files} file(s)`;
      document.getElementById('stPrintedSize').textContent = fmtBytes(s.printed_output.bytes);
      document.getElementById('stPrintedCount').textContent = `${s.printed_output.files} file(s)`;
      document.getElementById('stTotalSize').textContent = fmtBytes(s.total_bytes);
      document.getElementById('stJobsSummary').textContent = `${s.active_jobs} active · ${s.finished_jobs} finished`;
      document.getElementById('retentionHours').value = s.retention_hours;
    } catch (_e) {}
  }

  async function loadHistory() {
    const body = document.getElementById('historyBody');
    const q = (document.getElementById('historySearch')?.value || '').trim();
    try {
      const res = await fetch(`/api/history${q ? '?q=' + encodeURIComponent(q) : ''}`);
      if (!res.ok) return;
      const data = await res.json();
      if (!data.logs.length) {
        body.innerHTML = '<tr><td colspan="5" style="text-align:center;color:var(--text-soft);padding:2rem;">No print history logs yet.</td></tr>';
        return;
      }
      body.innerHTML = data.logs.map((l) => {
        const dt = new Date(l.created_at);
        const ts = isNaN(dt.getTime()) ? l.created_at : dt.toLocaleString();
        return `
          <tr>
            <td class="hint" style="white-space:nowrap;">${escapeHtml(ts)}</td>
            <td><span class="token-chip">${escapeHtml(l.token)}</span></td>
            <td><span class="badge badge-${l.event === 'completed' ? 'ready' : l.event === 'failed' ? 'cancelled' : 'printing'}">${escapeHtml(l.event)}</span></td>
            <td class="hint">${escapeHtml(l.printer || '—')}${l.method ? ' · ' + escapeHtml(l.method) : ''}</td>
            <td>${escapeHtml(l.detail)}</td>
          </tr>
        `;
      }).join('');
    } catch (_e) {}
  }

  const historySearch = document.getElementById('historySearch');
  if (historySearch) historySearch.addEventListener('input', loadHistory);

  const saveRetentionBtn = document.getElementById('saveRetentionBtn');
  if (saveRetentionBtn) {
    saveRetentionBtn.addEventListener('click', async () => {
      const hrs = document.getElementById('retentionHours').value;
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ retention_hours: hrs }),
      });
      if (res.ok) toast(`Auto-cleanup retention saved (${hrs} hrs)`);
      else toast('Could not save retention', 'error');
    });
  }

  const cleanupOldBtn = document.getElementById('cleanupOldBtn');
  if (cleanupOldBtn) {
    cleanupOldBtn.addEventListener('click', async () => {
      const res = await fetch('/api/storage/cleanup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clear_finished: false }),
      });
      if (res.ok) {
        const d = await res.json();
        toast(`Cleaned ${d.cleanup.removed_files} file(s), freed ${fmtBytes(d.cleanup.freed_bytes)}`);
        loadStorage();
        loadHistory();
        loadQueue();
      }
    });
  }

  const clearFinishedBtn = document.getElementById('clearFinishedBtn');
  if (clearFinishedBtn) {
    clearFinishedBtn.addEventListener('click', async () => {
      if (!confirm('Delete all completed and cancelled jobs and their files?')) return;
      const res = await fetch('/api/storage/cleanup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clear_finished: true }),
      });
      if (res.ok) {
        const d = await res.json();
        toast(`Cleared ${d.cleanup.removed_jobs} job(s), freed ${fmtBytes(d.cleanup.freed_bytes)}`);
        loadStorage();
        loadHistory();
        loadQueue();
      }
    });
  }

  // Dark / Light mode toggle (Admin)
  const adminThemeBtn = document.getElementById('adminThemeBtn');
  function applyAdminTheme(mode) {
    document.documentElement.classList.toggle('dark', mode === 'dark');
    if (adminThemeBtn) adminThemeBtn.textContent = mode === 'dark' ? '☀ Light' : '☾ Dark';
  }
  try { applyAdminTheme(localStorage.getItem('printflow_theme') || 'light'); } catch (_e) {}
  if (adminThemeBtn) {
    adminThemeBtn.addEventListener('click', () => {
      const next = document.documentElement.classList.contains('dark') ? 'light' : 'dark';
      try { localStorage.setItem('printflow_theme', next); } catch (_e) {}
      applyAdminTheme(next);
    });
  }

  // Analytics & Reports (offline CSS bar charts)
  function renderBarChart(containerId, items, formatter) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!items.length) {
      el.innerHTML = '<div class="hint" style="padding:0.5rem 0;">No data yet.</div>';
      return;
    }
    const maxVal = Math.max(1, ...items.map((x) => x.value));
    el.innerHTML = items.map((item) => {
      const pct = Math.max(2, Math.round((item.value / maxVal) * 100));
      return `
        <div class="chart-bar-row">
          <span style="font-weight:700;text-transform:capitalize;">${escapeHtml(item.label)}</span>
          <div class="chart-bar-track"><div class="chart-bar-fill" style="width:${pct}%;"></div></div>
          <strong class="tabular" style="text-align:right;">${escapeHtml(formatter(item.value))}</strong>
        </div>
      `;
    }).join('');
  }

  async function loadAnalytics() {
    try {
      const [repRes, rzRes] = await Promise.all([
        fetch('/api/admin/reports'),
        fetch('/api/payments/razorpay/status'),
      ]);
      if (repRes.ok) {
        const r = await repRes.json();
        document.getElementById('anTotalOrders').textContent = r.total_orders || 0;
        document.getElementById('anTotalPages').textContent = r.total_pages_printed || 0;
        document.getElementById('anRevenue').textContent = `${currency}${Number(r.total_revenue || 0).toFixed(2)}`;
        document.getElementById('anAvgOrder').textContent = `${currency}${Number(r.average_order_value || 0).toFixed(2)}`;

        renderBarChart('anColorChart', [
          { label: 'B&W', value: Number(r.bw_revenue || 0) },
          { label: 'Color', value: Number(r.color_revenue || 0) },
        ], (v) => `${currency}${v.toFixed(2)}`);

        renderBarChart(
          'anStatusChart',
          Object.entries(r.by_status || {}).map(([label, value]) => ({ label, value })),
          (v) => `${v}`,
        );
        renderBarChart(
          'anPaperChart',
          Object.entries(r.by_paper_size || {}).map(([label, value]) => ({ label, value })),
          (v) => `${v}`,
        );
      }
      if (rzRes.ok) {
        const rz = await rzRes.json();
        const rzEl = document.getElementById('anRazorpayStatus');
        if (rzEl) {
          rzEl.textContent = rz.configured
            ? `Razorpay: ${rz.mode.toUpperCase()} ready`
            : 'Razorpay: not configured (.env)';
        }
      }
    } catch (_e) {}
  }
  const anRefreshBtn = document.getElementById('anRefreshBtn');
  if (anRefreshBtn) anRefreshBtn.addEventListener('click', loadAnalytics);

  // Database Backup & Restore
  async function loadBackups() {
    const sel = document.getElementById('backupSelect');
    if (!sel) return;
    try {
      const r = await fetch('/api/storage/backups');
      if (!r.ok) return;
      const d = await r.json();
      sel.innerHTML = (d.backups || []).length
        ? d.backups.map((b) => `<option value="${escapeHtml(b.filename)}">${escapeHtml(b.filename)} (${fmtBytes(b.bytes)})</option>`).join('')
        : '<option value="">No backups yet</option>';
    } catch (_e) {}
  }

  const backupNowBtn = document.getElementById('backupNowBtn');
  if (backupNowBtn) {
    backupNowBtn.addEventListener('click', async () => {
      const r = await fetch('/api/storage/backup', { method: 'POST' });
      const d = await r.json();
      if (r.ok) {
        toast(`Backup created: ${d.backup_file}`);
        loadBackups();
        loadHistory();
      } else {
        toast(d.error || 'Backup failed', 'error');
      }
    });
  }

  const restoreBackupBtn = document.getElementById('restoreBackupBtn');
  if (restoreBackupBtn) {
    restoreBackupBtn.addEventListener('click', async () => {
      const fname = document.getElementById('backupSelect')?.value || '';
      if (!fname) { toast('Select a backup first', 'error'); return; }
      if (!confirm(`Restore database from ${fname}? A safety backup of the current DB will be taken first.`)) return;
      const r = await fetch('/api/storage/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filename: fname }),
      });
      const d = await r.json();
      if (r.ok) {
        toast(`Restored ${d.restored}`);
        loadQueue(); loadHistory(); loadStorage(); loadBackups();
      } else {
        toast(d.error || 'Restore failed', 'error');
      }
    });
  }

  // Coupon / Promo Code Manager
  async function loadCoupons() {
    const body = document.getElementById('couponsBody');
    if (!body) return;
    try {
      const r = await fetch('/api/coupons');
      if (!r.ok) return;
      const d = await r.json();
      body.innerHTML = (d.coupons || []).length
        ? d.coupons.map((c) => `
          <tr>
            <td><span class="token-chip">${escapeHtml(c.code)}</span></td>
            <td>${c.discount_percent > 0 ? c.discount_percent + '%' : ''}${c.discount_percent > 0 && c.discount_fixed > 0 ? ' + ' : ''}${c.discount_fixed > 0 ? currency + c.discount_fixed : ''}</td>
            <td class="tabular">${c.usage_count || 0}</td>
            <td><button type="button" class="btn btn-danger btn-sm del-coupon-btn" data-code="${escapeHtml(c.code)}">Delete</button></td>
          </tr>`).join('')
        : '<tr><td colspan="4" class="hint" style="padding:0.9rem;text-align:center;">No coupons yet.</td></tr>';
      body.querySelectorAll('.del-coupon-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          await fetch(`/api/coupons/${encodeURIComponent(btn.dataset.code)}`, { method: 'DELETE' });
          toast(`Deleted coupon ${btn.dataset.code}`);
          loadCoupons();
        });
      });
    } catch (_e) {}
  }

  const addCouponBtn = document.getElementById('addCouponBtn');
  if (addCouponBtn) {
    addCouponBtn.addEventListener('click', async () => {
      const code = (document.getElementById('couponCodeInput')?.value || '').trim().toUpperCase();
      const pct = Number(document.getElementById('couponPctInput')?.value || 0);
      const fixed = Number(document.getElementById('couponFixedInput')?.value || 0);
      const r = await fetch('/api/coupons', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code, discount_percent: pct, discount_fixed: fixed }),
      });
      const d = await r.json();
      if (r.ok) {
        document.getElementById('couponCodeInput').value = '';
        toast(`Saved coupon ${d.code}`);
        loadCoupons();
      } else {
        toast(d.error || 'Could not save coupon', 'error');
      }
    });
  }

  // Real-time Server-Sent Events (SSE) auto-push for instant queue refresh
  if (typeof EventSource !== 'undefined') {
    let lastSseSig = null;
    try {
      const es = new EventSource('/api/events');
      es.onmessage = (ev) => {
        try {
          const d = JSON.parse(ev.data);
          const sig = `${d.total}:${d.queued}:${d.printing}:${d.ready}:${d.paid}`;
          if (lastSseSig !== null && sig !== lastSseSig) {
            loadQueue();
          }
          lastSseSig = sig;
        } catch (_e) {}
      };
    } catch (_e) {}
  }

  updateQr();
  updatePriceSimulator();
  loadPrinters();
  loadQueue();
  setInterval(loadQueue, 6000);
})();
