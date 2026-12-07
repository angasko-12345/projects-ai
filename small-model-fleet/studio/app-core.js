/* V7 Demonstration Studio - core state, helpers, API, navigation. */
(function () {
  'use strict';

  const V7 = (window.V7 = window.V7 || {});

  const state = (V7.state = {
    bootstrap: null,
    token: '',
    stage: 1,
    selected: null,
    messages: [],
    captureMode: 'turns',
    captureSource: 'manual_turns',
    transcriptText: '',
    submission: null,
    submissionErrors: [],
    author: {
      name: '',
      identity: '',
      demoId: '',
      verified: false,
      attest: {
        real_execution: false,
        authorship: false,
        evidence_accuracy: false,
        no_benchmark_or_secrets: false
      },
      workspaceRoot: '',
      recoveryLabel: '',
      showAdvanced: false
    },
    reviewer: {
      id: '',
      identity: '',
      demoId: '',
      context: null,
      result: null,
      decision: 'approve',
      comments: '',
      attestation: '',
      evidence: '',
      checklist: {},
      errors: []
    },
    reviewDemos: [],
    dashboard: null,
    acceptResult: null,
    rejecting: '',
    rejectReason: '',
    busy: false,
    filters: { q: '', behavior: 'all', status: 'all', sort: 'priority' }
  });

  // -- tiny helpers -------------------------------------------------------

  V7.esc = function esc(value) {
    return String(value === null || value === undefined ? '' : value).replace(
      /[&<>"']/g,
      function (ch) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
      }
    );
  };

  V7.fmtDate = function fmtDate(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  };

  V7.shortHash = function shortHash(value) {
    const text = String(value || '');
    if (text.length <= 20) return text || '—';
    return text.slice(0, 12) + '…' + text.slice(-6);
  };

  V7.clamp = function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  };

  V7.pct = function pct(value, total) {
    if (!total || total <= 0) return 0;
    return V7.clamp(Math.round((Number(value || 0) / Number(total)) * 100), 0, 100);
  };

  V7.progressBar = function progressBar(value, total, className) {
    const width = V7.pct(value, total);
    const cls = className ? ' ' + className : '';
    return (
      '<div class="progress-track"><div class="progress-fill' + cls +
      '" style="width:' + width + '%"></div></div>'
    );
  };

  V7.renderProgress = function renderProgress(label, value, total, note, className) {
    return (
      '<div class="progress">' +
      '<div class="progress-head"><span>' + V7.esc(label) + '</span><span>' +
      V7.esc(String(value) + ' / ' + String(total)) + '</span></div>' +
      V7.progressBar(value, total, className) +
      (note ? '<div class="tiny subtle">' + V7.esc(note) + '</div>' : '') +
      '</div>'
    );
  };

  V7.statusLabel = function statusLabel(value) {
    const labels = {
      missing: 'Not submitted',
      submitted: 'Submitted',
      pending_reviews: 'Awaiting review',
      changes_requested: 'Revision required',
      rejected: 'Review rejected',
      ready_to_accept: 'Ready to accept',
      accepted: 'Accepted'
    };
    return labels[value] || (value ? String(value) : 'Unknown');
  };

  V7.statusBadgeClass = function statusBadgeClass(value) {
    if (value === 'accepted') return 'badge-success';
    if (value === 'ready_to_accept') return 'badge-teal';
    if (value === 'rejected') return 'badge-danger';
    if (value === 'changes_requested') return 'badge-warning';
    if (value === 'pending_reviews' || value === 'submitted') return 'badge-info';
    return 'badge-muted';
  };

  V7.renderErrorList = function renderErrorList(human, technical) {
    const rows = Array.isArray(human) ? human : [];
    const codes = Array.isArray(technical) ? technical : [];
    if (!rows.length && !codes.length) return '';
    const items = rows.length
      ? rows.map(function (row) {
          return (
            '<li class="error-item"><strong>' + V7.esc(row.message) + '</strong>' +
            (row.code ? '<span class="mono tiny">' + V7.esc(row.code) + '</span>' : '') +
            '</li>'
          );
        }).join('')
      : codes.map(function (code) {
          return (
            '<li class="error-item"><strong>The workflow rejected this step.</strong>' +
            '<span class="mono tiny">' + V7.esc(code) + '</span></li>'
          );
        }).join('');
    return '<ul class="error-list">' + items + '</ul>';
  };

  V7.renderIssues = function renderIssues(issues) {
    if (!issues.length) {
      return (
        '<div class="banner banner-success"><span class="banner-icon">✓</span>' +
        '<div class="banner-body"><strong>Structure looks ready.</strong>' +
        '<p>The backend will still run the full scenario and safety gates on submit.</p>' +
        '</div></div>'
      );
    }
    return (
      '<div class="banner banner-warning"><span class="banner-icon">!</span>' +
      '<div class="banner-body"><strong>Fix these before continuing</strong>' +
      '<ul class="error-list mt-1">' +
      issues.map(function (issue) {
        return '<li class="error-item"><strong>' + V7.esc(issue) + '</strong></li>';
      }).join('') +
      '</ul></div></div>'
    );
  };

  V7.badge = function badge(text, className) {
    return '<span class="badge ' + (className || 'badge-muted') + '">' + V7.esc(text) + '</span>';
  };

  // -- API ----------------------------------------------------------------

  V7.api = async function api(path, options) {
    const opts = options || {};
    const headers = Object.assign(
      { 'Content-Type': 'application/json', 'X-Studio-Token': state.token || '' },
      opts.headers || {}
    );
    const response = await fetch(path, Object.assign({}, opts, { headers: headers }));
    let data = null;
    try {
      data = await response.json();
    } catch (err) {
      data = {
        ok: false,
        errors: ['unreadable_response'],
        human: [{ code: 'unreadable_response', message: 'The studio returned an unreadable response.' }]
      };
    }
    if (!response.ok) {
      const error = new Error('request_failed');
      error.payload = data;
      error.status = response.status;
      throw error;
    }
    return data;
  };

  V7.loadBootstrap = async function loadBootstrap() {
    const data = await V7.api('/api/bootstrap');
    state.bootstrap = data;
    state.token = data.token || state.token;
    V7.resolveSelected();
    V7.updateStorePill();
    return data;
  };

  V7.refreshBootstrap = async function refreshBootstrap() {
    await V7.loadBootstrap();
  };

  V7.loadReviewDemos = async function loadReviewDemos() {
    const data = await V7.api('/api/review/demos');
    state.reviewDemos = data.demos || [];
    return state.reviewDemos;
  };

  V7.loadDashboard = async function loadDashboard() {
    const data = await V7.api('/api/dashboard');
    state.dashboard = data;
    return data;
  };

  V7.resolveSelected = function resolveSelected() {
    if (!state.selected || !state.bootstrap) return;
    const found = (state.bootstrap.scenarios || []).find(function (card) {
      return card.spec_id === state.selected.spec_id;
    });
    state.selected = found || null;
  };

  V7.updateStorePill = function updateStorePill() {
    const pill = document.getElementById('store-pill');
    if (!pill || !state.bootstrap) return;
    const info = state.bootstrap.store || {};
    if (info.initialized) {
      pill.textContent = 'Store ready';
      pill.className = 'pill pill-success';
    } else {
      pill.textContent = 'Store not initialized';
      pill.className = 'pill pill-warning';
    }
  };

  V7.toast = function toast(message, isError) {
    const el = document.getElementById('toast');
    if (!el) return;
    el.textContent = message;
    el.className = 'toast show' + (isError ? ' is-error' : '');
    window.clearTimeout(V7._toastTimer);
    V7._toastTimer = window.setTimeout(function () {
      el.className = 'toast';
    }, isError ? 6000 : 3600);
  };

  V7.updateStepper = function updateStepper() {
    const steps = document.querySelectorAll('.step');
    steps.forEach(function (step) {
      const number = Number(step.dataset.stage);
      step.classList.toggle('is-active', number === state.stage);
      step.classList.toggle('is-complete', number < state.stage);
    });
  };

  // -- navigation ---------------------------------------------------------

  V7.go = async function go(stage) {
    const target = Number(stage);
    if (target === 2 && !state.selected) {
      V7.toast('Choose a scenario first.', true);
      return;
    }
    if (target === 3 && (!state.selected || state.messages.length < 2)) {
      V7.toast('Capture at least two messages before reviewing the submission.', true);
      return;
    }
    state.stage = target;
    try {
      if (target === 4) await V7.loadReviewDemos();
      if (target === 5) await V7.loadDashboard();
    } catch (err) {
      V7.toast(V7.errorMessage(err), true);
    }
    V7.render();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  V7.errorMessage = function errorMessage(err) {
    if (err && err.payload && Array.isArray(err.payload.human) && err.payload.human.length) {
      return err.payload.human[0].message;
    }
    if (err && err.message) return err.message;
    return 'Something went wrong.';
  };

  V7.render = function render() {
    V7.updateStepper();
    const main = document.getElementById('main');
    if (!main) return;
    if (!state.bootstrap) {
      main.innerHTML =
        '<div class="loading-card"><div class="spinner" aria-hidden="true"></div>' +
        '<p>Loading the controlled-demo store…</p></div>';
      return;
    }
    if (!state.bootstrap.store || !state.bootstrap.store.initialized) {
      main.innerHTML = V7.renderStoreMissing();
      return;
    }
    if (state.stage === 1) main.innerHTML = V7.renderStage1();
    else if (state.stage === 2) main.innerHTML = V7.renderStage2();
    else if (state.stage === 3) main.innerHTML = V7.renderStage3();
    else if (state.stage === 4) main.innerHTML = V7.renderStage4();
    else main.innerHTML = V7.renderStage5();
  };

  // -- message helpers ----------------------------------------------------

  V7.hasFinishCall = function hasFinishCall() {
    return state.messages.some(function (message) {
      return message.role === 'assistant' && message._hasTool && message._toolName === 'finish';
    });
  };

  V7.buildMessages = function buildMessages() {
    return state.messages.map(function (message, index) {
      const out = { role: message.role, content: message.content || '' };
      if (message.role === 'assistant' && message._hasTool) {
        if (!message._toolName) throw new Error('Message ' + (index + 1) + ': choose a tool.');
        let args = {};
        const text = String(message._toolArgsText || '').trim();
        if (text) {
          try {
            args = JSON.parse(text);
          } catch (err) {
            throw new Error('Message ' + (index + 1) + ': tool arguments are not valid JSON.');
          }
        }
        if (typeof args !== 'object' || args === null || Array.isArray(args)) {
          throw new Error('Message ' + (index + 1) + ': tool arguments must be a JSON object.');
        }
        out.tool_calls = [{ name: message._toolName, arguments: args }];
      }
      return out;
    });
  };

  V7.blockingIssues = function blockingIssues() {
    const issues = [];
    const msgs = state.messages;
    if (!msgs.length) {
      return ['Add the user request and the assistant response.'];
    }
    if (msgs.length < 2) issues.push('Add at least two messages.');
    if (msgs[0].role !== 'user') issues.push('The first message must be from the user.');
    if (msgs[0].role === 'user' && !String(msgs[0].content || '').trim()) {
      issues.push('The first user message is empty.');
    }
    const last = msgs[msgs.length - 1];
    if (last.role !== 'assistant') issues.push('The last message must be from the assistant.');
    if (last.role === 'assistant' && !last._hasTool && !String(last.content || '').trim()) {
      issues.push('The final assistant message is empty.');
    }
    msgs.forEach(function (message, index) {
      if (message.role === 'assistant' && message._hasTool) {
        if (!message._toolName) issues.push('Message ' + (index + 1) + ': choose a tool.');
        const text = String(message._toolArgsText || '').trim();
        if (text) {
          try {
            const parsed = JSON.parse(text);
            if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
              throw new Error('not object');
            }
          } catch (err) {
            issues.push('Message ' + (index + 1) + ': tool arguments must be a JSON object.');
          }
        }
        if (message._toolName === 'finish' && index !== msgs.length - 1) {
          issues.push('The finish call must be the last message.');
        }
        if (message._toolName === 'ask_user' && index !== msgs.length - 1) {
          issues.push('The ask_user call must be the last message.');
        }
        if (message._toolName !== 'finish' && message._toolName !== 'ask_user') {
          const next = msgs[index + 1];
          if (!next || next.role !== 'tool') {
            issues.push(
              'Message ' + (index + 1) + ': the ' + message._toolName +
              ' call needs a tool observation immediately after it.');
          }
        }
      }
      if (message.role === 'tool') {
        const previous = msgs[index - 1];
        if (!previous || previous.role !== 'assistant' || !previous._hasTool) {
          issues.push('Message ' + (index + 1) + ': this tool observation has no preceding tool call.');
        }
      }
    });
    return Array.from(new Set(issues));
  };

  V7.normalizeImportedMessages = function normalizeImportedMessages(raw) {
    if (!Array.isArray(raw)) throw new Error('The transcript must be a JSON array of messages.');
    return raw.map(function (message, index) {
      if (!message || typeof message !== 'object') {
        throw new Error('Message ' + (index + 1) + ' is not an object.');
      }
      const role = String(message.role || '');
      if (['user', 'assistant', 'tool'].indexOf(role) === -1) {
        throw new Error('Message ' + (index + 1) + ' has an invalid role.');
      }
      const out = {
        role: role,
        content: String(message.content === null || message.content === undefined ? '' : message.content),
        _hasTool: false,
        _toolName: 'fs_list',
        _toolArgsText: '{}'
      };
      const calls = message.tool_calls || [];
      if (!Array.isArray(calls)) throw new Error('Message ' + (index + 1) + ' has invalid tool_calls.');
      if (calls.length > 1) throw new Error('Message ' + (index + 1) + ' has more than one tool call.');
      if (calls.length === 1) {
        const call = calls[0] || {};
        const fn = call.function || {};
        const name = String(call.name || fn.name || '');
        const args = call.arguments !== undefined ? call.arguments : fn.arguments;
        if (!name) throw new Error('Message ' + (index + 1) + ' has a tool call without a name.');
        out._hasTool = true;
        out._toolName = name;
        out._toolArgsText = typeof args === 'string'
          ? args
          : JSON.stringify(args && typeof args === 'object' ? args : {}, null, 2);
      }
      return out;
    });
  };

  V7.parseTranscript = function parseTranscript(text) {
    const trimmed = String(text || '').trim();
    if (!trimmed) throw new Error('Paste a transcript first.');
    if (trimmed.charAt(0) === '[') {
      return V7.normalizeImportedMessages(JSON.parse(trimmed));
    }
    const messages = [];
    let current = null;
    const lines = String(text).split(/\r?\n/);
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      const callMatch = line.match(
        /^(?:ASSISTANT|A)\s*->\s*([A-Za-z0-9_]+)\s*(?::\s*)?(\{.*\})?\s*$/i
      );
      if (callMatch) {
        let args = {};
        if (callMatch[2]) {
          try {
            args = JSON.parse(callMatch[2]);
          } catch (err) {
            throw new Error('Line ' + (index + 1) + ': the tool arguments are not valid JSON.');
          }
        }
        current = {
          role: 'assistant',
          content: '',
          _hasTool: true,
          _toolName: callMatch[1],
          _toolArgsText: JSON.stringify(args, null, 2)
        };
        messages.push(current);
        continue;
      }
      const roleMatch = line.match(/^(USER|ASSISTANT|TOOL)\s*:\s?(.*)$/i);
      if (roleMatch) {
        current = {
          role: roleMatch[1].toLowerCase(),
          content: roleMatch[2],
          _hasTool: false,
          _toolName: 'fs_list',
          _toolArgsText: '{}'
        };
        messages.push(current);
        continue;
      }
      if (current) {
        current.content += (current.content ? '\n' : '') + line;
      } else if (line.trim()) {
        throw new Error(
          'Line ' + (index + 1) +
          ' must start with USER:, ASSISTANT:, TOOL:, or ASSISTANT->tool_name {...}.');
      }
    }
    if (!messages.length) throw new Error('No messages were found in the transcript.');
    return messages;
  };

  V7.demoRevisionInfo = function demoRevisionInfo(demoId) {
    if (!state.selected) return { revision: 1, existing: null };
    const existing = (state.selected.existing_demos || []).find(function (row) {
      return row.demo_id === demoId;
    });
    if (!existing) return { revision: 1, existing: null };
    return { revision: Number(existing.latest_revision || 0) + 1, existing: existing };
  };

  V7.captureMethodLabel = function captureMethodLabel() {
    return state.captureSource === 'imported_transcript'
      ? 'Imported real transcript'
      : 'Typed manually, turn by turn';
  };

  // -- boot ---------------------------------------------------------------

  async function boot() {
    try {
      await V7.loadBootstrap();
      V7.render();
    } catch (err) {
      const main = document.getElementById('main');
      if (main) {
        main.innerHTML =
          '<div class="banner banner-danger"><span class="banner-icon">!</span>' +
          '<div class="banner-body"><strong>The studio could not load.</strong>' +
          '<p>' + V7.esc(V7.errorMessage(err)) + '</p>' +
          '<p class="small">Make sure the local server is running and reload the page.</p>' +
          '</div></div>';
      }
    }
  }

  V7.boot = boot;

  document.addEventListener('DOMContentLoaded', function () {
    V7.bindEvents();
    const refresh = document.getElementById('refresh-btn');
    if (refresh) {
      refresh.addEventListener('click', async function () {
        try {
          await V7.loadBootstrap();
          if (state.stage === 4) await V7.loadReviewDemos();
          if (state.stage === 5) await V7.loadDashboard();
          V7.render();
          V7.toast('Refreshed.');
        } catch (err) {
          V7.toast(V7.errorMessage(err), true);
        }
      });
    }
    document.querySelectorAll('.step').forEach(function (step) {
      step.addEventListener('click', function () {
        V7.go(Number(step.dataset.stage));
      });
    });
    boot();
  });
})();
