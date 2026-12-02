const preferenceKey = "snakes-vibration";
const crashPulseMs = 70;

export function isCrashVibrationEnabled() {
  try {
    return window.localStorage.getItem(preferenceKey) !== "off";
  } catch {
    return true;
  }
}

export function saveCrashVibration(enabled: boolean) {
  try {
    window.localStorage.setItem(preferenceKey, enabled ? "on" : "off");
  } catch {
    // The setting can still be changed for the current page if storage is unavailable.
  }
}

export function vibrateOnCrash() {
  if (typeof navigator.vibrate !== "function" || document.hidden) return;
  if (navigator.userActivation?.hasBeenActive === false || !isCrashVibrationEnabled()) return;

  navigator.vibrate(crashPulseMs);
}
