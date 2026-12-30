import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { request, usePoll, type Settings, type Status } from "./api";
import { CollectionPage } from "./CollectionPage";
import { History } from "./History";
import { Library } from "./Library";
import { NowPlaying, PlayerBar } from "./NowPlaying";
import { Overview } from "./Overview";
import { coverUrl, player, usePlayer, type Equaliser, type Track } from "./player";
import { Review } from "./Review";
import { restoreLook } from "./theme";
import { Icon } from "./ui";
import { SettingsPage } from "./SettingsPage";
import { SharePage } from "./SharePage";
import { YouTube } from "./YouTube";
import "./styles.css";

const PAGES = {
  library: "Library", youtube: "YouTube Music", collection: "Collection",
  inbox: "Inbox", review: "Review", history: "History", share: "Share", settings: "Settings",
};
const GROUPS: [string, (keyof typeof PAGES)[]][] = [
  ["Listen", ["library", "youtube", "collection"]],
  ["Add music", ["inbox", "review", "history"]],
  ["App", ["share", "settings"]],
];
type Page = keyof typeof PAGES;

const currentPage = (): Page => {
  const hash = location.hash.slice(1);
  return hash in PAGES ? (hash as Page) : "library";
};

/** Blurred artwork behind everything. The old one stays underneath while the new one fades in. */
function Backdrop({ track }: { track: Track | null }) {
  const [layers, setLayers] = useState<Track[]>([]);
  useEffect(() => {
    if (!track) return;
    const timer = setTimeout(() => setLayers((old) =>
      old.at(-1)?.id === track.id ? old : [...old.slice(-1), track]), 220);
    return () => clearTimeout(timer);
  }, [track]);
  return (
    <div className="backdrop" aria-hidden="true">
      {layers.map((t) => (
        <div key={t.id} style={{
          backgroundColor: t.colour ?? undefined,
          backgroundImage: t.has_art ? `url("${coverUrl(t, 96)}")` : undefined,
        }} />
      ))}
    </div>
  );
}

function App() {
  const [page, setPage] = useState<Page>(currentPage);
  const [open, setOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [tracks, setTracks] = useState<Track[] | null>(null);
  const [shelf, setShelf] = useState<Track | null>(null);
  const { data: status, error, refresh } = usePoll<Status>("/status");
  const { queue, index } = usePlayer();
  const current = queue[index] ?? null;
  const version = status?.library_version;

  useEffect(() => {
    const onHash = () => setPage(currentPage());
    addEventListener("hashchange", onHash);
    request<Settings & { volume: number; equaliser: Equaliser; theme: string; vinyl: string }>("GET", "/settings")
      .then((s) => { player.restore(s.volume, s.equaliser); restoreLook(s); }, () => undefined);
    const key = (event: KeyboardEvent) => {
      const busy = (event.target as HTMLElement).closest?.("input, select, textarea, button, a, summary");
      if (event.code === "Space" && !busy && player.current) {
        event.preventDefault();
        player.toggle();
      }
    };
    addEventListener("keydown", key);
    return () => {
      removeEventListener("hashchange", onHash);
      removeEventListener("keydown", key);
    };
  }, []);

  useEffect(() => {
    if (version === undefined) return;
    request<Track[]>("GET", "/library").then(setTracks, (e: Error) => setActionError(e.message));
  }, [version]);

  const control = async (action: string) => {
    try {
      await request("POST", `/worker/${action}`);
      setActionError(null);
    } catch (e) {
      setActionError((e as Error).message);
    }
    refresh();
  };

  const state = error ? "offline" : !status ? "loading" : !status.configured ? "setup"
    : status.paused ? "paused" : status.current ? "working" : "idle";
  const label = {
    offline: "Not running", loading: "Starting", setup: "Needs setup",
    paused: "Inbox paused", working: "Working", idle: "Watching inbox",
  }[state];
  const review = status?.counts.review ?? 0;

  return (
    <>
      <Backdrop track={(page === "library" && !open ? shelf : null) ?? current ?? shelf} />
      <div className={`shell ${current ? "has-player" : ""}`} inert={open}>
        <aside className="side glass">
          <a className="brand" href="#library" aria-label="Meta Music, library">
            <svg viewBox="0 0 32 32" aria-hidden="true"><path d="M9 13v6M14 8v16M19 11v10M24 14v4" /></svg><span>Meta Music</span>
          </a>
          <nav>
            {GROUPS.map(([group, keys]) => (
              <div key={group} role="group" aria-label={group}>
                <h2>{group}</h2>
                {keys.map((key) => (
                  <a key={key} href={`#${key}`} title={PAGES[key]} aria-current={page === key ? "page" : undefined}>
                    <Icon name={key} /><span>{key === "youtube" ? <>YouTube<i> Music</i></> : PAGES[key]}</span>
                    {key === "review" && review > 0 && <b className="badge">{review}</b>}
                  </a>
                ))}
              </div>
            ))}
          </nav>
          <div className="worker">
            <div className={`state ${state}`} role="status" title={label}><span>{label}</span></div>
            {status?.configured && !error && (
              <button onClick={() => control(status.paused ? "resume" : "pause")} aria-label={status.paused ? "Resume watching the inbox" : "Pause watching the inbox"}>
                {status.paused ? "Resume" : "Pause"}</button>
            )}
          </div>
        </aside>
        <main className={`glass page-${page}`}>
          {error && <p className="banner bad" role="alert">{error}</p>}
          {actionError && <p className="banner bad" role="alert">{actionError}</p>}
          {status?.notice && <p className="banner bad" role="alert">{status.notice}</p>}
          {status?.configured && !status.has_key && (page === "inbox" || page === "review") && (
            <p className="banner">
              Without an AcoustID key, tracks can only be matched by name, which is less reliable.{" "}
              <a href="#settings">Add a key</a>
            </p>
          )}
          {page === "library" && <Library tracks={tracks} status={status} onCentre={setShelf} />}
          {page === "youtube" && <YouTube library={tracks} />}
          {page === "collection" && <CollectionPage library={tracks} />}
          {page === "share" && <SharePage />}
          {page === "inbox" && <Overview status={status} onScan={() => control("scan")} />}
          {page === "review" && <Review onChange={refresh} />}
          {page === "history" && <History />}
          {page === "settings" && <SettingsPage desktop={status?.desktop ?? false} onSaved={refresh} />}
        </main>
        <PlayerBar onOpen={() => setOpen(true)} />
      </div>
      {open && current && <NowPlaying desktop={status?.desktop ?? false} onClose={() => setOpen(false)} />}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
