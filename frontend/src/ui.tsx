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
  library: <path d="M4 5v14M8 5v14M12 5.500l4.500-1 3.500 14-4.500 1.100z" />,
  youtube: <><circle cx="12" cy="12" r="9" /><path d="M10 8.500v7l5.500-3.500z" fill="currentColor" /></>,
  collection: <><path d="M4 8h16l-1.200 11.500H5.200zM8.500 8V7a3.500 3.500 0 0 1 7 0v1" /></>,
  inbox: <path d="M4 13.500 6.500 5h11l2.500 8.500V19H4zM4 13.500h4.500l1.200 2.500h4.600l1.200-2.500H20" />,
  review: <><circle cx="12" cy="12" r="9" /><path d="m8 12.300 2.800 2.700L16 9.500" /></>,
  history: <><path d="M4 12a8 8 0 1 0 2.600-5.900M4 4.500V8.500h4M12 7.500V12l3 2" /></>,
  share: <><circle cx="6.500" cy="12" r="2.500" /><circle cx="17" cy="6" r="2.500" /><circle cx="17" cy="18" r="2.500" /><path d="m8.700 10.800 6.100-3.500M8.700 13.200l6.100 3.500" /></>,
  settings: <><circle cx="12" cy="12" r="3" /><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.600 5.600l2.100 2.100M16.300 16.300l2.100 2.100M18.400 5.600l-2.100 2.100M7.700 16.300l-2.100 2.100" /></>,
  remove: <path d="M5 7h14M9.500 7V4.500h5V7M7 7l.8 12.500h8.400L17 7M10.300 10.500v5.500M13.700 10.500v5.500" />,
  search: <><circle cx="11" cy="11" r="6.500" /><path d="m16 16 4.500 4.500" /></>,
};

export type IconName = keyof typeof PATHS;
export const Icon = ({ name }: { name: IconName }) => (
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

/** A readable accent based on the artwork. */
export function accent(colour: string | null | undefined): string | undefined {
  if (!colour) return undefined;
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(colour.slice(i, i + 2), 16) / 255);
  const max = Math.max(r, g, b), min = Math.min(r, g, b), delta = max - min;
  const tone = (max + min) / 2;
  const saturation = delta ? delta / (1 - Math.abs(2 * tone - 1)) : 0;
  const hue = !delta ? 0 : max === r ? ((g - b) / delta + 6) % 6 : max === g ? (b - r) / delta + 2 : (r - g) / delta + 4;
  return `hsl(${Math.round(hue * 60)} ${Math.round(Math.min(saturation, 0.85) * 100)}% ${Math.round(Math.max(0.68, Math.min(tone, 0.82)) * 100)}%)`;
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
