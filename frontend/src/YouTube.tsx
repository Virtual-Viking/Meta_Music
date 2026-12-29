import { useEffect, useMemo, useState } from "react";
import { clock, request, usePoll, when } from "./api";
import { player, usePlayer, type Track } from "./player";
import { ConfirmButton, Cover, Icon, tint } from "./ui";

type State = "offline" | "possible" | "missing";

interface YouTubeStatus {
  connected: boolean;
  account: { name: string; handle: string | null; photo: string | null } | null;
  can_sign_in: boolean;
  connecting: boolean;
  step: string | null;
  error: string | null;
  last_sync: number | null;
  version: number;
  counts: Record<State, number>;
  sizes: { library: number; liked: number; recent: number };
  playlists: { id: string; title: string; tracks: number; offline: number }[];
}

interface YouTubeTrack {
  video_id: string;
  title: string;
  artists: string[];
  album: string | null;
  duration: number | null;
  thumbnail: string | null;
  available: boolean;
  status: State;
  mark: State | null;
  local_id: number | null;
  plays: number;
}

const STATES: Record<State, string> = { offline: "Offline", possible: "Possible match", missing: "Missing" };
const VIEWS = { recent: "Recently played", library: "Library", liked: "Liked", playlists: "Playlists" };
type View = keyof typeof VIEWS;
const FIRST_SORT: Record<View, string> = {
  recent: "Recently played", library: "Recently added", liked: "Recently liked", playlists: "Playlist order",
};
type Sort = "order" | "title" | "artist" | "album" | "duration" | "plays";

const Logo = ({ size }: { size: number }) => (
  <svg className="yt-logo" width={size} height={size} viewBox="0 0 48 48" aria-hidden="true">
    <circle cx="24" cy="24" r="23" fill="#f03" />
    <circle cx="24" cy="24" r="12.500" fill="none" stroke="#fff" strokeWidth="2" />
    <path d="M20 17.500v13l10.500-6.500z" fill="#fff" />
  </svg>
);

const text = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });
const COMPARE: Record<Exclude<Sort, "order">, (a: YouTubeTrack, b: YouTubeTrack) => number> = {
  title: (a, b) => text.compare(a.title, b.title),
  artist: (a, b) => text.compare(a.artists.join(), b.artists.join()) || text.compare(a.album ?? "", b.album ?? ""),
  // Tracks without an album or length go last.
  album: (a, b) => Number(!a.album) - Number(!b.album) || text.compare(a.album ?? "", b.album ?? ""),
  duration: (a, b) => (a.duration ?? Infinity) - (b.duration ?? Infinity) || 0,
  plays: (a, b) => b.plays - a.plays,
};

function Connect({ status, refresh }: { status: YouTubeStatus; refresh: () => void }) {
  const [pasted, setPasted] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const send = async (path: string, body?: unknown) => {
    setBusy(true);
    setError(null);
    try {
      await request("POST", path, body);
      setPasted("");
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
    refresh();
  };
  const problem = error ?? status.error;

  return (
    <div className="yt-connect">
      <Logo size={72} />
      <h1>{status.connected ? "Connect again" : "Connect YouTube Music"}</h1>
      <p className="muted">
        See what you listen to there and which tracks you already have as files. The app only reads your
        account. Your sign-in is encrypted and stays on this PC.
      </p>
      {problem && <p className="banner bad" role="alert">{problem}</p>}
      <button className="primary" disabled={!status.can_sign_in || status.connecting || busy}
        onClick={() => send("/youtube/connect")}>
        {status.connecting ? "Waiting for the sign-in window…" : "Sign in with Google"}
      </button>
      {!status.can_sign_in && <p className="muted">The sign-in window needs the Windows app.</p>}
      <details open={problem?.includes("browser instead") || undefined}>
        <summary>Use your browser instead</summary>
        <ol>
          <li>Open music.youtube.com in your browser, signed in.</li>
          <li>Press F12, choose the Network tab and type “browse” in its filter box.</li>
          <li>Click Library on the page. A line starting with “browse” appears.</li>
          <li>Right-click that line, then choose Copy and “Copy as cURL (bash)”.</li>
          <li>Paste it here. Treat it like a password and don’t share it.</li>
        </ol>
        <form onSubmit={(e) => { e.preventDefault(); send("/youtube/paste", { text: pasted }); }}>
          <textarea rows={4} value={pasted} aria-label="Copied request" spellCheck={false}
            onChange={(e) => setPasted(e.target.value)} />
          <button disabled={busy || pasted.length < 20}>{busy ? "Checking…" : "Connect"}</button>
        </form>
      </details>
    </div>
  );
}

function Row({ track, local, onPlay, onChange }: {
  track: YouTubeTrack; local: Track | undefined; onPlay: (local: Track) => void; onChange: () => void;
}) {
  const [open, setOpen] = useState(false);
  const { playing, queue, index } = usePlayer();
  const playable = track.status === "offline" ? local : undefined;
  const current = playable !== undefined && queue[index]?.id === playable.id;
  const mark = async (value: State | null) => {
    await request("POST", `/youtube/tracks/${encodeURIComponent(track.video_id)}/mark`, { mark: value }).catch(() => undefined);
    setOpen(false);
    onChange();
  };
  const art = track.thumbnail
    ? <img className="cover" src={track.thumbnail} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer" />
    : <span className="cover blank" style={{ background: tint(track.title + track.artists.join()) }}>{track.title.slice(0, 1).toUpperCase()}</span>;

  return (
    <li>
      <div className="song yt-song" aria-current={current || undefined}>
        {playable ? (
          <button className="song-lead" aria-label={`Play ${track.title}`}
            onClick={() => (current ? player.toggle() : onPlay(playable))}>
            {art}<span className="song-state"><Icon name={current && playing ? "pause" : "play"} /></span>
          </button>
        ) : <span className="song-lead">{art}</span>}
        <span className="song-name">
          <span className="clip">{track.title}</span>
          <small className="clip">{track.artists.join(", ") || "Unknown artist"}{!track.available && " · No longer on YouTube Music"}</small>
        </span>
        <span className="song-album clip">{track.album ?? ""}</span>
        <button className={`yt-badge ${track.status}`} aria-expanded={open} onClick={() => setOpen(!open)}>
          {STATES[track.status]}
        </button>
        <span className="num">{track.duration ? clock(track.duration) : ""}</span>
      </div>
      {open && (
        <div className="yt-detail">
          {local && <Cover track={local} size={96} />}
          <p className="grow">
            {local
              ? <>{track.status === "offline" ? "Your file: " : "Closest file: "}<strong>{local.title}</strong> by {local.artist}, {clock(local.duration)}</>
              : track.mark === "offline" ? "You marked this as owned." : "No matching file in your library."}
            {track.plays > 0 && <small> Seen in your history on {track.plays} {track.plays === 1 ? "day" : "days"}.</small>}
          </p>
          <a className="button" href={`https://music.youtube.com/watch?v=${track.video_id}`} target="_blank" rel="noreferrer">Open in YouTube Music</a>
          {track.mark
            ? <button onClick={() => mark(null)}>Undo my choice</button>
            : <>
              {track.status !== "offline" && <button onClick={() => mark("offline")}>{local ? "Same song" : "I have this"}</button>}
              {local && track.status !== "missing" && <button onClick={() => mark("missing")}>Different song</button>}
            </>}
        </div>
      )}
    </li>
  );
}

export function YouTube({ library }: { library: Track[] | null }) {
  const { data: status, error, refresh } = usePoll<YouTubeStatus>("/youtube");
  const [view, setView] = useState<View>("recent");
  const [playlist, setPlaylist] = useState<string | null>(null);
  const [tracks, setTracks] = useState<YouTubeTrack[] | null>(null);
  const [filter, setFilter] = useState<State | null>(null);
  const [sort, setSort] = useState<Sort>("order");
  const [query, setQuery] = useState("");
  const [failed, setFailed] = useState<string | null>(null);
  const [again, setAgain] = useState(false);

  const chosen = status?.playlists.find((p) => p.id === playlist) ?? status?.playlists[0];
  const source = view === "playlists" ? chosen?.id : view;
  const version = status?.version;

  useEffect(() => {
    if (!source || version === undefined) return;
    let live = true;
    request<YouTubeTrack[]>("GET", `/youtube/tracks?view=${encodeURIComponent(source)}`).then(
      (next) => { if (live) { setTracks(next); setFailed(null); } },
      (e: Error) => { if (live) setFailed(e.message); });
    return () => { live = false; };
  }, [source, version]);

  // A working connection closes the "connect again" screen.
  useEffect(() => { if (status && !status.error) setAgain(false); }, [status]);

  const locals = useMemo(() => new Map((library ?? []).map((t) => [t.id, t])), [library]);
  const found = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return (tracks ?? []).filter((t) => {
      const all = `${t.title} ${t.artists.join(" ")} ${t.album ?? ""}`.toLowerCase();
      return words.every((word) => all.includes(word));
    });
  }, [tracks, query]);
  const shown = useMemo(() => {
    const list = filter ? found.filter((t) => t.status === filter) : found;
    return sort === "order" ? list : [...list].sort(COMPARE[sort]);
  }, [found, filter, sort]);

  if (!status) return error ? null : <p className="muted centre">Loading…</p>;
  const ended = status.connected && (status.error?.includes("session has ended") ?? false);

  async function send(path: string) {
    try {
      await request("POST", path);
      setFailed(null);
    } catch (e) {
      setFailed((e as Error).message);
    }
    refresh();
  }

  if (!status.connected || again) return <Connect status={status} refresh={refresh} />;

  const play = (local: Track) => {
    const list = shown.flatMap((t) => (t.status === "offline" && t.local_id !== null && locals.get(t.local_id)) || []);
    player.play(list, Math.max(0, list.indexOf(local)));
  };
  const total = status.counts.offline + status.counts.possible + status.counts.missing;

  return (
    <div className="youtube">
      <div className="yt-head">
        <Logo size={44} />
        <div className="grow">
          <h1>YouTube Music</h1>
          <p className="muted" role="status">
            {status.step ? `${status.step}…`
              : `${status.account?.name} · ${status.last_sync ? `Synced ${when(status.last_sync)}` : "Not synced yet"}`}
          </p>
        </div>
        {total > 0 && (
          <p className="yt-owned"><strong>{status.counts.offline}</strong> of {total} saved tracks are offline</p>
        )}
        <button disabled={status.step !== null} onClick={() => send("/youtube/sync")}>Sync now</button>
        <ConfirmButton confirm="Remove the sign-in and synced lists?" onConfirm={() => send("/youtube/disconnect")}>Disconnect</ConfirmButton>
      </div>
      {(failed ?? status.error) && (
        <p className="banner bad" role="alert">
          {failed ?? status.error} {ended && (
            <button onClick={() => setAgain(true)}>Connect again</button>)}
        </p>
      )}
      <div className="yt-bar">
        <div className="segmented" role="group" aria-label="List">
          {Object.entries(VIEWS).map(([key, name]) => (
            <button key={key} aria-pressed={view === key} onClick={() => { setView(key as View); setTracks(null); }}>{name}</button>
          ))}
        </div>
        {view === "playlists" && chosen && (
          <select aria-label="Playlist" value={chosen.id} onChange={(e) => { setPlaylist(e.target.value); setTracks(null); }}>
            {status.playlists.map((p) => <option key={p.id} value={p.id}>{p.title} ({p.offline} of {p.tracks} offline)</option>)}
          </select>
        )}
        <label className="search-box">
          <Icon name="search" />
          <input type="search" placeholder="Search this list" aria-label="Search this list" value={query}
            onChange={(e) => setQuery(e.target.value)} />
        </label>
      </div>
      <div className="yt-bar">
        <div className="filters" role="group" aria-label="Show">
          <button aria-pressed={!filter} onClick={() => setFilter(null)}>All {found.length}</button>
          {(Object.keys(STATES) as State[]).map((s) => (
            <button key={s} aria-pressed={filter === s} onClick={() => setFilter(s)}>
              {STATES[s]} {found.filter((t) => t.status === s).length}
            </button>
          ))}
        </div>
        <label className="yt-sort">Sort by{" "}
          <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
            <option value="order">{FIRST_SORT[view]}</option>
            <option value="title">Title</option>
            <option value="artist">Artist</option>
            <option value="album">Album</option>
            <option value="duration">Length</option>
            <option value="plays">Days played</option>
          </select>
        </label>
      </div>
      {shown.length ? (
        <ol className="songs">
          {shown.map((t) => (
            <Row key={t.video_id} track={t} local={t.local_id === null ? undefined : locals.get(t.local_id)}
              onPlay={play} onChange={refresh} />
          ))}
        </ol>
      ) : (
        <p className="muted centre">
          {view === "playlists" && !chosen ? "No playlists found in your account."
            : !tracks ? "Loading…"
              : tracks.length ? "Nothing matches."
                : status.step || !status.last_sync ? "Your music will appear here once the sync finishes." : "Nothing here yet."}
        </p>
      )}
    </div>
  );
}
