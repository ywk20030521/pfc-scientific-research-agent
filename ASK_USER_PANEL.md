# Native `ask_user` Panel Contract

The PFC gateway exposes one formal `ask_user` tool to every bundled Skill through
the shared `pfc-expert` MCP server. It reuses
`skills/pfc-interaction/scripts/modules/question_cards.py` for card semantics and
renders the questions through the host's native MCP elicitation panel.

No browser, loopback server, Node.js, Bun, npm shim, MCP sidecar or external
`ask-user-questions-mcp-master` checkout is involved.

## Host requirement

The connected MCP client must advertise `capabilities.elicitation`. The gateway
then sends an `elicitation/create` request and waits for the client's
`accept`, `decline` or `cancel` response. If the host policy auto-rejects MCP
elicitation, permit MCP elicitations in the host configuration and reconnect the
MCP server. Do not bypass the panel or synthesize an answer.

For Codex, the relevant setting is:

```toml
[approval_policy.granular]
mcp_elicitations = true
```

WorkBuddy 5.12.3+ also advertises MCP form elicitation and renders
`elicitation/create` in its native question UI. Its separate
`AskUserQuestion` tool is available to the host Agent only; the MCP server
cannot call that tool directly. `ask_user` therefore uses the standard
elicitation request, which the host renders with the same native visual
language. Older hosts without elicitation support fail closed.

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
- `panel.transport=mcp-elicitation`;
- `answers_by_card_id`;
- selected labels, custom text and restored original card values;
- `outcome=completed|rejected|cancelled`;
- an optional persisted result at
  `<state_dir>/ask_user_results/<interaction_id>.json`.

The returned answer is not automatically an execution permit. The orchestrator
must still record it through `workflow_decide`; formal execution still requires
a separate `OPERATION_PERMIT`.

For long-running human decisions, configure the host MCP tool timeout to cover
the required answer period. `timeout_seconds=0` waits until the host returns an
elicitation result.

## Failure behavior

- `ASK_USER_HOST_UNSUPPORTED`: the client did not declare elicitation support.
- `ASK_USER_HOST_ERROR`: the host returned a JSON-RPC error.
- `ASK_USER_TIMEOUT`: a finite timeout elapsed.
- `ASK_USER_HOST_RESPONSE_INVALID`: the response shape is not valid elicitation.
- `ASK_USER_ANSWER_INCOMPLETE`: an accepted response omitted a required answer.

A panel answer does not grant scientific approval or execution authority.
