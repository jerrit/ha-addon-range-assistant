// Unit tests for the shot timer's helpers, shot detection and the unsent-runs list. Run: node --test tests/js
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const ST = require(path.join(__dirname, "..", "..", "app", "static", "js", "shottimer.js"));

function memory() {
  const m = {};
  return { getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = String(v); }, removeItem: (k) => { delete m[k]; } };
}

test("the random delay stays inside the range, even when the ends are swapped", () => {
  assert.equal(ST.randomDelay(2000, 5000, () => 0), 2000);
  assert.equal(ST.randomDelay(2000, 5000, () => 0.999999), 5000);
  assert.equal(ST.randomDelay(5000, 2000, () => 0.5), 3500);
  assert.equal(ST.randomDelay(-5, 0, () => 0.5), 0);
});

test("par times read as seconds, sorted, with junk and repeats left out", () => {
  assert.deepEqual(ST.parseParList("4, 2.5 2.5 nope -1 3s"), [2500, 3000, 4000]);
  assert.deepEqual(ST.parseParList(""), []);
  assert.deepEqual(ST.parseParList("1 2 3 4 5 6 7 8 9 10 11 12").length, 10);
});

test("times show in seconds with two decimals, and splits and hit factor add up", () => {
  assert.equal(ST.fmt(2345), "2.35");
  assert.equal(ST.fmt(null), "");
  assert.deepEqual(ST.splits([1200, 1450, 1700]), [250, 250]);
  assert.equal(ST.hitFactor(50, 10000), 5);
  assert.equal(ST.hitFactor(null, 10000), null);
  assert.equal(ST.hitFactor(50, 0), null);
});

test("the detector counts a loud reading once, ignores echoes and the timer's own beeps", () => {
  const d = ST.createDetector({ threshold: 0.5, refractoryMs: 90 });
  d.ignore(-3000, 420); // start beep
  d.ignore(1980, 2270); // par beep at 2.0 s
  assert.equal(d.feed(0.9, 100), false, "the start beep is not a shot");
  assert.equal(d.feed(0.2, 900), false, "too quiet");
  assert.equal(d.feed(0.8, 1000), true, "first shot");
  assert.equal(d.feed(0.8, 1050), false, "an echo inside the refractory time");
  assert.equal(d.feed(0.8, 1200), true, "second shot");
  assert.equal(d.feed(0.9, 2010), false, "the par beep is not a shot");
  assert.equal(d.feed(0.9, 2400), true);
  d.reset();
  assert.equal(d.feed(0.9, 100), true, "reset clears the ignore windows");
});

test("a higher sensitivity means a lower threshold", () => {
  assert.ok(ST.thresholdFor(10) < ST.thresholdFor(5));
  assert.ok(ST.thresholdFor(1) < 1 && ST.thresholdFor(10) > 0);
  assert.equal(ST.thresholdFor("junk"), ST.thresholdFor(5));
  assert.equal(ST.peak(new Float32Array([0.1, -0.7, 0.3])), Math.fround(0.7));
});

test("unsent runs survive a reload and go out in order, once each", async () => {
  const storage = memory();
  const first = ST.createPending(storage);
  first.add({ client_id: "run-a", time_ms: 1 });
  first.add({ client_id: "run-b", time_ms: 2 });
  first.add({ client_id: "run-a", time_ms: 1 });
  const again = ST.createPending(storage);
  assert.equal(again.count(), 2);
  const sent = [];
  const result = await again.flush(async (run) => { sent.push(run.client_id); return run; });
  assert.deepEqual(sent, ["run-b", "run-a"]);
  assert.equal(result.left, 0);
});

test("a run with no signal waits, and a run the server turns down is dropped", async () => {
  const q = ST.createPending(memory());
  q.add({ client_id: "run-bad" });
  q.add({ client_id: "run-later" });
  let calls = 0;
  const result = await q.flush(async (run) => {
    calls += 1;
    if (run.client_id === "run-bad") throw Object.assign(new Error("Firearm not found"), { status: 404 });
    throw Object.assign(new Error("No connection"), { network: true });
  });
  assert.equal(calls, 2);
  assert.deepEqual(result.dropped.map((run) => run.client_id), ["run-bad"]);
  assert.deepEqual(q.list().map((run) => run.client_id), ["run-later"]);
});

test("run ids are long enough for the server and look like one", () => {
  const id = ST.makeId(() => 0.5);
  assert.match(id, /^[A-Za-z0-9_-]{8,64}$/);
  assert.notEqual(ST.makeId(), ST.makeId());
});
