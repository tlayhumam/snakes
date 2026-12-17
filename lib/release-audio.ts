type AudioPreferences = { sound: boolean; music: boolean; notifications: boolean };
const defaults: AudioPreferences = { sound: true, music: true, notifications: true };
let audio: AudioContext | undefined;
let menuMusic: HTMLAudioElement | undefined;
let sequence: ReturnType<typeof setInterval> | undefined;
let mood: "menu" | "loading" | null = null;
let step = 0;

export function readAudioPreferences(): AudioPreferences {
  try {
    const saved = JSON.parse(localStorage.getItem("snickz-audio") || "{}");
    return {
      sound: typeof saved.sound === "boolean" ? saved.sound : defaults.sound,
      music: typeof saved.music === "boolean" ? saved.music : defaults.music,
      notifications: typeof saved.notifications === "boolean" ? saved.notifications : defaults.notifications,
    };
  } catch {
    return defaults;
  }
}

export function saveAudioPreferences(value: AudioPreferences) {
  try { localStorage.setItem("snickz-audio", JSON.stringify(value)); } catch {}
  scheduleMusic();
}

function playTone(hz: number, volume: number, duration: number, offset = 0, bass = false) {
  if (!audio || audio.state !== "running" || document.hidden) return;
  const oscillator = audio.createOscillator();
  const gain = audio.createGain();
  const start = audio.currentTime + offset;
  oscillator.type = bass ? "sine" : "triangle";
  oscillator.frequency.value = hz;
  gain.gain.setValueAtTime(.0001, start);
  gain.gain.exponentialRampToValueAtTime(volume, start + .025);
  gain.gain.exponentialRampToValueAtTime(.0001, start + duration);
  oscillator.connect(gain).connect(audio.destination);
  oscillator.start(start);
  oscillator.stop(start + duration + .01);
}

const loadingNotes = [164.81, 246.94, 329.63, 392, 174.61, 261.63, 349.23, 415.30];

function syncMenuMusic() {
  if (mood !== "menu" || !audio || !readAudioPreferences().music || document.hidden) {
    menuMusic?.pause();
    return;
  }

  if (!menuMusic) {
    const track = new Audio();
    track.preload = "none";
    track.loop = true;
    // The encoded level applies equally on desktop and mobile.
    track.src = "/snickz-lobby-music.mp3?v=3";
    menuMusic = track;
    document.addEventListener("visibilitychange", syncMenuMusic);
    window.addEventListener("pagehide", () => track.pause());
    window.addEventListener("pageshow", syncMenuMusic);
  }

  if (menuMusic.paused) void menuMusic.play().catch(() => undefined);
}

function scheduleMusic() {
  if (sequence) clearInterval(sequence);
  sequence = undefined;
  syncMenuMusic();
  if (mood !== "loading" || !audio || !readAudioPreferences().music) return;
  const beat = () => {
    const index = step++;
    const note = loadingNotes[index % loadingNotes.length];
    playTone(note, .028, .65);
    if (index % 4 === 0) playTone(note / 2, .039, 1.15, 0, true);
  };
  beat();
  sequence = setInterval(beat, 325);
}

export async function unlockArenaAudio() {
  try {
    audio ??= new AudioContext();
    // Start playback inside the gesture, before waiting for the audio context.
    if (mood === "menu") syncMenuMusic();
    if (audio.state === "suspended") await audio.resume();
    if (!sequence && mood !== "menu") scheduleMusic();
  } catch {
    // Audio is optional when the browser blocks it.
  }
}

export function setArenaMusic(next: typeof mood) {
  if (mood === next) return;
  mood = next;
  step = 0;
  scheduleMusic();
}

export function arenaSound(effect: "tap" | "start" | "kill" | "crash" | "win") {
  if (!readAudioPreferences().sound) return;
  const notes = { tap: [440], start: [330, 440, 660], kill: [440, 620], crash: [220, 110], win: [330, 440, 550, 660] }[effect];
  notes.forEach((note, i) => playTone(note, .08, .19, i * .075));
}
