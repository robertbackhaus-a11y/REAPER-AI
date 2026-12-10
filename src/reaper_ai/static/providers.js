// Copyright (c) 2026 Robert Backhaus

// L05: global model-provider settings (endpoints, API keys, connection check) and the
// provider-dependent model configuration of a project. API keys are only ever sent to
// the REAPER-AI API in an explicit save request; they are never kept in the page, in
// localStorage, or in sessionStorage, and the API never returns them.
'use strict';

(function (root) {
  const locationLabels = { local: 'lokal', cloud: 'Cloud' };
  const sourceLabels = { credential_store: 'Windows Credential Manager', environment: 'Umgebungsvariable' };
  const endpointSources = {
    settings: 'globale Einstellung', environment: 'Umgebungsvariable REAPER_OLLAMA_URL',
    default: 'Standard', official: 'offizieller Endpoint, nicht änderbar',
  };
  const providerLabels = { ollama: 'Ollama', openai: 'OpenAI', anthropic: 'Anthropic' };
  // Form fields of the provider parameters (provider_options); Ollama keeps its project columns.
  const fields = {
    openai: { max_output_tokens: ['oa-max-output-tokens', 'int'], reasoning_effort: ['oa-reasoning-effort', 'text'],
              temperature: ['oa-temperature', 'number'], top_p: ['oa-top-p', 'number'] },
    anthropic: { max_tokens: ['an-max-tokens', 'int'], effort: ['an-effort', 'text'], thinking: ['an-thinking', 'text'],
                 thinking_display: ['an-thinking-display', 'text'] },
  };

  // --- pure helpers (no DOM) ---

  // Raw form values -> provider_options. Empty fields are omitted, so the provider default applies.
  function providerOptions(provider, values) {
    const spec = fields[provider]; const result = {};
    if (!spec) return result;
    for (const [key, [, type]] of Object.entries(spec)) {
      const raw = String(values[key] ?? '').trim();
      if (!raw) continue;
      if (type === 'text') { result[key] = raw; continue; }
      const number = Number(raw);
      if (!Number.isFinite(number) || (type === 'int' && !Number.isInteger(number))) throw Error(`${key}: ungültige Zahl`);
      result[key] = number;
    }
    return result;
  }

  // Understandable hint for a provider or connection error message (the message itself is already redacted).
  function errorHint(message) {
    const text = String(message || '');
    if (/Credential not configured/i.test(text)) return 'Kein API-Key hinterlegt: unter „Modell-Provider (global)“ speichern oder Umgebungsvariable setzen.';
    if (/HTTP 401|authentication/i.test(text)) return 'API-Key ungültig, abgelaufen oder widerrufen.';
    if (/HTTP 403|permission/i.test(text)) return 'Der API-Key hat keine Berechtigung für diese Anfrage.';
    if (/HTTP 402|quota|billing|spend/i.test(text)) return 'Kontingent oder Abrechnung beim Provider prüfen.';
    if (/HTTP 429|rate/i.test(text)) return 'Rate-Limit erreicht; später erneut versuchen.';
    if (/sent only to|endpoint must/i.test(text)) return 'Endpoint ist für diesen Provider nicht zulässig.';
    if (/timed out|failed:|connect|refused|10061|unreachable|getaddrinfo|Name or service/i.test(text)) return 'Endpoint nicht erreichbar. Läuft der Dienst (bei Ollama z. B. „ollama serve“)?';
    if (/HTTP 5\d\d|overloaded/i.test(text)) return 'Störung beim Provider; später erneut versuchen.';
    return '';
  }

  // Thinking/effort support of one Anthropic model: true, false, or undefined (not reported).
  function supported(capabilities, model, group, value) {
    const flags = capabilities?.[model]?.[group];
    return flags && typeof flags[value] === 'boolean' ? flags[value] : undefined;
  }

  // --- DOM wiring (browser only; uses $, request and info from app.js at call time) ---
  let providerInfo = [], byId = {}, storeInfo = null, savedProject = null, loadToken = 0;
  let modelList = { provider: '', ok: false, models: [], capabilities: {} };

  function formProvider() { return $('project-provider').value || 'ollama'; }
  function label(provider) { return byId[provider]?.label || providerLabels[provider] || provider; }
  function withHint(message) { const hint = errorHint(message); return hint ? `${message} – ${hint}` : message; }

  async function loadProviders() {
    try {
      const data = await request('/providers');
      providerInfo = data.providers || []; byId = Object.fromEntries(providerInfo.map(item => [item.provider, item])); storeInfo = data.credential_store || null;
      info('provider-store-note', storeInfo?.available
        ? `API-Keys werden im ${storeInfo.name} des angemeldeten Windows-Benutzers gespeichert, nie in SQLite, Projekt-/Run-Konfiguration oder im Browser. Priorität: gespeicherter Key vor Umgebungsvariable (OPENAI_API_KEY, ANTHROPIC_API_KEY).`
        : 'Auf dieser Plattform wird kein Betriebssystem-Credential-Store unterstützt: API-Keys nur über die Umgebungsvariablen OPENAI_API_KEY und ANTHROPIC_API_KEY (vor dem Start setzen). Es gibt keine unsichere Ersatzspeicherung.', 'muted');
      renderProviderList(); fillProviderSelect(); renderParameterChoices(); applyProviderToForm();
    } catch (error) { info('provider-store-note', `Provider-Einstellungen nicht ladbar: ${error.message}`, 'err'); }
  }

  function element(tag, cls, text) { const node = document.createElement(tag); if (cls) node.className = cls; if (text !== undefined) node.textContent = text; return node; }
  function button(text, handler, cls = 'secondary') { const node = element('button', cls, text); node.type = 'button'; node.addEventListener('click', handler); return node; }

  function credentialText(credential) {
    if (!credential) return 'Keine Zugangsdaten erforderlich.';
    const parts = [credential.configured ? `API-Key konfiguriert · Quelle: ${sourceLabels[credential.source] || credential.source}` : `Kein API-Key konfiguriert (Windows Credential Manager oder ${credential.env_var})`];
    if (credential.stored && credential.environment) parts.push(`${credential.env_var} ist ebenfalls gesetzt, wird aber nicht verwendet, solange ein Key gespeichert ist`);
    if (credential.store_error) parts.push(`Credential-Store-Fehler: ${credential.store_error}`);
    return parts.join(' · ');
  }

  function renderProviderList() {
    const list = $('provider-list'); list.replaceChildren();
    for (const provider of providerInfo) {
      const card = element('div', 'mcp-server'); const head = element('div', 'mcp-server-head'); const title = element('div', 'mcp-server-title');
      const check = element('span', 'mcp-badge', 'nicht geprüft');
      title.append(element('strong', '', provider.label), element('span', 'mcp-badge', locationLabels[provider.location] || provider.location),
                   element('span', 'mcp-badge', provider.auth === 'api_key' ? 'API-Key' : 'ohne Zugangsdaten'), check);
      head.append(title); card.append(head);
      const endpointRow = element('div', 'provider-row');
      if (provider.endpoint_editable) {
        const input = element('input'); input.spellcheck = false; input.placeholder = provider.endpoint;
        input.value = provider.endpoint_source === 'settings' ? provider.endpoint : ''; input.setAttribute('aria-label', `${provider.label}-Endpoint`);
        endpointRow.append('Endpoint', input, button('Speichern', () => saveEndpoint(provider, input.value)), button('Standard', () => saveEndpoint(provider, '')));
        card.append(endpointRow, element('small', 'muted', `Aktiv: ${provider.endpoint} (${endpointSources[provider.endpoint_source] || provider.endpoint_source}). Projekte mit eigenem Endpoint-Override und bestehende Runs bleiben unverändert.`));
      } else {
        endpointRow.append('Endpoint', element('code', '', provider.endpoint), element('small', 'muted', `(${endpointSources.official})`)); card.append(endpointRow);
      }
      const credential = provider.credential;
      card.append(element('small', credential?.configured === false ? 'err' : 'muted', credentialText(credential)));
      if (credential && storeInfo?.available) {
        const keyRow = element('div', 'provider-key'); const key = element('input');
        key.type = 'password'; key.autocomplete = 'new-password'; key.spellcheck = false; key.placeholder = `${provider.label} API-Key`; key.setAttribute('aria-label', `${provider.label} API-Key`);
        keyRow.append(key, button(credential.stored ? 'Key ersetzen' : 'Key speichern', () => saveKey(provider, key)));
        if (credential.stored) keyRow.append(button('Key entfernen', () => removeKey(provider), 'secondary danger'));
        card.append(keyRow);
      }
      const result = element('small', 'muted'); const models = element('details'); models.hidden = true;
      const checkRow = element('div', 'provider-row');
      checkRow.append(button('Verbindung prüfen', () => checkProvider(provider, check, result, models)), result);
      card.append(checkRow, models);
      list.appendChild(card);
    }
  }

  async function saveEndpoint(provider, endpoint) {
    try {
      await request(`/providers/${encodeURIComponent(provider.provider)}/settings`, { method: 'PUT', body: JSON.stringify({ endpoint: endpoint.trim() }) });
      info('provider-status', endpoint.trim() ? `${provider.label}-Endpoint gespeichert. Gilt für Projekte ohne eigenen Endpoint ab dem nächsten Run.` : `${provider.label}-Endpoint auf Standard zurückgesetzt.`, 'ok');
      await loadProviders(); if (formProvider() === provider.provider) loadModelList($('model').value);
    } catch (error) { info('provider-status', withHint(error.message), 'err'); }
  }

  async function saveKey(provider, input) {
    const key = input.value.trim(); input.value = '';
    if (!key) { info('provider-status', 'API-Key eingeben.', 'err'); return; }
    try {
      await request(`/providers/${encodeURIComponent(provider.provider)}/credential`, { method: 'PUT', body: JSON.stringify({ api_key: key }) });
      info('provider-status', `${provider.label}-API-Key im ${storeInfo?.name || 'Credential-Store'} gespeichert. Gilt ab dem nächsten Run, der nächsten Modellliste und der nächsten Recovery; laufende Runs behalten ihren Key.`, 'ok');
      await loadProviders();
    } catch (error) { info('provider-status', error.message, 'err'); }
  }

  async function removeKey(provider) {
    if (!confirm(`Gespeicherten ${provider.label}-API-Key aus dem ${storeInfo?.name || 'Credential-Store'} entfernen?\n\nNeue Runs verwenden danach ${provider.credential?.env_var} aus der Umgebung, falls gesetzt; laufende Runs bleiben unverändert.`)) return;
    try {
      await request(`/providers/${encodeURIComponent(provider.provider)}/credential`, { method: 'DELETE' });
      info('provider-status', `${provider.label}-API-Key entfernt.`, 'ok'); await loadProviders();
    } catch (error) { info('provider-status', error.message, 'err'); }
  }

  async function checkProvider(provider, badge, result, models) {
    badge.textContent = 'prüfe …'; badge.className = 'mcp-badge'; result.textContent = ''; models.hidden = true;
    try {
      const data = await request(`/models?provider=${encodeURIComponent(provider.provider)}`);
      badge.textContent = 'erreichbar'; badge.className = 'mcp-badge ok';
      result.className = 'ok';
      result.textContent = `${provider.auth === 'api_key' ? 'API-Key akzeptiert · ' : ''}${data.models.length} Modell(e) unter ${data.endpoint}. Nur die Modellliste wurde abgerufen (keine Generierung, keine Kosten); das ist keine praktische Coding-Abnahme.`;
      const summary = element('summary', '', 'Verfügbare Modelle'); const ul = element('ul', 'provider-models');
      for (const name of data.models) ul.appendChild(element('li', '', name));
      models.replaceChildren(summary, ul); models.hidden = !data.models.length;
    } catch (error) { badge.textContent = 'Fehler'; badge.className = 'mcp-badge err'; result.className = 'err'; result.textContent = withHint(error.message); }
  }

  function fillProviderSelect(value = $('project-provider').value || 'ollama') {
    const select = $('project-provider');
    const items = providerInfo.length ? providerInfo : [{ provider: 'ollama', label: 'Ollama', location: 'local' }];
    select.replaceChildren(...items.map(item => new Option(`${item.label} (${locationLabels[item.location] || item.location})`, item.provider)));
    select.value = items.some(item => item.provider === value) ? value : 'ollama';
  }

  function fillSelect(id, values) {
    const select = $(id); const current = select.value;
    select.replaceChildren(new Option('(Modell-Standard)', ''), ...(values || []).map(value => new Option(value, value)));
    select.value = [...select.options].some(option => option.value === current) ? current : '';
  }
  function renderParameterChoices() {
    fillSelect('oa-reasoning-effort', byId.openai?.parameters?.reasoning_effort);
    fillSelect('an-effort', byId.anthropic?.parameters?.effort);
    fillSelect('an-thinking', byId.anthropic?.parameters?.thinking);
    fillSelect('an-thinking-display', byId.anthropic?.parameters?.thinking_display);
  }

  // Load the parameter fields of one provider from saved options, or clear them.
  function setParameterFields(provider, options) {
    for (const [key, [id]] of Object.entries(fields[provider] || {})) {
      const select = $(id); const value = options?.[key] ?? '';
      if (select.tagName === 'SELECT' && value !== '' && ![...select.options].some(option => option.value === String(value))) select.appendChild(new Option(String(value), String(value)));
      select.value = String(value);
    }
  }

  function fillProjectModel(project) {
    savedProject = project || null;
    fillProviderSelect(project?.provider || 'ollama');
    $('project-endpoint').value = project?.provider_endpoint || '';
    for (const provider of Object.keys(fields)) setParameterFields(provider, project?.provider === provider ? project.provider_options : {});
    $('timeout').value = project?.run_timeout_seconds ?? 660;
    applyProviderToForm();
    return loadModelList(project?.model || '');
  }

  // Switching the provider: no parameters or model of the previous provider are taken over.
  function changeProvider() {
    const provider = formProvider(); const same = savedProject?.provider === provider;
    for (const name of Object.keys(fields)) setParameterFields(name, same && name === provider ? savedProject.provider_options : {});
    $('project-endpoint').value = same && provider === 'ollama' ? savedProject?.provider_endpoint || '' : '';
    applyProviderToForm();
    const note = savedProject && !same && savedProject.provider === 'ollama' && savedProject.provider_endpoint && provider !== 'ollama'
      ? ` Der projektspezifische Ollama-Endpoint ${savedProject.provider_endpoint} wird beim Speichern entfernt.` : '';
    loadModelList(same ? savedProject.model : '').then(() => { if (savedProject && !same) info('model-status', `${$('model-status').textContent} Provider geändert: Modell auswählen und „Projekt speichern“ klicken, erst dann gilt die Änderung.${note}`, $('model-status').className); });
  }

  function applyProviderToForm() {
    const provider = formProvider(); const item = byId[provider];
    for (const box of document.querySelectorAll('[data-provider-params]')) box.hidden = box.dataset.providerParams !== provider;
    $('project-endpoint-field').hidden = provider !== 'ollama';
    $('project-endpoint').placeholder = `Globaler Standard: ${byId.ollama?.endpoint || 'http://127.0.0.1:11434'}`;
    const note = $('provider-cloud-note'); note.hidden = item?.location !== 'cloud';
    note.textContent = item?.location === 'cloud' ? `Cloud-Provider: Projektkontext, Aufträge, Systemprompt, Projektwissen und Quellcode aus dem Workspace können an ${item.label} (${item.endpoint}) übertragen werden. Jede Modellanfrage eines Runs ist beim Provider kostenpflichtig.` : '';
    const adaptive = $('an-thinking').value === 'adaptive'; $('an-thinking-display').disabled = !adaptive; if (!adaptive) $('an-thinking-display').value = '';
    applyCapabilities();
  }

  function applyCapabilities() {
    const provider = formProvider(); const model = $('model').value; const notes = [];
    if (provider === 'openai') notes.push('Leere Felder verwenden den Modell-Standard. Welche Werte ein Modell akzeptiert, prüft die OpenAI-API selbst (abgelehnte Werte beenden den Run mit „invalid_request“). Die Modellliste von OpenAI meldet keine Fähigkeiten.');
    if (provider === 'anthropic') {
      notes.push('Temperature, Top P und Top K gibt es in der verwendeten API-Version 2026-10-21 nicht mehr. Leere Felder verwenden den Modell-Standard; Max Tokens ist Pflicht (Standard 16000, Thinking zählt mit).');
      const caps = modelList.provider === 'anthropic' ? modelList.capabilities?.[model] : null;
      for (const [id, group] of [['an-effort', 'effort'], ['an-thinking', 'thinking']]) {
        for (const option of $(id).options) {
          if (!option.value) continue;
          const flag = supported(modelList.capabilities, model, group, option.value);
          option.disabled = flag === false; option.textContent = flag === false ? `${option.value} (vom Modell nicht unterstützt)` : option.value;
          if (flag === false && option.selected) notes.push(`${group} „${option.value}“ wird vom Modell laut Models API nicht unterstützt.`);
        }
      }
      $('an-max-tokens').max = caps?.max_tokens || '';
      if (caps?.max_tokens) notes.push(`Models API für ${model}: max. ${caps.max_tokens} Ausgabe-Tokens${caps.max_input_tokens ? `, Kontext ${caps.max_input_tokens} Tokens` : ''}. Nicht gemeldete Fähigkeiten bleiben auswählbar und werden von der API geprüft.`);
    }
    info('params-note', notes.join(' '), notes.some(text => text.includes('nicht unterstützt.')) ? 'err' : 'muted');
  }

  async function loadModelList(desired) {
    const provider = formProvider(); const endpoint = provider === 'ollama' ? $('project-endpoint').value.trim() : '';
    const select = $('model'); const token = ++loadToken;
    select.disabled = true; info('model-status', `Modelle von ${label(provider)} werden geladen …`, 'muted');
    const query = new URLSearchParams({ provider }); if (endpoint) query.set('endpoint', endpoint);
    try {
      const data = await request(`/models?${query}`);
      if (token !== loadToken) return modelList.ok;
      modelList = { provider, ok: true, models: data.models || [], capabilities: data.capabilities || {} };
      const options = modelList.models.map(name => new Option(name, name));
      let wanted = desired;
      if (!wanted && !activeProject) wanted = modelList.models.includes(select.value) ? select.value : modelList.models.includes('qwen3.6:35b') ? 'qwen3.6:35b' : '';
      if (wanted && !modelList.models.includes(wanted)) options.unshift(new Option(`${wanted} (beim Provider nicht verfügbar)`, wanted));
      if (!wanted) options.unshift(new Option('— Modell wählen —', ''));
      select.replaceChildren(...options); select.value = wanted || '';
      if (wanted && !modelList.models.includes(wanted)) info('model-status', `Modell „${wanted}“ ist bei ${label(provider)} nicht verfügbar; Runs starten erst mit einem verfügbaren Modell.`, 'err');
      else info('model-status', `${modelList.models.length} Modell(e) von ${label(provider)} (${data.endpoint}).`, 'ok');
      info('api-status', `API verbunden · ${label(provider)}: ${modelList.models.length} Modell(e)`, 'ok');
    } catch (error) {
      if (token !== loadToken) return modelList.ok;
      modelList = { provider, ok: false, models: [], capabilities: {} };
      select.replaceChildren(desired ? new Option(`${desired} (nicht geprüft)`, desired) : new Option('— keine Modellliste —', ''));
      select.value = desired || '';
      info('model-status', `Modellliste nicht verfügbar: ${withHint(error.message)}`, 'err');
      info('api-status', `API verbunden · ${label(provider)} nicht erreichbar`, 'err');
    } finally { if (token === loadToken) { select.disabled = false; applyCapabilities(); } }
    return modelList.ok;
  }

  // The provider part of a project save; throws a readable error for an invalid form.
  function projectModelPayload() {
    const provider = formProvider(); const model = $('model').value;
    const unchanged = savedProject && savedProject.provider === provider && savedProject.model === model;
    if (!model) throw Error('Modell auswählen');
    if (!unchanged && !(modelList.provider === provider && modelList.models.includes(model))) throw Error(`Modell „${model}“ ist bei ${label(provider)} nicht verfügbar`);
    const values = {}; for (const [key, [id]] of Object.entries(fields[provider] || {})) values[key] = $(id).value;
    const timeout = Number($('timeout').value);
    if (!Number.isInteger(timeout) || timeout < 1 || timeout > 3600) throw Error('Run-Zeitbudget muss zwischen 1 und 3600 Sekunden liegen');
    return { provider, model, provider_endpoint: provider === 'ollama' ? $('project-endpoint').value.trim() : '',
             provider_options: providerOptions(provider, values), run_timeout_seconds: timeout };
  }

  function setup() {
    $('project-provider').addEventListener('change', changeProvider);
    $('project-endpoint').addEventListener('change', () => loadModelList($('model').value));
    $('model').addEventListener('change', applyCapabilities);
    for (const id of ['an-thinking', 'an-effort']) $(id).addEventListener('change', applyProviderToForm);
    $('provider-reload').addEventListener('click', loadProviders);
  }

  const api = { providerOptions, errorHint, supported, providerLabels };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(root, { Providers: { ...api, loadProviders, fillProjectModel, loadModelList, projectModelPayload, formProvider, setup } });
})(typeof window !== 'undefined' ? window : globalThis);
