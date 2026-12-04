import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import '@/lib/motionPref'
import './index.css'
import './palettes.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
