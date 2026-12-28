import { useEffect } from 'react'
import { useBlocker } from 'react-router'
import { Button, Dialog } from './ui'

/**
 * Warn before leaving with unsaved edits: in-app navigation shows a dialog,
 * and closing or reloading the tab uses the browser's own prompt.
 */
export function UnsavedChanges({
  when,
  message = 'Your edits have not been saved as a revision.',
}: {
  when: boolean
  message?: string
}) {
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      when && currentLocation.pathname !== nextLocation.pathname,
  )

  useEffect(() => {
    if (!when) return
    const handler = (event: BeforeUnloadEvent) => {
      event.preventDefault()
    }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [when])

  return (
    <Dialog
      open={blocker.state === 'blocked'}
      onClose={() => blocker.reset?.()}
      title="Leave without saving?"
      footer={
        <>
          <Button onClick={() => blocker.reset?.()}>Keep editing</Button>
          <Button variant="danger" onClick={() => blocker.proceed?.()}>
            Discard edits and leave
          </Button>
        </>
      }
    >
      <p>{message}</p>
    </Dialog>
  )
}
