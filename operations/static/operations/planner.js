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
