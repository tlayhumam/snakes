"use client";

import { useDeferredValue, useEffect, useRef, useState, type FormEvent, type PointerEvent } from "react";
import { Brush, Check, ChevronLeft, ChevronRight, Flag, Palette, RotateCcw, Undo2 } from "lucide-react";
import { createSnakeArt, drawArenaSnake } from "@/lib/arena-art";
import { releaseRequest, requestMessage } from "@/lib/release-api";
import { designColumns, designRows, flagAppearance, flagCountries, paintDesignPixels, snakeDesignPixels, type FlagCountry, type SnakeDesign } from "@/lib/snake-design";

type Snake = { primary: string; secondary: string; pattern: "dots" | "bands" | "stars"; design?: SnakeDesign | null };
type DesignMode = "colors" | "flag" | "drawing";
type Pixel = { x: number; y: number };

const skins = [
  { name: "الملك الأحمر", primary: "#e83d29", secondary: "#ffc358" },
  { name: "الأفعى الخضراء", primary: "#61c923", secondary: "#e9fd86" },
  { name: "الأفعى الزرقاء", primary: "#1488f5", secondary: "#61f1fc" },
  { name: "الأفعى الوردية", primary: "#da49a7", secondary: "#ffafd8" },
  { name: "الأفعى الذهبية", primary: "#eab216", secondary: "#fff2a1" },
  { name: "الأفعى الفضية", primary: "#aaaaaf", secondary: "#f7eede" },
  { name: "الأفعى السوداء", primary: "#33323a", secondary: "#ebbd45" },
  { name: "الأفعى البنفسجية", primary: "#8e45ea", secondary: "#dd84fa" },
] as const;

const previewPoints: [number, number][] = Array.from({ length: 77 }, (_, i) => {
  const progress = i / 76;
  const turn = progress * Math.PI * 3.32;
  return [
    150 + Math.sin(turn) * (106 - 56 * progress) + 52 * progress * progress,
    170 + Math.cos(turn) * (32 - 13 * progress) - 103 * progress ** 2.8,
  ];
});

function SnakePreview({ snake: { primary, secondary, pattern, design }, decorative = false }: { snake: Snake; decorative?: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [face, setFace] = useState<HTMLImageElement>();
  useEffect(() => {
    const image = new Image();
    image.onload = () => setFace(image);
    image.src = "/snickz-arena-head.webp";
    return () => { image.onload = null; };
  }, []);

  useEffect(() => {
    const canvas = ref.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) return;
    const art = createSnakeArt(primary, secondary, pattern, face, design);
    const draw = () => {
      const { clientWidth, clientHeight } = canvas;
      if (!clientWidth || !clientHeight) return;
      const scale = Math.min(clientWidth / 300, clientHeight / 220);
      const density = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(clientWidth * density);
      canvas.height = Math.round(clientHeight * density);
      context.setTransform(scale * density, 0, 0, scale * density,
        (clientWidth - 300 * scale) * density / 2, (clientHeight - 220 * scale) * density);
      drawArenaSnake(context, previewPoints, art, 23, false, -.26);
    };
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    draw();
    return () => observer.disconnect();
  }, [primary, secondary, pattern, face, design]);
  return <canvas ref={ref} aria-hidden={decorative || undefined} aria-label={decorative ? undefined : "معاينة تصميم الثعبان"} role={decorative ? undefined : "img"} />;
}

function FlagTile({ country }: { country: FlagCountry }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const ctx = ref.current?.getContext("2d");
    if (ctx) paintDesignPixels(ctx, snakeDesignPixels({ kind: "flag", country }));
  }, [country]);
  return <canvas ref={ref} width={designColumns} height={designRows} aria-hidden="true" />;
}

const brushColors = [
  { color: "#ffffff", label: "أبيض" },
  { color: "#15151a", label: "أسود" },
  { color: "#e52b43", label: "أحمر" },
  { color: "#f7ba35", label: "ذهبي" },
  { color: "#159953", label: "أخضر" },
  { color: "#1899ec", label: "أزرق" },
  { color: "#a14eed", label: "بنفسجي" },
];

function limitPixel(value: number, size: number) {
  return Math.min(size - 1, Math.max(0, Math.floor(value)));
}

function getPointerPixel(event: PointerEvent<HTMLCanvasElement>): Pixel {
  const element = event.currentTarget;
  const box = element.getBoundingClientRect();
  const stage = element.closest(".release-stage");
  const transform = stage ? getComputedStyle(stage).transform : "none";
  const sideways = transform !== "none" && new DOMMatrixReadOnly(transform).b > .5;
  const horizontal = (event.clientX - box.left) / box.width;
  const vertical = (event.clientY - box.top) / box.height;
  return {
    x: limitPixel((sideways ? vertical : horizontal) * designColumns, designColumns),
    y: limitPixel((sideways ? 1 - horizontal : vertical) * designRows, designRows),
  };
}

function paintStroke(pixels: string, start: Pixel, end: Pixel, color: string) {
  const cells = pixels.match(/.{6}/g)!;
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const distance = Math.max(1, Math.abs(dx), Math.abs(dy));
  for (let step = 0; step <= distance; step++) {
    const x = Math.round(start.x + dx * step / distance);
    const y = Math.round(start.y + dy * step / distance);
    cells[y * designColumns + x] = color.slice(1);
  }
  return cells.join("");
}

function getDrawingPixels(snake: Snake) {
  return snake.design ? snakeDesignPixels(snake.design) : snake.primary.slice(1).repeat(designColumns * designRows);
}

function DrawingBoard({ pixels, base, onPaint }: { pixels: string; base: string; onPaint: (update: (pixels: string) => string) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const stroke = useRef<{ id: number; last: Pixel } | null>(null);
  const [ink, setInk] = useState("#ffffff");
  const [history, setHistory] = useState<string[]>([]);
  const [cursor, setCursor] = useState<Pixel>({ x: Math.floor(designColumns / 2), y: Math.floor(designRows / 2) });
  useEffect(() => {
    const ctx = canvas.current?.getContext("2d");
    if (ctx) paintDesignPixels(ctx, pixels);
  }, [pixels]);

  const remember = () => setHistory(previous => [pixels, ...previous.slice(0, 15)]);
  const endStroke = (event: PointerEvent<HTMLCanvasElement>) => {
    if (stroke.current?.id === event.pointerId) stroke.current = null;
  };

  return <div className="rel-designer-drawing">
    <div className="rel-designer-board">
      <canvas ref={canvas} width={designColumns} height={designRows} tabIndex={0} aria-label="مساحة رسم الثعبان"
        aria-describedby="rel-designer-drawing-help"
        onPointerDown={event => {
          if (stroke.current || event.button !== 0) return;
          const point = getPointerPixel(event);
          event.currentTarget.setPointerCapture(event.pointerId);
          stroke.current = { id: event.pointerId, last: point };
          remember();
          onPaint(current => paintStroke(current, point, point, ink));
        }}
        onPointerMove={event => {
          if (stroke.current?.id !== event.pointerId) return;
          const { last } = stroke.current;
          const point = getPointerPixel(event);
          if (last.x === point.x && last.y === point.y) return;
          stroke.current.last = point;
          onPaint(current => paintStroke(current, last, point, ink));
        }}
        onPointerUp={endStroke} onPointerCancel={endStroke} onLostPointerCapture={endStroke}
        onKeyDown={event => {
          const moves: Record<string, Pixel> = {
            ArrowLeft: { x: -1, y: 0 }, ArrowRight: { x: 1, y: 0 }, ArrowUp: { x: 0, y: -1 }, ArrowDown: { x: 0, y: 1 },
          };
          const move = moves[event.key];
          if (move) {
            event.preventDefault();
            setCursor(point => ({ x: limitPixel(point.x + move.x, designColumns), y: limitPixel(point.y + move.y, designRows) }));
          } else if (event.key === " " || event.key === "Enter") {
            event.preventDefault();
            if (event.repeat) return;
            remember();
            onPaint(current => paintStroke(current, cursor, cursor, ink));
          }
        }} />
      <span className="rel-designer-board-cursor" aria-hidden="true" style={{
        left: `${100 * cursor.x / designColumns}%`, top: `${100 * cursor.y / designRows}%`,
        width: `${100 / designColumns}%`, height: `${100 / designRows}%`,
      }} />
    </div>
    <p id="rel-designer-drawing-help">ارسم بالسحب، أو حرّك المؤشر بالأسهم واضغط المسافة.</p>
    <div className="rel-designer-tools">
      <div className="rel-designer-palette" role="group" aria-label="لون الفرشاة">
        {brushColors.map(({ color, label }) => <button key={color} type="button" aria-label={label} aria-pressed={ink === color} style={{ backgroundColor: color }} onClick={() => setInk(color)} />)}
        <input aria-label="لون فرشاة مخصص" type="color" value={ink} onChange={event => setInk(event.target.value)} />
      </div>
      <button type="button" aria-label="تراجع" title="تراجع" disabled={!history.length} onClick={() => {
        onPaint(() => history[0]);
        setHistory(previous => previous.slice(1));
      }}><Undo2 aria-hidden="true" /></button>
      <button type="button" aria-label="مسح الرسم" title="مسح الرسم" onClick={() => {
        remember();
        onPaint(() => base.slice(1).repeat(designColumns * designRows));
      }}><RotateCcw aria-hidden="true" /></button>
    </div>
  </div>;
}

export function ReleaseSnakeDesigner() {
  const [snake, setSnake] = useState<Snake | null>(null);
  const [mode, setMode] = useState<DesignMode>("colors");
  const previewSnake = useDeferredValue(snake);
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    releaseRequest<{ snake: Snake }>("/api/profile", { signal: controller.signal }).then(response => {
      setSnake(response.snake);
      setMode(response.snake.design?.kind ?? "colors");
    }).catch(error => {
      if (!controller.signal.aborted) setNotice(requestMessage(error));
    });
    return () => controller.abort();
  }, []);

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!snake || pending) return;
    setPending(true);
    setNotice("");
    try {
      await releaseRequest("/api/profile/snake", { method: "PATCH", body: JSON.stringify(snake) });
      setNotice("تم حفظ التصميم.");
    } catch (error) {
      setNotice(requestMessage(error));
    } finally {
      setPending(false);
    }
  };

  const active = snake && !snake.design ? skins.findIndex(skin => skin.primary === snake.primary.toLowerCase() && skin.secondary === snake.secondary.toLowerCase()) : -1;
  const country = snake?.design?.kind === "flag" ? snake.design.country : null;
  const label = country ? flagAppearance(country).name : snake?.design?.kind === "drawing" ? "رسمي الخاص" : skins[active]?.name ?? "تصميم مخصص";
  const updateSnake = (update: (value: Snake) => Snake) => {
    setSnake(current => current && update(current));
    setNotice("");
  };
  const selectSkin = (index: number) => {
    const { primary, secondary } = skins[index];
    updateSnake(current => ({ ...current, primary, secondary, design: null }));
  };
  const selectFlag = (nextCountry: FlagCountry) => {
    const { primary, secondary } = flagAppearance(nextCountry);
    updateSnake(current => ({ ...current, primary, secondary, design: { kind: "flag", country: nextCountry } }));
  };
  const chooseNeighbor = (step: number) => {
    if (mode === "flag") {
      const index = country ? flagCountries.indexOf(country) : -1;
      selectFlag(flagCountries[index < 0 ? 0 : (index + step + flagCountries.length) % flagCountries.length]);
    } else {
      selectSkin(active < 0 ? 0 : (active + step + skins.length) % skins.length);
    }
  };

  return <div className="rel-designer">
    {previewSnake && <div className="rel-designer-preview">
      <SnakePreview snake={previewSnake} />
      <div className="rel-designer-carousel">
        <button type="button" className="rel-page-panel" disabled={mode === "drawing"} aria-label="التصميم السابق" onClick={() => chooseNeighbor(-1)}><ChevronLeft /></button>
        <strong className="rel-page-panel">{label}</strong>
        <button type="button" className="rel-page-panel" disabled={mode === "drawing"} aria-label="التصميم التالي" onClick={() => chooseNeighbor(1)}><ChevronRight /></button>
      </div>
    </div>}
    <section className="rel-designer-editor">
      <header className="rel-page-panel"><h1><Palette aria-hidden="true" /> تصميم الثعبان</h1></header>
      {snake && <form className="rel-page-panel" onSubmit={save} aria-label="اختيار تصميم الثعبان">
        <div className="rel-designer-tabs" role="group" aria-label="طريقة التصميم">
          <button type="button" aria-pressed={mode === "colors"} onClick={() => setMode("colors")}><Palette aria-hidden="true" />الألوان</button>
          <button type="button" aria-pressed={mode === "flag"} onClick={() => setMode("flag")}><Flag aria-hidden="true" />أعلام الدول</button>
          <button type="button" aria-pressed={mode === "drawing"} onClick={() => setMode("drawing")}><Brush aria-hidden="true" />رسم حر</button>
        </div>
        {mode === "colors" && <div className="rel-designer-colors">
          <div className="rel-designer-skins" role="group" aria-label="ألوان الثعبان">
            {skins.map((skin, index) => <button key={skin.name} type="button" aria-label={skin.name} aria-pressed={active === index} onClick={() => selectSkin(index)}>
              <SnakePreview snake={{ ...skin, pattern: snake.pattern }} decorative />
              {active === index && <Check aria-hidden="true" />}
            </button>)}
          </div>
          <div className="rel-designer-detail">
            <label>لون الثعبان<input type="color" value={snake.primary} onChange={event => updateSnake(current => ({ ...current, primary: event.target.value, design: null }))} /></label>
            <label>لون الزخرفة<input type="color" value={snake.secondary} onChange={event => updateSnake(current => ({ ...current, secondary: event.target.value, design: null }))} /></label>
            <label>النمط<select value={snake.pattern} onChange={event => updateSnake(current => ({ ...current, pattern: event.target.value as Snake["pattern"], design: null }))}><option value="dots">نقاط</option><option value="bands">شرائط</option><option value="stars">نجوم</option></select></label>
          </div>
        </div>}
        {mode === "flag" && <div className="rel-designer-flag-controls">
          <div className="rel-designer-flags" role="group" aria-label="علم الدولة">
            {flagCountries.map(nextCountry => <button key={nextCountry} type="button" aria-pressed={country === nextCountry} onClick={() => selectFlag(nextCountry)}>
              <FlagTile country={nextCountry} /><span>{flagAppearance(nextCountry).name}</span>
            </button>)}
          </div>
          <button type="button" className="rel-designer-flag-draw" disabled={!country} onClick={() => setMode("drawing")}><Brush aria-hidden="true" />ارسم فوق العلم</button>
        </div>}
        {mode === "drawing" && <DrawingBoard base={snake.primary} pixels={getDrawingPixels(snake)} onPaint={update => updateSnake(current => ({
          ...current, design: { kind: "drawing", pixels: update(getDrawingPixels(current)) },
        }))} />}
        <button className="rel-page-gold" disabled={pending}><Check aria-hidden="true" />{pending ? "جارٍ الحفظ…" : "حفظ التصميم"}</button>
      </form>}
      <p className="rel-designer-notice" role="status">{notice || (!snake ? "جارٍ تحميل التصميم…" : "")}</p>
    </section>
  </div>;
}
