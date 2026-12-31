/** Who is signed in, what they may do, and how the app looks for their organization. */
import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { api, refresh, setAccess, whenSignedOut } from "./api";
import { useDates } from "./format";
import type { Branding, Me } from "./types";

interface Session {
  me: Me | null; ready: boolean; problem: unknown;
  can: (permission: string) => boolean;
  reload: () => Promise<void>;
  signIn: (token: string) => Promise<void>;
  signOut: () => Promise<void>;
}
const Context = createContext<Session>(null!);
export const useSession = () => useContext(Context);
export const useMe = () => useContext(Context).me!;

/** Only web addresses and embedded pictures are used as a logo. */
export const safeLogo = (url?: string | null) =>
  url && /^(https?:\/\/[^\s"'<>]+|data:image\/(png|jpeg|gif|webp|svg\+xml);base64,[A-Za-z0-9+/=]+)$/.test(url) ? url : null;

/** Text on the accent colour turns dark when white would be hard to read. */
export function inkOn(hex: string): string {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  const light = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return 1.05 / (light + 0.05) >= 4.5 ? "#ffffff" : "#0b1220";
}

export function applyBranding(brand: Branding, name?: string) {
  const root = document.documentElement;
  const accent = /^#[0-9a-f]{6}$/i.test(brand.accent ?? "") ? brand.accent! : null;
  if (accent) {
    root.style.setProperty("--brand", accent);
    root.style.setProperty("--on-brand", inkOn(accent));
  } else {
    root.style.removeProperty("--brand");
    root.style.removeProperty("--on-brand");
  }
  root.dataset.app = brand.display_name || name || "Signet";
}

export function applyTheme(theme: string | undefined) {
  const root = document.documentElement;
  if (theme === "light" || theme === "dark") root.dataset.theme = theme;
  else delete root.dataset.theme;
}

export function Logo({ brand, name }: { brand: Branding; name?: string }) {
  const [broken, setBroken] = useState<string | null>(null);
  const url = safeLogo(brand.logo_url);
  const label = brand.display_name || name || "Signet";
  const custom = url !== null && url !== broken;
  return (
    <span className="logo">
      <img src={custom ? url : "/icon.svg"} alt="" onError={() => custom && setBroken(url)} referrerPolicy="no-referrer" />
      <span>{label}</span>
    </span>
  );
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);
  const [problem, setProblem] = useState<unknown>(null);
  const client = useQueryClient();
  const clear = useCallback(() => { setAccess(null); setMe(null); client.clear(); }, [client]);
  const reload = useCallback(async () => {
    const got = await api.get<Me>("/me");
    applyBranding(got.organization.branding);
    applyTheme(got.prefs.theme);
    setMe(got);
  }, []);
  useEffect(() => {
    whenSignedOut(clear);
    refresh().then((ok) => (ok ? reload() : undefined)).catch(setProblem).finally(() => setReady(true));
  }, [clear, reload]);
  useDates(me);
  const value = useMemo<Session>(() => ({
    me, ready, problem, reload,
    can: (p) => me?.permissions.includes(p) ?? false,
    signIn: async (token) => { setAccess(token); setProblem(null); await reload(); },
    signOut: async () => { try { await api.post("/auth/logout"); } finally { clear(); } },
  }), [me, ready, problem, reload, clear]);
  return <Context value={value}>{children}</Context>;
}
