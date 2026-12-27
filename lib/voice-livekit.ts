import type { RemoteAudioTrack, RemoteParticipant, RemoteTrack, RemoteTrackPublication } from "livekit-client";
import type { VoiceAdapter, VoiceAdapterEvents } from "./voice-session";

/** Load the media SDK only after the player chooses to join voice. */
export async function loadVoiceAdapter(events: VoiceAdapterEvents, load = () => import("livekit-client")): Promise<VoiceAdapter> {
  const { Room, RoomEvent, Track, AudioPresets } = await load();
  // An owned audio context provides gain control on iPhone too. If Web Audio
  // cannot be created, keep the ordinary media-element playback path usable.
  let audioContext: AudioContext | undefined;
  try { if (typeof AudioContext !== "undefined") audioContext = new AudioContext(); } catch { /* use HTML audio */ }
  let room: InstanceType<typeof Room>;
  try {
    room = new Room({
    audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    publishDefaults: { audioPreset: AudioPresets.speech, dtx: true, red: true, stopMicTrackOnMute: true },
    stopLocalTrackOnUnpublish: true,
    disconnectOnPageLeave: true,
    webAudioMix: audioContext ? { audioContext } : false,
    reconnectPolicy: { nextRetryDelayInMs: context => context.retryCount < 3 ? [400, 900, 1_800][context.retryCount] : null },
    });
  } catch (error) {
    await audioContext?.close().catch(() => {});
    throw error;
  }
  const container = document.createElement("div");
  container.hidden = true;
  container.dataset.snakesVoiceAudio = "";
  document.body.appendChild(container);
  const attached = new Map<string, { track: RemoteAudioTrack; element: HTMLMediaElement; owner: string }>();
  let listening = false;
  let muted: ReadonlySet<string> = new Set();
  let volume = .7;
  let closed = false;
  let wantedMicrophone = false;

  const allowed = (id: string) => !closed && listening && !muted.has(id);
  const applyOutput = () => {
    for (const { track, owner, element } of attached.values()) {
      const enabled = allowed(owner);
      track.mediaStreamTrack.enabled = enabled;
      element.muted = Boolean(audioContext) || !enabled;
      if (!audioContext) element.volume = enabled ? volume : 0;
      track.setVolume(enabled ? volume : 0);
    }
    for (const participant of room.remoteParticipants.values()) {
      for (const publication of participant.audioTrackPublications.values()) {
        if (publication.source === Track.Source.Microphone) {
          const enabled = allowed(participant.identity);
          if (publication.isDesired !== enabled) publication.setSubscribed(enabled);
        }
      }
    }
  };
  const refresh = () => {
    if (closed) return;
    events.peers([...room.remoteParticipants.values()]
      .map(participant => ({ id: participant.identity, name: participant.name || "لاعب", speaking: participant.isSpeaking, microphone: participant.isMicrophoneEnabled }))
      .sort((a, b) => a.id.localeCompare(b.id)));
    applyOutput();
  };
  const removeTrack = (track: RemoteTrack) => {
    const item = [...attached.entries()].find(([, item]) => item.track === track);
    if (!item) return;
    item[1].track.mediaStreamTrack.enabled = false;
    item[1].track.setVolume(0);
    item[1].track.detach(item[1].element);
    item[1].element.remove();
    attached.delete(item[0]);
  };
  const subscribed = (track: RemoteTrack, publication: RemoteTrackPublication, participant: RemoteParticipant) => {
    if (closed || track.kind !== Track.Kind.Audio || publication.source !== Track.Source.Microphone) {
      publication.setSubscribed(false);
      return;
    }
    const audio = track as RemoteAudioTrack;
    // Keep an arriving track silent until the current global and individual
    // listening preferences have been applied. This also covers late joins.
    audio.mediaStreamTrack.enabled = false;
    audio.setVolume(0);
    const element = document.createElement("audio");
    element.muted = true;
    element.volume = 0;
    element.autoplay = true;
    element.setAttribute("playsinline", "");
    audio.attach(element);
    container.appendChild(element);
    attached.set(publication.trackSid, { track: audio, element, owner: participant.identity });
    applyOutput();
    refresh();
  };
  const stopMicrophone = () => {
    wantedMicrophone = false;
    for (const publication of room.localParticipant.audioTrackPublications.values()) {
      if (publication.track) {
        publication.track.mediaStreamTrack.enabled = false;
        publication.track.mediaStreamTrack.stop();
      }
    }
  };
  const detached = (track: RemoteTrack) => { removeTrack(track); refresh(); };
  const playback = (playing: boolean) => { if (!closed) events.playback(playing); };
  const reconnecting = () => { if (!closed) events.reconnecting(true); };
  const reconnected = () => { if (!closed) { events.reconnecting(false); refresh(); } };
  const disconnected = () => {
    stopMicrophone();
    for (const item of [...attached.values()]) removeTrack(item.track);
    if (!closed) events.disconnected();
  };
  const deviceError = (error: Error) => { if (!closed) events.deviceError(error); };
  room.on(RoomEvent.LocalTrackPublished, publication => {
    if (closed || !wantedMicrophone) {
      publication.track?.mediaStreamTrack.stop();
      void publication.track?.mute();
    }
  });
  room.on(RoomEvent.TrackSubscribed, subscribed);
  room.on(RoomEvent.TrackUnsubscribed, detached);
  room.on(RoomEvent.TrackPublished, refresh);
  room.on(RoomEvent.TrackUnpublished, refresh);
  room.on(RoomEvent.ParticipantConnected, refresh);
  room.on(RoomEvent.ParticipantDisconnected, refresh);
  room.on(RoomEvent.ActiveSpeakersChanged, refresh);
  room.on(RoomEvent.TrackMuted, refresh);
  room.on(RoomEvent.TrackUnmuted, refresh);
  room.on(RoomEvent.AudioPlaybackStatusChanged, playback);
  room.on(RoomEvent.Reconnecting, reconnecting);
  room.on(RoomEvent.Reconnected, reconnected);
  room.on(RoomEvent.Disconnected, disconnected);
  room.on(RoomEvent.MediaDevicesError, deviceError);

  return {
    async connect(token) {
      await room.connect(token.url, token.token, {
        autoSubscribe: false,
        peerConnectionTimeout: 10_000,
        maxRetries: 1,
        ...(token.ice_servers?.length ? { rtcConfig: { iceServers: token.ice_servers } } : {}),
      });
      refresh();
    },
    async microphone(enabled) {
      if (closed) return;
      wantedMicrophone = enabled;
      await room.localParticipant.setMicrophoneEnabled(enabled);
      if (closed || !wantedMicrophone) {
        stopMicrophone();
        await room.localParticipant.setMicrophoneEnabled(false).catch(() => {});
      }
    },
    output(nextListening, nextMuted, nextVolume) {
      listening = nextListening;
      muted = nextMuted;
      volume = nextVolume;
      applyOutput();
    },
    async unlockAudio() {
      if (closed) return false;
      await room.startAudio();
      return room.canPlaybackAudio;
    },
    stopMicrophone,
    async close() {
      if (closed) return;
      closed = true;
      listening = false;
      applyOutput();
      stopMicrophone();
      for (const item of [...attached.values()]) removeTrack(item.track);
      container.remove();
      try { await room.dispose(); } finally { await audioContext?.close().catch(() => {}); }
    },
  };
}
