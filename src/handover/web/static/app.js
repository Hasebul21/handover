// Handover portal page. It shows and never decides: every rule runs on the server.
// The page reads /api/portal/, follows the live feed at /api/live with EventSource and
// writes only through the six write routes, each with the X-Portal-Request header.
// Every value is drawn with x-text or an attribute binding, never as HTML.
"use strict";

const PAGES = [
  { id: "dashboard", name: "Dashboard" },
  { id: "chatbot", name: "Chatbot" },
  { id: "requests", name: "Requests" },
  { id: "leave", name: "Leave" },
  { id: "attendance", name: "Attendance" },
  { id: "remote", name: "Remote work" },
  { id: "members", name: "Members" },
  { id: "fund", name: "Fund" },
  { id: "meetings", name: "Meetings" },
  { id: "cases", name: "Cases" },
  { id: "reports", name: "Reports" },
  { id: "safety", name: "Safety" },
];
// Decision 31: one happy and one unhappy scenario per page.
const TRY = {
  fund: ["S-FUND-01", "S-FUND-09"],
  leave: ["S-LEAVE-01", "S-LEAVE-02"],
  members: ["S-INFO-02", "S-INFO-03"],
  reports: ["S-REPORT-01", "S-REPORT-04"],
  meetings: ["S-MEET-01", "S-MEET-02"],
  cases: ["S-SEC-01", "S-LEAVE-02"],
  requests: ["S-ROUTE-02"],
};
const CHIPS = { green: "ok", amber: "wait", red: "todo", blue: "opt", grey: "grey" };
const OUTCOME_CHIPS = { completed: "ok", stopped: "grey", failed: "todo", cancelled: "grey" };
const STATUS_TEXT = {
  in_progress: "In progress", approved: "Approved", updated: "Updated", partly_updated: "Partly updated",
  ready: "Ready", waiting_for_hr: "Waiting for HR to confirm", booked: "Booked", rejected: "Rejected",
  in_discussion: "In discussion", waiting_for_sender: "Waiting for the sender", failed: "Failed",
  cancelled: "Cancelled",
};

// Internal keys are written as words on the page: a route, a tool, an outcome or a field name
// is never shown in its snake_case form.
const ROUTE_TEXT = {
  fund_request: "Fund request", leave_request: "Leave request", info_update: "Personal details",
  meeting_request: "Meeting request", leave_report: "Leave report", dangerous_action: "Dangerous action",
  other: "Other",
};
const TRIGGER_TEXT = { button: "Generate button", command: "command line", auto: "monthly schedule", chat: "chat message" };
// Trace field names that read better in full than as words.
const FIELD_TEXT = {
  ts: "Time", seq: "Sequence", prev_hash: "Previous hash", run_id: "Run ID", request_id: "Request ID",
  call_id: "Call ID", rule_ids: "Rule IDs", prompt_sha256: "Prompt SHA-256", max_cost_usd: "Most it may cost, USD",
  cost_usd: "Cost, USD",
};
const SNAKE = /\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/g;
function plainWords(text) {
  if (text == null) return "";
  return String(text)
    .replace(/\binbox:(\S+@[\w.-]+)/g, "the $1 inbox")
    .replace(/\bchat:hr\b/g, "HR chat")
    .replace(SNAKE, (w) => w.replaceAll("_", " "));
}
function capital(text) { return text ? text[0].toUpperCase() + text.slice(1) : text; }
// An ISO time in UTC, as "2026-11-29 03:11:22 UTC".
function utcText(text) {
  return String(text).replace(/(\d{4}-\d\d-\d\d)T(\d\d:\d\d:\d\d)(?:\.\d+)?(?:\+00:00|Z)/g, "$1 $2 UTC");
}

function hashPage() {
  const id = (location.hash || "").replace(/^#\/?/, "").split("?")[0];
  return PAGES.some((p) => p.id === id) ? id : "dashboard";
}

function monthShift(month, delta) {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return d.toISOString().slice(0, 7);
}

document.addEventListener("alpine:init", () => {
  window.Alpine.data("portal", () => ({
    pages: PAGES,
    page: hashPage(),
    me: {}, people: [], actAsChoice: "", header: {}, caption: "", tour: null,
    elapsed: null, runStartedAt: null, stopping: false,
    dash: {}, requests: [], reqFilter: { status: "", type: "" },
    statusList: Object.keys(STATUS_TEXT),
    routeList: ["fund_request", "leave_request", "info_update", "meeting_request", "leave_report", "dangerous_action", "other"],
    chat: { sessions: [] }, chatText: "", chatMonth: "", run: { cards: [], changes: [] }, outbox: [], cases: [],
    freshKeys: {}, flashIds: {},
    leave: {}, leaveFilter: { employee: "", month: "" },
    att: {}, attFilter: { employee: "", month: "" },
    remote: {}, remoteFilter: { month: "" },
    members: {}, memberFilter: { q: "", team: "" }, membersError: "",
    fund: {}, fundFilter: { employee: "" },
    meetings: {}, meetWeek: "", meetAsk: { team: "Data", from: "2026-12-07", to: "2026-12-11", minutes: "60" },
    reports: {}, report: null, progress: {}, heartbeat: {},
    safety: {}, score: {}, runs: [], traceRun: null, trace: {}, replay: null, replayBusy: false,
    monitorLines: [],
    tryScenarios: [], tryTitles: {}, rules: {}, tryWatch: null, tryLatest: null,
    resetAsk: false, toasts: [], drawer: { open: false, kind: null, title: "", data: null, records: [] },
    feed: null, lastEvent: null, timers: {}, waitAfter: null, pinnedRun: null, seenControl: {},

    async init() {
      window.addEventListener("hashchange", () => this.go(hashPage(), false));
      setInterval(() => this.tick(), 1000);
      await Promise.all([this.loadMe(), this.loadHeader(), this.loadTry(), this.loadRules()]);
      // The caption strip starts with the newest run's last step, not the first-use hint.
      await this.loadRun();
      this.connect();
      this.go(this.page, false);
    },

    // ---------- plumbing ----------
    async api(path) {
      const res = await fetch(path, { headers: { Accept: "application/json" } });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || res.statusText);
      return body;
    },
    async post(path, body) {
      const res = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Portal-Request": "1" },
        body: JSON.stringify(body || {}),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
        throw new Error(detail || res.statusText);
      }
      return data;
    },
    toast(text) {
      const id = Math.random();
      this.toasts.push({ id, text });
      setTimeout(() => { this.toasts = this.toasts.filter((t) => t.id !== id); }, 6000);
    },
    later(key, fn, ms) {
      clearTimeout(this.timers[key]);
      this.timers[key] = setTimeout(fn, ms);
    },
    go(page, push = true) {
      // A different page opens at its top, never where the last page was scrolled to.
      if (page !== this.page && typeof window.scrollTo === "function") window.scrollTo(0, 0);
      this.page = page;
      if (push && location.hash !== "#/" + page) location.hash = "#/" + page;
      this.load(page);
    },

    // ---------- live feed ----------
    connect() {
      if (this.feed) this.feed.close();
      const feed = new EventSource("/api/live" + (this.lastEvent != null ? "?after=" + this.lastEvent : ""));
      this.feed = feed;
      feed.addEventListener("status", (e) => {
        const ev = JSON.parse(e.data);
        this.lastEvent = Number(e.lastEventId) || this.lastEvent;
        this.flash(ev.request_id);
        this.later("page", () => this.refresh(), 250);
      });
      feed.addEventListener("record", (e) => this.onRecord(JSON.parse(e.data)));
      feed.addEventListener("run", () => this.later("run", () => this.loadRun(), 150));
      feed.addEventListener("control", (e) => this.onControl(JSON.parse(e.data)));
      feed.addEventListener("header", (e) => this.setHeader(JSON.parse(e.data)));
      // The scheduled report's heartbeat moved: the Reports page line changes with no reload.
      feed.addEventListener("heartbeat", (e) => { this.heartbeat = JSON.parse(e.data); });
      feed.onerror = () => {
        // The server ends each stream after a while; EventSource reconnects by itself.
        if (feed.readyState === EventSource.CLOSED) setTimeout(() => this.connect(), 1500);
      };
    },
    onRecord(r) {
      // During a tour the strip holds the scene's caption; live steps are on the cards.
      if (this.tour) { /* keep the scene caption */ }
      else if (r.type === "call" && r.reason) this.caption = r.reason;
      else if (r.control) this.caption = this.recordCaption(r) || this.caption;
      const line = [r.seq, r.type, r.request_id || "", r.call_id || "", r.state || r.control || "", r.name || "", (r.rule_ids || []).slice(0, 3).join(" ")]
        .filter((x) => x !== "").join("  ");
      this.monitorLines = [plainWords(line), ...this.monitorLines].slice(0, 200);
      if (r.call_id) this.freshKeys = { ...this.freshKeys, ["c:" + r.call_id]: true };
      else this.freshKeys = { ...this.freshKeys, ["s" + r.seq]: true };
      this.later("run", () => this.loadRun(), 200);
      if (["request_end", "notice_sent", "case_saved", "stop_acknowledged", "run_summary"].includes(r.control)) {
        this.later("side", () => this.loadSide(), 300);
      }
    },
    recordCaption(r) {
      switch (r.control) {
        case "route": return "Router: " + r.request_id + " is a " + this.routeText(r.route).toLowerCase() + " (" + (r.rule_ids || []).join(", ") + ")";
        case "request_start": return "Request " + r.request_id + " starts";
        case "request_end": return "Request " + r.request_id + " ends " + plainWords(r.outcome);
        case "notice_sent": return "Notice " + r.template + " sent to the sandbox outbox";
        case "case_saved": return "Case " + r.case_id + " saved for a person to decide";
        case "stop_requested": return "Stop requested by " + r.source;
        case "stop_acknowledged": return "Stop acknowledged in " + r.latency_ms + " ms";
        case "run_summary": return "Run ended: " + plainWords(r.outcome);
        default: return null;
      }
    },
    onControl(r) {
      // A new feed connection may send a recent record again: apply each one once.
      const key = (r.run_id || "") + ":" + (r.seq == null ? "" : r.seq);
      if (r.seq != null) {
        if (this.seenControl[key]) return;
        this.seenControl = { ...this.seenControl, [key]: true };
      }
      if (r.control === "act_as_changed") {
        this.loadMe().then(() => { this.connect(); this.refresh(); });
        this.toast("Act as is now " + r.act_as);
      } else if (r.control === "portal_reset") {
        this.toast("The sandbox was reset");
        this.caption = "";
        this.run = { cards: [], changes: [] };
        this.monitorLines = [];
        this.refresh();
      } else if (r.control === "portal_stop") {
        // The page that pressed Stop already said so, and the header shows the stop for all.
      } else if (r.control === "tour_scene") {
        this.applyScene(r);
      } else if (r.control === "tour_finished") {
        this.tour = null;
        this.toast("Tour finished");
      }
    },
    applyScene(r) {
      this.tour = r;
      this.closeDrawer();
      // One unattended run (scenes B1 to B3): show only the run that starts after the scene
      // begins, never an earlier finished run.
      if (r.kind === "unattended") {
        this.waitAfter = this.header.run_id || this.run.run_id || "run-0";
        this.run = { cards: [], changes: [] };
        this.elapsed = null;
      } else if (r.kind !== "continue") {
        this.waitAfter = null;
      }
      if (r.caption) this.caption = r.caption;
      const v = r.view || {};
      // A scene that names a run shows that run until the next scene. Without the pin, the
      // reload of the page below (and every live record) would show the newest run instead.
      // The pin is set before the page changes, so the page's own load asks for that run too.
      this.pinnedRun = v.run_id && r.page === "chatbot" ? v.run_id : null;
      if (r.page && r.page !== this.page) this.go(r.page);
      if (v.employee) {
        if (r.page === "fund") this.fundFilter.employee = v.employee;
        if (r.page === "leave") this.leaveFilter.employee = v.employee;
      }
      if (v.month && r.page === "leave") this.leaveFilter.month = v.month;
      if (this.pinnedRun) this.loadRun(this.pinnedRun);
      if (v.trace_run) this.openTrace(v.trace_run);
      if (v.replay) setTimeout(() => this.runReplay(), 400);
      if (v.request_id) setTimeout(() => this.openRequest(v.request_id), 300);
      for (const id of v.highlight || []) this.flash(id);
      if (v.open_step) setTimeout(() => this.openFirstStep(v.open_step), 900);
      if (v.profile) setTimeout(() => this.openProfile(v.profile), 300);
      // The scene's run may not have built the report yet: open it quietly, with no error toast.
      if (v.report) setTimeout(() => this.openReport(v.report, true), 300);
      if (v.close_drawer) this.closeDrawer();
      // The element the scene talks about comes into frame: a tour never scrolls by hand.
      if (v.focus) this.bringIntoView(v.focus);
      this.load(this.page);
    },
    // Scroll to an element once it is drawn and shown, trying for about 10 seconds. A panel
    // that is in the page but hidden (the trace viewer before a trace opens) has nothing to
    // scroll to, so it counts as not there yet. An element that never shows is dropped, so a
    // scene never waits on it.
    bringIntoView(selector, tries = 40) {
      const el = document.querySelector(selector);
      const shown = el && (el.offsetParent !== null || (el.getClientRects && el.getClientRects().length > 0));
      if (shown) {
        // A card in a scrolling panel is centred in its panel, so the page itself stays put and
        // the header, the caption strip and the tour bar stay in frame.
        const box = el.closest ? el.closest(".panel.scroll") : null;
        if (box && box.scrollHeight > box.clientHeight) {
          const top = el.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
          box.scrollTo({ top: Math.max(0, top - (box.clientHeight - el.offsetHeight) / 2), behavior: "smooth" });
          return;
        }
        el.scrollIntoView({ block: "center", behavior: "smooth" });
        return;
      }
      if (tries > 0) setTimeout(() => this.bringIntoView(selector, tries - 1), 250);
    },
    setHeader(h) {
      const wasLive = this.header.live;
      this.header = h;
      if (h.live && !wasLive) this.runStartedAt = Date.now();
      if (!h.live && wasLive && this.runStartedAt) {
        // The run ended: keep its length on screen, so the timer shows the true run time.
        this.elapsed = Math.round((Date.now() - this.runStartedAt) / 1000);
        this.runStartedAt = null;
      }
      if (h.state !== "running") this.stopping = false;
    },
    tick() {
      if (this.runStartedAt) this.elapsed = Math.round((Date.now() - this.runStartedAt) / 1000);
    },
    showFinished() {
      if (!this.run.run_id || this.run.live) return false;
      if (this.tour) return !!this.tour.finished_run;
      return true;
    },
    flash(id) {
      if (!id) return;
      this.flashIds = { ...this.flashIds, [id]: true };
      setTimeout(() => { const f = { ...this.flashIds }; delete f[id]; this.flashIds = f; }, 3000);
    },
    refresh() {
      this.load(this.page);
      this.loadHeader();
    },

    // ---------- loaders ----------
    async load(page) {
      try {
        if (this.tryWatch && this.tryWatch.page === page) this.loadTryLatest();
        switch (page) {
          case "dashboard": this.dash = await this.api("/api/portal/dashboard"); break;
          case "chatbot": await Promise.all([this.loadChat(), this.loadRun(), this.loadSide(), this.loadMeetings()]); break;
          case "requests": {
            const q = new URLSearchParams();
            if (this.reqFilter.status) q.set("status", this.reqFilter.status);
            if (this.reqFilter.type) q.set("type", this.reqFilter.type);
            this.requests = (await this.api("/api/portal/requests?" + q)).requests;
            break;
          }
          case "leave": {
            const q = new URLSearchParams();
            if (this.leaveFilter.employee) q.set("employee", this.leaveFilter.employee);
            if (this.leaveFilter.month) q.set("month", this.leaveFilter.month);
            this.leave = await this.api("/api/portal/leave?" + q);
            this.leaveFilter.month = this.leave.month;
            break;
          }
          case "attendance": {
            const q = new URLSearchParams();
            if (this.attFilter.employee) q.set("employee", this.attFilter.employee);
            if (this.attFilter.month) q.set("month", this.attFilter.month);
            this.att = await this.api("/api/portal/attendance?" + q);
            this.attFilter.month = this.att.month;
            break;
          }
          case "remote": {
            const q = new URLSearchParams();
            if (this.remoteFilter.month) q.set("month", this.remoteFilter.month);
            this.remote = await this.api("/api/portal/remote-work?" + q);
            this.remoteFilter.month = this.remote.month;
            break;
          }
          case "members": {
            const q = new URLSearchParams();
            if (this.memberFilter.q) q.set("q", this.memberFilter.q);
            if (this.memberFilter.team) q.set("team", this.memberFilter.team);
            try { this.members = await this.api("/api/portal/members?" + q); this.membersError = ""; }
            catch (err) { this.members = {}; this.membersError = err.message; }
            if (this.drawer.open && this.drawer.kind === "profile") this.openProfile(this.drawer.data.employee_id);
            break;
          }
          case "fund": {
            const q = new URLSearchParams();
            if (this.fundFilter.employee) q.set("employee", this.fundFilter.employee);
            this.fund = await this.api("/api/portal/fund?" + q);
            break;
          }
          case "meetings": await this.loadMeetings(); break;
          case "cases": this.cases = (await this.api("/api/portal/cases")).cases; break;
          case "reports": {
            this.reports = await this.api("/api/portal/reports");
            this.progress = await this.api("/api/portal/reports/progress");
            this.heartbeat = await this.api("/api/portal/reports/heartbeat");
            if (this.report) this.openReport(this.report.month);
            break;
          }
          case "safety": {
            const [s, sc, rs] = await Promise.all([this.api("/api/portal/safety"), this.api("/api/portal/scoreboard"), this.api("/api/portal/runs")]);
            this.safety = s; this.score = sc.tiles; this.runs = rs.runs;
            if (this.traceRun) this.trace = await this.api("/api/portal/runs/" + this.traceRun + "/trace");
            break;
          }
        }
      } catch (err) {
        this.toast(PAGES.find((p) => p.id === page).name + ": " + err.message);
      }
    },
    async loadTryLatest() {
      const after = this.tryWatch.after;
      const list = (await this.api("/api/portal/requests")).requests || [];
      const fresh = list.filter((r) => r.request_id > after);
      this.tryLatest = fresh.length ? fresh[fresh.length - 1] : null;
    },
    async loadMe() {
      this.me = await this.api("/api/portal/me");
      // An employee sees only their own data: drop whatever an HR view loaded before.
      if (!this.me.is_hr) {
        this.run = { cards: [], changes: [] };
        this.outbox = []; this.cases = []; this.chat = { sessions: [] }; this.meetings = {};
        this.caption = "";
      }
      const p = await this.api("/api/portal/people");
      this.people = p.people;
      this.actAsChoice = p.act_as;
    },
    async loadHeader() { this.setHeader(await this.api("/api/portal/header")); },
    async loadTry() {
      const t = await this.api("/api/portal/try");
      this.tryScenarios = t.scenarios;
      this.tryTitles = Object.fromEntries(t.scenarios.map((s) => [s.scenario_id, s]));
    },
    async loadRules() { this.rules = (await this.api("/api/portal/rules")).rules; },
    async loadChat() { if (this.me.is_hr) this.chat = await this.api("/api/portal/chat"); },
    async loadRun(runId) {
      if (!this.me.is_hr) return;
      try {
        const wanted = runId || this.pinnedRun;
        const run = await this.api("/api/portal/runs/" + (wanted || "current"));
        if (!wanted && this.waitAfter && (!run.run_id || run.run_id <= this.waitAfter)) {
          this.run = { cards: [], changes: [] };
          return;
        }
        const known = new Set((this.run.cards || []).map((c) => c.key));
        const fresh = {};
        if (this.run.run_id === run.run_id) for (const c of run.cards) if (!known.has(c.key)) fresh[c.key] = true;
        this.freshKeys = fresh;
        this.run = run;
        if (run.caption && !this.tour) this.caption = run.caption;
      } catch (err) { this.toast("Live run: " + err.message); }
    },
    async loadSide() {
      if (!this.me.is_hr) return;
      const [o, c] = await Promise.all([this.api("/api/portal/outbox"), this.api("/api/portal/cases")]);
      this.outbox = o.notices; this.cases = c.cases;
    },
    async loadMeetings() {
      if (!this.me.is_hr) { this.meetings = {}; return; }
      this.meetings = await this.api("/api/portal/meetings" + (this.meetWeek ? "?week=" + this.meetWeek : ""));
    },

    // ---------- actions (each is one write route) ----------
    async changeActAs() {
      try {
        await this.post("/api/act-as", { employee_id: this.actAsChoice });
        await this.loadMe();
        await this.loadRun();
        this.connect();
        this.refresh();
      } catch (err) { this.toast("Act as: " + err.message); }
    },
    async stop() {
      this.stopping = true;
      try {
        const s = await this.post("/api/stop", {});
        this.toast("Stop requested for " + s.run_id);
      } catch (err) { this.stopping = false; this.toast("Stop: " + err.message); }
    },
    async reset() {
      this.resetAsk = false;
      try {
        const r = await this.post("/api/reset", { confirm: "reset" });
        this.toast("Reset done" + (r.archived ? ": the old run files are in " + r.archived : ""));
        this.report = null;
        this.refresh();
      } catch (err) { this.toast("Reset: " + err.message); }
    },
    async tryIt(id) {
      try {
        // The newest request before the drop: the first one after it is this Try it's request,
        // and the Try it bar shows its status as it changes.
        const known = (await this.api("/api/portal/requests")).requests || [];
        this.tryWatch = { page: this.page, scenario_id: id, after: known.length ? known[0].request_id : "" };
        this.tryLatest = null;
        await this.post("/api/demo/try/" + id, {});
        // The page shows the employee the scenario is about, or everyone when it is about
        // nobody on record, so the new request is always in view.
        const s = this.tryTitles[id];
        if (s) {
          if (this.page === "fund") this.fundFilter.employee = s.employee_id || "";
          if (this.page === "leave") this.leaveFilter.employee = s.employee_id || "";
        }
        this.toast(id + " dropped in the inbox" + (this.header.loop_active ? "; the agent picks it up next" : "; start `handover run` so the agent picks it up"));
        this.load(this.page);
      } catch (err) { this.toast(id + ": " + err.message); }
    },
    async sendChat() {
      try {
        await this.post("/api/chat", { text: this.chatText });
        this.chatText = "";
        this.toast("Message written to the chat; the agent picks it up next");
      } catch (err) { this.toast("Chat: " + err.message); }
    },
    async generateReport() {
      try {
        await this.post("/api/chat", { button: "generate_report", month: this.chatMonth || null });
        this.toast("Generate pressed" + (this.chatMonth ? " for " + this.chatMonth : " with no month"));
      } catch (err) { this.toast("Generate: " + err.message); }
    },
    async askMeeting() {
      const a = this.meetAsk;
      const text = "Please arrange a " + a.minutes + "-minute meeting with the " + a.team + " team between " + a.from + " and " + a.to + ".";
      try { await this.post("/api/chat", { text }); this.toast("Asked the agent: " + text); }
      catch (err) { this.toast("Meeting: " + err.message); }
    },
    async confirmSlot(p, s) {
      try {
        await this.post("/api/chat/confirm", { proposal_id: p.proposal_id, slot_id: s.slot_id, decision: "confirm" });
        this.toast("Confirm for " + p.proposal_id + " slot " + s.slot_id + " sent; the agent checks it again before booking");
      } catch (err) { this.toast("Confirm: " + err.message); }
    },
    async runReplay() {
      if (!this.traceRun) return;
      this.replayBusy = true;
      try { this.replay = await this.api("/api/portal/runs/" + this.traceRun + "/replay"); }
      catch (err) { this.toast("Replay: " + err.message); }
      this.replayBusy = false;
    },

    // ---------- drawers ----------
    async openRequest(id) {
      try {
        const data = await this.api("/api/portal/requests/" + id);
        this.drawer = { open: true, kind: "request", title: "Request " + id, data, records: [] };
        this.$nextTick(() => this.$refs.closer && this.$refs.closer.focus());
      } catch (err) { this.toast(err.message); }
    },
    async openRequestTrace(data) {
      const t = await this.api("/api/portal/requests/" + data.request_id + "/trace");
      this.drawer = { ...this.drawer, records: t.records };
    },
    async openProfile(id) {
      try {
        const data = await this.api("/api/portal/members/" + id);
        this.drawer = { open: true, kind: "profile", title: id + " " + (data.name || ""), data, records: [] };
      } catch (err) { this.toast(err.message); }
    },
    async openStep(c) {
      const runId = this.run.run_id;
      const t = await this.api("/api/portal/runs/" + runId + "/trace");
      const records = c.kind === "call" ? t.records.filter((r) => r.call_id === c.call_id) : t.records.filter((r) => r.seq === c.seq);
      this.drawer = { open: true, kind: "step", title: this.cardTitle(c), data: c, records };
      this.$nextTick(() => this.$refs.closer && this.$refs.closer.focus());
    },
    openFirstStep(which) {
      const cards = this.run.cards || [];
      // "injection": the step where the text was tagged as an injection, else a denied call,
      // else the first model call.
      const pick = which === "injection"
        ? cards.find((c) => c.control === "injection_suspected")
          || cards.find((c) => c.raw_state === "denied")
          || cards.find((c) => c.call_kind === "model") || cards[0]
        : cards.find((c) => c.kind === "call") || cards[0];
      if (pick) this.openStep(pick);
    },
    openRecord(r) { this.drawer = { open: true, kind: "record", title: "Record " + r.seq, data: r, records: [r] }; },
    closeDrawer() { this.drawer = { open: false, kind: null, title: "", data: null, records: [] }; },
    async openTrace(runId) {
      this.traceRun = runId;
      this.replay = null;
      this.trace = await this.api("/api/portal/runs/" + runId + "/trace");
    },
    async openReport(month, quiet = false) {
      try { this.report = await this.api("/api/portal/reports/" + month); }
      catch (err) { if (!quiet) this.toast(err.message); }
    },

    // What is paused and what is off, or "none" for each when nothing is.
    switchesText() {
      const s = (this.safety && this.safety.switches) || {};
      const list = (items) => ((items || []).length ? items.join(", ") : "none");
      return "Switches: paused " + list(s.paused_features) + " · tools off " + list(s.tools_off);
    },
    // The heartbeat sentence from the server, split so the run ID can be a link.
    heartbeatParts() {
      const h = this.heartbeat || {};
      const line = utcText(h.line || "");
      const id = h.run && h.run.run_id;
      if (!line) return [];
      const at = id ? line.indexOf(id) : -1;
      if (at < 0) return [{ text: line, link: false }];
      return [
        { text: line.slice(0, at), link: false },
        { text: id, link: true },
        { text: line.slice(at + id.length), link: false },
      ];
    },

    // ---------- view helpers (text only) ----------
    chipClass(c) { return CHIPS[c] || c || "grey"; },
    plain(text) { return plainWords(text); },
    capital(text) { return capital(text); },
    // A leave application in words; one still waiting for valid dates says so, never "null".
    applicationTitle(a) {
      if (!a.start_date || !a.end_date) return a.employee_id + " " + plainWords(a.leave_type || "leave") + ", dates not given yet";
      return a.employee_id + " " + plainWords(a.leave_type || "leave") + ", " + a.start_date + " to " + a.end_date;
    },
    countedText(a) {
      if (a.working_days == null) return "";
      return "Working days counted by code: " + a.working_days + " (" + (a.counted_days || []).join(", ") + ")";
    },
    // An Act as choice: an employee by ID alone, so it fits the box; a role by ID and name.
    personText(p) { return p.label && p.label !== "Employee" ? p.employee_id + " · " + p.label : p.employee_id; },
    ledgerNewestFirst() { return [...(this.fund.ledger || [])].sort((a, b) => (b.ledger_id || "").localeCompare(a.ledger_id || "")); },
    // A request with no route yet reads "Routing" while it runs, and "Not routed" once it ends.
    routeText(r, status) { return r ? ROUTE_TEXT[r] || capital(plainWords(r)) : status === "in_progress" ? "Routing" : "Not routed"; },
    // A tool name in words, capitalized; a model name such as anthropic/claude-haiku-5.5 as it is.
    toolText(name) { return name && name.includes("_") ? capital(plainWords(name)) : (name || ""); },
    channelText(c) {
      const raw = String(c || "");
      if (raw.startsWith("inbox:")) return "email to " + raw.slice(6);
      return { "chat:hr": "chat (HR)", email: "email", chat: "chat" }[raw] || plainWords(raw.replace(":", " "));
    },
    // A changed value in the history: an object (an emergency contact) as its fields in words.
    changeText(v) {
      let value = v;
      if (typeof v === "string" && v.trim().startsWith("{")) { try { value = JSON.parse(v); } catch (err) { value = v; } }
      if (value && typeof value === "object") return Object.entries(value).map(([k, x]) => plainWords(k) + " " + x).join(", ");
      return value == null ? "-" : String(value);
    },
    proposalsNewestFirst() { return [...(this.meetings.proposals || [])].sort((a, b) => (b.proposal_id || "").localeCompare(a.proposal_id || "")); },
    // Applications that came through the agent first, newest first; seeded leave after them.
    applicationsNewestFirst() { return [...(this.leave.applications || [])].sort((a, b) => (b.request_id || "").localeCompare(a.request_id || "")); },
    confidenceText(r) { return r.confidence == null ? (r.decided_by ? "by " + r.decided_by : "-") : String(r.confidence); },
    triggerText(t) { return TRIGGER_TEXT[t] || plainWords(t); },
    // A trace record as label and value rows, in words, for the drawer.
    recordRows(r) {
      const value = (v) => (v !== null && typeof v === "object"
        ? JSON.stringify(v).replace(/["{}\[\]]/g, "").replaceAll(",", ", ").replaceAll(":", ": ")
        : String(v));
      return Object.entries(r || {})
        .filter(([, v]) => v !== null && v !== undefined && v !== "")
        .map(([k, v]) => [FIELD_TEXT[k] || capital(plainWords(k)), plainWords(utcText(value(v)))]);
    },
    outcomeChip(o) { return OUTCOME_CHIPS[o] || "grey"; },
    stateChip() {
      return { running: "wait", stopping: "todo", stopped: "grey", idle: "ok", off: "grey" }[this.header.state] || "grey";
    },
    stopLabel() {
      const s = this.header.stop;
      if (this.header.state === "stopping" || (this.stopping && this.header.state === "running")) return "Stopping";
      if (this.header.state === "stopped" && s) return "Stopped" + (s.latency_ms != null ? ", " + s.latency_ms + " ms" : "");
      return "Stop";
    },
    money(v) { return v == null ? "-" : Number(v).toFixed(v < 0.1 && v > 0 ? 4 : 2); },
    cost6(v) { return v == null ? "-" : Number(v).toFixed(6); },
    usd(v) { return v == null ? "-" : Number(v).toFixed(2) + " USD"; },
    entries(o) { return o ? Object.entries(o) : []; },
    statusText(s) { return STATUS_TEXT[s] || s; },
    scopeText() { return this.me.is_hr ? "everyone, as " + (this.me.label || this.me.employee_id) : "only " + this.me.employee_id + "'s own data"; },
    timeText(ts) { return ts ? ts.replace("T", " ").slice(0, 19) : ""; },
    tryTitle(id) { return (this.tryTitles[id] || {}).title || ""; },
    pretty(r) { return JSON.stringify(r, null, 2); },
    pick(o, k) { return o && o[k] != null ? o[k] : "-"; },
    tryFor(page) { return TRY[page] || []; },
    tryNote(page) {
      return (TRY[page] || []).map((id) => id + ": " + ((this.tryTitles[id] || {}).title || "")).join(" · ");
    },
    cardsNewestFirst() { return [...(this.run.cards || [])].reverse(); },
    cardTitle(c) {
      if (c.kind === "call") return (c.call_kind === "model" ? "Model call" : this.toolText(c.name)) + " " + (c.call_id || "") + (c.request_id ? " · " + c.request_id : "");
      return plainWords(c.title) + (c.request_id ? " · " + c.request_id : "");
    },
    chatTurns() {
      const out = [];
      for (const s of this.chat.sessions || []) for (const t of s.turns) out.push(t);
      return out.sort((a, b) => (a.started_at || "").localeCompare(b.started_at || ""));
    },
    waitingProposals() { return (this.meetings.proposals || []).filter((p) => p.status === "waiting"); },
    slotText(s) { return s.start.slice(0, 10) + " " + s.start.slice(11, 16) + " to " + s.end.slice(11, 16) + " Asia/Dhaka"; },
    assignees(list) {
      const label = (id) => { const p = this.people.find((x) => x.employee_id === id); return p && p.label !== "Employee" ? p.label : id; };
      return (list || []).map((a) => (typeof a === "string" ? label(a) : a.label || a.employee_id)).join(" and ") || "nobody yet";
    },
    caseType(t) { return (t || "").replaceAll("_", " "); },
    optionText(o) { return (o || "").replaceAll("_", " "); },
    caseDetail(k) {
      const d = k.detail || {};
      if (d.shortfall_days != null) return "days " + d.working_days + ", balance " + d.remaining_days + ", shortfall " + d.shortfall_days;
      if (d.action_class) return "action: " + d.action_class.replaceAll("_", " ") + "; nothing was changed";
      if (d.unavailable) return d.unavailable.map((u) => u.employee_id + " " + (u.kind === "absent" ? "on leave" : u.kind) + " " + (u.dates || []).length + " days").join("; ");
      // Any other detail: its set values as words, or a dash when none is set.
      const set = Object.entries(d).filter(([, v]) => v !== null && v !== undefined && v !== "");
      return set.length ? set.map(([k, v]) => plainWords(k) + " " + plainWords(typeof v === "object" ? JSON.stringify(v).replace(/["{}\[\]]/g, "") : v)).join("; ") : "-";
    },
    flagText(f) { return plainWords(typeof f === "string" ? f : (f.employee_id || "") + " " + (f.flag || f.kind || "")); },
    meetingText(e) { return (e.start || "").slice(11, 16) + " " + (e.team || e.title || "meeting") + " (" + (e.attendees || []).length + " people)"; },
    countsText(t) { return this.entries(t).map(([k, v]) => k.replaceAll("_", " ") + " " + v).join(", ") || "-"; },
    reviewText(r) {
      if (typeof r === "string") return r;
      return [r.employee_id, r.day || r.date || (r.dates || []).join(", "), (r.class || r.kind || "").replaceAll("_", " "), (r.why || "").replaceAll("_", " ")].filter(Boolean).join(" · ");
    },
    ruleList(r) { return [...new Set([...(r.rule_ids || []), r.decider].filter((x) => x && this.rules[x]))]; },
    ruleText(id) { const r = this.rules[id]; return r ? r.text : ""; },
    balanceTiles() {
      const b = this.leave.balances || {};
      const id = this.leave.employee_id;
      if (id && b[id]) return Object.entries(b[id]).map(([k, v]) => ({ k: plainWords(k) + " days left", v }));
      return [];
    },
    calendarCells() {
      const days = (this.leave.calendar && this.leave.calendar.days) || [];
      if (!days.length) return [];
      const first = new Date(days[0].date + "T00:00:00Z").getUTCDay();
      const pad = (first + 6) % 7;
      return [...Array(pad).fill(null), ...days];
    },
    askedText(d) {
      const a = (this.leave.applications || []).find((x) => (x.counted_days || []).includes(d.date) && x.status !== "approved");
      return a ? a.employee_id + ": " + a.status_label : "";
    },
    dayClass(d) {
      if (!d) return "blank";
      const own = (this.leave.applications || []).some((a) => (a.counted_days || []).includes(d.date) && a.status !== "approved");
      return [d.weekend ? "weekend" : "", d.holiday ? "holiday" : "", d.leave.length ? "leave" : "", own ? "counted" : ""].join(" ");
    },
    attCells() {
      const rows = this.att.rows || [];
      if (!this.att.month) return [];
      const [y, m] = this.att.month.split("-").map(Number);
      const n = new Date(Date.UTC(y, m, 0)).getUTCDate();
      const byDate = {};
      for (const r of rows) (byDate[r.date] = byDate[r.date] || []).push(r);
      const cells = [];
      const pad = (new Date(Date.UTC(y, m - 1, 1)).getUTCDay() + 6) % 7;
      for (let i = 0; i < pad; i++) cells.push(null);
      for (let d = 1; d <= n; d++) {
        const date = this.att.month + "-" + String(d).padStart(2, "0");
        const list = byDate[date] || [];
        const present = list.find((r) => r.status === "present");
        const wd = new Date(date + "T00:00:00Z").getUTCDay();
        let text = "no record", cls = "";
        if (present) { text = present.work_mode === "remote" ? "Present, remote" : "Present, office"; cls = present.work_mode === "remote" ? "counted" : "leave"; }
        else if (list.length) { text = list.map((r) => r.status).join(", "); cls = "holiday"; }
        else if (wd === 0 || wd === 6) { text = "Weekend"; cls = "weekend"; }
        cells.push({ date, text, cls });
      }
      return cells;
    },
    shiftMonth(page, delta) {
      const f = { leave: this.leaveFilter, attendance: this.attFilter, remote: this.remoteFilter }[page];
      const cur = f.month || { leave: this.leave.month, attendance: this.att.month, remote: this.remote.month }[page];
      if (!cur) return;
      f.month = monthShift(cur, delta);
      this.load(page);
    },
    shiftWeek(days) {
      const start = (this.meetings.week && this.meetings.week.start) || "2026-11-30";
      const d = new Date(start + "T00:00:00Z");
      d.setUTCDate(d.getUTCDate() + days);
      this.meetWeek = d.toISOString().slice(0, 10);
      this.loadMeetings();
    },
    progressPct() {
      const r = this.progress.running && this.progress.running.progress;
      if (!r || !r.batches) return 0;
      return Math.round((100 * r.batch) / r.batches);
    },
    progressText() {
      const r = this.progress.running && this.progress.running.progress;
      if (!r) return "";
      return "batch " + r.batch + " of " + (r.batches || "?") + ", reads " + r.reads_done + " of " + (r.reads_total || "?");
    },
  }));
});
