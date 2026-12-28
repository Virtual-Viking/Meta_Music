import { useMemo } from "react";
import { BANDS, MAX_GAIN, PRESETS, headroom, player, response, usePlayer } from "./player";

const name = (hz: number) => (hz >= 1000 ? `${hz / 1000}k` : String(hz));
const signed = (db: number) => `${db > 0 ? "+" : ""}${+db.toFixed(1)}`;

// One octave per band, so the curve lines up with the sliders below it.
const POINTS = 121;
const FREQUENCIES = Float32Array.from({ length: POINTS }, (_, i) => Math.min(20000, 31.25 * 2 ** ((i / (POINTS - 1)) * 10 - 0.5)));

export function EqualiserPanel() {
  const { eq, outputRate } = usePlayer();
  const curve = useMemo(() => {
    const levels = response(eq.gains, FREQUENCIES, outputRate ?? undefined);
    return Array.from(levels, (db, i) =>
      `${i ? "L" : "M"}${((i / (POINTS - 1)) * 1000).toFixed(1)} ${(60 - Math.max(-14, Math.min(14, db)) * 4).toFixed(1)}`).join("");
  }, [eq.gains, outputRate]);
  const lowered = headroom(eq, outputRate ?? undefined);

  return (
    <section className={`equaliser ${eq.enabled ? "" : "off"}`} aria-label="Equaliser">
      <div className="eq-bar">
        <label className="switch">
          <input type="checkbox" role="switch" checked={eq.enabled}
            onChange={(e) => player.setEqualiser({ enabled: e.target.checked })} />
          Equaliser
        </label>
        <select aria-label="Preset" value={eq.preset} onChange={(e) =>
          player.setEqualiser({ enabled: true, preset: e.target.value, gains: PRESETS[e.target.value] })}>
          {eq.preset === "Custom" && <option disabled>Custom</option>}
          {Object.keys(PRESETS).map((preset) => <option key={preset}>{preset}</option>)}
        </select>
      </div>
      <svg className="eq-curve" viewBox="0 0 1000 120" preserveAspectRatio="none" aria-hidden="true">
        <path className="zero" d="M0 60H1000" />
        <path className="fill" d={`${curve}L1000 60L0 60Z`} />
        <path className="line" d={curve} />
      </svg>
      <div className="eq-bands">
        {BANDS.map((hz, i) => (
          <label key={hz}>
            <output>{signed(eq.gains[i])}</output>
            <input type="range" min={-MAX_GAIN} max={MAX_GAIN} step="0.5" value={eq.gains[i]}
              aria-label={`${name(hz)} hertz`} aria-valuetext={`${signed(eq.gains[i])} decibels`}
              onDoubleClick={() => player.setEqualiser({ preset: "Custom", gains: eq.gains.map((g, k) => (k === i ? 0 : g)) })}
              onChange={(e) => player.setEqualiser({
                enabled: true, preset: "Custom", gains: eq.gains.map((g, k) => (k === i ? Number(e.target.value) : g)),
              })} />
            <span>{name(hz)}</span>
          </label>
        ))}
      </div>
      <p className="muted">
        {!eq.enabled ? "Off. The sound is not altered."
          : lowered > 0.05 ? `Lowered by ${lowered.toFixed(1)} dB so boosted bands can't distort.`
            : "Double-click a slider to reset it."}
      </p>
    </section>
  );
}
