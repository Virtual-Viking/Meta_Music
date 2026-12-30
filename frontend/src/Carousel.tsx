import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { Album } from "./Library";
import { player } from "./player";
import { Cover, Icon, Quality, isPale } from "./ui";

const REACH = 9; // albums drawn on each side

/** A shelf of 3D sleeves with printed spines. Position is a decimal that glides to its target. */
export function Carousel({ albums, start, onCentre, onOpen }: {
  albums: Album[]; start: number; onCentre: (index: number) => void; onOpen: (album: Album) => void;
}) {
  const stage = useRef<HTMLDivElement>(null);
  const items = useRef(new Map<number, HTMLElement>());
  const position = useRef(start);
  const target = useRef(start);
  const frame = useRef(0);
  const size = useRef(320);
  const [centre, setCentre] = useState(start);
  const last = albums.length - 1;
  const clamp = (value: number) => Math.max(0, Math.min(last, value));

  const place = useCallback(() => {
    const s = size.current;
    for (const [index, element] of items.current) {
      const offset = index - position.current;
      const away = Math.abs(offset), side = Math.sign(offset), near = Math.min(away, 1);
      const x = side * (near * s * 0.68 + Math.max(0, away - 1) * s * 0.33);
      element.style.transform =
        `translate3d(${x}px, 0, ${-near * s * 0.3}px) rotateY(${-side * near * 66}deg)`;
      element.style.opacity = String(Math.max(0, Math.min(1, REACH - 1 - away)));
      const disc = element.querySelector<HTMLElement>(".sleeve-disc")!;
      const out = Math.max(0, 1 - away * 2.5);
      disc.style.visibility = out ? "visible" : "hidden";
      disc.style.transform = `translate3d(${out * 36}%, 0, -10px) rotate(${out * 90}deg)`;
    }
  }, []);

  const animate = useCallback(() => {
    if (frame.current) return;
    let before = performance.now();
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const step = (now: number) => {
      const gap = target.current - position.current;
      const elapsed = Math.min(0.05, (now - before) / 1000);
      before = now;
      position.current += still || Math.abs(gap) < 0.001 ? gap : gap * (1 - Math.exp(-elapsed * 9));
      setCentre(Math.round(position.current));
      place();
      frame.current = position.current === target.current ? 0 : requestAnimationFrame(step);
    };
    frame.current = requestAnimationFrame(step);
  }, [place]);

  const go = (value: number) => {
    target.current = clamp(value);
    animate();
  };

  useLayoutEffect(place); // newly drawn albums need a position straight away
  useEffect(() => onCentre(centre), [centre]);
  useEffect(() => {
    if (target.current > last) go(last);
  }, [last]);

  useEffect(() => {
    const element = stage.current!;
    const resize = new ResizeObserver(() => {
      size.current = Math.max(170, Math.min(element.clientHeight * 0.76, element.clientWidth * (element.clientWidth < element.clientHeight * 1.2 ? 0.58 : 0.4), 760));
      element.style.setProperty("--sleeve", `${size.current}px`);
      place();
    });
    resize.observe(element);

    let settle = 0;
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      const amount = Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY;
      go(target.current + Math.max(-1, Math.min(1, amount / 100)));
      clearTimeout(settle);
      settle = window.setTimeout(() => go(Math.round(target.current)), 140);
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => {
      resize.disconnect();
      element.removeEventListener("wheel", wheel);
      clearTimeout(settle);
      cancelAnimationFrame(frame.current);
      frame.current = 0;
    };
  }, [last]);

  const drag = useRef<{ x: number; from: number; moved: boolean; speed: number; lastX: number; at: number } | null>(null);
  const suppressClick = useRef(false);
  const release = () => {
    if (drag.current?.moved) {
      const idle = performance.now() - drag.current.at > 80;
      go(Math.round(target.current - (idle ? 0 : drag.current.speed * 0.35)));
      suppressClick.current = true;
      setTimeout(() => { suppressClick.current = false; }, 0);
    }
    drag.current = null;
  };

  const album = albums[Math.min(centre, last)];
  const visible = [];
  for (let i = Math.max(0, centre - REACH); i <= Math.min(last, centre + REACH); i++) visible.push(i);

  return (
    <div className="carousel">
      <div ref={stage} className="stage" tabIndex={0} role="group" aria-roledescription="carousel" aria-label="Albums"
        onKeyDown={(e) => {
          const moves: Record<string, number> = {
            ArrowLeft: Math.round(target.current) - 1, ArrowRight: Math.round(target.current) + 1, Home: 0, End: last,
          };
          if (e.key in moves) { e.preventDefault(); go(moves[e.key]); }
          if (e.key === "Enter") onOpen(album);
        }}
        onPointerDown={(e) => {
          if (e.button === 0) drag.current = { x: e.clientX, from: target.current, moved: false, speed: 0, lastX: e.clientX, at: performance.now() };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d) return;
          if (!d.moved && Math.abs(e.clientX - d.x) < 6) return;
          if (!d.moved) { d.moved = true; stage.current!.setPointerCapture(e.pointerId); }
          const now = performance.now();
          d.speed = ((e.clientX - d.lastX) / Math.max(1, now - d.at)) * 6;
          d.lastX = e.clientX;
          d.at = now;
          go(d.from - (e.clientX - d.x) / (size.current * 0.36));
        }}
        onPointerUp={release} onPointerCancel={release}>
        <div className="shelf">
          {visible.map((i) => (
            <div key={albums[i].key} className="sleeve" aria-hidden={i !== centre}
              ref={(element) => {
                if (!element) return;
                items.current.set(i, element);
                return () => { if (items.current.get(i) === element) items.current.delete(i); };
              }}
              onClick={() => {
                if (suppressClick.current) return;
                if (i === centre) onOpen(albums[i]);
                else go(i);
              }}>
              <div className="sleeve-disc"><Cover track={albums[i].tracks[0]} size={96} /></div>
              <Cover track={albums[i].tracks[0]} size={innerHeight * devicePixelRatio > 1900 ? 2400 : innerHeight * devicePixelRatio > 900 ? 1200 : 600} className="sleeve-front" />
              {(["left", "right"] as const).map((side) => (
                <div key={side} className={`spine ${side} ${isPale(albums[i].tracks[0].colour) ? "pale" : ""}`} style={{ backgroundColor: albums[i].tracks[0].colour ?? "#3a3f4b" }}>
                  <span><b>{albums[i].title}</b> {albums[i].artist}</span>
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>
      <div className="caption">
        <h2>{album.title}</h2>
        <p>{album.artist}{album.year && ` · ${album.year}`}</p>
        <div className="caption-row">
          <button className="primary" onClick={() => player.play(album.tracks, 0)}><Icon name="play" />Play</button>
          <button onClick={() => onOpen(album)}>{album.tracks.length} {album.tracks.length === 1 ? "track" : "tracks"}</button>
          <Quality track={album.tracks[0]} />
        </div>
      </div>
    </div>
  );
}
