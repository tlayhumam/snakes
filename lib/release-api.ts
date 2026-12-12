const configuredOrigin = process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "";

export class RequestError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function releaseRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body) headers.set("Content-Type", "application/json");
  const response = await fetch(configuredOrigin + path, { ...init, headers, credentials: "include", cache: "no-store" });
  if (response.status === 204) return undefined as T;
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data && typeof data === "object" && "detail" in data ? data.detail : undefined;
    throw new RequestError(response.status, typeof detail === "string" ? detail : "تعذّر إتمام الطلب. تحقق من البيانات المدخلة.");
  }
  if (data === null) throw new RequestError(502, "استجابة الخادم غير صالحة.");
  return data as T;
}

export function releaseSocket(tier: number) {
  const target = new URL("/ws/game/" + tier, configuredOrigin || window.location.origin);
  target.protocol = target.protocol === "https:" ? "wss:" : "ws:";
  return new WebSocket(target);
}

export const releaseTiers = [
  { cents: 1, title: "مبتدئ" }, { cents: 10, title: "عادي" },
  { cents: 50, title: "محترف" }, { cents: 100, title: "ممتاز" },
  { cents: 200, title: "أسطوري" }, { cents: 300, title: "نخبة" }, { cents: 500, title: "ملكي" },
];

export function dollars(cents: number) {
  return "$" + (cents / 100).toFixed(2);
}

export function money(micros: number) {
  return "$" + (micros / 1_000_000).toFixed(6).replace(/(\.\d{2}\d*?)0+$/, "$1");
}

export function requestMessage(error: unknown) {
  return error instanceof RequestError ? error.message : "تعذّر الاتصال بالخادم. حاول مجدداً.";
}

export type Account = {
  id: string;
  snk_id: string;
  role: string;
  has_funded: boolean;
  referral_code: string;
  display_name: string;
  email: string | null;
  phone: string | null;
  wallet: WalletData;
};

export type WalletData = {
  balance_micros: number;
  hosted_deposit_micros: number;
  locked_micros: number;
  permanent_score_micros: number;
  snk_coin_micros: number;
  spins: number;
  inventory: { magnets: number; speed_boosts: number; cameras: number };
};
