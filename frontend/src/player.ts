import { useSyncExternalStore } from "react";
import { request } from "./api";

export interface Track {
  id: number;
  title: string;
  artist: string;
  album: string | null;
  albumartist: string;
  date: string | null;
  track: number | null;
  disc: number | null;
  genre: string | null;
  duration: number;
  codec: string;
  sample_rate: number | null;
  bit_depth: number | null;
  bitrate: number | null;
  lossless: boolean;
  has_art: boolean;
  colour: string | null;
  stamp: number;
}

export interface Equaliser { enabled: boolean; preset: string; gains: number[] }

interface State {
  queue: Track[];
  index: number;
  playing: boolean;
  shuffle: boolean;
  repeat: "off" | "all" | "one";
  volume: number;
  eq: Equaliser;
  outputRate: number | null;
  error: string | null;
}

export const BANDS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
export const MAX_GAIN = 12;
export const PRESETS: Record<string, number[]> = {
  Flat: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  "Bass boost": [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
  "Bass cut": [-6, -5, -4, -2, 0, 0, 0, 0, 0, 0],
  "Treble boost": [0, 0, 0, 0, 0, 1, 2, 4, 5, 6],
  Vocal: [-3, -2, -1, 1, 3, 4, 3, 2, 0, -1],
  Rock: [4, 3, 2, 0, -1, -1, 1, 2, 3, 4],
  Electronic: [5, 4, 1, 0, -2, 1, 0, 1, 4, 5],
  "Hip-hop": [5, 4, 2, 2, -1, -1, 1, 0, 2, 3],
  Acoustic: [3, 3, 2, 1, 1, 1, 2, 3, 2, 1],
  Classical: [3, 2, 1, 1, -1, -1, 0, 1, 2, 3],
  "Late night": [-4, -2, 0, 2, 3, 3, 2, 1, -1, -3],
};

const setUpFilter = (filter: BiquadFilterNode, band: number) => {
  filter.type = band === 0 ? "lowshelf" : band === BANDS.length - 1 ? "highshelf" : "peaking";
  filter.frequency.value = BANDS[band];
  filter.Q.value = 1.41; // one octave wide
};

let model: { rate: number; filters: BiquadFilterNode[] } | null = null;

/** Combined response in dB, calculated by the same filters that process the sound. */
export function response(gains: number[], frequencies: Float32Array<ArrayBuffer>, rate = 48000): Float32Array {
  if (model?.rate !== rate) {
    const context = new OfflineAudioContext(1, 1, rate);
    model = { rate, filters: BANDS.map((_, i) => {
      const filter = context.createBiquadFilter();
      setUpFilter(filter, i);
      return filter;
    }) };
  }
  const total = new Float32Array(frequencies.length);
  const magnitude = new Float32Array(frequencies.length);
  const phase = new Float32Array(frequencies.length);
  model.filters.forEach((filter, i) => {
    filter.gain.value = gains[i];
    filter.getFrequencyResponse(frequencies, magnitude, phase);
    for (let k = 0; k < total.length; k++) total[k] += 20 * Math.log10(magnitude[k]);
  });
  return total;
}

const SWEEP = Float32Array.from({ length: 240 }, (_, i) => 20 * 1000 ** (i / 239));

/** How far to lower the signal so that boosted bands can never clip. */
export const headroom = (eq: Equaliser, rate?: number) =>
  eq.enabled ? Math.max(0, ...response(eq.gains, SWEEP, rate)) : 0;

export const audioUrl = (track: Track) => `/api/library/${track.id}/audio?v=${track.stamp}`;
export const coverUrl = (track: Track, size: number) =>
  `/api/library/${track.id}/cover?size=${size}&v=${track.stamp}`;

const shuffled = <T,>(items: T[]) => {
  const out = [...items];
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
};

class Player {
  state: State = {
    queue: [], index: -1, playing: false, shuffle: false, repeat: "off", volume: 0.8,
    eq: { enabled: false, preset: "Flat", gains: PRESETS.Flat }, outputRate: null, error: null,
  };
  private listeners = new Set<() => void>();
  // Two decks, so the next track is already loaded when this one ends.
  private decks = [this.makeDeck(), this.makeDeck()];
  private active = 0;
  private loaded: (number | null)[] = [null, null];
  private ordered: Track[] = [];
  private context: AudioContext | null = null;
  private preamp!: GainNode;
  private filters: BiquadFilterNode[] = [];
  private output!: GainNode;
  private analyser!: AnalyserNode;
  private bins!: Uint8Array<ArrayBuffer>;
  private saveTimer = 0;

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private set(change: Partial<State>) {
    this.state = { ...this.state, ...change };
    this.listeners.forEach((listener) => listener());
  }

  get current(): Track | null { return this.state.queue[this.state.index] ?? null; }
  private get deck() { return this.decks[this.active]; }
  get time() { return this.deck.currentTime || 0; }
  get duration() {
    return Number.isFinite(this.deck.duration) ? this.deck.duration : this.current?.duration ?? 0;
  }

  private makeDeck() {
    const deck = new Audio();
    deck.preload = "auto";
    deck.addEventListener("ended", () => { if (deck === this.deck) this.finished(); });
    deck.addEventListener("timeupdate", () => {
      if (deck === this.deck && deck.duration - deck.currentTime < 20) this.prepareNext();
    });
    deck.addEventListener("error", () => {
      if (deck !== this.deck || !this.current || !deck.getAttribute("src")) return;
      this.loaded[this.active] = null;
      this.set({ playing: false, error: `“${this.current.title}” could not be played.` });
    });
    // Covers pauses that come from Windows, such as unplugging headphones.
    deck.addEventListener("pause", () => {
      // By the time this arrives the deck may already be playing the next track.
      if (deck === this.deck && deck.paused && !deck.ended && this.state.playing) this.set({ playing: false });
    });
    return deck;
  }

  private setUpAudio() {
    if (this.context) return;
    // The default rate matches the Windows output device, so sound is resampled at most once.
    const context = new AudioContext({ latencyHint: "playback" });
    this.preamp = context.createGain();
    this.filters = BANDS.map((_, i) => {
      const filter = context.createBiquadFilter();
      setUpFilter(filter, i);
      return filter;
    });
    this.output = context.createGain();
    this.analyser = context.createAnalyser();
    this.analyser.fftSize = 4096;
    this.analyser.smoothingTimeConstant = 0.78;
    this.bins = new Uint8Array(this.analyser.frequencyBinCount);
    for (const deck of this.decks) context.createMediaElementSource(deck).connect(this.preamp);
    let node: AudioNode = this.preamp;
    for (const filter of this.filters) node = node.connect(filter);
    node.connect(this.analyser);
    node.connect(this.output).connect(context.destination);
    this.context = context;
    this.applyEqualiser(true);
    this.output.gain.value = this.state.volume ** 2;
    this.set({ outputRate: context.sampleRate });
  }

  private glide(param: AudioParam, value: number, now = false) {
    if (now) param.value = value;
    else param.setTargetAtTime(value, this.context!.currentTime, 0.025); // no clicks
  }

  private applyEqualiser(now = false) {
    if (!this.context) return;
    const { eq } = this.state;
    this.filters.forEach((filter, i) => this.glide(filter.gain, eq.enabled ? eq.gains[i] : 0, now));
    this.glide(this.preamp.gain, 10 ** (-headroom(eq, this.context.sampleRate) / 20), now);
  }

  restore(volume: number, eq: Equaliser) {
    this.set({ volume, eq });
  }

  private save() {
    clearTimeout(this.saveTimer);
    this.saveTimer = window.setTimeout(() => {
      const { volume, eq } = this.state;
      request("PUT", "/settings", { volume, equaliser: eq }).catch(() => undefined);
    }, 400);
  }

  setVolume(volume: number) {
    this.set({ volume });
    if (this.context) this.glide(this.output.gain, volume ** 2);
    this.save();
  }

  setEqualiser(change: Partial<Equaliser>) {
    this.set({ eq: { ...this.state.eq, ...change } });
    this.applyEqualiser();
    this.save();
  }

  play(tracks: Track[], index = 0, shuffle = this.state.shuffle) {
    if (!tracks.length) return;
    this.ordered = tracks;
    if (shuffle) {
      const first = index >= 0 ? tracks[index] : tracks[Math.floor(Math.random() * tracks.length)];
      this.set({ queue: [first, ...shuffled(tracks.filter((t) => t !== first))], shuffle });
      this.start(0);
    } else {
      this.set({ queue: tracks, shuffle });
      this.start(Math.max(0, index));
    }
  }

  private start(index: number) {
    const track = this.state.queue[index];
    if (!track) return;
    this.setUpAudio();
    this.deck.pause();
    const spare = 1 - this.active;
    if (this.loaded[spare] === track.id) this.active = spare;
    else {
      this.deck.src = audioUrl(track);
      this.loaded[this.active] = track.id;
    }
    this.deck.currentTime = 0;
    this.set({ index, playing: true, error: null });
    this.announce(track);
    this.resume();
  }

  private resume() {
    const deck = this.deck;
    this.context?.resume();
    deck.play().catch((error: DOMException) => {
      // AbortError only means another track was chosen before this one started.
      if (deck === this.deck && error.name === "NotAllowedError") this.set({ playing: false });
    });
  }

  private nextIndex(): number | null {
    const { index, queue, repeat } = this.state;
    if (index + 1 < queue.length) return index + 1;
    return repeat === "all" && queue.length ? 0 : null;
  }

  private prepareNext() {
    const next = this.nextIndex();
    const track = next === null || this.state.repeat === "one" ? null : this.state.queue[next];
    const spare = 1 - this.active;
    if (!track || this.loaded[spare] === track.id || this.loaded[this.active] === track.id) return;
    this.decks[spare].src = audioUrl(track);
    this.loaded[spare] = track.id;
  }

  private finished() {
    if (this.state.repeat === "one") return this.start(this.state.index);
    const next = this.nextIndex();
    if (next === null) this.set({ playing: false });
    else this.start(next);
  }

  toggle = () => {
    if (!this.current) return;
    if (this.state.playing) {
      this.set({ playing: false });
      this.deck.pause();
    } else if (this.loaded[this.active] !== this.current.id) {
      this.start(this.state.index);
    } else {
      this.set({ playing: true, error: null });
      this.resume();
    }
  };

  next = () => {
    const next = this.nextIndex();
    if (next !== null) this.start(next);
  };

  previous = () => {
    if (this.time > 4 || this.state.index <= 0) this.seek(0);
    else this.start(this.state.index - 1);
  };

  jump(index: number) { this.start(index); }

  seek(seconds: number) {
    if (this.current) this.deck.currentTime = Math.max(0, Math.min(seconds, this.duration - 0.25));
  }

  toggleShuffle = () => {
    const { queue, index, shuffle } = this.state;
    const current = this.current;
    if (!current) return this.set({ shuffle: !shuffle });
    if (shuffle) this.set({ shuffle: false, queue: this.ordered, index: this.ordered.indexOf(current) });
    else this.set({
      shuffle: true, queue: [current, ...shuffled(queue.filter((_, i) => i !== index))], index: 0,
    });
  };

  cycleRepeat = () => {
    this.set({ repeat: ({ off: "all", all: "one", one: "off" } as const)[this.state.repeat] });
  };

  /** Fill `out` with levels from 0 to 1, spaced evenly by pitch. */
  spectrum(out: Float32Array) {
    if (!this.context || !this.state.playing) {
      for (let i = 0; i < out.length; i++) out[i] *= 0.9;
      return;
    }
    this.analyser.getByteFrequencyData(this.bins);
    const width = this.context.sampleRate / this.analyser.fftSize;
    for (let i = 0; i < out.length; i++) {
      const from = Math.floor((40 * 350 ** (i / out.length)) / width);
      const to = Math.max(from + 1, Math.floor((40 * 350 ** ((i + 1) / out.length)) / width));
      let peak = 0;
      for (let k = from; k < to && k < this.bins.length; k++) peak = Math.max(peak, this.bins[k]);
      out[i] = (peak / 255) ** 1.7;
    }
  }

  /** Media keys and the Windows volume overlay. */
  private announce(track: Track) {
    const session = navigator.mediaSession;
    if (!session) return;
    session.metadata = new MediaMetadata({
      title: track.title, artist: track.artist, album: track.album ?? "",
      artwork: track.has_art ? [{ src: coverUrl(track, 600), sizes: "600x600", type: "image/jpeg" }] : [],
    });
    session.setActionHandler("play", () => { if (!this.state.playing) this.toggle(); });
    session.setActionHandler("pause", () => { if (this.state.playing) this.toggle(); });
    session.setActionHandler("nexttrack", this.next);
    session.setActionHandler("previoustrack", this.previous);
  }
}

export const player = new Player();
export const usePlayer = () => useSyncExternalStore(player.subscribe, () => player.state);
