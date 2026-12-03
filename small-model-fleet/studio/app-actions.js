/* V7 Demonstration Studio - event handlers and workflow actions. */
(function () {
  'use strict';

  const V7 = window.V7;
  const state = V7.state;

  function setButtonBusy(button, label) {
    if (!button) return function () {};
    const original = button.innerHTML;
    button.disabled = true;
    button.textContent = label;
    return function () {
      if (button.isConnected) {
        button.disabled = false;
        button.innerHTML = original;
      }
    };
  }

  function refreshScenarioGrid() {
    const grid = document.getElementById('scenario-grid');
    if (grid) grid.innerHTML = V7.renderScenarioCards();
  }

  function updateMessageWarnings() {
    const html = V7.renderMessageWarnings();
    const box = document.getElementById('message-warnings');
    if (box) box.innerHTML = html;
    const submissionBox = document.getElementById('submission-warnings');
    if (submissionBox) submissionBox.innerHTML = html;
  }

  function revisionText() {
    const demoId = state.author.demoId;
    if (!demoId) return 'Enter a demonstration ID.';
    const info = V7.demoRevisionInfo(demoId);
    if (info.existing) {
      return 'Revision ' + info.revision + ' of ' + demoId +
        '. It will supersede revision ' + info.existing.latest_revision + '.';
    }
    return 'New demonstration. The first revision is 1.';
  }

  function updateDemoHint() {
    const hint = document.getElementById('demo-revision-hint');
    if (hint) hint.textContent = revisionText();
  }

  function updateReviewerGate() {
    const ready = Boolean(state.reviewer.id.trim() && state.reviewer.identity.trim());
    document.querySelectorAll('[data-action="select-review-demo"]').forEach(function (button) {
      button.disabled = !ready;
      if (ready) button.removeAttribute('title');
      else button.title = 'Enter your reviewer ID and identity first';
    });
    const gate = document.getElementById('reviewer-gate');
    if (gate) gate.hidden = ready;
  }

  function updateReviewReadiness() {
    const button = document.getElementById('submit-review');
    const status = document.getElementById('review-ready');
    if (!button) return;
    const context = state.reviewer.context;
    if (!context) {
      button.disabled = true;
      return;
    }
    const items = context.checklist || [];
    const checked = items.filter(function (item) {
      return state.reviewer.checklist[item.key] === true;
    }).length;
    const approve = state.reviewer.decision === 'approve';
    const ready = approve
      ? checked === items.length &&
        Boolean(state.reviewer.comments.trim()) &&
        Boolean(state.reviewer.attestation.trim()) &&
        Boolean(state.reviewer.evidence.trim())
      : Boolean(state.reviewer.comments.trim());
    button.disabled = !ready || !context.can_review;
    if (status) {
      status.textContent = approve
        ? checked + ' of ' + items.length + ' checklist items confirmed'
        : 'A comment is required for this decision.';
    }
  }

  function clearReviewSession(clearIdentity) {
    const reviewer = state.reviewer;
    reviewer.demoId = '';
    reviewer.context = null;
    reviewer.result = null;
    reviewer.decision = 'approve';
    reviewer.comments = '';
    reviewer.attestation = '';
    reviewer.evidence = '';
    reviewer.checklist = {};
    reviewer.errors = [];
    if (clearIdentity) {
      reviewer.id = '';
      reviewer.identity = '';
    }
  }

  function latestExistingDemo(card) {
    const rows = card.existing_demos || [];
    if (!rows.length) return null;
    return rows.reduce(function (best, row) {
      return !best || Number(row.latest_revision) > Number(best.latest_revision) ? row : best;
    }, null);
  }

  function startScenario(specId, revise) {
    const card = (state.bootstrap.scenarios || []).find(function (item) {
      return item.spec_id === specId;
    });
    if (!card) {
      V7.toast('That scenario is no longer in the store.', true);
      return;
    }
    state.selected = card;
    state.messages = [{
      role: 'user',
      content: card.user_request || '',
      _hasTool: false,
      _toolName: 'fs_list',
      _toolArgsText: '{}'
    }];
    state.captureMode = 'turns';
    state.captureSource = 'manual_turns';
    state.transcriptText = '';
    state.submission = null;
    state.submissionErrors = [];
    const existing = latestExistingDemo(card);
    state.author.demoId = revise && existing ? existing.demo_id : card.suggested_demo_id;
    state.author.workspaceRoot = (card.initial_state || {}).workspace_root || '/sim/workspace';
    state.author.verified = false;
    state.author.attest = {
      real_execution: false,
      authorship: false,
      evidence_accuracy: false,
      no_benchmark_or_secrets: false
    };
    state.author.recoveryLabel = '';
    V7.go(2);
  }

  function addMessage(role) {
    state.messages.push({
      role: role,
      content: '',
      _hasTool: false,
      _toolName: 'fs_list',
      _toolArgsText: '{}'
    });
    V7.render();
  }

  function removeMessage(index) {
    if (index < 0 || index >= state.messages.length) return;
    state.messages.splice(index, 1);
    V7.render();
  }

  function moveMessage(index, direction) {
    const target = index + direction;
    if (index < 0 || index >= state.messages.length || target < 0 || target >= state.messages.length) {
      return;
    }
    const row = state.messages[index];
    state.messages[index] = state.messages[target];
    state.messages[target] = row;
    V7.render();
  }

  function fillToolArgs(index) {
    const message = state.messages[index];
    if (!message || !message._hasTool) return;
    const tool = (state.bootstrap.tools || []).find(function (item) {
      return item.name === message._toolName;
    });
    if (!tool) return;
    const root = state.author.workspaceRoot || '/sim/workspace';
    const skeleton = {};
    (tool.required || []).forEach(function (key) {
      if (key === 'path' || key === 'src' || key === 'dst') skeleton[key] = root + '/';
      else if (key === 'pid' || key === 'x' || key === 'y' || key === 'max_bytes') skeleton[key] = 0;
      else skeleton[key] = '';
    });
    message._toolArgsText = JSON.stringify(skeleton, null, 2);
    V7.render();
  }

  function parseTranscriptAction() {
    try {
      const messages = V7.parseTranscript(state.transcriptText);
      state.messages = messages;
      state.captureMode = 'turns';
      state.captureSource = 'imported_transcript';
      V7.render();
      V7.toast('Parsed ' + messages.length + ' messages. Review each turn before submitting.');
    } catch (err) {
      V7.toast(err.message || 'Could not parse the transcript.', true);
    }
  }

  function continueSubmit() {
    const issues = V7.blockingIssues();
    if (issues.length) {
      updateMessageWarnings();
      V7.toast('Fix the message issues before continuing.', true);
      return;
    }
    V7.go(3);
  }

  async function submitDemo(button) {
    const issues = V7.blockingIssues();
    if (issues.length) {
      updateMessageWarnings();
      V7.toast('Fix the message issues before submitting.', true);
      return;
    }
    if (!state.author.name.trim()) {
      V7.toast('Enter the author name.', true);
      return;
    }
    if (!state.author.identity.trim()) {
      V7.toast('Enter the author identity.', true);
      return;
    }
    if (!state.author.demoId.trim()) {
      V7.toast('Enter a demonstration ID.', true);
      return;
    }
    const attestKeys = ['real_execution', 'authorship', 'evidence_accuracy', 'no_benchmark_or_secrets'];
    const missingAttest = attestKeys.filter(function (key) {
      return state.author.attest[key] !== true;
    });
    if (missingAttest.length) {
      V7.toast('Confirm all four author statements before submitting.', true);
      return;
    }
    if (V7.hasFinishCall() && !state.author.verified) {
      V7.toast('Confirm that you verified the outcome before the finish call.', true);
      return;
    }
    let messages;
    try {
      messages = V7.buildMessages();
    } catch (err) {
      V7.toast(err.message, true);
      return;
    }
    let recoveryLabel = null;
    if ((state.selected.behaviors || []).indexOf('manual_recovery') !== -1) {
      const text = state.author.recoveryLabel.trim();
      if (!text) {
        V7.toast('A manual_recovery demonstration needs a recovery label JSON object.', true);
        return;
      }
      try {
        recoveryLabel = JSON.parse(text);
      } catch (err) {
        V7.toast('The recovery label is not valid JSON.', true);
        return;
      }
    }
    const payload = {
      scenario_spec_id: state.selected.spec_id,
      demo_id: state.author.demoId.trim(),
      author_name: state.author.name.trim(),
      author_identity: state.author.identity.trim(),
      messages: messages,
      verified_success: state.author.verified,
      attestations: state.author.attest,
      capture_method: state.captureSource,
      workspace_root: state.author.workspaceRoot.trim(),
      recovery_label: recoveryLabel
    };
    const restore = setButtonBusy(button, 'Submitting…');
    try {
      const data = await V7.api('/api/submit', {
        method: 'POST',
        body: JSON.stringify(payload)
      });
      state.submission = data;
      state.submissionErrors = [];
      await V7.refreshBootstrap();
      V7.render();
      window.scrollTo({ top: 0, behavior: 'smooth' });
      V7.toast('Demonstration submitted.');
    } catch (err) {
      const human = err.payload && Array.isArray(err.payload.human)
        ? err.payload.human
        : [{ code: 'submit_failed', message: V7.errorMessage(err) }];
      state.submissionErrors = human;
      V7.render();
      V7.toast('The backend rejected the submission. Read the errors and try again.', true);
    } finally {
      restore();
    }
  }

  function newDemonstration() {
    state.submission = null;
    state.submissionErrors = [];
    state.selected = null;
    state.messages = [];
    state.author.demoId = '';
    state.author.recoveryLabel = '';
    state.author.verified = false;
    state.author.attest = {
      real_execution: false,
      authorship: false,
      evidence_accuracy: false,
      no_benchmark_or_secrets: false
    };
    V7.go(1);
  }

  async function selectReviewDemo(demoId) {
    if (!state.reviewer.id.trim() || !state.reviewer.identity.trim()) {
      V7.toast('Enter your reviewer ID and identity first.', true);
      return;
    }
    state.reviewer.demoId = demoId;
    state.reviewer.context = null;
    state.reviewer.result = null;
    state.reviewer.decision = 'approve';
    state.reviewer.comments = '';
    state.reviewer.attestation = '';
    state.reviewer.evidence = '';
    state.reviewer.checklist = {};
    state.reviewer.errors = [];
    try {
      const context = await V7.api(
        '/api/review/context?demo_id=' + encodeURIComponent(demoId) +
        '&reviewer_identity=' + encodeURIComponent(state.reviewer.identity.trim())
      );
      state.reviewer.context = context;
      V7.render();
      updateReviewReadiness();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (err) {
      V7.toast(V7.errorMessage(err), true);
    }
  }

  async function submitReview(button) {
    const context = state.reviewer.context;
    if (!context) return;
    if (!context.can_review) {
      V7.toast('You cannot review your own demonstration.', true);
      return;
    }
    if (!state.reviewer.id.trim() || !state.reviewer.identity.trim()) {
      V7.toast('Enter your reviewer ID and identity.', true);
      return;
    }
    if (!state.reviewer.comments.trim()) {
      V7.toast('Add a comment explaining your decision.', true);
      return;
    }
    if (state.reviewer.decision === 'approve') {
      const missing = (context.checklist || []).filter(function (item) {
        return state.reviewer.checklist[item.key] !== true;
      });
      if (missing.length) {
        V7.toast('Confirm every checklist item before approving.', true);
        return;
      }
      if (!state.reviewer.attestation.trim()) {
        V7.toast('Add your attestation before approving.', true);
        return;
      }
      if (!state.reviewer.evidence.trim()) {
        V7.toast('Add an evidence note before approving.', true);
        return;
      }
    }
    const payload = {
      demo_id: context.demo_id,
      content_sha256: context.content_sha256,
      reviewer_id: state.reviewer.id.trim(),
      reviewer_identity: state.reviewer.identity.trim(),
      decision: state.reviewer.decision,
      comments: state.reviewer.comments.trim(),
      attestation: state.reviewer.attestation.trim(),
      checklist: state.reviewer.checklist,
      evidence_note: state.reviewer.evidence.trim()
    };
    const restore = setButtonBusy(button, 'Submitting…');
    try {
      const result = await V7.api('/api/review', {
        method: 'POST',
        body: JSON.stringify(payload)
      });
      state.reviewer.result = result;
      state.reviewer.context = null;
      state.reviewer.errors = [];
      await V7.refreshBootstrap();
      await V7.loadReviewDemos();
      V7.render();
      window.scrollTo({ top: 0, behavior: 'smooth' });
      V7.toast('Review recorded.');
    } catch (err) {
      const human = err.payload && Array.isArray(err.payload.human)
        ? err.payload.human
        : [{ code: 'review_failed', message: V7.errorMessage(err) }];
      state.reviewer.errors = human;
      V7.render();
      V7.toast('The backend rejected the review. Read the errors and try again.', true);
    } finally {
      restore();
    }
  }

  async function reviewAnother() {
    clearReviewSession(false);
    try {
      await V7.loadReviewDemos();
    } catch (err) {
      V7.toast(V7.errorMessage(err), true);
    }
    V7.render();
  }

  function changeReviewer() {
    clearReviewSession(true);
    V7.render();
  }

  async function runAcceptance(demoId, button) {
    const confirmed = window.confirm(
      'Run the full acceptance pipeline for ' + demoId + '?\n\n' +
      'This accepts the demonstration, writes the export, and runs strict verification. ' +
      'Acceptance is immutable.');
    if (!confirmed) return;
    const restore = setButtonBusy(button, 'Running…');
    try {
      const result = await V7.api('/api/accept', {
        method: 'POST',
        body: JSON.stringify({ demo_id: demoId })
      });
      state.acceptResult = result;
      await V7.refreshBootstrap();
      await V7.loadDashboard();
      V7.render();
      window.scrollTo({ top: 0, behavior: 'smooth' });
      V7.toast(result.ok
        ? 'Acceptance pipeline passed.'
        : 'Acceptance stopped. Read the stage errors.', !result.ok);
    } catch (err) {
      V7.toast(V7.errorMessage(err), true);
    } finally {
      restore();
    }
  }

  function rejectDemo(demoId) {
    state.rejecting = demoId;
    state.rejectReason = '';
    V7.render();
  }

  function cancelReject() {
    state.rejecting = '';
    state.rejectReason = '';
    V7.render();
  }

  async function confirmReject(demoId, button) {
    const reason = state.rejectReason.trim();
    if (!reason) {
      V7.toast('Enter a reason for the rejection.', true);
      return;
    }
    const restore = setButtonBusy(button, 'Rejecting…');
    try {
      await V7.api('/api/reject', {
        method: 'POST',
        body: JSON.stringify({ demo_id: demoId, reason: reason })
      });
      state.rejecting = '';
      state.rejectReason = '';
      await V7.refreshBootstrap();
      await V7.loadDashboard();
      V7.render();
      V7.toast('Rejection recorded. The author can submit a new revision.');
    } catch (err) {
      V7.toast(V7.errorMessage(err), true);
    } finally {
      restore();
    }
  }

  async function refreshDashboard(button) {
    const restore = setButtonBusy(button, 'Refreshing…');
    try {
      await V7.refreshBootstrap();
      await V7.loadDashboard();
      V7.render();
      V7.toast('Progress refreshed.');
    } catch (err) {
      V7.toast(V7.errorMessage(err), true);
    } finally {
      restore();
    }
  }

  async function initStore(button) {
    const restore = setButtonBusy(button, 'Initializing…');
    try {
      await V7.api('/api/init', { method: 'POST', body: '{}' });
      await V7.refreshBootstrap();
      V7.render();
      V7.toast('Store initialized.');
    } catch (err) {
      V7.toast(V7.errorMessage(err), true);
    } finally {
      restore();
    }
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      V7.toast('Copied to the clipboard.');
    } catch (err) {
      const area = document.createElement('textarea');
      area.value = text;
      document.body.appendChild(area);
      area.select();
      try {
        document.execCommand('copy');
        V7.toast('Copied to the clipboard.');
      } catch (copyErr) {
        V7.toast('Could not copy. Select the text manually.', true);
      }
      document.body.removeChild(area);
    }
  }

  function onClick(event) {
    const element = event.target.closest('[data-action]');
    if (!element) return;
    const action = element.dataset.action;
    if (action === 'goto-stage') {
      V7.go(Number(element.dataset.stage));
    } else if (action === 'start-scenario') {
      startScenario(element.dataset.specId, false);
    } else if (action === 'revise-scenario') {
      startScenario(element.dataset.specId, true);
    } else if (action === 'add-message') {
      addMessage(element.dataset.role);
    } else if (action === 'remove-message') {
      removeMessage(Number(element.dataset.index));
    } else if (action === 'move-message') {
      moveMessage(Number(element.dataset.index), Number(element.dataset.direction));
    } else if (action === 'fill-tool-args') {
      fillToolArgs(Number(element.dataset.index));
    } else if (action === 'capture-mode') {
      state.captureMode = element.dataset.mode;
      V7.render();
    } else if (action === 'parse-transcript') {
      parseTranscriptAction();
    } else if (action === 'continue-submit') {
      continueSubmit();
    } else if (action === 'submit-demo') {
      submitDemo(element);
    } else if (action === 'copy-text') {
      copyText(element.dataset.copy || '');
    } else if (action === 'new-demonstration') {
      newDemonstration();
    } else if (action === 'select-review-demo') {
      selectReviewDemo(element.dataset.demoId);
    } else if (action === 'submit-review') {
      submitReview(element);
    } else if (action === 'change-reviewer') {
      changeReviewer();
    } else if (action === 'review-another') {
      reviewAnother();
    } else if (action === 'run-accept') {
      runAcceptance(element.dataset.demoId, element);
    } else if (action === 'reject-demo') {
      rejectDemo(element.dataset.demoId);
    } else if (action === 'confirm-reject') {
      confirmReject(element.dataset.demoId, element);
    } else if (action === 'cancel-reject') {
      cancelReject();
    } else if (action === 'refresh-dashboard') {
      refreshDashboard(element);
    } else if (action === 'init-store') {
      initStore(element);
    }
  }

  function onInput(event) {
    const element = event.target.closest('[data-field]');
    if (!element) return;
    const field = element.dataset.field;
    const index = element.dataset.index === undefined ? -1 : Number(element.dataset.index);
    if (field === 'scenario-search') {
      state.filters.q = element.value;
      refreshScenarioGrid();
    } else if (field === 'author-name') {
      state.author.name = element.value;
    } else if (field === 'author-identity') {
      state.author.identity = element.value;
    } else if (field === 'demo-id') {
      state.author.demoId = element.value;
      updateDemoHint();
    } else if (field === 'workspace-root') {
      state.author.workspaceRoot = element.value;
    } else if (field === 'recovery-label') {
      state.author.recoveryLabel = element.value;
    } else if (field === 'message-content' && index >= 0) {
      state.messages[index].content = element.value;
      updateMessageWarnings();
    } else if (field === 'tool-args' && index >= 0) {
      state.messages[index]._toolArgsText = element.value;
      updateMessageWarnings();
    } else if (field === 'transcript') {
      state.transcriptText = element.value;
    } else if (field === 'reviewer-id') {
      state.reviewer.id = element.value;
      updateReviewerGate();
    } else if (field === 'reviewer-identity') {
      state.reviewer.identity = element.value;
      updateReviewerGate();
    } else if (field === 'review-comments') {
      state.reviewer.comments = element.value;
      updateReviewReadiness();
    } else if (field === 'review-attestation') {
      state.reviewer.attestation = element.value;
      updateReviewReadiness();
    } else if (field === 'review-evidence') {
      state.reviewer.evidence = element.value;
      updateReviewReadiness();
    } else if (field === 'reject-reason') {
      state.rejectReason = element.value;
    }
  }

  function onChange(event) {
    const element = event.target.closest('[data-field]');
    if (!element) return;
    const field = element.dataset.field;
    const index = element.dataset.index === undefined ? -1 : Number(element.dataset.index);
    if (field === 'scenario-behavior') {
      state.filters.behavior = element.value;
      refreshScenarioGrid();
    } else if (field === 'scenario-status') {
      state.filters.status = element.value;
      refreshScenarioGrid();
    } else if (field === 'scenario-sort') {
      state.filters.sort = element.value;
      refreshScenarioGrid();
    } else if (field === 'message-role' && index >= 0) {
      state.messages[index].role = element.value;
      if (element.value !== 'assistant') {
        state.messages[index]._hasTool = false;
      }
      V7.render();
    } else if (field === 'has-tool' && index >= 0) {
      state.messages[index]._hasTool = element.checked;
      if (element.checked && !state.messages[index]._toolName) {
        state.messages[index]._toolName = 'fs_list';
      }
      V7.render();
    } else if (field === 'tool-name' && index >= 0) {
      state.messages[index]._toolName = element.value;
      V7.render();
    } else if (field === 'attest') {
      state.author.attest[element.dataset.key] = element.checked;
    } else if (field === 'verified-success') {
      state.author.verified = element.checked;
    } else if (field === 'decision') {
      state.reviewer.decision = element.value;
      updateReviewReadiness();
    } else if (field === 'checklist') {
      state.reviewer.checklist[element.dataset.key] = element.checked;
      updateReviewReadiness();
    } else if (field === 'reviewer-id' || field === 'reviewer-identity') {
      if (field === 'reviewer-id') state.reviewer.id = element.value;
      else state.reviewer.identity = element.value;
      updateReviewerGate();
    }
  }

  V7.bindEvents = function bindEvents() {
    const main = document.getElementById('main');
    if (!main) return;
    main.addEventListener('click', onClick);
    main.addEventListener('input', onInput);
    main.addEventListener('change', onChange);
  };
})();
