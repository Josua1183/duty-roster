(() => {
  window.initBookingForm = (root = document) => {
    const form = root.querySelector?.('form#booking-form') || (root.matches?.('form#booking-form') ? root : null);
    if (!form || form.dataset.initialized === '1') return;
    form.dataset.initialized = '1';
    const linkList = form.querySelector('#booking-links');
    const addLink = form.querySelector('#add-booking-link');
    const totalForms = form.querySelector('[name="links-TOTAL_FORMS"]');
    addLink?.addEventListener('click', () => {
      const index = Number(totalForms.value);
      const template = linkList.querySelector('.booking-link-row');
      if (!template) return;
      const row = template.cloneNode(true);
      row.classList.remove('hidden');
      row.querySelectorAll('input').forEach((input) => {
        input.name = input.name.replace(/links-\d+-/, `links-${index}-`);
        input.id = input.id.replace(/links-\d+-/, `links-${index}-`);
        if ((input.type !== 'hidden' && input.type !== 'checkbox') || input.name.endsWith('-id')) input.value = '';
        if (input.type === 'checkbox') input.checked = false;
      });
      row.querySelectorAll('label').forEach((label) => {
        if (label.htmlFor) label.htmlFor = label.htmlFor.replace(/links-\d+-/, `links-${index}-`);
      });
      row.querySelectorAll('.text-red-600').forEach((error) => error.remove());
      row.appendChild(document.createElement('span'));
      linkList.append(row);
      totalForms.value = index + 1;
    });
    linkList?.addEventListener('click', (event) => {
      const button = event.target.closest('.remove-booking-link');
      if (!button) return;
      const row = button.closest('.booking-link-row');
      const deletion = row.querySelector('input[type="checkbox"][name$="-DELETE"]');
      const existing = Boolean(row.querySelector('input[type="hidden"][name$="-id"]')?.value);
      if (existing && deletion) deletion.checked = true;
      if (!existing) row.querySelectorAll('input:not([type="hidden"])').forEach((input) => {
        if (input.type === 'checkbox') input.checked = false;
        else input.value = '';
      });
      row.classList.add('hidden');
    });
    const group = form.querySelector('#id_group_profile');
    const name = form.querySelector('#id_custom_name');
    const guests = form.querySelector('#id_guest_count');
    const arrival = form.querySelector('#id_arrival_meal');
    const departure = form.querySelector('#id_departure_meal');
    const enabled = form.querySelector('#id_use_historical_recommendation');
    const box = form.querySelector('#recommendation');
    if (!group || !name || !guests || !box || !enabled) return;
    let arrivalTouched = Boolean(arrival?.value);
    let departureTouched = Boolean(departure?.value);
    arrival?.addEventListener('change', () => { arrivalTouched = true; });
    departure?.addEventListener('change', () => { departureTouched = true; });
    const fillName = () => {
      if (group.value && !name.value) name.value = group.options[group.selectedIndex].text.trim();
    };
    const recommend = async () => {
      if (!group.value || !guests.value) { box.classList.add('hidden'); return; }
      if (!enabled.checked) {
        box.textContent = 'Historische Empfehlung deaktiviert – es gelten die Standard-Regeln';
        box.classList.remove('hidden');
        box.classList.add('opacity-50');
        return;
      }
      box.classList.remove('opacity-50');
      try {
        const url = new URL(form.dataset.recommendationUrl, window.location.origin);
        url.searchParams.set('group', group.value);
        url.searchParams.set('guests', guests.value);
        const response = await fetch(url);
        const data = await response.json();
        box.textContent = data.found
          ? `Historische Empfehlung (${data.matched_guests} Gäste, ${data.matched_stay_year}): ${data.recommended_k}× K, ${data.recommended_s}× S${data.recommended_h != null ? ', ' + data.recommended_h + '× H' : ''}${data.notes ? ' – ' + data.notes : ''}`
          : 'Für diese Gruppe gibt es noch keinen historischen Aufenthalt.';
        box.classList.remove('hidden');
        if (data.found) {
          if (arrival && !arrivalTouched && data.arrival_meal) arrival.value = data.arrival_meal;
          if (departure && !departureTouched && data.departure_meal) departure.value = data.departure_meal;
        }
      } catch (_) {}
    };
    enabled.addEventListener('change', () => { if (group.value && guests.value) recommend(); });
    group.addEventListener('change', fillName);
    group.addEventListener('change', recommend);
    guests.addEventListener('input', recommend);
  };

  window.initBookingForm(document);
})();