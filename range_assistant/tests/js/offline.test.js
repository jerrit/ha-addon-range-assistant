// Unit tests for the Range Mode offline queue. Run: node --test tests/js
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const RL = require(path.join(__dirname, "..", "..", "app", "static", "js", "offline.js"));

function memory() {
  const m = {};
  return { getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = String(v); }, removeItem: (k) => { delete m[k]; }, raw: m };
}

function baseSession(extra) {
  return {
    id: 7, status: "active", started_at: "2026-12-11T10:00:00", location: "Demo Range", range_day_id: null,
    total_rounds: 20, total_malfunctions: 0, tap_count: 2,
    malfunction_types: { ftf: "Failure to feed", other: "Other" },
    guns: [{ firearm_id: 1, label: "Glock 19", rounds: 20, malfunction_count: 0, malfunctions: [], ammo_id: 5, ammo_on_hand: 100, lifetime_rounds: 220, magazines: [], quick_buttons: [1, 5, 10, -1] }],
    recent_taps: [{ id: 2, client_id: null, firearm_id: 1, kind: "rounds", delta: 5, malfunction_type: "" }, { id: 1, client_id: "srv-evt-0001", firearm_id: 1, kind: "rounds", delta: 15, malfunction_type: "" }],
    last_tap: null,
    ...extra,
  };
}

/** A tiny server that honours client ids the way the real one does, with switchable failures. */
function fakeServer(session) {
  const server = { session: JSON.parse(JSON.stringify(session)), seen: new Set(), down: null, calls: [], ended: null, nextId: 100 };
  const sum = () => {
    server.session.total_rounds = server.session.guns.reduce((n, g) => n + g.rounds, 0);
    server.session.guns[0].rounds = server.session.total_rounds;
  };
  server.request = async (method, url, body) => {
    server.calls.push({ method, url, body });
    if (server.down === "network") throw Object.assign(new Error("No connection"), { network: true });
    if (server.down === "401") throw Object.assign(new Error("Something went wrong"), { status: 401, app: false });
    if (server.down === "502") throw Object.assign(new Error("Something went wrong"), { status: 502, app: false });
    if (method === "GET") return JSON.parse(JSON.stringify(server.session));
    if (url.endsWith("/taps")) {
      if (!server.seen.has(body.client_id)) {
        server.seen.add(body.client_id);
        if (server.session.status !== "active") throw Object.assign(new Error("This range session has already ended"), { status: 409, app: true });
        if (body.kind === "rounds") {
          if (server.session.total_rounds + body.delta < 0) throw Object.assign(new Error("Rounds can't go below zero"), { status: 400, app: true });
          server.session.guns[0].rounds += body.delta;
        } else server.session.total_malfunctions += 1;
        server.session.tap_count += 1;
        server.session.recent_taps.unshift({ id: server.nextId++, client_id: body.client_id, firearm_id: body.firearm_id, kind: body.kind, delta: body.delta || 0, malfunction_type: body.type || "" });
        sum();
      }
      return JSON.parse(JSON.stringify(server.session));
    }
    if (url.endsWith("/undo")) {
      if (!server.seen.has(body.client_id)) {
        server.seen.add(body.client_id);
        const index = server.session.recent_taps.findIndex((t) => (body.target ? t.client_id === body.target : t.id === body.tap_id));
        if (index >= 0) { const [t] = server.session.recent_taps.splice(index, 1); server.session.guns[0].rounds -= t.delta; sum(); }
      }
      return JSON.parse(JSON.stringify(server.session));
    }
    if (url.endsWith("/end")) {
      if (server.endError) throw server.endError;
      if (!server.ended) { server.ended = { id: 42 }; server.session.status = "ended"; server.session.range_day_id = 42; }
      return server.ended;
    }
    throw new Error("unexpected " + url);
  };
  return server;
}

function make(server, storage, extra) {
  const timers = [];
  const hooks = { rejected: [], ended: [], gone: [] };
  const live = RL.create({
    storage, request: server.request, isOnline: () => true,
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearTimeout: () => {},
    random: () => 0.5, ...extra,
  });
  live.hooks.onReject = (m) => hooks.rejected.push(m);
  live.hooks.onEnded = (d) => hooks.ended.push(d);
  live.hooks.onGone = () => hooks.gone.push(true);
  return { live, timers, hooks };
}
const tapPayload = (delta, extra) => ({ firearm_id: 1, delta, ...extra });

test("backoff grows, caps at 30s, and jitters a little", () => {
  const delays = [0, 1, 2, 3, 4, 5, 6, 20].map((n) => RL.backoffDelay(n, () => 0.5));
  assert.deepEqual(delays, [1000, 2000, 4000, 8000, 15000, 30000, 30000, 30000]);
  assert.ok(RL.backoffDelay(2, () => 0) < 4000 && RL.backoffDelay(2, () => 1) > 4000);
});

test("classify: only an answer written by the app can reject an event", () => {
  assert.equal(RL.classify({ network: true }), "retry");
  assert.equal(RL.classify(new Error("x")), "retry");
  assert.equal(RL.classify({ status: 502, app: false }), "retry");
  assert.equal(RL.classify({ status: 401 }), "auth");
  assert.equal(RL.classify({ status: 404, app: false }), "retry"); // an HTML 404 from a proxy
  assert.equal(RL.classify({ status: 404, app: true }), "reject");
  assert.equal(RL.classify({ status: 409, app: true }), "reject");
  assert.equal(RL.classify({ status: 429, app: true }), "retry");
});

test("uuid looks like a uuid and is unique", () => {
  const ids = new Set(Array.from({ length: 200 }, () => RL.uuid({ getRandomValues: (b) => { for (let i = 0; i < b.length; i++) b[i] = Math.floor(Math.random() * 256); return b; } })));
  assert.equal(ids.size, 200);
  for (const id of ids) assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
});

test("taps show instantly from the local copy while offline, and the queue holds every one", async () => {
  const server = fakeServer(baseSession());
  server.down = "network";
  const { live } = make(server, memory());
  live.adopt(baseSession());
  live.tap(baseSession(), tapPayload(15, { source: "mag" }));
  live.tap(baseSession(), tapPayload(15, { source: "mag" }));
  live.tap(baseSession(), { firearm_id: 1, kind: "malfunction", type: "ftf", notes: "cold" });
  await live.flush();
  const v = live.view();
  assert.equal(v.total_rounds, 50);
  assert.equal(v.guns[0].rounds, 50);
  assert.equal(v.guns[0].lifetime_rounds, 250);
  assert.equal(v.guns[0].ammo_on_hand, 70);
  assert.equal(v.total_malfunctions, 1);
  assert.equal(v.guns[0].malfunctions[0].label, "Failure to feed");
  assert.deepEqual(live.status(), { state: "offline", waiting: 3, ending: false, auth: false });
});

test("reconnecting delivers each tap exactly once, in order, with exact counts", async () => {
  const server = fakeServer(baseSession());
  server.down = "network";
  const { live, timers } = make(server, memory());
  live.adopt(baseSession());
  [15, 15, 5, 1].forEach((n) => live.tap(baseSession(), tapPayload(n)));
  await live.flush();
  assert.equal(live.waiting(), 4);
  assert.ok(timers.length > 0, "a retry is scheduled with backoff");
  server.down = null;
  live.onlineAgain();
  await live.flush();
  assert.equal(live.waiting(), 0);
  assert.equal(server.session.total_rounds, 20 + 36);
  assert.equal(live.view().total_rounds, 56);
  assert.deepEqual(live.status(), { state: "saved", waiting: 0, ending: false });
});

test("a lost reply that gets retried never double counts", async () => {
  const server = fakeServer(baseSession());
  const realRequest = server.request;
  let dropReply = true;
  server.request = async (...args) => {
    const out = await realRequest(...args); // the server applied it...
    if (dropReply && args[1].endsWith("/taps")) { dropReply = false; throw Object.assign(new Error("No connection"), { network: true }); } // ...but the phone never heard
    return out;
  };
  const sameLive = RL.create({ storage: memory(), request: (...a) => server.request(...a), setTimeout: () => 1, clearTimeout() {} });
  sameLive.adopt(baseSession());
  sameLive.tap(baseSession(), tapPayload(10));
  await sameLive.flush();
  assert.equal(sameLive.waiting(), 1, "kept for retry");
  assert.equal(sameLive.view().total_rounds, 30, "shown once, even though the server already has it");
  await sameLive.flush();
  assert.equal(sameLive.waiting(), 0);
  assert.equal(server.session.total_rounds, 30);
  assert.equal(sameLive.view().total_rounds, 30);
});

test("closing and reopening the app mid-session restores the local copy and flushes it", async () => {
  const server = fakeServer(baseSession());
  server.down = "network";
  const storage = memory();
  const first = make(server, storage).live;
  first.adopt(baseSession());
  first.tap(baseSession(), tapPayload(15));
  first.tap(baseSession(), tapPayload(15));
  await first.flush();
  // iOS kills the app. A new page load builds a new queue from the same storage.
  server.down = null;
  const second = make(server, storage).live;
  assert.equal(second.hasPending(), true);
  assert.equal(second.view().total_rounds, 50);
  await second.flush();
  assert.equal(second.hasPending(), false);
  assert.equal(server.session.total_rounds, 50);
  // Reopening yet again (the same events replayed from an old copy) changes nothing.
  const replay = RL.create({ storage: memory(), request: server.request, setTimeout: () => 1, clearTimeout() {} });
  replay.adopt(baseSession());
  assert.equal(replay.view().total_rounds, 20);
});

test("undo works offline: pending taps, taps the server already has, and by server id", async () => {
  const server = fakeServer(baseSession());
  server.down = "network";
  const { live } = make(server, memory());
  live.adopt(baseSession());
  live.tap(baseSession(), tapPayload(10));
  assert.equal(live.view().last_tap.delta, 10);
  assert.equal(live.waiting(), 1);
  assert.equal(live.undo(), true); // takes back the pending tap
  assert.equal(live.waiting(), 0, "a tap and its undo cancel out on screen");
  assert.equal(live.view().total_rounds, 20);
  assert.equal(live.view().last_tap.delta, 5); // the newest tap the server already has
  assert.equal(live.undo(), true); // by server id
  assert.equal(live.view().total_rounds, 15);
  assert.equal(live.undo(), true); // the next one down, which has a client id
  assert.equal(live.view().total_rounds, 0);
  assert.equal(live.undo(), false, "nothing left to undo");
  assert.equal(live.waiting(), 2, "the cancelled pending tap is not counted; the two undos of server taps are");
  server.down = null;
  await live.flush();
  assert.equal(server.session.total_rounds, 0);
  assert.equal(live.waiting(), 0);
});

test("malfunction undo drops the count and its row", async () => {
  const server = fakeServer(baseSession());
  server.down = "network";
  const { live } = make(server, memory());
  live.adopt(baseSession());
  live.tap(baseSession(), { firearm_id: 1, kind: "malfunction", type: "ftf" });
  assert.equal(live.view().guns[0].malfunction_count, 1);
  live.undo();
  const v = live.view();
  assert.equal(v.guns[0].malfunction_count, 0);
  assert.equal(v.total_malfunctions, 0);
  assert.equal(v.guns[0].malfunctions.length, 0);
});

test("two devices: a fresh server copy merges with local taps without double counting", async () => {
  const server = fakeServer(baseSession());
  server.down = "network";
  const { live } = make(server, memory());
  live.adopt(baseSession());
  live.tap(baseSession(), tapPayload(10));
  // Meanwhile another phone added 8 rounds; we adopt the newer server copy.
  const newer = baseSession({ total_rounds: 28 });
  newer.guns[0].rounds = 28;
  live.adopt(newer);
  assert.equal(live.view().total_rounds, 38, "server 28 + our 10 still waiting");
  server.down = null;
  server.session.guns[0].rounds = 28;
  server.session.total_rounds = 28;
  await live.flush();
  assert.equal(server.session.total_rounds, 38);
  assert.equal(live.view().total_rounds, 38);
});

test("ending offline marks a pending end and completes after the taps are delivered", async () => {
  const server = fakeServer(baseSession());
  server.down = "network";
  const { live, hooks } = make(server, memory());
  live.adopt(baseSession());
  live.tap(baseSession(), tapPayload(15));
  assert.equal(await live.requestEnd(), null);
  assert.equal(live.status().ending, true);
  assert.equal(live.view().pending_end, true);
  assert.equal(hooks.ended.length, 0);
  server.down = null;
  server.calls.length = 0;
  live.onlineAgain();
  await live.flush();
  assert.deepEqual(server.calls.map((c) => c.url.split("/").pop()), ["taps", "end"], "taps first, then the end");
  assert.equal(hooks.ended.length, 1);
  assert.equal(hooks.ended[0].id, 42);
  assert.equal(live.state(), null, "local session cleared once the range day exists");
});

test("a pending end survives a restart, and a retried end finds the range day", async () => {
  const server = fakeServer(baseSession());
  server.down = "network";
  const storage = memory();
  const a = make(server, storage).live;
  a.adopt(baseSession());
  a.tap(baseSession(), tapPayload(15));
  await a.requestEnd();
  server.down = null;
  server.endError = Object.assign(new Error("This range session has already ended"), { status: 409, app: true });
  server.ended = { id: 42 };
  server.session.status = "ended";
  server.session.range_day_id = 42;
  const b = make(server, storage);
  assert.equal(b.live.status().ending, true);
  await b.live.flush();
  assert.equal(b.hooks.ended[0].id, 42, "409 on end resolves through the session's range day");
});

test("an ended-elsewhere session drops queued taps calmly and says so", async () => {
  const server = fakeServer(baseSession());
  server.session.status = "ended";
  server.session.range_day_id = 9;
  const { live, hooks } = make(server, memory());
  live.adopt(baseSession());
  live.tap(baseSession(), tapPayload(15));
  await live.flush();
  assert.equal(hooks.rejected.length, 1);
  assert.equal(hooks.gone.length, 1);
  assert.equal(live.state(), null);
});

test("a rejected tap does not block the taps behind it", async () => {
  const server = fakeServer(baseSession({ total_rounds: 0 }));
  server.session.guns[0].rounds = 0;
  server.session.total_rounds = 0;
  const { live, hooks } = make(server, memory());
  live.adopt(server.session);
  live.tap(server.session, tapPayload(-5)); // would go below zero on the server
  live.tap(server.session, tapPayload(10));
  await live.flush();
  assert.equal(hooks.rejected.length, 1);
  assert.equal(server.session.total_rounds, 10);
  assert.equal(live.waiting(), 0);
});

test("an expired sign-in keeps everything queued and says so; a later attempt delivers", async () => {
  const server = fakeServer(baseSession());
  server.down = "401";
  const { live } = make(server, memory());
  live.adopt(baseSession());
  live.tap(baseSession(), tapPayload(15));
  await live.flush();
  assert.deepEqual(live.status(), { state: "offline", waiting: 1, ending: false, auth: true });
  server.down = null;
  live.onlineAgain();
  await live.flush();
  assert.equal(server.session.total_rounds, 35);
});

test("a proxy error page (502, or HTML with a 200) is never mistaken for success", async () => {
  const server = fakeServer(baseSession());
  server.down = "502";
  const { live } = make(server, memory());
  live.adopt(baseSession());
  live.tap(baseSession(), tapPayload(15));
  await live.flush();
  assert.equal(live.waiting(), 1);
  const html = RL.create({ storage: memory(), request: async () => "<html>login</html>", setTimeout: () => 1, clearTimeout() {} });
  html.adopt(baseSession());
  html.tap(baseSession(), tapPayload(15));
  await html.flush();
  assert.equal(html.waiting(), 1);
});

test("corrupt local data is ignored instead of crashing the app", () => {
  const storage = memory();
  storage.setItem(RL.KEY, "{not json");
  const { live } = make(fakeServer(baseSession()), storage);
  assert.equal(live.state(), null);
  storage.setItem(RL.KEY, JSON.stringify({ v: 1, sessionId: "x" }));
  assert.equal(make(fakeServer(baseSession()), storage).live.state(), null);
});

test("status is calm: Saved, Saving, then Offline with a count", async () => {
  const server = fakeServer(baseSession());
  const { live } = make(server, memory());
  live.adopt(baseSession());
  assert.equal(live.status().state, "saved");
  live.tap(baseSession(), tapPayload(5));
  assert.equal(live.status().state, "saving");
  await live.flush();
  assert.equal(live.status().state, "saved");
  server.down = "network";
  live.tap(baseSession(), tapPayload(5));
  live.tap(baseSession(), tapPayload(5));
  await live.flush();
  assert.deepEqual(live.status(), { state: "offline", waiting: 2, ending: false, auth: false });
});
