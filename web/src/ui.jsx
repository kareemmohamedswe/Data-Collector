import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'

// ---------------------------------------------------------------- api

async function call(method, path, body) {
  const r = await fetch(`/api${path}`, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await r.json().catch(() => ({}))
  // the session ran out: the gate in main.jsx swaps the app for the sign-in page
  if (r.status === 401) window.dispatchEvent(new Event('step:signed-out'))
  if (!r.ok) throw new Error(data.detail || `Request failed (${r.status})`)
  return data
}

// The sign-in endpoints live in the Node front door (server.js), beside /api.
export async function authCall(method, path, body) {
  const r = await fetch(`/auth${path}`, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await r.json().catch(() => ({}))
  return { status: r.status, ok: r.ok, data }
}
export const api = {
  get: (p) => call('GET', p),
  post: (p, b = {}) => call('POST', p, b),
  del: (p) => call('DELETE', p),
}

// Polls `path` every `ms` while `active`; returns [data, reload].
// The next call waits `ms` after the previous one answers, so a slow server gets fewer requests, never a pile of them.
export function usePoll(path, ms = 1500, active = true) {
  const [data, setData] = useState(null)
  const load = useCallback(() => path ? api.get(path).then(setData).catch(() => {}) : Promise.resolve(), [path])
  useEffect(() => {
    let stop = false, t
    const tick = () => load().finally(() => { if (!stop && active) t = setTimeout(tick, ms) })
    tick()
    return () => { stop = true; clearTimeout(t) }
  }, [load, ms, active])
  return [data, load]
}

const MetaCtx = createContext(null)
export function MetaProvider({ children }) {
  const [meta, setMeta] = useState(null)
  useEffect(() => {
    // every page needs the country list: if the server is still starting or the call fails, keep asking
    let timer, done = false
    const load = () => api.get('/meta').then((m) => { if (!done) setMeta(m) })
      .catch(() => { if (!done) timer = setTimeout(load, 3000) })
    load()
    return () => { done = true; clearTimeout(timer) }
  }, [])
  return <MetaCtx.Provider value={meta}>{children}</MetaCtx.Provider>
}
export const useMeta = () => useContext(MetaCtx)

// ---------------------------------------------------------------- toast

const ToastCtx = createContext(() => {})
export function ToastProvider({ children }) {
  const [t, setT] = useState(null)
  const timer = useRef()
  const show = useCallback((msg, kind = 'info') => {
    setT({ msg, kind })
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setT(null), 3200)
  }, [])
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {t && <div className={`toast toast--${t.kind}`}>{t.msg}</div>}
    </ToastCtx.Provider>
  )
}
export const useToast = () => useContext(ToastCtx)

// ---------------------------------------------------------------- format

export const n = (v) => (v == null ? '—' : Number(v).toLocaleString('en'))
export const pct = (a, b) => (b ? `${((100 * a) / b).toFixed(1)}%` : '—')
export function bytes(v) {
  if (v == null) return '—'
  const u = ['B', 'KB', 'MB', 'GB']
  let i = 0
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(i ? 1 : 0)} ${u[i]}`
}
export function duration(s) {
  if (s == null || s < 0) return '—'
  s = Math.round(s)
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60
  return h ? `${h} س ${m} د` : m ? `${m} د ${String(x).padStart(2, '0')} ث` : `${x} ث`
}
export const ago = (t) => (t ? `منذ ${duration(Date.now() / 1000 - t)}` : '—')
// 00:14:02
export const clock = (s) => [s / 3600, (s % 3600) / 60, s % 60].map((v) => String(Math.floor(Math.max(0, v))).padStart(2, '0')).join(':')
// Seconds a run has been working: paused time doesn't count.
export const elapsed = (run, now) =>
  (run.finishedAt || now) - (run.startedAt || now) - (run.pausedSecs || 0) - (run.pausedAt ? now - run.pausedAt : 0)
export const flag = (cc) =>
  /^[A-Z]{2}$/.test(cc || '') ? String.fromCodePoint(...[...cc].map((c) => 0x1f1a5 + c.charCodeAt(0))) : '🏳️'

// Counts up to `value` when it changes.
export function Count({ value, className }) {
  const [shown, setShown] = useState(value || 0)
  const from = useRef(value || 0)
  useEffect(() => {
    const start = from.current, end = value || 0, t0 = performance.now()
    let raf
    const step = (t) => {
      const k = Math.min(1, (t - t0) / 700)
      const v = Math.round(start + (end - start) * (1 - Math.pow(1 - k, 3)))
      setShown(v)
      if (k < 1) raf = requestAnimationFrame(step)
      else from.current = end
    }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [value])
  return <span className={className}>{shown.toLocaleString('en')}</span>
}

// ---------------------------------------------------------------- bits

const STATE_LABEL = {
  running: 'قيد التشغيل', paused: 'متوقف مؤقتًا', done: 'مكتمل', failed: 'فشل', cancelled: 'متوقف', interrupted: 'انقطع',
  queued: 'في الانتظار', partial: 'جزئي', pending: 'في الانتظار',
}
export function StatePill({ state }) {
  return (
    <span className={`pill pill--${state}`}>
      {state === 'running' && <span className="live-dot" />}
      {STATE_LABEL[state] || state}
    </span>
  )
}

export function Bar({ value, max = 100, running, lg }) {
  const w = max ? Math.max(0, Math.min(100, (100 * value) / max)) : 0
  return (
    <div className={`bar${lg ? ' bar--lg' : ''}${running ? ' bar--running' : ''}`}>
      <i style={{ width: `${w}%` }} />
    </div>
  )
}

const PATHS = {
  grid: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  plus: 'M12 5v14M5 12h14',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01',
  db: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  x: 'M6 6l12 12M18 6L6 18',
  chevron: 'M9 6l6 6-6 6',
  download: 'M12 4v11M7 10l5 5 5-5M5 20h14',
  stop: 'M7 7h10v10H7z',
  pause: 'M9 6v12M15 6v12',
  clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2',
  bell: 'M6 16V11a6 6 0 1 1 12 0v5l2 2H4l2-2zM10 20a2 2 0 0 0 4 0',
  play: 'M8 5l11 7-11 7z',
  trash: 'M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13',
  globe: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c2.5 2.7 3.5 5.7 3.5 9s-1 6.3-3.5 9c-2.5-2.7-3.5-5.7-3.5-9s1-6.3 3.5-9z',
  layers: 'M12 3l9 5-9 5-9-5 9-5zM3 13l9 5 9-5',
  bolt: 'M13 3L5 14h6l-1 7 8-11h-6z',
  split: 'M4 6h16M4 12h16M4 18h16',
  pin: 'M12 21s-7-6.2-7-11a7 7 0 1 1 14 0c0 4.8-7 11-7 11zM12 8a2 2 0 1 0 0 4 2 2 0 0 0 0-4z',
  phone: 'M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z',
  mail: 'M4 6h16v12H4zM4 7l8 6 8-6',
  link: 'M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1',
  tag: 'M3 12V4h8l10 10-8 8L3 12zM7.5 7.5h.01',
  refresh: 'M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7',
  file: 'M6 3h8l4 4v14H6zM14 3v4h4',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20.5a7.5 7.5 0 0 1 15 0',
  lock: 'M6 11h12v10H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3M12 15v2',
  eye: 'M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  eyeOff: 'M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM4 4l16 16',
  arrow: 'M19 12H5M11 6l-6 6 6 6',
  logout: 'M14 4h5v16h-5M9 8l-4 4 4 4M5 12h11',
  shield: 'M12 3l8 3v6c0 4.5-3.4 8.2-8 9-4.6-.8-8-4.5-8-9V6l8-3zM8.5 12l2.5 2.5 4.5-5',
}
export function Icon({ name, size = 18, stroke = 1.7 }) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth={stroke} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  )
}

export function Check({ on, part }) {
  return <span className={`check${on ? ' on' : part ? ' part' : ''}`}>{on && <Icon name="check" size={12} stroke={3} />}</span>
}

export function Toggle({ on, onChange, label }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} className={`toggle${on ? ' on' : ''}`} onClick={() => onChange(!on)} />
}

export function Seg({ value, options, onChange }) {
  return (
    <div className="seg">
      {options.map(([v, l]) => (
        <button key={v} type="button" className={value === v ? 'on' : ''} onClick={() => onChange(v)}>{l}</button>
      ))}
    </div>
  )
}

export function Search({ value, onChange, placeholder }) {
  return (
    <label className="search">
      <Icon name="search" size={16} />
      <input className="input" value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
    </label>
  )
}

export function Head({ label, title, text, children }) {
  return (
    <div className="head rise">
      <div>
        {label && <div className="head__label">{label}</div>}
        <h1 className="head__title">{title}</h1>
        {text && <p className="head__text">{text}</p>}
      </div>
      {children && <div className="head__actions">{children}</div>}
    </div>
  )
}

export const SOURCE_STYLE = {
  overture: { name: 'Overture Maps', short: 'OV', color: '#2a1f2e' },
  osm: { name: 'OpenStreetMap', short: 'OSM', color: '#f26a1f' },
  fsq: { name: 'Foursquare', short: 'FSQ', color: '#7b4fd1' },
  atp: { name: 'AllThePlaces', short: 'ATP', color: '#9f1239' },
  google: { name: 'Google Places', short: 'G', color: '#1a73e8' },
  gmaps: { name: 'Google Maps', short: 'GM', color: '#188038' },
  here: { name: 'HERE', short: 'HE', color: '#0f2d5c' },
  tomtom: { name: 'TomTom', short: 'TT', color: '#d6001c' },
  wikidata: { name: 'Wikidata', short: 'WD', color: '#3d5a80' },
  gleif: { name: 'GLEIF', short: 'LEI', color: '#9a6400' },
  companies_house: { name: 'Companies House', short: 'CH', color: '#5b6b2f' },
  web: { name: 'المواقع الإلكترونية', short: 'WEB', color: '#0f766e' },
  facebook: { name: 'صفحات فيسبوك', short: 'FB', color: '#1877f2' },
}
export const SOURCE_ORDER = Object.keys(SOURCE_STYLE)

// ---------------------------------------------------------------- Arabic labels for the data's English values

export const SECTOR_AR = {
  'Real Estate & Construction': 'العقارات والإنشاءات', 'Food & Beverage': 'الأغذية والمشروبات', Healthcare: 'الرعاية الصحية',
  Retail: 'تجارة التجزئة', 'Business & Professional Services': 'خدمات الأعمال والخدمات المهنية', Education: 'التعليم',
  Automotive: 'السيارات', 'Beauty & Wellness': 'التجميل والعناية', 'Government & Public Sector': 'الجهات الحكومية والقطاع العام',
  'Hospitality & Tourism': 'الضيافة والسياحة', 'Leisure, Sports & Events': 'الترفيه والرياضة والفعاليات',
  'Non-profit & Religious': 'الجهات غير الربحية والدينية', 'Industrial & Manufacturing': 'الصناعة والتصنيع',
  'Banking & Finance': 'البنوك والتمويل', 'Transport & Logistics': 'النقل والخدمات اللوجستية', Agriculture: 'الزراعة',
  'Energy, Water & Environment': 'الطاقة والمياه والبيئة', 'HVAC & Electromechanical': 'التكييف والكهروميكانيك',
  'Wholesale & Trade': 'تجارة الجملة', 'Technology & Telecom': 'التقنية والاتصالات', Unclassified: 'غير مصنّف',
}
export const sectorAr = (s) => SECTOR_AR[s] || s
export const REGION_AR = {
  'Arab World': 'الدول العربية', Europe: 'أوروبا', Asia: 'آسيا', Africa: 'أفريقيا', Americas: 'الأمريكتان', Oceania: 'أوقيانوسيا', Other: 'أخرى',
}
export const PRESET_AR = {
  'Arab World (22)': 'الدول العربية', GCC: 'دول الخليج', 'Last run (27)': 'دول الملف السابق', 'Western Europe': 'أوروبا الغربية',
}

// Arabic country name from its code (or its English name, as the finished file stores it).
export function useCountryAr() {
  const meta = useMeta()
  const map = {}
  for (const c of meta?.countries || []) { map[c.code] = c.ar || c.name; map[c.name] = c.ar || c.name }
  return (k) => map[k] || k
}
