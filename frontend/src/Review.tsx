import { useState, type FormEvent } from "react";
import { clock, fileName, percent, request, usePoll, type Job } from "./api";
import { TagTable } from "./TagTable";

const EVIDENCE: Record<string, string> = {
  fingerprint: "Audio", duration: "Length", title: "Title", artist: "Artist", album: "Album",
};

export function Review({ onChange }: { onChange: () => void }) {
  const { data: jobs, refresh } = usePoll<Job[]>("/jobs?status=review&limit=500", 3000);
  const [selected, setSelected] = useState<number | null>(null);
  const job = jobs?.find((j) => j.id === selected) ?? jobs?.[0];

  const changed = () => {
    refresh();
    onChange();
  };

  if (jobs?.length === 0) {
    return (
      <section className="empty">
        <h1>Nothing to review</h1>
        <p>Tracks the app isn't sure about will wait here for you to confirm.</p>
      </section>
    );
  }
  return (
    <>
      <header><h1>Review</h1><span className="muted">{jobs?.length ?? 0} waiting</span></header>
      <div className="split">
        <ul className="picker">
          {jobs?.map((j) => (
            <li key={j.id}>
              <button aria-pressed={j.id === job?.id} onClick={() => setSelected(j.id)}>
                <span className="clip">{fileName(j.path)}</span>
                <span className="num">{percent(j.confidence)}</span>
              </button>
            </li>
          ))}
        </ul>
        {job && <Detail key={job.id} job={job} onChange={changed} />}
      </div>
    </>
  );
}

function Detail({ job, onChange }: { job: Job; onChange: () => void }) {
  const before = job.info?.tags ?? {};
  const [choice, setChoice] = useState(0);
  const [title, setTitle] = useState(String(before.title ?? fileName(job.path).replace(/\.[^.]+$/, "")));
  const [artist, setArtist] = useState(String(before.artist ?? ""));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const candidates = job.candidates ?? [];
  const picked = candidates[choice];

  const send = async (action: string, body?: unknown) => {
    setBusy(true);
    setError(null);
    try {
      await request("POST", `/jobs/${job.id}/${action}`, body);
      if (action === "search") setChoice(0);
      onChange();
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };
  const search = (event: FormEvent) => {
    event.preventDefault();
    send("search", { title, artist });
  };

  return (
    <article>
      <h2>{fileName(job.path)}</h2>
      <p className="muted break">
        {job.path}
        {job.info && ` · ${job.info.format} · ${clock(job.info.duration)}`}
      </p>
      {job.note && <p className="banner">{job.note}</p>}
      {error && <p className="banner bad" role="alert">{error}</p>}

      {candidates.length === 0 ? <p>No matches found. Search with a different title below.</p> : (
        <fieldset className="candidates">
          <legend>Possible matches</legend>
          {candidates.map((c, i) => (
            <label key={String(c.meta.mb_recording)} className={i === choice ? "on" : undefined}>
              <input type="radio" name="candidate" checked={i === choice} onChange={() => setChoice(i)} />
              <span className="grow">
                <span className="name">{c.meta.artist} – {c.meta.title}</span>
                <span className="muted">
                  {c.meta.album ?? "No album"}
                  {c.meta.duration ? ` · ${clock(Number(c.meta.duration))}` : ""}
                </span>
                <span className="evidence">
                  {Object.entries(c.evidence).map(([key, value]) => (
                    <span key={key}>{EVIDENCE[key] ?? key} {percent(value)}</span>
                  ))}
                  {c.ambiguous && <span className="warn">Another track matches equally well</span>}
                </span>
              </span>
              <span className="num">{percent(c.confidence)}</span>
            </label>
          ))}
        </fieldset>
      )}
      {picked && <TagTable before={before} after={picked.meta} afterLabel="Suggested" />}
      <div className="buttons">
        <button className="primary" disabled={!picked || busy} onClick={() => send("approve", { candidate: choice })}>
          Approve and export
        </button>
        <button disabled={busy} onClick={() => send("ignore")}>Ignore file</button>
      </div>
      <form className="search" onSubmit={search}>
        <h3>Search again</h3>
        <label>Title<input value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={300} /></label>
        <label>Artist<input value={artist} onChange={(e) => setArtist(e.target.value)} maxLength={300} /></label>
        <button disabled={busy}>{busy ? "Working…" : "Search"}</button>
      </form>
    </article>
  );
}
