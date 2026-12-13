"use client";

import { useEffect, useState, type FormEvent } from "react";
import { releaseRequest, requestMessage } from "@/lib/release-api";

type Snake = { primary: string; secondary: string; pattern: "dots" | "bands" | "stars" };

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

  return <div className="release-auth-body">
    {snake && <form className="release-auth-form" onSubmit={save}>
      <label>لون الثعبان<input type="color" value={snake.primary} onChange={event => setSnake({ ...snake, primary: event.target.value })} /></label>
      <label>لون الزخرفة<input type="color" value={snake.secondary} onChange={event => setSnake({ ...snake, secondary: event.target.value })} /></label>
      <label>النمط<select value={snake.pattern} onChange={event => setSnake({ ...snake, pattern: event.target.value as Snake["pattern"] })}><option value="dots">نقاط</option><option value="bands">شرائط</option><option value="stars">نجوم</option></select></label>
      <button className="release-gold-button" disabled={pending}>حفظ التصميم</button>
    </form>}
    {notice && <p className="release-inline-notice" role="status">{notice}</p>}
    <p className="release-lobby-note">رصيد تجريبي — بلا قيمة نقدية</p>
  </div>;
}
