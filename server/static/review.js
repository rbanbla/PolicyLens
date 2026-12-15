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
      parent = parent.parentElement;
    }
    target.scrollIntoView({behavior: reducedMotion ? 'instant' : 'smooth', block: 'center'});
  }
  window.addEventListener('hashchange', revealReference);
  revealReference();
  if (!form) return;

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
  let shownNotes = null;  // The notes HTML last drawn from a status reply.
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const messageGap = 3000;  // Every chat message, the moderator's too, comes 3 s after the one before, time to read it.

  function nearBottom() {
    return scroll && scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 130;
  }
  function scrollToLatest(follow) {
    if (scroll && follow) scroll.scrollTo({top: scroll.scrollHeight, behavior: reducedMotion ? 'instant' : 'smooth'});
  }
  function showTyping(state) {
    if (phase !== 'review') showReading();  // The issue and final steps have no chat to watch; the wait screen covers them.
    typingAs(state.next_name, state.next_avatar, state.next_is_self);
  }
  function typingAs(speaker, picture, isSelf) {
    const follow = nearBottom();
    if (welcome) welcome.hidden = true;
    typing.hidden = false;
    typing.classList.toggle('is-self', isSelf);
    const name = typing.querySelector('[data-typing-name]');
    if (name) {
      name.textContent = speaker;
      const avatar = typing.querySelector('[data-typing-avatar]');
      if (picture) {
        const image = document.createElement('img');
        image.src = picture;
        image.alt = '';
        avatar.replaceChildren(image);
      } else avatar.textContent = speaker.slice(0, 1);
    }
    label.textContent = text.typing.replace('{name}', speaker);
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
      if (shown && animate && !reducedMotion && message.classList.contains('chat-message')) {
        // A step can hold two messages (the moderator's question, then the answer): the second waits too, under its own typing dots.
        typingAs(message.querySelector('.speaker')?.firstChild?.textContent.trim() || '', message.querySelector('.avatar img')?.src, message.classList.contains('is-self'));
        await delay(messageGap);
        typing.hidden = true;
      }
      shown = true;
      const follow = nearBottom();
      if (animate) message.classList.add('message-enter');
      steps.append(message);
      if (welcome) welcome.hidden = true;
      scrollToLatest(follow);
    }
    const issues = document.getElementById('issue-cards');
    if (issues && state.issues_html) issues.innerHTML = state.issues_html;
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
    // Redraw the notes only when they change: a redraw replays their entrance and closes what the user opened.
    if (added && state.new_issues_html !== shownNotes) {
      shownNotes = state.new_issues_html;
      added.innerHTML = state.new_issues_html;
      document.getElementById('new-issues-section').hidden = !state.new_issues_html.trim();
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
    if (!response.ok) throw Object.assign(new Error(state.message || state.error || text.paused), {status: response.status});
    return state;
  }
  async function prepareNext(state) {
    // After the debate the user has nothing left to decide, so the caution step runs while they read; the next page then waits only for what is left.
    label.textContent = text.preparing;
    try {
      while (state.next_phase === 'proposal') {
        const response = await fetch(form.action, {
          method: 'POST', body: new FormData(form), credentials: 'same-origin',
          headers: {Accept: 'application/json'}, cache: 'no-store'
        });
        state = await response.json();
        if (!response.ok) break;  // The next page retries the step and shows the error there.
        cursor.value = String(state.cursor);
      }
    } catch {
      // Left the page or lost the connection: the next page picks up from the saved steps.
    }
    label.textContent = state.next_phase === 'proposal' ? text.done : text.prepared;
  }
  async function start(event) {
    if (event) event.preventDefault();
    if (running) return;
    running = true;
    button.disabled = true;
    button.hidden = true;
    error.textContent = '';
    let waits = 0;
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
        try {
          state = await request(form.action, {method: 'POST', body: new FormData(form)}, true);
          waits = 0;
        } catch (problem) {
          // 409: the step was already taken (drafted ahead on the previous page, another tab, or the server running a survey run); 503: SQLite is still saving it.
          if (![409, 503].includes(problem.status) || ++waits > 60) throw problem;
          await delay(2000);
          const before = state.cursor;
          state = await request(form.dataset.statusUrl);
          if (state.cursor !== before) waits = 0;  // Still moving: only a stall counts toward giving up.
        }
      }
      label.textContent = text.done;
      form.hidden = true;
      document.getElementById('phase-next').hidden = false;
      if (phase === 'proposal') {
        reloading = true;  // The finished page is drawn by the server; keep the wait screen until it arrives.
        window.location.reload();
      } else if (state.next_phase === 'proposal') {
        prepareNext(state);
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
