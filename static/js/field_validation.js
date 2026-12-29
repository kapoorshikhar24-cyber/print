/**
 * PrintFlow Express — Global Field-Level Input Validation & Security Guard.
 *
 * Enforces strict client-side typing/paste rules matching server-side validation:
 *  - Name fields:  letters (English + Unicode/Devanagari), spaces, ".", "'", "-" ONLY (NO digits!).
 *  - Phone/Number: digits (0-9) ONLY (NO letters or symbols!).
 *
 * Also adds subtle inline feedback when invalid characters are blocked.
 */
(() => {
  const NAME_STRIP_RE = /[^A-Za-z\u00C0-\u024F\u0900-\u097F .'\-]/g;
  const DIGIT_STRIP_RE = /[^0-9]/g;

  function ensureStyle() {
    if (document.getElementById('pfFieldValStyle')) return;
    const style = document.createElement('style');
    style.id = 'pfFieldValStyle';
    style.textContent = `
      .pf-field-invalid {
        border-color: #ef4444 !important;
        box-shadow: 0 0 0 3px rgba(239, 68, 68, 0.14) !important;
      }
      .pf-field-hint {
        display: block;
        margin-top: 0.28rem;
        font-size: 0.74rem;
        font-weight: 600;
        color: #dc2626;
        line-height: 1.3;
      }
    `;
    document.head.appendChild(style);
  }

  function showHint(el, msg) {
    ensureStyle();
    el.classList.add('pf-field-invalid');
    let hint = el.parentElement ? el.parentElement.querySelector(`.pf-field-hint[data-for="${el.id || el.name}"]`) : null;
    if (!hint && el.parentElement) {
      hint = document.createElement('small');
      hint.className = 'pf-field-hint';
      hint.setAttribute('data-for', el.id || el.name || 'field');
      hint.setAttribute('role', 'alert');
      el.insertAdjacentElement('afterend', hint);
    }
    if (hint) hint.textContent = msg;
    clearTimeout(el._pfHintTimer);
    el._pfHintTimer = setTimeout(() => {
      el.classList.remove('pf-field-invalid');
      if (hint) hint.remove();
    }, 2600);
  }

  function detectKind(el) {
    if (!el || el.tagName !== 'INPUT') return null;
    const explicit = (el.getAttribute('data-validate') || '').toLowerCase();
    if (explicit === 'name' || explicit === 'phone' || explicit === 'digits') return explicit;

    const type = (el.getAttribute('type') || 'text').toLowerCase();
    if (['password', 'email', 'url', 'file', 'checkbox', 'radio', 'hidden', 'date', 'time', 'color', 'range', 'submit', 'button'].includes(type)) {
      return null;
    }

    const idName = `${el.id || ''} ${el.name || ''}`.toLowerCase();

    // Phone / Mobile / Digits-only inputs
    if (
      type === 'tel' ||
      /\b(phone|mobile|whatsapp|contact_no|pincode|zip|otp)\b/.test(idName) ||
      /(customerphone|expphone|supphone|admphone)/.test(idName)
    ) {
      return 'phone';
    }

    // Strict person-name inputs (intentionally exclude username, shop_name, filename, hostname)
    if (
      /(customername|customer_name|expname|displayname|display_name|fullname|full_name|contactname|contact_name)/.test(idName)
    ) {
      return 'name';
    }

    return null;
  }

  function bindField(el) {
    if (el.dataset.pfValBound === '1') return;
    const kind = detectKind(el);
    if (!kind) return;
    el.dataset.pfValBound = '1';

    if (kind === 'name') {
      el.setAttribute('maxlength', el.getAttribute('maxlength') || '80');
      el.setAttribute('pattern', "[A-Za-z\\u00C0-\\u024F\\u0900-\\u097F .'\\-]+");
      el.setAttribute('title', 'Letters only — numbers are not allowed.');
      el.addEventListener('input', () => {
        const raw = el.value;
        const cleaned = raw.replace(NAME_STRIP_RE, '');
        if (cleaned !== raw) {
          const pos = Math.max(0, (el.selectionStart || raw.length) - (raw.length - cleaned.length));
          el.value = cleaned;
          try { el.setSelectionRange(pos, pos); } catch (_e) {}
          showHint(el, 'Name field accepts letters only — numbers are not allowed.');
        }
      });
    } else if (kind === 'phone' || kind === 'digits') {
      el.setAttribute('inputmode', 'numeric');
      el.setAttribute('pattern', '[0-9]*');
      if (kind === 'phone' && !el.getAttribute('maxlength')) {
        el.setAttribute('maxlength', '15');
      }
      el.setAttribute('title', 'Numbers only (0-9) — letters are not allowed.');
      el.addEventListener('input', () => {
        const raw = el.value;
        const cleaned = raw.replace(DIGIT_STRIP_RE, '');
        if (cleaned !== raw) {
          const pos = Math.max(0, (el.selectionStart || raw.length) - (raw.length - cleaned.length));
          el.value = cleaned;
          try { el.setSelectionRange(pos, pos); } catch (_e) {}
          showHint(el, 'This field accepts numbers (0-9) only — letters are not allowed.');
        }
      });
    }
  }

  function scanAll(root) {
    (root || document).querySelectorAll('input').forEach(bindField);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => scanAll(document));
  } else {
    scanAll(document);
  }

  // Catch dynamically rendered inputs (modals, AJAX tables)
  if (typeof MutationObserver !== 'undefined') {
    const obs = new MutationObserver((mutations) => {
      for (const m of mutations) {
        for (const node of m.addedNodes) {
          if (node.nodeType === 1) {
            if (node.tagName === 'INPUT') bindField(node);
            else if (node.querySelectorAll) scanAll(node);
          }
        }
      }
    });
    obs.observe(document.documentElement, { childList: true, subtree: true });
  }
})();
