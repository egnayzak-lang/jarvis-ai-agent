// JARVIS AI web client. Created & Developed by Omar Waled.
const $ = (id) => document.getElementById(id);
const messages = $('messages');
const stage = $('stage');
let busy = false;
let conversationId = null;

function mode(m) {
  stage.classList.remove('listening', 'speaking');
  if (m !== 'idle') stage.classList.add(m);
  $('indicator').textContent =
    { idle: 'JARVIS جاهز', listening: 'JARVIS بيسمعك...', speaking: 'JARVIS بيتكلم...' }[m];
}

function bubble(role, content) {
  messages.querySelector('.welcome')?.remove();
  const d = document.createElement('div');
  d.className = 'bubble ' + role;
  d.textContent = content;
  messages.appendChild(d);
  messages.scrollTop = messages.scrollHeight;
  return d;
}

// Browsers block window.open() that happens after an await, so fall back to a
// link the user can click instead of pretending the tab opened.
function openUrl(url, preOpened) {
  if (preOpened && !preOpened.closed) {
    preOpened.location.href = url;
    return true;
  }
  const w = window.open(url, '_blank', 'noopener,noreferrer');
  return !!w;
}

// Must run inside the click/submit handler, before any await.
function preOpenFor(text) {
  const looksLikeACommand =
    /^(افتح|شغل|شغّل|روح على|ابحث|دور|open|launch|start|search|google|go to)(\s|$)/i.test(text.trim());
  return looksLikeACommand ? window.open('about:blank', '_blank') : null;
}

function addLink(el, url) {
  const a = document.createElement('a');
  a.href = url;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  a.textContent = '↗ افتح الرابط';
  a.className = 'bubble-link';
  el.appendChild(document.createElement('br'));
  el.appendChild(a);
}

async function request(path, method, body) {
  const r = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try {
    data = await r.json();
  } catch {
    data = {};
  }
  if (!r.ok) throw Error(data.detail || 'خطأ من السيرفر (' + r.status + ')');
  return data;
}

const post = (path, body) => request(path, 'POST', body);

// One model call per message: text arrives as server-sent events while the
// model writes it, and tool calls come back as events the UI can show.
async function streamAgent(message, handlers) {
  const res = await fetch('/api/agent/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, conversation_id: conversationId }),
  });
  if (!res.ok) {
    let detail = 'خطأ من السيرفر (' + res.status + ')';
    try {
      const j = await res.json();
      detail = j.detail || detail;
    } catch {}
    throw Error(detail);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf('\n\n')) >= 0) {
      const raw = buffer.slice(0, cut).trim();
      buffer = buffer.slice(cut + 2);
      if (!raw.startsWith('data:')) continue;
      let evt;
      try {
        evt = JSON.parse(raw.slice(5).trim());
      } catch {
        continue;
      }
      if (evt.error) throw Error(evt.error);
      if (evt.delta && handlers.delta) handlers.delta(evt.delta);
      if (evt.tool && handlers.tool) handlers.tool(evt.tool);
      if (evt.confirm && handlers.confirm) handlers.confirm(evt.confirm);
      if (evt.done) {
        if (evt.conversation_id) conversationId = evt.conversation_id;
        return evt;
      }
    }
  }
  return null;
}

function toolLine(trace) {
  const line = document.createElement('div');
  line.className = 'tool-line';
  line.textContent = '⚙ ' + trace.tool + (trace.argument ? ' · ' + trace.argument : '');
  line.title = trace.reply || '';
  messages.appendChild(line);
  messages.scrollTop = messages.scrollHeight;
}

function speak(text) {
  if (!$('speak').checked || !('speechSynthesis' in window)) {
    mode('idle');
    scheduleListen();
    return;
  }
  try {
    rec?.stop();
  } catch {}
  speakingNow = true;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.lang = /[\u0600-\u06ff]/.test(text) ? 'ar-EG' : 'en-US';
  u.onstart = () => mode('speaking');
  const done = () => {
    speakingNow = false;
    mode('idle');
    scheduleListen();
  };
  u.onend = done;
  u.onerror = done;
  speechSynthesis.speak(u);
}

// ------------------------------------------------------------- conversations
async function loadConversations() {
  const list = $('conversations');
  if (!list) return;
  try {
    const rows = await (await fetch('/api/conversations')).json();
    list.replaceChildren();
    if (!rows.length) {
      const empty = document.createElement('div');
      empty.className = 'conv-empty';
      empty.textContent = 'مفيش محادثات لسه';
      list.appendChild(empty);
      return;
    }
    for (const row of rows) {
      const item = document.createElement('div');
      item.className = 'conv' + (row.id === conversationId ? ' active' : '');
      const label = document.createElement('span');
      label.textContent = row.title || 'محادثة';
      label.title = row.title || '';
      const del = document.createElement('button');
      del.className = 'del';
      del.type = 'button';
      del.textContent = '×';
      del.title = 'احذف المحادثة';
      del.onclick = async (e) => {
        e.stopPropagation();
        if (!confirm('تحذف المحادثة دي؟')) return;
        await fetch('/api/conversations/' + row.id, { method: 'DELETE' });
        if (conversationId === row.id) {
          conversationId = null;
          messages.replaceChildren();
          bubble('assistant', 'بدأنا محادثة جديدة.');
        }
        loadConversations();
      };
      item.append(label, del);
      item.onclick = () => openConversation(row.id);
      list.appendChild(item);
    }
  } catch {
    list.replaceChildren();
  }
}

async function openConversation(id) {
  conversationId = id;
  const rows = await (await fetch('/api/history?conversation_id=' + id)).json();
  messages.replaceChildren();
  if (!rows.length) bubble('assistant', 'محادثة جديدة.');
  rows.forEach((m) => bubble(m.role, m.content));
  loadConversations();
}

async function newChat() {
  const created = await post('/api/conversations', { title: '' });
  conversationId = created.id;
  messages.replaceChildren();
  bubble('assistant', 'بدأنا محادثة جديدة.');
  loadConversations();
  $('input').focus();
}

async function init() {
  try {
    const [s, convs] = await Promise.all([fetch('/api/status'), fetch('/api/conversations')]);
    if (!s.ok) throw Error('status ' + s.status);
    const status = await s.json();
    $('state').textContent = '● Online';
    $('statusText').textContent = status.ai_configured
      ? 'Gemini configured · Voice ready'
      : 'أضف Gemini API Key للمحادثة';
    const rows = await convs.json();
    if (rows.length) {
      conversationId = rows[0].id;
      const history = await (await fetch('/api/history?conversation_id=' + conversationId)).json();
      history.forEach((m) => bubble(m.role, m.content));
    }
    loadConversations();
  } catch {
    $('state').textContent = 'السيرفر غير متصل';
    $('statusText').textContent = 'السيرفر غير متصل. شغّل run_web.bat تاني.';
  }
}

async function send(text, preOpened) {
  if (busy || !text.trim()) {
    preOpened?.close();
    return;
  }
  busy = true;
  $('send').disabled = true;
  const original = text.trim();
  bubble('user', original);
  const wait = bubble('assistant', 'جارٍ التنفيذ...');
  let usedPreOpen = false;
  try {
    // 1) Notes: needs an explicit confirmation, handled here.
    const note = original.match(/^(?:احفظ ملاحظة|سجل ملاحظة|save note|take a note)\s*[:：-]?\s+(.+)$/i);
    if (note) {
      if (!window.confirm('تحفظ الملاحظة على الكمبيوتر؟')) {
        wait.textContent = 'تم إلغاء الحفظ.';
        return;
      }
      const nr = await post('/api/notes', { text: note[1], confirm: true });
      wait.textContent = nr.reply;
      speak(nr.reply);
      return;
    }

    // 2) Deterministic commands (open a known site or app, search, open a domain).
    //    These work without a Gemini key, so they are tried first.
    let a = await post('/api/action', { message: original, conversation_id: conversationId });
    if (a.matched) {
      if (a.kind === 'confirm') {
        if (window.confirm(a.reply)) {
          a = await post('/api/action', { message: original, confirm: true, conversation_id: conversationId });
        } else {
          a = { reply: 'تم إلغاء الأمر.' };
        }
      }
      let opened = false;
      if (a.kind === 'website' && a.url) {
        usedPreOpen = true;
        opened = openUrl(a.url, preOpened);
        a.reply = opened ? 'فتحت الموقع في تبويب جديد.' : 'المتصفح منع فتح التبويب؛ افتح الرابط:';
      }
      wait.textContent = a.reply;
      if (a.kind === 'website' && a.url && !opened) addLink(wait, a.url);
      loadConversations();
      speak(a.reply);
      return;
    }

    // 3) One model call: streaming text, tool calls, or a confirmation request.
    wait.textContent = '';
    let answer = '';
    let pending = null;
    const result = await streamAgent(original, {
      delta: (chunk) => {
        answer += chunk;
        wait.textContent = answer;
        messages.scrollTop = messages.scrollHeight;
      },
      tool: (trace) => toolLine(trace),
      confirm: (request) => {
        pending = request;
      },
    });

    if (pending) {
      if (!window.confirm(pending.reply)) {
        wait.textContent = 'تم إلغاء التنفيذ.';
        return;
      }
      const done = await post('/api/agent', {
        message: original,
        approved: true,
        tool: pending.tool,
        argument: pending.argument,
        conversation_id: conversationId,
      });
      toolLine({ tool: pending.tool, argument: pending.argument, reply: done.reply });
      wait.textContent = done.reply;
      speak(done.reply);
      return;
    }

    if (!answer) {
      wait.textContent = '⚠ مفيش رد من الموديل.';
    } else {
      speak(answer);
    }
    if (result && result.tools && result.tools.length) loadConversations();
  } catch (e) {
    wait.textContent = '⚠ ' + e.message;
    mode('idle');
  } finally {
    if (preOpened && !preOpened.closed && !usedPreOpen) preOpened.close();
    busy = false;
    $('send').disabled = false;
    scheduleListen();
  }
}

$('form').addEventListener('submit', (e) => {
  e.preventDefault();
  const t = $('input').value;
  $('input').value = '';
  send(t, preOpenFor(t));
});
document.querySelectorAll('[data-command]').forEach((b) => {
  b.onclick = () => send(b.dataset.command, preOpenFor(b.dataset.command));
});
$('clear').onclick = () => newChat();

// Hands-free session after one user gesture. Speech recognition can stop or be
// unavailable, so it restarts only while the session is on.
let sessionOn = false;
let recognitionRunning = false;
let speakingNow = false;
let restartHandle = null;
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const rec = Recognition ? new Recognition() : null;

if (rec) {
  rec.lang = 'ar-EG';
  rec.continuous = false;
  rec.interimResults = true;
  rec.onstart = () => {
    recognitionRunning = true;
    mode('listening');
  };
  rec.onresult = (e) => {
    const result = e.results[e.results.length - 1];
    if (!result.isFinal) return;
    const t = result[0].transcript.trim();
    if (!t) return;
    rec.lang = /[a-zA-Z]/.test(t) && !/[\u0600-\u06ff]/.test(t) ? 'en-US' : 'ar-EG';
    send(t);
  };
  rec.onend = () => {
    recognitionRunning = false;
    if (!busy) mode('idle');
    scheduleListen();
  };
  rec.onerror = (e) => {
    if (['not-allowed', 'service-not-allowed', 'audio-capture', 'network'].includes(e.error)) {
      sessionOn = false;
      updateSession();
      bubble('assistant', 'تعذر الوصول للميكروفون: ' + e.error);
    }
  };
}

function updateSession() {
  const b = $('sessionToggle');
  b.textContent = sessionOn ? '■ إيقاف الاستماع' : '▶ بدء الاستماع المستمر';
  b.classList.toggle('active', sessionOn);
}

function scheduleListen() {
  clearTimeout(restartHandle);
  if (sessionOn && !busy && !speakingNow && !recognitionRunning) {
    restartHandle = setTimeout(() => {
      try {
        rec.start();
      } catch {}
    }, 500);
  }
}

$('sessionToggle').onclick = () => {
  if (!rec) {
    alert('التعرف الصوتي يحتاج Chrome أو Edge وميكروفون متاح.');
    return;
  }
  sessionOn = !sessionOn;
  updateSession();
  if (sessionOn) scheduleListen();
  else {
    clearTimeout(restartHandle);
    try {
      rec.stop();
    } catch {}
    mode('idle');
  }
};

init();

// Settings: the key is stored on the server, never kept in the browser.
const settingsDialog = $('settingsDialog');
$('openSettings').onclick = () => {
  settingsDialog.showModal();
  $('geminiKey').value = '';
  $('keyState').textContent = 'أدخل المفتاح أو اختبر المفتاح المحفوظ.';
};
$('closeSettings').onclick = () => settingsDialog.close();

async function refreshKeyStatus() {
  const r = await fetch('/api/status');
  const j = await r.json();
  $('keyState').textContent = j.ai_configured
    ? '✓ Gemini Key محفوظ (' + (j.key_source === 'env' ? 'من ملف .env' : 'من مخزن النظام') + ')'
    : 'لا يوجد Gemini API Key محفوظ';
  $('statusText').textContent = j.ai_configured
    ? 'Gemini configured · Voice ready'
    : 'افتح Settings لإضافة Gemini API Key';
}

$('saveKey').onclick = async () => {
  const k = $('geminiKey').value.trim();
  if (!k) {
    $('keyState').textContent = 'اكتب المفتاح أولًا';
    return;
  }
  try {
    await request('/api/settings/gemini', 'PUT', { api_key: k });
    $('geminiKey').value = '';
    await refreshKeyStatus();
  } catch (e) {
    $('keyState').textContent = e.message;
  }
};

$('testKey').onclick = async () => {
  $('keyState').textContent = 'جاري اختبار الاتصال...';
  try {
    const r = await fetch('/api/settings/gemini/test', { method: 'POST' });
    const j = await r.json();
    $('keyState').textContent = r.ok && j.ok ? '✓ اتصال Gemini ناجح' : '⚠ ' + (j.detail || 'فشل الاتصال');
  } catch {
    $('keyState').textContent = 'فشل الاتصال بالسيرفر';
  }
};

$('deleteKey').onclick = async () => {
  if (!confirm('حذف مفتاح Gemini المحفوظ؟')) return;
  try {
    await fetch('/api/settings/gemini', { method: 'DELETE' });
    $('geminiKey').value = '';
    await refreshKeyStatus();
  } catch (e) {
    $('keyState').textContent = e.message;
  }
};

// ------------------------------------------------------- server voice loop
// The browser's own SpeechRecognition stays the default. When the server reports
// configured speech engines (/api/voice/status), a mic button appears and records
// through /ws/voice instead: audio in, transcript, reply and audio out, all from
// the server, so the loop works in any browser and on the phone.
let voiceReady = false;
let voiceSocket = null;
let recorder = null;
let recordedChunks = [];
let voiceBubble = null;
let pendingAudioMime = 'audio/wav';
let voicePlayer = null;

async function checkServerVoice() {
  const btn = $('talk');
  if (!btn) return;
  try {
    const status = await (await fetch('/api/voice/status')).json();
    voiceReady = !!status.available;
    btn.title = voiceReady
      ? 'صوت السيرفر: ' + status.stt + ' → ' + status.tts
      : (status.message || 'صوت السيرفر مش متاح');
  } catch {
    voiceReady = false;
  }
  btn.hidden = !voiceReady;
}

function ensureVoiceSocket() {
  if (voiceSocket && voiceSocket.readyState === WebSocket.OPEN) {
    return Promise.resolve(voiceSocket);
  }
  return new Promise((resolve, reject) => {
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(scheme + '://' + location.host + '/ws/voice');
    ws.binaryType = 'arraybuffer';
    ws.onmessage = (event) => {
      if (typeof event.data !== 'string') {
        playVoiceAudio(event.data);
        return;
      }
      let evt;
      try { evt = JSON.parse(event.data); } catch { return; }
      if (evt.type === 'ready') { voiceSocket = ws; resolve(ws); return; }
      handleVoiceEvent(evt);
    };
    ws.onerror = () => reject(new Error('voice socket'));
  });
}

function handleVoiceEvent(evt) {
  if (evt.type === 'transcript') {
    bubble('user', evt.text);
    voiceBubble = null;
  } else if (evt.type === 'delta') {
    if (!voiceBubble) voiceBubble = bubble('assistant', '');
    voiceBubble.textContent += evt.text;
    messages.scrollTop = messages.scrollHeight;
  } else if (evt.type === 'tool') {
    toolLine(evt);
  } else if (evt.type === 'confirm') {
    bubble('assistant', evt.reply || 'الأداة دي محتاجة تأكيد منك.');
  } else if (evt.type === 'audio') {
    pendingAudioMime = evt.mime || 'audio/wav';
  } else if (evt.type === 'empty') {
    bubble('assistant', evt.message || 'مسعتش كلام واضح.');
    mode('idle');
  } else if (evt.type === 'tts_error' || evt.type === 'error') {
    bubble('assistant', evt.message || 'حصل خطأ في الصوت.');
    mode('idle');
  } else if (evt.type === 'done') {
    if (evt.conversation_id) conversationId = evt.conversation_id;
    loadConversations();
  }
}

function playVoiceAudio(buffer) {
  try {
    if (voicePlayer) voicePlayer.pause();
    voicePlayer = new Audio(URL.createObjectURL(new Blob([buffer], { type: pendingAudioMime })));
    mode('speaking');
    voicePlayer.onended = () => mode('idle');
    voicePlayer.play().catch(() => mode('idle'));
  } catch {
    mode('idle');
  }
}

async function startRecording() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const type = window.MediaRecorder && MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '';
  recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
  recordedChunks = [];
  recorder.ondataavailable = (e) => { if (e.data.size) recordedChunks.push(e.data); };
  recorder.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop());
    $('talk').classList.remove('recording');
    const ws = await ensureVoiceSocket();
    ws.send(JSON.stringify({
      type: 'start',
      mime: recorder.mimeType || 'audio/webm',
      conversation_id: conversationId,
    }));
    for (const chunk of recordedChunks) {
      ws.send(await chunk.arrayBuffer());
    }
    ws.send(JSON.stringify({ type: 'stop' }));
    mode('idle');
  };
  recorder.start();
  $('talk').classList.add('recording');
  mode('listening');
}

$('talk').onclick = async () => {
  if (recorder && recorder.state === 'recording') {
    recorder.stop();
    return;
  }
  try {
    await startRecording();
  } catch (err) {
    bubble('assistant', 'تعذر الوصول للميكروفون: ' + err.message);
    mode('idle');
  }
};

checkServerVoice();
