import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { setWide } from './screen'
import { server } from './server'

// The first screen of an area also loads its code.
configure({ asyncUtilTimeout: 5000 })

// jsdom has no screen. Tests see a phone, until one of them asks for a desktop.
beforeEach(() => setWide(false))

beforeAll(() => server.listen({ onUnhandledFrame: 'error' }))
afterEach(() => {
  cleanup()
  server.resetHandlers()
  sessionStorage.clear()
})
afterAll(() => server.close())
