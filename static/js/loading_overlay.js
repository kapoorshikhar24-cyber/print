/**
 * PrintFlow Express — Global Multilingual Loading Overlay & Slow-Network Detector.
 * Prevents duplicate clicks and clearly informs customers which exact step is running
 * in English, Hindi (हिन्दी), Marathi (मराठी), Tamil (தமிழ்), and Bengali (বাংলা).
 */
(() => {
  const MESSAGES = {
    en: {
      pleaseWait: 'Please wait — do not click again or close this page.',
      slowNet: 'Your internet connection seems slow. Still processing safely — please wait.',
      verySlow: 'Taking longer than usual. The server is still working on your request — do not refresh.',
      offline: 'No internet connection detected. Please check your mobile data or Wi-Fi.',
      uploading: ['Uploading Your File', 'Sending your PDF or photo securely and counting pages…'],
      geofence: ['Checking Shop Distance', 'Verifying your phone GPS location against the shop area…'],
      session: ['Starting Your Session', 'Setting up your 15-minute multi-print session…'],
      submitting: ['Sending to Printer Queue', 'Creating your print ticket and notifying the shop printer…'],
      printing: ['Printing in Progress', 'Your document is being sent directly to the printer…'],
      merging: ['Merging Files', 'Combining your uploaded files into one single PDF…'],
      estimating: ['Calculating Price', 'Updating total cost based on your print options…'],
      loading: ['Loading Page', 'Preparing the next step for you…'],
      cancel: ['Cancelling Request', 'Safely removing your job from the queue…'],
    },
    hi: {
      pleaseWait: 'कृपया प्रतीक्षा करें — दोबारा क्लिक न करें और पेज बंद न करें।',
      slowNet: 'आपका इंटरनेट धीमा है। अनुरोध सुरक्षित रूप से चल रहा है — कृपया प्रतीक्षा करें।',
      verySlow: 'सामान्य से थोड़ा अधिक समय लग रहा है। सर्वर काम कर रहा है — पेज रिफ्रेश न करें।',
      offline: 'इंटरनेट कनेक्शन नहीं है। कृपया मोबाइल डेटा या वाई-फाई जांचें।',
      uploading: ['फ़ाइल अपलोड हो रही है', 'आपका PDF या फोटो सुरक्षित भेजा जा रहा है और पेज गिने जा रहे हैं…'],
      geofence: ['दुकान की दूरी जांची जा रही है', 'आपकी GPS लोकेशन दुकान के दायरे से मिलाई जा रही है…'],
      session: ['सेशन शुरू हो रहा है', 'आपका 15-मिनट का प्रिंट सेशन तैयार हो रहा है…'],
      submitting: ['प्रिंटर कतार में भेजा जा रहा है', 'आपका प्रिंट टिकट बन रहा है और दुकान को भेजा जा रहा है…'],
      printing: ['प्रिंटिंग जारी है', 'आपका दस्तावेज़ सीधे प्रिंटर को भेजा जा रहा है…'],
      merging: ['फ़ाइलें जोड़ी जा रही हैं', 'आपकी फ़ाइलों को एक PDF में जोड़ा जा रहा है…'],
      estimating: ['कीमत की गणना हो रही है', 'आपके विकल्पों के अनुसार कुल राशि निकाली जा रही है…'],
      loading: ['पेज लोड हो रहा है', 'अगला कदम तैयार हो रहा है…'],
      cancel: ['अनुरोध रद्द हो रहा है', 'आपका ऑर्डर कतार से हटाया जा रहा है…'],
    },
    mr: {
      pleaseWait: 'कृपया थांबा — पुन्हा क्लिक करू नका किंवा पेज बंद करू नका.',
      slowNet: 'तुमचे इंटरनेट मंद आहे. प्रक्रिया सुरक्षित सुरू आहे — कृपया थांबा.',
      verySlow: 'नेहमीपेक्षा जास्त वेळ लागत आहे. सर्व्हर काम करत आहे — रिफ्रेश करू नका.',
      offline: 'इंटरनेट कनेक्शन नाही. कृपया मोबाइल डेटा किंवा वाय-फाय तपासा.',
      uploading: ['फाइल अपलोड होत आहे', 'तुमची PDF/फोटो सुरक्षित पाठवली जात आहे…'],
      geofence: ['अंतर तपासले जात आहे', 'तुमचे GPS लोकेशन दुकानाच्या मर्यादेत आहे का ते तपासत आहोत…'],
      session: ['सेशन सुरू होत आहे', 'तुमचे 15 मिनिटांचे सेशन तयार होत आहे…'],
      submitting: ['प्रिंटर रांगेत पाठवत आहे', 'तुमचे प्रिंट तिकीट तयार होत आहे…'],
      printing: ['प्रिंटिंग सुरू आहे', 'तुमचे डॉक्युमेंट प्रिंटरवर पाठवले जात आहे…'],
      merging: ['फाइल्स एकत्र होत आहेत', 'तुमच्या फाइल्स एकाच PDF मध्ये जोडत आहोत…'],
      estimating: ['किंमत मोजली जात आहे', 'निवडलेल्या पर्यायांनुसार रक्कम काढत आहोत…'],
      loading: ['पेज लोड होत आहे', 'पुढील पायरी तयार होत आहे…'],
      cancel: ['ऑर्डर रद्द होत आहे', 'तुमची ऑर्डर रांगेतून काढली जात आहे…'],
    },
    ta: {
      pleaseWait: 'தயவுசெய்து காத்திருக்கவும் — மீண்டும் கிளிக் செய்ய வேண்டாம்.',
      slowNet: 'இணைய வேகம் குறைவாக உள்ளது. கோரிக்கை செயலாக்கப்படுகிறது — காத்திருக்கவும்.',
      verySlow: 'வழக்கத்தைவிட அதிக நேரம் எடுக்கிறது. பக்கத்தை ரீஃப்ரெஷ் செய்ய வேண்டாம்.',
      offline: 'இணைய இணைப்பு இல்லை. மொபைல் டேட்டா அல்லது Wi-Fi-ஐ சரிபார்க்கவும்.',
      uploading: ['கோப்பு பதிவேற்றப்படுகிறது', 'உங்கள் PDF/புகைப்படம் பாதுகாப்பாக அனுப்பப்படுகிறது…'],
      geofence: ['கடையின் தூரம் சரிபார்க்கப்படுகிறது', 'உங்கள் GPS இருப்பிடம் சரிபார்க்கப்படுகிறது…'],
      session: ['அமர்வு தொடங்குகிறது', '15 நிமிட பிரிண்ட் அமர்வு தயாராகிறது…'],
      submitting: ['பிரிண்டர் வரிசைக்கு அனுப்பப்படுகிறது', 'உங்கள் பிரிண்ட் டிக்கெட் உருவாக்கப்படுகிறது…'],
      printing: ['அச்சிடப்படுகிறது', 'உங்கள் ஆவணம் நேரடியாக பிரிண்டருக்கு அனுப்பப்படுகிறது…'],
      merging: ['கோப்புகள் இணைக்கப்படுகின்றன', 'உங்கள் கோப்புகள் ஒரே PDF ஆக இணைக்கப்படுகின்றன…'],
      estimating: ['விலை கணக்கிடப்படுகிறது', 'தேர்வுகளுக்கு ஏற்ப மொத்தத் தொகை கணக்கிடப்படுகிறது…'],
      loading: ['பக்கம் ஏற்றப்படுகிறது', 'அடுத்த படி தயாராகிறது…'],
      cancel: ['ரத்து செய்யப்படுகிறது', 'உங்கள் ஆர்டர் வரிசையிலிருந்து நீக்கப்படுகிறது…'],
    },
    bn: {
      pleaseWait: 'অনুগ্রহ করে অপেক্ষা করুন — আবার ক্লিক করবেন না।',
      slowNet: 'আপনার ইন্টারনেট ধীরগতির। কাজটি নিরাপদে চলছে — অপেক্ষা করুন।',
      verySlow: 'স্বাভাবিকের চেয়ে বেশি সময় লাগছে। পেজ রিফ্রেশ করবেন না।',
      offline: 'ইন্টারনেট সংযোগ নেই। মোবাইল ডেটা বা Wi-Fi পরীক্ষা করুন।',
      uploading: ['ফাইল আপলোড হচ্ছে', 'আপনার PDF বা ছবি নিরাপদে পাঠানো হচ্ছে…'],
      geofence: ['দোকানের দূরত্ব যাচাই হচ্ছে', 'আপনার GPS লোকেশন পরীক্ষা করা হচ্ছে…'],
      session: ['সেশন শুরু হচ্ছে', 'আপনার ১৫ মিনিটের সেশন তৈরি হচ্ছে…'],
      submitting: ['প্রিন্টার কিউতে পাঠানো হচ্ছে', 'আপনার প্রিন্ট টিকিট তৈরি হচ্ছে…'],
      printing: ['প্রিন্টিং চলছে', 'আপনার ডকুমেন্ট সরাসরি প্রিন্টারে পাঠানো হচ্ছে…'],
      merging: ['ফাইল একত্র করা হচ্ছে', 'সব ফাইল একটি PDF-এ যুক্ত করা হচ্ছে…'],
      estimating: ['মূল্য হিসাব হচ্ছে', 'নির্বাচিত অপশন অনুযায়ী মোট খরচ হিসাব হচ্ছে…'],
      loading: ['পেজ লোড হচ্ছে', 'পরবর্তী ধাপ প্রস্তুত হচ্ছে…'],
      cancel: ['অনুরোধ বাতিল হচ্ছে', 'অর্ডার কিউ থেকে সরানো হচ্ছে…'],
    },
  };

  function getLang() {
    try {
      const l = localStorage.getItem('printflow_lang') || 'en';
      return MESSAGES[l] ? l : 'en';
    } catch (_e) {
      return 'en';
    }
  }

  let overlay = null;
  let titleEl = null;
  let detailEl = null;
  let noteEl = null;
  let slowTimer = null;
  let verySlowTimer = null;
  let activeCount = 0;

  function ensureOverlay() {
    if (overlay) return;
    const style = document.createElement('style');
    style.textContent = `
      #pfLoadingBackdrop {
        position: fixed; inset: 0; z-index: 99999;
        background: rgba(15, 23, 42, 0.58);
        backdrop-filter: blur(4px);
        display: none; align-items: center; justify-content: center;
        padding: 1.25rem;
      }
      #pfLoadingBackdrop.show { display: flex; }
      #pfLoadingCard {
        width: 100%; max-width: 360px;
        background: #ffffff; color: #0f172a;
        border-radius: 18px; padding: 1.6rem 1.4rem;
        text-align: center;
        box-shadow: 0 24px 60px -20px rgba(15, 23, 42, 0.45);
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      }
      #pfSpinner {
        width: 46px; height: 46px; margin: 0 auto 1rem;
        border-radius: 50%;
        border: 4px solid #e2e8f0;
        border-top-color: #4f46e5;
        animation: pfSpin 0.8s linear infinite;
      }
      @keyframes pfSpin { to { transform: rotate(360deg); } }
      #pfLoadTitle { font-size: 1.08rem; font-weight: 800; margin: 0 0 0.35rem; color: #0f172a; }
      #pfLoadDetail { font-size: 0.88rem; color: #475569; line-height: 1.45; margin: 0; }
      #pfLoadNote {
        margin-top: 0.9rem; padding: 0.55rem 0.75rem;
        border-radius: 10px; font-size: 0.78rem; font-weight: 600;
        background: #f1f5f9; color: #334155; line-height: 1.4;
      }
      #pfLoadNote.warn { background: #fffbeb; color: #92400e; border: 1px solid #fcd34d; }
      #pfLoadNote.err { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
    `;
    document.head.appendChild(style);

    overlay = document.createElement('div');
    overlay.id = 'pfLoadingBackdrop';
    overlay.setAttribute('role', 'status');
    overlay.setAttribute('aria-live', 'assertive');
    overlay.innerHTML = `
      <div id="pfLoadingCard">
        <div id="pfSpinner" aria-hidden="true"></div>
        <h3 id="pfLoadTitle">Processing…</h3>
        <p id="pfLoadDetail">Please wait…</p>
        <div id="pfLoadNote">Please wait — do not click again.</div>
      </div>
    `;
    document.body.appendChild(overlay);
    titleEl = document.getElementById('pfLoadTitle');
    detailEl = document.getElementById('pfLoadDetail');
    noteEl = document.getElementById('pfLoadNote');
  }

  function clearTimers() {
    clearTimeout(slowTimer);
    clearTimeout(verySlowTimer);
    slowTimer = null;
    verySlowTimer = null;
  }

  function show(stepKey, customDetail) {
    ensureOverlay();
    const t = MESSAGES[getLang()] || MESSAGES.en;
    const pair = t[stepKey] || t.loading;
    titleEl.textContent = pair[0];
    detailEl.textContent = customDetail || pair[1];
    noteEl.className = '';
    if (!navigator.onLine) {
      noteEl.className = 'err';
      noteEl.textContent = t.offline;
    } else {
      noteEl.textContent = t.pleaseWait;
    }
    overlay.classList.add('show');
    clearTimers();
    slowTimer = setTimeout(() => {
      if (!overlay.classList.contains('show')) return;
      noteEl.className = 'warn';
      noteEl.textContent = navigator.onLine ? t.slowNet : t.offline;
    }, 4000);
    verySlowTimer = setTimeout(() => {
      if (!overlay.classList.contains('show')) return;
      noteEl.className = 'warn';
      noteEl.textContent = navigator.onLine ? t.verySlow : t.offline;
    }, 12000);
  }

  function hide() {
    clearTimers();
    if (overlay) overlay.classList.remove('show');
  }

  window.PFLoading = { show, hide, messages: MESSAGES };

  // Automatically intercept key customer API fetch() requests (skipping silent background polling)
  const origFetch = window.fetch ? window.fetch.bind(window) : null;
  if (origFetch) {
    window.fetch = async (input, init) => {
      const url = typeof input === 'string' ? input : (input && input.url ? input.url : '');
      const method = ((init && init.method) || 'GET').toUpperCase();
      let key = null;
      if (url.includes('/api/draft/upload')) key = 'uploading';
      else if (url.includes('/api/draft/merge')) key = 'merging';
      else if (url.includes('/api/geofence/check')) key = 'geofence';
      else if (url.includes('/api/customer/session') && method === 'POST') key = 'session';
      else if (url.includes('/submit') && method === 'POST') key = 'submitting';
      else if (url.includes('/cancel') && method === 'POST') key = 'cancel';
      else if (url.includes('/api/saas/') && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) key = 'loading';

      if (!key) return origFetch(input, init);

      activeCount += 1;
      show(key);
      try {
        return await origFetch(input, init);
      } finally {
        activeCount = Math.max(0, activeCount - 1);
        if (activeCount === 0) hide();
      }
    };
  }

  // Show loading screen on explicit form submits
  document.addEventListener('submit', () => {
    show('loading');
  });

  // Show loading screen on every internal navigation link click (redirecting to a page)
  document.addEventListener('click', (ev) => {
    const link = ev.target && ev.target.closest ? ev.target.closest('a[href]') : null;
    if (link) {
      const href = (link.getAttribute('href') || '').trim();
      const target = (link.getAttribute('target') || '').toLowerCase();
      if (
        href &&
        !href.startsWith('#') &&
        !href.startsWith('javascript:') &&
        !href.startsWith('mailto:') &&
        !href.startsWith('tel:') &&
        !link.hasAttribute('download') &&
        target !== '_blank' &&
        !href.includes('download=1') &&
        !href.includes('/download/') &&
        !ev.ctrlKey && !ev.metaKey && !ev.shiftKey
      ) {
        const label = (link.textContent || '').trim().slice(0, 40);
        show('loading', label ? `Redirecting: ${label}…` : undefined);
      }
      return;
    }

    // Show instant loading feedback on every action/primary/submit button click
    const btn = ev.target && ev.target.closest ? ev.target.closest('button') : null;
    if (!btn || btn.disabled) return;
    if (
      btn.id === 'userThemeBtn' ||
      btn.id === 'userLangBtn' ||
      btn.id === 'adminThemeBtn' ||
      btn.id === 'saThemeBtn' ||
      btn.id === 'pwToggle' ||
      btn.classList.contains('sb-link') ||
      btn.classList.contains('tab-btn') ||
      btn.classList.contains('crop-filter-btn') ||
      btn.classList.contains('exp-preset')
    ) {
      return;
    }
    const text = (btn.textContent || '').trim().slice(0, 45);
    const lower = text.toLowerCase();
    // Skip blocking overlay for instant in-memory modal / scroll / close buttons
    if (
      lower === 'manage admin' ||
      lower === 'manage' ||
      lower === 'close' ||
      lower.includes('top') ||
      lower.includes('bottom') ||
      lower === 'enable all' ||
      lower === 'disable all'
    ) {
      return;
    }
    let key = 'loading';
    if (lower.includes('print')) key = 'printing';
    else if (lower.includes('upload') || lower.includes('crop')) key = 'uploading';
    else if (lower.includes('merge')) key = 'merging';
    else if (lower.includes('cancel')) key = 'cancel';
    else if (lower.includes('location') || lower.includes('detect')) key = 'geofence';

    // Only treat a button as a form submit if it explicitly has type="submit"
    // OR has no type attribute while actually inside a <form>.
    const rawType = (btn.getAttribute('type') || '').toLowerCase();
    const isFormSubmit = rawType === 'submit' || (!rawType && Boolean(btn.closest('form')));

    // Show briefly immediately; if a real fetch/submit starts, that keeps it open until done.
    show(key, text ? `Processing: ${text}…` : undefined);
    setTimeout(() => {
      if (activeCount === 0 && !isFormSubmit) {
        hide();
      }
    }, 900);
  });

  // Hide overlay cleanly if user navigates back (bfcache)
  window.addEventListener('pageshow', () => {
    activeCount = 0;
    hide();
  });
})();
