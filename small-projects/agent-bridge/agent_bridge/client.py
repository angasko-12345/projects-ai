"""Small urllib client for the agent-bridge loopback API."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .constants import DEFAULT_SERVER_PORT

DEFAULT_BASE_URL = f"http://127.0.0.1:{DEFAULT_SERVER_PORT}"

_UNSET: Any = object()


class BridgeError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = int(status)
        self.message = message

    def __str__(self) -> str:
        return f"[{self.status}] {self.message}" if self.status else self.message


class BridgeClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        token: str | None = None,
        token_file: str | Path | None = None,
        timeout: float = 10,
    ) -> None:
        self.base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.token = self._resolve_token(token, token_file)

    @staticmethod
    def _resolve_token(token: str | None, token_file: str | Path | None) -> str | None:
        explicit = str(token).strip() if token else ""
        if explicit:
            return explicit
        env_token = os.environ.get("AGENT_BRIDGE_TOKEN", "").strip()
        if env_token:
            return env_token
        if token_file is not None:
            path = Path(token_file)
            if path.is_file():
                try:
                    text = path.read_text(encoding="utf-8").strip()
                except UnicodeDecodeError as error:
                    raise BridgeError(
                        0,
                        f"token file {path} is not valid UTF-8; replace it with the bridge token text",
                    ) from error
                except OSError as error:
                    raise BridgeError(
                        0, f"could not read token file {path}: {error}"
                    ) from error
                return text or None
        return None

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        use_token: bool = True,
        request_timeout: float | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if use_token and self.token:
            headers["X-Agent-Bridge-Token"] = self.token
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        effective_timeout = self.timeout if request_timeout is None else request_timeout
        try:
            with urllib.request.urlopen(request, timeout=effective_timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            try:
                raw = error.read()
            finally:
                error.close()
            text = raw.decode("utf-8", errors="replace")
            message = text
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict) and parsed.get("error"):
                    message = str(parsed["error"])
            except ValueError:
                pass
            raise BridgeError(int(error.code), message or f"HTTP {error.code}") from error
        except urllib.error.URLError as error:
            raise BridgeError(
                0, f"could not reach agent-bridge at {self.base_url}: {error.reason}"
            ) from error
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise BridgeError(0, "agent-bridge returned a non-JSON response") from exc

    @staticmethod
    def _clean(payload: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in payload.items() if v is not None}

    def health(self) -> Any:
        return self._request("GET", "/api/health", use_token=False)

    def register_agent(
        self,
        name: str,
        kind: str = "agent",
        capabilities: Any = None,
        metadata: Any = None,
        participant_id: str | None = None,
        display_label: str | None = None,
        role: str | None = None,
        cwd: str | None = None,
        branch: str | None = None,
    ) -> Any:
        return self._request(
            "POST",
            "/api/agents",
            self._clean(
                {
                    "name": name,
                    "kind": kind,
                    "capabilities": capabilities,
                    "metadata": metadata,
                    "participant_id": participant_id,
                    "display_label": display_label,
                    "role": role,
                    "cwd": cwd,
                    "branch": branch,
                }
            ),
        )

    def register_tab(
        self,
        participant_id: str,
        label: str | None = None,
        site: str | None = None,
    ) -> Any:
        return self._request(
            "POST",
            "/api/tabs/register",
            self._clean(
                {
                    "participant_id": participant_id,
                    "label": label,
                    "site": site,
                }
            ),
        )

    def heartbeat(self, name: str) -> Any:
        quoted = urllib.parse.quote(str(name), safe="")
        return self._request("POST", f"/api/agents/{quoted}/heartbeat", {})

    def list_agents(self) -> Any:
        return self._request("GET", "/api/agents")

    def create_project(self, name: str, root_path: str | None = None) -> Any:
        return self._request(
            "POST", "/api/projects", self._clean({"name": name, "root_path": root_path})
        )

    def list_projects(self) -> Any:
        return self._request("GET", "/api/projects")

    def create_conversation(
        self,
        title: str,
        project_id: int | None = None,
        channel: str = "shared",
        created_by: str | None = None,
        pair_participants: Any = None,
        routing_mode: str | None = None,
        judge_participant: str | None = None,
        member_roles: Any = None,
    ) -> Any:
        return self._request(
            "POST",
            "/api/conversations",
            self._clean(
                {
                    "title": title,
                    "project_id": project_id,
                    "channel": channel,
                    "created_by": created_by,
                    "pair_participants": pair_participants,
                    "routing_mode": routing_mode,
                    "judge_participant": judge_participant,
                    "member_roles": member_roles,
                }
            ),
        )

    def list_conversations(self, status: str | None = None) -> Any:
        suffix = f"?status={urllib.parse.quote(status, safe='')}" if status else ""
        return self._request("GET", f"/api/conversations{suffix}")

    def get_conversation(self, conversation_id: int) -> Any:
        return self._request("GET", f"/api/conversations/{int(conversation_id)}")

    def set_conversation_auto(
        self,
        conversation_id: int,
        auto_relay: bool | None = None,
        max_turns: int | None = None,
        reset_turns: bool | None = None,
        kickoff_first: bool | None = None,
    ) -> Any:
        return self._request(
            "POST",
            f"/api/conversations/{int(conversation_id)}/auto",
            self._clean(
                {
                    "auto_relay": auto_relay,
                    "max_turns": max_turns,
                    "reset_turns": reset_turns,
                    "kickoff_first": kickoff_first,
                }
            ),
        )

    def set_conversation_routing(
        self,
        conversation_id: int,
        routing_mode: Any = _UNSET,
        judge_participant: Any = _UNSET,
    ) -> Any:
        payload: dict[str, Any] = {}
        if routing_mode is not _UNSET:
            payload["routing_mode"] = routing_mode
        if judge_participant is not _UNSET:
            payload["judge_participant"] = judge_participant
        return self._request(
            "POST",
            f"/api/conversations/{int(conversation_id)}/routing",
            payload,
        )

    def set_participant_role(
        self,
        conversation_id: int,
        participant_id: str,
        role: Any = None,
    ) -> Any:
        quoted = urllib.parse.quote(str(participant_id), safe="")
        return self._request(
            "POST",
            f"/api/conversations/{int(conversation_id)}/participants/"
            f"{quoted}/role",
            {"role": role},
        )

    def stop_conversation(self, conversation_id: int) -> Any:
        return self._request(
            "POST", f"/api/conversations/{int(conversation_id)}/stop", {}
        )

    def delete_conversation(self, conversation_id: int) -> Any:
        return self._request(
            "POST", f"/api/conversations/{int(conversation_id)}/delete", {}
        )

    def get_kickoff_prompt(self, conversation_id: int) -> Any:
        return self._request(
            "GET", f"/api/conversations/{int(conversation_id)}/kickoff"
        )

    def fork_conversation(
        self, conversation_id: int, upto_message_id: int
    ) -> Any:
        return self._request(
            "POST",
            f"/api/conversations/{int(conversation_id)}/fork",
            {"upto_message_id": int(upto_message_id)},
        )

    def get_conversation_metrics(self, conversation_id: int) -> Any:
        return self._request(
            "GET", f"/api/conversations/{int(conversation_id)}/metrics"
        )

    def participant_metrics(self, conversation_id: int) -> Any:
        return self.get_conversation_metrics(conversation_id)

    def list_messages(self, conversation_id: int, since_id: int = 0, limit: int = 100) -> Any:
        path = (
            f"/api/conversations/{int(conversation_id)}/messages"
            f"?since_id={int(since_id or 0)}&limit={int(limit or 100)}"
        )
        return self._request("GET", path)

    def send_message(
        self,
        conversation_id: int,
        sender: str,
        body: str,
        recipient: str | None = None,
        kind: str = "message",
        reply_to: int | None = None,
        to_participant: str | None = None,
    ) -> Any:
        return self._request(
            "POST",
            f"/api/conversations/{int(conversation_id)}/messages",
            self._clean(
                {
                    "sender": sender,
                    "body": body,
                    "recipient": recipient,
                    "kind": kind,
                    "reply_to": reply_to,
                    "to_participant": to_participant,
                }
            ),
        )

    def poll(self, agent: str, since_id: int = 0, limit: int = 100) -> Any:
        return self._request(
            "POST",
            "/api/messages/poll",
            {"agent": agent, "since_id": int(since_id or 0), "limit": int(limit or 100)},
        )

    def wait_for_messages(
        self, agent: str, since_id: int = 0, timeout_seconds: float = 25
    ) -> Any:
        capped = max(0.0, min(float(timeout_seconds), 30.0))
        return self._request(
            "POST",
            "/api/messages/wait",
            {
                "agent": agent,
                "since_id": int(since_id or 0),
                "timeout_seconds": capped,
            },
            request_timeout=max(self.timeout, capped + 5),
        )

    def create_task(
        self,
        title: str,
        body: str = "",
        assigned_to: str | None = None,
        required_capability: str | None = None,
        project_id: int | None = None,
        conversation_id: int | None = None,
        priority: int = 0,
        created_by: str | None = None,
    ) -> Any:
        return self._request(
            "POST",
            "/api/tasks",
            self._clean(
                {
                    "title": title,
                    "body": body,
                    "assigned_to": assigned_to,
                    "required_capability": required_capability,
                    "project_id": project_id,
                    "conversation_id": conversation_id,
                    "priority": priority,
                    "created_by": created_by,
                }
            ),
        )

    def list_tasks(self, status: str | None = None, assigned_to: str | None = None) -> Any:
        params = {}
        if status:
            params["status"] = status
        if assigned_to:
            params["assigned_to"] = assigned_to
        suffix = f"?{urllib.parse.urlencode(params)}" if params else ""
        return self._request("GET", f"/api/tasks{suffix}")

    def set_task_status(self, task_id: int, status: str, actor: str | None = None) -> Any:
        return self._request(
            "POST",
            f"/api/tasks/{int(task_id)}/status",
            self._clean({"status": status, "actor": actor}),
        )

    def add_context(
        self, project_id: int, key: str, body: str, author: str | None = None
    ) -> Any:
        return self._request(
            "POST",
            "/api/context",
            self._clean(
                {"project_id": project_id, "key": key, "body": body, "author": author}
            ),
        )

    def list_context(self, project_id: int) -> Any:
        return self._request("GET", f"/api/context?project_id={int(project_id)}")

    def create_approval(
        self,
        action: str,
        summary: str,
        payload: Any = None,
        requested_by: str | None = None,
    ) -> Any:
        return self._request(
            "POST",
            "/api/approvals",
            self._clean(
                {
                    "action": action,
                    "summary": summary,
                    "payload": payload,
                    "requested_by": requested_by,
                }
            ),
        )

    def list_approvals(self, status: str | None = None) -> Any:
        suffix = f"?status={urllib.parse.quote(status, safe='')}" if status else ""
        return self._request("GET", f"/api/approvals{suffix}")

    def decide_approval(
        self, approval_id: int, decision: str, decided_by: str | None = None
    ) -> Any:
        return self._request(
            "POST",
            f"/api/approvals/{int(approval_id)}/decide",
            self._clean({"decision": decision, "decided_by": decided_by}),
        )

    def propose_compat_batch(
        self,
        agents: Any,
        scope: str = "user",
        project: Any = None,
        requested_by: str | None = None,
    ) -> Any:
        return self._request(
            "POST",
            "/api/compat/batch",
            self._clean(
                {
                    "agents": [str(item) for item in (agents or [])],
                    "scope": scope,
                    "project": str(project) if project is not None else None,
                    "requested_by": requested_by,
                }
            ),
        )

    def decide_compat_batch(
        self, approval_id: int, decision: str, decided_by: str | None = None
    ) -> Any:
        return self._request(
            "POST",
            "/api/compat/batch/decide",
            self._clean(
                {
                    "approval_id": int(approval_id),
                    "decision": decision,
                    "decided_by": decided_by,
                }
            ),
        )

    def propose_launch(
        self,
        agent: str,
        project_dir: Any,
        conversation_id: int,
        requested_by: str | None = None,
    ) -> Any:
        return self._request(
            "POST",
            "/api/launch",
            self._clean(
                {
                    "agent": str(agent),
                    "project_dir": str(project_dir),
                    "conversation_id": int(conversation_id),
                    "requested_by": requested_by,
                }
            ),
        )

    def decide_launch(
        self, approval_id: int, decision: str, decided_by: str | None = None
    ) -> Any:
        return self._request(
            "POST",
            "/api/launch/decide",
            self._clean(
                {
                    "approval_id": int(approval_id),
                    "decision": decision,
                    "decided_by": decided_by,
                }
            ),
        )

    def stop_launch(self, session_id: str) -> Any:
        return self._request(
            "POST", "/api/launch/stop", {"session_id": str(session_id)}
        )

    def send_channel(
        self,
        provider: str,
        prompt: str,
        sender: str,
        conversation_id: int | None = None,
        model: str | None = None,
        approval_id: int | None = None,
    ) -> Any:
        return self._request(
            "POST",
            f"/api/channels/{urllib.parse.quote(str(provider), safe='')}/send",
            self._clean(
                {
                    "sender": sender,
                    "prompt": prompt,
                    "conversation_id": conversation_id,
                    "model": model,
                    "approval_id": approval_id,
                }
            ),
        )

    def dashboard(self) -> Any:
        return self._request("GET", "/api/dashboard")

    def get_remote_settings(self) -> Any:
        return self._request("GET", "/api/remote/settings")

    def set_remote_settings(
        self,
        enabled: bool | None = None,
        tunnel_host: Any = _UNSET,
        auto_approve: bool | None = None,
    ) -> Any:
        payload: dict[str, Any] = {}
        if enabled is not None:
            payload["enabled"] = enabled
        if tunnel_host is not _UNSET:
            payload["tunnel_host"] = tunnel_host
        if auto_approve is not None:
            payload["auto_approve"] = auto_approve
        return self._request("POST", "/api/remote/settings", payload)

    def start_tunnel(self) -> Any:
        return self._request("POST", "/api/remote/tunnel/start", {})

    def stop_tunnel(self) -> Any:
        return self._request("POST", "/api/remote/tunnel/stop", {})

    def tunnel_status(self) -> Any:
        return self._request("GET", "/api/remote/tunnel/status")

    def list_sites(self) -> Any:
        return self._request("GET", "/api/sites")

    def get_site_profile(self, host: str) -> Any:
        quoted = urllib.parse.quote(str(host), safe="")
        return self._request("GET", f"/api/sites/{quoted}/profile")

    def set_site_profile(self, host: str, selectors: Any) -> Any:
        quoted = urllib.parse.quote(str(host), safe="")
        return self._request(
            "POST", f"/api/sites/{quoted}/profile", {"selectors": selectors}
        )

    def delete_site_profile(self, host: str) -> Any:
        quoted = urllib.parse.quote(str(host), safe="")
        return self._request("DELETE", f"/api/sites/{quoted}/profile")

    def test_site(self, host: str) -> Any:
        return self._request("POST", "/api/sites/test", {"host": str(host)})

    def search_messages(self, q: str, limit: int = 20) -> Any:
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = 20
        params = urllib.parse.urlencode(
            {"q": str(q or ""), "limit": limit_value}
        )
        return self._request("GET", f"/api/search?{params}")

    def pin_message(self, message_id: int, pack_name: str) -> Any:
        return self._request(
            "POST",
            "/api/memory/pins",
            {"message_id": int(message_id), "pack_name": str(pack_name)},
        )

    def unpin_message(self, message_id: int) -> Any:
        return self._request(
            "DELETE", f"/api/memory/pins/{int(message_id)}"
        )

    def list_memory_packs(self) -> Any:
        return self._request("GET", "/api/memory/packs")

    def get_memory_pack(self, pack_name: str) -> Any:
        quoted = urllib.parse.quote(str(pack_name), safe="")
        return self._request("GET", f"/api/memory/packs/{quoted}")

    def delete_memory_pack(self, pack_name: str) -> Any:
        quoted = urllib.parse.quote(str(pack_name), safe="")
        return self._request("DELETE", f"/api/memory/packs/{quoted}")


__all__ = ["BridgeClient", "BridgeError", "DEFAULT_BASE_URL"]
