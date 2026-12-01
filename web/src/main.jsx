import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import App from './App.jsx'
import Login from './pages/Login.jsx'
import { authCall } from './ui.jsx'
import './styles.css'

// Shows the sign-in page until there is a session, then the app. Only a 401 means "signed out": without the Node
// front door (npm run dev) /auth answers 404 and the app opens as before.
function Gate() {
  const [state, setState] = useState('checking')
  const [open, setOpen] = useState(false)   // no password set: nothing to sign out of
  useEffect(() => {
    authCall('GET', '/me').then((r) => { setOpen(r.status !== 401 && (!r.ok || !!r.data.open)); setState(r.status === 401 ? 'out' : 'in') }).catch(() => setState('in'))
    const out = () => setState('out')
    window.addEventListener('step:signed-out', out)
    return () => window.removeEventListener('step:signed-out', out)
  }, [])
  if (state === 'checking') return <div className="auth-wait"><div className="empty">جارٍ التحميل…</div></div>
  if (state === 'out') return <Login onDone={() => setState('in')} />
  return <App canSignOut={!open} />
}

createRoot(document.getElementById('root')).render(
  <BrowserRouter>
    <Gate />
  </BrowserRouter>,
)
