// Lightweight English / Hindi (हिन्दी) switcher for the customer portal
(() => {
  const DICT = {
    hi: {
      '1. You': '1. जानकारी',
      '2. Upload': '2. अपलोड',
      '3. Options': '3. विकल्प',
      '4. Print': '4. प्रिंट',
      'Currently Closed': 'दुकान अभी बंद है',
      'Check Again': 'फिर से जाँचें',
      'Continue →': 'आगे बढ़ें →',
      'Apply for Print': 'प्रिंट के लिए भेजें',
    },
  };

  function applyLang(lang) {
    try { localStorage.setItem('printflow_lang', lang); } catch (_e) {}
    const btn = document.getElementById('userLangBtn');
    if (btn) btn.textContent = lang === 'hi' ? 'EN' : 'हि';
    if (lang !== 'hi') return;

    document.querySelectorAll('.stepper-label, .step-title, .btn-u').forEach((el) => {
      const txt = el.textContent.trim();
      if (DICT.hi[txt]) {
        el.dataset.origText = el.dataset.origText || txt;
        el.textContent = DICT.hi[txt];
      }
    });
  }

  function restoreEn() {
    document.querySelectorAll('[data-orig-text]').forEach((el) => {
      el.textContent = el.dataset.origText;
    });
    try { localStorage.setItem('printflow_lang', 'en'); } catch (_e) {}
    const btn = document.getElementById('userLangBtn');
    if (btn) btn.textContent = 'हि';
  }

  document.addEventListener('DOMContentLoaded', () => {
    const btn = document.getElementById('userLangBtn');
    if (!btn) return;
    let saved = 'en';
    try { saved = localStorage.getItem('printflow_lang') || 'en'; } catch (_e) {}
    if (saved === 'hi') applyLang('hi');
    btn.addEventListener('click', () => {
      let cur = 'en';
      try { cur = localStorage.getItem('printflow_lang') || 'en'; } catch (_e) {}
      if (cur === 'hi') restoreEn();
      else applyLang('hi');
    });
  });
})();
