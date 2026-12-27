(() => {
  const settings = window.PRINTFLOW_SETTINGS || {};
  const currency = settings.currency || '₹';

  const form = document.getElementById('printForm');
  const alertBox = document.getElementById('formAlert');
  const pdfInput = document.getElementById('pdfInput');
  const dropzone = document.getElementById('dropzone');
  const fileSelected = document.getElementById('fileSelected');
  const selectedFileName = document.getElementById('selectedFileName');
  const selectedFileMeta = document.getElementById('selectedFileMeta');
  const removeFileBtn = document.getElementById('removeFileBtn');

  const previewEmpty = document.getElementById('previewEmpty');
  const previewFrame = document.getElementById('previewFrame');
  const openPreviewTab = document.getElementById('openPreviewTab');

  const copiesInput = document.getElementById('copiesInput');
  const copiesMinus = document.getElementById('copiesMinus');
  const copiesPlus = document.getElementById('copiesPlus');
  const colorMode = document.getElementById('colorMode');
  const sidesInput = document.getElementById('sidesInput');
  const paperSize = document.getElementById('paperSize');
  const orientationInput = document.getElementById('orientationInput');
  const finishingSelect = document.getElementById('finishingSelect');
  const pageRangeInput = document.getElementById('pageRangeInput');
  const pageRangeHint = document.getElementById('pageRangeHint');

  const applyPrintBtn = document.getElementById('applyPrintBtn');
  const previewModalBtn = document.getElementById('previewModalBtn');
  const previewModal = document.getElementById('previewModal');
  const closeModalBtn = document.getElementById('closeModalBtn');
  const editOrderBtn = document.getElementById('editOrderBtn');
  const confirmSubmitBtn = document.getElementById('confirmSubmitBtn');
  const modalPreviewFrame = document.getElementById('modalPreviewFrame');
  const modalSummaryDetails = document.getElementById('modalSummaryDetails');
  const modalTotal = document.getElementById('modalTotal');

  let currentFile = null;
  let currentBlobUrl = null;
  let detectedPages = 0;

  function showError(msg) {
    alertBox.textContent = msg;
    alertBox.className = 'alert alert-error show';
    alertBox.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function clearError() {
    alertBox.className = 'alert alert-error';
    alertBox.textContent = '';
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function parsePageRange(raw, total) {
    const cleaned = (raw || '').trim().toLowerCase();
    if (!total) return { valid: true, count: 0, label: 'all' };
    if (!cleaned || cleaned === 'all') return { valid: true, count: total, label: 'all' };

    const pages = new Set();
    const parts = cleaned.split(',').map((p) => p.trim()).filter(Boolean);
    if (!parts.length) return { valid: false, error: 'Invalid page range.' };

    for (const part of parts) {
      if (/^\d+$/.test(part)) {
        const p = parseInt(part, 10);
        if (p < 1 || p > total) return { valid: false, error: `Page ${p} out of range (1–${total}).` };
        pages.add(p);
      } else if (/^\d+\s*-\s*\d+$/.test(part)) {
        const [a, b] = part.split('-').map((n) => parseInt(n.trim(), 10));
        if (a < 1 || b < 1 || a > b || b > total) {
          return { valid: false, error: `Range "${part}" out of bounds (1–${total}).` };
        }
        for (let i = a; i <= b; i++) pages.add(i);
      } else {
        return { valid: false, error: `Invalid token "${part}". Use formats like 1-3, 5.` };
      }
    }
    return { valid: true, count: pages.size, label: cleaned };
  }

  function computeEstimate() {
    const copies = Math.max(1, Math.min(200, parseInt(copiesInput.value, 10) || 1));
    const parsed = parsePageRange(pageRangeInput.value, detectedPages);
    const selectedPages = parsed.valid ? parsed.count : 0;
    const isColor = colorMode.value === 'color';
    const isDuplex = sidesInput.value !== 'single';
    const sizeMult = paperSize.value === 'A3' ? Number(settings.a3_multiplier || 2) : 1;

    const singleRate = Number(isColor ? settings.color_single_rate : settings.bw_single_rate);
    const duplexRate = Number(isColor ? settings.color_duplex_rate : settings.bw_duplex_rate);

    let perCopyPrint = 0;
    let sheetsPerCopy = 0;
    if (isDuplex) {
      const pairs = Math.floor(selectedPages / 2);
      const rem = selectedPages % 2;
      perCopyPrint = (pairs * duplexRate + rem * singleRate) * sizeMult;
      sheetsPerCopy = Math.ceil(selectedPages / 2);
    } else {
      perCopyPrint = selectedPages * singleRate * sizeMult;
      sheetsPerCopy = selectedPages;
    }

    let finishFee = 0;
    if (finishingSelect.value === 'stapled') finishFee = Number(settings.staple_fee || 0) * copies;
    if (finishingSelect.value === 'spiral') finishFee = Number(settings.spiral_binding_fee || 0) * copies;

    const total = perCopyPrint * copies + finishFee;
    return { copies, parsed, selectedPages, sheetsPerCopy, totalSheets: sheetsPerCopy * copies, total };
  }

  function sidesLabel(val) {
    if (val === 'duplex-long') return 'Double (Long Edge)';
    if (val === 'duplex-short') return 'Double (Short Edge)';
    return 'Single-sided';
  }

  function finishingLabel(val) {
    if (val === 'stapled') return 'Stapled';
    if (val === 'spiral') return 'Spiral Binding';
    return 'None';
  }

  function updateSummary() {
    const est = computeEstimate();
    document.getElementById('sumTotalPages').textContent = detectedPages ? `${detectedPages}` : '—';
    document.getElementById('sumSelectedPages').textContent = detectedPages
      ? (est.parsed.valid ? `${est.selectedPages}` : 'Invalid')
      : '—';
    document.getElementById('sumCopies').textContent = `${est.copies}`;
    document.getElementById('sumMode').textContent = `${colorMode.value === 'color' ? 'Color' : 'B&W'} · ${sidesLabel(sidesInput.value)}`;
    document.getElementById('sumPaper').textContent = `${paperSize.value} · ${orientationInput.value === 'landscape' ? 'Landscape' : 'Portrait'}`;
    document.getElementById('sumSheets').textContent = detectedPages && est.parsed.valid ? `${est.totalSheets}` : '—';
    document.getElementById('sumFinishing').textContent = finishingLabel(finishingSelect.value);
    document.getElementById('sumTotal').textContent = `${currency}${est.total.toFixed(2)}`;

    if (detectedPages && !est.parsed.valid) {
      pageRangeHint.textContent = est.parsed.error;
      pageRangeHint.style.color = '#be123c';
    } else if (detectedPages) {
      pageRangeHint.textContent = `Enter "all" or specific pages between 1 and ${detectedPages} (e.g. 1-3, 5).`;
      pageRangeHint.style.color = '';
    }
  }

  async function handleFileSelected(file) {
    clearError();
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.pdf')) {
      showError('Please upload a valid PDF (.pdf) file.');
      return;
    }
    if (file.size > 50 * 1024 * 1024) {
      showError('File exceeds the 50 MB size limit.');
      return;
    }

    currentFile = file;
    if (currentBlobUrl) URL.revokeObjectURL(currentBlobUrl);
    currentBlobUrl = URL.createObjectURL(file);

    selectedFileName.textContent = file.name;
    selectedFileMeta.textContent = `${formatBytes(file.size)} · Detecting pages…`;
    fileSelected.hidden = false;
    dropzone.hidden = true;

    previewEmpty.hidden = true;
    previewFrame.hidden = false;
    previewFrame.src = `${currentBlobUrl}#toolbar=1&view=FitH`;
    openPreviewTab.href = currentBlobUrl;
    openPreviewTab.hidden = false;

    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await fetch('/api/inspect-pdf', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) {
        showError(data.error || 'Could not read PDF file.');
        resetFile();
        return;
      }
      detectedPages = data.total_pages || 1;
      selectedFileMeta.textContent = `${formatBytes(file.size)} · ${detectedPages} page${detectedPages === 1 ? '' : 's'} detected`;
      updateSummary();
    } catch (_e) {
      detectedPages = 1;
      selectedFileMeta.textContent = `${formatBytes(file.size)} · Ready`;
      updateSummary();
    }
  }

  function resetFile() {
    currentFile = null;
    detectedPages = 0;
    pdfInput.value = '';
    if (currentBlobUrl) {
      URL.revokeObjectURL(currentBlobUrl);
      currentBlobUrl = null;
    }
    fileSelected.hidden = true;
    dropzone.hidden = false;
    previewFrame.hidden = true;
    previewFrame.src = '';
    previewEmpty.hidden = false;
    openPreviewTab.hidden = true;
    updateSummary();
  }

  // Segmented buttons
  document.querySelectorAll('.option-grid[data-target]').forEach((group) => {
    const targetInput = document.getElementById(group.dataset.target);
    group.querySelectorAll('.seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        group.querySelectorAll('.seg-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        targetInput.value = btn.dataset.value;
        updateSummary();
      });
    });
  });

  // Dropzone events
  dropzone.addEventListener('click', () => pdfInput.click());
  dropzone.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      pdfInput.click();
    }
  });
  dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropzone.classList.add('dragover');
  });
  dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragover'));
  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropzone.classList.remove('dragover');
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleFileSelected(e.dataTransfer.files[0]);
    }
  });
  pdfInput.addEventListener('change', () => {
    if (pdfInput.files && pdfInput.files[0]) {
      handleFileSelected(pdfInput.files[0]);
    }
  });
  removeFileBtn.addEventListener('click', resetFile);

  // Copies stepper
  copiesMinus.addEventListener('click', () => {
    copiesInput.value = Math.max(1, (parseInt(copiesInput.value, 10) || 1) - 1);
    updateSummary();
  });
  copiesPlus.addEventListener('click', () => {
    copiesInput.value = Math.min(200, (parseInt(copiesInput.value, 10) || 1) + 1);
    updateSummary();
  });
  [copiesInput, paperSize, finishingSelect, pageRangeInput].forEach((el) => {
    el.addEventListener('input', updateSummary);
    el.addEventListener('change', updateSummary);
  });

  function validateForm() {
    clearError();
    const name = document.getElementById('customerName').value.trim();
    if (!name) {
      showError('Please enter your full name.');
      document.getElementById('customerName').focus();
      return false;
    }
    if (!currentFile) {
      showError('Please upload a PDF document before continuing.');
      return false;
    }
    const parsed = parsePageRange(pageRangeInput.value, detectedPages);
    if (!parsed.valid) {
      showError(parsed.error);
      pageRangeInput.focus();
      return false;
    }
    return true;
  }

  function openPreviewModal() {
    if (!validateForm()) return;
    const est = computeEstimate();
    const name = document.getElementById('customerName').value.trim();
    const phone = document.getElementById('customerPhone').value.trim();
    const notes = document.getElementById('notesInput').value.trim();

    modalPreviewFrame.src = `${currentBlobUrl}#toolbar=1&view=FitH`;
    modalTotal.textContent = `${currency}${est.total.toFixed(2)}`;

    const rows = [
      ['Name', name],
      ['Phone', phone || '—'],
      ['File', currentFile.name],
      ['Pages', `${est.selectedPages} of ${detectedPages} (${pageRangeInput.value.trim() || 'all'})`],
      ['Copies', `${est.copies}`],
      ['Color', colorMode.value === 'color' ? 'Full Color' : 'Black & White'],
      ['Sides', sidesLabel(sidesInput.value)],
      ['Paper', `${paperSize.value} · ${orientationInput.value === 'landscape' ? 'Landscape' : 'Portrait'}`],
      ['Total Sheets', `${est.totalSheets}`],
      ['Finishing', finishingLabel(finishingSelect.value)],
    ];
    if (notes) rows.push(['Notes', notes]);

    modalSummaryDetails.innerHTML = rows
      .map(([k, v]) => `<div class="summary-row"><span>${escapeHtml(k)}</span><span>${escapeHtml(v)}</span></div>`)
      .join('');

    previewModal.classList.add('open');
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function closePreviewModal() {
    previewModal.classList.remove('open');
  }

  previewModalBtn.addEventListener('click', openPreviewModal);
  closeModalBtn.addEventListener('click', closePreviewModal);
  editOrderBtn.addEventListener('click', closePreviewModal);
  previewModal.addEventListener('click', (e) => {
    if (e.target === previewModal) closePreviewModal();
  });

  async function submitJob() {
    if (!validateForm()) return;
    applyPrintBtn.disabled = true;
    confirmSubmitBtn.disabled = true;
    applyPrintBtn.textContent = 'Submitting…';
    confirmSubmitBtn.textContent = 'Submitting…';

    const fd = new FormData(form);
    fd.set('file', currentFile);
    fd.set('copies', String(Math.max(1, parseInt(copiesInput.value, 10) || 1)));

    try {
      const res = await fetch('/api/jobs', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) {
        closePreviewModal();
        showError(data.error || 'Could not submit print job.');
        return;
      }
      window.location.href = data.job.status_url;
    } catch (_err) {
      closePreviewModal();
      showError('Network error while submitting your print job. Please try again.');
    } finally {
      applyPrintBtn.disabled = false;
      confirmSubmitBtn.disabled = false;
      applyPrintBtn.textContent = 'Apply for Print';
      confirmSubmitBtn.textContent = 'Confirm & Apply for Print';
    }
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    submitJob();
  });
  confirmSubmitBtn.addEventListener('click', submitJob);

  updateSummary();
})();
