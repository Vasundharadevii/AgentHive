"""ToolExecutor: the only path from an agent to a tool. Enforces policy, approval, audit, redaction.

Agents receive a ToolExecutor but never the AuditStore's `decide()` capability, so an agent cannot
grant its own (or another agent's) approval. Approvals are bound to the exact tool+arguments and
are single-use, so delegating the action to a different agent cannot reuse or alter them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.mcp_layer.manager import MCPManager, ToolError
from app.security.audit import AuditStore
from app.security.injection import scan
from app.security.policy import Decision, Risk, Verdict, classify


class PolicyDenied(Exception):
    pass


class ApprovalRequired(Exception):
    def __init__(self, approval_id: str, payload: dict) -> None:
        super().__init__(f"Approval required: {payload['summary']}")
        self.approval_id = approval_id
        self.payload = payload


class ActionUncertain(Exception):
    """An irreversible action was started earlier and its outcome is unknown; never auto-repeat."""


@dataclass
class ToolOutcome:
    tool: str
    ok: bool
    output: str
    injection_categories: list[str]
    replayed: bool = False


def _summarize(tool: str, args: dict, d: Decision) -> str:
    detail = ", ".join(f"{k}={str(v)[:80]!r}" for k, v in args.items())
    return f"{tool}({detail}) - {d.reason}"


class ToolExecutor:
    def __init__(self, manager: MCPManager, audit: AuditStore, allowed_servers: dict[str, set[str]] | None = None):
        self._m = manager
        self._audit = audit
        self._allowed = allowed_servers or {}   # agent -> permitted servers; missing agent = unrestricted

    def tools_for(self, agent: str):
        return self._m.list_tools(self._allowed.get(agent))

    def execute(self, workflow_id: str, agent: str, tool: str, args: dict[str, Any], *,
                step_key: str, approval_id: str | None = None) -> ToolOutcome:
        allowed = self._allowed.get(agent)
        info = self._m.get_tool(tool)  # raises ToolError if unknown
        if allowed is not None and info.server not in allowed:
            self._audit.log(workflow_id, agent, tool, "-", "deny", "blocked", args, "server not permitted for agent")
            raise PolicyDenied(f"Agent '{agent}' may not use '{info.server}' tools.")
        self._m.validate(tool, args)
        d = classify(tool, args)

        if d.verdict == Verdict.DENY:
            self._audit.log(workflow_id, agent, tool, d.risk.value, "deny", "blocked", args, d.reason)
            raise PolicyDenied(d.reason)

        irreversible = d.risk in (Risk.DESTRUCTIVE, Risk.EXTERNAL)
        idem = f"{workflow_id}:{step_key}"
        # Exactly-once guard comes BEFORE approval: a step that already ran is never re-asked or re-run.
        prior = self._audit.action_state(idem) if (irreversible or d.risk == Risk.WRITE) else None
        if prior == "done":
            self._audit.log(workflow_id, agent, tool, d.risk.value, d.verdict.value, "replay_skipped", args)
            return ToolOutcome(tool, True, self._audit.action_result(idem) or "", [], replayed=True)
        if prior == "started":
            self._audit.log(workflow_id, agent, tool, d.risk.value, d.verdict.value, "uncertain", args)
            raise ActionUncertain(f"'{tool}' was started before a restart and its result is unknown; "
                                  "not repeating automatically. Check manually.")
        if d.verdict == Verdict.APPROVE:
            if not self._audit.consume_approval(approval_id, workflow_id, tool, args):
                payload = {"type": "action_approval", "tool": tool, "args": args, "risk": d.risk.value,
                           "summary": _summarize(tool, args, d), "consequence": d.reason}
                aid = self._audit.request_approval(workflow_id, tool, args, d.risk.value, payload["summary"])
                payload["approval_id"] = aid
                self._audit.log(workflow_id, agent, tool, d.risk.value, "approve", "pending", args, d.reason)
                raise ApprovalRequired(aid, payload)

        if irreversible or d.risk == Risk.WRITE:
            state = self._audit.begin_action(idem, workflow_id, tool)
            if state == "done":
                self._audit.log(workflow_id, agent, tool, d.risk.value, d.verdict.value, "replay_skipped", args)
                return ToolOutcome(tool, True, self._audit.action_result(idem) or "", [], replayed=True)
            if state == "started":
                self._audit.log(workflow_id, agent, tool, d.risk.value, d.verdict.value, "uncertain", args)
                raise ActionUncertain(f"'{tool}' was started before a restart and its result is unknown; "
                                      "not repeating automatically. Check manually.")
            # state == 'failed' falls through: a recorded failure may be retried

        try:
            out = self._m.call(tool, args)
        except ToolError as exc:
            if irreversible or d.risk == Risk.WRITE:
                self._audit.finish_action(idem, False, str(exc))
            self._audit.log(workflow_id, agent, tool, d.risk.value, d.verdict.value, "error", args, str(exc))
            return ToolOutcome(tool, False, str(exc)[:500], [])
        if irreversible or d.risk == Risk.WRITE:
            self._audit.finish_action(idem, True, out)
        inj = scan(out)
        self._audit.log(workflow_id, agent, tool, d.risk.value, d.verdict.value, "ok", args,
                        f"injection:{inj.categories}" if inj.suspicious else "")
        return ToolOutcome(tool, True, out, inj.categories)
