// Copyright (c) 2026 Robert Backhaus

// L05: global model-provider settings (endpoints, API keys, connection check) and the
// provider-dependent model configuration of a project. API keys are only ever sent to
// the REAPER-AI API in an explicit save request; they are never kept in the page, in
// localStorage, or in sessionStorage, and the API never returns them.
// L09: OpenAI also offers Sign in with ChatGPT. The sign-in runs in the browser at OpenAI; the
// page only ever sees the sign-in state (account, plan-usage grant), never a token.
'use strict';

(function (root) {
  const locationLabels = { local: 'lokal', cloud: 'Cloud' };
  // L15: providers whose endpoint is configurable (loopback only for OpenAI-compatible servers).
  const localProviders = ['ollama', 'openai_compatible'];
  const responseFormatLabels = { json_object: 'json_object (llama.cpp, vLLM, LocalAI)', json_schema: 'json_schema, generisches Objekt (LM Studio, llama.cpp, vLLM)' };
  const sourceLabels = { credential_store: 'Windows Credential Manager', environment: 'Umgebungsvariable' };
  const endpointSources = {
    settings: 'globale Einstellung', environment: 'Umgebungsvariable REAPER_OLLAMA_URL',
    default: 'Standard', official: 'offizieller Endpoint, nicht änderbar', invalid: 'gespeicherter Endpoint ungültig',
  };
  const providerLabels = { ollama: 'Ollama', openai: 'OpenAI', anthropic: 'Anthropic', openai_compatible: 'OpenAI-compatible Local' };
  // Form fields of the provider parameters (provider_options); Ollama keeps its project columns.
  const fields = {
    openai: { max_output_tokens: ['oa-max-output-tokens', 'int'], reasoning_effort: ['oa-reasoning-effort', 'text'],
              temperature: ['oa-temperature', 'number'], top_p: ['oa-top-p', 'number'] },
    anthropic: { max_tokens: ['an-max-tokens', 'int'], effort: ['an-effort', 'text'], thinking: ['an-thinking', 'text'],
                 thinking_display: ['an-thinking-display', 'text'] },
    openai_compatible: { temperature: ['oc-temperature', 'number'], top_p: ['oc-top-p', 'number'], max_tokens: ['oc-max-tokens', 'int'],
                         response_format: ['oc-response-format', 'text'] },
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

  const billingLabels = { api: 'API-Abrechnung (kostenpflichtig pro Token)', chatgpt_plan: 'ChatGPT-Abonnement (Nutzungslimits des Plans)' };

  // Parameters an OpenAI authentication method supports (Sign in with ChatGPT: only reasoning_effort).
  function supportedOptions(info, auth) {
    return info?.options_by_auth?.[auth] || Object.keys(fields.openai);
  }

  // Readable ChatGPT sign-in state (no tokens are ever part of it).
  function chatgptText(status) {
    if (!status) return 'Status unbekannt.';
    if (!status.available) return 'Sign in with ChatGPT benötigt den Windows Credential Manager; auf dieser Plattform nicht verfügbar.';
    const login = status.login?.status === 'pending' ? ' · Anmeldung im Browser läuft …' : '';
    if (!status.signed_in) {
      const failed = status.login && ['failed', 'expired'].includes(status.login.status) ? ` · Letzte Anmeldung fehlgeschlagen: ${status.login.error}` : '';
      return `Nicht angemeldet${login}${failed}`;
    }
    const account = status.account?.email || status.account?.name || 'Konto ohne E-Mail-Angabe';
    const plan = status.plan_usage ? 'Nutzung des ChatGPT-Kontingents erlaubt' : 'Nutzung des ChatGPT-Kontingents NICHT erlaubt (bei der Anmeldung nicht freigegeben)';
    return `Angemeldet als ${account} · ${plan}${login}`;
  }

  // Understandable hint for a provider or connection error message (the message itself is already redacted).
  function errorHint(message) {
    const text = String(message || '');
    if (/subscription_sharing_usage_limit_exceeded|ChatGPT usage limit/i.test(text)) return 'ChatGPT-Nutzungslimit erreicht: unter chatgpt.com/settings/usage prüfen. Es erfolgt kein Wechsel auf einen API-Key.';
    if (/Not signed in with ChatGPT|ChatGPT session ended|sign in with ChatGPT again|ChatGPT sign-in not accepted/i.test(text)) return 'Erneut mit ChatGPT anmelden (Einstellungen → Modell-Provider → OpenAI).';
    if (/plan usage was not granted|not_eligible|plan usage is not available/i.test(text)) return 'ChatGPT-Kontingent für REAPER-AI nicht freigegeben oder für dieses Konto nicht verfügbar.';
    if (/Credential not configured/i.test(text)) return 'Kein API-Key hinterlegt: unter „Modell-Provider (global)“ speichern oder Umgebungsvariable setzen.';
    if (/HTTP 401|authentication/i.test(text)) return 'API-Key ungültig, abgelaufen oder widerrufen.';
    if (/HTTP 403|permission/i.test(text)) return 'Der API-Key hat keine Berechtigung für diese Anfrage.';
    if (/HTTP 402|quota|billing|spend/i.test(text)) return 'Kontingent oder Abrechnung beim Provider prüfen.';
    if (/HTTP 429|rate/i.test(text)) return 'Rate-Limit erreicht; später erneut versuchen.';
    if (/sent only to|endpoint must/i.test(text)) return 'Endpoint ist für diesen Provider nicht zulässig.';
    if (/Invalid local endpoint|non-loopback/i.test(text)) return 'Nur Loopback-Endpunkte (localhost, 127.0.0.1, [::1]) mit Pfad /v1 sind zulässig; LAN- und Remote-Server sind nicht freigegeben.';
    if (/redirected/i.test(text)) return 'Der lokale Server leitet um; Weiterleitungen werden nicht verfolgt. Die Basis-URL des Servers direkt angeben.';
    if (/OpenAI-compatible Local server not reachable/i.test(text)) return 'Lokaler Server nicht erreichbar. Läuft der Server (z. B. LM Studio: Developer → Start Server) auf diesem Port?';
    if (/does not offer GET \/v1\/models/i.test(text)) return 'Unter dieser Basis-URL gibt es kein /v1/models; Port und Pfad prüfen.';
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
  let modelList = { provider: '', auth: null, ok: false, models: [], capabilities: {} };
  let chatgptPoll = null;

  function formProvider() { return $('project-provider').value || 'ollama'; }
  function formAuth() { return formProvider() === 'openai' ? ($('project-auth').value || 'api_key') : null; }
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
    if (credential.optional && !credential.configured) return `Kein lokaler API-Token (optional; nur nötig, wenn der lokale Server Authentifizierung verlangt; eigener Eintrag ${credential.env_var}, nie OPENAI_API_KEY).`;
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
                   element('span', 'mcp-badge', provider.auth === 'api_key' ? 'API-Key' : provider.auth === 'optional_api_key' ? 'API-Key optional' : 'ohne Zugangsdaten'), check);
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
      if (provider.provider === 'openai_compatible') card.append(element('small', 'muted', `Generischer Provider für lokale OpenAI-kompatible Server (LM Studio, llama.cpp-Server, vLLM, LocalAI, Jan): nur GET /v1/models und POST /v1/chat/completions. Nur Loopback-Endpunkte; keine Weiterleitungen, kein System-Proxy. Standard: ${provider.default_endpoint || 'http://127.0.0.1:1234/v1'}. Modelle werden nicht heruntergeladen, geladen oder getauscht.`));
      card.append(element('small', credential?.configured === false && !credential.optional ? 'err' : 'muted', credentialText(credential)));
      if (provider.provider === 'openai_compatible') {
        if (credential?.configured) card.append(element('small', provider.token_endpoint === provider.endpoint ? 'muted' : 'err', provider.token_endpoint ? `Token gebunden an ${provider.token_endpoint}; er wird nur an diesen Endpoint gesendet${provider.token_endpoint === provider.endpoint ? '' : ' (nicht an den aktiven globalen Endpoint)'}. Beim Speichern wird der Token an den aktiven globalen Endpoint gebunden.` : `Token an keinen Endpoint gebunden und daher nicht verwendet${credential.source === 'environment' ? ' (REAPER_OPENAI_COMPATIBLE_TOKEN_ENDPOINT setzen)' : ''}.`));
        card.append(element('small', 'muted', `${provider.billing_label || 'Local endpoint – external API costs not calculated.'} REAPER-AI kann nicht garantieren, dass ein selbst betriebener lokaler Proxy keine kostenpflichtigen externen Dienste aufruft.`));
      }
      if (credential && storeInfo?.available) {
        const keyRow = element('div', 'provider-key'); const key = element('input');
        key.type = 'password'; key.autocomplete = 'new-password'; key.spellcheck = false; key.placeholder = provider.provider === 'openai_compatible' ? 'Lokaler API-Token (optional)' : `${provider.label} API-Key`; key.setAttribute('aria-label', `${provider.label} API-Key`);
        keyRow.append(key, button(credential.stored ? 'Key ersetzen' : 'Key speichern', () => saveKey(provider, key)));
        if (credential.stored) keyRow.append(button('Key entfernen', () => removeKey(provider), 'secondary danger'));
        card.append(keyRow);
      }
      const result = element('small', 'muted'); const models = element('details'); models.hidden = true;
      const checkRow = element('div', 'provider-row');
      checkRow.append(button('Verbindung prüfen', () => checkProvider(provider, check, result, models)), result);
      card.append(checkRow, models);
      if (provider.provider === 'anthropic') card.append(claudeCreditsNote());
      if (provider.chatgpt) card.append(chatgptBlock(provider));
      list.appendChild(card);
    }
  }

  // L10: static hint only. No subscription detection, no credit balance, no additional billing type.
  function claudeCreditsNote() {
    const note = element('small', 'muted', 'Berechtigte Claude-Abonnements (Max, Ultra, Team) können ihr enthaltenes API-Guthaben über eine verknüpfte Claude-Console-Organisation nutzen: einen API-Key dieser Organisation hier speichern. REAPER-AI erkennt kein Abonnement und zeigt kein Guthaben an; die Abrechnung erfolgt ausschließlich in der Claude Console. ');
    const link = element('a', '', 'Offizielle Dokumentation'); link.href = 'https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers';
    link.target = '_blank'; link.rel = 'noopener noreferrer'; note.append(link);
    return note;
  }

  // Sign in with ChatGPT: official label, explicit click, browser sign-in at OpenAI, local status only.
  function chatgptBlock(provider) {
    const status = provider.chatgpt; const box = element('div', 'chatgpt-auth');
    box.append(element('strong', '', 'Sign in with ChatGPT · ChatGPT-Abonnement'),
               element('small', 'muted', 'Alternative zum API-Key: Modellanfragen laufen über die Responses API und werden über das ChatGPT-Kontingent des angemeldeten Kontos abgerechnet, nicht über die API. Projekte wählen die Authentifizierung selbst; es gibt keinen automatischen Wechsel zwischen API-Key und Abonnement.'),
               element('small', status?.signed_in && status.plan_usage ? 'ok' : status?.signed_in ? 'err' : 'muted', chatgptText(status)));
    const row = element('div', 'provider-row');
    if (status?.available) {
      if (!status.signed_in || !status.plan_usage) {
        const signIn = button('Sign in with ChatGPT', () => startChatgptLogin(signIn), 'siwc-button');
        signIn.setAttribute('data-oai-siwc-button', ''); signIn.disabled = status.login?.status === 'pending';
        row.append(signIn);
        if (status.login?.status === 'pending') row.append(button('Anmeldung abbrechen', cancelChatgptLogin));
      }
      if (status.signed_in) row.append(button('Abmelden', () => chatgptLogout(false), 'secondary danger'));
      if (status.client_registered) row.append(button('Anderes Konto verwenden', () => chatgptLogout(true), 'secondary danger'));
      const manage = element('a', '', 'Manage usage'); manage.href = status.usage_url; manage.target = '_blank'; manage.rel = 'noopener noreferrer';
      row.append(manage);
    }
    box.append(row);
    if (status?.store_error) box.append(element('small', 'err', status.store_error));
    return box;
  }

  async function startChatgptLogin(signIn) {
    // Open the window in the click itself (popup blockers), then point it at OpenAI's sign-in page.
    const popup = window.open('about:blank', '_blank');
    signIn.disabled = true;
    try {
      const data = await request('/providers/openai/chatgpt/login', { method: 'POST' });
      if (popup) { popup.opener = null; popup.location.href = data.authorization_url; }
      else window.open(data.authorization_url, '_blank', 'noopener');
      info('provider-status', 'Anmeldung bei ChatGPT im neuen Browserfenster abschließen (Konto wählen und die Nutzung des ChatGPT-Kontingents erlauben). Dieser Status aktualisiert sich automatisch.', 'muted');
      pollChatgpt();
    } catch (error) { if (popup) popup.close(); signIn.disabled = false; info('provider-status', withHint(error.message), 'err'); }
  }

  function pollChatgpt() {
    clearInterval(chatgptPoll); const started = Date.now();
    chatgptPoll = setInterval(async () => {
      try {
        const status = await request('/providers/openai/chatgpt');
        if (status.login?.status === 'pending' && Date.now() - started < 11 * 60 * 1000) return;
        clearInterval(chatgptPoll); await loadProviders();
        if (status.login?.status === 'succeeded') {
          info('provider-status', status.plan_usage ? 'Mit ChatGPT angemeldet. Projekte können jetzt „Sign in with ChatGPT“ als Authentifizierung wählen.' : 'Mit ChatGPT angemeldet, aber die Nutzung des ChatGPT-Kontingents wurde nicht erlaubt: Modellanfragen sind so nicht möglich. Erneut anmelden und die Nutzung erlauben, oder einen API-Key verwenden.', status.plan_usage ? 'ok' : 'err');
          if (status.plan_usage && !status.first_use_acknowledged) firstUseNotice(status);
        } else if (status.login && status.login.status !== 'pending') info('provider-status', `ChatGPT-Anmeldung nicht abgeschlossen: ${status.login.error || status.login.status}`, 'err');
      } catch (error) { clearInterval(chatgptPoll); info('provider-status', error.message, 'err'); }
    }, 2000);
  }

  // One-time notice from OpenAI's UX guidelines, shown after the first sign-in with plan usage.
  function firstUseNotice(status) {
    const dialog = element('dialog', 'settings-dialog siwc-dialog'); const form = element('form'); form.method = 'dialog';
    const link = element('a', '', 'ChatGPT settings'); link.href = status.usage_url; link.target = '_blank'; link.rel = 'noopener noreferrer';
    const body = element('p', '', 'Eligible usage in this app uses your ChatGPT plan. Manage usage in your '); body.append(link, '.');
    const ok = element('button', '', 'Got it');
    form.append(element('h3', '', 'You’re using your ChatGPT plan'), body, ok); dialog.append(form);
    dialog.addEventListener('close', async () => { dialog.remove(); try { await request('/providers/openai/chatgpt/acknowledge', { method: 'POST' }); } catch (error) { info('provider-status', error.message, 'err'); } });
    document.body.appendChild(dialog); dialog.showModal();
  }

  async function cancelChatgptLogin() {
    clearInterval(chatgptPoll);
    try { await request('/providers/openai/chatgpt/login/cancel', { method: 'POST' }); await loadProviders(); } catch (error) { info('provider-status', error.message, 'err'); }
  }

  async function chatgptLogout(forget) {
    const question = forget ? 'ChatGPT abmelden und die Verknüpfung mit diesem Konto vergessen, damit sich ein anderes Konto anmelden kann?' : 'Von ChatGPT abmelden? Die lokalen Zugangsdaten werden entfernt und bei OpenAI widerrufen. Projekte mit „Sign in with ChatGPT“ starten danach keine Runs mehr, bis Sie sich erneut anmelden (kein Wechsel auf einen API-Key).';
    if (!confirm(question)) return;
    try {
      const data = await request('/providers/openai/chatgpt/logout', { method: 'POST', body: JSON.stringify({ forget_account: forget }) });
      info('provider-status', data.revocation_confirmed === false ? 'Lokale Zugangsdaten entfernt; der Widerruf bei OpenAI konnte nicht bestätigt werden. Zugriff ggf. in den ChatGPT-Einstellungen trennen.' : 'Von ChatGPT abgemeldet; Zugangsdaten entfernt.', data.revocation_confirmed === false ? 'err' : 'ok');
      await loadProviders(); if (formProvider() === 'openai') loadModelList($('model').value);
    } catch (error) { info('provider-status', error.message, 'err'); }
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
      result.textContent = `${provider.auth === 'api_key' ? 'API-Key akzeptiert (Modellliste des API-Keys) · ' : ''}${data.models.length} Modell(e) unter ${data.endpoint}${data.models.length ? '' : ' (der Server meldet kein Modell: Modell im Server bereitstellen)'}. Nur die Modellliste wurde abgerufen (keine Generierung, keine Kosten); das ist keine praktische Coding-Abnahme.`;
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

  function fillSelect(id, values, empty = '(Modell-Standard)', labels = {}) {
    const select = $(id); const current = select.value;
    select.replaceChildren(new Option(empty, ''), ...(values || []).map(value => new Option(labels[value] || value, value)));
    select.value = [...select.options].some(option => option.value === current) ? current : '';
  }
  function renderParameterChoices() {
    fillSelect('oa-reasoning-effort', byId.openai?.parameters?.reasoning_effort);
    fillSelect('an-effort', byId.anthropic?.parameters?.effort);
    fillSelect('an-thinking', byId.anthropic?.parameters?.thinking);
    fillSelect('an-thinking-display', byId.anthropic?.parameters?.thinking_display);
    fillSelect('oc-response-format', byId.openai_compatible?.parameters?.response_format, '(keins – nur Prompt und lokale JSON-Prüfung)', responseFormatLabels);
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
    $('project-auth').value = project?.provider === 'openai' ? project.provider_auth || 'api_key' : 'api_key';
    for (const provider of Object.keys(fields)) setParameterFields(provider, project?.provider === provider ? project.provider_options : {});
    $('timeout').value = project?.run_timeout_seconds ?? 660;
    applyProviderToForm();
    return loadModelList(project?.model || '');
  }

  // Switching the provider: no parameters or model of the previous provider are taken over.
  function changeProvider() {
    const provider = formProvider(); const same = savedProject?.provider === provider;
    for (const name of Object.keys(fields)) setParameterFields(name, same && name === provider ? savedProject.provider_options : {});
    $('project-endpoint').value = same && localProviders.includes(provider) ? savedProject?.provider_endpoint || '' : '';
    $('project-auth').value = same && provider === 'openai' ? savedProject.provider_auth || 'api_key' : 'api_key';
    applyProviderToForm();
    const note = savedProject && !same && savedProject.provider_endpoint
      ? ` Der projektspezifische ${label(savedProject.provider)}-Endpoint ${savedProject.provider_endpoint} wird beim Speichern entfernt.` : '';
    loadModelList(same ? savedProject.model : '').then(() => { if (savedProject && !same) info('model-status', `${$('model-status').textContent} Provider geändert: Modell auswählen und „Projekt speichern“ klicken, erst dann gilt die Änderung.${note}`, $('model-status').className); });
  }

  function applyProviderToForm() {
    const provider = formProvider(); const item = byId[provider];
    for (const box of document.querySelectorAll('[data-provider-params]')) box.hidden = box.dataset.providerParams !== provider;
    $('project-endpoint-field').hidden = !localProviders.includes(provider);
    $('project-auth-field').hidden = provider !== 'openai';
    const auth = formAuth(); const allowed = supportedOptions(item, auth || 'api_key');
    for (const label of document.querySelectorAll('[data-oa-option]')) label.hidden = !allowed.includes(label.dataset.oaOption);
    $('project-endpoint').placeholder = `Globaler Standard: ${byId[provider]?.endpoint || (provider === 'openai_compatible' ? 'http://127.0.0.1:1234/v1' : 'http://127.0.0.1:11434')}`;
    const note = $('provider-cloud-note'); note.hidden = item?.location !== 'cloud';
    const billing = auth === 'chatgpt'
      ? `Abrechnung: ${billingLabels.chatgpt_plan}. Jede Modellanfrage verbraucht ChatGPT-Kontingent des angemeldeten Kontos; ist es erschöpft, endet der Run (kein automatischer Wechsel auf einen API-Key). Keine Anzeige von API-Kosten.`
      : `Abrechnung: ${billingLabels.api}. Jede Modellanfrage eines Runs ist beim Provider kostenpflichtig.`;
    note.textContent = item?.location === 'cloud' ? `Cloud-Provider: Projektkontext, Aufträge, Systemprompt, Projektwissen und Quellcode aus dem Workspace können an ${item.label} (${item.endpoint}) übertragen werden. ${billing}` : '';
    const adaptive = $('an-thinking').value === 'adaptive'; $('an-thinking-display').disabled = !adaptive; if (!adaptive) $('an-thinking-display').value = '';
    applyCapabilities();
  }

  // OpenAI reasoning levels: with ChatGPT the account's model list reports each model's levels and default.
  function reasoningChoices(model) {
    const caps = modelList.provider === 'openai' && modelList.auth === 'chatgpt' ? modelList.capabilities?.[model] : null;
    const values = caps?.reasoning_effort || byId.openai?.parameters?.reasoning_effort || [];
    const select = $('oa-reasoning-effort'); const current = select.value;
    const fallback = caps?.default_reasoning_effort ? `(Modell-Standard: ${caps.default_reasoning_effort})` : '(Modell-Standard)';
    select.replaceChildren(new Option(fallback, ''), ...values.map(value => new Option(value, value)));
    if (current && !values.includes(current)) select.appendChild(new Option(`${current} (vom Modell nicht gemeldet)`, current));
    select.value = current;
  }

  function applyCapabilities() {
    const provider = formProvider(); const model = $('model').value; const notes = [];
    if (provider === 'openai') reasoningChoices(model);
    if (provider === 'openai' && formAuth() === 'chatgpt') notes.push('Sign in with ChatGPT (Preview): Max Output Tokens, Temperatur und Top P werden in diesem Modus nicht unterstützt und daher nicht angeboten. Antworten werden gestreamt (store: false, stream: true); eine Entscheidung gilt erst nach vollständig abgeschlossenem Stream und lokaler JSON-Prüfung. Die Modellliste ist die des angemeldeten ChatGPT-Kontos.');
    else if (provider === 'openai') notes.push('Leere Felder verwenden den Modell-Standard. Welche Werte ein Modell akzeptiert, prüft die OpenAI-API selbst (abgelehnte Werte beenden den Run mit „invalid_request“). Die Modellliste von OpenAI meldet keine Fähigkeiten.');
    if (provider === 'openai_compatible') notes.push('Lokaler OpenAI-kompatibler Server (Chat Completions, nicht gestreamt, ohne Tools). Leere Felder verwenden den Server-Standard. Antwortformat: ohne Angabe wird keins gesendet (funktioniert mit jedem kompatiblen Server); LM Studio unterstützt json_schema, llama.cpp und vLLM json_object und json_schema. Ein nicht unterstütztes Format lehnt der Server ab; es gibt keinen automatischen Wechsel. Reasoning-Text wird getrennt angezeigt und nie als Entscheidung gewertet. Kontextgröße verwaltet der Server. Local endpoint – external API costs not calculated.');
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
    const provider = formProvider(); const endpoint = localProviders.includes(provider) ? $('project-endpoint').value.trim() : '';
    const auth = formAuth(); const source = auth === 'chatgpt' ? `${label(provider)} (ChatGPT-Konto)` : label(provider);
    const select = $('model'); const token = ++loadToken;
    select.disabled = true; info('model-status', `Modelle von ${source} werden geladen …`, 'muted');
    const query = new URLSearchParams({ provider }); if (endpoint) query.set('endpoint', endpoint); if (auth) query.set('auth', auth);
    try {
      const data = await request(`/models?${query}`);
      if (token !== loadToken) return modelList.ok;
      modelList = { provider, auth, ok: true, models: data.models || [], capabilities: data.capabilities || {} };
      const options = modelList.models.map(name => new Option(name, name));
      let wanted = desired;
      if (!wanted && !activeProject) wanted = modelList.models.includes(select.value) ? select.value : modelList.models.includes('qwen3.6:35b') ? 'qwen3.6:35b' : '';
      if (wanted && !modelList.models.includes(wanted)) options.unshift(new Option(`${wanted} (beim Provider nicht verfügbar)`, wanted));
      if (!wanted) options.unshift(new Option('— Modell wählen —', ''));
      select.replaceChildren(...options); select.value = wanted || '';
      if (wanted && !modelList.models.includes(wanted)) info('model-status', `Modell „${wanted}“ ist bei ${label(provider)} nicht verfügbar; Runs starten erst mit einem verfügbaren Modell.`, 'err');
      else info('model-status', `${modelList.models.length} Modell(e) von ${source} (${data.endpoint}).`, 'ok');
      info('api-status', `API verbunden · ${label(provider)}: ${modelList.models.length} Modell(e)`, 'ok');
    } catch (error) {
      if (token !== loadToken) return modelList.ok;
      modelList = { provider, auth, ok: false, models: [], capabilities: {} };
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
    const auth = formAuth();
    const unchanged = savedProject && savedProject.provider === provider && savedProject.model === model && (savedProject.provider_auth || null) === auth;
    if (!model) throw Error('Modell auswählen');
    if (!unchanged && !(modelList.provider === provider && modelList.auth === auth && modelList.models.includes(model))) throw Error(`Modell „${model}“ ist bei ${label(provider)}${auth === 'chatgpt' ? ' (ChatGPT-Konto)' : ''} nicht verfügbar`);
    const allowed = provider === 'openai' ? supportedOptions(byId.openai, auth) : null;
    const values = {}; for (const [key, [id]] of Object.entries(fields[provider] || {})) if (!allowed || allowed.includes(key)) values[key] = $(id).value;
    // A model change keeps no setting the Models API reports as unsupported for the new model (L07).
    if (provider === 'anthropic' && modelList.provider === 'anthropic') {
      for (const group of ['effort', 'thinking']) {
        if (values[group] && supported(modelList.capabilities, model, group, values[group]) === false) throw Error(`${group} „${values[group]}“ wird von ${model} laut Models API nicht unterstützt`);
      }
      const limit = modelList.capabilities?.[model]?.max_tokens;
      if (limit && Number(values.max_tokens) > limit) throw Error(`Max Tokens ${values.max_tokens} übersteigt das gemeldete Maximum von ${model} (${limit})`);
    }
    const timeout = Number($('timeout').value);
    if (!Number.isInteger(timeout) || timeout < 1 || timeout > 3600) throw Error('Run-Zeitbudget muss zwischen 1 und 3600 Sekunden liegen');
    return { provider, model, provider_endpoint: localProviders.includes(provider) ? $('project-endpoint').value.trim() : '',
             provider_auth: auth || '', provider_options: providerOptions(provider, values), run_timeout_seconds: timeout };
  }

  function setup() {
    $('project-provider').addEventListener('change', changeProvider);
    $('project-auth').addEventListener('change', () => { applyProviderToForm(); loadModelList(savedProject?.provider === 'openai' && (savedProject.provider_auth || 'api_key') === formAuth() ? savedProject.model : ''); });
    $('project-endpoint').addEventListener('change', () => loadModelList($('model').value));
    $('model').addEventListener('change', applyCapabilities);
    for (const id of ['an-thinking', 'an-effort']) $(id).addEventListener('change', applyProviderToForm);
    $('provider-reload').addEventListener('click', loadProviders);
  }

  const api = { providerOptions, errorHint, supported, providerLabels, supportedOptions, chatgptText, billingLabels, localProviders };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(root, { Providers: { ...api, loadProviders, fillProjectModel, loadModelList, projectModelPayload, formProvider, setup } });
})(typeof window !== 'undefined' ? window : globalThis);
