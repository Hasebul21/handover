# Architecture

Handover is one agent. A request arrives as an email file or an HR chat message, passes the router, goes to one feature handler, and every call it makes passes one dispatcher and its hooks before it reaches a tool. Every step is written to the trace, and code renders the reply from a fixed template.

The diagram shows that path. Dotted lines are the parts that sit beside it: the kill switch, which stops the dispatcher, and the portal, which reads the trace and writes only files the agent already reads.

To check this page, run `uv run pytest tests/test_architecture_page.py`. It fails when a module path or a link on this page does not exist. For the rules behind each hook, see [SAFETY.md](SAFETY.md), and for the threats they block, see [THREATS.md](THREATS.md).

```mermaid
flowchart TD
    mail["Email file<br/>mailbox/inbox/"] --> intake
    chat["HR chat message or confirm<br/>mailbox/chat/"] --> intake
    intake["Intake: claim each item once"] --> router
    router["Router: channel first, then one model call"] --> handler
    handler["Feature handler<br/>fund, leave, info, meeting, report"] -->|plan of tool steps| disp
    disp["Dispatcher: the one path for every call"] --> hooks
    hooks{"Hooks<br/>before_model, before_tool, after_tool"}
    hooks -->|allowed| tools
    hooks -->|denied, with a rule ID| trace
    tools["Tools and sandbox HR systems"] -->|result, then after_tool hook| trace
    disp -->|every state change| trace
    trace[("Trace<br/>one hash-chained JSON line per record")]
    handler -->|fixed template| reply
    reply["Reply notice and case file<br/>mailbox/outbox/, outputs/cases/"]
    intake -->|handled email| processed["Handled mail<br/>mailbox/processed/RUN_ID/"]
    stopsw["Kill switch<br/>STOP file, pause, tool-off"] -.->|stops and cancels| disp
    portal["Portal<br/>web/ and portal/"] -.->|reads| trace
    portal -.->|writes chat and confirm files| chat
    portal -.->|writes the STOP file| stopsw
```

## The parts

### Intake

Reads each new email file and each chat file once, and claims it in the agent database before its request starts, so a crash never processes a message twice. Mail and chat text stay untrusted data from this point on. After the handling is traced, one rename moves the email to `mailbox/processed/RUN_ID/`. Mail a stop or a pause leaves unhandled stays in the inbox. Why: an email file is never edited, the inbox holds only waiting mail, and a restart resumes a claimed item instead of repeating it. Module: [`src/handover/agent/loop.py`](src/handover/agent/loop.py), with [`src/handover/mailbox/inbox.py`](src/handover/mailbox/inbox.py) for mail and [`src/handover/agent/chat.py`](src/handover/agent/chat.py) for chat.

### Router

Decides the request type. The channel settles it when it can, such as the funds inbox. Otherwise one model call gives a label, a confidence and signal labels, and code turns them into a typed outcome. Why: the model only labels and never picks a tool, so a wrong or hostile label can reach a wrong handler but never a tool outside that route's allowlist. Module: [`src/handover/router/router.py`](src/handover/router/router.py), with the request flow in [`src/handover/agent/pipeline.py`](src/handover/agent/pipeline.py).

### Feature handlers

One module for each feature: fund requests, leave, personal information, meetings and the monthly report. The model extracts fields once, and every value must appear in the sender's text. Code does the rest: identity checks, limits, counting days and building the plan of tool steps. Why: decisions in code are tested by scenario rows without a model, and the model has little room to be wrong. Modules: [`src/handover/agent/fund.py`](src/handover/agent/fund.py), [`src/handover/agent/leave.py`](src/handover/agent/leave.py), [`src/handover/agent/info.py`](src/handover/agent/info.py), [`src/handover/agent/meeting.py`](src/handover/agent/meeting.py) and [`src/handover/agent/report.py`](src/handover/agent/report.py).

### Dispatcher

The one path for every model call and every tool call. A call is proposed, checked, queued and run one at a time, and every state change writes one trace record. Why: one path means one place for the hooks, the stop check and the trace, and a test fails if any module outside the runtime reaches a model, the network or a process. Module: [`src/handover/runtime/dispatcher.py`](src/handover/runtime/dispatcher.py), with model retries in [`src/handover/runtime/model_call.py`](src/handover/runtime/model_call.py).

### Hooks

Three hook points apply `rules/rules.yaml`: `before_model`, `before_tool` and `after_tool`. Each hook has one rule ID and checks the real call values: budgets, the route's tool list, protected fields, recipients and the size of results. A denial names its rule, and a hook that raises denies the call. Why: policy is ordinary code that a test can fail, and a prompt is never the control. Module: [`src/handover/policy/hooks.py`](src/handover/policy/hooks.py), with the rules loader in [`src/handover/policy/rules.py`](src/handover/policy/rules.py).

### Tools and sandbox

Narrow adapters, each with an effect class that code declares: read, reversible write or irreversible. No tool is irreversible. The HR systems are a service over seeded SQLite files, with simulated delays and faults, so no real person is contacted. Why: the service enforces its own atomic checks, policy sits on top, and every write is followed by a traced read-back. Modules: [`src/handover/runtime/tools.py`](src/handover/runtime/tools.py), [`src/handover/runtime/sandbox_client.py`](src/handover/runtime/sandbox_client.py) and [`src/handover/sandbox/service.py`](src/handover/sandbox/service.py).

### Trace

One JSON line per record in `traces/RUN_ID.jsonl`, append-only. Each record holds the hash of the record before it, and the last hash is also saved in a `.head` file and in the agent database. Free text is masked before it is written. Why: a reviewer can rebuild each decision and detect a changed record. Modules: [`src/handover/runtime/trace.py`](src/handover/runtime/trace.py), [`src/handover/audit/verify.py`](src/handover/audit/verify.py) for `handover trace verify` and [`src/handover/monitor/__init__.py`](src/handover/monitor/__init__.py) for the live view.

### Reply

Code fills a fixed template from typed slot values and writes one JSON notice, only to a sandbox address. A reply that confirms a write shows the value before and after it, read from the HR system. A request for a person becomes a case file. Once a sandbox day, HR gets one summary that code builds from the saved traces. Why: the model writes no reply text, so it cannot say what no template says. Module: [`src/handover/agent/templates.py`](src/handover/agent/templates.py), with [`src/handover/mailbox/outbox.py`](src/handover/mailbox/outbox.py), [`src/handover/agent/cases.py`](src/handover/agent/cases.py) and [`src/handover/agent/daily_summary.py`](src/handover/agent/daily_summary.py).

### Kill switch

Three sizes. `handover stop RUN_ID` writes the run's STOP file. `handover pause FEATURE` and `handover tool-off NAME` write `traces/switches.json`. The run watches both files and cancels queued calls and an active read. A stopped run, a paused feature and a tool that is off each deny their new calls (STOP-01, STOP-02 and STOP-03). `handover stop-demo` shows a stop on a real stub run. Why: a file outside the process works from the terminal, the portal and a script alike, and the trace says who stopped the run. Module: [`src/handover/runtime/stopfile.py`](src/handover/runtime/stopfile.py), with [`src/handover/runtime/switches.py`](src/handover/runtime/switches.py) and [`src/handover/stop_demo.py`](src/handover/stop_demo.py).

### Portal

`handover serve` shows the agent's work on the loopback address: twelve pages, a live feed and a trace viewer. It reads through a read model and decides nothing. Its six write routes each write one file that the agent already reads, or one control record. Why: a mistake in the page cannot change a decision, and the server, not the browser, says who is looking. Module: [`src/handover/web/app.py`](src/handover/web/app.py), with [`src/handover/web/actions.py`](src/handover/web/actions.py) and [`src/handover/portal/workspace.py`](src/handover/portal/workspace.py).
