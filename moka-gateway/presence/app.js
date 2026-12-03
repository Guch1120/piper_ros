const elements = Object.fromEntries(
  ['login', 'token', 'connection', 'mic', 'listening', 'image', 'avatar', 'speaker', 'placeholder']
    .map(id => [id, document.getElementById(id)])
);
const shown = {};
const recognitionType = window.SpeechRecognition || window.webkitSpeechRecognition;
let token = '';
let recognition;
let micEnabled = false;
let speaking = false;
let wakeDeadline = 0;
let muteTimer;

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options, headers: { 'X-Moka-Token': token, ...options.headers }, cache: 'no-store'
  });
  if (!response.ok) throw new Error(String(response.status));
  return response;
}

function setMicStatus() {
  const ready = micEnabled && !speaking;
  elements.mic.textContent = micEnabled ? 'ミュート' : 'マイクを有効化';
  elements.listening.textContent = ready
    ? (Date.now() < wakeDeadline ? '聞き取り中' : '「モカ」を待機中')
    : (speaking ? '再生中・マイク停止' : 'ミュート中');
}

function stopListening() {
  wakeDeadline = 0;
  clearTimeout(muteTimer);
  recognition?.abort();
  setMicStatus();
}

function restartListening() {
  if (!micEnabled || speaking) return;
  try { recognition.start(); } catch (error) {
    if (error.name !== 'InvalidStateError') throw error;
  }
}

async function transcript(text) {
  wakeDeadline = 0;
  clearTimeout(muteTimer);
  setMicStatus();
  if (!text) return;
  try {
    await api('/microphone/transcripts', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({text})
    });
  } catch {
    elements.connection.textContent = '文字起こしの送信に失敗';
  }
}

async function enableMic() {
  if (!window.isSecureContext || !recognitionType || !('processLocally' in recognitionType.prototype)
      || typeof recognitionType.available !== 'function') {
    elements.listening.textContent = 'この環境では端末内の音声認識を利用できません';
    return;
  }
  const options = { langs: ['ja-JP'], processLocally: true };
  const status = await recognitionType.available(options);
  if (status === 'unavailable') {
    elements.listening.textContent = '日本語の端末内音声認識を利用できません';
    return;
  }
  if (status !== 'available' && !(await recognitionType.install(options))) {
    elements.listening.textContent = '端末内音声認識の言語を準備できません';
    return;
  }
  recognition = new recognitionType();
  recognition.processLocally = true;
  recognition.lang = 'ja-JP';
  recognition.continuous = true;
  recognition.onend = () => { if (micEnabled && !speaking) setTimeout(restartListening, 200); };
  recognition.onerror = event => {
    if (['aborted', 'no-speech'].includes(event.error)) return;
    micEnabled = false;
    setMicStatus();
    elements.listening.textContent = '端末内音声認識エラー';
  };
  recognition.onresult = event => {
    if (!micEnabled || speaking) return;
    for (let i = event.resultIndex; i < event.results.length; i++) {
      if (!event.results[i].isFinal) continue;
      const text = event.results[i][0].transcript.trim();
      if (Date.now() < wakeDeadline && text) { void transcript(text); return; }
      const wake = text.match(/^(?:ねえ[、, ]*)?(?:モカ|moka)[、,:： ]*(.*)$/i);
      if (!wake) continue;
      if (wake[1]) { void transcript(wake[1]); return; }
      wakeDeadline = Date.now() + 15000;
      clearTimeout(muteTimer);
      muteTimer = setTimeout(setMicStatus, 15000);
      setMicStatus();
    }
  };
  micEnabled = true;
  setMicStatus();
  restartListening();
}

function clearVisual(kind) {
  const element = elements[kind];
  element.hidden = true;
  if (element.src.startsWith('blob:')) URL.revokeObjectURL(element.src);
  element.removeAttribute('src');
  delete shown[kind];
}

async function updateMedia(kind, entry) {
  if (!entry || shown[kind] === entry.id) return;
  const element = kind === 'audio' ? elements.speaker : elements[kind];
  const response = await api('/presence/media/' + entry.id);
  const url = URL.createObjectURL(await response.blob());
  if (element.src.startsWith('blob:')) URL.revokeObjectURL(element.src);
  element.src = url;
  shown[kind] = entry.id;
  if (kind === 'audio') {
    try { await element.play(); } catch { elements.connection.textContent = '再生ボタンを押してください'; }
  } else {
    element.hidden = false;
  }
}

async function poll() {
  try {
    const {media} = await (await api('/presence/state')).json();
    elements.connection.textContent = '接続中';
    for (const kind of ['image', 'avatar']) {
      if (!media[kind]) clearVisual(kind);
      else await updateMedia(kind, media[kind]);
    }
    elements.placeholder.hidden = Boolean(media.image || media.avatar);
    await updateMedia('audio', media.audio);
  } catch (error) {
    elements.connection.textContent = '接続を確認してください';
    if (error.message === '401') {
      micEnabled = false;
      stopListening();
      elements.mic.disabled = true;
      elements.login.hidden = false;
      return;
    }
  }
  setTimeout(poll, 600);
}

elements.login.addEventListener('submit', event => {
  event.preventDefault();
  token = elements.token.value;
  elements.token.value = '';
  elements.login.hidden = true;
  elements.mic.disabled = false;
  void poll();
});
elements.mic.addEventListener('click', async () => {
  if (micEnabled) {
    micEnabled = false;
    stopListening();
    return;
  }
  try { await enableMic(); } catch { elements.listening.textContent = 'マイクを開始できません'; }
});
elements.speaker.addEventListener('play', () => { speaking = true; stopListening(); });
for (const event of ['ended', 'pause', 'error']) {
  elements.speaker.addEventListener(event, () => {
    speaking = false;
    setMicStatus();
    restartListening();
  });
}
