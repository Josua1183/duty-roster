(() => {
  const activeRequests = new Set();

  const setProgressActive = (active) => {
    document.getElementById('htmx-progress')?.classList.toggle('is-active', active);
  };

  document.addEventListener('htmx:beforeRequest', (event) => {
    const request = event.detail?.xhr;
    if (request) activeRequests.add(request);
    setProgressActive(true);
  });

  const finishRequest = (event) => {
    const request = event.detail?.xhr;
    if (request && !activeRequests.delete(request)) return;
    if (!activeRequests.size) setProgressActive(false);
  };

  document.addEventListener('htmx:afterRequest', finishRequest);
  document.addEventListener('htmx:responseError', finishRequest);

  const activateTab = (target) => {
    const selectedTab = target.closest?.('[data-simple-bottom-tab]');
    if (!selectedTab) return;

    document.querySelectorAll('[data-simple-bottom-tab]').forEach((tab) => {
      const selected = tab === selectedTab;
      tab.classList.toggle('text-primary-700', selected);
      tab.classList.toggle('text-slate-600', !selected);
      if (selected) tab.setAttribute('aria-current', 'page');
      else tab.removeAttribute('aria-current');
    });
  };

  document.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    activateTab(event.target);
  }, { passive: true });
  document.addEventListener('click', (event) => activateTab(event.target));
})();