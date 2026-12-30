import { useState } from "react";
import { ConfirmButton } from "./ui";
import { fileName, percent, request, usePoll, type Job, type Status } from "./api";

const LABELS: Record<string, string> = {
  waiting: "Waiting", identifying: "Identifying", approved: "Approved", exporting: "Exporting",
  removed: "Removed", done: "Done", review: "Needs review", failed: "Failed", ignored: "Ignored",
};
const FILTERS = [
  ["", "All"],
  ["waiting,identifying,approved,exporting", "In progress"],
  ["done", "Done"],
  ["failed", "Failed"],
  ["ignored", "Ignored"],
  ["removed", "Removed"],
];

export function Overview({ status, onScan }: { status: Status | null; onScan: () => void }) {
  const [filter, setFilter] = useState("");
  const [error, setError] = useState<string | null>(null);
  const { data: jobs, refresh } = usePoll<Job[]>(`/jobs?limit=200&status=${filter}`);

  if (status && !status.configured) {
    return (
      <section className="empty">
        <h1>Set up your folders</h1>
        <p>Choose an inbox for new music and an export folder for the finished files. Your originals are never changed.</p>
        <a className="button primary" href="#settings">Open Settings</a>
      </section>
    );
  }

  const c = status?.counts ?? {};
  const active = (c.identifying ?? 0) + (c.approved ?? 0) + (c.exporting ?? 0);
  const total = Object.values(c).reduce((a, b) => a + b, 0) - (c.ignored ?? 0) - (c.removed ?? 0);
  const finished = total - (c.waiting ?? 0) - active;

  const act = async (job: Job, action: string) => {
    try {
      await request("POST", `/jobs/${job.id}/${action}`);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
    refresh();
  };

  return (
    <>
      <header>
        <h1>Inbox</h1>
        <button onClick={onScan} disabled={!status || status.paused}>Scan inbox now</button>
      </header>
      <section className="progress">
        <div className="progress-text">
          <strong>{status?.current?.name ?? (total ? "Nothing is being processed" : "Add music to your inbox to begin")}</strong>
          <span>{finished} of {total} processed</span>
        </div>
        <progress value={finished} max={total || 1} aria-label="Files processed" />
        <dl>
          <div><dt>Waiting</dt><dd>{(c.waiting ?? 0) + active}</dd></div>
          <div><dt>Needs review</dt><dd>{c.review ?? 0}</dd></div>
          <div><dt>Failed</dt><dd>{c.failed ?? 0}</dd></div>
          <div><dt>Exported today</dt><dd>{status?.today.exported ?? 0}</dd></div>
          <div><dt>Automatic today</dt><dd>{status?.today.auto ?? 0}</dd></div>
        </dl>
      </section>
      {error && <p className="banner bad" role="alert">{error}</p>}
      <div className="filters" role="group" aria-label="Filter files">
        {FILTERS.map(([value, name]) => (
          <button key={name} aria-pressed={filter === value} onClick={() => setFilter(value)}>{name}</button>
        ))}
      </div>
      {jobs?.length === 0 && <p className="muted">No files here yet.</p>}
      <ul className="rows">
        {jobs?.map((job) => {
          const meta = job.chosen?.meta;
          return (
            <li key={job.id}>
              <div className="grow">
                <div className="name">{meta ? `${meta.artist} – ${meta.title}` : fileName(job.path)}</div>
                <div className="muted clip" title={job.export_path ?? job.path}>
                  {job.error ?? job.export_path ?? job.path}
                </div>
              </div>
              <span className="num">{percent(job.confidence)}</span>
              <span className={`tag ${job.status}`}>{LABELS[job.status] ?? job.status}</span>
              <span className="action">
                {job.status === "review" && <a className="button" href="#review">Review</a>}
                {(job.status === "failed" || job.status === "ignored") && (
                  <button onClick={() => act(job, "retry")}>Try again</button>
                )}
                {job.status === "removed" && <button onClick={() => act(job, "retry")}>Bring back</button>}
                {["done", "failed", "ignored"].includes(job.status) && (
                  <ConfirmButton className="quiet" confirm={job.status === "done" ? "Also deletes the exported copy." : "Take it off this list?"}
                    onConfirm={() => act(job, "remove")}>Remove</ConfirmButton>
                )}
              </span>
            </li>
          );
        })}
      </ul>
    </>
  );
}
