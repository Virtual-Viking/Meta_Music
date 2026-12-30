import { useEffect, useRef, useState } from "react";
import shader from "./deck.glsl?raw";
import { coverUrl, player, type Track } from "./player";
import { THEMES, VINYLS, useLook, type Theme, type Vinyl } from "./theme";
import { Cover, accent } from "./ui";

// Everything is measured on a 1000 x 1000 deck, as in deck.glsl.
const CENTRE = { x: 455, y: 500 };
const PIVOT = { x: 885, y: 165 };
const ARM = 560;
const GROOVE = { first: 350, last: 178, rest: 432 };
const TURN = Math.PI * 2;
const SPEED = TURN / 1.8; // 33⅓ rpm
const FINISH: Record<Theme, number> = { cover: 0, black: 1, graphite: 1, silver: 0, blue: 0, brown: 2, white: 1 };

const reach = Math.hypot(PIVOT.x - CENTRE.x, PIVOT.y - CENTRE.y);
const towardsCentre = Math.atan2(CENTRE.y - PIVOT.y, CENTRE.x - PIVOT.x);

/** How far to swing the arm so the needle sits at this distance from the centre. */
const swing = (radius: number) =>
  towardsCentre - Math.acos((reach ** 2 + ARM ** 2 - radius ** 2) / (2 * reach * ARM)) - Math.PI / 2;

type Colour = [number, number, number];
const pen = document.createElement("canvas").getContext("2d")!;
/** Any CSS colour as linear light. */
function linear(css: string): Colour {
  pen.fillStyle = "#888";
  pen.fillStyle = css;
  const value = parseInt(String(pen.fillStyle).slice(1), 16);
  return [value >> 16, (value >> 8) & 255, value & 255].map((v) => (v / 255) ** 2.2) as Colour;
}
/** The same hue, strong enough for a coloured record even when the cover is dark. */
function vivid(css: string): Colour {
  const colour = linear(css), top = Math.max(...colour, 0.001), low = Math.min(...colour);
  return colour.map((v) => ((v - low * 0.6) / (top - low * 0.6)) * 0.62) as Colour;
}

interface Look { deck: Colour; vinyl: Colour; glow: Colour; finish: number; kind: number }
function describe(track: Track, theme: Theme, vinyl: Vinyl): Look {
  const { colour } = VINYLS[vinyl], own = THEMES[theme];
  return {
    deck: linear(own.deck),
    vinyl: colour === "cover" ? vivid(track.colour ?? own.accent) : colour === "theme" ? vivid(own.accent) : linear(colour),
    // The ring glows on a dark well in every theme, so it stays bright in the white one too.
    glow: linear((theme === "cover" && accent(track.colour)) || (theme === "white" ? "#9ea2ff" : own.accent)),
    finish: FINISH[theme],
    kind: vinyl.startsWith("liquid") ? 2 : vinyl.startsWith("marble") ? 1 : 0,
  };
}

function build(gl: WebGL2RenderingContext) {
  const program = gl.createProgram();
  const add = (type: number, source: string) => {
    const part = gl.createShader(type)!;
    gl.shaderSource(part, source);
    gl.compileShader(part);
    if (!gl.getShaderParameter(part, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(part) ?? "shader");
    gl.attachShader(program, part);
  };
  add(gl.VERTEX_SHADER, "#version 300 es\nvoid main(){gl_Position=vec4(vec2(gl_VertexID&1,gl_VertexID>>1)*4.-1.,0,1);}");
  add(gl.FRAGMENT_SHADER, shader);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) ?? "program");
  gl.useProgram(program);
  const cache = new Map<string, WebGLUniformLocation | null>();
  return (name: string) => {
    if (!cache.has(name)) cache.set(name, gl.getUniformLocation(program, name));
    return cache.get(name)!;
  };
}

export function Turntable({ track, playing }: { track: Track; playing: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const { theme, vinyl } = useLook();
  const [flat, setFlat] = useState(false); // no WebGL
  const look = describe(track, theme, vinyl);
  const live = useRef({ playing, look, changed: true, setLabel: (_: TexImageSource) => {} });
  live.current.playing = playing;
  live.current.look = look;
  live.current.changed = true;

  useEffect(() => {
    if (flat) return;
    const canvas = document.createElement("canvas");
    canvas.setAttribute("aria-hidden", "true");
    const gl = canvas.getContext("webgl2", { antialias: false, powerPreference: "high-performance" });
    if (!gl) return setFlat(true);
    let at: ReturnType<typeof build>;
    try { at = build(gl); } catch (error) { console.error(error); return setFlat(true); }
    host.current!.prepend(canvas);
    const lost = () => setFlat(true);
    canvas.addEventListener("webglcontextlost", lost);

    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([40, 42, 48, 255]));
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.generateMipmap(gl.TEXTURE_2D);
    live.current.setLabel = (image) => {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
      gl.generateMipmap(gl.TEXTURE_2D);
      live.current.changed = true;
    };

    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const levels = new Float32Array(60);
    let speed = live.current.playing && !still ? 1 : 0, wet = speed;
    let spin = 0, liquid = 0, flow = 0, angle = swing(GROOVE.rest);
    let frame = 0, before = performance.now();
    const resize = new ResizeObserver(() => {
      const pixels = Math.min(1500, Math.round(canvas.clientWidth * Math.min(devicePixelRatio, 2)));
      canvas.width = canvas.height = Math.max(1, pixels);
      live.current.changed = true;
    });
    resize.observe(canvas);

    const draw = (now: number) => {
      frame = requestAnimationFrame(draw);
      const elapsed = Math.min(0.1, (now - before) / 1000);
      before = now;
      const { playing, look } = live.current;
      // The platter gathers speed and coasts to a stop like a real one. Liquid follows later.
      const goal = playing && !still ? 1 : 0;
      const towards = (value: number, target: number, rate: number) => {
        const next = value + (target - value) * (1 - Math.exp(-elapsed * rate));
        return Math.abs(target - next) < 0.004 ? target : next;
      };
      speed = towards(speed, goal, 3.5);
      wet = towards(wet, speed, 1.1);
      spin = (spin + elapsed * speed * SPEED) % TURN;
      liquid = (liquid + elapsed * wet * SPEED) % TURN;
      flow += elapsed * wet;

      const progress = player.duration ? player.time / player.duration : 0;
      const target = swing(playing ? GROOVE.first + (GROOVE.last - GROOVE.first) * progress : GROOVE.rest);
      const moved = (target - angle) * (still ? 1 : 1 - Math.exp(-elapsed * 4.5));
      angle += moved;
      if (!still) player.spectrum(levels);

      // Nothing is drawn while nothing moves.
      if (!live.current.changed && !speed && !wet && Math.abs(moved) < 0.00002 && !levels.some((v) => v > 0.004)) return;
      live.current.changed = false;
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.uniform2f(at("size"), canvas.width, canvas.height);
      gl.uniform3fv(at("deck"), look.deck);
      gl.uniform3fv(at("vinyl"), look.vinyl);
      gl.uniform3fv(at("glow"), look.glow);
      gl.uniform1i(at("finish"), look.finish);
      gl.uniform1i(at("kind"), look.kind);
      gl.uniform1f(at("spin"), spin);
      gl.uniform1f(at("liquid"), liquid);
      gl.uniform1f(at("flow"), flow);
      gl.uniform1f(at("arm"), angle);
      gl.uniform1fv(at("levels"), levels);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    frame = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
      canvas.removeEventListener("webglcontextlost", lost);
      canvas.remove();
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    };
  }, [flat]);

  // The cover is the record's label.
  useEffect(() => {
    let current = true;
    const blank = () => {
      const card = document.createElement("canvas");
      card.width = card.height = 512;
      const ink = card.getContext("2d")!;
      ink.fillStyle = track.colour ?? "#4a4f5a";
      ink.fillRect(0, 0, 512, 512);
      ink.fillStyle = "rgb(255 255 255 / 0.8)";
      ink.font = "600 120px 'Segoe UI', sans-serif";
      ink.textAlign = "center";
      ink.fillText((track.album ?? track.title).slice(0, 1).toUpperCase(), 256, 180);
      live.current.setLabel(card);
    };
    if (!track.has_art) blank();
    else {
      const image = new Image();
      image.src = coverUrl(track, 1200);
      image.decode().then(() => { if (current) live.current.setLabel(image); }, () => { if (current) blank(); });
    }
    return () => { current = false; };
  }, [track.id, track.art_stamp, flat]);

  return (
    <div className="deck" ref={host}>
      {flat && <div className={`flat-record ${playing ? "turning" : ""}`}><Cover key={track.id} track={track} size={1200} /></div>}
      <button className="power" onClick={player.toggle} aria-label={playing ? "Stop the record" : "Start the record"}>
        <i className={playing ? "lit" : ""} />{playing ? "Stop" : "Start"}
      </button>
    </div>
  );
}
