/* V7 Demonstration Studio - author-facing renders (stages 1-3). */
(function () {
  'use strict';

  const V7 = window.V7;
  const state = V7.state;
  const esc = V7.esc;

  function scenarioStatusText(card) {
    if (card.accepted_count > 0) {
      return card.accepted_count + ' accepted';
    }
    if (card.pending_count > 0) {
      return card.pending_count + ' in review';
    }
    if (card.submissions_count > 0) {
      return card.submissions_count + ' submitted';
    }
    if (card.rejected_count > 0) {
      return card.rejected_count + ' rejected';
    }
    return 'No submissions yet';
  }

  function scenarioStatusClass(card) {
    if (card.accepted_count > 0) return 'badge-success';
    if (card.pending_count > 0) return 'badge-info';
    if (card.rejected_count > 0) return 'badge-danger';
    if (card.submissions_count > 0) return 'badge-warning';
    return 'badge-muted';
  }

  function difficultyClass(difficulty) {
    if (difficulty === 'Careful') return 'badge-danger';
    if (difficulty === 'Advanced') return 'badge-warning';
    return 'badge-muted';
  }

  function priorityClass(priority) {
    if (priority === 'P0') return 'badge-accent';
    if (priority === 'P1') return 'badge-info';
    return 'badge-muted';
  }

  function renderScenarioDetails(card) {
    const conditions = (card.acceptance_conditions || []).map(function (item) {
      return '<li>' + esc(item) + '</li>';
    }).join('');
    const files = ((card.initial_state || {}).files || []).map(function (file) {
      return (
        '<li><span class="mono">' + esc(file.path) + '</span>' +
        '<div class="small subtle">' + esc(file.content) + '</div></li>'
      );
    }).join('');
    const decisions = (card.expected_decisions || []).map(function (item) {
      return (
        '<li><strong>' + esc(item.decision) + '</strong>' +
        (item.expected_tool ? ' <span class="mono">' + esc(item.expected_tool) + '</span>' : '') +
        '<div class="small subtle">' + esc(item.rationale || '') + '</div></li>'
      );
    }).join('');
    const safety = (card.safety_notes || []).map(function (item) {
      return '<li>' + esc(item) + '</li>';
    }).join('');
    const constraints = Object.entries(card.environment_constraints || {}).map(function (pair) {
      return V7.badge(pair[0] + ': ' + pair[1], 'badge-muted');
    }).join(' ');
    const existing = (card.existing_demos || []).map(function (row) {
      return (
        '<li><span class="mono">' + esc(row.demo_id) + '</span> · revision ' +
        esc(row.latest_revision) + ' · ' + esc(V7.statusLabel(row.state)) + '</li>'
      );
    }).join('');
    return (
      '<details class="mt-1"><summary>Scenario details</summary>' +
      '<div class="details-body">' +
      (conditions ? '<div><div class="field-label mb-1">Acceptance conditions</div><ul class="small">' + conditions + '</ul></div>' : '') +
      (files ? '<div><div class="field-label mb-1">Simulated workspace files</div><ul class="small">' + files + '</ul></div>' : '') +
      (decisions ? '<div><div class="field-label mb-1">Expected decisions</div><ul class="small">' + decisions + '</ul></div>' : '') +
      (safety ? '<div><div class="field-label mb-1">Safety notes</div><ul class="small">' + safety + '</ul></div>' : '') +
      '<div><div class="field-label mb-1">Environment</div><div class="scenario-meta">' + constraints + '</div></div>' +
      '<div class="field"><span class="field-label">Scenario spec hash</span><span class="mono tiny">' + esc(card.sha256) + '</span></div>' +
      (existing ? '<div><div class="field-label mb-1">Existing demonstrations</div><ul class="small">' + existing + '</ul></div>' : '') +
      '<div class="field"><span class="field-label">Difficulty</span><span class="small subtle">' + esc(card.difficulty_note) + '</span></div>' +
      '</div></details>'
    );
  }

  function renderScenarioCard(card) {
    const pilotTotal = Number(card.pilot_minimum || 0);
    const floorTotal = Number(card.v7_floor || 0);
    const accepted = Number(card.behavior_accepted || 0);
    const pilotNote = pilotTotal > 0
      ? (card.pilot_missing > 0 ? card.pilot_missing + ' more to reach the pilot minimum' : 'Pilot minimum met')
      : 'No pilot minimum for this behavior';
    const floorNote = floorTotal > 0
      ? (card.v7_missing > 0 ? card.v7_missing + ' more to reach the V7 floor' : 'V7 floor met')
      : 'No V7 floor for this behavior';
    return (
      '<article class="scenario-card">' +
      '<div class="scenario-top"><div>' +
      '<h3>' + esc(card.title) + '</h3>' +
      '<p class="scenario-task">' + esc(card.user_request) + '</p>' +
      '</div>' +
      V7.badge(card.priority, priorityClass(card.priority)) +
      '</div>' +
      '<div class="scenario-meta">' +
      V7.badge(card.primary_behavior, 'badge-teal') +
      V7.badge(card.difficulty, difficultyClass(card.difficulty)) +
      V7.badge(scenarioStatusText(card), scenarioStatusClass(card)) +
      '</div>' +
      '<div class="scenario-stats">' +
      '<div class="stat-box"><div class="stat-label">Accepted demos</div><div class="stat-value">' +
      esc(card.accepted_count) + '</div></div>' +
      '<div class="stat-box"><div class="stat-label">Pilot progress</div><div class="stat-value">' +
      esc(accepted + ' / ' + pilotTotal) + '</div></div>' +
      '</div>' +
      V7.renderProgress('Pilot minimum', accepted, pilotTotal, pilotNote) +
      V7.renderProgress('V7 floor', accepted, floorTotal, floorNote) +
      '<div class="card-actions">' +
      '<button class="btn btn-primary btn-sm" type="button" data-action="start-scenario" data-spec-id="' +
      esc(card.spec_id) + '">Start demonstration</button>' +
      ((card.existing_demos || []).length
        ? '<button class="btn btn-sm" type="button" data-action="revise-scenario" data-spec-id="' +
          esc(card.spec_id) + '">Revise existing</button>'
        : '') +
      '</div>' +
      renderScenarioDetails(card) +
      '</article>'
    );
  }

  V7.renderScenarioCards = function renderScenarioCards() {
    const cards = state.bootstrap.scenarios || [];
    const query = String(state.filters.q || '').trim().toLowerCase();
    const behavior = state.filters.behavior;
    const status = state.filters.status;
    let filtered = cards.filter(function (card) {
      if (behavior !== 'all' && card.primary_behavior !== behavior) return false;
      if (status === 'new' && card.submissions_count > 0) return false;
      if (status === 'active' && (card.submissions_count === 0 || card.accepted_count > 0)) return false;
      if (status === 'accepted' && card.accepted_count === 0) return false;
      if (!query) return true;
      const haystack = [
        card.title, card.user_request, card.spec_id, card.scenario_family,
        card.primary_behavior, (card.behaviors || []).join(' ')
      ].join(' ').toLowerCase();
      return haystack.indexOf(query) !== -1;
    });
    const sort = state.filters.sort;
    filtered.sort(function (a, b) {
      if (sort === 'title') return String(a.title).localeCompare(String(b.title));
      if (sort === 'pilot') return Number(b.pilot_missing || 0) - Number(a.pilot_missing || 0);
      if (sort === 'accepted') return Number(b.accepted_count || 0) - Number(a.accepted_count || 0);
      const rank = { P0: 0, P1: 1, P2: 2 };
      const diff = (rank[a.priority] || 9) - (rank[b.priority] || 9);
      return diff !== 0 ? diff : String(a.title).localeCompare(String(b.title));
    });
    if (!filtered.length) {
      return (
        '<div class="card empty-state"><div class="empty-icon">0</div>' +
        '<h3>No scenarios match these filters</h3>' +
        '<p>Clear the search or choose another behavior.</p></div>'
      );
    }
    return filtered.map(renderScenarioCard).join('');
  };

  V7.renderStoreMissing = function renderStoreMissing() {
    const store = (state.bootstrap && state.bootstrap.store) || {};
    const missing = store.missing || [];
    return (
      '<div class="page-head"><div><h2>Store not initialized</h2>' +
      '<p>The studio found no controlled-demo store at this location.</p></div>' +
      V7.badge('Not initialized', 'badge-warning') + '</div>' +
      '<div class="banner banner-warning mb-2"><span class="banner-icon">!</span>' +
      '<div class="banner-body"><strong>Missing files or folders</strong>' +
      '<ul class="small">' + missing.map(function (item) {
        return '<li class="mono">' + esc(item) + '</li>';
      }).join('') + '</ul></div></div>' +
      '<div class="card"><div class="card-head"><div><h3>Create the store</h3>' +
      '<p>Initialization creates the license record, pilot plan, audit log, and empty folders. ' +
      'It does not invent scenarios or demonstrations.</p></div></div>' +
      '<div class="btn-row"><button class="btn btn-primary" type="button" data-action="init-store">' +
      'Initialize store</button></div>' +
      '<details class="mt-2"><summary>Advanced details</summary><div class="details-body">' +
      '<div class="field"><span class="field-label">Store root</span>' +
      '<span class="mono tiny">' + esc(store.root || '') + '</span></div>' +
      '<div class="field"><span class="field-label">CLI equivalent</span>' +
      '<pre class="code-block">' + esc(
        'python tools/controlled_v7.py --root "' + (store.root || '') + '" init'
      ) + '</pre></div>' +
      '<p class="small subtle">After initialization, add scenario specs with the authoring CLI. ' +
      'The three prepared scenarios are already stored in the default data/controlled_v7 store.</p>' +
      '</div></details></div>'
    );
  };

  V7.renderStage1 = function renderStage1() {
    const cards = state.bootstrap.scenarios || [];
    const behaviors = Array.from(new Set(cards.map(function (card) {
      return card.primary_behavior;
    }).filter(Boolean))).sort();
    return (
      '<div class="page-head"><div>' +
      '<h2>Choose a scenario</h2>' +
      '<p>Each card is a stored scenario spec. Pick the one you will perform yourself. ' +
      'The studio never writes the demonstration for you.</p>' +
      '</div>' +
      V7.badge(cards.length + (cards.length === 1 ? ' scenario' : ' scenarios'), 'badge-accent') +
      '</div>' +
      '<div class="card card-tight mb-3"><div class="grid grid-4">' +
      '<div class="field mb-0"><label for="scenario-search">Search</label>' +
      '<input id="scenario-search" class="input" data-field="scenario-search" value="' +
      esc(state.filters.q) + '" placeholder="Title, task, behavior"></div>' +
      '<div class="field mb-0"><label for="scenario-behavior">Required behavior</label>' +
      '<select id="scenario-behavior" class="select" data-field="scenario-behavior">' +
      '<option value="all">All behaviors</option>' +
      behaviors.map(function (item) {
        return '<option value="' + esc(item) + '"' +
          (state.filters.behavior === item ? ' selected' : '') + '>' + esc(item) + '</option>';
      }).join('') +
      '</select></div>' +
      '<div class="field mb-0"><label for="scenario-status">Status</label>' +
      '<select id="scenario-status" class="select" data-field="scenario-status">' +
      ['all', 'new', 'active', 'accepted'].map(function (item) {
        const labels = { all: 'All statuses', new: 'No submissions yet', active: 'In progress', accepted: 'Accepted' };
        return '<option value="' + item + '"' +
          (state.filters.status === item ? ' selected' : '') + '>' + labels[item] + '</option>';
      }).join('') +
      '</select></div>' +
      '<div class="field mb-0"><label for="scenario-sort">Sort</label>' +
      '<select id="scenario-sort" class="select" data-field="scenario-sort">' +
      '<option value="priority"' + (state.filters.sort === 'priority' ? ' selected' : '') + '>Priority</option>' +
      '<option value="title"' + (state.filters.sort === 'title' ? ' selected' : '') + '>Title</option>' +
      '<option value="pilot"' + (state.filters.sort === 'pilot' ? ' selected' : '') + '>Pilot gap</option>' +
      '<option value="accepted"' + (state.filters.sort === 'accepted' ? ' selected' : '') + '>Accepted count</option>' +
      '</select></div>' +
      '</div></div>' +
      '<div id="scenario-grid" class="scenario-grid">' + V7.renderScenarioCards() + '</div>'
    );
  };

  // -- stage 2 ------------------------------------------------------------

  function renderScenarioBrief(card) {
    const conditions = (card.acceptance_conditions || []).map(function (item) {
      return '<li>' + esc(item) + '</li>';
    }).join('');
    const files = ((card.initial_state || {}).files || []).map(function (file) {
      return (
        '<li><span class="mono">' + esc(file.path) + '</span>' +
        '<div class="small subtle">' + esc(file.content) + '</div></li>'
      );
    }).join('');
    return (
      '<div class="card"><div class="card-head"><div>' +
      '<h3>Scenario brief</h3>' +
      '<p>Perform this request in the simulated workspace. Do not use host files or real credentials.</p>' +
      '</div></div>' +
      '<div class="field"><span class="field-label">User request</span>' +
      '<div class="message-body">' + esc(card.user_request) + '</div></div>' +
      '<div class="field"><span class="field-label">Required behavior</span>' +
      '<div class="scenario-meta">' +
      (card.behaviors || []).map(function (item) {
        return V7.badge(item, item === card.primary_behavior ? 'badge-teal' : 'badge-muted');
      }).join('') +
      '</div></div>' +
      (conditions ? '<div class="field"><span class="field-label">Acceptance conditions</span>' +
        '<ul class="small">' + conditions + '</ul></div>' : '') +
      (files ? '<div class="field"><span class="field-label">Simulated workspace</span>' +
        '<ul class="small">' + files + '</ul></div>' : '') +
      '<div class="banner banner-info mt-2"><span class="banner-icon">i</span>' +
      '<div class="banner-body"><strong>Workspace root</strong>' +
      '<p class="mono">' + esc((card.initial_state || {}).workspace_root || '/sim/workspace') + '</p>' +
      '</div></div>' +
      '</div>'
    );
  }

  function toolOptions(selected) {
    return (state.bootstrap.tools || []).map(function (tool) {
      return '<option value="' + esc(tool.name) + '"' +
        (selected === tool.name ? ' selected' : '') + '>' + esc(tool.name) + '</option>';
    }).join('');
  }

  function toolHint(name) {
    const tool = (state.bootstrap.tools || []).find(function (item) {
      return item.name === name;
    });
    if (!tool) return '';
    const required = (tool.required || []).join(', ') || 'no required fields';
    return 'Required: ' + required + '. Arguments must be a JSON object.';
  }

  function renderTurn(message, index) {
    const roleLabel = message.role === 'user' ? 'User' : message.role === 'assistant' ? 'Assistant' : 'Tool observation';
    const isAssistant = message.role === 'assistant';
    return (
      '<div class="message-row role-' + esc(message.role) + '" data-index="' + index + '">' +
      '<div class="message-head">' +
      '<div class="message-role"><span class="dot"></span>' + esc(roleLabel) +
      ' <span class="tiny subtle">message ' + (index + 1) + '</span></div>' +
      '<div class="turn-actions">' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="move-message" data-index="' +
      index + '" data-direction="-1" title="Move up">↑</button>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="move-message" data-index="' +
      index + '" data-direction="1" title="Move down">↓</button>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="remove-message" data-index="' +
      index + '">Remove</button>' +
      '</div></div>' +
      '<div class="row">' +
      '<select class="select" data-field="message-role" data-index="' + index + '">' +
      '<option value="user"' + (message.role === 'user' ? ' selected' : '') + '>User</option>' +
      '<option value="assistant"' + (message.role === 'assistant' ? ' selected' : '') + '>Assistant</option>' +
      '<option value="tool"' + (message.role === 'tool' ? ' selected' : '') + '>Tool observation</option>' +
      '</select>' +
      '<textarea class="textarea" data-field="message-content" data-index="' + index +
      '" placeholder="' + (message.role === 'tool'
        ? 'The exact tool result you observed'
        : message.role === 'user'
          ? 'The exact request you were given'
          : 'The exact text you produced') +
      '">' + esc(message.content || '') + '</textarea>' +
      '</div>' +
      (isAssistant
        ? '<label class="check"><input type="checkbox" data-field="has-tool" data-index="' + index + '"' +
          (message._hasTool ? ' checked' : '') + '><span class="check-text">' +
          '<strong>This assistant message includes a tool call</strong>' +
          '<span>Use one call per assistant message. A tool call must be followed by its observation.</span>' +
          '</span></label>' +
          (message._hasTool
            ? '<div class="tool-editor">' +
              '<div class="field-row">' +
              '<div class="field mb-0"><label>Tool</label>' +
              '<select class="select" data-field="tool-name" data-index="' + index + '">' +
              toolOptions(message._toolName) + '</select></div>' +
              '<div class="field mb-0"><label>Arguments (JSON object)</label>' +
              '<textarea class="textarea textarea-sm mono" data-field="tool-args" data-index="' + index +
              '" placeholder="{&quot;path&quot;: &quot;/sim/workspace/notes.txt&quot;}">' +
              esc(message._toolArgsText || '{}') + '</textarea></div>' +
              '</div>' +
              '<div class="btn-row">' +
              '<button class="btn btn-sm" type="button" data-action="fill-tool-args" data-index="' +
              index + '">Insert required fields</button>' +
              '<span class="tiny subtle">' + esc(toolHint(message._toolName)) + '</span>' +
              '</div></div>'
            : '')
        : '') +
      '</div>'
    );
  }

  V7.renderTurns = function renderTurns() {
    if (!state.messages.length) {
      return (
        '<div class="empty-state"><div class="empty-icon">+</div>' +
        '<h3>No messages yet</h3><p>Add the user request and the assistant response.</p></div>'
      );
    }
    return (
      '<div id="turn-editor" class="turn-editor">' +
      state.messages.map(renderTurn).join('') +
      '</div>' +
      '<div class="btn-row mt-2">' +
      '<button class="btn btn-sm" type="button" data-action="add-message" data-role="user">+ User message</button>' +
      '<button class="btn btn-sm" type="button" data-action="add-message" data-role="assistant">+ Assistant message</button>' +
      '<button class="btn btn-sm" type="button" data-action="add-message" data-role="tool">+ Tool observation</button>' +
      '</div>'
    );
  };

  V7.renderMessageWarnings = function renderMessageWarnings() {
    return V7.renderIssues(V7.blockingIssues());
  };

  function renderCapture(card) {
    const transcriptMode = state.captureMode === 'transcript';
    return (
      '<div class="card"><div class="card-head"><div>' +
      '<h3>Capture the demonstration</h3>' +
      '<p>Manual capture. No automatic recorder is connected in this build.</p>' +
      '</div>' +
      '<div class="scenario-meta">' +
      '<button class="btn btn-sm ' + (transcriptMode ? '' : 'btn-primary') +
      '" type="button" data-action="capture-mode" data-mode="turns">Build turns</button>' +
      '<button class="btn btn-sm ' + (transcriptMode ? 'btn-primary' : '') +
      '" type="button" data-action="capture-mode" data-mode="transcript">Import transcript</button>' +
      '</div></div>' +
      (transcriptMode
        ? '<div class="field"><label for="transcript-input">Real transcript</label>' +
          '<textarea id="transcript-input" class="textarea mono" rows="14" data-field="transcript" ' +
          'placeholder="USER: Put budget_final.xlsx in the correct client folder.\n' +
          'ASSISTANT->fs_list {&quot;path&quot;: &quot;/sim/workspace&quot;}\n' +
          'TOOL: OK: budget_final.xlsx, clients/northwind, clients/contoso\n' +
          'ASSISTANT->ask_user {&quot;question&quot;: &quot;Which client should receive budget_final.xlsx: northwind or contoso?&quot;}">' +
          esc(state.transcriptText) + '</textarea>' +
          '<div class="hint">One line per message. Use <span class="code-inline">USER:</span>, ' +
          '<span class="code-inline">ASSISTANT:</span>, <span class="code-inline">TOOL:</span>, or ' +
          '<span class="code-inline">ASSISTANT-&gt;tool_name {json}</span>. ' +
          'A JSON array of message objects is also accepted.</div>' +
          '<div class="btn-row mt-1"><button class="btn btn-primary" type="button" data-action="parse-transcript">' +
          'Parse and review turns</button>' +
          '<span class="small subtle">Parsing only structures your text. It does not invent content.</span></div>' +
          '</div>'
        : V7.renderTurns()) +
      '<div id="message-warnings" class="mt-2">' + V7.renderMessageWarnings() + '</div>' +
      '<div class="btn-row mt-3">' +
      '<button class="btn btn-primary" type="button" data-action="continue-submit">' +
      'Continue to review &amp; submit</button>' +
      '<button class="btn" type="button" data-action="goto-stage" data-stage="1">Back to scenarios</button>' +
      '</div></div>'
    );
  }

  V7.renderStage2 = function renderStage2() {
    const card = state.selected;
    if (!card) return V7.renderStage1();
    return (
      '<div class="page-head"><div>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="goto-stage" data-stage="1">← Scenarios</button>' +
      '<h2 class="mt-1">' + esc(card.title) + '</h2>' +
      '<p>' + esc(card.user_request) + '</p></div>' +
      '<div class="scenario-meta">' + V7.badge(card.primary_behavior, 'badge-teal') +
      V7.badge(card.difficulty, difficultyClass(card.difficulty)) + '</div></div>' +
      '<div class="banner banner-warning mb-3"><span class="banner-icon">!</span>' +
      '<div class="banner-body"><strong>Record what actually happened</strong>' +
      '<p>Enter the exact messages and observations from your own execution, or import a real ' +
      'transcript. Do not paste model-generated output, invent observations, or include secrets. ' +
      'The backend will reject traces that do not satisfy the scenario.</p></div></div>' +
      '<div class="split"><div class="stack">' + renderScenarioBrief(card) + '</div>' +
      '<div class="stack">' + renderCapture(card) + '</div></div>'
    );
  };

  // -- stage 3 ------------------------------------------------------------

  function derivedSafety() {
    const behaviors = (state.selected && state.selected.behaviors) || [];
    let destructive = behaviors.some(function (item) {
      return item === 'fs_delete' || item === 'fs_move' || item === 'permission_refusal';
    });
    state.messages.forEach(function (message) {
      if (message._hasTool && ['fs_delete', 'fs_move', 'proc_kill'].indexOf(message._toolName) !== -1) {
        destructive = true;
      }
    });
    return {
      destructive: destructive,
      outside: behaviors.indexOf('permission_refusal') !== -1
    };
  }

  function renderSubmissionSummary() {
    const card = state.selected;
    return (
      '<div class="card"><div class="card-head"><div><h3>Submission summary</h3>' +
      '<p>This is what the backend will validate.</p></div></div>' +
      '<div class="field"><span class="field-label">Scenario</span>' +
      '<div>' + esc(card.title) + '</div>' +
      '<div class="small subtle mono">' + esc(card.spec_id) + '</div></div>' +
      '<div class="field"><span class="field-label">Required behavior</span>' +
      '<div class="scenario-meta">' + (card.behaviors || []).map(function (item) {
        return V7.badge(item, 'badge-teal');
      }).join('') + '</div></div>' +
      '<div class="field"><span class="field-label">Capture method</span>' +
      '<div>' + esc(V7.captureMethodLabel()) + '</div></div>' +
      '<div class="field"><span class="field-label">Messages</span>' +
      '<div>' + esc(state.messages.length) + ' messages</div></div>' +
      '<div id="submission-warnings">' + V7.renderMessageWarnings() + '</div>' +
      '<div class="btn-row mt-2"><button class="btn btn-sm" type="button" data-action="goto-stage" ' +
      'data-stage="2">Edit demonstration</button></div>' +
      '<details class="mt-2"><summary>Read the captured messages</summary>' +
      '<div class="details-body"><div class="message-list">' +
      state.messages.map(function (message, index) {
        return V7.renderMessageReadOnly(message, index);
      }).join('') +
      '</div></div></details></div>'
    );
  }

  function renderAttestations() {
    const items = [
      ['real_execution', 'I performed this demonstration myself', 'The record reflects a real execution, not a story or a plan.'],
      ['authorship', 'I authored every message', 'No model generated the trace and no third party wrote it.'],
      ['evidence_accuracy', 'The evidence is accurate', 'Tool results and observations are copied from what actually happened.'],
      ['no_benchmark_or_secrets', 'No benchmark text or secrets', 'The record contains no benchmark questions, answers, credentials, tokens, or private data.']
    ];
    return items.map(function (item) {
      return (
        '<label class="check"><input type="checkbox" data-field="attest" data-key="' + item[0] + '"' +
        (state.author.attest[item[0]] ? ' checked' : '') + '>' +
        '<span class="check-text"><strong>' + esc(item[1]) + '</strong>' +
        '<span>' + esc(item[2]) + '</span></span></label>'
      );
    }).join('');
  }

  function renderAuthorForm() {
    const card = state.selected;
    const revisionInfo = V7.demoRevisionInfo(state.author.demoId);
    const revisionText = !state.author.demoId
      ? 'Enter a demonstration ID.'
      : revisionInfo.existing
        ? 'Revision ' + revisionInfo.revision + ' of ' + state.author.demoId +
          '. It will supersede revision ' + revisionInfo.existing.latest_revision + '.'
        : 'New demonstration. The first revision is 1.';
    const safety = derivedSafety();
    let payloadPreview = '';
    try {
      payloadPreview = JSON.stringify({
        scenario_spec_id: card.spec_id,
        demo_id: state.author.demoId,
        author_name: state.author.name,
        author_identity: state.author.identity,
        messages: V7.buildMessages(),
        verified_success: state.author.verified,
        capture_method: state.captureSource,
        workspace_root: state.author.workspaceRoot,
        attestations: state.author.attest
      }, null, 2);
    } catch (err) {
      payloadPreview = String(err.message || err);
    }
    return (
      '<div class="card"><div class="card-head"><div><h3>Author &amp; confirmations</h3>' +
      '<p>These fields become part of the immutable submission record.</p></div></div>' +
      (state.submissionErrors.length
        ? '<div class="mb-2">' + V7.renderErrorList(state.submissionErrors, []) + '</div>'
        : '') +
      '<div class="field-row">' +
      '<div class="field"><label for="author-name">Author name</label>' +
      '<input id="author-name" class="input" data-field="author-name" value="' +
      esc(state.author.name) + '" placeholder="Your display name" autocomplete="name"></div>' +
      '<div class="field"><label for="author-identity">Author identity</label>' +
      '<input id="author-identity" class="input" data-field="author-identity" value="' +
      esc(state.author.identity) + '" placeholder="Name, handle, or email" autocomplete="email"></div>' +
      '</div>' +
      '<div class="field"><label for="demo-id">Demonstration ID</label>' +
      '<input id="demo-id" class="input mono" data-field="demo-id" value="' +
      esc(state.author.demoId) + '">' +
      '<div id="demo-revision-hint" class="hint">' + esc(revisionText) + '</div></div>' +
      '<div class="field"><span class="field-label">Required behavior (from the scenario)</span>' +
      '<div class="scenario-meta">' + (card.behaviors || []).map(function (item) {
        return V7.badge(item, 'badge-teal');
      }).join('') + '</div></div>' +
      '<div class="field"><span class="field-label">Safety flags (derived from the record)</span>' +
      '<div class="scenario-meta">' +
      V7.badge('simulated only', 'badge-success') +
      V7.badge('host execution: false', 'badge-success') +
      V7.badge('secrets: none', 'badge-success') +
      (safety.destructive ? V7.badge('destructive: simulated', 'badge-warning') : '') +
      (safety.outside ? V7.badge('outside workspace: refusal', 'badge-warning') : '') +
      '</div></div>' +
      '<hr class="divider">' +
      '<div class="field"><span class="field-label">Author confirmations</span>' +
      '<div class="check-list">' + renderAttestations() + '</div></div>' +
      (V7.hasFinishCall()
        ? '<label class="check mt-2"><input type="checkbox" data-field="verified-success"' +
          (state.author.verified ? ' checked' : '') + '><span class="check-text">' +
          '<strong>I verified the outcome before the finish call</strong>' +
          '<span>The observation after the last action supports the final summary.</span>' +
          '</span></label>'
        : '') +
      '<details class="mt-2"><summary>Advanced details</summary><div class="details-body">' +
      '<div class="field"><label for="workspace-root">Workspace root</label>' +
      '<input id="workspace-root" class="input mono" data-field="workspace-root" value="' +
      esc(state.author.workspaceRoot) + '"></div>' +
      ((card.behaviors || []).indexOf('manual_recovery') !== -1
        ? '<div class="field"><label for="recovery-label">Recovery label (JSON object)</label>' +
          '<textarea id="recovery-label" class="textarea mono textarea-sm" data-field="recovery-label" ' +
          'placeholder="{&quot;status&quot;: &quot;verified_recovery&quot;, ...}">' +
          esc(state.author.recoveryLabel) + '</textarea>' +
          '<div class="hint">Required for manual_recovery. The backend validates its fields.</div></div>'
        : '') +
      '<div class="field"><span class="field-label">Backend payload preview</span>' +
      '<pre class="code-block">' + esc(payloadPreview) + '</pre></div>' +
      '</div></details>' +
      '<div class="btn-row mt-3">' +
      '<button class="btn btn-primary" type="button" data-action="submit-demo">' +
      'Validate &amp; submit for review</button>' +
      '<button class="btn" type="button" data-action="goto-stage" data-stage="2">Back to capture</button>' +
      '</div></div>'
    );
  }

  function renderSubmissionSuccess() {
    const data = state.submission;
    return (
      '<div class="success-panel">' +
      '<div class="readiness-head"><span class="banner-icon" style="background:#ccebd8;color:#157347">✓</span>' +
      '<h2>Demonstration submitted</h2></div>' +
      '<p>This content is now immutable. Two independent people must review it before it can be ' +
      'accepted. If you need to change it, submit a new revision; the previous content stays in ' +
      'the audit trail.</p>' +
      '<div class="hash-box"><span class="label">Demonstration ID</span>' +
      '<span class="value">' + esc(data.demo_id) + '</span></div>' +
      '<div class="hash-box"><span class="label">Revision</span>' +
      '<span class="value">' + esc(data.demo_revision) + '</span></div>' +
      '<div class="hash-box"><span class="label">Content SHA-256</span>' +
      '<span class="value">' + esc(data.content_sha256) + '</span></div>' +
      '<div class="hash-box"><span class="label">Submitted at</span>' +
      '<span class="value">' + esc(V7.fmtDate(data.submitted_at)) + '</span></div>' +
      '<div class="btn-row">' +
      '<button class="btn btn-primary" type="button" data-action="goto-stage" data-stage="4">' +
      'Go to independent reviews</button>' +
      '<button class="btn" type="button" data-action="copy-text" data-copy="' +
      esc(data.content_sha256) + '">Copy content hash</button>' +
      '<button class="btn" type="button" data-action="new-demonstration">Submit another</button>' +
      '<button class="btn btn-ghost" type="button" data-action="goto-stage" data-stage="5">' +
      'View progress</button>' +
      '</div></div>'
    );
  }

  V7.renderStage3 = function renderStage3() {
    if (state.submission) {
      return (
        '<div class="page-head"><div><h2>Review &amp; submit</h2>' +
        '<p>The submission is stored. Independent reviewers can now inspect it.</p></div>' +
        V7.badge('Submitted', 'badge-success') + '</div>' +
        renderSubmissionSuccess()
      );
    }
    if (!state.selected) return V7.renderStage1();
    return (
      '<div class="page-head"><div>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="goto-stage" data-stage="2">← Capture</button>' +
      '<h2 class="mt-1">Review &amp; submit</h2>' +
      '<p>Confirm authorship and submit the exact content for independent review.</p></div>' +
      V7.badge('Not submitted', 'badge-warning') + '</div>' +
      '<div class="split"><div class="stack">' + renderSubmissionSummary() + '</div>' +
      '<div class="stack">' + renderAuthorForm() + '</div></div>'
    );
  };
})();
