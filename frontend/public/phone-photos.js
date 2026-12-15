const upload = document.querySelector('#photo-upload');
const queue = document.querySelector('#upload-queue');

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function localDate() {
  const date = new Date();
  const adjusted = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return adjusted.toISOString().slice(0, 10);
}

function newUploadId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

function enqueue(file) {
  const card = element('article');
  const image = element('img');
  const previewUrl = URL.createObjectURL(file);
  image.src = previewUrl;
  image.alt = 'Photo preview';
  const caption = element('input');
  caption.maxLength = 500;
  const captionLabel = element('label', 'Caption (optional)');
  captionLabel.append(caption);
  const captured = element('input');
  captured.type = 'datetime-local';
  const timeLabel = element('label', 'Capture time (optional)');
  timeLabel.append(captured);
  const progress = element('progress');
  progress.max = 100;
  progress.value = 0;
  progress.setAttribute('aria-label', `Upload progress for ${file.name}`);
  const notice = element('p', 'Ready to upload');
  const send = element('button', 'Upload');
  const stop = element('button', 'Remove');
  let transfer;
  let intent;

  send.addEventListener('click', () => {
    if (!intent) {
      const link = document.querySelector('#observation').value;
      const metadata = {caption: caption.value};
      if (captured.value) metadata.captured_at = new Date(captured.value).toISOString();
      if (link === 'new') {
        const note = document.querySelector('#observation-note').value.trim();
        if (!note) {
          notice.textContent = 'Enter the new observation note.';
          return;
        }
        metadata.observation = {request_id: newUploadId(), observed_on: localDate(), note};
      } else if (link) metadata.observation_id = link;
      intent = { id: newUploadId(), metadata };
      caption.readOnly = captured.readOnly = true;
    }
    transfer = new XMLHttpRequest();
    transfer.open('PUT', `/r/${upload.dataset.record}/photos/${intent.id}`);
    transfer.responseType = 'json';
    transfer.timeout = 120000;
    transfer.setRequestHeader('Content-Type', 'application/octet-stream');
    transfer.setRequestHeader('X-OpaTEK-Photo-Metadata', encodeURIComponent(JSON.stringify(intent.metadata)));
    transfer.upload.addEventListener('progress', event => {
      if (event.lengthComputable) progress.value = 100 * event.loaded / event.total;
    });
    function finish(error) {
      transfer = undefined;
      notice.textContent = error || 'Saved. Refresh photos to see the original.';
      send.disabled = !error;
      send.textContent = 'Retry';
      stop.textContent = 'Remove';
      if (!error) progress.value = 100;
    }
    transfer.addEventListener('load', () => finish(transfer.status === 200 ? '' :
      typeof transfer.response?.detail === 'string' ? transfer.response.detail : 'Upload failed.'));
    transfer.addEventListener('error', () => finish('The connection was interrupted.'));
    transfer.addEventListener('timeout', () => finish('The upload timed out.'));
    transfer.addEventListener('abort', () => finish('Upload canceled. You can retry this file.'));
    send.disabled = true;
    stop.textContent = 'Cancel upload';
    progress.value = 0;
    notice.textContent = 'Uploading…';
    transfer.send(file);
  });

  stop.addEventListener('click', () => {
    if (transfer) transfer.abort();
    else {
      URL.revokeObjectURL(previewUrl);
      card.remove();
    }
  });
  card.append(element('h3', file.name), image, captionLabel, timeLabel, progress, notice, send, stop);
  queue.append(card);
}

for (const input of document.querySelectorAll('#camera, #library')) {
  input.addEventListener('change', () => {
    for (const file of input.files) enqueue(file);
    input.value = '';
  });
}

const compare = document.querySelector('#comparison');
const choices = Array.from(document.querySelectorAll('[data-compare]'));
for (const choice of choices) {
  choice.addEventListener('change', () => {
    const selected = choices.filter(item => item.checked);
    choices.forEach(item => { item.disabled = selected.length === 2 && !item.checked; });
    compare.replaceChildren();
    if (selected.length !== 2) return;
    const images = element('div');
    images.className = 'comparison-images';
    for (const item of selected) {
      const image = element('img');
      image.alt = 'Comparison photo';
      image.src = `/photos/${item.dataset.compare}`;
      images.append(image);
    }
    compare.append(element('h3', 'Photo comparison'), images);
  });
}
