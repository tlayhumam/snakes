export type VoiceBinding = { round_id: string; participant_id: string };
export type VoicePeer = { id: string; name: string; speaking: boolean; microphone: boolean };
export type VoiceToken = VoiceBinding & {
  url: string;
  token: string;
  room_name: string;
  expires_in_seconds: number;
  ice_servers?: RTCIceServer[];
};
export type VoiceSnapshot = {
  status: "idle" | "joining" | "connected" | "reconnecting" | "error";
  microphone: boolean;
  microphonePending: boolean;
  listening: boolean;
  playbackBlocked: boolean;
  volume: number;
  peers: VoicePeer[];
  muted: string[];
  error: string;
};
export type VoiceAdapterEvents = {
  peers: (peers: VoicePeer[]) => void;
  reconnecting: (reconnecting: boolean) => void;
  disconnected: () => void;
  playback: (allowed: boolean) => void;
  deviceError: (error: unknown) => void;
};
export type VoiceAdapter = {
  connect: (token: VoiceToken) => Promise<void>;
  microphone: (enabled: boolean) => Promise<void>;
  output: (listening: boolean, muted: ReadonlySet<string>, volume: number) => void;
  unlockAudio: () => Promise<boolean>;
  stopMicrophone: () => void;
  close: () => Promise<void>;
};
type Dependencies = {
  token: (binding: VoiceBinding, signal: AbortSignal) => Promise<VoiceToken>;
  adapter: (events: VoiceAdapterEvents) => Promise<VoiceAdapter>;
  leave: (binding: VoiceBinding) => Promise<unknown>;
};

export const initialVoiceSnapshot: VoiceSnapshot = {
  status: "idle", microphone: false, microphonePending: false, listening: false,
  playbackBlocked: false, volume: .7, peers: [], muted: [], error: "",
};

export function voiceError(error: unknown, fallback = "تعذّر الاتصال بالصوت. يمكنك متابعة اللعب والمحاولة مجدداً.") {
  const name = error && typeof error === "object" && "name" in error ? error.name : "";
  if (name === "NotAllowedError" || name === "PermissionDeniedError") return "اسمح باستخدام الميكروفون من إعدادات المتصفح ثم حاول مجدداً. يمكنك الاستماع دون تشغيله.";
  if (name === "NotFoundError" || name === "DevicesNotFoundError") return "لم يُعثر على ميكروفون. يمكنك الاستماع إلى اللاعبين.";
  if (name === "NotReadableError" || name === "TrackStartError") return "الميكروفون مشغول أو غير متاح. أغلق التطبيق الذي يستخدمه ثم حاول مجدداً.";
  const message = error && typeof error === "object" && "message" in error ? error.message : null;
  return typeof message === "string" && /[\u0600-\u06ff]/.test(message) ? message : fallback;
}

/** A voice connection belongs to one game seat. No game state is changed here. */
export class VoiceSession {
  private snapshot = initialVoiceSnapshot;
  private listeners = new Set<() => void>();
  private adapter: VoiceAdapter | null = null;
  private generation = 0;
  private microphoneIntent = 0;
  private wantedMicrophone = false;
  private disposed = false;
  private admitted = false;
  private request: AbortController | null = null;
  private joining: Promise<void> | null = null;
  private microphoneQueue: Promise<void> = Promise.resolve();
  private closing: Promise<unknown> = Promise.resolve();

  constructor(readonly binding: VoiceBinding, private readonly dependencies: Dependencies) {}

  // React may replay effect setup/cleanup before any interaction. A fresh
  // lifecycle retains no transport or microphone from the previous generation.
  activate() {
    if (!this.disposed) return;
    this.disposed = false;
    this.snapshot = { ...initialVoiceSnapshot, peers: [], muted: [] };
    this.listeners.forEach(listener => listener());
  }

  getSnapshot = () => this.snapshot;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private update(patch: Partial<VoiceSnapshot>) {
    if (this.disposed) return;
    this.snapshot = { ...this.snapshot, ...patch };
    this.listeners.forEach(listener => listener());
  }

  private valid(generation: number) { return !this.disposed && this.generation === generation; }
  private output() { this.adapter?.output(this.snapshot.listening, new Set(this.snapshot.muted), this.snapshot.volume); }

  join(): Promise<void> {
    if (this.disposed || this.snapshot.status === "connected" || this.snapshot.status === "reconnecting") return Promise.resolve();
    if (this.joining) return this.joining;
    if (this.adapter) {
      const previous = this.adapter;
      this.adapter = null;
      previous.stopMicrophone();
      this.closing = previous.close().catch(() => {});
    }
    const generation = ++this.generation;
    const request = this.request = new AbortController();
    this.update({ status: "joining", microphone: false, microphonePending: false, error: "" });
    const operation = this.connect(generation, request);
    this.joining = operation;
    void operation.finally(() => { if (this.joining === operation) this.joining = null; });
    return operation;
  }

  private async connect(generation: number, request: AbortController) {
    let adapter: VoiceAdapter | null = null;
    try {
      await this.closing;
      if (!this.valid(generation)) return;
      const token = await this.dependencies.token(this.binding, request.signal);
      this.admitted = true;
      if (!this.valid(generation)) return;
      adapter = await this.dependencies.adapter({
        peers: peers => {
          if (!this.valid(generation)) return;
          const previous = this.snapshot.peers;
          if (peers.length !== previous.length || peers.some((peer, i) => {
            const old = previous[i];
            return peer.id !== old?.id || peer.name !== old.name || peer.speaking !== old.speaking || peer.microphone !== old.microphone;
          })) this.update({ peers });
          this.output();
        },
        reconnecting: reconnecting => {
          if (this.valid(generation)) this.update({ status: reconnecting ? "reconnecting" : "connected" });
        },
        disconnected: () => {
          if (!this.valid(generation)) return;
          this.wantedMicrophone = false;
          adapter?.stopMicrophone();
          this.update({ status: "error", microphone: false, microphonePending: false, listening: false, peers: [], error: "انتهى الاتصال الصوتي. اضغط للانضمام مجدداً إذا كنت ما زلت في الجولة." });
        },
        playback: allowed => { if (this.valid(generation)) this.update({ playbackBlocked: !allowed }); },
        deviceError: error => {
          if (!this.valid(generation)) return;
          this.wantedMicrophone = false;
          adapter?.stopMicrophone();
          this.update({ microphone: false, microphonePending: false, error: voiceError(error) });
        },
      });
      if (!this.valid(generation)) return;
      this.adapter = adapter;
      // Start with listening only. Joining never asks for microphone access.
      this.update({ listening: true });
      this.output();
      void adapter.unlockAudio().then(allowed => {
        if (this.valid(generation)) this.update({ playbackBlocked: !allowed });
      }).catch(() => { if (this.valid(generation)) this.update({ playbackBlocked: true }); });
      await adapter.connect(token);
      if (!this.valid(generation)) return;
      this.output();
      this.update({ status: "connected", error: "" });
      const allowed = await adapter.unlockAudio().catch(() => false);
      if (this.valid(generation)) this.update({ playbackBlocked: !allowed });
    } catch (error) {
      if (this.valid(generation)) {
        this.adapter = null;
        adapter?.stopMicrophone();
        await adapter?.close().catch(() => {});
        this.update({ status: "error", microphone: false, microphonePending: false, listening: false, peers: [], error: voiceError(error) });
      }
    } finally {
      if (!this.valid(generation)) {
        adapter?.stopMicrophone();
        await adapter?.close().catch(() => {});
      }
      if (this.request === request) this.request = null;
    }
  }

  setMicrophone(enabled: boolean): Promise<void> {
    if (this.disposed) return Promise.resolve();
    this.wantedMicrophone = enabled;
    const intent = ++this.microphoneIntent;
    const generation = this.generation;
    const adapter = this.adapter;
    if (!enabled) {
      adapter?.stopMicrophone();
      this.update({ microphone: false, microphonePending: false });
    } else {
      if (!adapter || this.snapshot.status !== "connected") return Promise.resolve();
      this.update({ microphonePending: true, error: "" });
    }
    // Serialise publish/mute operations. A late permission result from an old
    // press must finish its cleanup before a newer press can publish again.
    const operation = this.microphoneQueue.then(async () => {
      if (!adapter || !this.valid(generation)) return;
      if (enabled && intent !== this.microphoneIntent) return;
      try {
        await adapter.microphone(enabled);
        if (!enabled) return;
        if (!this.valid(generation) || intent !== this.microphoneIntent || !this.wantedMicrophone) {
          adapter.stopMicrophone();
          await adapter.microphone(false).catch(() => {});
          return;
        }
        this.update({ microphone: true, microphonePending: false });
      } catch (error) {
        adapter.stopMicrophone();
        if (this.valid(generation) && intent === this.microphoneIntent) {
          this.wantedMicrophone = false;
          this.update({ microphone: false, microphonePending: false, error: voiceError(error) });
        }
      }
    });
    this.microphoneQueue = operation.catch(() => {});
    return operation;
  }

  async setListening(listening: boolean) {
    if (this.disposed) return;
    this.update({ listening, error: "" });
    this.output();
    if (listening && this.adapter) {
      const generation = this.generation;
      const allowed = await this.adapter.unlockAudio().catch(() => false);
      if (this.valid(generation)) this.update({ playbackBlocked: !allowed });
    }
  }

  setVolume(volume: number) {
    if (!Number.isFinite(volume)) return;
    this.update({ volume: Math.max(0, Math.min(1, volume)) });
    this.output();
  }

  toggleMuted(id: string) {
    if (!this.snapshot.peers.some(peer => peer.id === id)) return;
    const muted = new Set(this.snapshot.muted);
    if (muted.has(id)) muted.delete(id); else muted.add(id);
    this.update({ muted: [...muted] });
    this.output();
  }

  private close() {
    ++this.generation;
    ++this.microphoneIntent;
    this.wantedMicrophone = false;
    this.request?.abort();
    this.request = null;
    this.joining = null;
    const adapter = this.adapter;
    this.adapter = null;
    adapter?.stopMicrophone();
    const admitted = this.admitted;
    this.admitted = false;
    this.closing = Promise.allSettled([
      adapter?.close(),
      admitted ? this.dependencies.leave(this.binding) : undefined,
    ]);
    return this.closing;
  }

  leave() {
    const closing = this.close();
    this.update({ status: "idle", microphone: false, microphonePending: false, listening: false, playbackBlocked: false, peers: [], error: "" });
    return closing;
  }

  dispose() {
    this.disposed = true;
    this.close();
    this.listeners.clear();
  }
}
