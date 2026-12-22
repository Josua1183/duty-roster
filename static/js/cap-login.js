(() => {
  const initialize = () => {
    const form = document.getElementById('login-form');
    const button = form?.querySelector('button[type="submit"]');
    const tokenInput = form?.querySelector('[name="cap-token"]');
    const result = document.getElementById('login-form-result');
    if (!form || !button || !tokenInput || !result) return;

    let cap;
    try {
      if (typeof window.Cap === 'function') {
        cap = new window.Cap({ apiEndpoint: form.dataset.capApiEndpoint });
      }
    } catch (_) {}

    let solving = false;
    let submitting = false;

    const showError = (message) => {
      const alert = document.createElement('div');
      alert.className = 'mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700';
      alert.setAttribute('role', 'alert');
      alert.textContent = message;
      result.replaceChildren(alert);
    };

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (solving || submitting) return;
      if (!cap) {
        showError('Die Sicherheitsprüfung ist gerade nicht verfügbar. Bitte lade die Seite neu.');
        return;
      }

      solving = true;
      button.disabled = true;
      tokenInput.value = '';
      result.replaceChildren();

      Promise.resolve().then(() => cap.solve()).then((solution) => {
        if (!solution?.success || !solution.token) {
          throw new Error('Cap did not return a token.');
        }

        tokenInput.value = solution.token;
        solving = false;
        if (typeof window.htmx?.trigger !== 'function') {
          throw new Error('HTMX is not available.');
        }
        submitting = true;
        window.htmx.trigger(form, 'cap-submit');
      }).catch(() => {
        solving = false;
        submitting = false;
        tokenInput.value = '';
        button.disabled = false;
        cap.reset?.();
        showError('Die Sicherheitsprüfung konnte nicht abgeschlossen werden. Bitte versuche es erneut.');
      });
    });

    form.addEventListener('htmx:beforeRequest', (event) => {
      if (event.detail.elt !== form) return;
      submitting = true;
      button.disabled = true;
    });

    form.addEventListener('htmx:afterRequest', (event) => {
      if (event.detail.elt !== form) return;
      submitting = false;
      tokenInput.value = '';
      cap?.reset?.();
      button.disabled = false;
    });
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initialize, { once: true });
  } else {
    initialize();
  }
})();