import { useEffect, useRef, useState } from "react";
import { clock, request } from "./api";
import { EqualiserPanel } from "./EqualiserPanel";
import { LyricsPanel } from "./LyricsPanel";
import { player, usePlayer } from "./player";
import { Turntable } from "./Turntable";
import { useLook } from "./theme";
import { VinylPanel } from "./VinylPanel";
import { Cover, IconButton, Quality, Seek, Volume, accent } from "./ui";

export function Controls({ large = false }: { large?: boolean }) {
  const { playing, shuffle, repeat } = usePlayer();
  const repeatLabel = { off: "Repeat off", all: "Repeating all", one: "Repeating this track" }[repeat];
  return (
    <div className={`controls ${large ? "large" : ""}`}>
      <IconButton icon="shuffle" label="Shuffle" on={shuffle} onClick={player.toggleShuffle} />
      <IconButton icon="previous" label="Previous" onClick={player.previous} />
      <IconButton icon={playing ? "pause" : "play"} label={playing ? "Pause" : "Play"} className="play" onClick={player.toggle} />
      <IconButton icon="next" label="Next" onClick={player.next} />
      <IconButton icon="repeat" label={repeatLabel} on={repeat !== "off"} onClick={player.cycleRepeat}>
        {repeat === "one" && <sup>1</sup>}
      </IconButton>
    </div>
  );
}

export function PlayerBar({ onOpen }: { onOpen: () => void }) {
  const { queue, index, volume, error } = usePlayer();
  const { theme } = useLook();
  const track = queue[index];
  if (!track) return null;
  return (
    <div className="player-bar glass" style={{ "--accent": theme === "cover" ? accent(track.colour) : undefined } as React.CSSProperties}>
      <button className="bar-track" onClick={onOpen} aria-label={`Open player: ${track.title} by ${track.artist}`}>
        <Cover key={track.id} track={track} size={96} />
        <span className="song-name">
          <span className="clip">{track.title}</span>
          <small className="clip">{error ?? track.artist}</small>
        </span>
      </button>
      <Controls />
      <Seek />
      <Quality track={track} />
      <Volume value={volume} />
      <IconButton icon="expand" label="Open full-screen player" onClick={onOpen} />
    </div>
  );
}

export function NowPlaying({ desktop, onClose }: { desktop: boolean; onClose: () => void }) {
  const { queue, index, playing, volume, error, outputRate } = usePlayer();
  const { theme } = useLook();
  const [tab, setTab] = useState<"equaliser" | "lyrics" | "queue" | "vinyl">("equaliser");
  const [full, setFull] = useState(false);
  const fullRef = useRef(false);
  const root = useRef<HTMLDivElement>(null);
  const track = queue[index];

  const toggleFull = async () => {
    fullRef.current = !fullRef.current;
    setFull(fullRef.current);
    if (desktop) await request("POST", "/window/fullscreen").catch(() => undefined);
    else if (fullRef.current) await document.documentElement.requestFullscreen().catch(() => undefined);
    else if (document.fullscreenElement) await document.exitFullscreen();
  };

  useEffect(() => {
    root.current?.focus();
    const key = (event: KeyboardEvent) => {
      if (event.key === "F11") { event.preventDefault(); toggleFull(); }
      if (event.key === "Escape") {
        if (fullRef.current) toggleFull();
        else onClose();
      }
    };
    addEventListener("keydown", key);
    return () => {
      removeEventListener("keydown", key);
      if (fullRef.current) toggleFull();
    };
  }, []);

  if (!track) return null;
  return (
    <div className="now-playing" ref={root} tabIndex={-1} role="dialog" aria-label="Player"
      style={{ "--accent": theme === "cover" ? accent(track.colour) : undefined } as React.CSSProperties}>
      <div className="now-top">
        <IconButton icon="down" label="Close player" onClick={onClose} />
        <span className="muted">{track.album ?? "Single"}</span>
        <IconButton icon="expand" label={full ? "Leave full screen" : "Full screen"} on={full} onClick={toggleFull} />
      </div>
      <div className="now-body">
        <Turntable track={track} playing={playing} />
        <div className="now-side">
          <div>
            <h1>{track.title}</h1>
            <p className="now-artist">{track.artist}</p>
            <Quality track={track} full />
          </div>
          {error && <p className="banner bad" role="alert">{error}</p>}
          <Seek />
          <div className="now-controls">
            <Controls large />
            <Volume value={volume} />
          </div>
          <div className="now-panel">
            <div className="segmented" role="group" aria-label="Panel">
              <button aria-pressed={tab === "equaliser"} onClick={() => setTab("equaliser")}>Equaliser</button>
              <button aria-pressed={tab === "lyrics"} onClick={() => setTab("lyrics")}>Lyrics</button>
              <button aria-pressed={tab === "queue"} onClick={() => setTab("queue")}>Up next</button>
              <button aria-pressed={tab === "vinyl"} onClick={() => setTab("vinyl")}>Vinyl</button>
            </div>
            {tab === "equaliser" ? <EqualiserPanel /> : tab === "lyrics" ? <LyricsPanel track={track} /> : tab === "vinyl" ? <VinylPanel track={track} /> : (
              <ol className="queue">
                {queue.slice(index + 1, index + 51).map((t, i) => (
                  <li key={`${t.id}-${i}`}>
                    <button className="song" onClick={() => player.jump(index + 1 + i)}>
                      <Cover track={t} size={96} />
                      <span className="song-name"><span className="clip">{t.title}</span><small className="clip">{t.artist}</small></span>
                      <span className="num">{clock(t.duration)}</span>
                    </button>
                  </li>
                ))}
                {index + 1 >= queue.length && <li className="muted">This is the last track.</li>}
              </ol>
            )}
          </div>
          {outputRate && <p className="output muted">Windows output: {+(outputRate / 1000).toFixed(1)} kHz</p>}
        </div>
      </div>
    </div>
  );
}
