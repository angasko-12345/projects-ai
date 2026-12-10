// Pure playbook draft builders for the Quick Pair hub.
// No DOM, network, or shared state access lives here, so the draft
// logic can be unit tested directly in Node. The sidebar consumes
// buildPlaybookDraft and applies the result to the hub controls.

export const PLAYBOOKS = [
  { id: "debate", name: "Adversarial Debate", routing_mode: "round_robin", kickoff_first: true },
  { id: "code-review", name: "Parallel Code Review", routing_mode: "judge", kickoff_first: false },
  { id: "spec-to-build", name: "Spec-to-Build", routing_mode: "mention", kickoff_first: false }
];

function agentId(agent) {
  if (!agent) return "";
  if (typeof agent === "string") return agent;
  return String(agent.participant_id || agent.id || "");
}

function agentLabel(agent) {
  if (!agent || typeof agent !== "object") return "Chat tab";
  if (agent.display_label) return String(agent.display_label);
  if (agent.name) return String(agent.name);
  return agent.kind === "browser" ? "Chat tab" : "Helper";
}

function agentSearchText(agent) {
  if (!agent || typeof agent !== "object") return String(agent || "").toLowerCase();
  return [agent.display_label, agent.name, agent.channel, agent.participant_id, agent.kind]
    .filter(Boolean).join(" ").toLowerCase();
}

function usableAgents(available) {
  const list = Array.isArray(available) ? available : [];
  return list.filter(function (agent) { return Boolean(agentId(agent)); });
}

function findCodingAgent(pool) {
  const coding = pool.filter(function (agent) { return agent && agent.kind === "coding"; });
  return coding.find(function (agent) { return agentSearchText(agent).includes("codex"); }) || coding[0] || null;
}

function normalizePlaybookName(name) {
  const key = String(name || "").trim().toLowerCase().replace(/_/g, "-").replace(/\s+/g, "-");
  if (key === "debate" || key === "adversarial-debate") return "debate";
  if (key === "code-review" || key === "parallel-code-review" || key === "parallelcodereview") return "code-review";
  if (key === "spec-to-build" || key === "spec_to_build" || key === "spectobuild") return "spec-to-build";
  return "";
}

function buildDebateDraft(pool) {
  const browsers = pool.filter(function (agent) { return agent && agent.kind === "browser"; });
  const chatgpt = browsers.find(function (agent) { return agentSearchText(agent).includes("chatgpt"); });
  const claude = browsers.find(function (agent) { return agentSearchText(agent).includes("claude"); });
  let picked = [];
  if (chatgpt && claude && agentId(chatgpt) !== agentId(claude)) picked = [chatgpt, claude];
  else picked = browsers.slice(0, 2);
  const selectedIds = picked.map(agentId).filter(Boolean);
  const memberRoles = {};
  if (selectedIds[0]) memberRoles[selectedIds[0]] = "critic";
  if (selectedIds[1]) memberRoles[selectedIds[1]] = "architect";
  const title = selectedIds.length >= 2
    ? "Debate: " + agentLabel(picked[0]) + " vs " + agentLabel(picked[1])
    : "";
  return {
    selectedIds: selectedIds,
    memberRoles: memberRoles,
    routingMode: "round_robin",
    judgeId: null,
    title: title,
    kickoffFirst: true
  };
}

function buildCodeReviewDraft(pool) {
  const browsers = pool.filter(function (agent) { return agent && agent.kind === "browser"; });
  const codex = findCodingAgent(pool);
  const picked = [];
  if (browsers[0]) picked.push(browsers[0]);
  if (codex) picked.push(codex);
  if (browsers[1]) picked.push(browsers[1]);
  const selectedIds = picked.map(agentId).filter(Boolean);
  const judgeId = codex ? agentId(codex) : null;
  const memberRoles = {};
  if (judgeId) memberRoles[judgeId] = "judge";
  return {
    selectedIds: selectedIds,
    memberRoles: memberRoles,
    routingMode: "judge",
    judgeId: judgeId,
    title: "Code review",
    kickoffFirst: false
  };
}

function buildSpecToBuildDraft(pool) {
  const browsers = pool.filter(function (agent) { return agent && agent.kind === "browser"; });
  const coding = findCodingAgent(pool);
  // The browser tab comes first so mention mode treats it as the hub.
  const picked = [];
  if (browsers[0]) picked.push(browsers[0]);
  if (coding) picked.push(coding);
  const selectedIds = picked.map(agentId).filter(Boolean);
  const memberRoles = {};
  if (browsers[0]) memberRoles[agentId(browsers[0])] = "architect";
  if (coding) memberRoles[agentId(coding)] = "coder";
  return {
    selectedIds: selectedIds,
    memberRoles: memberRoles,
    routingMode: "mention",
    judgeId: null,
    title: "Spec to Build",
    kickoffFirst: false
  };
}

export function buildPlaybookDraft(name, available) {
  const pool = usableAgents(available);
  const key = normalizePlaybookName(name);
  if (key === "debate") return buildDebateDraft(pool);
  if (key === "code-review") return buildCodeReviewDraft(pool);
  if (key === "spec-to-build") return buildSpecToBuildDraft(pool);
  return {
    selectedIds: [],
    memberRoles: {},
    routingMode: "round_robin",
    judgeId: null,
    title: "",
    kickoffFirst: false
  };
}
