/* Records microphone audio and transcribes it on the server with Gemini.
   Requires microphone permission and HTTPS (localhost is allowed by browsers). */
function setupMic(btn, target, getLang, msgs, continuous, endpoint, onTranscribed) {
  btn.textContent = '🎤 ' + (msgs.start || 'Speak');
  const status = document.getElementById('mic-status');
  let stream = null, recorder = null, chunks = [], recording = false;
  const show = (message) => { if (status) status.textContent = message || ''; };
  const stopTracks = () => { if (stream) stream.getTracks().forEach(t => t.stop()); stream = null; };

  btn.addEventListener('click', async () => {
    if (recording) {
      recorder.stop();
      btn.disabled = true;
      btn.textContent = '⌛ ' + (msgs.processing || 'Processing…');
      show(msgs.processing || 'Processing audio…');
      return;
    }
    if (!endpoint) { show('Voice service is not configured.'); return; }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      show(msgs.unsupported || 'Microphone recording is not supported in this browser.');
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
      const mime = candidates.find(t => MediaRecorder.isTypeSupported(t)) || '';
      recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      chunks = [];
      recorder.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
      recorder.onerror = () => { show(msgs.failed || 'Could not process audio.'); stopTracks(); recording = false; btn.classList.remove('rec'); btn.disabled = false; btn.textContent = '🎤 ' + (msgs.start || 'Speak'); };
      recorder.onstop = async () => {
        recording = false;
        btn.classList.remove('rec');
        stopTracks();
        try {
          const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' });
          if (!blob.size) throw new Error(msgs.empty);
          const form = new FormData();
          const ext = blob.type.includes('mp4') ? 'm4a' : blob.type.includes('ogg') ? 'ogg' : 'webm';
          form.append('audio', blob, 'voice.' + ext);
          form.append('language', getLang());
          const response = await fetch(endpoint, { method: 'POST', body: form, credentials: 'same-origin' });
          const data = await response.json();
          if (!response.ok || !data.transcript) throw new Error(data.error || msgs.failed);
          target.value = (target.value.trim() ? target.value.trim() + ' ' : '') + data.transcript.trim();
          target.dispatchEvent(new Event('input', { bubbles: true }));
          show(msgs.done || 'Speech recognized.');
          // Never submit recognized words automatically. The user must review/edit first.
          // Never auto-submit recognized words; user reviews and edits first.
          if (typeof onTranscribed === 'function') onTranscribed(data.transcript.trim());
        } catch (err) {
          show(err.message || msgs.failed);
        } finally {
          btn.disabled = false;
          btn.textContent = '🎤 ' + (msgs.start || 'Speak');
        }
      };
      recorder.start();
      recording = true;
      btn.classList.add('rec');
      btn.textContent = '⏹ ' + msgs.stop;
      show(msgs.recording);
    } catch (err) {
      stopTracks();
      btn.classList.remove('rec');
      show(err.name === 'NotAllowedError' ? (msgs.denied || 'Microphone permission was denied.') : (err.message || msgs.failed || 'Recording failed.'));
    }
  });
  return true;
}
