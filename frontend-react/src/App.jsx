import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api.js'
import { ApprovalCard, TaskPanel } from './Task.jsx'

const ACTIVE = ['running', 'queued', 'awaiting_approval']

export default function App() {
  const [health, setHealth] = useState(null)
  const [convs, setConvs] = useState([])
  const [cid, setCid] = useState(null)
  const [messages, setMessages] = useState([])
  const [taskId, setTaskId] = useState(null)
  const [task, setTask] = useState(null)
  const [input, setInput] = useState('')
  const [files, setFiles] = useState([])
  const [error, setError] = useState('')
  const stop = useRef(null)
  const endRef = useRef(null)

  const refreshConvs = () => api.conversations().then(setConvs).catch(() => {})
  const refreshTask = useCallback((id) => api.task(id).then(setTask).catch((e) => setError(e.message)), [])

  useEffect(() => { api.health().then(setHealth).catch((e) => setError(e.message)); refreshConvs() }, [])
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, task])

  const watch = useCallback((id, conv) => {
    stop.current?.()
    refreshTask(id)
    stop.current = api.stream(id, (type) => {
      refreshTask(id)
      if (type === 'done') api.messages(conv).then(setMessages).then(refreshConvs)
    })
  }, [refreshTask])
  useEffect(() => () => stop.current?.(), [])

  const openConv = async (id) => {
    stop.current?.(); setCid(id); setTask(null); setTaskId(null); setError('')
    const ms = await api.messages(id); setMessages(ms)
    const last = [...ms].reverse().find((m) => m.task_id)
    if (last) { setTaskId(last.task_id); watch(last.task_id, id) }
  }
  const newChat = () => { stop.current?.(); setCid(null); setMessages([]); setTask(null); setTaskId(null); setError('') }

  const busy = task && ACTIVE.includes(task.status)

  const send = async (e) => {
    e.preventDefault()
    const text = input.trim()
    if (text.length < 3 || busy) return
    setError('')
    try {
      const paths = []
      for (const f of files) paths.push((await api.upload(f)).path)
      const r = await api.chat(text, cid, paths)
      setInput(''); setFiles([]); setCid(r.conversation_id); setTaskId(r.task_id)
      setMessages((m) => [...m, { role: 'user', content: text, task_id: r.task_id }])
      watch(r.task_id, r.conversation_id)
    } catch (err) { setError(err.message) }
  }

  const act = (fn) => fn().then(() => refreshTask(taskId)).catch((e) => setError(e.message))

  return (
    <div className="app">
      <aside className="sidebar">
        <h1>AgentHive</h1>
        <button className="primary" onClick={newChat}>+ New chat</button>
        <div className="convs">
          {convs.map((c) => (
            <button key={c.id} className={c.id === cid ? 'conv active' : 'conv'} onClick={() => openConv(c.id)}>
              {c.title}
            </button>
          ))}
        </div>
        <Status health={health} />
      </aside>

      <main className="chat">
        {health?.warning && <div className="banner warn">{health.warning}</div>}
        {health && !health.llm.ok && <div className="banner err">{health.llm.reason}</div>}
        <div className="messages">
          {messages.length === 0 && !task && (
            <div className="empty">
              <h2>What should I do?</h2>
              <p>Describe a task. I will plan it, use tools on your computer, and ask before anything risky.</p>
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`msg ${m.role}`}><pre>{m.content}</pre></div>
          ))}
          {task?.pending_approval && task.status === 'awaiting_approval' && (
            <ApprovalCard p={task.pending_approval} onDecide={(d) => act(() => api.decide(taskId, d))} />
          )}
          <div ref={endRef} />
        </div>
        {error && <div className="banner err" onClick={() => setError('')}>{error}</div>}
        <form className="composer" onSubmit={send}>
          {files.length > 0 && (
            <div className="chips">{files.map((f, i) => (
              <span key={i} className="chip">{f.name}<b onClick={() => setFiles(files.filter((_, j) => j !== i))}> ×</b></span>
            ))}</div>
          )}
          <div className="row">
            <label className="attach" title="Attach files">📎
              <input type="file" multiple hidden onChange={(e) => setFiles([...files, ...e.target.files])} />
            </label>
            <textarea value={input} placeholder="e.g. Attach your resume (📎), then: Find 3 data analyst jobs in Hyderabad, apply, and log them in Excel"
              onChange={(e) => setInput(e.target.value)} rows={2}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) send(e) }} />
            {busy
              ? <button type="button" className="danger" onClick={() => act(() => api.cancel(taskId))}>■ Stop</button>
              : <button className="primary" disabled={input.trim().length < 3}>Send</button>}
          </div>
        </form>
      </main>

      <TaskPanel task={task} onResume={() => act(() => api.resume(taskId))} />
    </div>
  )
}

function Status({ health }) {
  if (!health) return <div className="status">Connecting…</div>
  return (
    <div className="status">
      <div><span className={health.llm.ok ? 'dot ok' : 'dot bad'} /> {health.llm.model}</div>
      <div className="muted">Agents: {health.agents.join(', ') || 'none'}</div>
      {Object.keys(health.server_errors).length > 0 && (
        <div className="muted warnText">Tools offline: {Object.keys(health.server_errors).join(', ')}</div>
      )}
    </div>
  )
}
