export const designColumns = 24;
export const designRows = 12;

const red = "ce2735";
const white = "ffffff";
const black = "15151a";
const green = "078b51";
const gold = "e8b943";

type FlagPoint = (x: number, y: number) => string;

const stripe = (y: number, top: string, middle: string, bottom: string) =>
  y < 4 ? top : y < 8 ? middle : bottom;

function star(centerX: number, centerY: number, radius: number, tips = 5) {
  const points = Array.from({ length: 2 * tips }, (_, index) => {
    const angle = index * Math.PI / tips - Math.PI / 2;
    const r = index % 2 ? .46 * radius : radius;
    return [centerX + Math.cos(angle) * r, centerY + Math.sin(angle) * r];
  });
  return (x: number, y: number) => {
    let inside = false;
    for (let i = 0, j = points.length - 1; i < points.length; j = i++) {
      const [ax, ay] = points[i];
      const [bx, by] = points[j];
      if ((ay > y) !== (by > y) && x < (bx - ax) * (y - ay) / (by - ay) + ax) inside = !inside;
    }
    return inside;
  };
}

const syrianStars = [6.5, 12, 17.5].map(x => star(x, 6, 2.25));
const jordanianStar = star(3.5, 6, 2.15, 7);
const moroccanStar = star(12, 6, 3.9);
const crescentStar = star(14.5, 6, 2.4);
const inCircle = (x: number, y: number, centerX: number, centerY: number, radius: number) =>
  (x - centerX) ** 2 + (y - centerY) ** 2 <= radius ** 2;
const crescent = (x: number, y: number) => inCircle(x, y, 10.1, 6, 4) && !inCircle(x, y, 11.6, 5.7, 3.3);

function mark(x: number, y: number, left: number, top: number, pixels: string[]) {
  return pixels[Math.floor(y - top)]?.[Math.floor(x - left)] === "#";
}

const iraqiMark = ["....#....#...#", ".##.#..#.#.#.#", "###.##.#######"];
const saudiMark = [".....#..#.#...#", "##.#.#..#.#.#.#", ".#####.###.####", "...............", ".#############."];

// Keep the national colors and motifs recognizable at the small size of a snake segment.
const flags = {
  SY: { name: "سوريا", primary: "#078b51", secondary: "#ce2735", paint: (x, y) => syrianStars.some(mark => mark(x, y)) ? red : stripe(y, green, white, black) },
  IQ: { name: "العراق", primary: "#ce2735", secondary: "#078b51", paint: (x, y) => mark(x, y, 5, 4, iraqiMark) ? green : stripe(y, red, white, black) },
  PS: { name: "فلسطين", primary: "#078b51", secondary: "#ce2735", paint: (x, y) => x < 10 - Math.abs(y - 6) * 1.65 ? red : stripe(y, black, white, green) },
  JO: { name: "الأردن", primary: "#ce2735", secondary: "#ffffff", paint: (x, y) => jordanianStar(x, y) ? white : x < 11 - Math.abs(y - 6) * 1.8 ? red : stripe(y, black, white, green) },
  LB: { name: "لبنان", primary: "#ce2735", secondary: "#078b51", paint: (x, y) => y < 3 || y >= 9 ? red : Math.abs(x - 12) < (y < 7 ? (y - 2) * .78 : .8) ? green : white },
  SA: { name: "السعودية", primary: "#08743c", secondary: "#ffffff", paint: (x, y) => mark(x, y, 4, 3, saudiMark) ? white : "08743c" },
  AE: { name: "الإمارات", primary: "#078b51", secondary: "#ce2735", paint: (x, y) => x < 6 ? red : stripe(y, green, white, black) },
  EG: { name: "مصر", primary: "#ce2735", secondary: "#e8b943", paint: (x, y) => Math.abs(x - 12) + Math.abs(y - 6) < 2.4 ? gold : stripe(y, red, white, black) },
  TR: { name: "تركيا", primary: "#ce2735", secondary: "#ffffff", paint: (x, y) => crescent(x, y) || crescentStar(x, y) ? white : red },
  DZ: { name: "الجزائر", primary: "#078b51", secondary: "#ce2735", paint: (x, y) => crescent(x, y) || crescentStar(x, y) ? red : x < 12 ? green : white },
  MA: { name: "المغرب", primary: "#ce2735", secondary: "#078b51", paint: (x, y) => moroccanStar(x, y) ? green : red },
  TN: { name: "تونس", primary: "#ce2735", secondary: "#ffffff", paint: (x, y) => crescent(x, y) || crescentStar(x, y) ? red : inCircle(x, y, 12, 6, 5.15) ? white : red },
} satisfies Record<string, { name: string; primary: string; secondary: string; paint: FlagPoint }>;

export type FlagCountry = keyof typeof flags;
export type SnakeDesign = { kind: "flag"; country: FlagCountry } | { kind: "drawing"; pixels: string };

export const flagCountries = Object.keys(flags) as FlagCountry[];

export function flagAppearance(country: FlagCountry) {
  const { name, primary, secondary } = flags[country];
  return { name, primary, secondary };
}

const flagPixels = Object.fromEntries(flagCountries.map(country => [country,
  Array.from({ length: designColumns * designRows }, (_, index) =>
    flags[country].paint(index % designColumns + .5, Math.floor(index / designColumns) + .5)).join(""),
])) as Record<FlagCountry, string>;

export function snakeDesignPixels(design: SnakeDesign): string {
  return design.kind === "drawing" ? design.pixels : flagPixels[design.country];
}

export function paintDesignPixels(ctx: CanvasRenderingContext2D, pixels: string) {
  const image = ctx.createImageData(designColumns, designRows);
  for (let i = 0; i < designColumns * designRows; i++) {
    const color = Number.parseInt(pixels.slice(i * 6, i * 6 + 6), 16);
    const offset = i * 4;
    image.data[offset] = color >>> 16;
    image.data[offset + 1] = (color >>> 8) & 255;
    image.data[offset + 2] = color & 255;
    image.data[offset + 3] = 255;
  }
  ctx.putImageData(image, 0, 0);
}
