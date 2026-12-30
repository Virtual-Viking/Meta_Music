import { useEffect, useState, type FormEvent } from "react";
import { request, type Settings } from "./api";
import { THEMES, setLook, useLook, type Theme } from "./theme";
import { ConfirmButton } from "./ui";

const FIELDS: [string, string][] = [
  ["title", "Title"], ["artist", "Artist"], ["album", "Album"], ["albumartist", "Album artist"],
  ["date", "Release date"], ["track", "Track number"], ["disc", "Disc number"], ["genre", "Genre"],
  ["isrc", "ISRC"], ["musicbrainz", "MusicBrainz IDs"],
];

export function SettingsPage({ desktop, onSaved }: { desktop: boolean; onSaved: () => void }) {
  const [form, setForm] = useState<Settings | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const look = useLook();
  const [autostart, setAutostart] = useState({ available: false, enabled: false });

  useEffect(() => {
    request<Settings>("GET", "/settings").then(setForm, (e: Error) => setMessage({ ok: false, text: e.message }));
    request<typeof autostart>("GET", "/autostart").then(setAutostart, () => undefined);
  }, []);

  if (!form) return <p className={message ? "banner bad" : "muted"}>{message?.text ?? "Loading…"}</p>;

  const set = <K extends keyof Settings>(key: K, value: Settings[K]) => {
    setForm({ ...form, [key]: value });
    setMessage(null);
  };
  const save = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    const { inbox, export: exportTo, acoustid_key, auto_threshold, naming, fields, cover_art, scan_interval, large_artwork } = form;
    try {
      setForm(await request<Settings>("PUT", "/settings", {
        inbox, export: exportTo, acoustid_key, auto_threshold, naming, fields, cover_art, scan_interval, large_artwork,
      }));
      setMessage({ ok: true, text: "Settings saved" });
      onSaved();
    } catch (e) {
      setMessage({ ok: false, text: (e as Error).message });
    }
    setSaving(false);
  };
  const browse = async (key: "inbox" | "export") => {
    const { result } = await request<{ result: string | null }>("POST", "/window/folder").catch(() => ({ result: null }));
    if (result) set(key, result);
  };
  const startWithWindows = async (enabled: boolean) => {
    try {
      await request("POST", "/autostart", { enabled });
      setAutostart({ available: true, enabled });
    } catch (e) {
      setMessage({ ok: false, text: (e as Error).message });
    }
  };
  const quit = () => request("POST", "/window/quit").catch(() => undefined);

  return (
    <form className="settings" onSubmit={save}>
      <header><h1>Settings</h1></header>
      <section>
        <h2>Theme</h2>
        <div className="themes" role="group" aria-label="Theme">
          {(Object.keys(THEMES) as Theme[]).map((key) => (
            <button type="button" key={key} aria-pressed={look.theme === key} onClick={() => setLook({ theme: key })}>
              <i style={{ background: THEMES[key].swatch }} />{THEMES[key].name}
            </button>
          ))}
        </div>
      </section>
      <section>
        <h2>Folders</h2>
        <label>Inbox folder
          <span className="folder">
            <input value={form.inbox} placeholder="D:\Music\Inbox" onChange={(e) => set("inbox", e.target.value)} />
            {desktop && <button type="button" onClick={() => browse("inbox")}>Browse</button>}
          </span>
          <small>New music is picked up from here, including subfolders. These files are never changed.</small>
        </label>
        <label>Export folder
          <span className="folder">
            <input value={form.export} placeholder="D:\Music\Library" onChange={(e) => set("export", e.target.value)} />
            {desktop && <button type="button" onClick={() => browse("export")}>Browse</button>}
          </span>
          <small>Tagged copies are saved here, and this folder is your library in the player. It is created if needed.</small>
        </label>
      </section>
      <section>
        <h2>Identification</h2>
        <label>AcoustID application key
          <input type="password" autoComplete="off" value={form.acoustid_key} onChange={(e) => set("acoustid_key", e.target.value)} />
          <small>Free, and needed to recognise music by its sound. <a href="https://acoustid.org/new-application" target="_blank" rel="noreferrer">Get a key</a></small>
        </label>
        <label>Export automatically at {Math.round(form.auto_threshold * 100)}% confidence or higher
          <input type="range" min="50" max="100" style={{ "--fill": `${(form.auto_threshold - 0.5) * 200}%` } as React.CSSProperties} value={Math.round(form.auto_threshold * 100)} onChange={(e) => set("auto_threshold", Number(e.target.value) / 100)} />
          <small>
            {form.auto_threshold <= 0.8
              ? "At 80% or lower, matches based only on names can be exported without review."
              : "Anything lower waits in Review."}
          </small>
        </label>
        <label>Check the inbox every (seconds)
          <input type="number" min="3" max="3600" required value={form.scan_interval} onChange={(e) => set("scan_interval", Number(e.target.value))} />
        </label>
      </section>
      <section>
        <h2>Tags and file names</h2>
        <label>Naming pattern
          <input value={form.naming} required onChange={(e) => set("naming", e.target.value)} />
          <small>Use {"{title} {artist} {albumartist} {album} {year} {track} {disc}"}. A slash starts a new folder.</small>
        </label>
        <fieldset className="checks">
          <legend>Tags to write</legend>
          {FIELDS.map(([key, name]) => (
            <label key={key}>
              <input type="checkbox" checked={form.fields.includes(key)} onChange={(e) =>
                set("fields", e.target.checked ? [...form.fields, key] : form.fields.filter((f) => f !== key))} />
              {name}
            </label>
          ))}
          <label>
            <input type="checkbox" checked={form.cover_art} onChange={(e) => set("cover_art", e.target.checked)} />
            Cover art
          </label>
        </fieldset>
        <label className="switch">
          <input type="checkbox" checked={form.large_artwork} onChange={(e) => set("large_artwork", e.target.checked)} />
          Download high-resolution artwork for large screens
        </label>
      </section>
      {autostart.available && (
        <section>
          <h2>Windows</h2>
          <label className="switch">
            <input type="checkbox" checked={autostart.enabled} onChange={(e) => startWithWindows(e.target.checked)} />
            Start with Windows, hidden in the tray
          </label>
        </section>
      )}
      <div className="buttons">
        <button className="primary" disabled={saving}>{saving ? "Saving…" : "Save settings"}</button>
        {message && <span role="status" className={message.ok ? "good" : "error"}>{message.text}</span>}
        {desktop && (
          <ConfirmButton className="quit" confirm="Music and the inbox will stop." onConfirm={quit}>Quit Meta Music</ConfirmButton>
        )}
      </div>
    </form>
  );
}
