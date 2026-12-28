import type { Tags } from "./api";

const FIELDS: [string, string][] = [
  ["title", "Title"], ["artist", "Artist"], ["album", "Album"], ["albumartist", "Album artist"],
  ["date", "Date"], ["track", "Track"], ["disc", "Disc"], ["genre", "Genre"], ["isrc", "ISRC"],
];

export function TagTable({ before, after, afterLabel }: { before: Tags; after: Tags; afterLabel: string }) {
  return (
    <table>
      <thead><tr><th>Tag</th><th>Before</th><th>{afterLabel}</th></tr></thead>
      <tbody>
        {FIELDS.filter(([key]) => before[key] || after[key]).map(([key, name]) => {
          const next = after[key] ?? before[key];
          const changed = String(next ?? "") !== String(before[key] ?? "");
          return (
            <tr key={key}>
              <th scope="row">{name}</th>
              <td className="muted">{before[key] ?? "–"}</td>
              <td className={changed ? "changed" : undefined}>{next ?? "–"}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
