import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'
import { resetRunEventRegistry } from '../features/courtroom/runEvents'
import { setExecutionToken } from '../lib/token'

// jsdom lacks the modal dialog API; emulate the open attribute only.
if (typeof HTMLDialogElement !== 'undefined') {
  HTMLDialogElement.prototype.showModal ??= function showModal(
    this: HTMLDialogElement,
  ) {
    this.setAttribute('open', '')
  }
  HTMLDialogElement.prototype.close ??= function close(
    this: HTMLDialogElement,
  ) {
    this.removeAttribute('open')
  }
}

afterEach(() => {
  cleanup()
  resetRunEventRegistry()
  setExecutionToken(null)
  window.localStorage.clear()
  window.sessionStorage.clear()
})
