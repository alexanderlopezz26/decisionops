'use strict';

(() => {
  const widget = document.querySelector('[data-whatif-widget]');
  if (!widget) return;
  const endpoint = widget.getAttribute('data-whatif-endpoint');
  const slider = widget.querySelector('[data-whatif-slider]');
  const readout = widget.querySelector('[data-whatif-cap]');
  const body = widget.querySelector('[data-whatif-body]');
  const status = widget.querySelector('[data-whatif-status]');
  const applyInput = widget.querySelector('[data-whatif-apply-input]');
  if (!endpoint || !slider || !body) return;

  let timer = null;
  let controller = null;

  const showSkeleton = () => {
    body.innerHTML = '<tr><td colspan="5"><div class="skeleton-bar"></div></td></tr>';
  };

  const run = async (cap) => {
    if (controller) controller.abort();
    controller = new AbortController();
    showSkeleton();
    if (status) status.textContent = 'Calculating…';
    try {
      const resp = await fetch(`${endpoint}?capacity=${encodeURIComponent(cap)}`, {
        credentials: 'same-origin',
        signal: controller.signal
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      body.textContent = '';
      for (const plan of data.plans || []) {
        const tr = document.createElement('tr');
        for (const val of [plan.strategy, String(plan.impact), String(plan.cases), String(plan.on_time), `${plan.minutes} / ${data.capacity}`]) {
          const td = document.createElement('td');
          td.textContent = val;
          tr.appendChild(td);
        }
        body.appendChild(tr);
      }
      if (status) {
        status.textContent = `Impact gain vs FIFO: +${data.gain_over_fifo} pts · Shortfall: ${data.shortfall} min`;
      }
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      if (status) status.textContent = 'Unable to refresh What-If preview.';
    }
  };

  slider.addEventListener('input', () => {
    if (readout) readout.textContent = `${slider.value} min`;
    if (applyInput) applyInput.value = slider.value;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => run(slider.value), 180);
  });
})();

(() => {
  // Honest submitting state (aria-busy + button label) for long-running planning/scenario/sync forms.
  document.querySelectorAll('form[data-busy-form]').forEach((form) => {
    form.addEventListener('submit', (ev) => {
      const submitter = ev.submitter || form.querySelector('button[type="submit"]');
      if (!submitter) return;
      const busyLabel = submitter.getAttribute('data-busy-label');
      if (busyLabel) {
        submitter.setAttribute('aria-busy', 'true');
        submitter.textContent = busyLabel;
      }
    });
  });

  // Scenario Lab 1-click realistic operational presets.
  const scenForm = document.querySelector('form[data-scenario-form]');
  if (!scenForm) return;
  const presets = {
    reset: {
      name: 'Peak Demand & Absence Stress',
      capacity_scale: '1.0',
      shift_delta_minutes: '0',
      duration_multiplier: '1.0',
      deadline_shift_minutes: '0',
      cost_multiplier: '1.0',
      inject_burst_count: '0',
      inject_burst_effort: '45',
      inject_burst_impact: '85',
      priority_boost_category: '',
      arrival_rate_per_hour: '0.0',
      strict_sla: false,
      enforce_skills: true,
      offlineFirst: false,
    },
    absence: {
      name: 'Specialist Absence Stress',
      capacity_scale: '0.85',
      shift_delta_minutes: '0',
      duration_multiplier: '1.0',
      deadline_shift_minutes: '0',
      cost_multiplier: '1.0',
      inject_burst_count: '0',
      strict_sla: false,
      enforce_skills: true,
      offlineFirst: true,
    },
    overrun: {
      name: 'Duration Overrun (+25%)',
      capacity_scale: '1.0',
      shift_delta_minutes: '0',
      duration_multiplier: '1.25',
      deadline_shift_minutes: '0',
      cost_multiplier: '1.1',
      inject_burst_count: '0',
      strict_sla: false,
      enforce_skills: true,
      offlineFirst: false,
    },
    burst: {
      name: 'Urgent Incident Burst (+5)',
      capacity_scale: '1.0',
      shift_delta_minutes: '0',
      duration_multiplier: '1.0',
      deadline_shift_minutes: '0',
      cost_multiplier: '1.0',
      inject_burst_count: '5',
      inject_burst_effort: '45',
      inject_burst_impact: '90',
      arrival_rate_per_hour: '2.0',
      strict_sla: false,
      enforce_skills: true,
      offlineFirst: false,
    },
    tight_sla: {
      name: 'Tightened SLA (-60 min)',
      capacity_scale: '1.0',
      shift_delta_minutes: '0',
      duration_multiplier: '1.0',
      deadline_shift_minutes: '-60',
      cost_multiplier: '1.0',
      inject_burst_count: '0',
      strict_sla: true,
      enforce_skills: true,
      offlineFirst: false,
    },
  };

  document.querySelectorAll('[data-scenario-preset]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const key = btn.getAttribute('data-scenario-preset');
      const cfg = presets[key];
      if (!cfg) return;
      Object.entries(cfg).forEach(([field, value]) => {
        if (field === 'offlineFirst') return;
        const input = scenForm.querySelector(`[name="${field}"]`);
        if (!input) return;
        if (input.type === 'checkbox') {
          input.checked = Boolean(value);
        } else {
          input.value = String(value);
        }
      });
      const checks = scenForm.querySelectorAll('input[name="disabled_resources"]');
      checks.forEach((chk, idx) => {
        chk.checked = Boolean(cfg.offlineFirst && idx === 0);
      });
      scenForm.classList.remove('preset-applied');
      void scenForm.offsetWidth;
      scenForm.classList.add('preset-applied');
    });
  });
})();
