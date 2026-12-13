/**
 * Offline-tolerant ticks for the linked plan's checklist and to-dos in live Range Mode.
 *
 * Same idea as the tap queue (offline.js): a tick is saved on this device first, the screen
 * shows it at once, and it is sent in order later. Each queued tick carries the wanted state
 * (checked / done true or false), so sending it twice is harmless.
 *
 * Browser: window.PlanTicks. Node (unit tests): module.exports.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.PlanTicks = factory();
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const KEY = "ra-plan-ticks-v1";
  const BACKOFF = [1000, 2000, 4000, 8000, 15000, 30000];

  function backoffDelay(attempt, random) {
    const base = BACKOFF[Math.min(Math.max(attempt, 0), BACKOFF.length - 1)];
    return Math.round(base * (0.8 + 0.4 * (random ? random() : Math.random())));
  }

  /** "retry" (network, timeout, 5xx, 401/403) or "reject" (the server turned it down, e.g. item deleted). */
  function classify(err) {
    if (!err) return "retry";
    if (err.network) return "retry";
    const status = Number(err.status) || 0;
    if (!status || status >= 500 || status === 401 || status === 403 || status === 408 || status === 429) return "retry";
    return "reject";
  }

  const fieldOf = (kind) => (kind === "check" ? "checked" : "done");

  function create(opts) {
    const storage = opts.storage;
    const request = opts.request; // (method, path, body) -> Promise
    const later = opts.setTimeout || ((fn, ms) => setTimeout(fn, ms));
    const cancel = opts.clearTimeout || ((id) => clearTimeout(id));
    const online = opts.isOnline || (() => true);
    const subs = new Set();
    let sessionId = null;
    let queue = [];
    let timer = null;
    let attempt = 0;
    let failed = false;
    let flushing = null;

    function load() {
      try {
        const raw = JSON.parse(storage.getItem(KEY) || "null");
        if (raw && Number.isInteger(raw.sessionId) && Array.isArray(raw.queue)) return raw;
      } catch (err) { /* unreadable: start empty */ }
      return { sessionId: null, queue: [] };
    }
    function save() {
      try { storage.setItem(KEY, JSON.stringify({ sessionId, queue })); } catch (err) { /* memory copy still works */ }
    }
    function notify() { subs.forEach((fn) => { try { fn(); } catch (err) { /* ignore */ } }); }
    const same = (a, b) => a.plan_id === b.plan_id && a.kind === b.kind && a.item_id === b.item_id;

    const initial = load();
    sessionId = initial.sessionId;
    queue = initial.queue;

    /** Point the queue at the running session. Ticks left from an older session are dropped. */
    function use(sid) {
      if (sessionId !== sid) { sessionId = sid; queue = []; attempt = 0; failed = false; save(); notify(); }
    }

    /** Show the plan as the server has it, with every tick still waiting to be sent laid on top. */
    function apply(plan) {
      if (!plan) return plan;
      const out = JSON.parse(JSON.stringify(plan));
      for (const tick of queue) {
        if (tick.plan_id !== out.id) continue;
        const list = tick.kind === "check" ? out.checks : out.todos;
        const item = (list || []).find((entry) => entry.id === tick.item_id);
        if (item) item[fieldOf(tick.kind)] = tick.value;
      }
      return out;
    }

    function schedule(ms) {
      if (timer) cancel(timer);
      timer = later(() => { timer = null; flush(); }, ms);
    }

    async function loop() {
      while (queue.length && sessionId != null) {
        const tick = queue[0];
        const path = `api/sessions/${sessionId}/plan/${tick.kind === "check" ? "checks" : "todos"}/${tick.item_id}`;
        try {
          await request("PATCH", path, { [fieldOf(tick.kind)]: tick.value });
          queue = queue.filter((item) => item !== tick);
          failed = false;
          attempt = 0;
          save();
          notify();
        } catch (err) {
          if (classify(err) === "reject") {
            queue = queue.filter((item) => item !== tick);
            save();
            notify();
            continue;
          }
          failed = true;
          schedule(backoffDelay(attempt, opts.random));
          attempt += 1;
          notify();
          return;
        }
      }
    }

    function flush() {
      if (flushing) return flushing;
      if (timer) { cancel(timer); timer = null; }
      flushing = loop().catch(() => {}).finally(() => { flushing = null; notify(); });
      return flushing;
    }

    return {
      use,
      apply,
      flush,
      /** Record a tick for one item. A newer tick for the same item replaces an older one still waiting. */
      tick(planId, kind, itemId, value) {
        const entry = { plan_id: planId, kind, item_id: itemId, value: !!value };
        queue = queue.filter((item) => !same(item, entry));
        queue.push(entry);
        save();
        notify();
        flush();
      },
      pending: () => queue.length,
      /** "saved" when nothing waits, "saving" while it goes out, "offline" when it cannot be sent yet. */
      status() {
        if (!queue.length) return "saved";
        return failed || !online() ? "offline" : "saving";
      },
      subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
      onlineAgain() { attempt = 0; failed = false; if (queue.length) flush(); notify(); },
      KEY,
    };
  }

  return { create, backoffDelay, classify, KEY };
});
