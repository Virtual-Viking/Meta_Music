import { useCallback, useEffect, useRef, useState } from "react";

export type Tags = Record<string, string | number | null | undefined>;

export interface Candidate {
  meta: Tags;
  confidence: number;
  evidence: Record<string, number>;
  method: "fingerprint" | "text";
  ambiguous?: boolean;
}

export interface Job {
  id: number;
  path: string;
  status: string;
  confidence: number | null;
  error: string | null;
  note: string | null;
  info: { tags: Tags; duration: number; format: string; bitrate: number | null } | null;
  candidates: Candidate[] | null;
  chosen: Candidate | null;
  export_path: string | null;
  updated: number;
}

export interface HistoryEntry {
  id: number;
  source: string;
  export_path: string;
  before: Tags;
  after: Tags;
  confidence: number | null;
  approved_by: "auto" | "you";
  created: number;
  undone: number | null;
}

export interface Status {
  version: string;
  paused: boolean;
  configured: boolean;
  has_key: boolean;
  current: { id: number; name: string } | null;
  notice: string | null;
  last_scan: number | null;
  counts: Record<string, number>;
  today: { exported: number; auto: number };
  library_version: number;
  desktop: boolean;
}

export interface Settings {
  inbox: string;
  export: string;
  acoustid_key: string;
  auto_threshold: number;
  naming: string;
  fields: string[];
  cover_art: boolean;
  large_artwork: boolean;
  scan_interval: number;
}

export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("Meta Music stopped responding. Restart the app to continue.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(
      typeof detail === "string" ? detail : detail?.[0]?.msg ?? `Request failed (${response.status})`,
    );
  }
  return data as T;
}

/** Load a path now and keep it fresh while the page is visible. */
export function usePoll<T>(path: string, interval = 2000) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    const id = ++latest.current;
    try {
      const next = await request<T>("GET", path);
      if (id === latest.current) {
        setData(next);
        setError(null);
      }
    } catch (e) {
      if (id === latest.current) setError((e as Error).message);
    }
  }, [path]);

  useEffect(() => {
    refresh();
    const timer = setInterval(() => {
      if (!document.hidden) refresh();
    }, interval);
    return () => {
      clearInterval(timer);
      latest.current++;
    };
  }, [refresh, interval]);

  return { data, error, refresh };
}

export const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;
export const percent = (value: number | null | undefined) =>
  value == null ? "–" : `${Math.round(value * 100)}%`;
export const clock = (seconds: number) =>
  `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
export const when = (stamp: number) =>
  new Date(stamp * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
