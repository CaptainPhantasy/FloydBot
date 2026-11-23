function appendSpendingControls() {
  const root = document.querySelector('#provider-library');
  if (!root) return;
  document.querySelectorAll('[data-library-provider]').forEach(card => {
    const p = state.providers.find(p => p.id === card.dataset.libraryProvider);
    if (card.querySelector('[data-cache-cost]')) return;
    const button = document.createElement('button');
    button.dataset.cacheCost = p.id;
    button.textContent = 'Caching & model costs';
    button.onclick = () => editModelCosts(p);
    card.append(button);
  });
  if (document.getElementById('spending-controls')) return;
  const wrap = document.createElement('section');
  wrap.className = 'card spending-card'; wrap.id = 'spending-controls';
  root.after(wrap);
  renderSpending(wrap);
}

async function renderSpending(root) {
  try {
    const result = await api('spending'), budget = result.budget || {};
    if (!root.isConnected) return;
    root.innerHTML = '<h2>Your spending, your choice.</h2><form id="spending-form"><div class="two-col"><label class="field">Cap in USD (blank = unlimited)<input name="amount" type="number" min="0" step="any" placeholder="No limit" value="' + (budget.amount ?? '') + '"></label><label class="field">Applies to<select name="period"><option value="day">Each day</option><option value="month">Each month</option><option value="run">Each task, including its team</option><option value="all">All tracked spending</option></select></label></div><button class="primary">Save my cap</button></form>' +
      '<p>Uses your model prices and reported token usage. Reserves an estimate before each request so parallel bots share the same cap. Provider invoices, subscriptions and outside coding apps are separate.</p>' +
      '<div class="spending-totals"><span>Recorded estimate <strong>$' + result.recorded_cost_usd.toFixed(6) + '</strong></span><span>Unsettled reservations <strong>$' + result.reserved_usd.toFixed(6) + '</strong></span><span>Unpriced requests <strong>' + result.unknown_cost_requests + '</strong></span><button type="button" id="spending-reset">Reset usage…</button></div>' +
      '<div class="usage-models">' + result.models.map(m => '<div class="usage-model"><strong>' + esc(m.model) + '</strong><span>' + m.requests + ' requests · ' + m.input_tokens.toLocaleString() + ' input · ' + m.output_tokens.toLocaleString() + ' output tokens</span><span>' + (m.cache_reported_requests ? m.cache_read_tokens.toLocaleString() + ' cached tokens · ' + m.cache_write_tokens.toLocaleString() + ' cache write tokens · reported for ' + m.cache_reported_requests + '/' + m.requests + ' requests' : 'Cache usage: not reported by provider') + '</span><span>' + (m.unknown_cost_requests ? 'Cost incomplete: ' + m.unknown_cost_requests + ' requests without usable pricing or usage' : 'Estimated cost $' + m.cost_usd.toFixed(6) + (m.cache_reported_requests ? ' · cache savings $' + m.savings_usd.toFixed(6) : '')) + '</span></div>').join('') + '</div>';
    root.querySelector('[name=period]').value = budget.period || 'month';
    $('#spending-form').onsubmit = safe(async e => {
      e.preventDefault();
      const values = Object.fromEntries(new FormData(e.target));
      await api('settings', {budget: {amount: values.amount === '' ? null : Number(values.amount), period: values.period}});
      await refresh(); toast('Your spending cap is saved.'); renderSpending(root);
    });
    $('#spending-reset').onclick = () => {
      dialog('<h2>Reset tracked usage?</h2><p>This clears FLOYDBOT’s local cost and reservation records so a total cap starts again. Provider invoices and subscriptions are not changed. Stop active runs first.</p>', async () => {
        await api('spending-reset', {});
        toast('Tracked usage reset.');
        renderSpending(root); refresh();
      });
      $('#editor-form [type=submit]').textContent = 'Reset usage';
      $('#editor-form [type=submit]').classList.add('danger-fill');
    };
  } catch(e) { root.textContent = e.message; }
}

function editModelCosts(p) {
  const names = modelNames(p);
  dialog('<h2>Caching & costs</h2><label class="field">Model<select name="selected_model">' + names.map(n => '<option value="' + esc(n) + '">' + esc(n) + '</option>').join('') + '</select></label><div id="model-cost-fields"></div>',
    async d => {
      const prices = {};
      ['input', 'output', 'cached_input', 'cache_write', 'cache_write_long'].forEach(k => prices[k] = d[k] === '' ? null : Number(d[k]));
      const choice = {cache_mode: d.cache_mode, cache_ttl: d.cache_ttl, max_output_tokens: d.max_output_tokens === '' ? null : Number(d.max_output_tokens), prices};
      await api('providers', {...p, model_options: {...p.model_options, [d.selected_model]: choice}});
      toast('Model caching and prices saved.');
    });
  const selected = $('#editor [name=selected_model]');
  const draw = () => {
    const o = p.model_options?.[selected.value] || {}, prices = o.prices || {};
    $('#model-cost-fields').innerHTML =
      '<label class="field">Caching<select name="cache_mode"><option value="auto">Automatic for this provider & model</option><option value="provider">Provider managed · no extra cache fields</option><option value="anthropic">Anthropic cache breakpoints</option><option value="openai">OpenAI chat cache routing</option><option value="openai-responses">OpenAI Responses · modern cache controls</option></select></label>' +
      '<label class="field">Cache lifetime<select name="cache_ttl"></select></label><p id="cache-explanation"></p>' +
      '<details class="prompt-layer"><summary>Prices & output allowance<small>USD per million tokens. Blank prices remain unknown.</small></summary>' +
      ['input','output','cached_input','cache_write','cache_write_long'].map((k,i) => '<label class="field">' + ['Input','Output','Cached input','Cache writes · short lifetime','Cache writes · long lifetime'][i] + '<input type="number" min="0" step="any" name="' + k + '" value="' + (prices[k] ?? '') + '" placeholder="Unknown"></label>').join('') +
      '<label class="field">Maximum output tokens<input type="number" min="1" step="1" name="max_output_tokens" value="' + (o.max_output_tokens ?? '') + '" placeholder="Provider default; 8192 when a cap is on"></label></details>';
    const mode = $('#editor [name=cache_mode]'), ttl = $('#editor [name=cache_ttl]');
    mode.value = o.cache_mode || 'auto';
    const lifetime = () => {
      let values = [['auto','Provider/model default']];
      if (mode.value === 'anthropic') values.push(['5m','5 minutes'],['1h','1 hour · higher write cost']);
      if (mode.value === 'openai') values.push(['in_memory','In memory'],['24h','Up to 24 hours']);
      if (mode.value === 'openai-responses') values.push(['30m','30 minutes'],['12h','12 hours · higher write cost']);
      ttl.innerHTML = values.map(([v,l]) => '<option value="'+v+'">'+l+'</option>').join('');
      ttl.value = values.some(([v])=>v===o.cache_ttl) ? o.cache_ttl : 'auto';
      $('#cache-explanation').textContent = 'Stable instructions and tool definitions are reused. New work and memory follow them. Cache hits depend on the provider and its model-specific minimum length. Longer storage can cost more to write; no paid warm-up calls are made.';
    };
    mode.onchange = lifetime; lifetime();
  };
  selected.onchange = draw; draw();
}
