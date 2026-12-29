import { useState } from "react";
import { request, usePoll } from "./api";
import { ConfirmButton } from "./ui";

interface ShareStatus {
  enabled: boolean; running: boolean; error: string | null; code: string | null;
  links: string[]; qr: string | null; can_upload: boolean;
}

export function SharePage() {
  const { data, error, refresh } = usePoll<ShareStatus>("/share", 4000);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const send = async (path: string, body?: unknown) => {
    setBusy(true);
    setFailed(null);
    await request("POST", path, body).catch((e: Error) => setFailed(e.message));
    setBusy(false);
    refresh();
  };
  if (!data) return error ? null : <p className="muted">Loading…</p>;
  const problem = failed ?? data.error;

  return (
    <div className="share">
      <header>
        <div>
          <h1>Share on your home network</h1>
          <p className="muted">Play and download your music on a phone, and send music back to this PC.</p>
        </div>
        <label className="switch">
          <input type="checkbox" checked={data.enabled} disabled={busy} onChange={(e) => send("/share", { enabled: e.target.checked })} />
          {data.enabled ? "On" : "Off"}
        </label>
      </header>
      {problem && <p className="banner bad" role="alert">{problem}</p>}
      {!data.enabled && (
        <p className="banner">
          Off. When you turn it on, Windows may ask whether to allow Meta Music on your network. Choose private networks only.
        </p>
      )}
      {data.running && !data.links.length && <p className="banner bad" role="alert">This PC is not connected to a home network.</p>}
      {data.running && data.qr && (
        <>
          <div className="share-main">
            <img className="qr" src={data.qr} alt="QR code that opens your library" />
            <div>
              <h2>On your phone</h2>
              <ol>
                <li>Join the same Wi-Fi as this PC.</li>
                <li>Scan the code with the camera.</li>
                <li>Play, download, or tap Send music{data.can_upload ? " to add songs to your inbox." : ". Choose an inbox folder in Settings first."}</li>
              </ol>
              <p>Or open <strong className="code">{data.links[0]}</strong> and enter <strong className="code">{data.code}</strong></p>
              {data.links.length > 1 && <p className="muted">If that doesn’t open, try {data.links.slice(1).join(" or ")}</p>}
            </div>
          </div>
          <section>
            <h2>In a file manager</h2>
            <p>Add a WebDAV connection with these details. Any user name works.</p>
            <dl>
              <div><dt>Address</dt><dd className="code">{data.links[0]}/dav/</dd></div>
              <div><dt>User name</dt><dd className="code">music</dd></div>
              <div><dt>Password</dt><dd className="code">{data.code}</dd></div>
            </dl>
            <p className="muted">The library can’t be changed from there. Songs copied into the Inbox folder are identified as usual.</p>
          </section>
          <section>
            <p className="muted">
              Anyone on your network who has the code can use this. The connection isn’t encrypted, so don’t turn it on when using public Wi-Fi.
            </p>
            <ConfirmButton confirm="Connected devices will need the new code." onConfirm={() => send("/share/code")}>Change the code</ConfirmButton>
          </section>
        </>
      )}
    </div>
  );
}
