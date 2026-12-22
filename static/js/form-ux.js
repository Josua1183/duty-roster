(() => {
  const fieldSelector = 'input:not([type="hidden"]), select, textarea, button[data-error-focus]';
  const drawer = () => document.getElementById('app-drawer');
  const drawerContent = () => document.getElementById('drawer-content');
  let returnFocus = null;
  let closeTimer = null;

  const isVisible = (element) => Boolean(element && !element.closest('[hidden]') && element.getClientRects().length);

  const setupErrorFocus = (root = document) => {
    const activeDrawer = drawer();
    const activeRoot = activeDrawer && !activeDrawer.classList.contains('hidden') ? drawerContent() : root;
    if (!activeRoot) return;
    const forms = [];
    if (activeRoot.matches?.('form')) forms.push(activeRoot);
    activeRoot.querySelectorAll?.('form').forEach((form) => forms.push(form));

    forms.forEach((form) => {
      const wrappers = new Set();
      form.querySelectorAll('.form-field-error, [aria-invalid="true"]').forEach((element) => wrappers.add(element));

      const hasErrors = wrappers.size > 0 || form.querySelector('[data-form-error-banner], [data-validation-error]');
      if (!hasErrors) return;

      wrappers.forEach((wrapper) => {
        const controls = wrapper.matches(fieldSelector) ? [wrapper] : Array.from(wrapper.querySelectorAll(fieldSelector));
        controls.forEach((control) => control.setAttribute('aria-invalid', 'true'));
      });

      if (!form.querySelector('[data-form-error-banner]')) {
        const banner = document.createElement('div');
        banner.dataset.formErrorBanner = '1';
        banner.className = 'mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm font-semibold text-red-800';
        banner.setAttribute('role', 'alert');
        banner.textContent = 'Bitte prüfe die markierten Felder.';
        form.prepend(banner);
      }

      if (form.dataset.errorFocusDone === '1') return;
      wrappers.forEach((wrapper) => {
        let details = wrapper.closest('details');
        while (details) {
          details.open = true;
          details = details.parentElement?.closest('details');
        }
      });
      const visibleWrappers = Array.from(wrappers).filter((wrapper) => isVisible(wrapper));
      const firstWrapper = visibleWrappers[0];
      if (!firstWrapper) return;
      const field = visibleWrappers
        .flatMap((wrapper) => wrapper.matches(fieldSelector) ? [wrapper] : Array.from(wrapper.querySelectorAll(fieldSelector)))
        .find(isVisible);
      form.dataset.errorFocusDone = '1';
      const target = field || firstWrapper;
      target.scrollIntoView({ behavior: 'smooth', block: 'center' });
      field?.focus({ preventScroll: true });
    });
  };

  const closeDrawer = () => {
    const panel = drawer();
    if (!panel || panel.classList.contains('hidden')) return;
    clearTimeout(closeTimer);
    const aside = panel.querySelector('[role="dialog"]');
    panel.querySelector('[data-drawer-backdrop]')?.classList.add('opacity-0');
    aside?.classList.add('translate-x-full');
    panel.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('overflow-hidden');
    closeTimer = setTimeout(() => {
      panel.classList.add('hidden');
      drawerContent()?.replaceChildren();
      returnFocus?.focus?.();
      returnFocus = null;
    }, 200);
  };

  const openDrawer = (trigger) => {
    const panel = drawer();
    if (!panel) return;
    clearTimeout(closeTimer);
    returnFocus = trigger || document.activeElement;
    panel.classList.remove('hidden');
    panel.setAttribute('aria-hidden', 'false');
    document.body.classList.add('overflow-hidden');
    panel.querySelector('[data-drawer-backdrop]')?.classList.remove('opacity-0');
    panel.querySelector('[role="dialog"]')?.classList.remove('translate-x-full');
    const title = document.getElementById('drawer-title');
    if (title && trigger?.dataset.drawerTitle) title.textContent = trigger.dataset.drawerTitle;
    if (!drawerContent()?.childElementCount) {
      drawerContent().innerHTML = '<p class="text-sm text-slate-500">Formular wird geladen …</p>';
    }
  };

  document.addEventListener('DOMContentLoaded', () => setupErrorFocus(document), { once: true });
  if (document.readyState !== 'loading') setupErrorFocus(document);

  document.body.addEventListener('htmx:beforeRequest', (event) => {
    const trigger = event.detail.elt?.closest('[data-drawer-trigger]');
    if (!trigger) return;
    drawerContent()?.replaceChildren();
    openDrawer(trigger);
  });
  document.body.addEventListener('htmx:afterSwap', (event) => {
    if (event.detail.target?.id === 'drawer-content') {
      const title = drawerContent()?.querySelector('[data-drawer-title]')?.dataset.drawerTitle;
      const drawerTitle = document.getElementById('drawer-title');
      if (title && drawerTitle) drawerTitle.textContent = title;
      window.initBookingForm?.(drawerContent());
      window.initEmployeeForm?.(drawerContent());
    }
    setupErrorFocus(event.detail.target || document);
  });
  document.body.addEventListener('htmx:load', (event) => setupErrorFocus(event.detail.elt || document));
  document.addEventListener('click', (event) => {
    if (event.target.closest('[data-drawer-close]') || event.target.matches('[data-drawer-backdrop]')) {
      closeDrawer();
    }
    if (event.target.closest('[data-drawer-submit]')) {
      const form = drawerContent()?.querySelector('form[data-drawer-form]');
      if (form) form.requestSubmit();
    }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeDrawer();
  });

  window.closeAppDrawer = closeDrawer;
  window.openAppDrawer = openDrawer;
})();