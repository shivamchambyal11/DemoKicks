import { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './admin.css'

const API_BASE = import.meta.env.VITE_API_BASE ?? ''
const POLL_MS = 3000

const ACTION = {
  cancel: { label: 'Cancel order', cls: 'badge--cancel' },
  refund: { label: 'Refund request', cls: 'badge--refund' },
}

function waitingText(ms) {
  const sec = Math.max(0, Math.floor(ms / 1000))
  if (sec < 10) return 'just now'
  if (sec < 60) return `${sec}s ago`
  const min = Math.floor(sec / 60)
  return min < 60 ? `${min} min ago` : `${Math.floor(min / 60)} h ago`
}

const clock = (date) =>
  date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })

function Admin() {
  const [key, setKey] = useState('') // memory only: a refresh signs you out
  const [draft, setDraft] = useState('')
  const [items, setItems] = useState([])
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState(null)
  const [history, setHistory] = useState([])
  const [updatedAt, setUpdatedAt] = useState(null)
  const [toast, setToast] = useState('')
  const firstSeen = useRef({}) // session_id -> when this page first saw the request

  const load = useCallback(async () => {
    if (!key) return
    try {
      const res = await fetch(`${API_BASE}/api/pending`, { headers: { 'X-Admin-Key': key } })
      if (res.status === 401) {
        setError('Wrong admin key')
        setKey('')
        return
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data = await res.json()
      const now = Date.now()
      const seen = {}
      data.forEach((item) => {
        seen[item.session_id] = firstSeen.current[item.session_id] ?? now
      })
      firstSeen.current = seen
      setItems(data)
      setUpdatedAt(new Date())
      setError('')
    } catch {
      setError('Cannot reach the server. Retrying...')
    }
  }, [key])

  useEffect(() => {
    if (!key) return undefined
    load()
    const timer = setInterval(load, POLL_MS)
    return () => clearInterval(timer)
  }, [key, load])

  useEffect(() => {
    if (!toast) return undefined
    const timer = setTimeout(() => setToast(''), 3000)
    return () => clearTimeout(timer)
  }, [toast])

  const decide = async (item, approve) => {
    setBusyId(item.session_id)
    try {
      const res = await fetch(`${API_BASE}/api/approve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Admin-Key': key },
        body: JSON.stringify({ session_id: item.session_id, approve }),
      })
      if (!res.ok && res.status !== 404) throw new Error(`HTTP ${res.status}`)
      setHistory((prev) =>
        [{ id: item.session_id, orderId: item.order_id, action: item.action, approved: approve, at: new Date() }, ...prev].slice(0, 8),
      )
      setToast(`${approve ? 'Approved' : 'Rejected'}: ${item.action} for ${item.order_id}`)
      await load()
    } catch {
      setError('Could not save the decision. Please try again.')
    } finally {
      setBusyId(null)
    }
  }

  const signOut = () => {
    setKey('')
    setItems([])
    setHistory([])
    setUpdatedAt(null)
    setError('')
  }

  // ---------------------------------------------------------------- login
  if (!key) {
    return (
      <main className="login">
        <form
          className="login-card"
          onSubmit={(event) => {
            event.preventDefault()
            setKey(draft.trim())
            setDraft('')
            setError('')
          }}
        >
          <div className="logo">DK</div>
          <h1>DemoKicks Admin</h1>
          <p className="muted">Sign in to review customer requests.</p>
          <input
            type="password"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Admin key"
            aria-label="Admin key"
            autoComplete="off"
            autoFocus
          />
          {error && <p className="error">{error}</p>}
          <button className="btn btn--primary" type="submit" disabled={!draft.trim()}>
            Sign in
          </button>
        </form>
      </main>
    )
  }

  // ---------------------------------------------------------------- dashboard
  const now = Date.now()
  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <div className="logo logo--sm">DK</div>
          <div>
            <strong>DemoKicks Admin</strong>
            <span className="muted">Approvals</span>
          </div>
        </div>
        <div className="topbar-right">
          <span className="live" title="Refreshes every few seconds">
            <i className={error ? 'dot dot--bad' : 'dot'} />
            {error ? 'Offline' : updatedAt ? `Updated ${clock(updatedAt)}` : 'Connecting...'}
          </span>
          <button className="btn btn--ghost" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>

      <main className="content">
        <section className="stats">
          <div className="stat">
            <span className="stat-num">{items.length}</span>
            <span className="muted">Waiting for you</span>
          </div>
          <div className="stat">
            <span className="stat-num">{history.filter((h) => h.approved).length}</span>
            <span className="muted">Approved this session</span>
          </div>
          <div className="stat">
            <span className="stat-num">{history.filter((h) => !h.approved).length}</span>
            <span className="muted">Rejected this session</span>
          </div>
        </section>

        {error && <p className="banner">{error}</p>}

        <h2>Pending approvals</h2>
        {items.length === 0 ? (
          <div className="empty">
            <div className="empty-icon">✓</div>
            <strong>All caught up</strong>
            <span className="muted">New cancel and refund requests show up here automatically.</span>
          </div>
        ) : (
          <div className="list">
            {items.map((item) => {
              const meta = ACTION[item.action] ?? { label: item.action, cls: '' }
              const busy = busyId === item.session_id
              return (
                <article className="card" key={item.session_id}>
                  <div className="card-head">
                    <span className={`badge ${meta.cls}`}>{meta.label}</span>
                    <span className="muted small">
                      {waitingText(now - (firstSeen.current[item.session_id] ?? now))} · chat {item.session_id.slice(0, 6)}
                    </span>
                  </div>
                  <div className="order-id">{item.order_id}</div>
                  <div className="muted">{item.customer || 'Unknown customer'}</div>
                  <ul className="chips">
                    {item.items.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                  <div className="actions">
                    <button className="btn btn--approve" disabled={busy} onClick={() => decide(item, true)}>
                      {busy ? 'Saving...' : 'Approve'}
                    </button>
                    <button className="btn btn--reject" disabled={busy} onClick={() => decide(item, false)}>
                      Reject
                    </button>
                  </div>
                </article>
              )
            })}
          </div>
        )}

        {history.length > 0 && (
          <>
            <h2>Recent decisions</h2>
            <ul className="history">
              {history.map((h) => (
                <li key={`${h.id}-${h.at.getTime()}`}>
                  <span className={h.approved ? 'pill pill--ok' : 'pill pill--no'}>{h.approved ? 'Approved' : 'Rejected'}</span>
                  <span>
                    {ACTION[h.action]?.label ?? h.action} · <strong>{h.orderId}</strong>
                  </span>
                  <span className="muted small">{clock(h.at)}</span>
                </li>
              ))}
            </ul>
          </>
        )}
      </main>

      <div className={toast ? 'toast toast--show' : 'toast'} role="status" aria-live="polite">
        {toast}
      </div>
    </div>
  )
}

createRoot(document.getElementById('admin-root')).render(<Admin />)