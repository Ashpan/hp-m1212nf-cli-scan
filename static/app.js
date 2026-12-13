const $ = id => document.getElementById(id);
const form = $('form');
const EXT = { png: '.png', pdf: '.pdf', jpeg: '.jpg', tiff: '.tiff', ppm: '.ppm' };

// ── theme ─────────────────────────────────────────────────────────────────────
const root = document.documentElement;
const paintThemeBtn = () => { $('themeBtn').textContent = root.dataset.theme === 'dark' ? 'Light' : 'Dark'; };
$('themeBtn').onclick = () => {
  localStorage.theme = root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
  paintThemeBtn();
};
paintThemeBtn();

// ── form ──────────────────────────────────────────────────────────────────────
const syncArea = () => {
  const src = $('source').value, v = $('paper').value;
  // feeder scans ignore the scan area: the paper decides the size
  document.querySelector('.area').hidden = src === 'adf';
  document.querySelectorAll('.custom').forEach(el => { el.hidden = src === 'adf' || v !== 'custom'; });
  $('sourceHint').textContent = {
    auto: 'Paper in the feeder is scanned page by page, full width, as long as each sheet. Otherwise the glass is scanned at this size.',
    flatbed: 'Scans the glass. Remove any paper from the feeder first.',
    adf: 'Scans every page in the feeder, full width, as long as each sheet. PDF and TIFF keep all pages in one file; other formats download as a zip.',
  }[src];
};
$('source').onchange = syncArea;
$('paper').onchange = () => {
  const v = $('paper').value;
  syncArea();
  if (v !== 'custom') [$('width').value, $('height').value] = v.split('x');
};
form.fmt.forEach(r => { r.onchange = () => { $('ext').textContent = EXT[form.fmt.value]; }; });

form.onsubmit = async e => {
  e.preventDefault();
  setBusy(true);
  showResult(false);
  $('log').replaceChildren();
  setStatus('Starting scan…');
  try {
    const r = await fetch('/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dpi: +$('dpi').value,
        width: +$('width').value,
        height: +$('height').value,
        fmt: form.fmt.value,
        source: $('source').value,
        name: $('name').value.trim(),
      }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || r.statusText);
    poll();
  } catch (err) {
    setBusy(false);
    setStatus(err.message, 'err');
  }
};

// ── status polling (also resumes a scan in progress after reload) ─────────────
async function poll() {
  let d;
  try {
    d = await (await fetch('/status')).json();
  } catch {
    setStatus('Lost connection to server — retrying…', 'err');
    return setTimeout(poll, 2000);
  }
  renderLog(d.log);
  if (d.running) {
    setBusy(true);
    setStatus('Scanning…');
    return setTimeout(poll, 800);
  }
  setBusy(false);
  if (d.error) setStatus(d.error, 'err');
  else if (d.done) {
    setStatus(`Done · ${d.pages} page${d.pages === 1 ? '' : 's'} · ${d.name}`, 'ok');
    $('download').download = d.name;
    $('previewImg').src = '/preview?t=' + Date.now();
    showResult(true);
  } else setStatus('');
}

function renderLog(lines) {
  const box = $('log');
  $('logWrap').hidden = !lines.length;
  for (const s of lines.slice(box.childElementCount)) {
    const div = document.createElement('div');
    div.textContent = s;
    div.className = s.startsWith('ERROR') ? 'err' : s.startsWith('Saved') ? 'ok' : '';
    box.append(div);
  }
  box.scrollTop = box.scrollHeight;
}

function setBusy(busy) {
  $('scanBtn').disabled = busy;
  $('scanBtn').textContent = busy ? 'Scanning…' : 'Scan';
  document.querySelector('.progress').hidden = !busy;
}

function setStatus(msg, cls = '') {
  $('status').textContent = msg;
  $('status').className = cls;
}

function showResult(show) { $('result').hidden = !show; }

syncArea();
poll();
