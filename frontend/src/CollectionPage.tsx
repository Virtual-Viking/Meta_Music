import { useEffect, useMemo, useState } from "react";
import { clock, request, usePoll } from "./api";
import { player, type Track } from "./player";
import { Cover, Icon, Quality, tint } from "./ui";

interface BuyItem {
  key: string; video_id: string; title: string; artists: string[]; album: string | null;
  duration: number | null; thumbnail: string | null; plays: number; liked: boolean; saved: boolean; playlists: number;
}
interface BuyList { items: BuyItem[]; hidden: BuyItem[]; possible: number }
interface MissingTrack { disc: number | null; track: number | null; title: string; artist: string; duration: number | null }
interface Albums {
  albums: { id: string; title: string; artist: string; date: string | null; cover: number; total: number; missing: MissingTrack[] }[];
  checking: boolean; unknown: number;
}
interface Playlists { playlists: { id: string; title: string; total: number; tracks: number[] }[]; files: boolean }

const VIEWS = { buy: "Buy list", albums: "Albums", playlists: "Playlists", checkup: "Checkup" };
type View = keyof typeof VIEWS;

const SHOPS: [string, (q: string) => string][] = [
  ["Bandcamp", (q) => `https://bandcamp.com/search?q=${q}`],
  ["Qobuz", (q) => `https://www.qobuz.com/us-en/search/tracks/${q}`],
  ["Apple Music", (q) => `https://music.apple.com/us/search?term=${q}`],
  ["Amazon", (q) => `https://www.amazon.com/s?k=${q}&i=digital-music`],
];

function Shops({ query }: { query: string }) {
  return (
    <span className="shops">
      {SHOPS.map(([name, link]) => (
        <a key={name} className="button" href={link(encodeURIComponent(query))} target="_blank" rel="noreferrer">{name}</a>
      ))}
    </span>
  );
}

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const reasons = (item: BuyItem) => [
  item.plays > 0 && `Played on ${count(item.plays, "day")}`,
  item.liked && "Liked",
  item.playlists > 0 && `In ${count(item.playlists, "playlist")}`,
].filter(Boolean).join(" · ") || "Saved";

function Buy({ version }: { version: number }) {
  const [list, setList] = useState<BuyList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showHidden, setShowHidden] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(100);

  const load = () => request<BuyList>("GET", "/collection/buy").then(
    (next) => { setList(next); setError(null); }, (e: Error) => setError(e.message));
  useEffect(() => { load(); }, [version]);

  const hide = async (key: string, hidden: boolean) => {
    await request("POST", "/collection/buy/hide", { key, hidden }).catch((e: Error) => setError(e.message));
    load();
  };
  const found = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return ((showHidden ? list?.hidden : list?.items) ?? []).filter((i) =>
      words.every((w) => `${i.title} ${i.artists.join(" ")} ${i.album ?? ""}`.toLowerCase().includes(w)));
  }, [list, query, showHidden]);

  if (!list) return <p className={error ? "banner bad" : "muted centre"}>{error ?? "Loading…"}</p>;
  if (!list.items.length && !list.hidden.length) {
    return (
      <section className="empty">
        <h1>Nothing to buy yet</h1>
        <p>Songs you listen to on YouTube Music but don’t have as files appear here, favourites first.</p>
        <a className="button primary" href="#youtube">Go to YouTube Music</a>
      </section>
    );
  }
  return (
    <>
      <div className="collect-bar">
        <p className="muted grow">
          {count(list.items.length, "song")} you don’t have, the ones you play most first.
          {list.possible > 0 && <> {count(list.possible, "possible match", "possible matches")} left out: <a href="#youtube">check them</a>.</>}
        </p>
        <button aria-pressed={showHidden} onClick={() => setShowHidden(!showHidden)}>
          {showHidden ? "Back to the list" : `Hidden (${list.hidden.length})`}
        </button>
        <label className="search-box">
          <Icon name="search" />
          <input type="search" placeholder="Search" aria-label="Search the buy list" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
      </div>
      {error && <p className="banner bad" role="alert">{error}</p>}
      <ol className="songs">
        {found.slice(0, limit).map((item) => (
          <li key={item.key}>
            <div className="song yt-song">
              <span className="song-lead">
                {item.thumbnail
                  ? <img className="cover" src={item.thumbnail} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer" />
                  : <span className="cover blank" style={{ background: tint(item.title + item.artists.join()) }}>{item.title.slice(0, 1).toUpperCase()}</span>}
              </span>
              <span className="song-name">
                <span className="clip">{item.title}</span>
                <small className="clip">{item.artists.join(", ") || "Unknown artist"}</small>
              </span>
              <span className="song-album clip">{reasons(item)}</span>
              {showHidden
                ? <button onClick={() => hide(item.key, false)}>Put back</button>
                : <>
                  <button aria-expanded={open === item.key} onClick={() => setOpen(open === item.key ? null : item.key)}>Find it</button>
                  <button className="quiet" onClick={() => hide(item.key, true)}>Hide</button>
                </>}
              <span className="num">{item.duration ? clock(item.duration) : ""}</span>
            </div>
            {open === item.key && !showHidden && (
              <div className="yt-detail">
                <Shops query={`${item.artists[0] ?? ""} ${item.title}`.trim()} />
                <a href={`https://music.youtube.com/watch?v=${item.video_id}`} target="_blank" rel="noreferrer">Listen on YouTube Music</a>
              </div>
            )}
          </li>
        ))}
        {found.length > limit && <li className="more"><button onClick={() => setLimit(limit + 200)}>Show more</button></li>}
        {!found.length && <li className="muted centre">{showHidden && !query ? "Nothing is hidden." : "Nothing matches."}</li>}
      </ol>
    </>
  );
}

function AlbumList({ locals }: { locals: Map<number, Track> }) {
  const { data, error } = usePoll<Albums>("/collection/albums", 5000);
  const [open, setOpen] = useState<string | null>(null);
  if (!data) return <p className={error ? "banner bad" : "muted centre"}>{error ?? "Loading…"}</p>;
  const unfinished = data.albums.filter((a) => a.missing.length);
  const complete = data.albums.length - unfinished.length;
  return (
    <>
      <div className="collect-bar">
        <p className="muted">
          {count(unfinished.length, "incomplete album")}, {complete} complete.
          {data.checking && " Checking track lists…"}
          {data.unknown > 0 && ` ${count(data.unknown, "track")} without album details can’t be checked.`}
        </p>
      </div>
      <ol className="songs">
        {unfinished.map((album) => {
          const have = album.total - album.missing.length, cover = locals.get(album.cover);
          return (
            <li key={album.id}>
              <button className="song" aria-expanded={open === album.id} onClick={() => setOpen(open === album.id ? null : album.id)}>
                <span className="song-lead">{cover && <Cover track={cover} size={96} />}</span>
                <span className="song-name"><span className="clip">{album.title}</span>
                  <small className="clip">{[album.artist, album.date?.slice(0, 4)].filter(Boolean).join(" · ")}</small></span>
                <progress value={have} max={album.total} aria-label={`${have} of ${album.total} tracks`} />
                <span className="have">{have} of {album.total}</span>
              </button>
              {open === album.id && (
                <div className="yt-detail missing">
                  <ul>
                    {album.missing.map((t, i) => (
                      <li key={i}><span className="num">{t.track ?? ""}</span> <span className="grow">{t.title}</span>
                        <span className="num">{t.duration ? clock(t.duration) : ""}</span></li>
                    ))}
                  </ul>
                  <Shops query={`${album.artist} ${album.title}`} />
                </div>
              )}
            </li>
          );
        })}
        {!unfinished.length && <li className="muted centre">{data.checking ? "Checking your albums…" : "No incomplete albums."}</li>}
      </ol>
    </>
  );
}

function PlaylistList({ locals, version }: { locals: Map<number, Track>; version: number }) {
  const [data, setData] = useState<Playlists | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = () => request<Playlists>("GET", "/collection/playlists").then(setData, (e: Error) => setError(e.message));
  useEffect(() => { load(); }, [version]);
  if (!data) return <p className={error ? "banner bad" : "muted centre"}>{error ?? "Loading…"}</p>;

  const toggle = async (enabled: boolean) => {
    setError(null);
    await request("POST", "/collection/playlists/files", { enabled }).catch((e: Error) => setError(e.message));
    load();
  };
  return (
    <>
      <div className="collect-bar">
        <p className="muted grow">Your YouTube Music playlists, played from your own files.</p>
        <label className="switch">
          <input type="checkbox" checked={data.files} onChange={(e) => toggle(e.target.checked)} />
          Save as playlist files for other players
        </label>
      </div>
      {data.files && <p className="note muted">Saved in the Playlists folder inside your export folder and kept up to date.</p>}
      {error && <p className="banner bad" role="alert">{error}</p>}
      <ol className="songs">
        {[...data.playlists].sort((a, b) => b.tracks.length - a.tracks.length).map((p) => {
          const tracks = p.tracks.flatMap((id) => locals.get(id) ?? []);
          return (
            <li key={p.id}>
              <button className="song" disabled={!tracks.length} onClick={() => player.play(tracks, 0)}>
                <span className="song-lead">
                  {tracks[0] ? <Cover track={tracks[0]} size={96} /> : <span className="cover blank" style={{ background: tint(p.title) }}>{p.title.slice(0, 1).toUpperCase()}</span>}
                  {tracks.length > 0 && <span className="song-state"><Icon name="play" /></span>}
                </span>
                <span className="song-name"><span className="clip">{p.title}</span></span>
                <progress value={tracks.length} max={p.total || 1} aria-label={`${tracks.length} of ${p.total} tracks`} />
                <span className="have">{tracks.length} of {p.total}</span>
              </button>
            </li>
          );
        })}
        {!data.playlists.length && <li className="muted centre">Connect YouTube Music to see your playlists here.</li>}
      </ol>
    </>
  );
}

interface Report {
  low: number[]; repeats: number[][]; small_art: number[];
  progress: { done: number; total: number } | null; result: string | null;
}

function FileRow({ track }: { track: Track }) {
  return (
    <li>
      <div className="song yt-song">
        <span className="song-lead"><Cover track={track} size={96} /></span>
        <span className="song-name"><span className="clip">{track.title}</span><small className="clip">{track.artist}</small></span>
        <span className="song-album clip">{track.album ?? ""}</span>
        <Quality track={track} full />
        <button onClick={() => request("POST", `/library/${track.id}/reveal`).catch(() => undefined)}>Show file</button>
      </div>
    </li>
  );
}

function Checkup({ locals }: { locals: Map<number, Track> }) {
  const { data, error, refresh } = usePoll<Report>("/checkup", 3000);
  if (!data) return <p className={error ? "banner bad" : "muted centre"}>{error ?? "Loading…"}</p>;
  const rows = (ids: number[]) => ids.flatMap((id) => locals.get(id) ?? []).map((t) => <FileRow key={t.id} track={t} />);
  const improve = async () => {
    await request("POST", "/checkup/artwork").catch(() => undefined);
    refresh();
  };
  return (
    <div className="songs checkup">
      <section>
        <header>
          <div><h2>Artwork</h2>
            <p className="muted" role="status">
              {data.progress ? `Improving ${data.progress.done + 1} of ${data.progress.total}…`
                : data.result ?? (data.small_art.length ? `${count(data.small_art.length, "track")} with small or missing artwork.` : "All artwork is large enough.")}
            </p></div>
          {(data.small_art.length > 0 || data.progress) && <button disabled={!!data.progress} onClick={improve}>Get larger artwork</button>}
        </header>
      </section>
      <section>
        <h2>Repeated songs</h2>
        {data.repeats.length ? <p className="muted">Best quality first. Nothing is deleted for you.</p> : <p className="muted">None found.</p>}
        {data.repeats.map((group) => <ol key={group.join()} className="group">{rows(group)}</ol>)}
      </section>
      <section>
        <h2>Low quality</h2>
        <p className="muted">{data.low.length ? "Worth replacing with a better copy." : "None found."}</p>
        <ol>{rows(data.low)}</ol>
      </section>
    </div>
  );
}

export function CollectionPage({ library }: { library: Track[] | null }) {
  const [view, setView] = useState<View>("buy");
  const { data } = usePoll<{ version: number }>("/youtube", 5000);
  const locals = useMemo(() => new Map((library ?? []).map((t) => [t.id, t])), [library]);
  const version = data?.version ?? 0;
  return (
    <div className="collection">
      <div className="library-bar">
        <div className="segmented" role="group" aria-label="View">
          {(Object.keys(VIEWS) as View[]).map((key) => (
            <button key={key} aria-pressed={view === key} onClick={() => setView(key)}>{VIEWS[key]}</button>
          ))}
        </div>
      </div>
      {view === "buy" && <Buy version={version} />}
      {view === "albums" && <AlbumList locals={locals} />}
      {view === "checkup" && <Checkup locals={locals} />}
      {view === "playlists" && <PlaylistList locals={locals} version={version} />}
    </div>
  );
}
