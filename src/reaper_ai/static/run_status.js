// Copyright (c) 2026 Robert Backhaus

// P06: pure helpers that turn the existing SSE events and the stored run result
// into the agent status and run summary of the right panel. No DOM access here,
// so the same file runs in the browser (window.RunStatus) and under Node tests.
'use strict';

(function (root) {
  const statusLabels = {
    running: 'läuft', cancelling: 'wird abgebrochen', completed: 'abgeschlossen', partial: 'teilweise abgeschlossen',
    cancelled: 'abgebrochen', timed_out: 'Timeout', failed: 'Fehler', interrupted: 'unterbrochen',
    budget_exceeded: 'Budget-Stopp',
  };
  const phaseLabels = {
    agent_prepare: 'Run vorbereiten', agent_decide: 'Modell entscheidet über nächsten Schritt',
    agent_execute: 'Werkzeug ausführen', agent_observe: 'Ergebnis prüfen', agent_finalize: 'Abschluss erstellen',
  };
  const testPattern = /\b(pytest|unittest|nose2|tox|nox|npm (run )?test|pnpm (run )?test|yarn (run )?test|jest|vitest|mocha|go test|cargo test|dotnet test|mvn (-\S+ )*test|gradle(w)? test|ctest|phpunit|rspec|Invoke-Pester)\b/i;

  function statusLabel(status) { return statusLabels[status] || status || 'unbekannt'; }
  function statusTone(status) {
    if (status === 'running' || status === 'cancelling') return 'running';
    if (status === 'completed') return 'ok';
    if (status === 'partial' || status === 'cancelled' || status === 'interrupted' || status === 'budget_exceeded') return 'warn';
    return status ? 'err' : 'muted';
  }
  function short(value, limit = 120) { const text = String(value ?? '').replace(/\s+/g, ' ').trim(); return text.length > limit ? `${text.slice(0, limit - 1)}…` : text; }
  function isTestCommand(command) { return typeof command === 'string' && testPattern.test(command); }

  // Human-readable activity for one agent action; only arguments the action really carried are shown.
  function toolActivity(tool, args = {}) {
    const name = typeof tool === 'string' ? tool : '';
    const path = typeof args?.path === 'string' ? args.path : '';
    if (name === 'read_file' || name === 'read_file_range') return `Datei lesen${path ? `: ${path}` : ''}`;
    if (name === 'write_file' || name === 'apply_patch') return `Code ändern${path ? `: ${path}` : ''}`;
    if (name === 'search_text') return `Code durchsuchen${args?.query ? `: ${short(args.query, 60)}` : ''}`;
    if (name === 'list_files' || name.startsWith('index_')) return `Projekt erkunden${path ? `: ${path}` : ''}`;
    if (name === 'git_status' || name === 'git_diff') return 'Änderungen prüfen (Git)';
    if (name === 'find_python') return 'Python-Umgebung ermitteln';
    if (name === 'shell') return `${isTestCommand(args?.command) ? 'Tests ausführen' : 'Befehl ausführen'}${args?.command ? `: ${short(args.command, 80)}` : ''}`;
    if (name.startsWith('mcp:')) return `MCP-Werkzeug: ${name.slice(4)}`;
    return name ? `Werkzeug: ${name}` : 'Werkzeug ausführen';
  }

  function newStats() {
    return { startedAt: null, finishedAt: null, status: '', activity: '', lastAction: null, pendingAction: null,
             events: 0, modelCalls: 0, toolCalls: 0, modelActive: false, completed: false, result: null,
             provider: '', model: '', usage: null, budget: null };
  }

  // Applies one SSE event. Callers deduplicate by SSE event id before calling.
  function applyEvent(stats, type, data = {}) {
    const time = typeof data.timestamp === 'number' ? data.timestamp * 1000 : null;
    stats.events += 1;
    if (type === 'run_started' || type === 'recovery_started') { if (time && !stats.startedAt) stats.startedAt = time; stats.status = 'running'; stats.completed = false; stats.finishedAt = null; if (type === 'recovery_started') stats.activity = `Recovery ab ${data.next_stage || 'Checkpoint'}`; }
    else if (type === 'phase_changed') { if (!stats.modelActive) stats.activity = phaseLabels[data.phase] || data.phase || stats.activity; }
    else if (type === 'model_activity') {
      if (data.provider) stats.provider = data.provider; if (data.model) stats.model = data.model;
      if (data.status === 'started') { stats.modelCalls += 1; stats.modelActive = true; stats.activity = `Modell denkt nach${data.model ? ` (${data.model})` : ''}`; }
      else if (data.status === 'completed' || data.status === 'failed') { stats.modelActive = false; addUsage(stats, data); }
    } else if (type === 'budget_status' || type === 'budget_stop') {
      // L14: the budget situation after a paid call, or why the next call was not released.
      stats.budget = { run: data.run_budget || null, project: data.project_budget || null, stop: type === 'budget_stop' ? data : null };
      if (type === 'budget_stop') { stats.modelActive = false; stats.activity = 'Budget-Stopp: kein weiterer Modellaufruf freigegeben'; }
    } else if (type === 'agent_decision') {
      stats.activity = data.decision_kind === 'final' ? 'Ergebnis zusammenfassen' : data.decision_kind === 'invalid' ? 'Ungültige Modellentscheidung, neuer Versuch' : `Nächster Schritt: ${toolActivity(data.tool, data.args)}`;
    } else if (type === 'tool_started') {
      const args = data.action?.args || {};
      stats.pendingAction = { tool: data.tool, label: toolActivity(data.tool, args) };
      stats.activity = stats.pendingAction.label;
    } else if (type === 'tool_completed') {
      const started = stats.pendingAction && stats.pendingAction.tool === data.tool ? stats.pendingAction : { tool: data.tool, label: toolActivity(data.tool) };
      stats.toolCalls += 1;
      stats.lastAction = { tool: data.tool, label: started.label, ok: Boolean(data.ok), exitCode: data.exit_code ?? null,
                           durationMs: typeof data.duration_ms === 'number' ? data.duration_ms : null, error: data.ok ? '' : short(data.error, 200) };
      stats.pendingAction = null;
    } else if (type === 'run_completed') {
      stats.completed = true; stats.status = data.status || stats.status; stats.result = data.result || stats.result;
      if (time) stats.finishedAt = time;
      stats.activity = `Run ${statusLabel(stats.status)}`; stats.modelActive = false;
    }
    return stats;
  }

  // L05/L08: token usage as the engine reports it per call (model_activity). Part keys are parts of the
  // input/output totals and are never added to them; a value the provider did not report is not zero.
  const usageKeys = ['input_tokens', 'output_tokens', 'total_tokens', 'cached_input_tokens', 'reasoning_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'cache_creation_short_input_tokens', 'cache_creation_long_input_tokens'];
  function addUsage(stats, data) {
    if (typeof data.usage_reported !== 'boolean') return;
    const usage = stats.usage || (stats.usage = {});
    if (!data.usage_reported) usage.calls_without_usage = (usage.calls_without_usage || 0) + 1;
    for (const key of usageKeys) if (typeof data[key] === 'number') usage[key] = (usage[key] || 0) + data[key];
    const counter = data.status === 'failed' ? 'failed_calls' : 'succeeded_calls'; usage[counter] = (usage[counter] || 0) + 1;
    if (data.billing) usage.billing = data.billing; if (data.auth) usage.auth = data.auth;
    // L14: the call's API consumption value, summed as an exact decimal string (no float rounding of the sum).
    if (data.cost_status) {
      const cost = usage.cost || (usage.cost = { calculated_usd: null, calculated_calls: 0, unknown_calls: 0, not_applicable_calls: 0, open_calls: 0 });
      if (data.cost_status === 'calculated') { cost.calculated_usd = addDecimal(cost.calculated_usd, data.cost_usd); cost.calculated_calls += 1; }
      else if (data.cost_status === 'unknown') cost.unknown_calls += 1; else cost.not_applicable_calls += 1;
      cost.complete = cost.unknown_calls === 0;
    }
  }
  // Exact addition of non-negative decimal strings (USD values with up to 12 decimals).
  function addDecimal(a, b) {
    const scale = 12n; const parse = value => { const [whole, fraction = ''] = String(value ?? '0').split('.'); return BigInt(whole || '0') * 10n ** scale + BigInt((fraction + '0'.repeat(12)).slice(0, 12)); };
    const total = parse(a) + parse(b); const whole = total / 10n ** scale; const fraction = (total % 10n ** scale).toString().padStart(12, '0').replace(/0+$/, '');
    return fraction ? `${whole}.${fraction}` : `${whole}`;
  }
  // Display of a USD value: at least two, at most six decimals; never rounded to zero when it is not zero.
  function usd(value) {
    if (value === null || value === undefined) return '';
    const number = Number(value); if (!Number.isFinite(number)) return `${value} USD`;
    const digits = number !== 0 && Math.abs(number) < 0.01 ? 6 : 4;
    const text = number.toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: digits });
    return `${number !== 0 && /^0,0+$/.test(text) ? '< 0,000001' : text} USD`;
  }
  const costReasons = { no_price: 'kein lokaler Preis', usage_missing: 'Verbrauch nicht gemeldet', interrupted: 'Aufruf unterbrochen', no_price_snapshot: 'vor L14 ohne Preisstand', cache_write_split_unknown: 'Cache-Schreiben ohne Laufzeit-Aufteilung', cache_write_unreported: 'Cache-Schreiben nicht gemeldet', cached_tokens_unreported: 'Cache-Token nicht gemeldet', inconsistent_usage: 'widersprüchliche Verbrauchsangaben' };
  // L14: the API consumption value of a run, task, or project. Unknown values are never shown as 0.
  function costText(usage) {
    const cost = usage?.cost; const billing = usage?.billing;
    // L15: a local OpenAI-compatible endpoint; REAPER cannot see whether a user-run proxy calls paid services.
    if (billing === 'local' && usage?.provider === 'openai_compatible') return 'Local endpoint – external API costs not calculated.';
    if (billing === 'local') return 'nicht anwendbar: keine externen API-Gebühren (lokales Modell)';
    if (billing === 'chatgpt_plan') return 'Subscription (ChatGPT-Plan): keine API-Preise, kein Restkontingent bekannt';
    if (!cost) return 'nicht erfasst';
    if (!cost.calculated_calls && !cost.unknown_calls && !cost.open_calls && !cost.legacy_api_runs) return cost.not_applicable_calls ? 'nicht anwendbar: keine externen API-Gebühren oder Subscription' : 'keine kostenpflichtigen Aufrufe';
    const parts = [];
    if (cost.calculated_calls) parts.push(`${usd(cost.calculated_usd)} API-Verbrauchswert (${cost.calculated_calls} Aufruf(e) berechnet)`);
    if (cost.unknown_calls) {
      const reasons = Object.entries(cost.unknown_reasons || {}).map(([key, count]) => `${costReasons[key] || key} ×${count}`).join(', ');
      parts.push(`${cost.unknown_calls} Aufruf(e) mit unbekannten Kosten${reasons ? ` (${reasons})` : ''}, nicht als 0 gewertet`);
    }
    if (cost.open_calls) parts.push(`${cost.open_calls} Aufruf(e) laufend`);
    if (cost.legacy_api_runs) parts.push(`${cost.legacy_api_runs} Cloud-Run(s) vor der Aufrufserfassung, Kosten nicht erfasst`);
    if (cost.reserved_uncertain_usd) parts.push(`unsicher, im Budget mit ${usd(cost.reserved_uncertain_usd)} reserviert`);
    if (!cost.calculated_calls) parts.unshift('unbekannt');
    else if (!cost.complete) parts.unshift('unvollständig');
    return parts.join(' · ');
  }
  function scopeText(label, scope) {
    if (!scope?.active) return '';
    const parts = [`${label} ${usd(scope.limit_usd)}`, `verbraucht/reserviert ${usd(scope.used_usd)}`, `verbleibend ${usd(scope.remaining_usd)}`];
    const reserved = [scope.reserved_open_usd, scope.reserved_uncertain_usd].some(value => value && Number(value) > 0);
    if (reserved) parts.push(`davon reserviert ${usd(scope.reserved_open_usd)}, unsicher ${usd(scope.reserved_uncertain_usd)}`);
    if (scope.unbounded_calls) parts.push(`${scope.unbounded_calls} Aufruf(e) nicht bewertbar`);
    if (scope.since) parts.push(`gilt seit ${new Date(scope.since).toLocaleString('de-DE')}`);
    return parts.join(' · ');
  }
  // L14: active run and project budgets; local limits are estimates, not provider-side billing limits.
  function budgetText(budget) {
    if (!budget) return 'nicht erfasst';
    const lines = [scopeText('Run-Budget', budget.run), scopeText('Projektbudget', budget.project)].filter(Boolean);
    if (!lines.length) return 'kein Budget aktiv';
    return `${lines.join(' | ')} · lokale Schätzung, kein providerseitiges Limit`;
  }
  function budgetStopText(stop) { return stop?.message ? `Budget-Stopp: ${stop.message}` : ''; }
  function liveUsage(stats) { return stats?.usage ? { ...stats.usage, model_calls: stats.modelCalls } : null; }
  const providerNames = { ollama: 'Ollama', openai: 'OpenAI', anthropic: 'Anthropic', openai_compatible: 'OpenAI-compatible Local' };
  const authNames = { none: 'ohne Anmeldung', api_key: 'API-Key', chatgpt: 'Sign in with ChatGPT', bearer_token: 'lokaler Token' };
  // L09/L08: plan usage is never shown as API cost; no prices here (L14).
  const billingNames = { local: 'lokal, keine Abrechnung', api: 'API-Abrechnung', chatgpt_plan: 'ChatGPT-Abonnement' };
  function runAccounting(run) {
    const recorded = run?.result?.usage || {}; const provider = run?.provider || recorded.provider || '';
    const auth = recorded.auth || (provider === 'openai_compatible' ? run?.provider_auth || 'none' : provider === 'ollama' ? 'none' : provider === 'openai' ? (run?.provider_auth === 'chatgpt' ? 'chatgpt' : 'api_key') : provider === 'anthropic' ? 'api_key' : '');
    const billing = recorded.billing || (auth === 'none' || provider === 'openai_compatible' ? 'local' : auth === 'chatgpt' ? 'chatgpt_plan' : auth ? 'api' : '');
    return { auth, billing };
  }
  function modelText(run, stats) {
    const provider = run?.provider || stats?.provider || ''; const model = run?.model || stats?.model || '';
    if (!provider && !model) return 'nicht erfasst';
    const parts = [providerNames[provider] || provider || 'Provider unbekannt', model || 'Modell unbekannt'];
    const { auth, billing } = run ? runAccounting(run) : { auth: stats?.usage?.auth, billing: stats?.usage?.billing };
    if (auth) parts.push(authNames[auth] || auth); if (billing) parts.push(billingNames[billing] || billing);
    return parts.join(' · ');
  }
  function tokens(value) { return Number(value).toLocaleString('de-DE'); }
  function known(value) { return typeof value === 'number' ? tokens(value) : 'nicht gemeldet'; }
  function tokenText(usage, { live = false } = {}) {
    const none = live ? 'noch keine Verbrauchsangabe' : 'nicht erfasst';
    if (!usage || typeof usage !== 'object') return none;
    const calls = typeof usage.model_calls === 'number' ? usage.model_calls : null; const missing = usage.calls_without_usage || 0;
    if (calls === 0 && !live) return 'keine Modellaufrufe';
    const anyTokens = typeof usage.input_tokens === 'number' || typeof usage.output_tokens === 'number';
    if (!anyTokens) return calls ? 'vom Provider nicht gemeldet' : none;
    const inputParts = [];
    // OpenAI cached input and Anthropic cache reads/writes have different meanings and stay separate.
    if (typeof usage.cached_input_tokens === 'number') inputParts.push(`${tokens(usage.cached_input_tokens)} aus Cache`);
    if (typeof usage.cache_read_input_tokens === 'number') inputParts.push(`${tokens(usage.cache_read_input_tokens)} Cache-Lesen`);
    if (typeof usage.cache_creation_input_tokens === 'number') inputParts.push(`${tokens(usage.cache_creation_input_tokens)} Cache-Schreiben`);
    const output = `Ausgabe ${known(usage.output_tokens)}${typeof usage.reasoning_tokens === 'number' ? ` (davon ${tokens(usage.reasoning_tokens)} Reasoning)` : ''}`;
    let text = `Eingabe ${known(usage.input_tokens)}${inputParts.length ? ` (davon ${inputParts.join(', ')})` : ''} · ${output}`;
    if (typeof usage.total_tokens === 'number') text += ` · gesamt ${tokens(usage.total_tokens)}`;
    if (missing) text += ` · ${missing} Aufruf(e) ohne vollständige Verbrauchsangabe, nicht mitgezählt`;
    if (usage.legacy) text += ' · Run vor Einführung der Aufrufprotokollierung (L08): Summen unvollständig';
    else if (usage.usage_complete === false && !missing) text += ' · Summen möglicherweise unvollständig';
    if (usage.usage_recording_error) text += ' · Verbrauch konnte nicht vollständig gespeichert werden';
    return text;
  }
  // Breakdown of the provider calls; only counters that were recorded are shown.
  function callText(usage) {
    if (!usage || typeof usage !== 'object') return '';
    const parts = [];
    if (typeof usage.succeeded_calls === 'number') parts.push(`${usage.succeeded_calls} erfolgreich`);
    if (typeof usage.failed_calls === 'number' && usage.failed_calls) parts.push(`${usage.failed_calls} fehlgeschlagen`);
    if (typeof usage.interrupted_calls === 'number' && usage.interrupted_calls) parts.push(`${usage.interrupted_calls} unterbrochen`);
    return parts.length ? ` (${parts.join(', ')})` : '';
  }
  // L11: the classified provider failure in plain German; the redacted provider message follows.
  const errorKindNames = {
    authentication: 'Authentifizierung fehlgeschlagen', permission: 'Fehlende Berechtigung', configuration: 'Ungültige Provider-Konfiguration',
    model_unavailable: 'Modell nicht verfügbar', invalid_request: 'Anfrage vom Provider abgelehnt', context_overflow: 'Kontextfenster überschritten',
    rate_limit: 'Rate-Limit erreicht (vorübergehend)', quota: 'Kontingent oder Abrechnungslimit erschöpft', connection: 'Netzwerk- oder Verbindungsfehler',
    timeout: 'Zeitüberschreitung', server: 'Vorübergehende Störung beim Provider', invalid_response: 'Ungültige Provider-Antwort',
    invalid_json: 'Ungültige JSON-Antwort des Modells', incomplete: 'Modellantwort unvollständig', refusal: 'Modell hat abgelehnt',
    other: 'Sonstiger Provider-Fehler', http: 'Sonstiger Provider-Fehler', overloaded: 'Vorübergehende Störung beim Provider',
  };
  function errorKindText(kind) { return errorKindNames[kind] || (kind ? `Provider-Fehler (${kind})` : 'Provider-Fehler'); }
  function providerErrorText(error) {
    if (!error || typeof error !== 'object') return '';
    const details = [error.status_code ? `HTTP ${error.status_code}` : '', error.code || ''].filter(Boolean).join(', ');
    return `${providerNames[error.provider] || error.provider || 'Provider'}: ${errorKindText(error.kind)}${details ? ` (${details})` : ''}`;
  }

  function lastActionText(action) {
    if (!action) return '';
    const parts = [action.label, action.ok ? 'erfolgreich' : 'fehlgeschlagen'];
    if (action.exitCode !== null && action.exitCode !== undefined) parts.push(`Exit-Code ${action.exitCode}`);
    if (action.durationMs !== null) parts.push(formatDuration(action.durationMs / 1000));
    return parts.join(' · ') + (action.error ? `\n${action.error}` : '');
  }

  function formatDuration(seconds) {
    if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '';
    if (seconds < 10) return `${Math.round(seconds * 10) / 10} s`;
    const total = Math.round(seconds); const hours = Math.floor(total / 3600); const minutes = Math.floor((total % 3600) / 60); const rest = total % 60;
    if (hours) return `${hours} h ${minutes} min`;
    return minutes ? `${minutes} min ${String(rest).padStart(2, '0')} s` : `${rest} s`;
  }
  function parseTime(value) { if (typeof value !== 'string' || !value) return null; const time = Date.parse(value); return Number.isNaN(time) ? null : time; }
  function elapsedSeconds(run, stats, now = Date.now()) {
    const started = parseTime(run?.started_at) ?? stats?.startedAt;
    if (!started) return null;
    const finished = parseTime(run?.finished_at) ?? (stats?.completed ? stats.finishedAt : null);
    return Math.max(0, ((finished ?? now) - started) / 1000);
  }

  // Live status block while a run is displayed; counters come only from received events.
  function liveStatus(run, stats, now = Date.now()) {
    const status = run?.status || stats?.status || '';
    const terminal = !['running', 'cancelling', ''].includes(status);
    return {
      status, label: statusLabel(status), tone: statusTone(status),
      activity: terminal ? `Run ${statusLabel(status)}` : (status === 'cancelling' ? 'Abbruch angefordert …' : stats?.activity || 'Wartet auf erstes Ereignis …'),
      lastAction: lastActionText(stats?.lastAction) || (terminal ? 'Keine Aktion abgeschlossen.' : 'Noch keine Aktion abgeschlossen.'),
      elapsed: formatDuration(elapsedSeconds(run, stats, now)) || 'unbekannt',
      modelCalls: stats ? stats.modelCalls : null, toolCalls: stats ? stats.toolCalls : null,
    };
  }

  function checkEntries(result) {
    return Array.isArray(result?.checks) ? result.checks.filter(item => item && typeof item === 'object' && item.action && item.result) : null;
  }

  // Summary of a finished run from the stored result; missing facts stay missing.
  function summarize(run, stats) {
    const stored = run?.result && typeof run.result === 'object' ? run.result : (stats?.result || null);
    // L08: a cancelled run may store only its recorded usage (engine_result false), not an engine result.
    const result = stored && stored.engine_result !== false ? stored : null; const usageOnly = stored && !result ? stored : null;
    const status = run?.status || result?.status || stats?.status || '';
    const checks = checkEntries(result);
    const changed = Array.isArray(result?.changed_files) ? [...new Set(result.changed_files.filter(item => typeof item === 'string'))] : null;
    const tests = checks ? checks.filter(item => item.action.tool === 'shell' && isTestCommand(item.action.args?.command)).map(item => ({
      command: short(item.action.args.command, 160), ok: Boolean(item.result.ok), exitCode: item.result.exit_code ?? null,
    })) : null;
    const errors = []; const open = [];
    if (result?.provider_error) errors.push(providerErrorText(result.provider_error));
    if (result?.budget_stop) open.push(`${budgetStopText(result.budget_stop)} Budget anpassen oder deaktivieren, dann fortsetzen.`);
    if (result?.reason && status !== 'completed' && status !== 'budget_exceeded') errors.push(short(result.reason, 400));
    if (checks) for (const item of checks.filter(entry => !entry.result.ok).slice(-5)) errors.push(`${toolActivity(item.action.tool, item.action.args)}: ${short(item.result.error || 'fehlgeschlagen', 200)}`);
    if (run?.storage_error) errors.push(`Speicherfehler: ${short(run.storage_error, 200)}`);
    if (Array.isArray(result?.unresolved_questions)) open.push(...result.unresolved_questions.map(item => short(item.summary || item.question || '', 300)).filter(Boolean));
    // A user cancel is not an error; other runs without a stored result are.
    if (!result && status === 'cancelled') open.push('Run wurde abgebrochen, bevor ein Ergebnis gespeichert wurde.');
    else if (!result && status && status !== 'completed') errors.push('Kein gespeichertes Ergebnis vorhanden.');
    const usage = (result || usageOnly)?.usage && typeof (result || usageOnly).usage === 'object' ? (result || usageOnly).usage : {};
    // Counted events are used only when the stored result lacks the numbers.
    const fromEvents = Boolean(stats && (stats.completed || stats.events));
    const duration = typeof usage.elapsed_seconds === 'number' ? usage.elapsed_seconds : elapsedSeconds(run, stats);
    return {
      runId: run?.run_id || result?.run_id || '', status, label: statusLabel(status), tone: statusTone(status),
      outcome: typeof result?.summary === 'string' && result.summary.trim() ? short(result.summary, 600) : '',
      changedFiles: changed, tests, errors, open,
      duration: formatDuration(duration ?? NaN),
      modelCalls: typeof usage.model_calls === 'number' ? usage.model_calls : fromEvents ? stats.modelCalls : null,
      toolCalls: typeof result?.tool_calls === 'number' ? result.tool_calls : checks && checks.length ? checks.length : fromEvents ? stats.toolCalls : null,
    };
  }

  function summaryText(summary) {
    const unknown = 'nicht erfasst';
    const lines = [`Run ${summary.runId}: ${summary.label}`];
    if (summary.outcome) lines.push(`Ergebnis: ${summary.outcome}`);
    lines.push(`Geänderte Dateien: ${summary.changedFiles === null ? unknown : summary.changedFiles.length ? summary.changedFiles.join(', ') : 'keine'}`);
    lines.push(`Tests: ${summary.tests === null ? unknown : summary.tests.length ? '' : 'keine Testläufe erfasst'}`.trimEnd());
    for (const test of summary.tests || []) lines.push(`  ${test.ok ? '✓' : '✗'} ${test.command}${test.exitCode !== null ? ` (Exit-Code ${test.exitCode})` : ''}`);
    if (summary.errors.length) { lines.push('Fehler:'); for (const error of summary.errors) lines.push(`  - ${error}`); }
    if (summary.open.length) { lines.push('Offene Punkte:'); for (const item of summary.open) lines.push(`  - ${item}`); }
    lines.push(`Laufzeit: ${summary.duration || unknown}`);
    lines.push(`Modellaufrufe: ${summary.modelCalls ?? unknown} · Tool-Aufrufe: ${summary.toolCalls ?? unknown}`);
    return lines.join('\n');
  }

  const api = { statusLabel, statusTone, toolActivity, isTestCommand, newStats, applyEvent, lastActionText, formatDuration, elapsedSeconds, liveStatus, summarize, summaryText, liveUsage, modelText, tokenText, callText, errorKindText, providerErrorText, costText, budgetText, budgetStopText, usd, addDecimal };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.RunStatus = api;
})(typeof window !== 'undefined' ? window : globalThis);
