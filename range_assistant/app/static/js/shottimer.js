/**
 * Shot timer: the parts that do not need a screen.
 *
 * - randomDelay / parseParList / fmt / splits / hitFactor: small pure helpers.
 * - createDetector: picks shots out of a stream of loudness readings. A shot is a reading at or
 *   above the threshold, at least `refractoryMs` after the last shot, outside any window that
 *   was marked to ignore (the timer's own beeps come out of the same phone).
 * - createPending: runs that could not be sent yet, kept on this device and sent later. Each
 *   carries a client id, so sending one twice saves it once.
 * - createEngine (browser only): the start beep after a random delay, par beeps, and the
 *   microphone listener that feeds the detector.
 *
 * Browser: window.ShotTimer. Node (unit tests): module.exports.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.ShotTimer = factory();
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const PENDING_KEY = "ra-drill-runs-pending-v1";
  const MAX_RUN_MS = 10 * 60 * 1000;

  function randomDelay(minMs, maxMs, random) {
    let lo = Math.max(0, Number(minMs) || 0);
    let hi = Math.max(0, Number(maxMs) || 0);
    if (hi < lo) [lo, hi] = [hi, lo];
    const r = random ? random() : Math.random();
    return Math.round(lo + (hi - lo) * r);
  }

  /** "2.5, 4" -> [2500, 4000]. Seconds, any order, blanks and junk ignored, at most 10. */
  function parseParList(text) {
    if (Array.isArray(text)) return text.filter((n) => Number.isFinite(n) && n > 0).sort((a, b) => a - b).slice(0, 10);
    return String(text || "")
      .split(/[\s,;]+/)
      .map((part) => Number(part.replace(/s$/i, "")))
      .filter((n) => Number.isFinite(n) && n > 0 && n <= 600)
      .map((n) => Math.round(n * 1000))
      .sort((a, b) => a - b)
      .filter((n, i, all) => i === 0 || n !== all[i - 1])
      .slice(0, 10);
  }

  /** 2345 -> "2.35". Null stays blank. */
  function fmt(ms) {
    if (ms == null || !Number.isFinite(Number(ms))) return "";
    return (Math.round(Number(ms) / 10) / 100).toFixed(2);
  }

  function splits(shots) {
    const out = [];
    for (let i = 1; i < shots.length; i += 1) out.push(shots[i] - shots[i - 1]);
    return out;
  }

  function hitFactor(score, ms) {
    if (score == null || score === "" || !ms) return null;
    return Math.round((Number(score) / (ms / 1000)) * 10000) / 10000;
  }

  /** Peak level (0..1) of a block of samples. */
  function peak(samples) {
    let top = 0;
    for (let i = 0; i < samples.length; i += 1) {
      const v = Math.abs(samples[i]);
      if (v > top) top = v;
    }
    return top;
  }

  /** Sensitivity 1..10 (10 hears the most) -> a loudness threshold. */
  function thresholdFor(sensitivity) {
    const s = Math.min(10, Math.max(1, Number(sensitivity) || 5));
    return Math.round((0.95 - (s - 1) * 0.09) * 100) / 100;
  }

  function createDetector(opts) {
    const options = opts || {};
    let threshold = options.threshold == null ? 0.5 : options.threshold;
    const refractory = options.refractoryMs == null ? 90 : options.refractoryMs;
    let last = -Infinity;
    let ignores = [];
    return {
      setThreshold(value) { threshold = value; },
      ignore(from, to) { ignores.push([from, to]); },
      reset() { last = -Infinity; ignores = []; },
      /** level 0..1 at time t (ms since the start beep). Returns true when this is a shot. */
      feed(level, t) {
        if (!(level >= threshold)) return false;
        if (t - last < refractory) return false;
        if (ignores.some(([from, to]) => t >= from && t <= to)) return false;
        last = t;
        return true;
      },
    };
  }

  function makeId(random) {
    const rnd = random || Math.random;
    let id = "";
    const chars = "abcdefghijklmnopqrstuvwxyz0123456789";
    for (let i = 0; i < 24; i += 1) id += chars[Math.floor(rnd() * chars.length)];
    return "run-" + id;
  }

  /** "retry" (no signal, 5xx, timeouts, locked) or "reject" (the server said no, e.g. a gun was deleted). */
  function classify(err) {
    if (!err || err.network) return "retry";
    const status = Number(err.status) || 0;
    if (!status || status >= 500 || status === 401 || status === 403 || status === 408 || status === 429) return "retry";
    return "reject";
  }

  function createPending(storage) {
    const read = () => {
      try { const list = JSON.parse(storage.getItem(PENDING_KEY) || "[]"); return Array.isArray(list) ? list : []; } catch (err) { return []; }
    };
    const write = (list) => { try { storage.setItem(PENDING_KEY, JSON.stringify(list)); } catch (err) { /* full or private mode */ } };
    return {
      list: read,
      count() { return read().length; },
      add(run) {
        const list = read().filter((item) => item.client_id !== run.client_id);
        list.push(run);
        write(list);
      },
      remove(clientId) { write(read().filter((item) => item.client_id !== clientId)); },
      /** Send every waiting run in order. send(run) -> Promise. Stops at the first one that should be retried. */
      async flush(send) {
        const sent = [];
        const dropped = [];
        for (const run of read()) {
          try {
            sent.push(await send(run));
            this.remove(run.client_id);
          } catch (err) {
            if (classify(err) === "retry") break;
            dropped.push(run);
            this.remove(run.client_id);
          }
        }
        return { sent, dropped, left: read().length };
      },
    };
  }

  /**
   * The live timer. hooks: onArmed(delayMs), onStart(), onShot(ms, list), onPar(ms), onStop(result), onMicError(err).
   * Browser only: needs an AudioContext, and getUserMedia for shot detection.
   */
  function createEngine(hooks) {
    const on = hooks || {};
    let ctx = null;
    let stream = null;
    let source = null;
    let analyser = null;
    let buffer = null;
    let poll = null;
    let timers = [];
    let scheduled = [];
    let state = "idle";
    let startAt = 0; // ctx time (s) of the start beep
    let shots = [];
    let options = {};
    const detector = createDetector();

    function audio() {
      if (!ctx) {
        const Ctx = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
        if (!Ctx) return null;
        ctx = new Ctx({ latencyHint: "interactive" });
      }
      if (ctx.state === "suspended") ctx.resume();
      return ctx;
    }
    function now() { return ctx ? (ctx.currentTime - startAt) * 1000 : 0; }
    function beep(at, seconds, freq) {
      const c = ctx;
      if (!c) return;
      const osc = c.createOscillator();
      const gain = c.createGain();
      osc.type = "square";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.0001, at);
      gain.gain.exponentialRampToValueAtTime(0.9, at + 0.005);
      gain.gain.setValueAtTime(0.9, at + seconds - 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + seconds);
      osc.connect(gain).connect(c.destination);
      osc.start(at);
      osc.stop(at + seconds + 0.02);
      scheduled.push({ osc, at });
    }
    async function openMic() {
      if (stream) return true;
      if (typeof navigator === "undefined" || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("This browser can't use the microphone here (it needs HTTPS).");
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
      source = ctx.createMediaStreamSource(stream);
      analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      buffer = new Float32Array(analyser.fftSize);
      source.connect(analyser);
      return true;
    }
    function closeMic() {
      if (source) { try { source.disconnect(); } catch (err) { /* gone */ } }
      if (stream) stream.getTracks().forEach((track) => track.stop());
      stream = null; source = null; analyser = null; buffer = null;
    }
    function clearTimers() {
      timers.forEach((id) => clearTimeout(id));
      timers = [];
      if (poll) { clearInterval(poll); poll = null; }
      // Beeps already handed to the audio clock are cut off, so a cancel stays quiet.
      const t = ctx ? ctx.currentTime : 0;
      scheduled.forEach(({ osc, at }) => { if (at > t) { try { osc.stop(); } catch (err) { /* already stopped */ } } });
      scheduled = [];
    }
    function listen() {
      if (!analyser) return;
      poll = setInterval(() => {
        if (state !== "running") return;
        analyser.getFloatTimeDomainData(buffer);
        const t = Math.round(now());
        if (detector.feed(peak(buffer), t)) addShot(t);
        if (t > MAX_RUN_MS) stop();
      }, 5);
    }
    function addShot(t) {
      shots.push(Math.max(0, t));
      if (on.onShot) on.onShot(t, shots.slice());
      if (options.autoStopAt && shots.length >= options.autoStopAt) timers.push(setTimeout(stop, 600));
    }

    async function arm(opts) {
      if (state !== "idle") return false;
      options = opts || {};
      const c = audio();
      if (!c) throw new Error("This browser can't play the start beep.");
      shots = [];
      detector.reset();
      detector.setThreshold(thresholdFor(options.sensitivity));
      if (options.mic) {
        try { await openMic(); } catch (err) { options.mic = false; if (on.onMicError) on.onMicError(err); }
      }
      const delay = randomDelay(options.minDelayMs, options.maxDelayMs);
      state = "armed";
      if (on.onArmed) on.onArmed(delay);
      startAt = c.currentTime + delay / 1000;
      const startBeep = 0.3;
      beep(startAt, startBeep, 2700);
      // Our own beeps must not count as shots.
      detector.ignore(-delay, startBeep * 1000 + 120);
      (options.parMs || []).forEach((par) => {
        beep(startAt + par / 1000, 0.15, 2000);
        detector.ignore(par - 20, par + 150 + 120);
        timers.push(setTimeout(() => { if (state === "running" && on.onPar) on.onPar(par); }, delay + par));
      });
      timers.push(setTimeout(() => {
        if (state !== "armed") return;
        state = "running";
        if (on.onStart) on.onStart();
        listen();
      }, delay));
      return true;
    }
    function stop() {
      if (state === "idle") return null;
      const wasRunning = state === "running";
      const stoppedAt = Math.round(now());
      state = "idle";
      clearTimers();
      if (!wasRunning) { if (on.onStop) on.onStop(null); return null; }
      const result = { shots: shots.slice(), stoppedAt, timeMs: shots.length ? shots[shots.length - 1] : stoppedAt };
      if (on.onStop) on.onStop(result);
      return result;
    }
    return {
      arm,
      stop,
      /** A shot tapped by hand (no microphone). */
      tap() { if (state === "running") addShot(Math.round(now())); },
      state() { return state; },
      elapsed() { return state === "running" ? Math.max(0, now()) : 0; },
      micOn() { return !!stream; },
      /** A level meter for the sensitivity setting (0..1), only while listening. */
      level() { if (!analyser) return 0; analyser.getFloatTimeDomainData(buffer); return peak(buffer); },
      async testMic() { audio(); await openMic(); return true; },
      close() { stop(); closeMic(); if (ctx) { try { ctx.close(); } catch (err) { /* gone */ } ctx = null; } },
    };
  }

  return { PENDING_KEY, randomDelay, parseParList, fmt, splits, hitFactor, peak, thresholdFor, createDetector, makeId, classify, createPending, createEngine };
});
