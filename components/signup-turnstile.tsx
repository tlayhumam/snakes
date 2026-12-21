"use client";

import { useEffect, useRef, useState } from "react";
import { releaseRequest } from "@/lib/release-api";

type WidgetSize = "normal" | "compact";
type TurnstileOptions = {
  sitekey: string;
  action: "signup";
  language: "ar";
  theme: "dark";
  size: WidgetSize;
  retry: "never";
  "refresh-expired": "never";
  "refresh-timeout": "never";
  "response-field": false;
  callback: (token: string) => void;
  "error-callback": () => true;
  "expired-callback": () => void;
  "timeout-callback": () => void;
  "unsupported-callback": () => void;
};
type Turnstile = {
  ready: (callback: () => void) => void;
  render: (container: HTMLElement, options: TurnstileOptions) => string | undefined;
  reset: (id: string) => void;
  remove: (id: string) => void;
  isExpired: (id: string) => boolean;
};
type Widget = { api: Turnstile; id: string; size: WidgetSize };

const scriptUrl = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const loadTimeout = 12_000;
let scriptLoad: Promise<Turnstile> | undefined;

function loadTurnstile() {
  if (scriptLoad) return scriptLoad;
  scriptLoad = new Promise<Turnstile>((resolve, reject) => {
    const script = document.createElement("script");
    const fail = () => {
      clearTimeout(timeout);
      script.remove();
      reject(new Error("Turnstile did not load"));
    };
    const timeout = setTimeout(fail, loadTimeout);
    script.src = scriptUrl;
    script.async = true;
    script.onerror = fail;
    script.onload = () => {
      const { turnstile } = window as Window & { turnstile?: Turnstile };
      if (!turnstile) { fail(); return; }
      turnstile.ready(() => {
        clearTimeout(timeout);
        resolve(turnstile);
      });
    };
    document.head.appendChild(script);
  }).catch((error: unknown) => {
    scriptLoad = undefined;
    throw error;
  });
  return scriptLoad;
}

const messages = {
  config: "جارٍ تحميل إعدادات التحقق…",
  "config-error": "تعذّر تحميل إعدادات التحقق. أعد المحاولة.",
  loading: "جارٍ تحميل التحقق الأمني…",
  challenge: "أكمل التحقق الأمني للمتابعة.",
  verified: "تم التحقق بنجاح.",
  expired: "انتهت صلاحية التحقق. أعد المحاولة.",
  timeout: "انتهت مهلة التحقق. أعد المحاولة.",
  error: "تعذّر إكمال التحقق. أعد المحاولة.",
  unsupported: "هذا المتصفح لا يدعم التحقق. افتح صفحة التسجيل في متصفح حديث.",
};
type VerificationStatus = keyof typeof messages;

export function useSignupVerification(enabled: boolean) {
  const [siteKey, setSiteKey] = useState<string | null>();
  const [status, setStatus] = useState<VerificationStatus>("config");
  const [configAttempt, setConfigAttempt] = useState(0);
  const [widgetAttempt, setWidgetAttempt] = useState(0);
  const containerRef = useRef<HTMLDivElement>(null);
  const widgetRef = useRef<Widget | null>(null);
  const tokenRef = useRef<string | null>(null);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let active = true;
    const timeout = setTimeout(() => controller.abort(), loadTimeout);
    releaseRequest<{ turnstile_site_key?: unknown }>("/api/auth/signup-config", { signal: controller.signal }).then(config => {
      if (!active) return;
      const key = config?.turnstile_site_key;
      if (key !== null && (typeof key !== "string" || !key.trim())) throw new Error("Invalid signup config");
      setSiteKey(key);
      if (key !== null) setStatus("loading");
    }).catch(() => {
      if (active) setStatus("config-error");
    }).finally(() => clearTimeout(timeout));
    return () => {
      active = false;
      clearTimeout(timeout);
      controller.abort();
    };
  }, [enabled, configAttempt]);

  useEffect(() => {
    const container = containerRef.current;
    if (!enabled || !siteKey || !container) return;
    let active = true;
    let generation = 0;
    let observer: ResizeObserver | undefined;

    loadTurnstile().then(api => {
      if (!active) return;
      const render = () => {
        if (!active) return;
        const size = container.clientWidth < 300 ? "compact" : "normal";
        const current = widgetRef.current;
        if (current?.size === size || current?.size === "compact") return;
        const widgetGeneration = ++generation;
        const update = (next: VerificationStatus, token: string | null = null) => {
          if (!active || generation !== widgetGeneration) return;
          tokenRef.current = token;
          setStatus(next);
        };
        update("challenge");
        try {
          if (current) api.remove(current.id);
          widgetRef.current = null;
          const id = api.render(container, {
            sitekey: siteKey, action: "signup", language: "ar", theme: "dark", size,
            retry: "never", "refresh-expired": "never", "refresh-timeout": "never", "response-field": false,
            callback: token => token ? update("verified", token) : update("error"),
            "error-callback": () => { update("error"); return true; },
            "expired-callback": () => update("expired"),
            "timeout-callback": () => update("timeout"),
            "unsupported-callback": () => update("unsupported"),
          });
          if (!id) { update("error"); return; }
          widgetRef.current = { api, id, size };
        } catch { update("error"); }
      };
      render();
      observer = new ResizeObserver(() => {
        if (widgetRef.current?.size === "normal" && container.clientWidth < 300) render();
      });
      observer.observe(container);
    }).catch(() => {
      if (active) setStatus("error");
    });
    return () => {
      active = false;
      observer?.disconnect();
      const widget = widgetRef.current;
      widgetRef.current = null;
      tokenRef.current = null;
      if (widget) widget.api.remove(widget.id);
    };
  }, [enabled, siteKey, widgetAttempt]);

  const reset = () => {
    if (!siteKey) return;
    tokenRef.current = null;
    const widget = widgetRef.current;
    if (widget) {
      setStatus("challenge");
      try { widget.api.reset(widget.id); }
      catch { setStatus("loading"); setWidgetAttempt(value => value + 1); }
    } else {
      setStatus("loading");
      setWidgetAttempt(value => value + 1);
    }
  };

  function submissionToken() {
    if (!enabled || siteKey === null) return undefined;
    const widget = widgetRef.current;
    const token = tokenRef.current;
    if (!widget || !token) return false;
    if (widget.api.isExpired(widget.id)) {
      tokenRef.current = null;
      setStatus("expired");
      return false;
    }
    return token;
  }

  const retryable = status === "config-error" || status === "error" || status === "expired" || status === "timeout";
  const retry = () => {
    if (status === "config-error") {
      setStatus("config");
      setConfigAttempt(value => value + 1);
    } else reset();
  };

  return {
    canSubmit: !enabled || siteKey === null || status === "verified",
    submissionToken,
    reset,
    control: enabled && siteKey !== null ? <div className="release-signup-verification">
      {siteKey && <div className="release-signup-widget" ref={containerRef} />}
      <div className="release-signup-verification-status">
        <p role="status">{messages[status]}</p>
        {retryable && <button type="button" className="release-text-button" onClick={retry}>إعادة التحقق</button>}
      </div>
    </div> : null,
  };
}
