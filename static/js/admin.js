(() => {
  let currency = window.PRINTFLOW_CURRENCY || '₹';

  const allowedPanels = new Set(window.PRINTFLOW_ALLOWED_PANELS || ['queue','qr','pricing','printer','geofencing','history','coupons','analytics','branding','schedule']);
  allowedPanels.add('geofencing');
  const adminUser = window.PRINTFLOW_ADMIN_USER || 'admin';

  const panelMeta = {
    queue: ['Live Print Queue', 'Monitor incoming jobs, preview PDFs, and trigger printing on this computer.'],
    qr: ['QR Code & Counter Poster', 'Generate a branded scannable QR code linked straight to your mobile print portal.'],
    branding: ['Shop Branding & QR Design', 'Customize your shop name, logo, colors, and unique QR code pattern.'],
    schedule: ['Online / Offline Hours', 'Schedule when your shop portal accepts customer orders automatically.'],
    pricing: ['Pricing & Shop Settings', 'Configure shop rates, finishing fees, and preview sample totals live.'],
    coupons: ['Promo & Coupon Codes', 'Create percentage or fixed discount codes for customer checkout.'],
    printer: ['Printer Setup & Security', 'Choose the connected printer, toggle auto-print, and manage Admin PIN protection.'],
    geofencing: ['Geofencing (Distance Lock)', 'Restrict print submissions to customers physically near your shop.'],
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
    if (!panelMeta[name] || !allowedPanels.has(name)) return;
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
    }
    if (name === 'coupons') {
      loadCoupons();
    }
    if (name === 'analytics') {
      loadAnalytics();
    }
    if (name === 'branding') {
      loadBranding();
    }
    if (name === 'schedule') {
      loadSchedule();
    }
    try { localStorage.setItem('printflow_admin_tab', name); } catch (_e) {}
  }

  document.querySelectorAll('.sb-link[data-panel]').forEach((btn) => {
    btn.addEventListener('click', () => switchPanel(btn.dataset.panel));
  });
  document.querySelectorAll('[data-goto]').forEach((btn) => {
    btn.addEventListener('click', () => switchPanel(btn.dataset.goto));
  });

  // Restore last active tab (or fall back to first allowed panel)
  try {
    const lastTab = localStorage.getItem('printflow_admin_tab');
    if (lastTab && panelMeta[lastTab] && allowedPanels.has(lastTab)) {
      switchPanel(lastTab);
    } else if (!allowedPanels.has('queue')) {
      const firstAllowed = Array.from(allowedPanels).find((p) => panelMeta[p]);
      if (firstAllowed) switchPanel(firstAllowed);
    }
  } catch (_e) {}

  // QR generator
  const qrBaseUrl = document.getElementById('qrBaseUrl');
  const qrStation = document.getElementById('qrStation');
  const qrTargetUrl = document.getElementById('qrTargetUrl');
  const qrImage = document.getElementById('qrImage');
  const qrStationBadge = document.getElementById('qrStationBadge');
  const downloadQrBtn = document.getElementById('downloadQrBtn');
  const downloadQrSvgBtn = document.getElementById('downloadQrSvgBtn');
  const copyUrlBtn = document.getElementById('copyUrlBtn');
  const printPosterBtn = document.getElementById('printPosterBtn');
  const posterQrImg = document.getElementById('posterQrImg');
  const posterStation = document.getElementById('posterStation');
  const posterUrl = document.getElementById('posterUrl');

  function updateQr() {
    if (!qrBaseUrl || !qrStation || !qrTargetUrl || !qrImage) return;
    const base = (qrBaseUrl.value || '').trim().replace(/\/+$/, '');
    const station = (qrStation.value || '').trim() || 'Counter 1';
    const target = adminUser
      ? `${base}/print?admin=${encodeURIComponent(adminUser)}&station=${encodeURIComponent(station)}`
      : `${base}/print?station=${encodeURIComponent(station)}`;
    const qrParams = `url=${encodeURIComponent(target)}&station=${encodeURIComponent(station)}&admin=${encodeURIComponent(adminUser)}`;
    qrTargetUrl.value = target;
    qrImage.src = `/api/qr?${qrParams}&size=10`;
    if (qrStationBadge) qrStationBadge.textContent = station;
    if (downloadQrBtn) downloadQrBtn.href = `/api/qr?${qrParams}&size=14&download=1`;
    if (downloadQrSvgBtn) downloadQrSvgBtn.href = `/api/qr/svg?${qrParams}&download=1`;
    if (posterQrImg) posterQrImg.src = `/api/qr?${qrParams}&size=14`;
    if (posterStation) posterStation.textContent = station;
    if (posterUrl) posterUrl.textContent = target;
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

  if (printPosterBtn) {
    printPosterBtn.addEventListener('click', () => window.print());
  }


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

  let lastHealthState = null;

  function updateHealthPill(health) {
    if (!printerHealthPill || !health) return;
    const label = health.label || 'Unknown';
    if (lastHealthState && lastHealthState !== health.state && (health.state === 'offline' || health.state === 'error')) {
      playAlertTone('error');
      toast(`Printer alert: ${health.printer || 'Printer'} is ${label}`, 'error');
      if ('Notification' in window && Notification.permission === 'granted') {
        try {
          new Notification('Printer Alert — PrintFlow', {
            body: `${health.printer || 'Printer'} is ${label}.`,
          });
        } catch (_e) {}
      }
    }
    lastHealthState = health.state;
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
        ? 'PrintFlowPrint / SumatraPDF'
        : data.qt_pdf_available
          ? 'PrintFlowPrint / QtPdf'
          : 'PrintFlowPrint (Built-in Native)';
      const engBanner = document.getElementById('engineWarningBanner');
      if (engBanner) {
        // PrintFlowPrint.exe is now embedded inside the .bat agent — no SumatraPDF warning needed.
        engBanner.style.display = 'none';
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
              ${job.status === 'ready' && job.customer_phone ? `<a class="btn btn-secondary btn-sm" target="_blank" href="https://wa.me/${escapeHtml((job.customer_phone.replace(/\D/g,'').length === 10 ? '91' : '') + job.customer_phone.replace(/\D/g,''))}?text=${encodeURIComponent('Hi ' + job.customer_name + ', your printout (Ticket ' + job.token + ') is READY for pickup!')}" style="border-color:#86efac;color:#166534;">WhatsApp</a>` : ''}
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

  // Shop Branding & Custom Branded QR
  function refreshBrandedPreview() {
    const img = document.getElementById('brandedQrPreview');
    if (!img) return;
    const base = (qrBaseUrl?.value || window.location.origin).replace(/\/+$/, '');
    const st = (qrStation?.value || 'Counter 1').trim();
    const target = adminUser
      ? `${base}/print?admin=${encodeURIComponent(adminUser)}&station=${encodeURIComponent(st)}`
      : `${base}/print?station=${encodeURIComponent(st)}`;
    const name = encodeURIComponent(document.getElementById('brShopName')?.value || '');
    const color = encodeURIComponent(document.getElementById('brColor')?.value || '#4f46e5');
    const accent = encodeURIComponent(document.getElementById('brAccent')?.value || '#0f172a');
    const pattern = encodeURIComponent(document.getElementById('brPattern')?.value || 'rounded');
    img.src = `/api/qr?url=${encodeURIComponent(target)}&station=${encodeURIComponent(st)}&admin=${encodeURIComponent(adminUser)}&shop_name=${name}&color=${color}&accent=${accent}&pattern=${pattern}&size=8&_t=${Date.now()}`;
  }

  async function loadBranding() {
    if (!allowedPanels.has('branding')) return;
    try {
      const res = await fetch('/api/saas/branding');
      if (!res.ok) return;
      const d = await res.json();
      if (document.getElementById('brShopName')) document.getElementById('brShopName').value = d.shop_name || '';
      if (document.getElementById('brTagline')) document.getElementById('brTagline').value = d.tagline || '';
      if (document.getElementById('brColor')) document.getElementById('brColor').value = d.brand_color || '#4f46e5';
      if (document.getElementById('brAccent')) document.getElementById('brAccent').value = d.brand_accent || '#0f172a';
      if (document.getElementById('brPattern')) document.getElementById('brPattern').value = d.qr_pattern || 'rounded';
      if (document.getElementById('brTemplate')) document.getElementById('brTemplate').value = d.brand_template || 'classic';
      refreshBrandedPreview();
    } catch (_e) {}
  }

  const brandingForm = document.getElementById('brandingForm');
  if (brandingForm) {
    ['brShopName', 'brColor', 'brAccent', 'brPattern'].forEach((id) => {
      document.getElementById(id)?.addEventListener('input', refreshBrandedPreview);
      document.getElementById(id)?.addEventListener('change', refreshBrandedPreview);
    });
    brandingForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const fd = new FormData(brandingForm);
      const res = await fetch('/api/saas/branding', { method: 'POST', body: fd });
      const d = await res.json();
      if (res.ok) {
        toast('Shop branding & QR design saved!');
        refreshBrandedPreview();
        updateQr();
      } else {
        toast(d.error || 'Could not save branding', 'error');
      }
    });
  }
  document.getElementById('brRemoveLogoBtn')?.addEventListener('click', async () => {
    const res = await fetch('/api/saas/branding', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        brand_shop_name: document.getElementById('brShopName')?.value || '',
        brand_tagline: document.getElementById('brTagline')?.value || '',
        brand_color: document.getElementById('brColor')?.value || '#4f46e5',
        brand_accent: document.getElementById('brAccent')?.value || '#0f172a',
        qr_pattern: document.getElementById('brPattern')?.value || 'rounded',
        remove_logo: true,
      }),
    });
    if (res.ok) {
      toast('Logo removed from QR');
      refreshBrandedPreview();
      updateQr();
    }
  });

  // Per-Shop Online / Offline Schedule
  async function loadSchedule() {
    if (!allowedPanels.has('schedule')) return;
    try {
      const res = await fetch('/api/saas/schedule');
      if (!res.ok) return;
      const d = await res.json();
      const en = document.getElementById('shopSchedEnabled');
      if (en) en.checked = !!d.schedule_enabled;
      if (document.getElementById('shopOnlineTime')) document.getElementById('shopOnlineTime').value = d.online_time || '09:00';
      if (document.getElementById('shopOfflineTime')) document.getElementById('shopOfflineTime').value = d.offline_time || '21:00';
      if (document.getElementById('shopSchedMsg')) document.getElementById('shopSchedMsg').value = d.offline_message || '';
      const activeDays = new Set(String(d.open_days || '0,1,2,3,4,5,6').split(',').map((s) => s.trim()));
      document.querySelectorAll('.shop-day-cb').forEach((cb) => {
        cb.checked = activeDays.has(cb.value);
      });
    } catch (_e) {}
  }

  document.getElementById('saveShopSchedBtn')?.addEventListener('click', async () => {
    const days = Array.from(document.querySelectorAll('.shop-day-cb:checked')).map((cb) => cb.value);
    const res = await fetch('/api/saas/schedule', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        schedule_enabled: document.getElementById('shopSchedEnabled')?.checked || false,
        online_time: document.getElementById('shopOnlineTime')?.value || '09:00',
        offline_time: document.getElementById('shopOfflineTime')?.value || '21:00',
        open_days: days,
        offline_message: document.getElementById('shopSchedMsg')?.value || '',
      }),
    });
    const d = await res.json();
    if (res.ok) toast('Online / offline schedule saved');
    else toast(d.error || 'Could not save schedule', 'error');
  });

  // Master Device Detector & Best Printing Software Recommender
  function detectMasterDevice() {
    const badge = document.getElementById('masterOsBadge');
    const box = document.getElementById('masterRecBox');
    const specGrid = document.getElementById('masterSpecGrid');
    const overrideSel = document.getElementById('masterTargetOverride');
    if (!badge || !box) return;

    const ua = navigator.userAgent || '';
    const isMobile = /Android|iPhone|iPad|iPod/i.test(ua);
    const isMac = /Macintosh|Mac OS X/i.test(ua);
    const isLinux = /Linux/i.test(ua) && !/Android/i.test(ua);
    const isCrOS = /CrOS/i.test(ua);
    const isWin = /Windows/i.test(ua);
    const isWin7 = /Windows NT 6\.[01]/i.test(ua);
    const isWin8 = /Windows NT 6\.[23]/i.test(ua);
    const is64Ua = /WOW64|Win64|x86_64|x64|amd64/i.test(ua);
    const browserName = /Edg\//i.test(ua) ? 'Microsoft Edge' : /Chrome\//i.test(ua) ? 'Chrome' : /Firefox\//i.test(ua) ? 'Firefox' : /Safari\//i.test(ua) ? 'Safari' : 'Browser';
    const ram = navigator.deviceMemory ? `${navigator.deviceMemory} GB RAM` : 'N/A';
    const cores = navigator.hardwareConcurrency ? `${navigator.hardwareConcurrency} cores` : 'N/A';

    const profiles = {
      win11_64: {
        badge: 'Windows 11 · 64-bit',
        agent: 'PrintFlow Agent (.bat with embedded PrintFlowPrint.exe)',
        agentPkg: 'Download from Live Queue home page (~86 KB, no Python, no SumatraPDF)',
        primaryEngine: 'PrintFlowPrint.exe (Native Built-in Engine)',
        fallbackEngine: 'Windows Print Verb (automatic fallback)',
        why: 'Fastest silent USB/Wi-Fi printing with zero Save As dialogs, zero third-party installs, and built-in order token stamping.',
        tips: 'Simply download the single .bat file from the Live Queue tab and double-click it — it auto-extracts PrintFlowPrint.exe and registers Windows Startup.',
      },
      win10_64: {
        badge: 'Windows 10 · 64-bit',
        agent: 'PrintFlow Agent (.bat with embedded PrintFlowPrint.exe)',
        agentPkg: 'Download from Live Queue home page (~86 KB, no Python, no SumatraPDF)',
        primaryEngine: 'PrintFlowPrint.exe (Native Built-in Engine)',
        fallbackEngine: 'Windows Print Verb (automatic fallback)',
        why: 'Uses Windows 10 built-in PDF rendering directly — no SumatraPDF or Python needed.',
        tips: 'Simply download the single .bat file from the Live Queue tab and double-click it — it auto-extracts PrintFlowPrint.exe and runs in the background on every boot.',
      },
      win10_32: {
        badge: 'Windows 10 · 32-bit',
        agent: 'PrintFlowExpress 32-bit Portable ZIP',
        agentPkg: 'Share_Windows10_32bit/PrintFlowExpress_Win10_32bit.zip (no Python needed)',
        primaryEngine: 'SumatraPDF (32-bit) — Required',
        fallbackEngine: 'ShellExecute Print (only if a PDF viewer is registered)',
        why: '64-bit EXEs and PySide6/QtPdf cannot run on 32-bit Windows. SumatraPDF 32-bit is tiny, fast, and works reliably on low-RAM laptops.',
        tips: 'Place SumatraPDF 32-bit inside tools\\SumatraPDF.exe and launch Start_PrintFlow.bat.',
      },
      win7_32: {
        badge: 'Windows 7 / Vista · Legacy',
        agent: 'Python 3.8 + print_agent.py (Legacy)',
        agentPkg: 'print_agent.py on Python 3.8.x + SumatraPDF-3.3.3-32.exe',
        primaryEngine: 'SumatraPDF 3.3.3 (32-bit)',
        fallbackEngine: 'Manual Browser Print (Preview → Ctrl+P)',
        why: 'Python 3.12+ and newer PyInstaller EXEs do not support Windows 7/Vista. SumatraPDF 3.3.3 is the last stable release for legacy Windows.',
        tips: 'For Windows Vista, using the web portal only (manual Ctrl+P) is the safest option.',
      },
      mac_linux: {
        badge: isMac ? 'macOS' : 'Linux',
        agent: 'print_agent.py (Python 3)',
        agentPkg: 'print_agent.py + agent_config.json',
        primaryEngine: 'CUPS (lp command — built in)',
        fallbackEngine: 'Manual Browser Print',
        why: 'macOS and Linux include CUPS natively for reliable silent PDF printing with no extra EXE needed.',
        tips: 'Run: python3 print_agent.py with agent_config.json in the same folder.',
      },
      mobile: {
        badge: 'Mobile / Tablet',
        agent: 'No USB Print Agent (Use Desktop PC)',
        agentPkg: 'N/A — open this page on the shop printer PC',
        primaryEngine: 'Manual AirPrint / Android Print',
        fallbackEngine: 'Select target printer PC above to preview software',
        why: 'Phones and tablets cannot run a Windows USB print station agent in the background.',
        tips: 'Use the "Target printer PC" dropdown above to pick the exact software for your shop computer.',
      },
    };

    const renderProfile = (key, osLabel, archLabel) => {
      const p = profiles[key] || profiles.win10_64;
      badge.textContent = p.badge;
      if (specGrid) {
        const chip = (k, v) => `<div style="padding:0.5rem 0.65rem;border-radius:9px;background:var(--surface-subtle);border:1px solid var(--border);"><div class="hint" style="font-size:0.7rem;">${escapeHtml(k)}</div><strong style="font-size:0.82rem;">${escapeHtml(v)}</strong></div>`;
        specGrid.innerHTML = chip('Detected OS', osLabel) + chip('Architecture', archLabel) + chip('Memory / CPU', `${ram} · ${cores}`) + chip('Browser', browserName);
      }
      box.innerHTML = `
        <div style="display:grid;gap:0.45rem;">
          <div><strong>Best Printing Software:</strong> <span style="color:var(--primary);font-weight:700;">${escapeHtml(p.primaryEngine)}</span></div>
          <div><strong>Recommended Agent:</strong> ${escapeHtml(p.agent)} <span class="hint">(<code>${escapeHtml(p.agentPkg)}</code>)</span></div>
          <div><strong>Fallback Engine:</strong> ${escapeHtml(p.fallbackEngine)}</div>
          <div class="hint" style="margin-top:0.2rem;"><strong>Why:</strong> ${escapeHtml(p.why)}</div>
          <div class="hint"><strong>Setup:</strong> ${escapeHtml(p.tips)}</div>
        </div>`;
    };

    const detectKeyAndLabels = (uaData) => {
      let osLabel = isMobile ? 'Mobile OS' : isMac ? 'macOS' : isLinux ? 'Linux' : isCrOS ? 'ChromeOS' : isWin7 ? 'Windows 7/Vista' : isWin8 ? 'Windows 8/8.1' : isWin ? 'Windows 10' : 'Unknown';
      let archLabel = is64Ua ? '64-bit (x64)' : isMobile ? 'ARM Mobile' : '32-bit (x86)';
      let key = 'win10_64';

      if (uaData) {
        if (uaData.bitness === '64') archLabel = uaData.architecture === 'arm' ? '64-bit (ARM64)' : '64-bit (x64)';
        else if (uaData.bitness === '32') archLabel = '32-bit (x86)';
        const pv = parseInt((uaData.platformVersion || '0').split('.')[0], 10);
        if (isWin && pv >= 13) osLabel = 'Windows 11';
      }

      if (isMobile || isCrOS) key = 'mobile';
      else if (isMac || isLinux) key = 'mac_linux';
      else if (isWin7) key = 'win7_32';
      else if (archLabel.startsWith('32-bit')) key = 'win10_32';
      else if (osLabel === 'Windows 11') key = 'win11_64';
      else key = 'win10_64';

      return { key, osLabel, archLabel };
    };

    const runRender = (uaData) => {
      const auto = detectKeyAndLabels(uaData);
      const chosen = (overrideSel && overrideSel.value !== 'auto') ? overrideSel.value : auto.key;
      renderProfile(chosen, auto.osLabel, auto.archLabel);
    };

    let cachedUaData = null;
    runRender(null);
    if (overrideSel) overrideSel.addEventListener('change', () => runRender(cachedUaData));

    if (navigator.userAgentData && navigator.userAgentData.getHighEntropyValues) {
      navigator.userAgentData.getHighEntropyValues(['architecture', 'bitness', 'platformVersion']).then((info) => {
        cachedUaData = info;
        runRender(info);
      }).catch(() => {});
    }
  }

  document.getElementById('saveResilienceBtn')?.addEventListener('click', async () => {
    const res = await fetch('/api/resilience/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        max_orders_per_ip_per_10min: document.getElementById('resMaxOrders')?.value || 15,
        max_pages_per_order: document.getElementById('resMaxPages')?.value || 100,
        max_queue_capacity: document.getElementById('resMaxQueue')?.value || 50,
        fast_track_threshold_pages: document.getElementById('resFtThresh')?.value || 5,
        fast_track_enabled: document.getElementById('resFtEnabled')?.checked || false,
        auto_delete_after_print: document.getElementById('resAutoDel')?.checked || false,
      }),
    });
    if (res.ok) toast('Protection, privacy & fast-track settings saved');
    else toast('Could not save protection settings', 'error');
  });

  async function reverseGeocode(lat, lng) {
    const addrEl = document.getElementById('geoAddress');
    if (addrEl) addrEl.value = 'Looking up address…';
    try {
      const r = await fetch(`https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lng)}`);
      if (!r.ok) throw new Error('lookup failed');
      const d = await r.json();
      if (addrEl) addrEl.value = d.display_name || `${lat}, ${lng}`;
    } catch (_e) {
      if (addrEl) addrEl.value = `Detected coordinates (${lat}, ${lng})`;
    }
  }

  document.getElementById('useMyLocBtn')?.addEventListener('click', () => {
    if (!navigator.geolocation) {
      toast('Geolocation is not supported in this browser', 'error');
      return;
    }
    const btn = document.getElementById('useMyLocBtn');
    if (btn) { btn.disabled = true; btn.textContent = 'Detecting…'; }
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const lat = pos.coords.latitude.toFixed(6);
        const lng = pos.coords.longitude.toFixed(6);
        if (document.getElementById('geoLat')) document.getElementById('geoLat').value = lat;
        if (document.getElementById('geoLng')) document.getElementById('geoLng').value = lng;
        await reverseGeocode(lat, lng);
        if (btn) { btn.disabled = false; btn.textContent = '📍 Detect My Location'; }
        toast(`Location & address captured (±${Math.round(pos.coords.accuracy)} m)`);
      },
      () => {
        if (btn) { btn.disabled = false; btn.textContent = '📍 Detect My Location'; }
        toast('Could not read location — allow browser location permission', 'error');
      },
      { enableHighAccuracy: true, timeout: 10000 }
    );
  });

  document.getElementById('searchGeoAddrBtn')?.addEventListener('click', async () => {
    const q = (document.getElementById('geoAddress')?.value || '').trim();
    const box = document.getElementById('geoSearchResults');
    if (!q || !box) { toast('Type a shop name or street address first', 'error'); return; }
    box.style.display = 'block';
    box.innerHTML = '<div class="hint" style="padding:0.65rem 0.85rem;">Searching locations…</div>';
    try {
      const r = await fetch(`https://nominatim.openstreetmap.org/search?format=jsonv2&limit=5&q=${encodeURIComponent(q)}`);
      const items = r.ok ? await r.json() : [];
      if (!items.length) {
        box.innerHTML = '<div class="hint" style="padding:0.65rem 0.85rem;">No matching locations found. Try a broader area or click Detect My Location.</div>';
        return;
      }
      box.innerHTML = items.map((it) => `
        <button type="button" class="geo-pick-btn" data-lat="${escapeHtml(it.lat)}" data-lon="${escapeHtml(it.lon)}" data-name="${escapeHtml(it.display_name)}"
          style="display:block;width:100%;text-align:left;padding:0.6rem 0.85rem;border:0;border-bottom:1px solid var(--border);background:transparent;color:var(--text);cursor:pointer;font-size:0.84rem;">
          📍 ${escapeHtml(it.display_name)}
        </button>`).join('');
      box.querySelectorAll('.geo-pick-btn').forEach((b) => {
        b.addEventListener('click', () => {
          document.getElementById('geoLat').value = Number(b.dataset.lat).toFixed(6);
          document.getElementById('geoLng').value = Number(b.dataset.lon).toFixed(6);
          document.getElementById('geoAddress').value = b.dataset.name;
          box.style.display = 'none';
          toast('Selected shop location — click Save Geofence');
        });
      });
    } catch (_e) {
      box.innerHTML = '<div class="hint" style="padding:0.65rem 0.85rem;">Location search unavailable right now.</div>';
    }
  });

  document.getElementById('saveGeoBtn')?.addEventListener('click', async () => {
    const res = await fetch('/api/geofence/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        geofence_enabled: document.getElementById('geoEnabled')?.checked || false,
        geofence_lat: document.getElementById('geoLat')?.value || '',
        geofence_lng: document.getElementById('geoLng')?.value || '',
        geofence_address: document.getElementById('geoAddress')?.value || '',
        geofence_radius_m: document.getElementById('geoRadius')?.value || 50,
      }),
    });
    const d = await res.json();
    if (res.ok) toast(`Geofence saved (${d.geofence_enabled ? 'ON · ' + d.geofence_radius_m + ' m' : 'OFF'})`);
    else toast(d.error || 'Could not save geofence', 'error');
  });

  // First-Time Setup Card: check whether admin downloaded ZIP & agent is live
  async function loadAgentSetupStatus() {
    const card = document.getElementById('agentSetupCard');
    const dlEl = document.getElementById('setupChkDl');
    const liveEl = document.getElementById('setupChkLive');
    const exeBtn = document.getElementById('downloadExeLink');
    const dismissBtn = document.getElementById('dismissSetupBtn');
    if (!card || !dlEl || !liveEl) return;
    try {
      const r = await fetch('/api/agent/setup-status');
      if (!r.ok) return;
      const d = await r.json();
      if (d.downloaded) {
        dlEl.innerHTML = '✅ Step 1: Agent .bat file downloaded';
        dlEl.style.color = 'var(--success)';
      } else {
        dlEl.innerHTML = '☐ Step 1: Agent .bat file not downloaded yet';
        dlEl.style.color = 'var(--warning, #b45309)';
      }
      if (d.connected) {
        liveEl.innerHTML = `✅ Step 2: Online &amp; Connected (${escapeHtml(d.agent_name || 'Printer PC')})`;
        liveEl.style.color = 'var(--success)';
        if (dismissBtn) dismissBtn.style.display = 'inline-flex';
      } else {
        liveEl.innerHTML = '☐ Step 2: Waiting for Print Agent to run';
        liveEl.style.color = 'var(--text-muted)';
      }
      if (exeBtn && d.exe_download_url) {
        exeBtn.href = d.exe_download_url;
        exeBtn.style.display = 'inline-flex';
      }
    } catch (_e) {}
  }
  document.getElementById('downloadBundleBtn')?.addEventListener('click', () => {
    setTimeout(loadAgentSetupStatus, 1800);
  });
  document.getElementById('dismissSetupBtn')?.addEventListener('click', () => {
    const card = document.getElementById('agentSetupCard');
    if (card) card.style.display = 'none';
  });

  // Voice Callout (Browser Speech Synthesis) for ready tokens
  let voiceEnabled = false;
  let announcedReadyTokens = new Set();
  const voiceToggleBtn = document.getElementById('voiceToggleBtn');
  try { voiceEnabled = localStorage.getItem('printflow_voice') === '1'; } catch (_e) {}
  function updateVoiceBtn() {
    if (voiceToggleBtn) voiceToggleBtn.textContent = voiceEnabled ? '🔊 Voice: ON' : '🔇 Voice: OFF';
  }
  function speakReady(token) {
    if (!voiceEnabled || !('speechSynthesis' in window) || announcedReadyTokens.has(token)) return;
    announcedReadyTokens.add(token);
    try {
      const spoken = String(token).split('').join(' ');
      const u = new SpeechSynthesisUtterance(`Token ${spoken} is ready for pickup.`);
      u.rate = 0.95;
      window.speechSynthesis.speak(u);
    } catch (_e) {}
  }
  updateVoiceBtn();
  if (voiceToggleBtn) {
    voiceToggleBtn.addEventListener('click', () => {
      voiceEnabled = !voiceEnabled;
      try { localStorage.setItem('printflow_voice', voiceEnabled ? '1' : '0'); } catch (_e) {}
      updateVoiceBtn();
      if (voiceEnabled && 'speechSynthesis' in window) {
        window.speechSynthesis.speak(new SpeechSynthesisUtterance('Voice callout enabled.'));
      }
    });
  }

  // Paper & Toner Counter
  async function loadOpsCounters() {
    try {
      const r = await fetch('/api/ops/counters');
      if (!r.ok) return;
      const d = await r.json();
      const pt = document.getElementById('cntPaperText');
      const pb = document.getElementById('cntPaperBar');
      const tt = document.getElementById('cntTonerText');
      const tb = document.getElementById('cntTonerBar');
      if (pt) pt.textContent = `${d.paper_remaining} / ${d.paper_capacity} sheets (${d.paper_pct}%)${d.low_paper ? ' ⚠ LOW' : ''}`;
      if (pb) { pb.style.width = `${d.paper_pct}%`; pb.style.background = d.low_paper ? '#dc2626' : 'var(--primary)'; }
      if (tt) tt.textContent = `${d.toner_remaining} / ${d.toner_capacity} pages (${d.toner_pct}%)${d.low_toner ? ' ⚠ LOW' : ''}`;
      if (tb) { tb.style.width = `${d.toner_pct}%`; tb.style.background = d.low_toner ? '#dc2626' : '#0f766e'; }
    } catch (_e) {}
  }
  document.getElementById('refillPaperBtn')?.addEventListener('click', async () => {
    const r = await fetch('/api/ops/counters/refill', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target: 'paper', paper_capacity: 500 }) });
    if (r.ok) { toast('Paper tray counter refilled to 500'); loadOpsCounters(); }
  });
  document.getElementById('refillTonerBtn')?.addEventListener('click', async () => {
    const r = await fetch('/api/ops/counters/refill', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target: 'toner', toner_capacity: 1500 }) });
    if (r.ok) { toast('Toner counter refilled to 1500'); loadOpsCounters(); }
  });

  // Live Customer Support Tickets
  async function loadSupportTickets() {
    const body = document.getElementById('supportTicketsBody');
    if (!body) return;
    try {
      const r = await fetch('/api/ops/support');
      if (!r.ok) return;
      const d = await r.json();
      const rows = d.tickets || [];
      body.innerHTML = rows.length
        ? rows.map((t) => `
          <tr>
            <td><span class="token-chip">${escapeHtml(t.token || 'GENERAL')}</span></td>
            <td>${escapeHtml(t.issue_type)}</td>
            <td>${escapeHtml(t.message)}</td>
            <td><span class="badge ${t.status === 'resolved' ? 'badge-ready' : 'badge-queued'}">${escapeHtml(t.status)}</span></td>
            <td>${t.status === 'open' ? `<button type="button" class="btn btn-primary btn-sm" data-res-sup="${t.id}">Resolve</button>` : '<span class="hint">Done</span>'}</td>
          </tr>`).join('')
        : '<tr><td colspan="5" class="hint" style="padding:1rem;text-align:center;">No open support issues.</td></tr>';
      body.querySelectorAll('[data-res-sup]').forEach((b) => b.addEventListener('click', async () => {
        await fetch(`/api/ops/support/${b.dataset.resSup}/resolve`, { method: 'POST' });
        toast('Support ticket marked resolved');
        loadSupportTickets();
      }));
    } catch (_e) {}
  }
  document.getElementById('refreshSupportBtn')?.addEventListener('click', loadSupportTickets);

  // Live Print Agent Diagnostics & Error Log (individual per admin)
  async function loadAgentLogs() {
    const body = document.getElementById('agentLogsBody');
    if (!body) return;
    try {
      const r = await fetch('/api/admin/agent-logs');
      if (!r.ok) return;
      const d = await r.json();
      const rows = d.logs || [];
      body.innerHTML = rows.length
        ? rows.map((l) => {
          const badge = l.level === 'error' ? 'badge-cancelled' : (l.level === 'warn' ? 'badge-queued' : 'badge-ready');
          return `
            <tr>
              <td class="hint" style="white-space:nowrap;">${escapeHtml((l.created_at || '').replace('T', ' ').slice(0, 19))}</td>
              <td><span class="badge ${badge}">${escapeHtml(l.level.toUpperCase())}</span></td>
              <td><strong>${escapeHtml(l.event)}</strong></td>
              <td>${escapeHtml(l.message)}${l.os_info ? `<div class="hint">${escapeHtml(l.os_info)}</div>` : ''}</td>
            </tr>`;
        }).join('')
        : '<tr><td colspan="4" class="hint" style="padding:1rem;text-align:center;">No agent diagnostics reported yet — run your downloaded .bat file.</td></tr>';
    } catch (_e) {}
  }
  document.getElementById('refreshAgentLogsBtn')?.addEventListener('click', loadAgentLogs);

  detectMasterDevice();
  loadAgentSetupStatus();
  loadAgentLogs();
  loadOpsCounters();
  loadSupportTickets();
  setInterval(loadAgentSetupStatus, 10000);
  setInterval(loadAgentLogs, 15000);
  setInterval(loadSupportTickets, 15000);
  updateQr();
  updatePriceSimulator();
  loadPrinters();
  loadQueue();
  setInterval(loadQueue, 6000);
})();
