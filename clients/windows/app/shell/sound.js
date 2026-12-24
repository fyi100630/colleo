"use strict";
// The microphone, the voice of a Live model, and the computer's own voices.
// A page nobody sees: Windows' sound is easiest to reach from here, with its
// echo cancellation for calls.

const say = (e, more) => webkit.messageHandlers.colleo.postMessage({ e, ...more });
const RATE = 24000;
const CHUNK = RATE / 25; // 40 ms
let mic = null; // { stream, context, turn }
let turn = 0;
let speaker = null; // { context, until, sources }

const b64 = (bytes) => { let s = ""; for (const b of bytes) s += String.fromCharCode(b); return btoa(s); };
const unb64 = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

async function devices() {
  const all = await navigator.mediaDevices.enumerateDevices();
  const mics = all.filter((d) => d.kind === "audioinput" && !["default", "communications"].includes(d.deviceId));
  say("mics", { mics: mics.map((d) => ({ id: d.deviceId, name: d.label || "Microphone" })) });
}

window.micOff = () => {
  turn += 1;
  if (mic) { for (const t of mic.stream.getTracks()) t.stop(); mic.context.close(); }
  mic = null;
};

window.micOn = async (id, device, call) => {
  window.micOff();
  const mine = turn;
  const want = { echoCancellation: call, noiseSuppression: call, autoGainControl: true, channelCount: 1 };
  if (device) want.deviceId = { exact: device };
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: want }).catch((err) => {
      if (!device || err.name === "NotAllowedError") throw err;
      delete want.deviceId; // it was unplugged: the default one instead
      return navigator.mediaDevices.getUserMedia({ audio: want });
    });
    if (mine !== turn) { for (const t of stream.getTracks()) t.stop(); return; }
    const context = new AudioContext({ sampleRate: RATE });
    mic = { stream, context };
    await context.audioWorklet.addModule("colleo://shell/worklet.js");
    if (mine !== turn) return;
    const node = new AudioWorkletNode(context, "colleo-mic", { numberOfOutputs: 0, processorOptions: { chunk: CHUNK } });
    node.port.onmessage = (m) => { if (mine === turn) say("pcm", { id, pcm: b64(new Uint8Array(m.data)) }); };
    context.createMediaStreamSource(stream).connect(node);
  } catch (err) {
    if (mine === turn) { window.micOff(); say("mic_failed", { id, why: String(err.name || err) }); }
  }
  devices();
};

window.play = (text) => {
  const bytes = unb64(text), n = bytes.length >> 1;
  if (!n) return;
  speaker ||= { context: new AudioContext({ sampleRate: RATE }), until: 0, sources: new Set() };
  const { context, sources } = speaker;
  const buffer = context.createBuffer(1, n, RATE), out = buffer.getChannelData(0), view = new DataView(bytes.buffer);
  for (let i = 0; i < n; i++) out[i] = view.getInt16(i * 2, true) / 32768;
  const source = context.createBufferSource();
  source.buffer = buffer;
  source.connect(context.destination);
  source.onended = () => sources.delete(source);
  sources.add(source);
  speaker.until = Math.max(speaker.until, context.currentTime + 0.06);
  source.start(speaker.until);
  speaker.until += n / RATE;
};

window.hush = () => {
  if (!speaker) return;
  for (const s of speaker.sources) { s.onended = null; s.stop(); }
  speaker.sources.clear();
  speaker.until = 0;
};

const voices = () => say("voices", { voices: speechSynthesis.getVoices().filter((v) => v.localService).map((v) => [v.name, v.lang]) });

window.speak = (id, text, voice, language, pitch) => {
  const u = new SpeechSynthesisUtterance(text);
  // Only voices of this computer: an online one would send the text away.
  const all = speechSynthesis.getVoices().filter((v) => v.localService);
  const own = (language || "").toLowerCase().split("-")[0];
  u.voice = all.find((v) => v.name === voice) || all.find((v) => v.lang.toLowerCase().split("-")[0] === own) || all.find((v) => v.default) || all[0] || null;
  if (!u.voice) return say("spoken", { id });
  u.lang = u.voice.lang;
  u.pitch = pitch || 1;
  u.onend = u.onerror = () => say("spoken", { id });
  return speechSynthesis.speak(u);
};

window.unspeak = () => speechSynthesis.cancel();

speechSynthesis.onvoiceschanged = voices;
navigator.mediaDevices.ondevicechange = devices;
devices();
voices();
