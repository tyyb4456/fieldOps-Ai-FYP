import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from '@/app/App'
import './index.css'

const root = document.getElementById('root')
if (!root) throw new Error('Root element #root not found')

createRoot(root).render(
  <StrictMode>
    <App publishableKey={import.meta.env.VITE_CLERK_PUBLISHABLE_KEY} />
  </StrictMode>,
)
