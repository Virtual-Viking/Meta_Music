import { useEffect, useRef, useState } from "react";
import { request } from "./api";
import { player, type Track } from "./player";

interface Lyrics { lines: { time: number; text: string }[]; plain: string | null; instrumental: boolean }

export function LyricsPanel({ track }: { track: Track }) {
  const [lyrics, setLyrics] = useState<Lyrics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState(-1);
  const box = useRef<HTMLDivElement>(null);
  const touched = useRef(0);

  useEffect(() => {
    let live = true;
    setLyrics(null);
    setError(null);
    setActive(-1);
    touched.current = 0;
    request<Lyrics>("GET", `/library/${track.id}/lyrics`).then(
      (next) => { if (live) setLyrics(next); }, (e: Error) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [track.id]);

  useEffect(() => {
    if (!lyrics?.lines.length) return;
    const follow = () => {
      const now = player.time + 0.2;
      setActive(lyrics.lines.filter((line) => line.time <= now).length - 1);
    };
    follow();
    const timer = setInterval(follow, 150);
    return () => clearInterval(timer);
  }, [lyrics]);

  useEffect(() => {
    const panel = box.current;
    const line = panel?.querySelector<HTMLElement>('[aria-current="true"]');
    // Leave the panel alone for a moment after the listener scrolls it.
    if (!panel || !line || Date.now() - touched.current < 4000) return;
    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    panel.scrollTo({ top: line.offsetTop - panel.clientHeight / 2 + line.offsetHeight / 2, behavior: calm ? "auto" : "smooth" });
  }, [active]);

  const note = error ?? (!lyrics ? "Looking for lyrics…" : lyrics.instrumental ? "This track is instrumental."
    : !lyrics.lines.length && !lyrics.plain ? "No lyrics found for this track." : null);
  if (note) return <div className="lyrics"><p className="muted">{note}</p></div>;
  const touch = () => { touched.current = Date.now(); };
  return (
    <div className="lyrics" ref={box} onWheel={touch} onPointerDown={touch} tabIndex={0} aria-label="Lyrics">
      {lyrics!.lines.length
        ? lyrics!.lines.map((line, i) => (
          <button key={i} aria-current={i === active} onClick={() => { touched.current = 0; player.seek(line.time); }}>{line.text || "♪"}</button>
        ))
        : <p className="plain">{lyrics!.plain}</p>}
    </div>
  );
}
