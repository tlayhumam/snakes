import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import ts from "typescript";

async function load(path) {
  const source = await readFile(new URL(path, import.meta.url), "utf8");
  const javascript = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  return import("data:text/javascript;base64," + Buffer.from(javascript).toString("base64"));
}
const { VoiceSession } = await load("../lib/voice-session.ts");
const { loadVoiceAdapter } = await load("../lib/voice-livekit.ts");
const binding = { round_id: "round-one", participant_id: "human-one" };
const token = { ...binding, url: "wss://voice.example.invalid", token: "fixture-token", room_name: "fixture-round", expires_in_seconds: 30 };
const defer = () => { let resolve, reject; const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; }); return { promise, resolve, reject }; };
const flush = () => new Promise(resolve => setImmediate(resolve));

function fixture(overrides = {}) {
  const calls = { token: [], connect: [], microphone: [], output: [], close: 0, stop: 0, leave: [] };
  let events;
  const adapter = {
    connect: async value => { calls.connect.push(value); },
    microphone: async enabled => { calls.microphone.push(enabled); },
    output: (listening, muted, volume) => calls.output.push({ listening, muted: [...muted], volume }),
    unlockAudio: async () => true,
    stopMicrophone: () => { calls.stop += 1; },
    close: async () => { calls.close += 1; },
    ...overrides.adapter,
  };
  const session = new VoiceSession(binding, {
    token: async (seat, signal) => { calls.token.push({ seat, signal }); return overrides.token ? overrides.token(seat, signal) : token; },
    adapter: async handlers => { events = handlers; return overrides.createAdapter ? overrides.createAdapter(handlers, adapter) : adapter; },
    leave: async seat => { calls.leave.push(seat); if (overrides.leave) await overrides.leave(); },
  });
  return { session, calls, adapter, events: () => events };
}

test("voice joins only on request, starts listen-only and never captures a microphone automatically", async () => {
  const { session, calls, events } = fixture();
  assert.equal(session.getSnapshot().status, "idle");
  assert.equal(calls.token.length, 0);
  await Promise.all([session.join(), session.join()]);
  assert.equal(calls.token.length, 1);
  assert.deepEqual(calls.token[0].seat, binding);
  assert.equal(session.getSnapshot().status, "connected");
  assert.equal(session.getSnapshot().listening, true);
  assert.equal(session.getSnapshot().microphone, false);
  assert.deepEqual(calls.microphone, []);
  events().peers([{ id: "other", name: "Other", speaking: true, microphone: true }]);
  assert.equal(session.getSnapshot().peers[0].speaking, true);
  session.dispose();
  await flush();
  assert.equal(calls.close, 1);
  assert.deepEqual(calls.leave, [binding]);
});

test("leaving during a token request aborts it and a late response never creates a transport", async () => {
  const result = defer();
  let created = 0;
  const { session, calls } = fixture({ token: () => result.promise, createAdapter: async (_, adapter) => { created += 1; return adapter; } });
  const joining = session.join();
  await flush();
  session.dispose();
  assert.equal(calls.token[0].signal.aborted, true);
  result.resolve(token);
  await joining;
  assert.equal(created, 0);
  assert.equal(calls.connect.length, 0);
});

test("stale SDK construction and connection results close their own transport without reviving voice", async () => {
  const construction = defer();
  const first = fixture({ createAdapter: () => construction.promise });
  const joining = first.session.join();
  await flush();
  first.session.dispose();
  construction.resolve(first.adapter);
  await joining;
  assert.equal(first.calls.connect.length, 0);
  assert.equal(first.calls.close, 1);

  const connection = defer();
  const second = fixture({ adapter: { connect: () => connection.promise } });
  const connecting = second.session.join();
  await flush();
  second.session.dispose();
  connection.resolve();
  await connecting;
  assert(second.calls.close >= 1);
  assert(second.calls.stop >= 1);
  assert.notEqual(second.session.getSnapshot().status, "connected");
});

test("microphone permission denial keeps listening and game-independent connection available", async () => {
  const { session } = fixture({ adapter: { microphone: async enabled => { if (enabled) throw { name: "NotAllowedError" }; } } });
  await session.join();
  await session.setMicrophone(true);
  const value = session.getSnapshot();
  assert.equal(value.status, "connected");
  assert.equal(value.listening, true);
  assert.equal(value.microphone, false);
  assert.equal(value.microphonePending, false);
  assert(value.error.includes("اسمح باستخدام الميكروفون"));
  session.dispose();
});

test("a held microphone released during permission acquisition cannot remain enabled afterwards", async () => {
  const permission = defer();
  const mic = [];
  const { session, calls } = fixture({ adapter: { microphone: async enabled => { mic.push(enabled); if (enabled) await permission.promise; } } });
  await session.join();
  const pressing = session.setMicrophone(true);
  await flush();
  const stops = calls.stop;
  const releasing = session.setMicrophone(false);
  assert(calls.stop > stops, "capture must stop immediately, without awaiting the permission prompt");
  permission.resolve();
  await Promise.all([pressing, releasing]);
  assert.equal(session.getSnapshot().microphone, false);
  assert.equal(session.getSnapshot().microphonePending, false);
  assert.equal(mic.at(-1), false);
  session.dispose();
});

test("rapid release and re-press serialise cleanup before the latest microphone intent", async () => {
  const permission = defer();
  const mic = [];
  let first = true;
  const { session } = fixture({ adapter: { microphone: async enabled => { mic.push(enabled); if (enabled && first) { first = false; await permission.promise; } } } });
  await session.join();
  const oldPress = session.setMicrophone(true);
  await flush();
  const release = session.setMicrophone(false);
  const latestPress = session.setMicrophone(true);
  permission.resolve();
  await Promise.all([oldPress, release, latestPress]);
  assert.equal(session.getSnapshot().microphone, true);
  assert.equal(mic.at(-1), true);
  session.dispose();
});

test("mic permission completing after departure stops the old capture without publishing a new UI state", async () => {
  const permission = defer();
  const mic = [];
  const { session, calls } = fixture({ adapter: { microphone: async enabled => { mic.push(enabled); if (enabled) await permission.promise; } } });
  await session.join();
  const pressing = session.setMicrophone(true);
  await flush();
  session.dispose();
  const stopCount = calls.stop;
  permission.resolve();
  await pressing;
  assert(calls.stop > stopCount);
  assert.equal(mic.at(-1), false);
  assert.equal(session.getSnapshot().microphone, false);
});

test("listening preference and individual mute apply again when another player publishes or joins", async () => {
  const { session, calls, events } = fixture();
  await session.join();
  events().peers([{ id: "other", name: "Other", speaking: false, microphone: true }]);
  session.toggleMuted("other");
  await session.setListening(false);
  events().peers([{ id: "other", name: "Other", speaking: true, microphone: true }, { id: "new", name: "New", speaking: true, microphone: true }]);
  assert.deepEqual(calls.output.at(-1), { listening: false, muted: ["other"], volume: .7 });
  await session.setListening(true);
  session.setVolume(.25);
  assert.deepEqual(calls.output.at(-1), { listening: true, muted: ["other"], volume: .25 });
  session.toggleMuted("unknown-person");
  assert.deepEqual(session.getSnapshot().muted, ["other"]);
  session.dispose();
});

test("React effect cleanup and replay creates a fresh safe lifecycle, and old callbacks are ignored", async () => {
  const { session, events, calls } = fixture();
  session.activate();
  session.dispose();
  session.activate();
  await session.join();
  const old = events();
  await session.leave();
  await session.join();
  old.disconnected();
  old.peers([{ id: "stale", name: "Stale", speaking: true, microphone: true }]);
  assert.equal(session.getSnapshot().status, "connected");
  assert.deepEqual(session.getSnapshot().peers, []);
  assert.equal(calls.connect.length, 2);
  assert.equal(session.getSnapshot().microphone, false);
  session.dispose();
});

function sdkFixture() {
  const roomRef = { value: null };
  const elements = [];
  const document = { body: { appendChild: element => { elements.push(element); } }, createElement: tag => ({ tag, hidden: false, dataset: {}, children: [], appendChild(child) { this.children.push(child); }, remove() { this.removed = true; }, setAttribute() {} }) };
  const names = ["TrackSubscribed", "TrackUnsubscribed", "TrackPublished", "TrackUnpublished", "ParticipantConnected", "ParticipantDisconnected", "ActiveSpeakersChanged", "TrackMuted", "TrackUnmuted", "AudioPlaybackStatusChanged", "Reconnecting", "Reconnected", "Disconnected", "MediaDevicesError", "LocalTrackPublished"];
  class Room {
    constructor(options) {
      roomRef.value = this; this.options = options; this.handlers = new Map(); this.remoteParticipants = new Map(); this.localParticipant = { audioTrackPublications: new Map(), setMicrophoneEnabled: async () => {} }; this.canPlaybackAudio = true;
    }
    on(name, fn) { this.handlers.set(name, fn); return this; }
    emit(name, ...args) { this.handlers.get(name)?.(...args); }
    async connect(url, token, options) { this.connection = { url, token, options }; }
    async startAudio() {}
    async dispose() { this.disposed = true; }
  }
  const sdk = { Room, RoomEvent: Object.fromEntries(names.map(name => [name, name])), Track: { Kind: { Audio: "audio" }, Source: { Microphone: "microphone" } }, AudioPresets: { speech: { maxBitrate: 20_000 } } };
  const addPeer = id => {
    const publication = { trackSid: "track-" + id, source: "microphone", isDesired: false, calls: [], setSubscribed(value) { this.isDesired = value; this.calls.push(value); } };
    const peer = { identity: id, name: id, isSpeaking: false, isMicrophoneEnabled: true, audioTrackPublications: new Map([[publication.trackSid, publication]]) };
    const track = { kind: "audio", mediaStreamTrack: { enabled: true }, volumes: [], setVolume(value) { this.volumes.push(value); }, attach(element) { this.element = element; }, detach() {} };
    roomRef.value.remoteParticipants.set(id, peer);
    roomRef.value.emit("TrackPublished", publication, peer);
    return { peer, track, publication, subscribe() { roomRef.value.emit("TrackSubscribed", track, publication, peer); } };
  };
  return { document, elements, sdk, room: () => roomRef.value, addPeer };
}
const handlers = () => ({ peers() {}, reconnecting() {}, disconnected() {}, playback() {}, deviceError() {} });

test("real SDK adapter subscription and media output stay silent for both existing and newly arriving tracks when listening is off", async () => {
  const fixture = sdkFixture();
  const previous = globalThis.document;
  globalThis.document = fixture.document;
  try {
    const adapter = await loadVoiceAdapter(handlers(), async () => fixture.sdk);
    await adapter.connect(token);
    assert.equal(fixture.room().connection.options.autoSubscribe, false);
    const first = fixture.addPeer("first");
    adapter.output(true, new Set(), .7);
    first.subscribe();
    assert.equal(first.track.mediaStreamTrack.enabled, true);
    assert.equal(first.track.volumes.at(-1), .7);
    assert.equal(first.track.element.muted, false, "HTML audio fallback must actually be audible");
    adapter.output(false, new Set(), .7);
    const late = fixture.addPeer("late");
    late.subscribe();
    assert.equal(first.track.mediaStreamTrack.enabled, false);
    assert.equal(first.track.element.muted, true);
    assert.equal(late.track.mediaStreamTrack.enabled, false);
    assert.equal(late.track.element.muted, true);
    assert.equal(late.track.volumes.at(-1), 0);
    assert.equal(late.publication.isDesired, false);
    adapter.output(true, new Set(["first"]), .4);
    assert.equal(first.track.mediaStreamTrack.enabled, false);
    assert.equal(late.track.mediaStreamTrack.enabled, true);
    assert.equal(late.track.volumes.at(-1), .4);
    assert.equal(late.track.element.muted, false);
    await adapter.close();
    assert.equal(fixture.room().disposed, true);
    assert.equal(late.track.mediaStreamTrack.enabled, false);
    assert(fixture.elements[0].removed);
  } finally { globalThis.document = previous; }
});

test("late local SDK publication after room disposal has its microphone track stopped", async () => {
  const fixture = sdkFixture();
  const previous = globalThis.document;
  globalThis.document = fixture.document;
  try {
    const adapter = await loadVoiceAdapter(handlers(), async () => fixture.sdk);
    const permission = defer();
    let stops = 0;
    fixture.room().localParticipant.setMicrophoneEnabled = async enabled => { if (enabled) await permission.promise; };
    const enable = adapter.microphone(true);
    await adapter.close();
    const track = { mediaStreamTrack: { stop: () => { stops += 1; } }, mute: async () => {} };
    fixture.room().localParticipant.audioTrackPublications.set("late", { track });
    fixture.room().emit("LocalTrackPublished", { track });
    permission.resolve();
    await enable;
    assert(stops >= 1);
    assert.equal(track.mediaStreamTrack.enabled, false);
  } finally { globalThis.document = previous; }
});
