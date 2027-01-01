const WARNED_KEY = "__demoBankProdWarned";

function warned(): boolean {
  const g = globalThis as Record<string, unknown>;
  if (g[WARNED_KEY]) return true;
  g[WARNED_KEY] = true;
  return false;
}

/**
 * Server-side demo-bank gate. Evaluated at request time (not build-time) so one
 * image can serve both modes. Requires DEMO_BANK_ENABLED=true (or legacy
 * NEXT_PUBLIC_DEMO_BANK=true). In production also requires explicit
 * DEMO_BANK_ALLOW_PRODUCTION=true. Default is off.
 */
export function isDemoBankEnabled(): boolean {
  const enabled =
    process.env.DEMO_BANK_ENABLED === "true" ||
    process.env.NEXT_PUBLIC_DEMO_BANK === "true";
  if (!enabled) return false;
  if (process.env.NODE_ENV === "production") {
    if (process.env.DEMO_BANK_ALLOW_PRODUCTION !== "true") return false;
    if (!warned()) {
      console.warn(
        "[demo-bank] enabled in production mode (DEMO_BANK_ALLOW_PRODUCTION=true)",
      );
    }
    return true;
  }
  return true;
}
