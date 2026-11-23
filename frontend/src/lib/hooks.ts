"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

export interface Loaded<T> {
  data: T | undefined;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

/**
 * GET `path` and keep it fresh. `poll` (ms) refetches in the background while the
 * tab is visible (pages hidden by Next's Activity run no effects, so they stop).
 * Pass `null` as path to wait (e.g. until filters are ready).
 * `keepPrevious`: show the old data while a CHANGED path loads (dashboard filters).
 */
export function useApi<T>(path: string | null, poll?: number, keepPrevious = false): Loaded<T> {
  const [tick, setTick] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: T; error: string | null } | null>(null);
  const key = path ? `${path}#${tick}` : null;

  useEffect(() => {
    if (!path || !key) return;
    let cancelled = false;
    api<T>(path)
      .then((data) => { if (!cancelled) setResult({ key, data, error: null }); })
      .catch((e: Error) => { if (!cancelled) setResult((r) => ({ key, data: r?.data, error: e.message })); });
    return () => { cancelled = true; };
  }, [path, key]);

  useEffect(() => {
    if (!poll || !path) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") setTick((t) => t + 1);
    }, poll);
    return () => clearInterval(timer);
  }, [poll, path]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  const samePath = result?.key.startsWith(`${path}#`);
  return {
    data: samePath || keepPrevious ? result?.data : undefined,
    error: samePath ? result!.error : null,
    loading: key !== null && result?.key !== key,
    reload,
  };
}

/** Milliseconds an async call took (kept out of components: timing is impure). */
export async function timed<T>(fn: () => Promise<T>): Promise<[T, number]> {
  const t0 = performance.now();
  const out = await fn();
  return [out, performance.now() - t0];
}

/** A query-string value from the current URL (pages render only in the browser, after login). */
export function urlParam(name: string): string | null {
  if (typeof window === "undefined") return null;
  return new URLSearchParams(window.location.search).get(name);
}
