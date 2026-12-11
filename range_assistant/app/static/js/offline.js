/* Offline-safe Range Mode.
 *
 * Every tap is written to local storage first (with a client-made UUID), the
 * screen is drawn from that local copy, and a queue sends the events to the
 * server one at a time with retries. The server remembers each event id, so a
 * retry can never count a tap twice. Plain JS, no service worker: the HA iOS
 * app is a WKWebView, which has no service workers, and an ingress URL carries
 * a rotating token anyway.
 *
 * Browser: window.RangeLive. Node (unit tests): module.exports.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.RangeLive = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const KEY = "ra-live-session-v1";
  const BACKOFF = [1000, 2000, 4000, 8000, 15000, 30000];
  const MALF_LABELS = { ftf: "Failure to feed", fte: "Failure to eject", double_feed: "Double feed", light_strike: "Light strike", other: "Other" };

  function uuid(cryptoObj) {
    const c = cryptoObj || (typeof crypto !== "undefined" ? crypto : null);
    if (c && typeof c.randomUUID === "function") return c.randomUUID();
    const bytes = new Uint8Array(16);
    if (c && c.getRandomValues) c.getRandomValues(bytes);
    else for (let i = 0; i < 16; i += 1) bytes[i] = Math.floor(Math.random() * 256);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  /** Delay before retry number `attempt` (0-based): 1s, 2s, 4s, 8s, 15s, then 30s, with a little jitter. */
  function backoffDelay(attempt, rand) {
    const base = BACKOFF[Math.min(Math.max(attempt, 0), BACKOFF.length - 1)];
    return Math.round(base * (0.85 + 0.3 * (rand ? rand() : Math.random())));
  }

  /**
   * What a failed request means.
   *  retry  - no connection, timeout, server busy or restarting: keep the event and try again.
   *  auth   - 401/403 (ingress session or PIN token expired): keep the event, retry; a reload re-signs in.
   *  reject - the app itself said no (bad data, session gone or ended): drop that one event.
   * Only an answer the app wrote (a JSON error, err.app) can reject; an HTML error page from a proxy never does.
   */
  function classify(err) {
    if (!err || err.network || !err.status) return "retry";
    if (err.status === 401 || err.status === 403) return "auth";
    if (err.status === 408 || err.status === 425 || err.status === 429 || err.status >= 500) return "retry";
    return err.app ? "reject" : "retry";
  }

  const clone = (value) => JSON.parse(JSON.stringify(value));

  function emptyState(session) {
    return { v: 1, sessionId: session.id, base: clone(session), events: [], end: null, rejected: 0 };
  }

  function validState(raw) {
    return !!raw && raw.v === 1 && Number.isInteger(raw.sessionId) && raw.base && Array.isArray(raw.base.guns) && Array.isArray(raw.events);
  }

  function gunOf(session, firearmId) {
    return session.guns.find((gun) => gun.firearm_id === firearmId);
  }

  function reverseTap(session, tap, ref) {
    const gun = gunOf(session, tap.firearm_id);
    if (!gun) return;
    if (tap.kind === "malfunction") {
      if (gun.malfunction_count > 0) gun.malfunction_count -= 1;
      if (session.total_malfunctions > 0) session.total_malfunctions -= 1;
      const index = gun.malfunctions.findIndex((item) => (ref && item._cid ? item._cid === ref : item.id === tap.id));
      if (index >= 0) gun.malfunctions.splice(index, 1);
    } else {
      const next = Math.max(0, gun.rounds - tap.delta);
      const change = next - gun.rounds;
      gun.rounds = next;
      session.total_rounds += change;
      gun.lifetime_rounds += change;
      if (gun.ammo_id != null && gun.ammo_on_hand != null) gun.ammo_on_hand = Math.max(0, gun.ammo_on_hand - change);
    }
    session.tap_count = Math.max(0, (session.tap_count || 0) - 1);
  }

  function applyTap(session, ev, live) {
    const gun = gunOf(session, ev.firearm_id);
    if (!gun) return;
    if (ev.kind === "malfunction") {
      const type = ev.mtype || "other";
      gun.malfunction_count += 1;
      gun.malfunctions.push({ id: null, _cid: ev.id, type, label: (session.malfunction_types && session.malfunction_types[type]) || MALF_LABELS[type] || "Other", notes: ev.notes || "" });
      session.total_malfunctions += 1;
      live.push({ client_id: ev.id, firearm_id: ev.firearm_id, kind: "malfunction", delta: 0, malfunction_type: type });
    } else {
      const next = Math.max(0, gun.rounds + ev.delta);
      const change = next - gun.rounds;
      gun.rounds = next;
      session.total_rounds += change;
      gun.lifetime_rounds += change;
      if (gun.ammo_id != null && gun.ammo_on_hand != null) gun.ammo_on_hand = Math.max(0, gun.ammo_on_hand - change);
      live.push({ client_id: ev.id, firearm_id: ev.firearm_id, kind: "rounds", delta: change, malfunction_type: "" });
    }
    session.tap_count = (session.tap_count || 0) + 1;
  }

  /**
   * The session as the screen should show it: the last server copy plus every
   * event still waiting to be sent. Pure, so it can be tested without a browser.
   */
  function view(state) {
    const session = clone(state.base);
    const recent = (state.base.recent_taps || []).filter((tap) => tap);
    const known = new Set(recent.map((tap) => tap.client_id).filter(Boolean));
    const live = [];
    const removed = new Set();
    for (const ev of state.events) {
      if (ev.type === "tap") {
        if (known.has(ev.id)) continue; // the server already has it (a reply got lost); don't show it twice
        applyTap(session, ev, live);
      } else if (ev.type === "undo") {
        let index = ev.target ? live.findIndex((tap) => tap.client_id === ev.target) : -1;
        if (index >= 0) {
          const [tap] = live.splice(index, 1);
          reverseTap(session, tap, tap.client_id);
          continue;
        }
        const match = recent.find((tap) => !removed.has(tap.id) && (ev.target ? tap.client_id === ev.target : tap.id === ev.tap_id));
        if (match) {
          removed.add(match.id);
          reverseTap(session, match, null);
        }
      }
    }
    const candidates = live.slice().reverse().concat(recent.filter((tap) => !removed.has(tap.id)));
    const last = candidates[0] || null;
    session.last_tap = last && {
      id: last.id == null ? null : last.id,
      client_id: last.client_id || null,
      firearm_id: last.firearm_id,
      kind: last.kind,
      delta: last.delta,
      label: (gunOf(session, last.firearm_id) || {}).label || "Firearm",
      malfunction_type: last.malfunction_type || "",
    };
    session.pending_end = !!state.end;
    return session;
  }

  function create(opts) {
    const storage = opts.storage;
    const request = opts.request; // (method, path, body) -> Promise<json>; rejects with {status, network, app, message}
    const now = opts.now || (() => Date.now());
    const later = opts.setTimeout || ((fn, ms) => setTimeout(fn, ms));
    const cancel = opts.clearTimeout || ((id) => clearTimeout(id));
    const online = opts.isOnline || (() => true);
    const hooks = opts.hooks || {};
    const subs = new Set();
    let state = null;
    let timer = null;
    let attempt = 0;
    let lastFail = null;
    let inflight = false;
    let flushing = null;
    let lastAttemptAt = 0;
    let chain = Promise.resolve();

    function load() {
      try {
        const raw = JSON.parse(storage.getItem(KEY) || "null");
        return validState(raw) ? raw : null;
      } catch (err) { return null; }
    }
    function save() {
      try {
        if (state) storage.setItem(KEY, JSON.stringify(state));
        else storage.removeItem(KEY);
      } catch (err) { /* storage full or blocked: the queue still works in memory */ }
    }
    function notify() {
      subs.forEach((fn) => { try { fn(); } catch (err) { /* a broken listener must not stop syncing */ } });
    }
    function setState(next) {
      state = next;
      save();
      notify();
    }
    function serial(fn) {
      const run = chain.then(fn, fn);
      chain = run.catch(() => {});
      return run;
    }

    state = load();

    /** What the person sees as waiting: taps not cancelled by a queued undo, plus undos of taps already on the server. */
    function waiting() {
      if (!state) return 0;
      const taps = new Set(state.events.filter((ev) => ev.type === "tap").map((ev) => ev.id));
      const cancelled = new Set(state.events.filter((ev) => ev.type === "undo" && ev.target && taps.has(ev.target)).map((ev) => ev.target));
      return state.events.filter((ev) => (ev.type === "tap" ? !cancelled.has(ev.id) : !(ev.target && taps.has(ev.target)))).length;
    }
    function queued() { return state ? state.events.length : 0; }
    function hasPending() { return !!state && (state.events.length > 0 || !!state.end); }

    function status() {
      const n = waiting();
      const ending = !!(state && state.end);
      if (!queued() && !ending) return { state: "saved", waiting: 0, ending: false };
      if (lastFail || !online()) return { state: "offline", waiting: n, ending, auth: !!(lastFail && lastFail.kind === "auth") };
      return { state: "saving", waiting: n, ending };
    }

    function schedule(ms) {
      if (timer) cancel(timer);
      timer = later(() => { timer = null; flush(); }, ms);
    }

    function eventRequest(ev) {
      const sid = state.sessionId;
      if (ev.type === "undo") {
        const body = { client_id: ev.id };
        if (ev.target) body.target = ev.target;
        else if (ev.tap_id != null) body.tap_id = ev.tap_id;
        return request("POST", `api/sessions/${sid}/undo`, body);
      }
      const body = { client_id: ev.id, firearm_id: ev.firearm_id, kind: ev.kind };
      if (ev.kind === "malfunction") { body.type = ev.mtype; body.notes = ev.notes || ""; }
      else { body.delta = ev.delta; if (ev.source) body.source = ev.source; }
      return request("POST", `api/sessions/${sid}/taps`, body);
    }

    async function resync() {
      // After the server turned something down, look at the real session once.
      if (!state) return;
      const sid = state.sessionId;
      try {
        const fresh = await request("GET", `api/sessions/${sid}`);
        if (!state || state.sessionId !== sid || !fresh || fresh.id !== sid) return;
        if (fresh.status === "active") { state.base = fresh; save(); notify(); return; }
        if (state.end && fresh.range_day_id) { finished({ id: fresh.range_day_id }); return; }
        gone();
      } catch (err) {
        if (classify(err) === "reject") gone();
      }
    }

    function gone() {
      const dropped = queued();
      state = null;
      save();
      notify();
      if (hooks.onGone) hooks.onGone(dropped);
    }

    function finished(day) {
      state = null;
      save();
      notify();
      if (hooks.onEnded) hooks.onEnded(day);
    }

    async function flushOnce() {
      try {
        await flushLoop();
      } catch (err) {
        // Never let a surprise stop the queue: keep everything and try again later.
        inflight = false;
        lastFail = { kind: "retry", error: err };
        schedule(backoffDelay(attempt, opts.random));
        attempt += 1;
        notify();
      }
    }

    async function flushLoop() {
      let rejectedAny = false;
      while (state && (state.events.length || state.end)) {
        const sid = state.sessionId;
        const ev = state.events[0] || null;
        inflight = true;
        lastAttemptAt = now();
        notify();
        try {
          if (ev) {
            const next = await eventRequest(ev);
            if (!next || typeof next !== "object" || next.id !== sid) throw Object.assign(new Error("Unexpected reply"), { network: true });
            if (!state || state.sessionId !== sid) return;
            state.events = state.events.filter((item) => item.id !== ev.id);
            state.base = next;
            save();
          } else {
            const day = await request("POST", `api/sessions/${sid}/end`, { client_id: state.end.id });
            if (!day || typeof day !== "object" || !day.id) throw Object.assign(new Error("Unexpected reply"), { network: true });
            inflight = false;
            lastFail = null;
            attempt = 0;
            finished(day);
            return;
          }
          lastFail = null;
          attempt = 0;
        } catch (err) {
          inflight = false;
          const kind = classify(err);
          if (kind !== "reject") {
            lastFail = { kind, error: err };
            schedule(backoffDelay(attempt, opts.random));
            attempt += 1;
            notify();
            return;
          }
          if (!state || state.sessionId !== sid) return;
          if (ev) {
            state.events = state.events.filter((item) => item.id !== ev.id);
            state.rejected = (state.rejected || 0) + 1;
            rejectedAny = true;
            save();
            if (hooks.onReject) hooks.onReject(err.message || "A tap could not be added", ev);
          } else {
            // The end was turned down: the session already ended, is gone, or has nothing to save.
            if (err.status === 409 || err.status === 404) { inflight = false; await resync(); return; }
            state.end = null;
            save();
            if (hooks.onReject) hooks.onReject(err.message || "The session could not be ended", null);
          }
        }
      }
      inflight = false;
      if (rejectedAny) await resync();
      notify();
    }

    function flush() {
      if (flushing) return flushing;
      if (timer) { cancel(timer); timer = null; }
      flushing = serial(flushOnce).finally(() => { flushing = null; notify(); });
      return flushing;
    }

    function ensure(session) {
      if (!state) state = emptyState(session);
      return state;
    }

    return {
      key: KEY,
      state: () => state,
      view: () => (state ? view(state) : null),
      status,
      waiting,
      hasPending,
      hooks,
      serial,
      flush,
      subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
      /** Take a fresh copy from the server. Events still waiting stay queued and are drawn on top. */
      adopt(session) {
        if (state && state.sessionId === session.id) { state.base = clone(session); save(); notify(); return; }
        setState(emptyState(session));
      },
      /** Re-read local storage (another tab or webview changed it). */
      reload() { state = load(); notify(); },
      clear() { state = null; lastFail = null; attempt = 0; save(); notify(); },
      tap(session, payload) {
        const ev = {
          id: uuid(opts.crypto), type: "tap", firearm_id: payload.firearm_id, kind: payload.kind === "malfunction" ? "malfunction" : "rounds",
          delta: payload.delta || 0, mtype: payload.type || "other", notes: payload.notes || "", source: payload.source || "", at: now(),
        };
        ensure(session).events.push(ev);
        save();
        notify();
        if (!lastFail || now() - lastAttemptAt > 3000) flush();
        return ev;
      },
      /** Undo the newest tap as the screen shows it. Returns false when there is nothing to undo. */
      undo() {
        if (!state) return false;
        const last = view(state).last_tap;
        if (!last) return false;
        const ev = { id: uuid(opts.crypto), type: "undo", target: last.client_id || null, tap_id: last.client_id ? null : last.id, at: now() };
        state.events.push(ev);
        save();
        notify();
        if (!lastFail || now() - lastAttemptAt > 3000) flush();
        return true;
      },
      /** Mark the session as ending. It completes once every tap is delivered, now or when back online. */
      async requestEnd() {
        if (!state) return null;
        if (!state.end) { state.end = { id: uuid(opts.crypto), at: now() }; save(); notify(); }
        await flush();
        return state ? null : true;
      },
      onlineAgain() { attempt = 0; lastFail = null; if (hasPending()) flush(); notify(); },
    };
  }

  return { create, view, uuid, backoffDelay, classify, emptyState, KEY, BACKOFF };
});
