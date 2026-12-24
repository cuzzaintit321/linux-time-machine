'use strict';

const el = id => document.getElementById(id);
let state = null;
let selected = null;
let files = [];
let chosen = new Set();
let busy = false;
let detailVersion = 0;

const size = n =>
  n < 1024
    ? n + ' B'
    : n < 1048576
      ? (n / 1024).toFixed(1) + ' KiB'
      : (n / 1048576).toFixed(1) + ' MiB';

const date = s => {
  if (!s) return 'Not yet';
  const parsed = Date.parse(s);
  return Number.isNaN(parsed) ? s : new Date(parsed).toLocaleString();
};

function text(tag, value, cls) {
  const node = document.createElement(tag);
  node.textContent = value;
  if (cls) node.className = cls;
  return node;
}

function notice(message, error = false) {
  const box = el('notice');
  const announce = el('sr-announce');
  box.hidden = !message;
  box.textContent = message || '';
  box.className = 'notice' + (error ? ' error' : '');
  box.setAttribute('role', error ? 'alert' : 'status');
  box.setAttribute('aria-live', error ? 'assertive' : 'polite');
  if (announce) {
    announce.setAttribute('aria-live', error ? 'assertive' : 'polite');
    announce.textContent = message || '';
  }
}

async function api(path, body) {
  const options =
    body === undefined
      ? {}
      : {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Time-Machine-Token': state?.token || '',
          },
          body: JSON.stringify(body),
        };
  const response = await fetch(path, options);
  let data;
  try {
    data = await response.json();
  } catch {
    throw Error('Local request failed (' + response.status + ')');
  }
  if (!response.ok) {
    throw Error(data.error || 'Local request failed');
  }
  return data;
}

function setBusy(value) {
  busy = value;
  document.querySelectorAll('button').forEach(button => {
    button.disabled = value;
  });
  el('restore').disabled = value || !chosen.size;
}

async function operation(message, action) {
  if (busy) return;
  setBusy(true);
  notice(message);
  try {
    await action();
  } catch (err) {
    try {
      await loadState();
      if (selected) await openSnapshot(selected);
    } catch {
      // Preserve the original failure notice if reload also fails.
    }
    notice(err.message, true);
  } finally {
    setBusy(false);
  }
}

async function loadState() {
  state = await api('/api/state');
  renderMode();
  el('snapshot-count').textContent = state.snapshots.length;
  el('file-count').textContent = state.snapshots[0]?.file_count ?? 0;
  const last = state.snapshots[0];
  el('verified').textContent = last
    ? last.verification_status === 'verified'
      ? 'Verified'
      : 'Failed'
    : '—';
  el('verified').className = last?.verification_status === 'verified' ? 'good' : 'bad';
  el('verified-date').textContent = date(last?.last_verified_at);
  el('recovery-count').textContent = state.recovery_count;
  el('load-demo').hidden = !state.demo_available;
  renderSnapshots();
  renderRecoveries();
}

function renderSnapshots() {
  el('snapshots').replaceChildren();
  if (!state.snapshots.length) {
    el('snapshots').append(text('p', 'No versions saved yet.', 'muted'));
    return;
  }
  for (const item of state.snapshots) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'snapshot' + (selected === item.id ? ' active' : '');
    button.disabled = busy;
    button.setAttribute('aria-pressed', String(selected === item.id));
    button.append(
      text('strong', pointName(item)),
      text('small', date(item.created_at) + '\n' + item.file_count + ' files · ' + size(item.total_bytes)),
      text(
        'span',
        item.verification_status,
        'pill ' + (item.verification_status === 'failed' ? 'failed' : '')
      )
    );
    button.onclick = () => {
      if (!busy) {
        openSnapshot(item.id).catch(err => notice(err.message, true));
      }
    };
    el('snapshots').append(button);
  }
}

function renderRecoveries() {
  el('recovery-list').replaceChildren();
  if (!state.recoveries.length) {
    el('recovery-list').append(text('p', 'No recoveries yet. Restore a file to test your way back.', 'muted'));
    return;
  }
  for (const item of state.recoveries) {
    const row = text('div', '', 'recovery-row');
    const info = document.createElement('div');
    info.append(
      text('code', item.folder),
      text('p', item.file_count + ' file(s) · verified after copy')
    );
    row.append(info, text('small', date(item.created_at)));
    el('recovery-list').append(row);
  }
}

async function openSnapshot(id) {
  const version = ++detailVersion;
  const data = await api('/api/snapshots/' + id + '/files');
  if (version !== detailVersion) return;
  selected = id;
  el('rollback').hidden = !state.rollback?.points[id];
  files = data.items;
  chosen = new Set();
  const item = state.snapshots.find(s => s.id === id);
  if (!item) return;
  el('empty').hidden = true;
  el('snapshot-detail').hidden = false;
  el('snapshot-date').textContent = date(item.created_at);
  el('snapshot-label').textContent = item.label;
  el('snapshot-meta').textContent =
    item.file_count + ' files · ' + size(item.total_bytes) + ' · ' + item.verification_status;
  el('file-search').value = '';
  el('select-all').checked = false;
  el('file-limit').textContent =
    'Showing ' + files.length + ' of ' + data.total + ' files (UI limit ' + data.limit + ').';
  renderFiles();
  renderSnapshots();
  el('compare-before').replaceChildren();
  for (const other of state.snapshots.filter(s => s.id !== id)) {
    const option = text('option', pointName(other) + ' · ' + date(other.created_at));
    option.value = other.id;
    el('compare-before').append(option);
  }
  const pre = state.rollback?.points[id]?.pre;
  if (pre) el('compare-before').value = pre;
  el('diff-summary').replaceChildren();
  el('diff-list').replaceChildren();
  el('compare').disabled = busy || state.snapshots.length < 2;
}

function visibleFiles() {
  const q = el('file-search').value.toLowerCase();
  return files.filter(f => f.path.toLowerCase().includes(q));
}

function renderFiles() {
  el('file-list').replaceChildren();
  const visible = visibleFiles();
  for (const item of visible) {
    const row = document.createElement('tr');
    const cell = document.createElement('td');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = chosen.has(item.path);
    input.setAttribute('aria-label', 'Select ' + item.path);
    input.onchange = () => {
      if (input.checked) chosen.add(item.path);
      else chosen.delete(item.path);
      updateSelection();
    };
    cell.append(input);
    row.append(cell, text('td', item.path), text('td', size(item.size)), text('td', item.sha256.slice(0, 12) + '…'));
    el('file-list').append(row);
  }
  if (!visible.length) {
    const row = document.createElement('tr');
    const cell = text('td', 'No matching files.');
    cell.colSpan = 4;
    row.append(cell);
    el('file-list').append(row);
  }
  updateSelection();
}

function updateSelection() {
  el('selected-count').textContent = chosen.size;
  el('restore').disabled = busy || !chosen.size;
  const visible = visibleFiles();
  el('select-all').checked = visible.length > 0 && visible.every(f => chosen.has(f.path));
}

function tab(which, moveFocus = false) {
  for (const name of ['files', 'compare']) {
    const active = which === name;
    const button = el('tab-' + name);
    button.setAttribute('aria-selected', String(active));
    button.setAttribute('tabindex', active ? '0' : '-1');
    el(name + '-panel').hidden = !active;
    if (active && moveFocus) button.focus();
  }
}

el('tab-files').onclick = () => tab('files');
el('tab-compare').onclick = () => tab('compare');

for (const name of ['files', 'compare']) {
  el('tab-' + name).addEventListener('keydown', event => {
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      event.preventDefault();
      tab(name === 'files' ? 'compare' : 'files', true);
    } else if (event.key === 'Home') {
      event.preventDefault();
      tab('files', true);
    } else if (event.key === 'End') {
      event.preventDefault();
      tab('compare', true);
    }
  });
}

el('file-search').oninput = renderFiles;
el('select-all').onchange = () => {
  for (const item of visibleFiles()) {
    if (el('select-all').checked) chosen.add(item.path);
    else chosen.delete(item.path);
  }
  renderFiles();
};
el('new-snapshot').onclick = () => {
  el('kind').value = 'single';
  el('pair').hidden = true;
  el('label').value = '';
  el('snapshot-dialog').showModal();
};
el('cancel').onclick = () => el('snapshot-dialog').close();
el('snapshot-form').onsubmit = event => {
  event.preventDefault();
  const label = el('label').value;
  el('snapshot-dialog').close();
  operation('Creating and verifying the snapshot. Keep this window open…', async () => {
    const result = await api('/api/snapshots', {
      label,
      kind: el('kind').value,
      pre: el('kind').value === 'post' ? el('pre').value : null,
    });
    await loadState();
    await openSnapshot(result.id);
    notice('Snapshot saved and verified: ' + result.file_count + ' files.');
  });
};
el('load-demo').onclick = () =>
  operation('Creating two fictional versions…', async () => {
    await api('/api/demo', {});
    await loadState();
    await openSnapshot(state.snapshots[0].id);
    notice('Demo history loaded. Compare the two versions, then try restoring a file.');
  });
el('verify').onclick = () =>
  operation('Reading the archive and checking all file hashes…', async () => {
    const result = await api('/api/snapshots/' + selected + '/verify', {});
    await loadState();
    await openSnapshot(selected);
    notice('Verification passed for ' + result.file_count + ' files.');
  });
el('restore').onclick = () => {
  const id = selected;
  const selectedFiles = [...chosen];
  operation('Verifying the archive, restoring selected files, and checking their hashes…', async () => {
    const result = await api('/api/snapshots/' + id + '/restore', { files: selectedFiles });
    await loadState();
    notice(
      'Recovered ' +
        result.file_count +
        ' file(s) into recovery/' +
        result.folder +
        '. Checksums match. Source files were not changed.'
    );
  });
};
el('compare').onclick = () =>
  operation('Comparing recorded file hashes…', async () => {
    const before = el('compare-before').value;
    if (!before) throw Error('Create another snapshot first.');
    const result = await api('/api/compare?' + new URLSearchParams({ before, after: selected }));
    el('diff-summary').replaceChildren();
    for (const [kind, count] of Object.entries(result.counts)) {
      el('diff-summary').append(text('span', count + ' ' + kind, 'pill ' + kind));
    }
    el('diff-list').replaceChildren();
    for (const item of result.changes) {
      const row = text('div', '', 'diff-row');
      row.append(text('span', item.kind, 'pill ' + item.kind), text('span', item.path));
      el('diff-list').append(row);
    }
    if (!result.changes.length) {
      el('diff-list').append(text('p', 'No content differences.', 'muted'));
    }
    notice(result.note + '; up to ' + result.limit + ' changed paths shown.');
  });

loadState()
  .then(() => (state.snapshots.length ? openSnapshot(state.snapshots[0].id) : null))
  .catch(err => notice(err.message, true));

function pointName(item) {
  const point = state.rollback?.points[item.id];
  return point ? '#' + point.number + ' · ' + point.kind + ' · ' + item.label : item.label;
}

function renderMode() {
  const mode = state.rollback;
  el('types').hidden = el('mode').hidden = !mode;
  if (!mode) return;
  el('mode').textContent = mode.backend + ' · Whole-folder rollback enabled for ' + mode.source;
  el('pre').replaceChildren();
  for (const id of mode.open) {
    const item = state.snapshots.find(s => s.id === id);
    if (!item) continue;
    const option = text('option', pointName(item));
    option.value = id;
    el('pre').append(option);
  }
  el('kind').options[2].disabled = !el('pre').options.length;
}

el('kind').onchange = () => {
  el('pair').hidden = el('kind').value !== 'post';
};
el('abort').onclick = () => el('review').close();
el('rollback').onclick = () => {
  const id = selected;
  operation('Comparing with the live folder…', async () => {
    const preview = await api('/api/snapshots/' + id + '/preview', {});
    const { add, replace, remove } = preview.changes;
    const name = pointName(state.snapshots.find(s => s.id === id));
    el('target').textContent = preview.source + ' → ' + name;
    el('counts').textContent =
      add +
      ' to add · ' +
      replace +
      ' to replace · ' +
      remove +
      ' to remove (files and directories, first 20 shown)';
    el('paths').textContent = preview.paths.join('\n');
    el('confirm').value = '';
    el('apply').onsubmit = event => {
      event.preventDefault();
      el('review').close();
      operation('Verifying and saving the current folder…', async () => {
        const result = await api('/api/snapshots/' + id + '/rollback', {
          revision: preview.revision,
          confirm: el('confirm').value,
        });
        await loadState();
        await openSnapshot(id);
        notice(
          'Rolled back to ' +
            name +
            '. To undo, roll back to safety snapshot #' +
            state.rollback.points[result.safety].number +
            '. Original folder kept at ' +
            result.original
        );
      });
    };
    notice('Review the changes before rolling back.');
    el('review').showModal();
  });
};
