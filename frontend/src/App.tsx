import { useEffect, useState } from 'react'

type Status = 'checking' | 'ok' | 'down'

export default function App() {
  const [status, setStatus] = useState<Status>('checking')

  useEffect(() => {
    fetch('/health')
      .then((r) => r.json())
      .then((d) => setStatus(d.ok ? 'ok' : 'down'))
      .catch(() => setStatus('down'))
  }, [])

  return (
    <main className="app">
      <h1>SochSaathi</h1>
      <p>A companion for your thinking, not an answer machine.</p>
      <p className={`status status-${status}`}>
        Backend: {status === 'checking' ? 'checking…' : status === 'ok' ? 'connected' : 'not reachable'}
      </p>
    </main>
  )
}
