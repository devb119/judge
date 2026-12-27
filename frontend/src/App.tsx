import { useEffect, useState } from 'react'
import { getHealth } from './api/client'

type Connection = 'checking' | 'connected' | 'unavailable'

const statusLabels: Record<Connection, string> = {
  checking: 'Checking connection',
  connected: 'Backend connected',
  unavailable: 'Backend unavailable',
}

function App() {
  const [connection, setConnection] = useState<Connection>('checking')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()

    void getHealth(controller.signal)
      .then(() => {
        if (!controller.signal.aborted) setConnection('connected')
      })
      .catch(() => {
        if (!controller.signal.aborted) setConnection('unavailable')
      })

    return () => controller.abort()
  }, [attempt])

  return (
    <div id="top" className="flex min-h-screen flex-col">
      <header className="border-b border-rule">
        <div className="page-width flex min-h-20 flex-wrap items-center justify-between gap-4 py-4">
          <a
            className="text-xl font-bold tracking-[0.2em]"
            href="#top"
            aria-label="JUDGE home"
          >
            JUDGE
          </a>
          <nav
            aria-label="Primary"
            className="flex items-center gap-5 text-sm font-semibold sm:gap-8"
          >
            <a className="hover:underline" href="#overview">
              Overview
            </a>
            <a className="hover:underline" href="#research">
              Research scope
            </a>
          </nav>
        </div>
      </header>

      <main className="page-width flex-1">
        <section id="overview" className="border-b border-rule py-14 sm:py-24">
          <p className="mb-5 text-xs font-bold tracking-[0.18em] text-accent uppercase">
            Queensland, Australia
          </p>
          <h1 className="max-w-4xl font-display text-5xl leading-[1.06] tracking-tight text-balance sm:text-7xl">
            Judicial decision support research
          </h1>
          <p className="mt-6 max-w-xl text-lg leading-relaxed text-muted">
            JUDGE explores how AI can help people examine evidence and legal
            reasoning. Judicial officers retain responsibility for decisions.
          </p>
        </section>

        <div className="grid gap-9 py-9 md:grid-cols-[1fr_19rem] md:gap-12 md:py-12">
          <section id="research" aria-labelledby="research-heading">
            <h2 id="research-heading" className="font-display text-3xl">
              Research scope
            </h2>
            <p className="mt-3 max-w-xl leading-relaxed text-muted">
              The project will study simulated adversarial proceedings,
              Queensland legal sources, and reports that trace findings to the
              evidence. The current prototype provides a web application and a
              versioned API.
            </p>
          </section>

          <section
            aria-labelledby="status-heading"
            className="rounded-lg border border-rule bg-panel p-5"
          >
            <h2 id="status-heading" className="text-sm font-semibold">
              System status
            </h2>
            <p
              role="status"
              data-state={connection}
              className="connection mt-3 flex items-center gap-2.5 font-medium"
            >
              {statusLabels[connection]}
            </p>
            <button
              type="button"
              disabled={connection === 'checking'}
              className="mt-4 rounded border border-rule px-3 py-1.5 text-sm font-semibold hover:bg-paper disabled:opacity-50"
              onClick={() => {
                setConnection('checking')
                setAttempt((previous) => previous + 1)
              }}
            >
              Check again
            </button>
          </section>
        </div>
      </main>

      <footer className="border-t border-rule">
        <p className="page-width py-5 text-sm text-muted">
          JUDGE research project
        </p>
      </footer>
    </div>
  )
}

export default App
