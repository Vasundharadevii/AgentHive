const ICON = { ok: '✔', failed: '✖', incomplete: '◐', running: '…', pending: '○' }
const STATUS_LABEL = {
  running: 'Working', awaiting_approval: 'Waiting for your approval', completed: 'Completed',
  partial: 'Partially completed', failed: 'Failed', cancelled: 'Cancelled', interrupted: 'Interrupted', queued: 'Starting',
}

export function ApprovalCard({ p, onDecide }) {
  return (
    <div className="approval">
      <div className="title">⚠ Approval needed <span className={`risk ${p.risk}`}>{p.risk}</span></div>
      <div className="line"><b>Action:</b> {p.tool}</div>
      <div className="line"><b>Why approval:</b> {p.consequence}</div>
      <pre className="args">{JSON.stringify(p.args, null, 2)}</pre>
      <div className="btns">
        <button className="danger" onClick={() => onDecide('deny')}>Deny</button>
        <button className="primary" onClick={() => onDecide('approve')}>Approve</button>
      </div>
    </div>
  )
}

export function TaskPanel({ task, onResume }) {
  if (!task) return <aside className="panel"><h3>Task</h3><p className="muted">No task yet.</p></aside>
  const results = task.step_results || []
  const plan = task.plan || []
  const actions = (task.actions || []).filter((a) => a.outcome !== 'pending')
  return (
    <aside className="panel">
      <h3>Task</h3>
      <div className={`badge ${task.status}`}>{STATUS_LABEL[task.status] || task.status}</div>
      {task.current_agent && task.status === 'running' && <div className="muted">Agent: {task.current_agent}</div>}
      {task.error && <div className="errText">{task.error}</div>}
      {task.status === 'interrupted' && <button className="primary" onClick={onResume}>Resume safely</button>}

      <h4>Plan</h4>
      <ol className="plan">
        {plan.map((s, i) => {
          const r = results.find((x) => x.idx === i)
          const state = r ? r.status : i === results.length && task.status !== 'completed' ? 'running' : 'pending'
          return (
            <li key={i} className={state}>
              <span className="ic">{ICON[state]}</span> <b>{s.agent}</b> — {s.goal}
              {r && <div className="muted">{r.summary.slice(0, 160)}</div>}
            </li>
          )
        })}
      </ol>

      {task.verification?.length > 0 && (<>
        <h4>Verification</h4>
        <ul className="plain">{task.verification.map((v, i) => (
          <li key={i}>{v.verified === true ? '✔' : v.verified === false ? '✖' : '?'} {v.tool} <span className="muted">{v.evidence}</span></li>
        ))}</ul>
      </>)}

      <h4>Tool activity</h4>
      <ul className="plain">
        {actions.length === 0 && <li className="muted">None yet</li>}
        {actions.map((a, i) => (
          <li key={i}><span className={`o ${a.outcome}`}>{a.outcome}</span> {a.tool}</li>
        ))}
      </ul>
    </aside>
  )
}
