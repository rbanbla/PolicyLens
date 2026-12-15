(() => {
  const form = document.querySelector('[data-upload-form]');
  if (!form) return;
  const input = form.querySelector('input[type=file]');
  const zone = form.querySelector('.dropzone');
  const name = form.querySelector('[data-file-name]');
  const status = form.querySelector('[data-upload-status]');
  const idle = name.textContent;
  function showFile() {
    name.textContent = input.files[0]?.name || idle;
  }
  input.addEventListener('change', showFile);
  zone.addEventListener('dragover', event => {event.preventDefault(); zone.classList.add('is-dragging');});
  zone.addEventListener('dragleave', () => zone.classList.remove('is-dragging'));
  zone.addEventListener('drop', event => {
    event.preventDefault();
    zone.classList.remove('is-dragging');
    if (event.dataTransfer.files.length) {
      input.files = event.dataTransfer.files;
      showFile();
    }
  });
  form.addEventListener('submit', event => {
    if (!input.files.length && !form.elements.text.value.trim()) {
      event.preventDefault();
      status.textContent = form.dataset.needInput;
      return;
    }
    const button = form.querySelector('[data-upload-submit]');
    button.disabled = true;
    button.textContent = form.dataset.busy;
    status.textContent = form.dataset.wait;
    showReading();
  });
})();

// Covers a wait for the server: the analysis inside the upload post, and the issue step on page 3.
let readingTimer = null;
function showReading() {
  const screen = document.querySelector('[data-reading]');
  if (!screen || readingTimer) return;
  screen.hidden = false;
  const tips = [...screen.querySelectorAll('.reading-tips span')];
  let index = 0;
  readingTimer = setInterval(() => {
    tips[index].classList.remove('is-shown');
    index = (index + 1) % tips.length;
    tips[index].classList.add('is-shown');
  }, 2600);
}
function hideReading() {
  const screen = document.querySelector('[data-reading]');
  if (!screen) return;
  clearInterval(readingTimer);
  readingTimer = null;
  screen.hidden = true;
}
// Coming back with the browser's back button restores the page as it was left; hide the screen again.
window.addEventListener('pageshow', event => {
  if (event.persisted) hideReading();
});
if (!document.querySelector('[data-reading]')?.hidden) showReading();  // Drawn open by the server; start the tips.

// A picked news item or demo document starts the analysis in this post.
document.querySelectorAll('[data-start]').forEach(start => start.addEventListener('submit', event => {
  // Block a second start while the first one is analyzed; disabling the button would drop its value.
  if (start.dataset.sent) return event.preventDefault();
  start.dataset.sent = '1';
  event.submitter.textContent = start.dataset.busy;
  showReading();
}));

(() => {
  const box = document.querySelector('[data-latest]');
  if (!box) return;
  // Loaded after the page, so a slow briefing API never holds up the upload form; with no policies the panel stays hidden.
  fetch(box.dataset.url, {credentials: 'same-origin'})
    .then(response => response.ok ? response.text() : '')
    .then(html => {
      box.innerHTML = html;
      const list = box.querySelector('[data-latest-list]');
      if (!list) return;
      box.closest('[data-latest-panel]').hidden = false;
      choose(list);
    })
    .catch(() => {});

  function choose(list) {
    const cards = [...list.querySelectorAll('[data-open]')];
    // Picking a card only shows its full text under the list; starting needs the confirm button there.
    function show(card, open) {
      card.setAttribute('aria-expanded', open);
      document.getElementById(card.getAttribute('aria-controls')).hidden = !open;
    }
    list.addEventListener('click', event => {
      const card = event.target.closest('[data-open]');
      if (card) {
        const open = card.getAttribute('aria-expanded') !== 'true';
        cards.forEach(other => show(other, false));
        show(card, open);
      }
      const close = event.target.closest('[data-close]');
      if (close) {
        const detail = close.closest('.latest-detail');
        const card = cards.find(other => other.getAttribute('aria-controls') === detail.id);
        show(card, false);
        card.focus();
      }
    });
  }
})();

(() => {
  // Going back to the upload step leaves this review behind, so ask first.
  const link = document.querySelector('[data-leave]');
  const dialog = link && document.getElementById(link.dataset.leave);
  if (!dialog?.showModal) return;
  link.addEventListener('click', event => {
    event.preventDefault();
    dialog.showModal();
  });
  dialog.addEventListener('click', event => {
    // A click on the backdrop targets the dialog too, so tell it from the dialog's own padding by position.
    const box = dialog.getBoundingClientRect();
    const outside = event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
    if (event.target === dialog && outside) dialog.close('stay');
  });
  dialog.addEventListener('close', () => {
    if (dialog.returnValue === 'leave') window.location.assign(link.href);
  });
})();

(() => {
  const toggle = document.querySelector('.lang-switch');
  if (!toggle) return;
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  toggle.addEventListener('click', event => {
    const link = event.target.closest('a');
    if (!link || link.hasAttribute('aria-current')) return;
    // The server draws the page in the new language, so let the highlight slide first, then follow the link.
    event.preventDefault();
    toggle.dataset.lang = link.lang;
    toggle.querySelector('[aria-current]').removeAttribute('aria-current');
    link.setAttribute('aria-current', 'true');
    setTimeout(() => window.location.assign(link.href), reducedMotion ? 0 : 260);
  });
})();

(() => {
  // Phones only: cards rise in as they scroll into view (app.css .reveal). With reduced motion nothing is hidden.
  if (matchMedia('(prefers-reduced-motion: reduce)').matches || !matchMedia('(max-width: 640px)').matches || !('IntersectionObserver' in window)) return;
  const observer = new IntersectionObserver(entries => entries.forEach(entry => {
    if (!entry.isIntersecting) return;
    entry.target.classList.add('is-in');
    observer.unobserve(entry.target);
  }));
  for (const card of document.querySelectorAll('.role-grid>.role-card,.seats>.seat,.readings>.read,.issue-card,.proposal-card')) {
    card.style.setProperty('--i', [...card.parentElement.children].indexOf(card) % 4);  // Stagger within a group, at most four steps.
    card.classList.add('reveal');
    observer.observe(card);
  }
})();

(() => {
  // Tabs inside a card (.seg) show one part of it at a time; app.css hides the other parts on phones.
  document.addEventListener('click', event => {
    const tab = event.target.closest('[data-seg-to]');
    if (!tab) return;
    const card = tab.closest('[data-seg]');
    card.dataset.seg = tab.dataset.segTo;
    for (const other of tab.parentElement.children) other.setAttribute('aria-selected', String(other === tab));
    for (const details of card.querySelectorAll(`[data-panel="${tab.dataset.segTo}"]`)) if (details.tagName === 'DETAILS') details.open = true;
  });
})();

(() => {
  // Phones: a .pager shows one card at a time sideways; the .pager-tabs before it follow the swipe and pick a card.
  const phone = matchMedia('(max-width: 640px)');
  const smooth = matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
  const tabsOf = pager => pager.previousElementSibling?.classList.contains('pager-tabs') ? pager.previousElementSibling : null;
  const shown = pager => {
    const cards = pager.children;
    return cards.length > 1 ? Math.round(pager.scrollLeft / (cards[1].offsetLeft - cards[0].offsetLeft)) : 0;
  };
  const toTop = pager => {
    // After moving to another card, bring its top back under the tabs if the page had been scrolled past it.
    const tabs = tabsOf(pager), top = pager.getBoundingClientRect().top - (tabs ? tabs.offsetHeight : 0);
    if (top < 0) window.scrollBy({top, behavior: smooth});
  };
  const settle = new WeakMap();
  document.addEventListener('scroll', event => {
    const pager = event.target;
    if (!(pager instanceof Element) || !pager.classList.contains('pager')) return;
    const index = shown(pager);
    tabsOf(pager)?.querySelectorAll('a').forEach((tab, i) => tab.toggleAttribute('aria-current', i === index));
    [...pager.children].forEach((card, i) => card.classList.toggle('is-current', i === index));
    clearTimeout(settle.get(pager));
    settle.set(pager, setTimeout(() => toTop(pager), 160));
  }, true);
  document.addEventListener('click', event => {
    const tab = event.target.closest('.pager-tabs a');
    if (!tab || !phone.matches) return;
    const tabs = tab.closest('.pager-tabs'), pager = tabs.nextElementSibling;
    if (!pager?.classList.contains('pager')) return;
    event.preventDefault();
    const card = pager.children[[...tabs.querySelectorAll('a')].indexOf(tab)];
    if (card) pager.scrollTo({left: card.offsetLeft - pager.children[0].offsetLeft, behavior: smooth});
  });
})();

(() => {
  // A tip opens under its chip but is moved sideways to stay on screen, its arrow still pointing at the chip.
  const place = tip => requestAnimationFrame(() => {
    const box = tip.querySelector('.tip-text');
    if (!box || !box.offsetWidth) return;
    const chip = tip.getBoundingClientRect(), margin = 12;
    const left = Math.max(margin, Math.min(chip.left, innerWidth - margin - box.offsetWidth));
    box.style.left = `${left - chip.left}px`;
    box.style.setProperty('--arrow', `${Math.max(12, Math.min(box.offsetWidth - 24, chip.left - left + 14))}px`);
  });
  for (const type of ['mouseover', 'focusin', 'click']) document.addEventListener(type, event => {
    const tip = event.target instanceof Element && event.target.closest('.tip');
    if (tip) place(tip);
  });
})();

