import { useEffect, useRef, useState } from 'react'
import { authCall, duration, Head, Icon, SECTOR_AR, SOURCE_ORDER, SOURCE_STYLE, Toggle } from '../ui.jsx'

// The sign-in page. Shown by the gate in main.jsx whenever there is no session; on success it hands back to the app.
export default function Login({ onDone }) {
  const [user, setUser] = useState('')
  const [pass, setPass] = useState('')
  const [show, setShow] = useState(false)
  const [remember, setRemember] = useState(true)
  const [caps, setCaps] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState('')
  const userRef = useRef()
  const passRef = useRef()

  useEffect(() => { userRef.current?.focus() }, [])

  async function submit(e) {
    e.preventDefault()
    if (busy || !user.trim() || !pass) return
    setBusy(true)
    setError('')
    try {
      const r = await authCall('POST', '/login', { user: user.trim(), password: pass, remember })
      if (r.ok) {
        setDone(true)
        setTimeout(onDone, 650)   // long enough to see the card unlock
        return
      }
      if (r.status === 429) setError(`محاولات كثيرة، أعد المحاولة بعد ${duration(r.data.retryAfter || 60)}`)
      else if (r.status === 401) setError('اسم المستخدم أو كلمة المرور غير صحيحة')
      else setError('تعذّر الوصول إلى الخادم')
    } catch {
      setError('تعذّر الوصول إلى الخادم')
    }
    setBusy(false)
    passRef.current?.select()
  }

  const onKey = (e) => setCaps(e.getModifierState?.('CapsLock') || false)

  return (
    <div className="auth">
      <section className="auth__brand" aria-label="STEP">
        <Constellation />
        <div className="brand auth__logo">
          <img className="brand__logo" src="/brand/step-wordmark-light.svg" alt="STEP" />
          <div className="brand__sub">محرك بيانات الشركات</div>
        </div>
        <div className="auth__pitch rise">
          <p className="auth__claim">كل شركة، في كل دولة،<br /><em>في ملف واحد.</em></p>
          <ul className="auth__sources" aria-label="مصادر البيانات">
            {SOURCE_ORDER.map((k) => (
              <li key={k} title={SOURCE_STYLE[k].name}>
                <i style={{ background: SOURCE_STYLE[k].color }} />{SOURCE_STYLE[k].short}
              </li>
            ))}
          </ul>
          <div className="auth__stats">
            <span><b className="num">{SOURCE_ORDER.length}</b> مصدرًا للبيانات</span>
            <span><b className="num">{Object.keys(SECTOR_AR).length}</b> قطاعًا</span>
          </div>
        </div>
      </section>

      <main className="auth__panel">
        <form className={`card auth__card rise${done ? ' is-done' : ''}`} onSubmit={submit} noValidate>
          <div className="auth__badge"><Icon name={done ? 'check' : 'shield'} size={18} /></div>
          <Head label="مرحبًا بعودتك" title={<>سجّل الدخول إلى <em>STEP</em></>}
            text="لمتابعة عمليات الجمع وتنزيل بيانات الشركات." />

          <div className="auth__fields">
            <label className="field">اسم المستخدم
              <span className="search ltr">
                <Icon name="user" size={16} />
                <input ref={userRef} className="input" name="username" autoComplete="username"
                  autoCapitalize="none" spellCheck={false} value={user}
                  onChange={(e) => { setUser(e.target.value); setError('') }} />
              </span>
            </label>
            {/* the show button sits outside the label, so its name isn't read as part of the field's */}
            <div className="field">
              <label htmlFor="auth-pass">كلمة المرور</label>
              <span className="search ltr">
                <Icon name="lock" size={16} />
                <input ref={passRef} id="auth-pass" className="input auth__pass" name="password" autoComplete="current-password"
                  type={show ? 'text' : 'password'} value={pass} aria-describedby={caps ? 'auth-caps' : undefined}
                  onChange={(e) => { setPass(e.target.value); setError('') }} onKeyUp={onKey} onKeyDown={onKey} />
                <button type="button" className="auth__eye" onClick={() => setShow(!show)}
                  title={show ? "إخفاء كلمة المرور" : "إظهار كلمة المرور"} aria-label="إظهار كلمة المرور" aria-pressed={show}>
                  <Icon name={show ? 'eyeOff' : 'eye'} size={16} />
                </button>
              </span>
              {caps && <span id="auth-caps" className="auth__hint">مفتاح الأحرف الكبيرة مفعّل</span>}
            </div>
          </div>

          <label className="auth__remember">
            <Toggle on={remember} onChange={setRemember} label="تذكرني لمدة 30 يومًا" />
            تذكرني لمدة 30 يومًا
          </label>

          {error && (
            <div className="alert alert--error auth__error" role="alert">
              <div className="alert__main"><div className="alert__top">{error}</div></div>
            </div>
          )}

          <button type="submit" className="btn btn--accent btn--lg auth__submit"
            disabled={(busy && !done) || !user.trim() || !pass}>
            {done ? <><Icon name="check" size={18} />تم</>
              : busy ? 'جارٍ التحقق…'
                : <><Icon name="arrow" size={18} />تسجيل الدخول</>}
          </button>

          <p className="auth__foot"><Icon name="lock" size={13} />الاتصال مشفّر، والجلسة محفوظة في هذا المتصفح فقط.</p>
        </form>
      </main>
    </div>
  )
}

// ---------------------------------------------------------------- the constellation

// Points drift across the dark panel; every so often one is "collected": it lights up in the brand green, sends out
// a ring, and links to the lit points nearest it, so a constellation of leads builds up and slowly fades.
function Constellation() {
  const ref = useRef()
  useEffect(() => {
    const canvas = ref.current
    const ctx = canvas.getContext('2d')
    const css = getComputedStyle(document.documentElement)
    const lit = css.getPropertyValue('--accent-2').trim() || '#6fc49c'
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const LINK = 130
    let w = 0, h = 0, dpr = 1, pts = [], rings = [], raf, last = 0, nextPing = 0
    const mouse = { x: -1e4, y: -1e4 }

    function size() {
      const r = canvas.getBoundingClientRect()
      if (!r.width || !r.height || (r.width === w && r.height === h)) return
      dpr = Math.min(window.devicePixelRatio || 1, 2)
      const sx = w ? r.width / w : 1, sy = h ? r.height / h : 1
      w = r.width; h = r.height
      canvas.width = w * dpr; canvas.height = h * dpr
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      // on a resize the sky stretches with the panel instead of starting over
      if (pts.length) { for (const p of pts) { p.x *= sx; p.y *= sy } return }
      const count = Math.round(Math.min(140, Math.max(40, (w * h) / 7000)))
      pts = Array.from({ length: count }, () => ({
        x: Math.random() * w, y: Math.random() * h,
        vx: (Math.random() - 0.5) * 0.12, vy: (Math.random() - 0.5) * 0.12,
        r: 0.8 + Math.random() * 1.3, glow: 0,
      }))
      if (still) { for (let i = 0; i < count / 6; i++) pts[(Math.random() * count) | 0].glow = 0.6 + Math.random() * 0.4 }
    }

    function ping() {
      const p = pts[(Math.random() * pts.length) | 0]
      p.glow = 1
      rings.push({ x: p.x, y: p.y, t: 0 })
    }

    function frame(t) {
      const dt = Math.min(48, t - (last || t))
      last = t
      ctx.clearRect(0, 0, w, h)
      if (!still) {
        if (t > nextPing) { ping(); nextPing = t + 520 + Math.random() * 900 }
        for (const p of pts) {
          p.x += p.vx * dt * 0.25; p.y += p.vy * dt * 0.25
          if (p.x < -10) p.x = w + 10; if (p.x > w + 10) p.x = -10
          if (p.y < -10) p.y = h + 10; if (p.y > h + 10) p.y = -10
          // a gentle pull towards the pointer
          const mx = mouse.x - p.x, my = mouse.y - p.y, md = Math.hypot(mx, my)
          if (md < 160 && md > 1) { p.x += (mx / md) * 0.25; p.y += (my / md) * 0.25 }
          p.glow = Math.max(0, p.glow - dt / 9000)
        }
      }
      // links: faint white between neighbours, green between lit points
      for (let i = 0; i < pts.length; i++) {
        const a = pts[i]
        for (let j = i + 1; j < pts.length; j++) {
          const b = pts[j]
          const d = Math.hypot(a.x - b.x, a.y - b.y)
          if (d > LINK) continue
          const k = 1 - d / LINK
          const g = Math.min(a.glow, b.glow)
          ctx.strokeStyle = g > 0.05 ? hexA(lit, k * g * 0.9) : `rgba(255,255,255,${k * 0.07})`
          ctx.lineWidth = g > 0.05 ? 1.1 : 0.7
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke()
        }
      }
      for (const p of pts) {
        if (p.glow > 0.02) {
          ctx.fillStyle = hexA(lit, p.glow * 0.18)
          ctx.beginPath(); ctx.arc(p.x, p.y, p.r + 6 * p.glow, 0, 7); ctx.fill()
        }
        ctx.fillStyle = p.glow > 0.02 ? hexA(lit, 0.5 + p.glow * 0.5) : 'rgba(255,255,255,0.32)'
        ctx.beginPath(); ctx.arc(p.x, p.y, p.r + p.glow, 0, 7); ctx.fill()
      }
      rings = rings.filter((r) => (r.t += dt) < 1600)
      for (const r of rings) {
        const k = r.t / 1600
        ctx.strokeStyle = hexA(lit, (1 - k) * 0.55)
        ctx.lineWidth = 1.2
        ctx.beginPath(); ctx.arc(r.x, r.y, 4 + k * 38, 0, 7); ctx.stroke()
      }
      if (!still) raf = requestAnimationFrame(frame)
    }

    const move = (e) => { const r = canvas.getBoundingClientRect(); mouse.x = e.clientX - r.left; mouse.y = e.clientY - r.top }
    const leave = () => { mouse.x = mouse.y = -1e4 }
    const ro = new ResizeObserver(() => { size(); if (still) frame(0) })
    ro.observe(canvas)
    canvas.parentElement.addEventListener('pointermove', move)
    canvas.parentElement.addEventListener('pointerleave', leave)
    size()
    if (still) frame(0)
    else raf = requestAnimationFrame(frame)
    return () => {
      cancelAnimationFrame(raf)
      ro.disconnect()
      canvas.parentElement?.removeEventListener('pointermove', move)
      canvas.parentElement?.removeEventListener('pointerleave', leave)
    }
  }, [])
  return <canvas ref={ref} className="auth__sky" aria-hidden="true" />
}

function hexA(hex, a) {
  const v = hex.replace('#', '')
  const n = parseInt(v.length === 3 ? [...v].map((c) => c + c).join('') : v, 16)
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${Math.max(0, Math.min(1, a)).toFixed(3)})`
}
