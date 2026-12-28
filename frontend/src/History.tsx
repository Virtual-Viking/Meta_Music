import { useState } from "react";
import { percent, request, usePoll, when, type HistoryEntry } from "./api";
import { TagTable } from "./TagTable";
import { ConfirmButton } from "./ui";

export function History() {
  const { data: entries, refresh } = usePoll<HistoryEntry[]>("/history?limit=200", 4000);
  const [error, setError] = useState<string | null>(null);

  const undo = async (entry: HistoryEntry) => {
    try {
      await request("POST", `/history/${entry.id}/undo`);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
    refresh();
  };

  if (entries?.length === 0) {
    return (
      <section className="empty">
        <h1>No history yet</h1>
        <p>Every export is listed here with its tags before and after, and can be undone.</p>
      </section>
    );
  }
  return (
    <>
      <header><h1>History</h1></header>
      {error && <p className="banner bad" role="alert">{error}</p>}
      <div className="history">
        {entries?.map((entry) => (
          <details key={entry.id} className={entry.undone ? "undone" : undefined}>
            <summary>
              <span className="grow name">{entry.after.artist} – {entry.after.title}</span>
              <span className="muted">
                {entry.undone ? "Undone" : entry.approved_by === "auto" ? `Automatic, ${percent(entry.confidence)}` : "Approved by you"}
              </span>
              <span className="muted">{when(entry.created)}</span>
            </summary>
            <TagTable before={entry.before} after={entry.after} afterLabel="After" />
            <p className="muted break">From {entry.source}<br />To {entry.export_path}</p>
            {!entry.undone && (
              <ConfirmButton confirm="This deletes the exported copy and returns the track to Review. Your original stays as it is."
                onConfirm={() => undo(entry)}>Undo export</ConfirmButton>
            )}
          </details>
        ))}
      </div>
    </>
  );
}
