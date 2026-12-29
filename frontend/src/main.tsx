import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from '@/app/App'
import './index.css'

const root = document.getElementById('root')
if (!root) throw new Error('Root element #root not found')

// Of this server (public/config.js), or of this build.
const publishableKey =
  window.fieldops?.clerkPublishableKey ?? import.meta.env.VITE_CLERK_PUBLISHABLE_KEY

createRoot(root).render(
  <StrictMode>
    <App publishableKey={publishableKey} />
  </StrictMode>,
)
