import { isRouteErrorResponse, Link, useRouteError } from 'react-router'

/** Last-resort boundary: shows a safe message, never stack traces or payloads. */
export function RouteError() {
  const error = useRouteError()
  const message = isRouteErrorResponse(error)
    ? `${error.status} ${error.statusText}`
    : 'Part of the page failed to render.'
  return (
    <main
      id="main"
      className="mx-auto max-w-xl px-6 py-16 text-center"
      role="alert"
    >
      <h1 className="text-xl font-semibold text-ink">Something went wrong</h1>
      <p className="mt-2 text-sm text-muted">{message}</p>
      <p className="mt-1 text-sm text-muted">
        Persisted cases and runs are unaffected. Reload the page or return to
        the dashboard.
      </p>
      <Link
        to="/"
        className="mt-6 inline-block text-sm font-medium text-accent underline"
      >
        Return to the dashboard
      </Link>
    </main>
  )
}
