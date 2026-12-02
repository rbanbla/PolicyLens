(() => {
  const form = document.getElementById('review-runner');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const scroll = document.getElementById('chat-scroll');

  function revealReference() {
    const target = document.getElementById(location.hash.slice(1));
    if (!target) return;
    let parent = target.parentElement;
    while (parent) {
      if (parent.tagName === 'DETAILS') parent.open = true;
      if (parent.tagName === 'DIALOG' && !parent.open) parent.showModal();  // The moderator's notes live in a popup.
      parent = parent.parentElement;
    }
    target.scrollIntoView({behavior: reducedMotion ? 'instant' : 'smooth', block: 'center'});
  }
  // Page 3 opens its document at the first marked clause, not at the title. Runs again when the issues arrive.
  function showFirstMark() {
    const mark = document.querySelector('.bout-layout .paper mark');
    const paper = mark?.closest('.paper');
    if (paper) paper.scrollTop += mark.getBoundingClientRect().top - paper.getBoundingClientRect().top - 60;
  }
  showFirstMark();
  // On narrow screens the stage folds to the issue's name; the button sits outside the part each step redraws, so it stays folded.
  const fold = document.querySelector('.stage-toggle');
  fold?.addEventListener('click', () => {
    const folded = fold.parentElement.classList.toggle('is-folded');
    fold.setAttribute('aria-expanded', String(!folded));
    fold.textContent = folded ? fold.dataset.unfold : fold.dataset.fold;
  });
  window.addEventListener('hashchange', revealReference);
  // A second click on the same link fires no hashchange, yet its popup may have been closed since.
  document.addEventListener('click', event => {
    const link = event.target.closest('a[href^="#"]');
    if (link && link.hash === location.hash) revealReference();
  });
  revealReference();
  if (!form) return;
  if (scroll && !location.hash) scroll.scrollTop = scroll.scrollHeight;  // A debate still going on opens at its latest statement.

  const button = form.querySelector('button');
  const cursor = form.elements.cursor;
  const error = document.getElementById('review-error');
  const label = document.getElementById('review-progress');
  const steps = document.getElementById('review-steps');
  const typing = document.getElementById('typing-message');
  const welcome = document.getElementById('chat-welcome');
  const phase = form.dataset.phase;
  const text = form.dataset;
  let running = false;
  let reloading = false;
  let skipQueued = false;  // The user asked to move on; sent as soon as no step is in flight.
  const addQueued = [];  // Notes the user picked to debate, sent the same way.
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const messageGap = 200;

  function nearBottom() {
    return scroll && scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 130;
  }
  function scrollToLatest(follow) {
    if (scroll && follow) scroll.scrollTo({top: scroll.scrollHeight, behavior: reducedMotion ? 'instant' : 'smooth'});
  }
  function showTyping(state) {
    if (phase !== 'review') showReading();  // The issue and final steps have no chat to watch; the wait screen covers them.
    const follow = nearBottom();
    if (welcome) welcome.hidden = true;
    typing.hidden = false;
    typing.classList.toggle('is-self', state.next_is_self);
    const name = typing.querySelector('[data-typing-name]');
    if (name) {
      name.textContent = state.next_name;
      typing.querySelector('[data-typing-avatar]').textContent = state.next_name.slice(0, 1);
    }
    label.textContent = text.typing.replace('{name}', state.next_name);
    scrollToLatest(follow);
  }
  async function display(state, animate) {
    cursor.value = String(state.cursor);
    error.textContent = state.error;
    const template = document.createElement('template');
    template.innerHTML = state.steps_html;
    let shown = false;
    for (const message of template.content.querySelectorAll('[data-phase]')) {
      if (message.dataset.phase !== phase || document.getElementById(message.id)) continue;
      if (shown && animate && !reducedMotion) await delay(messageGap);
      shown = true;
      const follow = nearBottom();
      if (animate) message.classList.add('message-enter');
      steps.append(message);
      if (welcome) welcome.hidden = true;
      scrollToLatest(follow);
    }
    const issues = document.getElementById('issue-cards');
    if (issues && state.issues_html) {
      issues.innerHTML = state.issues_html;
      showFirstMark();
    }
    const current = document.getElementById('current-issue');
    if (current) current.innerHTML = state.current_issue_html;
    const bar = document.getElementById('skip-bar');
    if (bar) bar.innerHTML = state.skip_html;
    const skip = document.querySelector('[data-skip]');
    if (skip && skipQueued) {
      skip.disabled = true;
      skip.textContent = skip.dataset.queued;
    }
    const added = document.getElementById('new-issues');
    if (added) {
      added.innerHTML = state.new_issues_html;
      document.getElementById('new-issues-section').hidden = !state.new_issues_html.trim();
      const count = added.querySelectorAll('.issue-card').length;
      document.getElementById('notes-count').textContent = count;
      document.getElementById('notes-open').hidden = !count;
      for (const note of added.querySelectorAll('[data-add-note]')) {
        if (!addQueued.includes(note.dataset.addNote)) continue;
        note.disabled = true;
        note.textContent = note.dataset.queued;
      }
    }
  }
  async function request(url, options = {}, animate = false) {
    const response = await fetch(url, {
      ...options, credentials: 'same-origin',
      headers: {Accept: 'application/json'}, cache: 'no-store'
    });
    if (!response.headers.get('content-type')?.includes('application/json')) {
      throw new Error(text.unreachable);
    }
    const state = await response.json();
    if (animate && !reducedMotion) await delay(350);
    typing.hidden = true;
    await display(state, animate);
    if (!response.ok) throw new Error(state.message || state.error || text.paused);
    return state;
  }
  async function start(event) {
    if (event) event.preventDefault();
    if (running) return;
    running = true;
    button.disabled = true;
    button.hidden = true;
    error.textContent = '';
    try {
      let state = await request(form.dataset.statusUrl);
      while (state.next_phase === phase) {
        if (addQueued.length) {
          state = await request(addQueued.shift(), {method: 'POST', body: new FormData(form)});
          continue;
        }
        if (skipQueued) {
          skipQueued = false;
          state = await request(form.dataset.skipUrl, {method: 'POST', body: new FormData(form)});
          continue;
        }
        showTyping(state);
        state = await request(form.action, {method: 'POST', body: new FormData(form)}, true);
      }
      label.textContent = text.done;
      form.hidden = true;
      document.getElementById('phase-next').hidden = false;
      if (phase === 'proposal') {
        reloading = true;  // The finished page is drawn by the server; keep the wait screen until it arrives.
        window.location.reload();
      }
    } catch (problem) {
      error.textContent = problem instanceof TypeError
        ? text.offline
        : problem.message;
      label.textContent = text.saved;
    } finally {
      if (!reloading) hideReading();
      typing.hidden = true;
      running = false;
      skipQueued = false;
      addQueued.length = 0;
      button.disabled = false;
      button.hidden = false;
      button.textContent = text.retry;
    }
  }
  form.addEventListener('submit', start);
  document.addEventListener('click', event => {
    const note = event.target.closest('[data-add-note]');
    if (note && !note.disabled) {
      addQueued.push(note.dataset.addNote);
      note.disabled = true;
      if (running) note.textContent = note.dataset.queued;
      else start();
      return;
    }
    const skip = event.target.closest('[data-skip]');
    if (!skip || skip.disabled) return;
    skipQueued = true;
    skip.disabled = true;
    if (running) skip.textContent = skip.dataset.queued;
    else start();
  });
  const url = new URL(window.location.href);
  const autoStart = url.searchParams.get('start') === '1';
  url.searchParams.delete('start');
  url.searchParams.set('page', phase);
  window.history.replaceState(null, '', url);
  if (autoStart) start();
})();
