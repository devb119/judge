import { useMemo } from 'react'
import { createBrowserRouter, RouterProvider } from 'react-router'
import { ModeProvider } from './app/mode'
import { routes } from './app/router'

export default function App() {
  const router = useMemo(() => createBrowserRouter(routes), [])
  return (
    <ModeProvider>
      <RouterProvider router={router} />
    </ModeProvider>
  )
}
