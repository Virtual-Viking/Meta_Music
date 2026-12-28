import { useEffect, useRef } from "react";
import { player, type Track } from "./player";
import { Cover } from "./ui";

// Everything is measured on a 1000 x 1000 deck.
const CENTRE = { x: 455, y: 500 };
const PIVOT = { x: 885, y: 165 };
const ARM = 560;
const RING = 398;
const GROOVE = { first: 350, last: 178, rest: 432 };
const BARS = 120;

const reach = Math.hypot(PIVOT.x - CENTRE.x, PIVOT.y - CENTRE.y);
const towardsCentre = Math.atan2(CENTRE.y - PIVOT.y, CENTRE.x - PIVOT.x);

/** How far to swing the arm so the needle sits at this distance from the centre. */
const swing = (radius: number) => {
  const angle = Math.acos((reach ** 2 + ARM ** 2 - radius ** 2) / (2 * reach * ARM));
  return ((towardsCentre - angle) * 180) / Math.PI - 90;
};

export function Turntable({ track, playing, accent }: { track: Track; playing: boolean; accent: string }) {
  const record = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const arm = useRef<SVGGElement>(null);
  const live = useRef({ playing, accent });
  live.current = { playing, accent };

  useEffect(() => {
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const spin = record.current!.animate(
      [{ transform: "rotate(0deg)" }, { transform: "rotate(360deg)" }], { duration: 1800, iterations: Infinity }); // 33⅓ rpm
    let speed = live.current.playing && !still ? 1 : 0;
    spin.playbackRate = speed;

    const context = canvas.current!.getContext("2d")!;
    const levels = new Float32Array(BARS / 2);
    let scale = 1, frame = 0, before = performance.now();
    let angle = swing(GROOVE.rest);
    const resize = new ResizeObserver(() => {
      const pixels = Math.round(canvas.current!.clientWidth * Math.min(devicePixelRatio, 2));
      canvas.current!.width = canvas.current!.height = pixels;
      scale = pixels / 1000;
    });
    resize.observe(canvas.current!);

    const draw = (now: number) => {
      const elapsed = Math.min(0.1, (now - before) / 1000);
      before = now;
      // The platter gathers speed and coasts to a stop like a real one.
      const goal = live.current.playing && !still ? 1 : 0;
      if (speed !== goal) {
        speed += (goal - speed) * (1 - Math.exp(-elapsed * 3.500));
        if (Math.abs(goal - speed) < 0.004) speed = goal;
        spin.playbackRate = speed;
      }
      const progress = player.duration ? player.time / player.duration : 0;
      const radius = live.current.playing ? GROOVE.first + (GROOVE.last - GROOVE.first) * progress : GROOVE.rest;
      angle += (swing(radius) - angle) * (still ? 1 : 1 - Math.exp(-elapsed * 4.500));
      arm.current!.style.transform = `rotate(${angle.toFixed(3)}deg)`;

      if (!still) {
        player.spectrum(levels);
        context.setTransform(scale, 0, 0, scale, 0, 0);
        context.clearRect(0, 0, 1000, 1000);
        context.lineCap = "round";
        context.lineWidth = 6;
        context.strokeStyle = live.current.accent;
        context.beginPath();
        for (let i = 0; i < BARS; i++) {
          // Mirrored left and right, with bass at the bottom.
          const level = levels[i < BARS / 2 ? i : BARS - 1 - i];
          const turn = Math.PI / 2 + ((i + 0.5) / BARS) * Math.PI * 2;
          const length = 1 + level * 46;
          const x = Math.cos(turn), y = Math.sin(turn);
          context.moveTo(CENTRE.x + x * RING, CENTRE.y + y * RING);
          context.lineTo(CENTRE.x + x * (RING + length), CENTRE.y + y * (RING + length));
        }
        context.stroke();
      }
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
      spin.cancel();
    };
  }, []);

  return (
    <div className="deck">
      <canvas ref={canvas} aria-hidden="true" />
      <div className="platter">
        <div className="record" ref={record}>
          <Cover key={track.id} track={track} size={1200} className="label" />
        </div>
        <div className="sheen" />
        <div className="spindle" />
      </div>
      <svg className="tonearm" viewBox="0 0 1000 1000" aria-hidden="true">
        <defs>
          <linearGradient id="metal" x1="0" x2="1">
            <stop offset="0" stopColor="#6d727b" /><stop offset=".45" stopColor="#f1f3f6" /><stop offset="1" stopColor="#7b808a" />
          </linearGradient>
          <radialGradient id="knob"><stop offset="0" stopColor="#dfe2e7" /><stop offset=".6" stopColor="#8d929b" /><stop offset="1" stopColor="#4a4e56" /></radialGradient>
        </defs>
        <circle cx={PIVOT.x} cy={PIVOT.y} r="78" fill="#17191d" />
        <circle cx={PIVOT.x} cy={PIVOT.y} r="77" fill="none" stroke="#fff" strokeOpacity=".16" strokeWidth="2" />
        <g ref={arm} style={{ transformOrigin: `${PIVOT.x}px ${PIVOT.y}px` }}>
          <rect x="860" y="52" width="50" height="62" rx="9" fill="url(#metal)" />
          <path d="M885 100V560q0 26-6 48l-8 34" fill="none" stroke="url(#metal)" strokeWidth="15" strokeLinecap="round" />
          <path d="M885 100V560" stroke="#fff" strokeOpacity=".5" strokeWidth="3" />
          <g transform="rotate(12 873 640)">
            <rect x="850" y="632" width="46" height="88" rx="8" fill="#1b1d22" stroke="#7b808a" strokeWidth="2" />
            <rect x="862" y="648" width="22" height="30" rx="3" fill="#9aa0aa" />
          </g>
          <circle cx={PIVOT.x} cy={PIVOT.y} r="40" fill="url(#knob)" />
        </g>
      </svg>
      <button className="power" onClick={player.toggle} aria-label={playing ? "Stop the record" : "Start the record"}>
        <i className={playing ? "lit" : ""} />{playing ? "Stop" : "Start"}
      </button>
    </div>
  );
}
