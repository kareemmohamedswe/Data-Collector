// The sidebar's tools: search across every finished run (Ctrl/⌘ K) and the unread alerts of all runs.
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { Icon, ago, api, sectorAr, usePoll, useCountryAr } from './ui.jsx'

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)
const runLink = (r, q) => `/runs/${r}?tab=data&q=${encodeURIComponent(q)}`

export function SearchPalette() {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [res, setRes] = useState(null)
  const [i, setI] = useState(0)
  const input = useRef()
  const go = useNavigate()
  const ca = useCountryAr()

  useEffect(() => {
    const k = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setOpen(true) }
    }
    addEventListener('keydown', k)
    return () => removeEventListener('keydown', k)
  }, [])
  useEffect(() => { if (open) setTimeout(() => input.current?.focus(), 0) }, [open])
  useEffect(() => {
    if (q.trim().length < 2) { setRes(null); return }
    let stop = false
    const t = setTimeout(() => api.get(`/search?q=${encodeURIComponent(q.trim())}`).then((d) => { if (!stop) { setRes(d); setI(0) } }).catch(() => {}), 250)
    return () => { stop = true; clearTimeout(t) }
  }, [q])

  const close = () => { setOpen(false); setQ(''); setRes(null) }
  const pick = (r) => { close(); go(runLink(r.run, r.name || r.nameAr)) }
  const key = (e) => {
    if (e.key === 'Escape') close()
    if (e.key === 'ArrowDown') { e.preventDefault(); setI((x) => Math.min(x + 1, (res?.length || 1) - 1)) }
    if (e.key === 'ArrowUp') { e.preventDefault(); setI((x) => Math.max(x - 1, 0)) }
    if (e.key === 'Enter' && res?.[i]) pick(res[i])
  }

  return (
    <>
      <button type="button" className="side-search" onClick={() => setOpen(true)}>
        <Icon name="search" size={15} /><span>ابحث عن شركة أو رقم أو نطاق…</span><kbd className="ltr">{isMac ? '⌘K' : 'Ctrl K'}</kbd>
      </button>
      {open && (
        <>
          <div className="drawer-bg" onClick={close} />
          <div className="palette" role="dialog" aria-label="البحث في كل العمليات">
            <label className="palette__input">
              <Icon name="search" size={18} />
              <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={key}
                placeholder="اسم الشركة بالعربية أو الإنجليزية، رقم الهاتف، البريد أو الموقع" />
              <kbd>Esc</kbd>
            </label>
            <div className="palette__list">
              {res?.map((r, k) => (
                <button key={`${r.run}${r.lead}`} type="button" className={`palette__item${k === i ? ' on' : ''}`} onMouseEnter={() => setI(k)} onClick={() => pick(r)}>
                  <span className="palette__ico"><Icon name="pin" size={15} /></span>
                  <span className="palette__main">
                    <b>{r.nameAr || r.name}</b>
                    {r.nameAr && r.name && r.nameAr !== r.name && <span className="muted palette__en">{r.name}</span>}
                    <span className="palette__meta">
                      {[sectorAr(r.sector), r.city, ca(r.country)].filter(Boolean).map((x) => <span key={x}>{x}</span>)}
                      {r.phone && <span className="ltr num">{r.phone}</span>}
                      {r.website && <span className="ltr">{r.website.replace(/^https?:\/\/(www\.)?/, '').replace(/\/$/, '')}</span>}
                    </span>
                  </span>
                  <span className="palette__run ltr">{r.runName}</span>
                </button>
              ))}
              {res && !res.length && <div className="empty" style={{ padding: 28 }}>لا شيء يطابق «{q}» في العمليات المكتملة.</div>}
              {!res && <div className="palette__hint">يبحث في ملفات كل العمليات المكتملة. اكتب حرفين على الأقل؛ الأرقام تُطابق مهما كانت صيغتها.</div>}
            </div>
          </div>
        </>
      )}
    </>
  )
}

const LEVEL = { error: 'مهم', warn: 'تنبيه' }

export function Bell() {
  const [list] = usePoll('/alerts', 10000)
  const [open, setOpen] = useState(false)
  const box = useRef()
  const go = useNavigate()
  useEffect(() => {
    if (!open) return
    const out = (e) => { if (!box.current?.contains(e.target)) setOpen(false) }
    addEventListener('pointerdown', out)
    return () => removeEventListener('pointerdown', out)
  }, [open])
  const count = list?.length || 0
  return (
    <div className="bell" ref={box}>
      <button type="button" className="bell__btn" onClick={() => setOpen(!open)} aria-label={`التنبيهات: ${count}`}>
        <Icon name="bell" size={17} />{count > 0 && <span className="bell__badge num">{count > 9 ? '9+' : count}</span>}
      </button>
      {open && (
        <div className="bell__pop">
          <div className="bell__head">التنبيهات غير المقروءة <span className="muted num">{count}</span></div>
          {list?.map((a) => {
            const j = a.msg.indexOf(': ')
            return (
              <button key={a.run + a.key} type="button" className="bell__item" onClick={() => { setOpen(false); go(`/runs/${a.run}`) }}>
                <span className={`pill pill--${a.level}`}>{LEVEL[a.level]}</span>
                <span className="bell__main">
                  <b>{j > 0 && j < 60 ? a.msg.slice(0, j) : a.msg}</b>
                  <span className="muted"><span className="ltr">{a.runName}</span> · {ago(a.last)}</span>
                </span>
              </button>
            )
          })}
          {!count && <div className="empty" style={{ padding: '22px 12px' }}><Icon name="check" size={22} />لا تنبيهات جديدة</div>}
        </div>
      )}
    </div>
  )
}
