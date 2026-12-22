(() => {
  if (window.__pwaInstallGuideScriptInitialized) return;
  window.__pwaInstallGuideScriptInitialized = true;

  const guidesIn = (root) => {
    const guides = [];
    if (root.matches?.('[data-pwa-install-guide]')) guides.push(root);
    root.querySelectorAll?.('[data-pwa-install-guide]').forEach((guide) => guides.push(guide));
    return guides;
  };

  const setHidden = (element, hidden) => {
    if (!element) return;
    element.hidden = hidden;
    element.classList.toggle('hidden', hidden);
  };

  const isStandalone = () => window.__pwaAppInstalled === true
    || window.matchMedia('(display-mode: standalone)').matches
    || window.navigator.standalone === true;

  const isDesktop = () => window.matchMedia('(pointer: fine)').matches
    || (window.innerWidth >= 1024 && Number(window.navigator.maxTouchPoints || 0) === 0);

  const isIosDevice = () => /iPhone|iPad|iPod/i.test(window.navigator.userAgent)
    || (window.navigator.platform === 'MacIntel' && window.navigator.maxTouchPoints > 1);

  const wasDismissed = (guide) => {
    if (guide.dataset.pwaInstallGuide === 'profile') return false;
    try {
      return window.localStorage.getItem('pwa-install-guide-dismissed') === '1';
    } catch (error) {
      return false;
    }
  };

  const updateGuide = (guide) => {
    if (isStandalone() || isDesktop() || wasDismissed(guide)) {
      setHidden(guide, true);
      return;
    }

    setHidden(guide, false);
    const ios = isIosDevice();
    const androidGuide = guide.querySelector('[data-pwa-guide-android]');
    const iosGuide = guide.querySelector('[data-pwa-guide-ios]');
    const installButton = guide.querySelector('[data-pwa-install-button]');
    const androidSteps = guide.querySelector('[data-pwa-android-steps]');
    const hasNativePrompt = !ios && Boolean(window.__deferredPwaPrompt);

    setHidden(iosGuide, !ios);
    setHidden(androidGuide, ios);
    setHidden(installButton, !hasNativePrompt);
    setHidden(androidSteps, hasNativePrompt);
  };

  const initializeGuide = (guide) => {
    if (guide.dataset.initialized === '1') {
      updateGuide(guide);
      return;
    }
    guide.dataset.initialized = '1';

    const dismissButton = guide.querySelector('[data-pwa-guide-dismiss]');
    dismissButton?.addEventListener('click', () => {
      try {
        window.localStorage.setItem('pwa-install-guide-dismissed', '1');
      } catch (error) {
        // Keep the guide dismissible for this page even when storage is unavailable.
      }
      setHidden(guide, true);
    });

    const installButton = guide.querySelector('[data-pwa-install-button]');
    installButton?.addEventListener('click', async () => {
      const deferredPrompt = window.__deferredPwaPrompt;
      if (!deferredPrompt) {
        updateGuide(guide);
        return;
      }

      installButton.disabled = true;
      try {
        await deferredPrompt.prompt();
        await deferredPrompt.userChoice;
      } catch (error) {
        // If the browser prompt fails, the manual Android steps remain available.
      } finally {
        if (window.__deferredPwaPrompt === deferredPrompt) window.__deferredPwaPrompt = null;
        installButton.disabled = false;
        window.dispatchEvent(new Event('pwa-install-prompt-available'));
      }
    });

    updateGuide(guide);
  };

  const initializeGuides = (root = document) => {
    guidesIn(root).forEach(initializeGuide);
  };

  const refreshGuides = () => initializeGuides(document);

  document.addEventListener('DOMContentLoaded', refreshGuides);
  document.addEventListener('htmx:load', (event) => initializeGuides(event.detail?.elt || event.target));
  window.addEventListener('pwa-install-prompt-available', refreshGuides);
  window.addEventListener('pwa-install-appinstalled', () => {
    guidesIn(document).forEach((guide) => setHidden(guide, true));
  });
  window.addEventListener('resize', refreshGuides, { passive: true });
})();