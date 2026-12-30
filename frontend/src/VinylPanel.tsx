import { THEMES, VINYLS, setLook, useLook, type Vinyl } from "./theme";
import type { Track } from "./player";

export function VinylPanel({ track }: { track: Track }) {
  const { vinyl, theme } = useLook();
  return (
    <div className="vinyls" role="group" aria-label="Record">
      {(Object.keys(VINYLS) as Vinyl[]).map((key) => {
        const { name, colour } = VINYLS[key];
        const shown = colour === "cover" ? track.colour ?? THEMES[theme].accent : colour === "theme" ? THEMES[theme].accent : colour;
        return (
          <button key={key} aria-pressed={vinyl === key} onClick={() => setLook({ vinyl: key })}>
            <i className={key.split("-")[0]} style={{ "--vinyl": shown } as React.CSSProperties} />{name}
          </button>
        );
      })}
    </div>
  );
}
