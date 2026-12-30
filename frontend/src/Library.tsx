import { useMemo, useState } from "react";
import { clock, request, type Status } from "./api";
import { Carousel } from "./Carousel";
import { player, usePlayer, type Track } from "./player";
import { ConfirmButton, Cover, Icon, IconButton, Quality } from "./ui";

export interface Album { key: string; title: string; artist: string; year: string; tracks: Track[] }

export function groupAlbums(tracks: Track[]): Album[] {
  const albums = new Map<string, Album>();
  for (const track of tracks) {
    // A track without an album stands on its own.
    const key = track.album ? `${track.albumartist}\n${track.album}` : `track ${track.id}`;
    const album = albums.get(key);
    if (album) album.tracks.push(track);
    else albums.set(key, {
      key, title: track.album ?? track.title, artist: track.album ? track.albumartist : track.artist,
      year: track.date?.slice(0, 4) ?? "", tracks: [track],
    });
  }
  return [...albums.values()];
}

// Kept between visits to the page.
let place = 0;

export function Library({ tracks, status, onCentre }: {
  tracks: Track[] | null; status: Status | null; onCentre: (track: Track | null) => void;
}) {
  const [view, setView] = useState<"albums" | "songs">("albums");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);

  const found = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return (tracks ?? []).filter((t) => {
      const text = `${t.title} ${t.artist} ${t.album ?? ""} ${t.albumartist}`.toLowerCase();
      return words.every((word) => text.includes(word));
    });
  }, [tracks, query]);
  const albums = useMemo(() => groupAlbums(found), [found]);
  const album = albums.find((a) => a.key === open);

  if (!tracks) return <p className="muted">Loading your music…</p>;
  if (!tracks.length) {
    return (
      <section className="empty">
        <h1>Your shelf is empty</h1>
        <p>{status?.configured
          ? "Add music to your inbox. Finished tracks appear here, ready to play."
          : "Choose an inbox for new music and an export folder. Music already in the export folder shows up here too."}</p>
        <a className="button primary" href={status?.configured ? "#inbox" : "#settings"}>
          {status?.configured ? "Go to Inbox" : "Choose folders"}
        </a>
      </section>
    );
  }
  if (album) return <AlbumPage album={album} onBack={() => setOpen(null)} />;

  return (
    <div className="library">
      <div className="library-bar">
        <div className="segmented" role="group" aria-label="View">
          <button aria-pressed={view === "albums"} onClick={() => setView("albums")}>Albums</button>
          <button aria-pressed={view === "songs"} onClick={() => setView("songs")}>Songs</button>
        </div>
        <label className="search-box">
          <Icon name="search" />
          <input type="search" placeholder="Search your music" aria-label="Search your music" value={query}
            onChange={(e) => setQuery(e.target.value)} />
        </label>
      </div>
      {!found.length ? <p className="muted centre">Nothing matches “{query}”.</p>
        : view === "albums"
          ? <Carousel key={query} albums={albums} start={query ? 0 : Math.min(place, albums.length - 1)}
              onOpen={(a) => setOpen(a.key)}
              onCentre={(i) => {
                if (!query) place = i;
                onCentre(albums[i]?.tracks[0] ?? null);
              }} />
          : <Songs tracks={found} showAlbum />}
    </div>
  );
}

interface Removal { removed: number; recycled: number; failed: string[] }

/** Delete library files. Returns a message when something needs saying. */
async function removeTracks(tracks: Track[]): Promise<string | null> {
  const ids = tracks.map((t) => t.id);
  player.forget(ids);
  try {
    const { recycled, failed } = await request<Removal>("POST", "/library/remove", { ids });
    if (failed.length) return `Could not remove ${failed.join(", ")}. Another program may be using it.`;
    return recycled ? `${recycled} had no original in the inbox, so it went to the Recycle Bin.` : null;
  } catch (e) {
    return (e as Error).message;
  }
}

function Songs({ tracks, showAlbum = false }: { tracks: Track[]; showAlbum?: boolean }) {
  const { playing, queue, index } = usePlayer();
  const current = queue[index]?.id;
  const [asking, setAsking] = useState<number | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const remove = async (track: Track) => {
    setAsking(null);
    setNote(await removeTracks([track]));
  };
  return (
    <ol className="songs">
      {note && <li className="banner" role="status">{note}</li>}
      {tracks.map((track, i) => (
        <li key={track.id} className="song-row">
          <button className="song" aria-current={track.id === current || undefined}
            onClick={() => (track.id === current ? player.toggle() : player.play(tracks, i))}>
            <span className="song-lead">
              {showAlbum ? <Cover track={track} size={96} /> : <span className="num">{track.track ?? i + 1}</span>}
              <span className="song-state"><Icon name={track.id === current && playing ? "pause" : "play"} /></span>
            </span>
            <span className="song-name"><span className="clip">{track.title}</span><small className="clip">{track.artist}</small></span>
            {showAlbum && <span className="song-album clip">{track.album ?? ""}</span>}
            <Quality track={track} />
            <span className="num">{clock(track.duration)}</span>
          </button>
          <IconButton icon="remove" className="row-action" label={`Remove ${track.title}`} onClick={() => setAsking(asking === track.id ? null : track.id)} />
          {asking === track.id && (
            <div className="ask" role="alert">
              <span className="grow">Remove this from your library? Your inbox isn’t touched. If this is the only copy, it goes to the Recycle Bin.</span>
              <button className="danger" autoFocus onClick={() => remove(track)}>Remove</button>
              <button onClick={() => setAsking(null)}>Cancel</button>
            </div>
          )}
        </li>
      ))}
    </ol>
  );
}

function AlbumPage({ album, onBack }: { album: Album; onBack: () => void }) {
  const first = album.tracks[0];
  const [note, setNote] = useState<string | null>(null);
  const minutes = Math.round(album.tracks.reduce((sum, t) => sum + t.duration, 0) / 60);
  return (
    <div className="album">
      <div className="album-side">
        <IconButton icon="back" label="Back to library" onClick={onBack} />
        <Cover track={first} size={600} />
        <h1>{album.title}</h1>
        <p className="muted">{[album.artist, album.year, first.genre].filter(Boolean).join(" · ")}</p>
        <Quality track={first} full />
        <p className="muted">{album.tracks.length} {album.tracks.length === 1 ? "track" : "tracks"}, {minutes || 1} min</p>
        <div className="buttons">
          <button className="primary" onClick={() => player.play(album.tracks, 0, false)}><Icon name="play" />Play</button>
          <button onClick={() => player.play(album.tracks, -1, true)}><Icon name="shuffle" />Shuffle</button>
        </div>
        <ConfirmButton className="quiet" confirm="Your inbox isn’t touched. Songs with no other copy go to the Recycle Bin."
          onConfirm={async () => setNote(await removeTracks(album.tracks))}>Remove album</ConfirmButton>
        {note && <p className="muted" role="status">{note}</p>}
      </div>
      <Songs tracks={album.tracks} />
    </div>
  );
}
