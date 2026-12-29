import { useEffect, useRef, useState, type ReactNode } from "react";
import { clock } from "./api";
import { coverUrl, player, type Track } from "./player";

const PATHS = {
  play: <path d="M8 5.5v13l11-6.5z" fill="currentColor" />,
  pause: <path d="M7.5 5.5v13M16.5 5.5v13" strokeWidth="4" />,
  next: <><path d="M5 6v12l9.5-6z" fill="currentColor" /><path d="M18 6v12" strokeWidth="2.6" /></>,
  previous: <><path d="M19 6v12l-9.5-6z" fill="currentColor" /><path d="M6 6v12" strokeWidth="2.6" /></>,
  shuffle: <path d="M3 7h3.5c4 0 6 10 10 10H21M3 17h3.5c1.6 0 2.8-1.6 3.9-3.6M13 9.8C14 8.200 15.200 7 16.500 7H21M18.500 4.500 21 7l-2.500 2.500M18.500 14.500 21 17l-2.500 2.500" />,
  repeat: <path d="M4 11V9.500A2.500 2.500 0 0 1 6.500 7H19M16.500 4.500 19 7l-2.500 2.500M20 13v1.500a2.500 2.500 0 0 1-2.500 2.500H5M7.500 19.500 5 17l2.500-2.500" />,
  volume: <><path d="M4 9.500v5h3.500L12 18.500v-13L7.500 9.500z" fill="currentColor" /><path d="M15.500 9a4.200 4.200 0 0 1 0 6M18 6.500a8 8 0 0 1 0 11" /></>,
  down: <path d="m6 9.500 6 6 6-6" />,
  back: <path d="m14.500 6-6 6 6 6" />,
  expand: <path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />,
  sliders: <path d="M6 4v7M6 15v5M12 4v3M12 11v9M18 4v9M18 17v3M3.500 13h5M9.500 9h5M15.500 15h5" />,
  search: <><circle cx="11" cy="11" r="6.500" /><path d="m16 16 4.500 4.500" /></>,
};

export const Icon = ({ name }: { name: keyof typeof PATHS }) => (
  <svg className="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{PATHS[name]}</svg>
);

export function IconButton({ icon, label, onClick, on, className = "", children }: {
  icon: keyof typeof PATHS; label: string; onClick: () => void; on?: boolean; className?: string; children?: ReactNode;
}) {
  return (
    <button className={`icon-button ${className}`} aria-label={label} title={label} aria-pressed={on} onClick={onClick}>
      <Icon name={icon} />{children}
    </button>
  );
}

export function Cover({ track, size, className = "" }: { track: Track; size: number; className?: string }) {
  const [failed, setFailed] = useState(false);
  if (!track.has_art || failed) {
    return (
      <span className={`cover blank ${className}`} style={{ background: tint(track.title + track.artist) }}>
        {(track.album ?? track.title).slice(0, 1).toUpperCase()}
      </span>
    );
  }
  return <img className={`cover ${className}`} src={coverUrl(track, size)} alt="" draggable={false}
    loading="lazy" decoding="async" onError={() => setFailed(true)} />;
}

export const tint = (text: string) => {
  let hash = 0;
  for (const c of text) hash = (hash * 31 + c.charCodeAt(0)) % 360;
  return `linear-gradient(145deg, hsl(${hash} 32% 42%), hsl(${(hash + 40) % 360} 38% 22%))`;
};

/** A readable accent based on the artwork, bright enough for dark backgrounds. */
export function accent(colour: string | null | undefined): string {
  if (!colour) return "#f2b84b";
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(colour.slice(i, i + 2), 16) / 255);
  const max = Math.max(r, g, b), min = Math.min(r, g, b), delta = max - min;
  const light = (max + min) / 2;
  const saturation = delta ? delta / (1 - Math.abs(2 * light - 1)) : 0;
  const hue = !delta ? 0 : max === r ? ((g - b) / delta + 6) % 6 : max === g ? (b - r) / delta + 2 : (r - g) / delta + 4;
  return `hsl(${Math.round(hue * 60)} ${Math.round(Math.min(saturation, 0.85) * 100)}% ${Math.round(Math.max(0.68, Math.min(light, 0.82)) * 100)}%)`;
}

/** Whether dark text reads better than white on this colour. */
export const isPale = (colour: string | null) => {
  if (!colour) return false;
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(colour.slice(i, i + 2), 16));
  return r * 0.299 + g * 0.587 + b * 0.114 > 150;
};

const khz = (rate: number) => `${+(rate / 1000).toFixed(1)} kHz`;

export function qualityOf(track: Track) {
  const hiRes = track.lossless && (track.sample_rate ?? 0) > 48000;
  const detail = track.lossless
    ? [track.bit_depth && `${track.bit_depth}-bit`, track.sample_rate && khz(track.sample_rate)].filter(Boolean).join(" / ")
    : track.bitrate ? `${Math.round(track.bitrate / 1000)} kbps` : "";
  return { tier: hiRes ? "Hi-Res Lossless" : track.lossless ? "Lossless" : null, hiRes, detail, codec: track.codec };
}

export function Quality({ track, full = false }: { track: Track; full?: boolean }) {
  const { tier, hiRes, detail, codec } = qualityOf(track);
  return (
    <span className="quality" title={[tier, codec, detail].filter(Boolean).join(" · ")}>
      {tier && (
        <span className={`badge-hq ${hiRes ? "hires" : ""}`}>
          <svg viewBox="0 0 22 12" aria-hidden="true"><path d={hiRes
            ? "M1 6c1.200-6.500 2.400-6.500 3.600 0s2.400 6.500 3.600 0 2.400-6.500 3.600 0 2.400 6.500 3.600 0 2.400-6.500 3.600 0"
            : "M2 6c2-6.500 4-6.500 6 0s4 6.500 6 0 4-6.500 6 0"} /></svg>
          {full ? tier : hiRes ? "Hi-Res" : "Lossless"}
        </span>
      )}
      <span className="badge-codec">{codec}</span>
      {full && detail && <span className="quality-detail">{detail}</span>}
    </span>
  );
}

export function Seek() {
  const input = useRef<HTMLInputElement>(null);
  const now = useRef<HTMLSpanElement>(null);
  const left = useRef<HTMLSpanElement>(null);
  const dragging = useRef(false);

  useEffect(() => {
    // Written straight to the page, so the clock does not re-render the interface.
    const show = () => {
      const total = player.duration;
      const time = dragging.current ? Number(input.current!.value) : player.time;
      input.current!.max = String(total || 1);
      if (!dragging.current) input.current!.value = String(time);
      input.current!.style.setProperty("--fill", `${total ? (time / total) * 100 : 0}%`);
      input.current!.setAttribute("aria-valuetext", `${clock(time)} of ${clock(total)}`);
      now.current!.textContent = clock(time);
      left.current!.textContent = clock(total);
    };
    show();
    const timer = setInterval(show, 200);
    return () => clearInterval(timer);
  }, []);

  const commit = () => {
    if (!dragging.current) return;
    player.seek(Number(input.current!.value));
    dragging.current = false;
  };
  return (
    <div className="seek">
      <span ref={now} className="num" />
      <input ref={input} type="range" min="0" step="0.1" defaultValue="0" aria-label="Position in track"
        onInput={() => { dragging.current = true; }} onPointerUp={commit} onKeyUp={commit} onBlur={commit} />
      <span ref={left} className="num" />
    </div>
  );
}

export function Volume({ value }: { value: number }) {
  return (
    <label className="volume" title="Volume">
      <Icon name="volume" />
      <input type="range" min="0" max="1" step="0.01" value={value} aria-label="Volume"
        style={{ "--fill": `${value * 100}%` } as React.CSSProperties}
        onChange={(e) => player.setVolume(Number(e.target.value))} />
    </label>
  );
}

/** A button that asks once more before doing something. */
export function ConfirmButton({ children, confirm, onConfirm, className }: {
  children: ReactNode; confirm: string; onConfirm: () => void; className?: string;
}) {
  const [asking, setAsking] = useState(false);
  if (!asking) return <button type="button" className={className} onClick={() => setAsking(true)}>{children}</button>;
  return (
    <span className={`confirm ${className ?? ""}`} role="alert">
      <span>{confirm}</span>
      <button type="button" className="danger" autoFocus onClick={() => { setAsking(false); onConfirm(); }}>{children}</button>
      <button type="button" onClick={() => setAsking(false)}>Cancel</button>
    </span>
  );
}
