const configuredOrigin = process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "";

export class RequestError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function releaseRequest<T>(path: string, init?: RequestInit): Promise<T> {
  return request<T>(configuredOrigin, path, init);
}

// Administration stays on its own host and cookie scope, even when the game API
// is configured with an absolute production URL.
export async function adminRequest<T>(path: string, init?: RequestInit): Promise<T> {
  return request<T>("", path, init);
}

async function request<T>(origin: string, path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body) headers.set("Content-Type", "application/json");
  const response = await fetch(origin + path, { ...init, headers, credentials: "include", cache: "no-store" });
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

export function amountInCents(value: string) {
  const normal = value.trim().replace(/[٠-٩۰-۹]/g, digit => String(digit.charCodeAt(0) % 16)).replace("٫", ".");
  const match = /^(\d{1,5})(?:\.(\d{1,2}))?$/.exec(normal);
  if (!match) return 0;
  const cents = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return cents <= 1_000_000 ? cents : 0;
}

export type Operation = { fingerprint: string; key: string };

export function operationKey(current: Operation | null, fingerprint: string): Operation {
  return current?.fingerprint === fingerprint ? current : { key: crypto.randomUUID(), fingerprint };
}

export function money(micros: number) {
  return "$" + (micros / 1_000_000).toFixed(6).replace(/(\.\d{2}\d*?)0+$/, "$1");
}

export function requestMessage(error: unknown) {
  return error instanceof RequestError ? error.message : "تعذّر الاتصال بالخادم. حاول مجدداً.";
}

export type BalanceMode = "demo" | "live";

export function balanceNotice(mode: BalanceMode = "demo") {
  return mode === "live" ? "رصيد المحفظة بالدولار" : "رصيد تجريبي — بلا قيمة نقدية";
}

export type Account = {
  mode?: BalanceMode;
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
  bonus_balance_micros?: number;
  playable_balance_micros?: number;
  hosted_deposit_micros: number;
  locked_micros: number;
  permanent_score_micros: number;
  snk_coin_micros: number;
  spins: number;
  inventory: { magnets: number; speed_boosts: number; cameras: number };
};
