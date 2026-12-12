// ── dark mode ─────────────────────────────────────────────────────────────────
const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
let dark = prefersDark;
function applyTheme() {
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
  document.getElementById('themeBtn').textContent = dark ? 'Light' : 'Dark';
}
function toggleTheme() { dark = !dark; applyTheme(); }
applyTheme();

// ── format toggle ─────────────────────────────────────────────────────────────
const FORMATS = [
  { id: 'png',  label: 'PNG',  ext: '.png'  },
  { id: 'pdf',  label: 'PDF',  ext: '.pdf'  },
  { id: 'tiff', label: 'TIFF', ext: '.tiff' },
  { id: 'jpeg', label: 'JPEG', ext: '.jpg'  },
  { id: 'ppm',  label: 'PPM',  ext: '.ppm'  },
];
let activeFmt = 'png';

function buildFmtBtns() {
  const row = document.getElementById('fmtBtns');
  FORMATS.forEach(f => {
    const b = document.createElement('button');
    b.className = 'fmt-btn' + (f.id === activeFmt ? ' active' : '');
    b.textContent = f.label;
    b.onclick = () => setFormat(f.id);
    b.dataset.fmt = f.id;
    row.appendChild(b);
  });
}

function setFormat(id) {
  activeFmt = id;
  document.querySelectorAll('.fmt-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.fmt === id);
  });
  const ext = FORMATS.find(f => f.id === id).ext;
  const outEl = document.getElementById('outfile');
  outEl.value = outEl.value.replace(/\.[^.]+$/, '') + ext;
}

buildFmtBtns();

// ── paper presets ─────────────────────────────────────────────────────────────
const PAPER = {
  letter:   [8.5,  11.0],
  legal:    [8.5,  14.0],
  a4:       [8.27, 11.69],
  a5:       [5.83,  8.27],
  b5:       [6.93,  9.84],
  photo4x6: [4.0,   6.0],
  photo5x7: [5.0,   7.0],
  photo8x10:[8.0,  10.0],
};

function applyPaper() {
  const v = document.getElementById('paper').value;
  document.getElementById('customSize').style.display = v === 'custom' ? 'flex' : 'none';
  if (v !== 'custom') {
    document.getElementById('width').value  = PAPER[v][0];
    document.getElementById('height').value = PAPER[v][1];
  }
}
applyPaper();


// ── scan ──────────────────────────────────────────────────────────────────────
let polling = null;

function startScan() {
  const paper = document.getElementById('paper').value;
  const w = paper !== 'custom' ? PAPER[paper][0] : parseFloat(document.getElementById('width').value);
  const h = paper !== 'custom' ? PAPER[paper][1] : parseFloat(document.getElementById('height').value);

  const body = {
    dpi:    parseInt(document.getElementById('dpi').value),
    width:  w,
    height: h,
    fmt:    activeFmt,
    out:    document.getElementById('outfile').value.trim(),
  };

  clearLog();
  setStatus('', '');
  setBusy(true);

  fetch('/scan', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) })
    .then(r => r.json())
    .then(d => {
      if (d.error) { onError(d.error); return; }
      polling = setInterval(pollStatus, 800);
    })
    .catch(e => onError(e.toString()));
}

function pollStatus() {
  fetch('/status').then(r => r.json()).then(d => {
    updateLog(d.log);
    if (!d.running) {
      clearInterval(polling);
      polling = null;
      setBusy(false);
      if (d.error) {
        onError(d.error);
      } else if (d.result) {
        setStatus('✓  Scan complete — ', 'ok', { href: '/download', text: 'Download' });
        loadPreview();
      }
    }
  });
}

function loadPreview() {
  fetch('/preview').then(r => {
    if (!r.ok) return;
    return r.blob();
  }).then(blob => {
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const img = document.createElement('img');
    img.src = url;
    const div = document.getElementById('preview');
    div.innerHTML = '';
    div.appendChild(img);
  });
}

// ── helpers ───────────────────────────────────────────────────────────────────
let _logSeen = 0;

function clearLog() {
  document.getElementById('log').innerHTML = '';
  _logSeen = 0;
}

function updateLog(lines) {
  const box = document.getElementById('log');
  for (let i = _logSeen; i < lines.length; i++) {
    const s = lines[i];
    const div = document.createElement('div');
    div.className = s.startsWith('ERROR') ? 'err' : s.startsWith('Saved') ? 'ok' : '';
    div.textContent = s;
    box.appendChild(div);
  }
  _logSeen = lines.length;
  box.scrollTop = box.scrollHeight;
}

function setBusy(busy) {
  document.getElementById('scanBtn').disabled = busy;
  const bar = document.getElementById('bar');
  bar.className = 'progress-bar' + (busy ? ' indeterminate' : '');
  if (!busy) bar.style.width = '0';
}

function setStatus(msg, cls, link) {
  const el = document.getElementById('status');
  el.textContent = msg;
  el.className = cls;
  if (link) {
    const a = document.createElement('a');
    a.href = link.href;
    a.textContent = link.text;
    el.appendChild(a);
  }
}

function onError(msg) {
  setBusy(false);
  setStatus('Error: ' + msg, 'err');
}
