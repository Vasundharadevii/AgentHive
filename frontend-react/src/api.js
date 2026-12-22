const BASE = '/api/assistant'
const H = { 'X-AgentHive': '1' }

async function j(res) {
  if (!res.ok) {
    let msg = res.statusText
    try { msg = (await res.json()).detail || msg } catch { /* ignore */ }
    throw new Error(msg)
  }
  return res.json()
}

export const api = {
  health: () => fetch(`${BASE}/health`).then(j),
  conversations: () => fetch(`${BASE}/conversations`).then(j),
  messages: (id) => fetch(`${BASE}/conversations/${id}`).then(j),
  task: (id) => fetch(`${BASE}/tasks/${id}`).then(j),
  chat: (message, conversation_id, attachments) =>
    fetch(`${BASE}/chat`, {
      method: 'POST', headers: { ...H, 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, conversation_id, attachments }),
    }).then(j),
  decide: (id, decision, note = '') =>
    fetch(`${BASE}/tasks/${id}/approval`, {
      method: 'POST', headers: { ...H, 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision, note }),
    }).then(j),
  cancel: (id) => fetch(`${BASE}/tasks/${id}/cancel`, { method: 'POST', headers: H }).then(j),
  resume: (id) => fetch(`${BASE}/tasks/${id}/resume`, { method: 'POST', headers: H }).then(j),
  upload: (file) => {
    const fd = new FormData(); fd.append('file', file)
    return fetch(`${BASE}/upload`, { method: 'POST', headers: H, body: fd }).then(j)
  },
  prefs: () => fetch(`${BASE}/preferences`).then(j),
  setPref: (k, value) =>
    fetch(`${BASE}/preferences/${encodeURIComponent(k)}`, {
      method: 'PUT', headers: { ...H, 'Content-Type': 'application/json' }, body: JSON.stringify({ value }),
    }).then(j),
  delPref: (k) => fetch(`${BASE}/preferences/${encodeURIComponent(k)}`, { method: 'DELETE', headers: H }).then(j),
  stream: (id, onEvent) => {
    const es = new EventSource(`${BASE}/tasks/${id}/stream`)
    ;['step', 'status', 'done'].forEach((t) => es.addEventListener(t, (e) => onEvent(t, JSON.parse(e.data))))
    es.onerror = () => es.close()
    return () => es.close()
  },
}
