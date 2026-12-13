"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Check, ChevronLeft, ChevronRight, Palette } from "lucide-react";
import { createSnakeArt, drawArenaSnake } from "@/lib/arena-art";
import { releaseRequest, requestMessage } from "@/lib/release-api";

type Snake = { primary: string; secondary: string; pattern: "dots" | "bands" | "stars" };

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

function SnakePreview({ snake: { primary, secondary, pattern }, decorative = false }: { snake: Snake; decorative?: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) return;
    const face = new Image();
    const draw = () => {
      const { clientWidth, clientHeight } = canvas;
      if (!clientWidth || !clientHeight) return;
      const scale = Math.min(clientWidth / 300, clientHeight / 220);
      const density = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(clientWidth * density);
      canvas.height = Math.round(clientHeight * density);
      context.setTransform(scale * density, 0, 0, scale * density,
        (clientWidth - 300 * scale) * density / 2, (clientHeight - 220 * scale) * density);
      const art = createSnakeArt(primary, secondary, pattern, face.naturalWidth ? face : undefined);
      const points: [number, number][] = [];
      for (let i = 0; i <= 76; i++) {
        const progress = i / 76;
        const turn = progress * Math.PI * 3.32;
        points.push([
          150 + Math.sin(turn) * (106 - 56 * progress) + 52 * progress * progress,
          170 + Math.cos(turn) * (32 - 13 * progress) - 103 * progress ** 2.8,
        ]);
      }
      drawArenaSnake(context, points, art, 23, false, -.26);
    };
    const observer = new ResizeObserver(draw);
    face.onload = draw;
    face.src = "/snickz-arena-head.webp";
    observer.observe(canvas);
    draw();
    return () => { observer.disconnect(); face.onload = null; };
  }, [primary, secondary, pattern]);
  return <canvas ref={ref} aria-hidden={decorative || undefined} aria-label={decorative ? undefined : "معاينة تصميم الثعبان"} role={decorative ? undefined : "img"} />;
}

export function ReleaseSnakeDesigner() {
  const [snake, setSnake] = useState<Snake | null>(null);
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    releaseRequest<{ snake: Snake }>("/api/profile", { signal: controller.signal }).then(response => setSnake(response.snake)).catch(error => {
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

  const active = snake ? skins.findIndex(skin => skin.primary === snake.primary.toLowerCase() && skin.secondary === snake.secondary.toLowerCase()) : -1;
  const selectSkin = (index: number) => {
    const { primary, secondary } = skins[index];
    setSnake(current => current && { ...current, primary, secondary });
    setNotice("");
  };
  const preview = (step: number) => selectSkin(active < 0 ? 0 : (active + step + skins.length) % skins.length);

  return <div className="rel-designer">
    {snake && <div className="rel-designer-preview">
      <SnakePreview snake={snake} />
      <div className="rel-designer-carousel">
        <button type="button" className="rel-page-panel" aria-label="التصميم السابق" onClick={() => preview(-1)}><ChevronLeft /></button>
        <strong className="rel-page-panel">{skins[active]?.name ?? "تصميم مخصص"}</strong>
        <button type="button" className="rel-page-panel" aria-label="التصميم التالي" onClick={() => preview(1)}><ChevronRight /></button>
      </div>
    </div>}
    <section className="rel-designer-editor">
      <header className="rel-page-panel"><h1><Palette aria-hidden="true" /> تصميم الثعبان</h1></header>
      {snake && <form className="rel-page-panel" onSubmit={save} aria-label="اختيار تصميم الثعبان">
        <h2>المظاهر</h2>
        <div className="rel-designer-skins" role="group" aria-label="ألوان الثعبان">
          {skins.map((skin, index) => <button key={skin.name} type="button" aria-label={skin.name} aria-pressed={active === index} onClick={() => selectSkin(index)}>
            <SnakePreview snake={{ ...skin, pattern: snake.pattern }} decorative />
            {active === index && <Check aria-hidden="true" />}
          </button>)}
        </div>
        <div className="rel-designer-detail">
          <label>لون الثعبان<input type="color" value={snake.primary} onChange={event => setSnake({ ...snake, primary: event.target.value })} /></label>
          <label>لون الزخرفة<input type="color" value={snake.secondary} onChange={event => setSnake({ ...snake, secondary: event.target.value })} /></label>
          <label>النمط<select value={snake.pattern} onChange={event => setSnake({ ...snake, pattern: event.target.value as Snake["pattern"] })}><option value="dots">نقاط</option><option value="bands">شرائط</option><option value="stars">نجوم</option></select></label>
        </div>
        <button className="rel-page-gold" disabled={pending}><Check aria-hidden="true" />{pending ? "جارٍ الحفظ…" : "حفظ التصميم"}</button>
      </form>}
      <p className="rel-designer-notice" role="status">{notice || (!snake ? "جارٍ تحميل التصميم…" : "")}</p>
    </section>
  </div>;
}
