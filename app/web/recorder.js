// Microphone capture with MediaRecorder plus a live input level for the UI.

const PREFERRED_TYPES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/mp4", // Safari / iOS
  "audio/ogg;codecs=opus",
];

const MAX_SECONDS = 60;

export class Recorder {
  constructor({ onLevel, onAutoStop } = {}) {
    this.onLevel = onLevel ?? (() => {});
    this.onAutoStop = onAutoStop ?? (() => {});
    this.stream = null;
    this.media = null;
    this.chunks = [];
    this.ctx = null;
    this.raf = 0;
    this.timeout = 0;
  }

  static supported() {
    return Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
  }

  get recording() {
    return this.media?.state === "recording";
  }

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
    });
    const mimeType = PREFERRED_TYPES.find((t) => MediaRecorder.isTypeSupported(t));
    this.media = new MediaRecorder(this.stream, mimeType ? { mimeType } : undefined);
    this.chunks = [];
    this.media.ondataavailable = (e) => e.data.size && this.chunks.push(e.data);
    this.media.start(250);
    this.#meter();
    this.timeout = setTimeout(() => this.onAutoStop(), MAX_SECONDS * 1000);
  }

  stop() {
    return new Promise((resolve) => {
      if (!this.media || this.media.state === "inactive") return resolve(null);
      this.media.onstop = () => {
        const type = (this.media.mimeType || "audio/webm").split(";")[0];
        const ext = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
        const blob = new Blob(this.chunks, { type });
        this.#cleanup();
        resolve(new File([blob], `answer.${ext}`, { type }));
      };
      this.media.stop();
    });
  }

  cancel() {
    if (this.media && this.media.state !== "inactive") {
      this.media.onstop = null;
      this.media.stop();
    }
    this.#cleanup();
  }

  #meter() {
    try {
      this.ctx = new AudioContext();
      const analyser = this.ctx.createAnalyser();
      analyser.fftSize = 512;
      this.ctx.createMediaStreamSource(this.stream).connect(analyser);
      const buf = new Uint8Array(analyser.fftSize);
      const tick = () => {
        analyser.getByteTimeDomainData(buf);
        let peak = 0;
        for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
        this.onLevel(Math.min(1, peak / 64));
        this.raf = requestAnimationFrame(tick);
      };
      tick();
    } catch { /* level meter is decorative; recording still works */ }
  }

  #cleanup() {
    clearTimeout(this.timeout);
    cancelAnimationFrame(this.raf);
    this.onLevel(0);
    this.ctx?.close().catch(() => {});
    this.ctx = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
  }
}

// A small mic button: tap to record, tap again (or reach the time limit) to send.
// Hidden when the browser cannot record. Returns { cancel } to stop without sending.
export function micToggle(button, {
  onFile,
  onStatus = () => {},
  onStart = () => {},
  isBusy = () => false,
  listening = "Je t'écoute… Appuie encore pour envoyer.",
  denied = "Micro refusé. Autorise le micro dans le navigateur, ou écris.",
} = {}) {
  if (!Recorder.supported()) {
    button.hidden = true;
    return { cancel() {} };
  }
  const recorder = new Recorder({
    onLevel: (lv) => button.style.setProperty("--level", lv.toFixed(2)),
    onAutoStop: () => toggle(),
  });

  async function toggle() {
    if (isBusy()) return;
    if (!recorder.recording) {
      onStart();
      try {
        await recorder.start();
        button.setAttribute("aria-pressed", "true");
        onStatus(listening);
      } catch {
        onStatus(denied, true);
      }
      return;
    }
    button.setAttribute("aria-pressed", "false");
    const file = await recorder.stop();
    if (file && file.size > 0) onFile(file);
  }
  button.addEventListener("click", toggle);

  return {
    cancel() {
      recorder.cancel();
      button.setAttribute("aria-pressed", "false");
    },
  };
}
