type AudioPreferences = { sound: boolean; music: boolean; notifications: boolean };
const defaults: AudioPreferences = { sound: true, music: true, notifications: true };
let audio: AudioContext | undefined;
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

const menuStepMs = 285;
const menuChords = [
  [110, 261.63, 329.63, 392],
  [87.31, 220, 261.63, 329.63],
  [130.81, 261.63, 329.63, 392],
  [98, 196, 293.66, 440],
];
const menuMelody = [
  659.25, 0, 523.25, 587.33, 659.25, 0, 440, 0,
  523.25, 0, 440, 392, 440, 0, 329.63, 0,
  523.25, 659.25, 0, 783.99, 659.25, 0, 523.25, 0,
  587.33, 0, 493.88, 440, 392, 0, 493.88, 0,
];
const loadingNotes = [164.81, 246.94, 329.63, 392, 174.61, 261.63, 349.23, 415.30];

function playMenuStep(index: number) {
  const pulse = index % 8;
  const [bass, ...chord] = menuChords[Math.floor(index / 8) % menuChords.length];
  if (pulse === 0) {
    chord.forEach(hz => playTone(hz, .013, 1.9, 0, true));
    playTone(bass, .055, .53, 0, true);
  }
  if (pulse === 3 || pulse === 6) playTone(bass * 2, .024, .17, 0, true);
  const note = menuMelody[index % menuMelody.length];
  if (note) {
    playTone(note, .026, .32);
    playTone(note * 2, .006, .19, .035, true);
  }
}

function scheduleMusic() {
  if (sequence) clearInterval(sequence);
  sequence = undefined;
  if (!mood || !audio || !readAudioPreferences().music) return;
  const playingMood = mood;
  const beat = () => {
    const index = step++;
    if (playingMood === "menu") playMenuStep(index);
    else {
      const note = loadingNotes[index % loadingNotes.length];
      playTone(note, .028, .65);
      if (index % 4 === 0) playTone(note / 2, .039, 1.15, 0, true);
    }
  };
  beat();
  sequence = setInterval(beat, playingMood === "menu" ? menuStepMs : 325);
}

export async function unlockArenaAudio() {
  try {
    audio ??= new AudioContext();
    if (audio.state === "suspended") await audio.resume();
    if (!sequence) scheduleMusic();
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
