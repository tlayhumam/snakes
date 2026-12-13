export type ArenaPreferences = {
  joystickScale: number;
  hudOpacity: number;
  showPickups: boolean;
  showNames: boolean;
  autoRotate: boolean;
};

const defaults: ArenaPreferences = {
  joystickScale: 100,
  hudOpacity: 100,
  showPickups: true,
  showNames: true,
  autoRotate: true,
};

function percent(value: unknown, min: number, max: number, fallback: number) {
  return typeof value === "number" && Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : fallback;
}

export function readArenaPreferences(): ArenaPreferences {
  try {
    const saved = JSON.parse(localStorage.getItem("snickz-arena-preferences") || "{}");
    return {
      joystickScale: percent(saved.joystickScale, 80, 125, defaults.joystickScale),
      hudOpacity: percent(saved.hudOpacity, 60, 100, defaults.hudOpacity),
      showPickups: saved.showPickups !== false,
      showNames: saved.showNames !== false,
      autoRotate: saved.autoRotate !== false,
    };
  } catch {
    return { ...defaults };
  }
}

export function saveArenaPreferences(value: ArenaPreferences) {
  localStorage.setItem("snickz-arena-preferences", JSON.stringify(value));
}
