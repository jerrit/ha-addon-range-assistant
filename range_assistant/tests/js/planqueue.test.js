// Unit tests for the live Range Mode plan-tick queue. Run: node --test tests/js
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const PT = require(path.join(__dirname, "..", "..", "app", "static", "js", "planqueue.js"));

function memory() {
  const m = {};
  return { getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = String(v); }, removeItem: (k) => { delete m[k]; } };
}
const settle = () => new Promise((resolve) => setTimeout(resolve, 20));
const plan = () => ({ id: 3, goals: "Groups", todos: [{ id: 11, title: "Bill Drill", done: false }], checks: [{ id: 21, label: "Rag", checked: false }, { id: 22, label: "Targets", checked: true }] });

test("a tick shows at once and is sent with its wanted state", async () => {
  const calls = [];
  const q = PT.create({ storage: memory(), request: async (m, p, b) => { calls.push([m, p, b]); return {}; }, setTimeout: () => 0 });
  q.use(7);
  q.tick(3, "check", 21, true);
  assert.equal(q.apply(plan()).checks[0].checked, true);
  await settle();
  assert.deepEqual(calls, [["PATCH", "api/sessions/7/plan/checks/21", { checked: true }]]);
  assert.equal(q.pending(), 0);
  assert.equal(q.status(), "saved");
});

test("offline ticks wait, survive a reload, and go out in order when back", async () => {
  const storage = memory();
  let down = true;
  const calls = [];
  const timers = [];
  const make = () => PT.create({
    storage,
    request: async (m, p, b) => { if (down) throw Object.assign(new Error("No connection"), { network: true }); calls.push([p, b]); return {}; },
    setTimeout: (fn) => { timers.push(fn); return 1; }, clearTimeout: () => {},
  });
  let q = make();
  q.use(7);
  q.tick(3, "check", 21, true);
  q.tick(3, "todo", 11, true);
  await settle();
  assert.equal(q.pending(), 2);
  assert.equal(q.status(), "offline");

  q = make(); // the app was closed and reopened
  q.use(7);
  assert.equal(q.pending(), 2);
  const shown = q.apply(plan());
  assert.equal(shown.checks[0].checked, true);
  assert.equal(shown.todos[0].done, true);

  down = false;
  await q.flush();
  assert.equal(q.pending(), 0);
  assert.deepEqual(calls.map((c) => c[0]), ["api/sessions/7/plan/checks/21", "api/sessions/7/plan/todos/11"]);
});

test("a newer tick for the same item replaces the older one, and a retry is the same absolute value", async () => {
  let down = true;
  const calls = [];
  const q = PT.create({
    storage: memory(),
    request: async (m, p, b) => { if (down) throw Object.assign(new Error("x"), { network: true }); calls.push(b); return {}; },
    setTimeout: () => 0, clearTimeout: () => {},
  });
  q.use(7);
  q.tick(3, "check", 21, true);
  q.tick(3, "check", 21, false);
  await settle();
  assert.equal(q.pending(), 1);
  assert.equal(q.apply(plan()).checks[0].checked, false);
  down = false;
  await q.flush();
  assert.deepEqual(calls, [{ checked: false }]);
});

test("a rejected tick (item deleted) is dropped; ticks from another session are not reused", async () => {
  const q = PT.create({ storage: memory(), request: async () => { throw Object.assign(new Error("gone"), { status: 404 }); }, setTimeout: () => 0 });
  q.use(7);
  q.tick(3, "check", 99, true);
  await settle();
  assert.equal(q.pending(), 0);

  const storage = memory();
  const offline = PT.create({ storage, request: async () => { throw Object.assign(new Error("x"), { network: true }); }, setTimeout: () => 0, clearTimeout: () => {} });
  offline.use(7);
  offline.tick(3, "check", 21, true);
  await settle();
  offline.use(8);
  assert.equal(offline.pending(), 0);
});
