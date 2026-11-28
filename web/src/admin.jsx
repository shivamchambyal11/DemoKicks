import { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'

const API_BASE = import.meta.env.VITE_API_BASE ?? ''
const POLL_MS = 3000

const s = {
  page: { fontFamily: 'system-ui, sans-serif', maxWidth: 720, margin: '40px auto', padding: '0 16px', color: '#111' },
  card: { border: '1px solid #ddd', borderRadius: 10, padding: 16, marginBottom: 12, background: '#fff' },
  row: { display: 'flex', gap: 8, marginTop: 12 },
  btn: { padding: '8px 16px', borderRadius: 8, border: 0, cursor: 'pointer', color: '#fff' },
  err: { color: '#b00020', margin: '8px 0' },
  input: { padding: 8, borderRadius: 8, border: '1px solid #bbb', marginRight: 8 },
}

function Admin() {
  const [key, setKey] = useState('') // kept in memory only: a refresh logs you out
  const [draft, setDraft] = useState('')
  const [items, setItems] = useState([])
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState(null)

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
      setItems(await res.json())
      setError('')
    } catch {
      setError('Cannot reach the server')
    }
  }, [key])

  useEffect(() => {
    if (!key) return undefined
    load()
    const timer = setInterval(load, POLL_MS)
    return () => clearInterval(timer)
  }, [key, load])

  const decide = async (sessionId, approve) => {
    setBusyId(sessionId)
    try {
      const res = await fetch(`${API_BASE}/api/approve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Admin-Key': key },
        body: JSON.stringify({ session_id: sessionId, approve }),
      })
      if (!res.ok && res.status !== 404) throw new Error(`HTTP ${res.status}`)
      await load()
    } catch {
      setError('Could not save the decision')
    } finally {
      setBusyId(null)
    }
  }

  if (!key) {
    return (
      <div style={s.page}>
        <h1>DemoKicks Admin</h1>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            setKey(draft.trim())
            setDraft('')
            setError('')
          }}
        >
          <input
            style={s.input}
            type="password"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Admin key"
            aria-label="Admin key"
          />
          <button style={{ ...s.btn, background: '#111' }} type="submit" disabled={!draft.trim()}>
            Sign in
          </button>
        </form>
        {error && <p style={s.err}>{error}</p>}
      </div>
    )
  }

  return (
    <div style={s.page}>
      <h1>Pending approvals ({items.length})</h1>
      {error && <p style={s.err}>{error}</p>}
      {items.length === 0 && <p>Nothing waiting. This page refreshes every few seconds.</p>}

      {items.map((item) => (
        <div style={s.card} key={item.session_id}>
          <strong>{item.action === 'cancel' ? 'Cancel order' : 'Refund order'} {item.order_id}</strong>
          <div>Customer: {item.customer || 'unknown'}</div>
          <ul>
            {item.items.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          <div style={s.row}>
            <button
              style={{ ...s.btn, background: '#1b7f3b' }}
              disabled={busyId === item.session_id}
              onClick={() => decide(item.session_id, true)}
            >
              Approve
            </button>
            <button
              style={{ ...s.btn, background: '#b00020' }}
              disabled={busyId === item.session_id}
              onClick={() => decide(item.session_id, false)}
            >
              Reject
            </button>
          </div>
        </div>
      ))}
    </div>
  )
}

createRoot(document.getElementById('admin-root')).render(<Admin />)