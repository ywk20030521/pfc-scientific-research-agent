# Native `ask_user` Panel Contract

The PFC gateway exposes one formal `ask_user` tool to every bundled Skill through
the shared `pfc-expert` MCP server. It reuses
`skills/pfc-interaction/scripts/modules/question_cards.py` for card semantics and
uses a two-transport routing contract:

1. `mcp-elicitation`: render directly through the host's native MCP elicitation
   panel when the client advertises elicitation support.
2. `agent-handoff`: when elicitation is unavailable, return the exact
   card-linked questions to the host Agent. The Agent then uses the host's own
   structured-question tool. If that tool is also unavailable, the Agent must
   explicitly label the result as a chat fallback.

The MCP server cannot invoke a host Agent's private tool directly. The handoff
therefore deliberately returns `decision_recorded=false` and stores no answer.
Only a real user response followed by `workflow_decide` may create a decision.

No browser, loopback server, Node.js, Bun, npm shim, MCP sidecar or external
`ask-user-questions-mcp-master` checkout is involved.

## Host routing

When the connected MCP client advertises `capabilities.elicitation`, the gateway
sends an `elicitation/create` request and waits for the client's `accept`,
`decline` or `cancel` response.

`fallback=auto` tries MCP elicitation and returns a host handoff only when the
client does not advertise that capability. `fallback=agent` skips MCP
elicitation and creates the handoff directly. `fallback=fail` requires MCP
elicitation and is intended for host conformance tests. The handoff contains
the questions, option maps, interaction ID and a request hash; the host Agent
must present those exact questions with its own native question UI. A host
error or timeout is never silently converted into a chat handoff.

For Codex, the relevant setting is:

```toml
[approval_policy.granular]
mcp_elicitations = true
```

WorkBuddy 5.12.3+ advertises MCP form elicitation and renders
`elicitation/create` in its native question UI. Its separate
`AskUserQuestion` tool is available to the host Agent only; the MCP server
cannot call that tool directly. `ask_user` therefore uses the standard
elicitation request, which the host renders with the same native visual
language. Older hosts without elicitation support receive the Agent handoff.

The native visual panel remains host-owned. The plugin provides the common card
and routing layer; it does not patch each host binary:

| Host family | Preferred route | Fallback route |
|---|---|---|
| Codex | MCP elicitation after the host declares it | Agent native structured question; otherwise labelled chat |
| WorkBuddy 5.12.3+ | MCP form elicitation | Agent `AskUserQuestion`; otherwise labelled chat |
| Claude Code | MCP elicitation when advertised | Agent `AskUserQuestion`; otherwise labelled chat |
| ZCode / Cursor / Gemini CLI | MCP elicitation when advertised | Agent native structured question; otherwise labelled chat |
| Kimi / TRAE / DeepSeek Harness | MCP elicitation when advertised | Rule-directed Agent question; otherwise labelled chat |

A host Agent's private structured-question tool is not callable by an MCP
server. For those hosts the handoff carries `host_handoff.host_action`, a
ready-to-call `{tool, arguments}` payload shaped to that tool's limits. If a
card set exceeds the tool's limits (for example more than four options), the
tool routes to chat instead of silently truncating options.

The table is a routing contract, not a claim that every host has passed a live
panel test. Host-specific live status remains `NOT_VERIFIED` until recorded by
`scripts/host_panel_probe.py` under `verification/host_panels/`.

## Tool sources

`ask_user` accepts exactly one question source:

- `factory` + `factory_args`: invoke a function from `question_cards.py`.
- `cards`: serialize official `Question` objects with `Question.to_dict()`.
- `questions`: use a generic structured question set.

Example using an official P3 card factory:

```json
{
  "task_id": "p3-ask",
  "factory": "hl_launch_path",
  "factory_args": {},
  "state_dir": "D:/project/workflow",
  "timeout_seconds": 0
}
```

Factory aliases include:

- `discussion`
- `parameter`
- `execution`
- `parameter_approval`
- `review_feedback`
- `recovery_authorization`
- `plotting_approval`
- `hl_launch_path`
- `hl_engine_dimension`
- `gui_connection_confirmation`

## Panel behavior

- The schema is flat, as required by MCP elicitation.
- One call carries at most three related decision questions, matching the PFC
  Interaction card policy.
- Single-select uses a string field with `enum` and `enumNames`.
- Multi-select uses one boolean field per option.
- Every question also exposes an explicit “other/custom input” field.
- No option is preselected as a user decision.
- A submitted answer is real `USER_INPUT`; it is never synthesized.
- `decline`, `cancel` and timeout remain distinct outcomes.

The gateway reads client responses in its main JSON-RPC loop while `ask_user`
waits in a worker thread. Multiple Skills or agents can therefore open native
panels concurrently; each response is matched by its server request ID. The host
may still choose to serialize the visible panels.

## Result contract

The tool returns:

- `interaction_id`;
- `panel.transport=mcp-elicitation|agent-handoff|chat`;
- `panel.native_panel_opened=true|false`;
- `panel.host_tool` and `panel.capability_keys`;
- `answers_by_card_id`;
- selected labels, custom text and restored original card values;
- `outcome=completed|rejected|cancelled|host_handoff`;
- `host_handoff.host_action={tool, arguments}` when the host Agent has a
  native structured-question tool;
- `decision_pending=true` and `decision_recorded=false` when the caller
  supplied `project_id` and `topic`;
- an optional persisted result at
  `<state_dir>/ask_user_results/<interaction_id>.json` after elicitation, or
  `<state_dir>/ask_user_pending/<interaction_id>.json` for a handoff.

Pass `project_id` and `topic` (or a `decision` object) so `ask_user` proposes
the OPEN decision with the same `interaction_id`. This is what makes the
subsequent `workflow_decide action=answer` succeed; the panel itself never
records a confirmed decision.

The returned answer is not automatically an execution permit. The orchestrator
must still record it through `workflow_decide`; formal execution still requires
a separate `OPERATION_PERMIT`.

For long-running human decisions, configure the host MCP tool timeout to cover
the required answer period. `timeout_seconds=0` waits until the host returns an
elicitation result.

## Trust boundary

MCP has no protocol-level attestation that a `workflow_decide answer` payload
came from a human. A host Agent that can call `workflow_decide` can also submit
any `response` string. The elicitation path is stronger because the gateway
observes the host's `accept` result directly, but the handoff path necessarily
trusts the host Agent's report. Deployments that require stronger guarantees
must use a host that returns a server-observed elicitation result, or add an
out-of-band approval record outside this MCP server.

## Failure behavior

- `ASK_USER_HOST_UNSUPPORTED`: returned only when `fallback=fail`; otherwise
  the tool returns an Agent handoff.
- `ASK_USER_FALLBACK_INVALID`: unsupported fallback mode.
- `ASK_USER_HOST_ERROR`: the host returned a JSON-RPC error.
- `ASK_USER_TIMEOUT`: a finite timeout elapsed.
- `ASK_USER_HOST_RESPONSE_INVALID`: the response shape is not valid elicitation.
- `ASK_USER_ANSWER_INCOMPLETE`: an accepted response omitted a required answer.

A panel answer does not grant scientific approval or execution authority.
