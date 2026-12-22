(() => {
  const csrfToken = () => {
    const cookie = document.cookie.split('; ').find((value) => value.startsWith('csrftoken='));
    if (cookie) return decodeURIComponent(cookie.split('=').slice(1).join('='));
    return document.querySelector('input[name="csrfmiddlewaretoken"]')?.value || '';
  };

  const base64ToUint8Array = (value) => {
    const padding = '='.repeat((4 - (value.length % 4)) % 4);
    const base64 = (value + padding).replace(/-/g, '+').replace(/_/g, '/');
    const raw = atob(base64);
    return Uint8Array.from(raw, (character) => character.charCodeAt(0));
  };

  const postJson = async (url, payload) => {
    const response = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken(),
      },
      body: JSON.stringify(payload),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || 'Die Anfrage ist fehlgeschlagen.');
    return result;
  };

  const updateDevicePushHint = async () => {
    const hints = document.querySelectorAll('[data-device-push-hint]');
    if (!hints.length || !('Notification' in window) || Notification.permission !== 'granted'
      || !('serviceWorker' in navigator) || !('PushManager' in window)) return;
    try {
      const registration = await navigator.serviceWorker.ready;
      const subscription = await registration.pushManager.getSubscription();
      hints.forEach((hint) => { hint.hidden = Boolean(subscription); });
    } catch (error) {
      // Keep the setup hint visible when this device's push status cannot be checked.
    }
  };

  const initializePanel = (panel) => {
    if (panel.dataset.pushInitialized) return;
    panel.dataset.pushInitialized = 'true';

    const status = panel.querySelector('[data-push-status]');
    const blocked = panel.querySelector('[data-push-blocked]');
    const iphoneHint = panel.querySelector('[data-push-iphone-hint]');
    const unavailable = panel.querySelector('[data-push-unavailable]');
    const enableButton = panel.querySelector('[data-push-enable]');
    const activeControls = panel.querySelector('[data-push-active]');
    const testButton = panel.querySelector('[data-push-test]');
    const disableButton = panel.querySelector('[data-push-disable]');
    const iosDevice = /iPhone|iPad|iPod/i.test(navigator.userAgent)
      || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const standalone = navigator.standalone === true
      || window.matchMedia('(display-mode: standalone)').matches;

    const setStatus = (message) => {
      status.textContent = message;
    };

    const setLinked = (linked) => {
      activeControls.classList.toggle('hidden', !linked);
      enableButton.hidden = linked;
    };

    const updatePermissionWarning = () => {
      blocked.hidden = !('Notification' in window) || Notification.permission !== 'denied';
    };

    const setBusy = (busy) => {
      [enableButton, testButton, disableButton].forEach((button) => {
        if (button) button.disabled = busy;
      });
    };

    const currentSubscription = async () => {
      const registration = await navigator.serviceWorker.ready;
      return registration.pushManager.getSubscription();
    };

    const updateStatus = async () => {
      updatePermissionWarning();
      const publicKey = panel.dataset.publicKey;
      if (iosDevice && (!('PushManager' in window) || !standalone)) {
        iphoneHint.hidden = false;
      }
      if (!publicKey) {
        unavailable.hidden = false;
        enableButton.hidden = true;
        setStatus('Push ist noch nicht auf dem Server konfiguriert.');
        return;
      }
      if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
        unavailable.hidden = false;
        enableButton.hidden = true;
        setStatus('Dieser Browser unterstützt Push-Benachrichtigungen nicht.');
        return;
      }
      try {
        const subscription = await currentSubscription();
        const endpointsNode = panel.querySelector('#push-subscription-endpoints');
        const knownEndpoints = endpointsNode ? JSON.parse(endpointsNode.textContent) : [];
        const linked = Boolean(subscription && knownEndpoints.includes(subscription.endpoint));
        setLinked(linked);
        setStatus(linked ? 'Dieses Gerät ist verknüpft.' : 'Push ist auf diesem Gerät noch nicht aktiviert.');
      } catch (error) {
        unavailable.hidden = false;
        enableButton.hidden = true;
        setStatus('Der Push-Status konnte nicht geprüft werden.');
      }
    };

    enableButton.addEventListener('click', async () => {
      setBusy(true);
      try {
        const permission = await Notification.requestPermission();
        updatePermissionWarning();
        if (permission !== 'granted') throw new Error('Bitte erlaube Benachrichtigungen in den Geräteeinstellungen.');
        const registration = await navigator.serviceWorker.ready;
        const subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: base64ToUint8Array(panel.dataset.publicKey),
        });
        await postJson(panel.dataset.subscribeUrl, {
          ...subscription.toJSON(),
          device_label: navigator.userAgentData?.platform || navigator.platform || 'Dieses Gerät',
        });
        setLinked(true);
        setStatus('Push wurde für dieses Gerät aktiviert.');
      } catch (error) {
        setStatus(error.message || 'Push konnte nicht aktiviert werden.');
      } finally {
        setBusy(false);
      }
    });

    testButton.addEventListener('click', async () => {
      setBusy(true);
      try {
        await postJson(panel.dataset.testUrl, {});
        setStatus('Die Test-Benachrichtigung wurde gesendet.');
      } catch (error) {
        setStatus(error.message || 'Die Test-Benachrichtigung konnte nicht gesendet werden.');
      } finally {
        setBusy(false);
      }
    });

    disableButton.addEventListener('click', async () => {
      setBusy(true);
      setLinked(false);
      setStatus('Push wird auf diesem Gerät deaktiviert …');
      try {
        const subscription = await currentSubscription();
        if (subscription) {
          await postJson(panel.dataset.unsubscribeUrl, { endpoint: subscription.endpoint });
          await subscription.unsubscribe();
        }
        await updateStatus();
        setStatus('Push wurde auf diesem Gerät deaktiviert.');
      } catch (error) {
        await updateStatus();
        setStatus(error.message || 'Push konnte nicht deaktiviert werden.');
      } finally {
        setBusy(false);
      }
    });

    updateStatus();
  };

  const initializePanels = (root) => {
    if (root.matches?.('[data-push-panel]')) initializePanel(root);
    root.querySelectorAll?.('[data-push-panel]').forEach(initializePanel);
  };

  document.addEventListener('DOMContentLoaded', () => {
    initializePanels(document);
    updateDevicePushHint();
  });
  document.addEventListener('htmx:afterSettle', (event) => {
    initializePanels(event.target);
    updateDevicePushHint();
  });
})();