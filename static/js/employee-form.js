(() => {
  window.initEmployeeForm = (root = document) => {
    const form = root.querySelector?.('form#employee-form') || (root.matches?.('form#employee-form') ? root : null);
    if (!form) return;
    if (form.dataset.tabsInitialized !== '1') {
      const tabButtons = Array.from(form.querySelectorAll('[data-employee-tab]'));
      const tabPanels = Array.from(form.querySelectorAll('[data-employee-tab-panel]'));
      const activateTab = (name, focus = false) => {
        const selected = tabButtons.find((button) => button.dataset.employeeTab === name);
        if (!selected) return;
        tabButtons.forEach((button) => {
          const isSelected = button === selected;
          button.setAttribute('aria-selected', String(isSelected));
          button.tabIndex = isSelected ? 0 : -1;
          button.classList.toggle('border-primary-600', isSelected);
          button.classList.toggle('text-primary-800', isSelected);
          button.classList.toggle('border-transparent', !isSelected);
          button.classList.toggle('text-slate-600', !isSelected);
          button.classList.toggle('hover:bg-slate-50', !isSelected);
        });
        tabPanels.forEach((panel) => { panel.hidden = panel.dataset.employeeTabPanel !== name; });
        if (focus) selected.focus();
      };
      tabButtons.forEach((button, index) => {
        button.addEventListener('click', () => activateTab(button.dataset.employeeTab));
        button.addEventListener('keydown', (event) => {
          let nextIndex = index;
          if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabButtons.length;
          else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabButtons.length) % tabButtons.length;
          else if (event.key === 'Home') nextIndex = 0;
          else if (event.key === 'End') nextIndex = tabButtons.length - 1;
          else return;
          event.preventDefault();
          activateTab(tabButtons[nextIndex].dataset.employeeTab, true);
        });
      });
      if (tabButtons.length) {
        const initialTab = form.dataset.initialTab || tabButtons.find((button) => button.getAttribute('aria-selected') === 'true')?.dataset.employeeTab;
        activateTab(initialTab || tabButtons[0].dataset.employeeTab);
      }
      form.dataset.tabsInitialized = '1';
    }
    if (form.dataset.initialized === '1') return;
    const role = form.querySelector('#id_role_type');
    const section = form.querySelector('#availability-section');
    const list = form.querySelector('#availability-periods');
    const hidden = form.querySelector('#id_availability_periods');
    const initialScript = form.querySelector('#availability-periods-initial');
    if (!role || !section || !list || !hidden) return;
    form.dataset.initialized = '1';

    function parsePeriods(raw) {
      let parsed = raw;
      for (let i = 0; i < 2 && typeof parsed === 'string'; i++) {
        const trimmed = parsed.trim();
        if (!trimmed) return [];
        try {
          parsed = JSON.parse(trimmed);
        } catch (_) {
          try {
            parsed = JSON.parse(trimmed.replace(/'/g, '"'));
          } catch (_) {
            return [];
          }
        }
      }
      return Array.isArray(parsed) ? parsed : [];
    }

    let initial = initialScript ? parsePeriods(initialScript.textContent) : [];
    if (initial.length === 0 && hidden.value) initial = parsePeriods(hidden.value);

    const renderAvailability = () => {
      section.hidden = role.value !== 'FERIE' && section.dataset.hasError !== 'true';
      if (role.value === 'FERIE' && list.children.length === 0) addPeriod();
    };

    function addPeriod(period = {}) {
      const row = document.createElement('div');
      row.className = 'flex flex-wrap items-center gap-2';
      row.innerHTML = '<label class="text-xs text-slate-600">Ab <input type="date" class="form-input period-start"></label><label class="text-xs text-slate-600">Bis <input type="date" class="form-input period-end"></label><button type="button" class="remove-period rounded-lg px-2 py-1 text-xs font-semibold text-red-700">Entfernen</button>';
      row.querySelector('.period-start').value = period.start || '';
      row.querySelector('.period-end').value = period.end || '';
      row.querySelector('.remove-period').addEventListener('click', () => { row.remove(); syncAvailability(); });
      row.querySelectorAll('input').forEach((input) => {
        input.addEventListener('input', syncAvailability);
        input.addEventListener('change', syncAvailability);
      });
      list.appendChild(row);
      syncAvailability();
    }

    function syncAvailability() {
      hidden.value = JSON.stringify([
        ...past,
        ...Array.from(list.children)
          .map((row) => ({
            start: row.querySelector('.period-start').value,
            end: row.querySelector('.period-end').value,
          }))
          .filter((period) => period.start && period.end),
      ]);
    }

    form.querySelector('#add-availability-period')?.addEventListener('click', () => addPeriod());
    role.addEventListener('change', renderAvailability);
    const today = new Date().toISOString().slice(0, 10);
    const past = initial.filter((period) => period.end < today);
    initial = initial.filter((period) => period.end >= today);
    const pastToggle = form.querySelector('#past-availability-toggle');
    const pastList = form.querySelector('#past-availability-periods');
    const pastCount = form.querySelector('#past-availability-count');
    if (pastCount) pastCount.textContent = past.length;
    if (pastToggle) pastToggle.hidden = past.length === 0;
    past.forEach((period) => {
      const row = document.createElement('div');
      row.className = 'rounded-lg border border-slate-200 bg-white p-2 text-slate-500';
      row.textContent = `${period.start} – ${period.end} (schreibgeschützt)`;
      pastList?.appendChild(row);
    });
    initial.forEach((period) => addPeriod(period));
    syncAvailability();
    renderAvailability();

    const slotPreferenceHidden = form.querySelector('#id_slot_preferences');
    const slotPreferenceList = form.querySelector('#slot-preferences-list');
    const slotPreferenceInitialScript = form.querySelector('#slot-preferences-initial');
    if (slotPreferenceHidden && slotPreferenceList) {
      let slotPreferences = slotPreferenceInitialScript ? parsePeriods(slotPreferenceInitialScript.textContent) : [];
      if (slotPreferences.length === 0 && slotPreferenceHidden.value) slotPreferences = parsePeriods(slotPreferenceHidden.value);

      const syncSlotPreferences = () => {
        slotPreferenceHidden.value = JSON.stringify(Array.from(slotPreferenceList.children).map((row) => ({
          weekday: Number(row.querySelector('.slot-preference-weekday').value),
          part_of_day: row.querySelector('.slot-preference-part').value,
          reason: row.querySelector('.slot-preference-reason').value,
          pause_in_school_holidays: row.querySelector('.slot-preference-pause').checked,
        })));
      };

      const addSlotPreference = (preference = {}) => {
        const row = document.createElement('div');
        row.className = 'grid gap-2 rounded-lg bg-slate-50 p-2 sm:grid-cols-[1fr_1fr_1.2fr_auto_auto] sm:items-end';

        const makeSelect = (labelText, className, options, value) => {
          const label = document.createElement('label');
          label.className = 'text-[11px] font-medium text-slate-600';
          const caption = document.createElement('span');
          caption.className = 'mb-1 block';
          caption.textContent = labelText;
          const select = document.createElement('select');
          select.className = `form-input ${className}`;
          options.forEach(([optionValue, optionLabel]) => {
            const option = document.createElement('option');
            option.value = optionValue;
            option.textContent = optionLabel;
            select.appendChild(option);
          });
          if (value) select.value = value;
          label.append(caption, select);
          return { label, select };
        };

        const weekday = makeSelect('Wochentag', 'slot-preference-weekday', [
          ['0', 'Montag'], ['1', 'Dienstag'], ['2', 'Mittwoch'], ['3', 'Donnerstag'],
          ['4', 'Freitag'], ['5', 'Samstag'], ['6', 'Sonntag'],
        ], String(preference.weekday ?? 0));
        const part = makeSelect('Zeit', 'slot-preference-part', [
          ['MORNING', 'Vormittag'], ['AFTERNOON', 'Nachmittag'], ['FULL', 'Ganzer Tag'],
        ], preference.part_of_day || 'MORNING');

        const reasonLabel = document.createElement('label');
        reasonLabel.className = 'text-[11px] font-medium text-slate-600';
        reasonLabel.textContent = 'Grund (optional)';
        const reason = document.createElement('input');
        reason.type = 'text';
        reason.maxLength = 100;
        reason.className = 'form-input slot-preference-reason mt-1';
        reason.value = preference.reason || '';
        reasonLabel.appendChild(reason);

        const pauseLabel = document.createElement('label');
        pauseLabel.className = 'flex items-center gap-1.5 pb-2 text-[11px] font-medium text-slate-600';
        const pause = document.createElement('input');
        pause.type = 'checkbox';
        pause.className = 'slot-preference-pause h-4 w-4 rounded border-slate-300 text-primary-600';
        pause.checked = preference.pause_in_school_holidays !== false;
        const pauseText = document.createElement('span');
        pauseText.textContent = 'Pause in Schulferien';
        pauseLabel.append(pause, pauseText);

        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'rounded-lg px-2 py-2 text-xs font-semibold text-red-700';
        remove.textContent = 'Entfernen';
        remove.addEventListener('click', () => { row.remove(); syncSlotPreferences(); });

        row.append(weekday.label, part.label, reasonLabel, pauseLabel, remove);
        row.querySelectorAll('select, input').forEach((input) => {
          input.addEventListener('input', syncSlotPreferences);
          input.addEventListener('change', syncSlotPreferences);
        });
        slotPreferenceList.appendChild(row);
        syncSlotPreferences();
      };

      slotPreferences.forEach(addSlotPreference);
      form.querySelector('#add-slot-preference')?.addEventListener('click', () => addSlotPreference());
      syncSlotPreferences();
    }

    const prefHidden = form.querySelector('#id_preferences');
    const prefInitialScript = form.querySelector('#preferences-initial');
    if (!prefHidden) return;
    const levels = [
      { value: 0, label: 'Gern', cls: 'peer-checked:border-emerald-600 peer-checked:bg-emerald-50 peer-checked:text-emerald-800' },
      { value: 3, label: 'Okay', cls: 'peer-checked:border-primary-600 peer-checked:bg-primary-50 peer-checked:text-primary-800' },
      { value: 8, label: 'Ungern', cls: 'peer-checked:border-amber-600 peer-checked:bg-amber-50 peer-checked:text-amber-900' },
      { value: 25, label: 'Notfall', cls: 'peer-checked:border-red-600 peer-checked:bg-red-50 peer-checked:text-red-800' },
    ];
    const parsePreferences = (raw) => {
      let parsed = raw;
      for (let i = 0; i < 2 && typeof parsed === 'string'; i++) {
        const trimmed = parsed.trim();
        if (!trimmed) return {};
        try { parsed = JSON.parse(trimmed); } catch (_) { return {}; }
      }
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
    };
    const nearestLevel = (value) => {
      const number = Number(value);
      if (!Number.isFinite(number) || number <= 0) return 0;
      return levels.reduce((best, current) => Math.abs(current.value - number) < Math.abs(best.value - number) ? current : best).value;
    };
    let preferenceState = prefInitialScript ? parsePreferences(prefInitialScript.textContent) : {};
    if (Object.keys(preferenceState).length === 0 && prefHidden.value) preferenceState = parsePreferences(prefHidden.value);
    const skillRows = Array.from(form.querySelectorAll('[data-skill-row]'));
    const syncPreferences = () => {
      const output = {};
      skillRows.forEach((row) => {
        const checkbox = row.querySelector('input[name="skills"]');
        if (!checkbox?.checked) return;
        const number = Number(preferenceState[checkbox.value]);
        output[checkbox.value] = Number.isFinite(number) && number >= 0 ? number : 0;
      });
      prefHidden.value = JSON.stringify(output);
    };
    const renderPreferences = () => {
      skillRows.forEach((row) => {
        const checkbox = row.querySelector('input[name="skills"]');
        const group = row.querySelector('[data-skill-preference-pills]');
        if (!checkbox || !group) return;
        group.hidden = !checkbox.checked;
        if (!checkbox.checked || group.childElementCount) return;
        group.classList.add('flex', 'flex-nowrap');
        const code = checkbox.value;
        const labelText = checkbox.closest('label')?.querySelector('span')?.textContent?.trim() || code;
        const activeLevel = nearestLevel(preferenceState[code] ?? 0);
        levels.forEach((level) => {
          const pill = document.createElement('label');
          pill.className = 'cursor-pointer';
          const radio = document.createElement('input');
          radio.type = 'radio';
          radio.name = `pref_ui_${code}`;
          radio.value = String(level.value);
          radio.checked = level.value === activeLevel;
          radio.className = 'peer sr-only';
          radio.addEventListener('change', () => {
            preferenceState[code] = level.value;
            syncPreferences();
          });
          const label = document.createElement('span');
          label.className = `inline-flex items-center rounded-lg border border-slate-200 bg-slate-50 px-1.5 py-1 text-[11px] font-medium text-slate-600 transition hover:bg-slate-100 peer-focus-visible:ring-2 peer-focus-visible:ring-primary-500 ${level.cls}`;
          label.textContent = level.label;
          pill.append(radio, label);
          group.appendChild(pill);
        });
      });
      syncPreferences();
    };
    skillRows.forEach((row) => row.querySelector('input[name="skills"]')?.addEventListener('change', renderPreferences));
    renderPreferences();
  };

  window.initEmployeeForm(document);
})();