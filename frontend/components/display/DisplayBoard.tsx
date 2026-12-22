"use client";

import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { ApiError } from "@/lib/api/client";
import { getDisplayBoard, type DisplayBoard } from "@/lib/api/display";
import { formatTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

/** Poll every 10 s while healthy; back off 5 s → 10 → 20 … up to 2 min on failure. */
const HEALTHY_MS = 10_000;
const BACKOFF_START_MS = 5_000;
const BACKOFF_MAX_MS = 120_000;
/** After this long without a fresh board, say so on screen. */
const STALE_MS = 60_000;

type Gone = "invalid" | null;

/** 5 s, 10 s, 20 s, 40 s, 80 s, then 120 s, with ±20% jitter so screens do not retry in step. */
export function backoff(failures: number): number {
  const base = Math.min(BACKOFF_START_MS * 2 ** failures, BACKOFF_MAX_MS);
  return Math.round(base * (0.8 + Math.random() * 0.4));
}

function storageKey(token: string): string {
  // The TV's own storage; the token is already in its address bar.
  return `dm_display:${token.slice(0, 64)}`;
}

const noSubscribe = () => () => {};

function readRaw(token: string): string | null {
  try {
    return localStorage.getItem(storageKey(token));
  } catch {
    return null;
  }
}

function parseCached(raw: string | null): { board: DisplayBoard; at: number } | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as { board: DisplayBoard; at: number };
    return v?.board && Array.isArray(v.board.now_serving) ? v : null;
  } catch {
    return null;
  }
}

/**
 * Waiting-room screen for a TV in the OPD. Token labels only, never names.
 * Designed to keep working on a flaky network: it shows the last good board
 * (also across a reload, from localStorage), marks it as not current after a
 * minute, and retries with exponential backoff. A revoked or expired link
 * stops polling and says so.
 */
export function DisplayBoardScreen({ token }: { token: string }) {
  const { m, t, tag } = useI18n();
  const [live, setLive] = useState<{ board: DisplayBoard; at: number } | null>(null);
  const [gone, setGone] = useState<Gone>(null);
  const [now, setNow] = useState(() => Date.now());
  const failures = useRef(0);
  // Last good board from storage, so a reload during an outage is not a
  // blank screen. Read on the client only (null during server render).
  const raw = useSyncExternalStore(noSubscribe, () => readRaw(token), () => null);
  const loaded = useSyncExternalStore(noSubscribe, () => true, () => false);
  const cached = useMemo(() => parseCached(raw), [raw]);
  const shown = gone ? null : (live ?? cached);
  const board = shown?.board ?? null;
  const lastOk = shown?.at ?? null;

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ctrl: AbortController | null = null;
    let stopped = false;

    const schedule = (ms: number) => {
      clearTimeout(timer);
      if (!stopped && document.visibilityState === "visible") timer = setTimeout(tick, ms);
    };

    async function tick() {
      ctrl?.abort();
      ctrl = new AbortController();
      try {
        const b = await getDisplayBoard(token, ctrl.signal);
        const at = Date.now();
        setLive({ board: b, at });
        setGone(null);
        try {
          localStorage.setItem(storageKey(token), JSON.stringify({ board: b, at }));
        } catch {
          /* storage full or blocked: the screen still works */
        }
        failures.current = 0;
        schedule(HEALTHY_MS);
      } catch (err) {
        if ((err as Error)?.name === "AbortError") return;
        if (err instanceof ApiError && (err.status === 401 || err.status === 403 || (err.status === 404 && !err.isMissingEndpoint))) {
          setGone("invalid");
          setLive(null);
          try {
            localStorage.removeItem(storageKey(token));
          } catch {
            /* ignore */
          }
          return; // no point polling a revoked link
        }
        schedule(backoff(failures.current++));
      }
    }

    const onVisible = () => {
      if (document.visibilityState === "visible") void tick();
      else clearTimeout(timer);
    };
    const onOnline = () => void tick();
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onOnline);
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
      ctrl?.abort();
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onOnline);
    };
  }, [token]);

  // Clock + staleness check.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 15_000);
    return () => clearInterval(id);
  }, []);

  const stale = lastOk !== null && now - lastOk > STALE_MS;
  const serving = board?.now_serving ?? [];
  const next = board?.next ?? [];

  return (
    <main
      id="main"
      className="dm-display flex min-h-dvh flex-col bg-paper text-ink lg:h-dvh lg:overflow-hidden"
      data-testid="display-board"
      data-stale={stale ? "true" : undefined}
    >
      <header className="flex items-baseline justify-between gap-6 border-b-2 border-line px-[4vw] py-[2.2vh]">
        <h1 className="text-[clamp(1.5rem,3.2vw,3.5rem)] leading-tight font-semibold">
          {board?.department.name ?? m.display.title}
        </h1>
        <p className="tabular font-mono text-[clamp(1.25rem,2.4vw,2.75rem)] text-ink-2" suppressHydrationWarning>
          {formatTime(new Date(now).toISOString(), tag)}
        </p>
      </header>

      {gone ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-4 px-[6vw] text-center">
          <p className="text-[clamp(1.5rem,3vw,3rem)] font-semibold">{m.display.invalidTitle}</p>
          <p className="max-w-[48ch] text-[clamp(1rem,1.6vw,1.75rem)] text-ink-2">{m.display.invalidBody}</p>
        </div>
      ) : !board ? (
        <div className="flex flex-1 items-center justify-center" role="status">
          <p className="text-[clamp(1.25rem,2.4vw,2.5rem)] text-ink-2">{loaded ? m.display.connecting : ""}</p>
        </div>
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-0 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <section aria-labelledby="now-h" className="@container flex min-h-0 flex-col gap-[2vh] overflow-hidden px-[4vw] py-[4vh]">
            <h2 id="now-h" className="text-[clamp(1.25rem,2.4vw,2.75rem)] font-semibold tracking-wide text-ink-2 uppercase">
              {m.display.nowServing}
            </h2>
            {serving.length === 0 ? (
              <p className="text-[clamp(1.5rem,3vw,3.5rem)] text-ink-2">{m.display.nobody}</p>
            ) : (
              <ol className="flex flex-wrap gap-x-[4cqi] gap-y-[2vh]" aria-live="polite" data-testid="now-serving">
                {serving.slice(0, 3).map((label, i) => (
                  <li
                    key={label}
                    className={cn(
                      "tabular font-mono leading-none font-semibold whitespace-nowrap",
                      i === 0
                        ? "basis-full rounded-card bg-primary px-[5cqi] py-[3vh] text-[clamp(3rem,14cqi,12rem)] text-on-primary"
                        : "px-[5cqi] text-[clamp(2rem,7.5cqi,6rem)] text-ink",
                    )}
                  >
                    {label}
                  </li>
                ))}
              </ol>
            )}
          </section>
          <section
            aria-labelledby="next-h"
            className="@container flex min-h-0 flex-col gap-[2vh] overflow-hidden border-line px-[4vw] py-[4vh] max-lg:border-t-2 lg:border-l-2"
          >
            <h2 id="next-h" className="text-[clamp(1.25rem,2.4vw,2.75rem)] font-semibold tracking-wide text-ink-2 uppercase">
              {m.display.next}
            </h2>
            {next.length === 0 ? (
              <p className="text-[clamp(1.25rem,2.4vw,2.5rem)] text-ink-2">{m.display.noneWaiting}</p>
            ) : (
              <ol className="grid grid-cols-2 gap-x-[6cqi] gap-y-[2.5vh]" data-testid="next-up">
                {next.slice(0, 10).map((label) => (
                  <li key={label} className="tabular font-mono text-[clamp(1.75rem,7.5cqi,5rem)] leading-none font-semibold whitespace-nowrap">
                    {label}
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>
      )}

      <footer className="flex flex-wrap items-center justify-between gap-4 border-t-2 border-line px-[4vw] py-[1.6vh] text-[clamp(0.9rem,1.3vw,1.5rem)] text-ink-2">
        <span>{m.display.footer}</span>
        {board && lastOk ? (
          <span
            role="status"
            className={cn("inline-flex items-center gap-2", stale && "rounded-control bg-warning-surface px-3 py-1 font-semibold text-warning")}
            data-testid="display-updated"
          >
            {stale ? m.display.stale : null} {t(m.display.updated, { time: formatTime(new Date(lastOk).toISOString(), tag) })}
          </span>
        ) : null}
      </footer>
    </main>
  );
}
