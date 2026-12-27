const adminDestinations = new Set(["/admin", "/admin/users", "/admin/transactions", "/admin/voice"]);

export function safeAdminNext(value: string | null): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || /[\\\u0000-\u001f\u007f]/.test(value)) return "/admin";
  try {
    const url = new URL(value, "https://admin.invalid");
    return url.origin === "https://admin.invalid" && adminDestinations.has(url.pathname)
      ? url.pathname + url.search : "/admin";
  } catch { return "/admin"; }
}
