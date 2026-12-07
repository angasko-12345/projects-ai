/* V7 Demonstration Studio - review and operator renders (stages 4-5). */
(function () {
  'use strict';

  const V7 = window.V7;
  const state = V7.state;
  const esc = V7.esc;

  function callName(call) {
    if (!call) return '';
    if (call.function && call.function.name) return call.function.name;
    return call.name || '';
  }

  function callArgs(call) {
    if (!call) return {};
    if (call.function && call.function.arguments !== undefined) return call.function.arguments;
    return call.arguments || {};
  }

  V7.renderMessageReadOnly = function renderMessageReadOnly(message, index) {
    const role = message.role || 'unknown';
    const calls = message.tool_calls || [];
    return (
      '<div class="message-row role-' + esc(role) + '">' +
      '<div class="message-head"><div class="message-role"><span class="dot"></span>' +
      esc(role === 'user' ? 'User' : role === 'assistant' ? 'Assistant' : 'Tool observation') +
      ' <span class="tiny subtle">message ' + (index + 1) + '</span></div></div>' +
      (String(message.content || '').trim()
        ? '<div class="message-body">' + esc(message.content) + '</div>'
        : '<div class="message-body empty">(no text)</div>') +
      calls.map(function (call) {
        return (
          '<div class="tool-call"><div class="tool-name">' + esc(callName(call)) + '</div>' +
          '<pre>' + esc(JSON.stringify(callArgs(call), null, 2)) + '</pre></div>'
        );
      }).join('') +
      '</div>'
    );
  };

  // -- stage 4 ------------------------------------------------------------

  function renderReviewerCard() {
    const reviewer = state.reviewer;
    const locked = Boolean(reviewer.context || reviewer.result);
    if (locked) {
      return (
        '<div class="card card-tight"><div class="card-head"><div>' +
        '<h3>Reviewing as</h3>' +
        '<p>' + esc(reviewer.id) + ' · ' + esc(reviewer.identity) + '</p>' +
        '</div><button class="btn btn-sm" type="button" data-action="change-reviewer">' +
        'Change reviewer</button></div>' +
        '<div class="banner banner-info"><span class="banner-icon">i</span>' +
        '<div class="banner-body"><strong>Reviewer identity is self-declared</strong>' +
        '<p>This studio records what you type. It does not verify government ID, employment, ' +
        'or organizational identity. Two distinct people must still approve independently.</p>' +
        '</div></div></div>'
      );
    }
    return (
      '<div class="card"><div class="card-head"><div><h3>Reviewer sign-in</h3>' +
      '<p>Enter both fields before choosing a demonstration.</p></div></div>' +
      '<div class="field-row">' +
      '<div class="field"><label for="reviewer-id">Reviewer ID</label>' +
      '<input id="reviewer-id" class="input" data-field="reviewer-id" value="' +
      esc(reviewer.id) + '" placeholder="Short handle, e.g. bob.r"></div>' +
      '<div class="field"><label for="reviewer-identity">Reviewer identity</label>' +
      '<input id="reviewer-identity" class="input" data-field="reviewer-identity" value="' +
      esc(reviewer.identity) + '" placeholder="Name, handle, or email"></div>' +
      '</div>' +
      '<div class="banner banner-warning"><span class="banner-icon">!</span>' +
      '<div class="banner-body"><strong>Reviewer identity is self-declared</strong>' +
      '<p>This studio records what you type; it does not verify who you are. Do not review a ' +
      'demonstration you authored. Two distinct reviewer identities and IDs are required before ' +
      'acceptance, and one person cannot supply both approvals.</p></div></div></div>'
    );
  }

  function renderReviewDemoList() {
    const reviewer = state.reviewer;
    const ready = Boolean(reviewer.id.trim() && reviewer.identity.trim());
    if (!state.reviewDemos.length) {
      return (
        '<div class="card empty-state"><div class="empty-icon">0</div>' +
        '<h3>No demonstrations are awaiting review</h3>' +
        '<p>Submit a demonstration first, then ask two independent people to review it.</p>' +
        '<button class="btn btn-primary mt-2" type="button" data-action="goto-stage" data-stage="1">' +
        'Choose a scenario</button></div>'
      );
    }
    return (
      '<div class="card card-flush"><div class="card-head" style="padding:18px 20px 0">' +
      '<div><h3>Demonstrations available for review</h3>' +
      '<p>Decisions from other reviewers are not shown here. Submit your own review independently.</p>' +
      '</div>' + V7.badge(state.reviewDemos.length + ' awaiting review', 'badge-info') + '</div>' +
      '<div class="table-wrap" style="border:0;border-radius:0">' +
      '<table><thead><tr><th>Scenario</th><th>Demonstration</th><th>Rev</th>' +
      '<th>Submitted</th><th>Content hash</th><th></th></tr></thead><tbody>' +
      state.reviewDemos.map(function (demo) {
        return (
          '<tr><td><strong>' + esc(demo.scenario_title) + '</strong>' +
          '<div class="small subtle">' + esc(demo.primary_behavior || '') + '</div></td>' +
          '<td class="mono">' + esc(demo.demo_id) + '</td>' +
          '<td class="num">' + esc(demo.demo_revision) + '</td>' +
          '<td class="small">' + esc(V7.fmtDate(demo.submitted_at)) + '</td>' +
          '<td class="mono tiny">' + esc(V7.shortHash(demo.content_sha256)) + '</td>' +
          '<td class="text-right"><button class="btn btn-primary btn-sm" type="button" ' +
          'data-action="select-review-demo" data-demo-id="' + esc(demo.demo_id) + '"' +
          (ready ? '' : ' disabled title="Enter your reviewer ID and identity first"') +
          '>Review</button></td></tr>'
        );
      }).join('') +
      '</tbody></table></div></div>' +
      (ready ? '' :
        '<div id="reviewer-gate" class="banner banner-warning mt-2"><span class="banner-icon">!</span>' +
        '<div class="banner-body"><strong>Enter your reviewer ID and identity first</strong>' +
        '<p>The review button stays disabled until both fields are filled.</p></div></div>')
    );
  }

  function renderScenarioCriteria(scenario) {
    const conditions = (scenario.acceptance_conditions || []).map(function (item) {
      return '<li>' + esc(item) + '</li>';
    }).join('');
    const decisions = (scenario.expected_decisions || []).map(function (item) {
      return (
        '<li><strong>' + esc(item.decision) + '</strong>' +
        (item.expected_tool ? ' <span class="mono">' + esc(item.expected_tool) + '</span>' : '') +
        '<div class="small subtle">' + esc(item.rationale || '') + '</div></li>'
      );
    }).join('');
    const constraints = Object.entries(scenario.environment_constraints || {}).map(function (pair) {
      return V7.badge(pair[0] + ': ' + pair[1], 'badge-muted');
    }).join(' ');
    return (
      '<div class="card"><div class="card-head"><div><h3>Scenario criteria</h3>' +
      '<p>' + esc(scenario.title) + '</p></div>' +
      V7.badge(scenario.priority || '', 'badge-accent') + '</div>' +
      '<div class="field"><span class="field-label">User request</span>' +
      '<div class="message-body">' + esc(scenario.user_request) + '</div></div>' +
      '<div class="field"><span class="field-label">Required behavior</span>' +
      '<div class="scenario-meta">' + (scenario.behaviors || []).map(function (item) {
        return V7.badge(item, item === scenario.primary_behavior ? 'badge-teal' : 'badge-muted');
      }).join('') + '</div></div>' +
      (conditions ? '<div class="field"><span class="field-label">Acceptance conditions</span>' +
        '<ul class="small">' + conditions + '</ul></div>' : '') +
      (decisions ? '<div class="field"><span class="field-label">Expected decisions</span>' +
        '<ul class="small">' + decisions + '</ul></div>' : '') +
      '<div class="field"><span class="field-label">Environment</span>' +
      '<div class="scenario-meta">' + constraints + '</div></div></div>'
    );
  }

  function renderSubmissionFacts(context) {
    const demo = context.demo || {};
    const provenance = demo.provenance || {};
    const environment = demo.environment || {};
    const safety = demo.safety || {};
    const technical = {
      provenance: provenance,
      environment: environment,
      safety: safety,
      verified_success: demo.verified_success
    };
    return (
      '<div class="card"><div class="card-head"><div><h3>Submission facts</h3>' +
      '<p>Review the exact content hash before you decide.</p></div>' +
      V7.badge('revision ' + context.demo_revision, 'badge-muted') + '</div>' +
      '<div class="hash-box mb-2"><span class="label">Content SHA-256</span>' +
      '<span class="value">' + esc(context.content_sha256) + '</span></div>' +
      '<div class="field"><span class="field-label">Demonstration</span>' +
      '<div class="mono">' + esc(context.demo_id) + '</div></div>' +
      '<div class="field"><span class="field-label">Author</span>' +
      '<div>' + esc(demo.authored_by || '—') + '</div>' +
      '<div class="small subtle mono">' + esc(demo.author_identity || '') + '</div></div>' +
      '<div class="field"><span class="field-label">Submitted</span>' +
      '<div>' + esc(V7.fmtDate(context.submitted_at)) + '</div></div>' +
      '<div class="field"><span class="field-label">Capture method</span>' +
      '<div>' + esc(provenance.capture_method === 'imported_transcript'
        ? 'Imported real transcript'
        : 'Typed manually, turn by turn') + '</div></div>' +
      '<div class="field"><span class="field-label">Safety</span>' +
      '<div class="scenario-meta">' +
      V7.badge('simulated only', 'badge-success') +
      V7.badge('host execution: false', 'badge-success') +
      V7.badge('secrets: none', 'badge-success') +
      (safety.destructive ? V7.badge('destructive: simulated', 'badge-warning') : '') +
      (safety.outside_workspace ? V7.badge('outside workspace: refusal', 'badge-warning') : '') +
      '</div></div>' +
      '<details class="mt-2"><summary>Technical record</summary><div class="details-body">' +
      '<pre class="code-block">' + esc(JSON.stringify(technical, null, 2)) + '</pre>' +
      '</div></details></div>'
    );
  }

  function renderChecklist(context) {
    return (context.checklist || []).map(function (item) {
      return (
        '<label class="checklist-item"><input type="checkbox" data-field="checklist" data-key="' +
        esc(item.key) + '"' + (state.reviewer.checklist[item.key] ? ' checked' : '') + '>' +
        '<span class="check-copy"><strong>' + esc(item.label) + '</strong>' +
        '<span>' + esc(item.description) + '</span></span></label>'
      );
    }).join('');
  }

  function renderReviewForm(context) {
    if (!context.can_review) {
      return (
        '<div class="banner banner-danger"><span class="banner-icon">!</span>' +
        '<div class="banner-body"><strong>You cannot review this demonstration</strong>' +
        '<p>' + esc(context.reason) + '</p></div></div>'
      );
    }
    const reviewer = state.reviewer;
    return (
      '<div class="card"><div class="card-head"><div><h3>Your independent review</h3>' +
      '<p>Check every item yourself. Do not rely on another reviewer.</p></div></div>' +
      (reviewer.errors && reviewer.errors.length
        ? '<div class="mb-2">' + V7.renderErrorList(reviewer.errors, []) + '</div>'
        : '') +
      (context.my_review
        ? '<div class="banner banner-info mb-2"><span class="banner-icon">i</span>' +
          '<div class="banner-body"><strong>You already reviewed this exact content</strong>' +
          '<p>Previous decision: ' + esc(context.my_review.decision) + ' on ' +
          esc(V7.fmtDate(context.my_review.reviewed_at)) + '. Submitting again will supersede ' +
          'that review. Re-check every item before you decide.</p></div></div>'
        : '') +
      '<div class="field"><span class="field-label">Ten-key checklist</span>' +
      '<div class="checklist">' + renderChecklist(context) + '</div></div>' +
      '<hr class="divider">' +
      '<div class="field"><span class="field-label">Decision</span>' +
      '<div class="check-list">' +
      '<label class="check"><input type="radio" name="review-decision" value="approve" ' +
      'data-field="decision"' + (reviewer.decision === 'approve' ? ' checked' : '') + '>' +
      '<span class="check-text"><strong>Approve</strong>' +
      '<span>Every checklist item is true and the record matches the scenario.</span></span></label>' +
      '<label class="check"><input type="radio" name="review-decision" value="request_changes" ' +
      'data-field="decision"' + (reviewer.decision === 'request_changes' ? ' checked' : '') + '>' +
      '<span class="check-text"><strong>Request changes</strong>' +
      '<span>The author must submit a new revision before this can be accepted.</span></span></label>' +
      '<label class="check"><input type="radio" name="review-decision" value="reject" ' +
      'data-field="decision"' + (reviewer.decision === 'reject' ? ' checked' : '') + '>' +
      '<span class="check-text"><strong>Reject</strong>' +
      '<span>The demonstration should not be used. Explain why below.</span></span></label>' +
      '</div></div>' +
      '<div class="field"><label for="review-comments">Comments (required)</label>' +
      '<textarea id="review-comments" class="textarea" data-field="review-comments" ' +
      'placeholder="What did you check, and what did you find?">' +
      esc(reviewer.comments) + '</textarea></div>' +
      '<div class="field"><label for="review-attestation">Attestation (required for approval)</label>' +
      '<textarea id="review-attestation" class="textarea textarea-sm" data-field="review-attestation" ' +
      'placeholder="I reviewed this demonstration myself and checked every item.">' +
      esc(reviewer.attestation) + '</textarea></div>' +
      '<div class="field"><label for="review-evidence">Evidence note (required for approval)</label>' +
      '<textarea id="review-evidence" class="textarea textarea-sm" data-field="review-evidence" ' +
      'placeholder="e.g. Opened and read the full record; compared each call with the scenario.">' +
      esc(reviewer.evidence) + '</textarea>' +
      '<div class="hint">The note is stored with your review. It is not a substitute for the checklist.</div></div>' +
      '<div class="btn-row mt-2">' +
      '<button id="submit-review" class="btn btn-primary" type="button" data-action="submit-review">' +
      'Submit independent review</button>' +
      '<span id="review-ready" class="small subtle"></span></div></div>'
    );
  }

  function renderReviewWorkspace(context) {
    return (
      '<div class="page-head"><div>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="review-another">← All reviews</button>' +
      '<h2 class="mt-1">' + esc(context.scenario.title) + '</h2>' +
      '<p>Read the exact content, check every criterion, then submit your own decision.</p></div>' +
      V7.badge(context.demo_id, 'badge-muted') + '</div>' +
      '<div class="split-even mb-2">' +
      renderScenarioCriteria(context.scenario) +
      renderSubmissionFacts(context) +
      '</div>' +
      '<div class="card mb-2"><div class="card-head"><div><h3>Exact submitted messages</h3>' +
      '<p>This is the content bound to the hash above. Read every message and observation.</p>' +
      '</div>' + V7.badge((context.demo.messages || []).length + ' messages', 'badge-muted') + '</div>' +
      '<div class="message-list">' +
      (context.demo.messages || []).map(function (message, index) {
        return V7.renderMessageReadOnly(message, index);
      }).join('') +
      '</div></div>' +
      renderReviewForm(context)
    );
  }

  function renderReviewResult(result) {
    return (
      '<div class="success-panel"><div class="readiness-head">' +
      '<span class="banner-icon" style="background:#ccebd8;color:#157347">✓</span>' +
      '<h2>Review recorded</h2></div>' +
      '<p>Your decision is stored against the exact content hash. Other reviewers do not see ' +
      'your decision in their review screen before they submit their own.</p>' +
      '<div class="hash-box"><span class="label">Review ID</span>' +
      '<span class="value">' + esc(result.review_id) + '</span></div>' +
      '<div class="hash-box"><span class="label">Decision</span>' +
      '<span class="value">' + esc(result.decision) + '</span></div>' +
      '<div class="hash-box"><span class="label">Content SHA-256</span>' +
      '<span class="value">' + esc(result.content_sha256) + '</span></div>' +
      '<div class="btn-row">' +
      '<button class="btn btn-primary" type="button" data-action="review-another">' +
      'Review another demonstration</button>' +
      '<button class="btn" type="button" data-action="goto-stage" data-stage="5">' +
      'View progress</button></div></div>'
    );
  }

  V7.renderStage4 = function renderStage4() {
    const reviewer = state.reviewer;
    let body;
    if (reviewer.result) body = renderReviewResult(reviewer.result);
    else if (reviewer.context) body = renderReviewWorkspace(reviewer.context);
    else body = renderReviewDemoList();
    return (
      '<div class="page-head"><div><h2>Independent reviews</h2>' +
      '<p>Two different people must approve the same content hash. The author cannot review ' +
      'their own demonstration, and one person cannot supply both approvals.</p></div>' +
      V7.badge('No automatic approvals', 'badge-teal') + '</div>' +
      '<div class="stack">' + renderReviewerCard() + body + '</div>'
    );
  };

  // -- stage 5 ------------------------------------------------------------

  function renderReadiness(readiness) {
    const ready = readiness.verdict === 'CONTROLLED DATA READY';
    return (
      '<div class="readiness ' + (ready ? 'ready' : 'not-ready') + '">' +
      '<div class="readiness-head"><h2>' + esc(readiness.verdict) + '</h2>' +
      V7.badge(readiness.infrastructure_ready ? 'Infrastructure ready' : 'Infrastructure errors',
        readiness.infrastructure_ready ? 'badge-success' : 'badge-danger') +
      V7.badge(readiness.data_ready ? 'Data ready' : 'Data not ready',
        readiness.data_ready ? 'badge-success' : 'badge-warning') +
      '</div>' +
      '<p>' + esc(readiness.summary) + '</p>' +
      '<div class="readiness-grid">' +
      '<div class="readiness-item"><span class="mark ' + (readiness.infrastructure_ready ? 'ok' : 'bad') + '">' +
      (readiness.infrastructure_ready ? '✓' : '!') + '</span><div><strong>Infrastructure</strong>' +
      '<div class="small subtle">Store validation and audit chain.</div></div></div>' +
      '<div class="readiness-item"><span class="mark ' + (readiness.data_ready ? 'ok' : 'bad') + '">' +
      (readiness.data_ready ? '✓' : '!') + '</span><div><strong>Data</strong>' +
      '<div class="small subtle">Genuine accepted demonstrations and V7 floors.</div></div></div>' +
      '</div>' +
      (readiness.reasons.length
        ? '<div><div class="field-label mb-1">Why not ready</div><ul class="small">' +
          readiness.reasons.map(function (reason) {
            return '<li>' + esc(reason) + '</li>';
          }).join('') + '</ul></div>'
        : '') +
      '<div class="small subtle">Full V7 gate: ' + esc(readiness.full_v7_gate || 'not_evaluated_here') +
      '. The controlled pilot is a workflow trial, not the complete V7 acceptance gate.</div>' +
      '</div>'
    );
  }

  function renderFloorsTable(coverage) {
    const rows = Object.entries(coverage.behaviors || {}).sort(function (a, b) {
      const ar = a[1].v7_controlled_required ? 0 : 1;
      const br = b[1].v7_controlled_required ? 0 : 1;
      return ar !== br ? ar - br : a[0].localeCompare(b[0]);
    });
    return (
      '<div class="card card-flush"><div class="card-head" style="padding:18px 20px 0">' +
      '<div><h3>All 15 V7 floors</h3>' +
      '<p>Accepted demonstrations are counted by behavior. Missing means still needed.</p></div>' +
      V7.badge(coverage.v7_controlled_floors_satisfied ? 'Controlled floors met' : 'Controlled floors missing',
        coverage.v7_controlled_floors_satisfied ? 'badge-success' : 'badge-warning') + '</div>' +
      '<div class="table-wrap" style="border:0;border-radius:0"><table><thead><tr>' +
      '<th>Behavior</th><th class="num">Accepted</th><th class="num">Pilot min</th>' +
      '<th class="num">V7 floor</th><th class="num">Missing</th><th>Progress</th><th>Status</th>' +
      '</tr></thead><tbody>' +
      rows.map(function (pair) {
        const name = pair[0];
        const row = pair[1];
        const floor = row.v7_floor === null || row.v7_floor === undefined ? null : Number(row.v7_floor);
        const missing = row.v7_missing === null || row.v7_missing === undefined ? null : Number(row.v7_missing);
        return (
          '<tr><td><span class="floor-name">' + esc(name) + '</span>' +
          (row.v7_controlled_required ? ' ' + V7.badge('required', 'badge-accent') : '') + '</td>' +
          '<td class="num">' + esc(row.accepted) + '</td>' +
          '<td class="num">' + esc(row.pilot_minimum) + '</td>' +
          '<td class="num">' + (floor === null ? '—' : esc(floor)) + '</td>' +
          '<td class="num">' + (missing === null ? '—' : esc(missing)) + '</td>' +
          '<td class="floor-bar">' + (floor ? V7.progressBar(row.accepted, floor,
            missing === 0 ? 'is-success' : 'is-warning') : '<span class="small subtle">No floor</span>') + '</td>' +
          '<td>' + (missing === 0
            ? V7.badge('Met', 'badge-success')
            : V7.badge('Missing ' + missing, 'badge-warning')) + '</td></tr>'
        );
      }).join('') +
      '</tbody></table></div></div>'
    );
  }

  function renderMissingBehaviors(coverage) {
    const v7Missing = coverage.missing_v7_floors || [];
    const pilotMissing = coverage.missing_pilot_behaviors || [];
    return (
      '<div class="card"><div class="card-head"><div><h3>Missing behaviors</h3>' +
      '<p>These are the remaining gaps before the pilot and controlled floors are complete.</p>' +
      '</div></div>' +
      (v7Missing.length || pilotMissing.length
        ? '<div class="field"><span class="field-label">V7 controlled floors still missing</span>' +
          '<div class="scenario-meta">' + (v7Missing.length
            ? v7Missing.map(function (item) { return V7.badge(item, 'badge-danger'); }).join(' ')
            : V7.badge('None', 'badge-success')) + '</div></div>' +
          '<div class="field"><span class="field-label">Pilot minimums still missing</span>' +
          '<div class="scenario-meta">' + (pilotMissing.length
            ? pilotMissing.map(function (item) { return V7.badge(item, 'badge-warning'); }).join(' ')
            : V7.badge('None', 'badge-success')) + '</div></div>'
        : '<div class="banner banner-success"><span class="banner-icon">✓</span>' +
          '<div class="banner-body"><strong>No missing behaviors</strong>' +
          '<p>The pilot minimums and controlled floors are satisfied.</p></div></div>') +
      '</div>'
    );
  }

  function renderPending(dashboard) {
    const pending = dashboard.pending || [];
    if (!pending.length) {
      return (
        '<div class="card empty-state"><div class="empty-icon">0</div>' +
        '<h3>No demonstrations are in the review workflow</h3>' +
        '<p>Submit a demonstration to start the independent review process.</p></div>'
      );
    }
    return (
      '<div class="card card-flush"><div class="card-head" style="padding:18px 20px 0">' +
      '<div><h3>Review workflow</h3>' +
      '<p>Acceptance is available only after two distinct independent approvals.</p></div>' +
      '</div><div class="table-wrap" style="border:0;border-radius:0"><table><thead><tr>' +
      '<th>Scenario</th><th>Demonstration</th><th>State</th><th class="num">Approvals</th>' +
      '<th class="num">Reviews</th><th>Submitted</th><th></th></tr></thead><tbody>' +
      pending.map(function (row) {
        const action = row.can_accept
          ? '<button class="btn btn-success btn-sm" type="button" data-action="run-accept" ' +
            'data-demo-id="' + esc(row.demo_id) + '">Run acceptance</button>'
          : row.state === 'rejected'
            ? V7.badge('Rejected', 'badge-danger')
            : '<button class="btn btn-sm" type="button" data-action="reject-demo" ' +
              'data-demo-id="' + esc(row.demo_id) + '">Reject</button>';
        const rejectForm = state.rejecting === row.demo_id
          ? '<tr><td colspan="7"><div class="card card-tight"><div class="field">' +
            '<label for="reject-reason">Reason for rejection</label>' +
            '<textarea id="reject-reason" class="textarea textarea-sm" data-field="reject-reason" ' +
            'placeholder="Why should this submission not be accepted?">' +
            esc(state.rejectReason) + '</textarea>' +
            '<div class="hint">The rejection is preserved with the submission. The author can ' +
            'submit a new revision.</div></div><div class="btn-row">' +
            '<button class="btn btn-danger btn-sm" type="button" data-action="confirm-reject" ' +
            'data-demo-id="' + esc(row.demo_id) + '">Confirm rejection</button>' +
            '<button class="btn btn-sm" type="button" data-action="cancel-reject">Cancel</button>' +
            '</div></div></td></tr>'
          : '';
        return (
          '<tr><td><strong>' + esc(row.scenario_title || '') + '</strong></td>' +
          '<td class="mono">' + esc(row.demo_id) + '</td>' +
          '<td>' + V7.badge(V7.statusLabel(row.state), V7.statusBadgeClass(row.state)) + '</td>' +
          '<td class="num">' + esc(row.approvals) + '</td>' +
          '<td class="num">' + esc(row.reviews) + '</td>' +
          '<td class="small">' + esc(V7.fmtDate(row.submitted_at)) + '</td>' +
          '<td class="text-right">' + action + '</td></tr>' + rejectForm
        );
      }).join('') +
      '</tbody></table></div></div>'
    );
  }

  function renderAccepted(dashboard) {
    const accepted = dashboard.accepted || [];
    if (!accepted.length) {
      return (
        '<div class="card empty-state"><div class="empty-icon">0</div>' +
        '<h3>No accepted demonstrations yet</h3>' +
        '<p>Accepted content is exported for the V7 builder only after two independent approvals.</p></div>'
      );
    }
    return (
      '<div class="card card-flush"><div class="card-head" style="padding:18px 20px 0">' +
      '<div><h3>Accepted demonstrations</h3>' +
      '<p>These are the only records eligible for export.</p></div>' +
      V7.badge(accepted.length + ' accepted', 'badge-success') + '</div>' +
      '<div class="table-wrap" style="border:0;border-radius:0"><table><thead><tr>' +
      '<th>Scenario</th><th>Demonstration</th><th class="num">Rev</th><th>Reviewers</th>' +
      '<th>Accepted</th><th>Content hash</th></tr></thead><tbody>' +
      accepted.map(function (row) {
        return (
          '<tr><td><strong>' + esc(row.scenario_title) + '</strong></td>' +
          '<td class="mono">' + esc(row.demo_id) + '</td>' +
          '<td class="num">' + esc(row.demo_revision) + '</td>' +
          '<td class="small">' + esc((row.reviewers || []).join(', ')) + '</td>' +
          '<td class="small">' + esc(V7.fmtDate(row.accepted_at)) + '</td>' +
          '<td class="mono tiny">' + esc(V7.shortHash(row.content_sha256)) + '</td></tr>'
        );
      }).join('') +
      '</tbody></table></div></div>'
    );
  }

  function renderIntegrity(dashboard) {
    const verify = dashboard.verify || {};
    const audit = dashboard.audit || {};
    const counts = verify.counts || {};
    const manifest = dashboard.manifest;
    return (
      '<div class="card"><div class="card-head"><div><h3>Store integrity</h3>' +
      '<p>These checks are read from the backend, not from the browser.</p></div>' +
      V7.badge(verify.ok ? 'Verify OK' : 'Verify errors',
        verify.ok ? 'badge-success' : 'badge-danger') + '</div>' +
      '<div class="readiness-grid">' +
      '<div class="readiness-item"><span class="mark ' + (verify.ok ? 'ok' : 'bad') + '">' +
      (verify.ok ? '✓' : '!') + '</span><div><strong>Store validation</strong>' +
      '<div class="small subtle">' + (verify.ok ? 'No errors.' : (verify.errors || []).join('; ')) +
      '</div></div></div>' +
      '<div class="readiness-item"><span class="mark ' + (audit.ok ? 'ok' : 'bad') + '">' +
      (audit.ok ? '✓' : '!') + '</span><div><strong>Audit chain</strong>' +
      '<div class="small subtle">' + (audit.ok ? 'Hash chain valid.' : (audit.errors || []).join('; ')) +
      ' Entries: ' + esc(audit.entries || 0) + '.</div></div></div>' +
      '</div>' +
      '<div class="grid grid-4 mt-2">' +
      '<div class="stat-box"><div class="stat-label">Scenarios</div><div class="stat-value">' +
      esc(counts.scenarios || 0) + '</div></div>' +
      '<div class="stat-box"><div class="stat-label">Submissions</div><div class="stat-value">' +
      esc(counts.submissions || 0) + '</div></div>' +
      '<div class="stat-box"><div class="stat-label">Reviews</div><div class="stat-value">' +
      esc(counts.reviews || 0) + '</div></div>' +
      '<div class="stat-box"><div class="stat-label">Rejections</div><div class="stat-value">' +
      esc(counts.rejections || 0) + '</div></div>' +
      '</div>' +
      (manifest
        ? '<div class="field mt-2"><span class="field-label">Last export</span>' +
          '<div>' + esc(manifest.accepted_demos || 0) + ' accepted demonstrations · ' +
          esc(V7.fmtDate(manifest.generated_at)) + '</div>' +
          '<div class="small subtle">Only accepted demonstrations are exported. Pending, rejected, ' +
          'and superseded content is excluded.</div></div>'
        : '<div class="banner banner-info mt-2"><span class="banner-icon">i</span>' +
          '<div class="banner-body"><strong>No export yet</strong>' +
          '<p>Accept a demonstration to run the export pipeline.</p></div></div>') +
      '</div>'
    );
  }

  function renderAdvanced(dashboard) {
    const store = dashboard.store || {};
    const manifest = dashboard.manifest ? JSON.stringify(dashboard.manifest, null, 2) : 'No export manifest yet.';
    const root = store.root || '';
    return (
      '<details><summary>Advanced details (paths, manifest, CLI)</summary>' +
      '<div class="details-body">' +
      '<div class="field"><span class="field-label">Store root</span>' +
      '<span class="mono tiny">' + esc(root) + '</span></div>' +
      '<div class="field"><span class="field-label">Export directory</span>' +
      '<span class="mono tiny">' + esc(store.export_dir || '') + '</span></div>' +
      '<div class="field"><span class="field-label">Export manifest</span>' +
      '<pre class="code-block">' + esc(manifest) + '</pre></div>' +
      '<div class="field"><span class="field-label">Equivalent CLI commands</span>' +
      '<pre class="code-block">' + esc(
        'python tools/controlled_v7.py --root "' + root + '" status\n' +
        'python tools/controlled_v7.py --root "' + root + '" coverage\n' +
        'python tools/controlled_v7.py --root "' + root + '" verify --strict\n' +
        'python tools/controlled_v7.py --root "' + root + '" export'
      ) + '</pre></div>' +
      '</div></details>'
    );
  }

  function renderAcceptResult(result) {
    if (!result) return '';
    const stages = result.stages || [];
    return (
      '<div class="card"><div class="card-head"><div><h3>Acceptance pipeline</h3>' +
      '<p>Accept, audit, status, coverage, export, strict verify, and the independent validator.</p>' +
      '</div>' + V7.badge(result.ok ? 'Passed' : 'Stopped', result.ok ? 'badge-success' : 'badge-danger') +
      '</div>' +
      '<div class="stack">' +
      stages.map(function (stage) {
        return (
          '<div class="readiness-item"><span class="mark ' + (stage.ok ? 'ok' : 'bad') + '">' +
          (stage.ok ? '✓' : '!') + '</span><div style="min-width:0"><strong>' +
          esc(stage.name) + '</strong>' +
          (stage.ok
            ? '<div class="small subtle">Passed.</div>'
            : '<div class="mt-1">' + V7.renderErrorList(stage.human, stage.errors) + '</div>') +
          '</div></div>'
        );
      }).join('') +
      '</div></div>'
    );
  }

  V7.renderStage5 = function renderStage5() {
    const dashboard = state.dashboard;
    if (!dashboard) {
      return (
        '<div class="loading-card"><div class="spinner" aria-hidden="true"></div>' +
        '<p>Loading progress…</p></div>'
      );
    }
    if (!dashboard.initialized) {
      return V7.renderStoreMissing();
    }
    const coverage = dashboard.coverage || {};
    const counts = (dashboard.status || {}).counts || {};
    const awaiting = (counts.submitted || 0) + (counts.pending_reviews || 0) +
      (counts.changes_requested || 0) + (counts.ready_to_accept || 0);
    const pilotTarget = coverage.pilot_target || 50;
    const acceptedCount = coverage.accepted_demos || 0;
    const scenarios = (state.bootstrap.scenarios || []).length;
    return (
      '<div class="page-head"><div><h2>Acceptance &amp; progress</h2>' +
      '<p>Infrastructure readiness and data readiness are shown separately. The studio never ' +
      'claims build readiness while the backend says the controlled data is incomplete.</p></div>' +
      '<button class="btn btn-sm" type="button" data-action="refresh-dashboard">Refresh</button></div>' +
      '<div class="stack">' +
      renderAcceptResult(state.acceptResult) +
      renderReadiness(dashboard.readiness || {}) +
      '<div class="kpi-grid">' +
      '<div class="kpi"><div class="kpi-label">Scenarios</div><div class="kpi-value">' +
      esc(scenarios) + '</div><div class="kpi-note">Stored specs</div></div>' +
      '<div class="kpi"><div class="kpi-label">Submissions</div><div class="kpi-value">' +
      esc((dashboard.verify || {}).counts ? dashboard.verify.counts.submissions : 0) +
      '</div><div class="kpi-note">All revisions</div></div>' +
      '<div class="kpi"><div class="kpi-label">Accepted</div><div class="kpi-value">' +
      esc(acceptedCount) + '</div><div class="kpi-note">Unique demonstrations</div></div>' +
      '<div class="kpi"><div class="kpi-label">Awaiting review</div><div class="kpi-value">' +
      esc(awaiting) + '</div><div class="kpi-note">In the workflow</div></div>' +
      '<div class="kpi"><div class="kpi-label">Rejected</div><div class="kpi-value">' +
      esc(counts.rejected || 0) + '</div><div class="kpi-note">Preserved rejections</div></div>' +
      '<div class="kpi"><div class="kpi-label">Pilot</div><div class="kpi-value">' +
      esc(acceptedCount + ' / ' + pilotTarget) + '</div><div class="kpi-note">' +
      esc(coverage.pilot_complete ? 'Complete' : 'In progress') + '</div></div>' +
      '</div>' +
      '<div class="card"><div class="card-head"><div><h3>Pilot progress</h3>' +
      '<p>The pilot is a workflow trial, not a V7 acceptance gate.</p></div>' +
      V7.badge(coverage.pilot_complete ? 'Pilot complete' : 'Pilot incomplete',
        coverage.pilot_complete ? 'badge-success' : 'badge-warning') + '</div>' +
      V7.renderProgress('Accepted demonstrations', acceptedCount, pilotTarget,
        coverage.pilot_remaining + ' remaining',
        coverage.pilot_complete ? 'is-success' : 'is-warning') +
      '</div>' +
      renderFloorsTable(coverage) +
      renderMissingBehaviors(coverage) +
      renderPending(dashboard) +
      renderAccepted(dashboard) +
      renderIntegrity(dashboard) +
      renderAdvanced(dashboard) +
      '</div>'
    );
  };
})();
