import katex from 'katex'
import 'katex/dist/katex.min.css'
import { useEffect, useRef, useState } from 'react'

type Box = [number, number, number, number] // ymin, xmin, ymax, xmax on a 0–1000 scale
type Line = { latex: string; bbox: Box | null; readable: boolean; message: string | null }
type Progress = { unit_id: number; label: string; status: string; active: boolean }
type Debug = { verdict: string; intent: string; action: string; level: number; unit_status: string; unit_id: number; reason?: string }
type SummaryUnit = { unit_id: number; label: string; misconception: string; outcome: string | null; resolved_at_level: number | null; line: string | null }
type Summary = { solved: boolean; units: SummaryUnit[]; self_corrected: string[]; patterns: string[]; unverified: string[]; flagged: number }
type Msg = { from: 'tutor' | 'student'; text: string }
type Screen = 'upload' | 'confirm' | 'tutor'
type Lang = 'en' | 'hi' | 'hinglish'
const LANGS: { code: Lang; label: string }[] = [
  { code: 'en', label: 'EN' },
  { code: 'hi', label: 'हिंदी' },
  { code: 'hinglish', label: 'Hinglish' },
]

// Turns the backend's {detail} errors (and network failures) into one kind sentence.
async function api<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(url, init)
  } catch {
    throw new Error("I can't reach the SochSaathi server. Check that it's running and try again.")
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : null
    throw new Error(detail ?? 'Something went wrong on my side. Please try again in a moment.')
  }
  return data as T
}

const postJson = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

// Renders text with $...$ maths segments through KaTeX.
function MathText({ text }: { text: string }) {
  const parts = text.split(/(\$\$[^$]+\$\$|\$[^$]+\$)/g)
  return (
    <>
      {parts.map((p, i) => {
        const m = p.match(/^\$\$?([^$]+)\$\$?$/)
        if (!m) return <span key={i}>{p}</span>
        const html = katex.renderToString(m[1], { throwOnError: false, displayMode: p.startsWith('$$') })
        return <span key={i} dangerouslySetInnerHTML={{ __html: html }} />
      })}
    </>
  )
}

function Photo({ src, box }: { src: string; box: Box | null }) {
  return (
    <div className="photo">
      <img src={src} alt="Your notebook page" />
      {box && (
        <div
          className="highlight"
          style={{
            top: `${box[0] / 10}%`,
            left: `${box[1] / 10}%`,
            height: `${(box[2] - box[0]) / 10}%`,
            width: `${(box[3] - box[1]) / 10}%`,
          }}
        />
      )}
    </div>
  )
}

const PATTERN_NAMES: Record<string, string> = {
  partial_distribution: 'opening brackets (multiply every term inside)',
  sign_error_transposition: 'signs when moving a term across',
  unbalanced_operation: 'doing the same thing to both sides',
  wrong_inverse_operation: 'undoing with the right operation',
  square_of_sum: 'squaring a bracket',
  divide_by_variable: 'dividing by x (you can lose a root)',
  dropped_plus_minus: 'the ± when taking a square root',
  arithmetic_slip: 'careful arithmetic',
  factorisation_error: 'factorising',
  quadratic_formula_error: 'the quadratic formula',
  combining_unlike_terms: 'only combining like terms',
  guessing: 'checking a guess before writing it',
}

function outcomeText(u: SummaryUnit): string {
  switch (u.outcome) {
    case 'resolved': return u.resolved_at_level ? `fixed (hint ${u.resolved_at_level})` : 'fixed'
    case 'self_corrected': return 'you fixed it yourself'
    case 'resolved_after_reveal': return 'we looked at it together, then you solved a new one'
    case 'flagged': return "let's practise this one again"
    case 'unverified': return "I couldn't check this line"
    default: return 'not finished'
  }
}

function SummaryCard({ s, onRestart }: { s: Summary; onRestart: () => void }) {
  return (
    <div className="summary">
      <h2>{s.solved ? '✅ Solved!' : 'Good effort — here is where we got to'}</h2>
      <ul>
        {s.units.map((u) => (
          <li key={u.unit_id}>
            <b>{u.label}</b>
            {u.line && <> — <MathText text={`$${u.line}$`} /></>}: {outcomeText(u)}
          </li>
        ))}
      </ul>
      {s.self_corrected.length > 0 && <p>🌟 You also fixed {s.self_corrected.join(', ')} on your own this time.</p>}
      {s.patterns.length > 0 && (
        <p>Pattern to watch: {s.patterns.map((p) => PATTERN_NAMES[p] ?? p.replaceAll('_', ' ')).join('; ')}</p>
      )}
      {s.unverified.length > 0 && <p>I couldn't check: {s.unverified.join(', ')}.</p>}
      <button onClick={onRestart}>Try another problem</button>
    </div>
  )
}

export default function App() {
  const [screen, setScreen] = useState<Screen>('upload')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // upload
  const [file, setFile] = useState<File | null>(null)
  const [typedQuestion, setTypedQuestion] = useState('')

  // confirm
  const [sessionId, setSessionId] = useState('')
  const [imageUrl, setImageUrl] = useState('')
  const [question, setQuestion] = useState<Line>({ latex: '', bbox: null, readable: true, message: null })
  const [lines, setLines] = useState<Line[]>([])
  const [needsForce, setNeedsForce] = useState(false)

  // tutor
  const [messages, setMessages] = useState<Msg[]>([])
  const [progress, setProgress] = useState<Progress[]>([])
  const [bbox, setBbox] = useState<Box | null>(null)
  const [debugRows, setDebugRows] = useState<Debug[]>([])
  const [showDebug, setShowDebug] = useState(false)
  const [status, setStatus] = useState('')
  const [summary, setSummary] = useState<Summary | null>(null)
  const [reply, setReply] = useState('')
  const [language, setLanguage] = useState<Lang>('en')
  const chatEnd = useRef<HTMLDivElement>(null)

  useEffect(() => {
    chatEnd.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, summary])

  async function run(task: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await task()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const upload = () => run(async () => {
    if (!file) throw new Error('Choose a photo of your working first.')
    const form = new FormData()
    form.append('image', file)
    if (typedQuestion.trim()) form.append('question', typedQuestion.trim())
    const d = await api<{ session_id: string; image_url: string; question: Line | null; steps: Line[] }>(
      '/api/sessions', { method: 'POST', body: form })
    setSessionId(d.session_id)
    if (language !== 'en') await api(`/api/sessions/${d.session_id}/language`, postJson({ language }))
    setImageUrl(d.image_url)
    setQuestion(d.question ?? { latex: '', bbox: null, readable: false, message: "I couldn't find the question on the photo — please type it." })
    setLines(d.steps)
    setNeedsForce(false)
    setScreen('confirm')
  })

  const confirm = () => run(async () => {
    const kept = lines.filter((l) => l.latex.trim())
    const d = await api<any>(`/api/sessions/${sessionId}/confirm`, postJson({
      question: question.latex,
      question_bbox: question.bbox,
      steps: kept.map((l) => ({ latex: l.latex, bbox: l.bbox })),
      force: needsForce,
    }))
    if (d.status === 'needs_rewrite') {
      // index 0 = question, i = i-th kept line
      const bad = new Map<number, string>(d.unreadable.map((u: Line & { index: number }) => [u.index, u.message]))
      setQuestion({ ...question, readable: !bad.has(0), message: bad.get(0) ?? null })
      setLines(kept.map((l, i) => ({ ...l, readable: !bad.has(i + 1), message: bad.get(i + 1) ?? null })))
      setNeedsForce(true)
      return
    }
    setMessages(d.message ? [{ from: 'tutor', text: d.message }] : [])
    setProgress(d.progress)
    setBbox(d.bbox)
    setStatus(d.status)
    setSummary(d.summary)
    setDebugRows([])
    setScreen('tutor')
  })

  const send = () => run(async () => {
    const text = reply.trim()
    if (!text) return
    setMessages((m) => [...m, { from: 'student', text }])
    setReply('')
    const d = await api<any>(`/api/sessions/${sessionId}/reply`, postJson({ text }))
    setMessages((m) => [...m, { from: 'tutor', text: d.message }])
    setProgress(d.progress)
    setBbox(d.bbox)
    setStatus(d.status)
    setSummary(d.summary)
    setDebugRows((r) => [...r, d.debug])
  })

  // Switchable at any time: the next tutor message uses the new language (maths stays the same).
  const changeLanguage = (lang: Lang) => {
    setLanguage(lang)
    if (sessionId && screen !== 'upload') {
      api(`/api/sessions/${sessionId}/language`, postJson({ language: lang })).catch((e) => setError((e as Error).message))
    }
  }

  const restart = () => {
    setScreen('upload'); setFile(null); setTypedQuestion(''); setMessages([]); setSummary(null); setError(null)
  }

  const editLine = (i: number, latex: string) =>
    setLines((ls) => ls.map((l, j) => (j === i ? { ...l, latex } : l)))

  const lastDebug = debugRows[debugRows.length - 1]

  return (
    <main className={`app ${screen}`}>
      <header>
        <h1>SochSaathi</h1>
        <div className="lang" role="group" aria-label="Tutor language">
          {LANGS.map((l) => (
            <button key={l.code} className={language === l.code ? 'on' : ''} aria-pressed={language === l.code}
              onClick={() => changeLanguage(l.code)}>{l.label}</button>
          ))}
        </div>
        {screen === 'tutor' && (
          <button className="link" onClick={() => setShowDebug((v) => !v)}>{showDebug ? 'hide debug' : 'debug'}</button>
        )}
      </header>

      {error && <p className="error" role="alert">{error}</p>}

      {screen === 'upload' && (
        <section className="card">
          <p>Take a photo of the question and your working — even a blank attempt is fine.</p>
          <label className="file">
            <input type="file" accept="image/*" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
            {file ? `📷 ${file.name}` : '📷 Choose or take a photo'}
          </label>
          <label>
            Question (optional, if it isn't on the photo)
            <input value={typedQuestion} onChange={(e) => setTypedQuestion(e.target.value)} placeholder="e.g. 2(x+3) = 14" />
          </label>
          <button onClick={upload} disabled={busy || !file}>{busy ? 'Reading your page…' : 'Start'}</button>
        </section>
      )}

      {screen === 'confirm' && (
        <section className="split">
          <Photo src={imageUrl} box={null} />
          <div className="card">
            <h2>Here's what I read from your notebook</h2>
            <p className="hint">Fix anything I misread, so I don't blame you for my mistake.</p>
            <label className={question.readable ? '' : 'unreadable'}>
              Question
              <input value={question.latex} onChange={(e) => setQuestion({ ...question, latex: e.target.value })} />
              {question.message && <small>{question.message}</small>}
            </label>
            {lines.map((l, i) => (
              <label key={i} className={l.readable ? '' : 'unreadable'}>
                Line {i + 1}
                <span className="row">
                  <input value={l.latex} onChange={(e) => editLine(i, e.target.value)} />
                  <button className="link" aria-label={`Remove line ${i + 1}`}
                    onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}>✕</button>
                </span>
                {l.message && <small>{l.message}</small>}
              </label>
            ))}
            <button className="link" onClick={() => setLines((ls) => [...ls, { latex: '', bbox: null, readable: true, message: null }])}>
              + add a line
            </button>
            <button onClick={confirm} disabled={busy || !question.latex.trim()}>
              {busy ? 'Checking…' : needsForce ? 'Continue anyway' : 'Looks right'}
            </button>
          </div>
        </section>
      )}

      {screen === 'tutor' && (
        <>
          <nav className="progress" aria-label="Progress">
            {progress.map((p) => (
              <span key={p.unit_id} className={p.active ? 'active' : ''}>
                {p.label} {['resolved', 'self_corrected', 'resolved_after_reveal'].includes(p.status) ? '✓' : p.active ? '●' : p.status === 'flagged' ? '!' : '○'}
              </span>
            ))}
          </nav>
          <section className="split">
            <Photo src={imageUrl} box={summary ? null : bbox} />
            <div className="chat">
              {messages.map((m, i) => (
                <p key={i} className={`bubble ${m.from}`}>
                  {m.from === 'tutor' ? <MathText text={m.text} /> : m.text}
                </p>
              ))}
              {busy && <p className="bubble tutor typing">…</p>}
              {status === 'paused' && <p className="hint">Paused — type anything when you're ready to carry on.</p>}
              {summary && status === 'done' && <SummaryCard s={summary} onRestart={restart} />}
              <div ref={chatEnd} />
              {status !== 'done' && (
                <form className="row composer" onSubmit={(e) => { e.preventDefault(); send() }}>
                  <input value={reply} onChange={(e) => setReply(e.target.value)} placeholder="Type your step or question…" aria-label="Your reply" />
                  <button disabled={busy || !reply.trim()}>Send</button>
                </form>
              )}
            </div>
          </section>
          {showDebug && (
            <section className="debug">
              <b>debug</b>{lastDebug && ` — verdict=${lastDebug.verdict} intent=${lastDebug.intent} action=${lastDebug.action} level=${lastDebug.level} unit=${lastDebug.unit_status}`}
              <table>
                <thead><tr><th>#</th><th>unit</th><th>verdict</th><th>intent</th><th>action</th><th>level</th><th>status</th><th>reason</th></tr></thead>
                <tbody>
                  {debugRows.map((d, i) => (
                    <tr key={i}><td>{i + 1}</td><td>{d.unit_id}</td><td>{d.verdict}</td><td>{d.intent}</td><td>{d.action}</td><td>{d.level}</td><td>{d.unit_status}</td><td>{d.reason ?? ''}</td></tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
        </>
      )}
    </main>
  )
}
