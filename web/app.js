// JARVIS AI web client. Created & Developed by Omar Waled.
const $ = (id) => document.getElementById(id);
const messages = $('messages');
const stage = $('stage');
let busy = false;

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

async function init() {
  try {
    const [s, h] = await Promise.all([fetch('/api/status'), fetch('/api/history')]);
    if (!s.ok) throw Error('status ' + s.status);
    const status = await s.json();
    $('state').textContent = '● Online';
    $('statusText').textContent = status.ai_configured
      ? 'Gemini configured · Voice ready'
      : 'أضف Gemini API Key للمحادثة';
    (await h.json()).forEach((m) => bubble(m.role, m.content));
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
    let a = await post('/api/action', { message: original });
    if (a.matched) {
      if (a.kind === 'confirm') {
        if (window.confirm(a.reply)) {
          a = await post('/api/action', { message: original, confirm: true });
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
      speak(a.reply);
      return;
    }

    // 3) Gemini routing for free-form requests.
    a = await post('/api/agent', { message: original });
    if (a.matched) {
      if (a.needs_confirmation) {
        if (window.confirm(a.reply)) {
          a = await post('/api/agent', {
            message: original,
            approved: true,
            tool: a.tool,
            argument: a.argument,
          });
        } else {
          a = { reply: 'تم إلغاء التنفيذ.' };
        }
      }
      if (a.url) {
        usedPreOpen = true;
        if (openUrl(a.url, preOpened)) a.reply += ' (اتفتح في تبويب جديد)';
        else addLink(wait, a.url);
      }
      wait.textContent = a.reply;
      speak(a.reply);
      return;
    }

    // 4) Plain conversation.
    const data = await post('/api/chat', { message: original });
    wait.textContent = data.reply;
    speak(data.reply);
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
$('clear').onclick = async () => {
  if (!confirm('تمسح المحادثات؟')) return;
  await fetch('/api/history', { method: 'DELETE' });
  messages.replaceChildren();
  bubble('assistant', 'بدأنا محادثة جديدة.');
};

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
