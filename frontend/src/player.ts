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
  art_stamp?: string;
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
  `/api/library/${track.id}/cover?size=${size}&v=${track.art_stamp ?? track.stamp}`;

const shuffled = <T,>(items: T[]) => {
  const out = [...items];
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
};

interface Voice { track: Track; buffer: AudioBuffer; source: AudioBufferSourceNode; gain: GainNode; startedAt: number; offset: number }
const LONGEST = 15 * 60; // seconds; longer tracks would take too much memory
const cutShort = (track: Track, buffer: AudioBuffer) => buffer.duration < track.duration - 2;

class Player {
  state: State = {
    queue: [], index: -1, playing: false, shuffle: false, repeat: "off", volume: 0.8,
    eq: { enabled: false, preset: "Flat", gains: PRESETS.Flat }, outputRate: null, error: null,
  };
  private listeners = new Set<() => void>();
  private ordered: Track[] = [];
  private context: AudioContext | null = null;
  private preamp!: GainNode;
  private filters: BiquadFilterNode[] = [];
  private output!: GainNode;
  private analyser!: AnalyserNode;
  private bins!: Uint8Array<ArrayBuffer>;
  private saveTimer = 0;

  // Tracks are decoded to memory and joined on the exact sample, so there is no gap between them.
  private voice: Voice | null = null;
  private following: Voice | null = null;
  private buffers = new Map<string, Promise<AudioBuffer>>();
  private preparing = false;
  private unplayable = ""; // the turn and track that could not be prepared
  private position = 0;
  private turn = 0; // goes up with every start, stop and seek, so that late replies are ignored
  // This element is silent. Windows needs it for media keys and the volume overlay. It also plays
  // tracks that are too long to keep in memory.
  private element = this.makeElement();
  private elementGain!: GainNode;
  private streaming = false;

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private set(change: Partial<State>) {
    this.state = { ...this.state, ...change };
    this.listeners.forEach((listener) => listener());
  }

  get current(): Track | null { return this.state.queue[this.state.index] ?? null; }
  get time() {
    if (this.streaming) return this.element.currentTime || 0;
    if (!this.voice || !this.context) return this.position;
    const { offset, startedAt, buffer } = this.voice;
    return Math.max(offset, Math.min(buffer.duration, offset + this.context.currentTime - startedAt));
  }
  get duration() {
    if (this.streaming && Number.isFinite(this.element.duration)) return this.element.duration;
    return this.voice?.buffer.duration ?? this.current?.duration ?? 0;
  }

  private makeElement() {
    const element = new Audio();
    element.preload = "auto";
    element.addEventListener("ended", () => { if (this.streaming) this.finished(); });
    element.addEventListener("error", () => {
      if (this.streaming && this.current && element.getAttribute("src")) this.fail();
    });
    // Covers pauses that come from Windows, such as unplugging headphones.
    element.addEventListener("pause", () => {
      if (element.paused && !element.ended && this.state.playing) this.pause();
    });
    setInterval(() => this.tick(), 100);
    return element;
  }

  private fail() {
    this.halt();
    this.element.pause();
    this.set({ playing: false, error: `“${this.current?.title}” could not be played.` });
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
    this.elementGain = context.createGain();
    this.elementGain.gain.value = 0;
    context.createMediaElementSource(this.element).connect(this.elementGain).connect(this.preamp);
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
    this.halt();
    this.position = 0;
    this.set({ index, playing: true, error: null });
    this.launch();
  }

  /** Play the current track from the current position. */
  private async launch() {
    const track = this.current!, turn = ++this.turn;
    this.setUpAudio();
    this.context!.resume();
    this.streaming = track.duration > LONGEST;
    this.follow(track);
    if (this.streaming) return;
    try {
      const buffer = await this.decode(track);
      if (turn !== this.turn) return;
      // A damaged file can stop decoding early. The element skips the damage and carries on.
      if (cutShort(track, buffer)) throw new Error("damaged");
      this.voice = this.speak(track, buffer, this.context!.currentTime + 0.03, this.position, true);
      this.report();
    } catch {
      if (turn !== this.turn) return;
      this.streaming = true; // the element may still manage
      this.follow(track);
    }
  }

  /** Keep the element on the same track. */
  private follow(track: Track) {
    const address = audioUrl(track);
    if (this.element.getAttribute("src") !== address) this.element.src = address;
    this.element.loop = !this.streaming;
    this.elementGain.gain.value = this.streaming ? 1 : 0;
    this.element.currentTime = this.position;
    this.announce(track);
    this.element.play().catch((error: DOMException) => {
      if (error.name === "NotAllowedError") this.pause();
      else if (error.name === "NotSupportedError" && this.streaming) this.fail();
    });
  }

  private decode(track: Track): Promise<AudioBuffer> {
    const key = audioUrl(track);
    let buffer = this.buffers.get(key);
    if (!buffer) {
      buffer = fetch(key).then((reply) => {
        if (!reply.ok) throw new Error("unavailable");
        return reply.arrayBuffer();
      }).then((data) => this.context!.decodeAudioData(data));
      this.buffers.set(key, buffer);
      buffer.catch(() => this.buffers.delete(key));
    }
    // Only this track and the next one stay in memory.
    const next = this.upcoming();
    const keep = new Set([key, this.current && audioUrl(this.current), next && audioUrl(next)]);
    for (const old of this.buffers.keys()) if (!keep.has(old)) this.buffers.delete(old);
    return buffer;
  }

  private speak(track: Track, buffer: AudioBuffer, when: number, offset: number, fade: boolean): Voice {
    const source = this.context!.createBufferSource(), gain = this.context!.createGain();
    source.buffer = buffer;
    source.connect(gain).connect(this.preamp);
    if (fade && offset > 0) {
      gain.gain.setValueAtTime(0, when);
      gain.gain.linearRampToValueAtTime(1, when + 0.01);
    }
    source.start(when, Math.min(offset, buffer.duration));
    return { track, buffer, source, gain, startedAt: when, offset };
  }

  private hush(voice: Voice | null) {
    if (!voice || !this.context) return;
    const now = this.context.currentTime;
    if (voice.startedAt > now) voice.source.stop();
    else {
      voice.gain.gain.setTargetAtTime(0, now, 0.004); // no click
      voice.source.stop(now + 0.03);
    }
  }

  private dropFollowing() {
    this.hush(this.following);
    this.following = null;
  }

  private halt() {
    this.turn++;
    this.hush(this.voice);
    this.dropFollowing();
    this.voice = null;
  }

  private nextIndex(): number | null {
    const { index, queue, repeat } = this.state;
    if (index + 1 < queue.length) return index + 1;
    return repeat === "all" && queue.length ? 0 : null;
  }

  private upcoming(): Track | null {
    if (this.state.repeat === "one") return this.current;
    const next = this.nextIndex();
    return next === null ? null : this.state.queue[next];
  }

  private tick() {
    if (!this.state.playing || !this.context) return;
    const left = this.duration - this.time;
    if (left < 25) this.prepare();
    const voice = this.voice;
    if (!voice || this.context.currentTime < voice.startedAt + voice.buffer.duration - voice.offset) return;
    if (!this.following) return this.finished();
    // The next track is already sounding. Only the display has to catch up.
    this.turn++;
    this.voice = this.following;
    this.following = null;
    this.position = 0;
    if (this.state.repeat !== "one") this.set({ index: this.nextIndex()! });
    this.follow(this.voice.track);
    this.report();
  }

  /** Line the next track up behind this one. */
  private async prepare() {
    const next = this.upcoming(), voice = this.voice, turn = this.turn;
    if (this.following || this.preparing || !next || next.duration > LONGEST || this.unplayable === `${turn}:${next.id}`) return;
    this.preparing = true;
    try {
      const buffer = await this.decode(next);
      if (!voice || turn !== this.turn || this.following || this.upcoming() !== next || cutShort(next, buffer)) return;
      const seam = voice.startedAt + voice.buffer.duration - voice.offset;
      if (seam > this.context!.currentTime + 0.01) this.following = this.speak(next, buffer, seam, 0, false);
    } catch {
      // It is tried again, with a message, when its turn comes.
      this.unplayable = `${turn}:${next.id}`;
    } finally {
      this.preparing = false;
    }
  }

  private finished() {
    if (this.state.repeat === "one") return this.start(this.state.index);
    const next = this.nextIndex();
    if (next !== null) return this.start(next);
    this.halt();
    this.position = 0;
    this.set({ playing: false });
    this.element.pause();
  }

  private pause() {
    this.position = this.time;
    this.halt();
    this.set({ playing: false });
    this.element.pause();
    this.report();
  }

  toggle = () => {
    if (!this.current) return;
    if (this.state.playing) return this.pause();
    this.set({ playing: true, error: null });
    this.launch();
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
    if (!this.current) return;
    const position = Math.max(0, Math.min(seconds, this.duration - 0.25));
    const voice = this.voice;
    this.position = position;
    this.element.currentTime = position;
    if (voice) {
      this.halt();
      this.voice = this.speak(voice.track, voice.buffer, this.context!.currentTime + 0.02, position, true);
    }
    this.report();
  }

  /** Let go of tracks that are about to be removed. */
  forget(ids: number[]) {
    const gone = new Set(ids), { queue, index } = this.state, current = this.current;
    if (!queue.some((t) => gone.has(t.id))) return;
    this.ordered = this.ordered.filter((t) => !gone.has(t.id));
    const left = queue.filter((t) => !gone.has(t.id));
    this.dropFollowing();
    if (current && gone.has(current.id)) {
      this.halt();
      this.streaming = false;
      this.position = 0;
      this.set({ queue: left, index: left.length ? Math.min(queue.slice(0, index).filter((t) => !gone.has(t.id)).length, left.length - 1) : -1, playing: false });
      this.element.pause();
      this.element.removeAttribute("src");
      this.element.load();
    } else this.set({ queue: left, index: current ? left.indexOf(current) : -1 });
  }

  toggleShuffle = () => {
    this.dropFollowing();
    const { queue, index, shuffle } = this.state;
    const current = this.current;
    if (!current) return this.set({ shuffle: !shuffle });
    if (shuffle) this.set({ shuffle: false, queue: this.ordered, index: this.ordered.indexOf(current) });
    else this.set({
      shuffle: true, queue: [current, ...shuffled(queue.filter((_, i) => i !== index))], index: 0,
    });
  };

  cycleRepeat = () => {
    this.dropFollowing();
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

  private report() {
    if (!this.duration) return;
    navigator.mediaSession?.setPositionState?.({ duration: this.duration, position: Math.min(this.time, this.duration) });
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
