import { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import {
  Bar, Count, Head, Icon, SOURCE_ORDER, SOURCE_STYLE, Search, StatePill, ago, api, bytes, clock, duration, elapsed, flag, n, pct, sectorAr,
  useCountryAr, usePoll, useToast,
} from '../ui.jsx'
// the live view carries the map library (~1 MB): it loads with the live tab, not with every page
const liveView = () => import('./RunLive.jsx')
const LiveMap = lazy(() => liveView().then((m) => ({ default: m.LiveMap })))
const Activity = lazy(() => liveView().then((m) => ({ default: m.Activity })))
const Speed = lazy(() => liveView().then((m) => ({ default: m.Speed })))
const SectorBars = lazy(() => liveView().then((m) => ({ default: m.SectorBars })))

const SOURCES = SOURCE_ORDER
const ENRICH = ['web', 'facebook']   // they run on the merged rows: they add contacts, not records
const startedText = (t) => new Date(t * 1000).toLocaleString('ar-u-nu-latn', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
  + ' · بدأ ' + new Date(t * 1000).toLocaleTimeString('ar-u-nu-latn', { hour: 'numeric', minute: '2-digit' })

export default function RunDetail() {
  const { id } = useParams()
  const [live, setLive] = useState(true)
  const [run, reload] = usePoll(`/runs/${id}`, live ? 1000 : 5000)
  const [params] = useSearchParams()   // ?tab=data&q=… from the search palette
  const [tab, setTab] = useState(params.get('tab') || 'progress')
  useEffect(() => { if (params.get('tab')) setTab(params.get('tab')) }, [params])
  const toast = useToast()
  const go = useNavigate()
  const ca = useCountryAr()
  const running = run?.state === 'running'
  const active = running || run?.state === 'paused'
  useEffect(() => { if (run) setLive(active) }, [run, active])
  const [feed] = usePoll(run ? `/runs/${id}/live` : null, 3000, active)
  useEffect(() => {
    if (run?.state === 'done' && tab === 'progress' && !params.get('tab') && run.summary && !sessionStorage.getItem(`seen-${id}`)) {
      sessionStorage.setItem(`seen-${id}`, 1); setTab('breakdown')
    }
  }, [run?.state])

  const [now, setNow] = useState(Date.now() / 1000)
  useEffect(() => { const t = setInterval(() => setNow(Date.now() / 1000), 1000); return () => clearInterval(t) }, [])

  if (!run) return <div className="empty">جارٍ التحميل…</div>
  const st = run.status || {}
  const steps = st.steps || []
  const doneSteps = steps.filter((s) => ['done', 'partial', 'failed'].includes(s.state)).length
  const srcDone = run.sources.filter((k) => steps.some((x) => x.source === k) && steps.every((x) => x.source !== k || ['done', 'partial', 'failed'].includes(x.state))).length
  const action = async (p, msg) => {
    try { await api.post(`/runs/${id}/${p}`); toast(msg); reload() } catch (e) { toast(e.message, 'error') }
  }
  const remove = async () => {
    if (!confirm(`حذف العملية «${run.name}» وكل ملفاتها؟`)) return
    await api.del(`/runs/${id}`); go('/runs')
  }

  return (
    <>
      <Head label={<><StatePill state={run.state} /> <span className="mono ltr">{id}</span></>} title={<span className="ltr">{run.name}</span>}
        text={`${run.startedAt ? startedText(run.startedAt) : ''}${active ? ' · متابعة مباشرة' : ''}`}>
        {running && (run.pauseRequested
          ? <button className="btn btn--ghost" disabled><Icon name="pause" size={15} />جارٍ الإيقاف المؤقت…</button>
          : <button className="btn btn--ghost" onClick={() => action('pause', 'يتوقف عند أول نقطة آمنة')}><Icon name="pause" size={15} />إيقاف مؤقت</button>)}
        {run.state === 'paused' && <button className="btn btn--primary" onClick={() => action('continue', 'تمت المتابعة')}><Icon name="play" size={15} />متابعة</button>}
        {active && <button className="btn btn--danger" onClick={() => action('cancel', 'جارٍ الإيقاف…')}><Icon name="stop" size={15} />إيقاف نهائي</button>}
        {['cancelled', 'interrupted', 'failed'].includes(run.state) && <button className="btn btn--primary" onClick={() => action('resume', 'تم الاستئناف')}><Icon name="play" size={15} />استئناف</button>}
        {run.state === 'done' && run.failed > 0 && <button className="btn btn--ghost" onClick={() => action('resume', 'إعادة الخطوات الفاشلة')}><Icon name="refresh" size={15} />إعادة {run.failed} خطوات فاشلة</button>}
        {run.state === 'done' && <a className="btn btn--accent" href={`/api/runs/${id}/download`}><Icon name="download" size={16} />تنزيل CSV</a>}
        {!running && <button className="btn btn--ghost" onClick={remove} title="حذف العملية"><Icon name="trash" size={15} /></button>}
      </Head>

      <div className="status-strip rise">
        <span className="stat-chip"><StatePill state={run.state} /><b className="num">{clock(elapsed(run, now))}</b></span>
        <span className="stat-chip" title={run.sources.map((s) => SOURCE_STYLE[s]?.name || s).join('، ')}><Icon name="layers" size={15} />المصادر<b className="num">{srcDone}/{run.sources.length}</b></span>
        <span className="stat-chip" title={run.sectors.map(sectorAr).join('، ')}><Icon name="grid" size={15} />الأنشطة<b>{run.sectors.length ? <span className="num">{run.sectors.length}</span> : 'الكل'}</b></span>
        {(() => {
          const [a, b] = run.state === 'done' && run.summary ? [run.summary.coverage?.phone || 0, run.summary.total] : [feed?.phone || 0, feed?.total || 0]
          return b > 0 && <span className="stat-chip" title={`${n(a)} من ${n(b)} ${run.state === 'done' ? 'عميل' : 'سجل'}`}><Icon name="phone" size={15} />هاتف أو جوال<b className="num">{Math.round((100 * a) / b)}%</b></span>
        })()}
        <span className="stat-chip" title={run.countries.map(ca).join('، ')}><Icon name="globe" size={15} />{run.countries.length === 1 ? 'الدولة' : 'الدول'}<b>{run.countries.length === 1 ? <>{flag(run.countries[0])} {ca(run.countries[0])}</> : <span className="num">{run.countries.length}</span>}</b></span>
      </div>

      <div className="run-hero rise">
        <div className="run-hero__top">
          <div>
            <div className="run-hero__big"><Count value={run.state === 'done' ? run.total : run.collected} /></div>
            <div className="run-hero__lbl">{run.state === 'done' ? 'عميلًا في الملف' : 'سجلًا مجمّعًا حتى الآن'}</div>
          </div>
          {run.state === 'done' && <div><div className="run-hero__stat"><Count value={run.collected} /></div><div className="run-hero__lbl">سجل خام</div></div>}
          <div><div className="run-hero__stat num">{doneSteps}/{steps.length}</div><div className="run-hero__lbl">خطوات منتهية</div></div>
          {active && feed?.total > 0 && [['phone', 'لديهم هاتف'], ['mobile', 'لديهم جوال'], ['email', 'لديهم بريد']].map(([k, l]) => (
            <div key={k}><div className="run-hero__stat num">{pct(feed[k], feed.total)}</div><div className="run-hero__lbl">{l} · {n(feed[k])}</div></div>
          ))}
        </div>
        <Bar value={run.state === 'done' ? 100 : run.progress} running={running} lg />
        <div className="run-hero__note">
          <span>{phaseText(run, st, ca)}</span>
          <span className="mono">{run.state === 'done' ? '100%' : `${run.progress}%`}</span>
        </div>
      </div>

      <div className="tabs">
        {[['progress', 'التقدم المباشر'], ['data', 'البيانات'], ['breakdown', 'التحليل'], ['export', 'التصدير'], ['config', 'الإعدادات']].map(([k, l]) => (
          <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>
            {l}{k === 'data' && <span className="count">{n(run.state === 'done' ? run.total : run.collected)}</span>}
          </button>
        ))}
      </div>
      {tab === 'progress' && (
        <Suspense fallback={<div className="card"><div className="empty">جارٍ تحميل العرض المباشر…</div></div>}>
          <Progress run={run} steps={steps} ca={ca} now={now} live={feed} />
        </Suspense>
      )}
      {tab === 'data' && <Data key={params.get('q') || ''} run={run} ca={ca} q={params.get('q') || ''} />}
      {tab === 'breakdown' && <Breakdown run={run} ca={ca} />}
      {tab === 'export' && <Export run={run} ca={ca} />}
      {tab === 'config' && <div className="card"><pre className="mono ltr" style={{ whiteSpace: 'pre-wrap', margin: 0, textAlign: 'left' }}>{JSON.stringify(run.config, null, 2)}</pre></div>}
    </>
  )
}

function phaseText(run, st, ca) {
  if (run.state === 'done') return `اكتملت · كُتب ${n(run.total)} عميلًا${run.failed ? ` · فشلت ${run.failed} خطوات` : ''}`
  if (run.state === 'paused') return 'متوقف مؤقتًا. اضغط «متابعة» ليكمل من حيث توقف.'
  if (run.state === 'running') {
    if (run.pauseRequested) return 'يتوقف مؤقتًا بعد انتهاء الطلب الجاري…'
    if (st.phase === 'merging') return st.note ? `الدمج: ${st.note}` : 'دمج المصادر وإزالة المكررات…'
    if (st.phase === 'indexing') return 'فهرسة الملف للمستعرض…'
    const r = (st.steps || []).filter((s) => s.state === 'running')
    return r.length ? `يعمل الآن على: ${r.map((s) => `${SOURCE_STYLE[s.source].name} · ${ca(s.cc)}`).join('  ·  ')}` : 'جارٍ البدء…'
  }
  if (run.state === 'interrupted') return 'توقف الجامع بشكل غير متوقع. الاستئناف يكمل من الخطوات المنتهية.'
  if (run.state === 'cancelled') return 'تم الإيقاف. الاستئناف يكمل من الخطوات المنتهية.'
  return st.error || ''
}

// ================================================================ progress

const STATE_ICON = { done: 'check', partial: 'check', failed: 'x', cancelled: 'stop' }
const CELL_STATE = { pending: 'في الانتظار', failed: 'فشل', cancelled: 'متوقف', partial: 'جزئي' }

function sourceState(list) {
  const c = {}
  for (const x of list) c[x.state] = (c[x.state] || 0) + 1
  const finished = (c.done || 0) + (c.partial || 0) + (c.failed || 0)
  if (c.running || (c.pending && finished)) return 'running'
  if (c.pending) return 'pending'
  if (c.cancelled) return 'cancelled'
  if (c.failed === list.length) return 'failed'
  return c.failed || c.partial ? 'partial' : 'done'
}

function SourcesCard({ run, steps, now }) {
  return (
    <div className="card rise">
      <div className="card__head">
        <div><div className="card__title"><Icon name="layers" size={17} />المصادر</div><div className="card__sub">كل مصدر يعمل مستقلًا ثم يُدمج الكل</div></div>
      </div>
      <div className="src-list">
        {SOURCES.filter((k) => run.sources.includes(k)).map((k) => {
          const list = steps.filter((x) => x.source === k)
          if (!list.length) return null
          const state = sourceState(list)
          const rows = list.reduce((a, x) => a + x.rows, 0)
          const secs = list.reduce((a, x) => a + (x.state === 'running' && x.started ? now - x.started : x.secs || 0), 0)
          const finished = list.filter((x) => ['done', 'partial', 'failed'].includes(x.state)).length
          const p = list.reduce((a, x) => a + x.pct, 0) / list.length
          return (
            <div key={k} className="src-row">
              <span className="source__logo" style={{ background: SOURCE_STYLE[k].color }}>{SOURCE_STYLE[k].short}</span>
              <div className="src-row__main">
                <div className="src-row__top"><b>{SOURCE_STYLE[k].name}</b><StatePill state={state === 'running' && run.state === 'paused' ? 'paused' : state} /></div>
                <div className="src-row__meta">
                  <span><b className="num">{n(rows)}</b> {ENRICH.includes(k) ? 'تواصل مضاف' : 'سجل'}</span>
                  {list.some((x) => x.new != null) && <span><b className="num">{n(list.reduce((a, x) => a + (x.new || 0), 0))}</b> جديد</span>}
                  {list.length > 1 && <span><b className="num">{finished}/{list.length}</b> دولة</span>}
                  {secs > 0 && <span>{duration(secs)}</span>}
                </div>
                {state === 'running' && <Bar value={p} running={run.state === 'running'} />}
              </div>
              {state === 'running' && <div className="src-row__side"><b className="num">{Math.round(p)}%</b><span>منجز</span></div>}
            </div>
          )
        })}
      </div>
    </div>
  )
}

const ALERT_LABEL = { error: 'مهم', warn: 'تنبيه', note: 'ملاحظة' }

function Alerts({ run }) {
  const live = ['running', 'paused'].includes(run.state)
  const [list, reload] = usePoll(`/runs/${run.id}/alerts`, live ? 3000 : 15000)
  const [all, setAll] = useState(false)
  const toast = useToast()
  const dismiss = async (keys) => {
    try { await api.post(`/runs/${run.id}/alerts/dismiss`, { keys }); reload() } catch (e) { toast(e.message, 'error') }
  }
  const open = (list || []).filter((a) => !a.dismissed)
  const shown = all ? list || [] : open
  return (
    <div className="card rise">
      <div className="card__head">
        <div>
          <div className="card__title"><Icon name="bell" size={17} />طابور التنبيهات{open.length > 0 && <span className="count-badge num">{open.length}</span>}</div>
          <div className="card__sub">الأهم أولًا · يختفي التنبيه عند الاطلاع عليه ويعود إن تكرر</div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          {open.length > 1 && <button className="btn btn--ghost btn--sm" onClick={() => dismiss(open.map((a) => a.key))}>تم الاطلاع على الكل</button>}
          {list?.length > open.length && <button className="btn btn--ghost btn--sm" onClick={() => setAll(!all)}>{all ? 'الجديدة فقط' : 'عرض الكل'}</button>}
        </div>
      </div>
      <div className="alerts">
        {shown.map((a) => {
          const i = a.msg.indexOf(': ')
          const [title, body] = i > 0 && i < 60 ? [a.msg.slice(0, i), a.msg.slice(i + 2)] : [a.msg, '']
          return (
            <div key={a.key} className={`alert alert--${a.level}${a.dismissed ? ' alert--off' : ''}`}>
              <div className="alert__main">
                <div className="alert__top">
                  <b>{title}</b><span className={`pill pill--${a.level}`}>{ALERT_LABEL[a.level]}</span>
                  {a.count > 1 && <span className="mono muted">×{a.count}</span>}
                </div>
                {body && <div className="alert__body" title={body}>{body}</div>}
                <div className="alert__time">{ago(a.last)}</div>
              </div>
              {!a.dismissed && <button className="alert__ok" title="تم الاطلاع" aria-label="تم الاطلاع" onClick={() => dismiss([a.key])}><Icon name="check" size={14} stroke={2.4} /></button>}
            </div>
          )
        })}
        {list && !shown.length && <div className="empty" style={{ padding: '28px 12px' }}><Icon name="check" size={24} />{list.length ? 'لا تنبيهات جديدة' : 'لا تنبيهات حتى الآن'}</div>}
      </div>
    </div>
  )
}

function Progress({ run, steps, ca, now, live }) {
  const grid = useMemo(() => {
    const g = {}
    for (const s of steps) (g[s.cc] ||= { cells: {} }).cells[s.source] = s
    return g
  }, [steps])
  const srcs = SOURCES.filter((s) => run.sources.includes(s))
  const totals = Object.fromEntries(srcs.map((s) => [s, steps.filter((x) => x.source === s).reduce((a, x) => a + x.rows, 0)]))
  return (
    <div className="grid">
      <LiveMap run={run} live={live} />
      <div className="split3">
        <SourcesCard run={run} steps={steps} now={now} />
        <Alerts run={run} />
        <Activity live={live} />
      </div>
      <div className="split">
        <Speed run={run} live={live} now={now} />
        <SectorBars live={live} />
      </div>
      <div className="card rise">
        <div className="card__head">
          <div className="card__title">المصادر × الدول</div>
          <div className="card__sub">يتحدّث كل ثانية</div>
        </div>
        <div className="table-wrap matrix">
          <table className="t">
            <thead>
              <tr>
                <th>الدولة</th>
                {srcs.map((s) => (
                  <th key={s}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                      <span className="source__logo" style={{ background: SOURCE_STYLE[s].color, width: 22, height: 22, borderRadius: 7, fontSize: 8.5 }}>{SOURCE_STYLE[s].short}</span>
                      {SOURCE_STYLE[s].name}
                      <span className="num" style={{ color: 'var(--ink)' }}>{n(totals[s])}</span>
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {run.countries.map((cc) => grid[cc] && (
                <tr key={cc}>
                  <td style={{ whiteSpace: 'nowrap' }}><span className="flag">{flag(cc)}</span> {ca(cc)}</td>
                  {srcs.map((s) => {
                    const c = grid[cc].cells[s]
                    if (!c) return <td key={s} />
                    return (
                      <td key={s}>
                        <div className="cell" title={c.error || c.note}>
                          <div className="cell__top">
                            <span className={`state-ico state-ico--${c.state}`}>{STATE_ICON[c.state] && <Icon name={STATE_ICON[c.state]} size={11} stroke={3} />}</span>
                            <span className="muted">{c.state === 'running' ? `${Math.round(c.pct)}%` : c.state === 'done' ? (c.secs ? duration(c.secs) : 'تم') : CELL_STATE[c.state] || c.state}</span>
                            <span className="cell__rows">{c.rows ? n(c.rows) : ''}</span>
                          </div>
                          {(c.state === 'running' || c.state === 'done') && <Bar value={c.pct} running={c.state === 'running'} />}
                          <div className="cell__note" style={c.state === 'failed' ? { color: 'var(--danger)' } : undefined}>{c.state === 'failed' ? c.error : c.note}</div>
                        </div>
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <Console id={run.id} live={run.state === 'running'} />
    </div>
  )
}

function Console({ id, live }) {
  const [lines, setLines] = useState([])
  const next = useRef(0)
  const box = useRef()
  useEffect(() => {
    next.current = 0
    setLines([])
    let stop = false, t
    const load = () => api.get(`/runs/${id}/events?after=${next.current}`).then((d) => {
      if (stop) return
      next.current = d.next
      if (d.events.length) setLines((l) => [...l, ...d.events].slice(-800))
    }).catch(() => {})
    const tick = () => load().finally(() => { if (!stop) t = setTimeout(tick, live ? 1000 : 6000) })
    tick()
    return () => { stop = true; clearTimeout(t) }
  }, [id, live])
  useEffect(() => {
    const b = box.current
    if (b && b.scrollHeight - b.scrollTop - b.clientHeight < 120) b.scrollTop = b.scrollHeight
  }, [lines])
  return (
    <div className="card rise">
      <div className="card__head">
        <div className="card__title">السجل {live && <span className="pill pill--running"><span className="live-dot" />مباشر</span>}</div>
        <div className="card__sub">{lines.length} حدث</div>
      </div>
      <div className="console" ref={box}>
        {lines.map((l, i) => (
          <div key={i} className="ln">
            <span className="ts">{new Date(l.t * 1000).toLocaleTimeString('en-GB')}</span>
            <span className={l.level}>{l.msg}</span>
          </div>
        ))}
        {!lines.length && <span className="ts">في انتظار أول الأحداث…</span>}
      </div>
    </div>
  )
}

// ================================================================ data

function Data({ run, ca, q = '' }) {
  const done = run.state === 'done'
  const [f, setF] = useState({ q, country: '', sector: '', source: '', tier: '', contact: '' })
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState(null)
  const [dq, setDq] = useState(q)
  useEffect(() => { const t = setTimeout(() => setDq(f.q), 300); return () => clearTimeout(t) }, [f.q])
  useEffect(() => setPage(1), [dq, f.country, f.sector, f.source, f.tier, f.contact])
  const qs = new URLSearchParams({ ...f, q: dq, page, size: 50 }).toString()
  const [data] = usePoll(`/runs/${run.id}/rows?${qs}`, 3000, run.state === 'running')
  const s = run.summary
  const set = (k) => (v) => setF({ ...f, [k]: typeof v === 'string' ? v : v.target.value })
  const pages = data ? Math.max(1, Math.ceil(data.total / 50)) : 1
  return (
    <div className="card rise">
      {!done && (
        <div className="pill pill--running" style={{ marginBottom: 14, height: 'auto', padding: '8px 14px', whiteSpace: 'normal' }}>
          <span className="live-dot" />عرض مباشر للسجلات الخام من الخطوات المنتهية (قبل الدمج والتقييم). يتحدّث كل 3 ثوانٍ.
        </div>
      )}
      <SourceChips run={run} value={f.source} onChange={set('source')} />
      <div className="filters">
        <Search value={f.q} onChange={set('q')} placeholder="ابحث بالاسم أو المدينة أو التصنيف أو البريد أو الهاتف…" />
        {done && s && (
          <>
            <select className="select" value={f.country} onChange={set('country')}>
              <option value="">كل الدول</option>
              {Object.values(s.byCountry).map((c) => <option key={c.name} value={c.name}>{ca(c.name)}</option>)}
            </select>
            <select className="select" value={f.sector} onChange={set('sector')}>
              <option value="">كل القطاعات</option>
              {Object.keys(s.bySector).sort().map((x) => <option key={x} value={x}>{sectorAr(x)}</option>)}
            </select>
            <select className="select" value={f.tier} onChange={set('tier')}>
              <option value="">كل الفئات</option>
              {['A', 'B', 'C', 'D'].map((x) => <option key={x} value={x}>الفئة {x}</option>)}
            </select>
            <select className="select" value={f.contact} onChange={set('contact')}>
              <option value="">أي تواصل</option><option value="phone">لديه هاتف</option><option value="email">لديه بريد</option>
            </select>
          </>
        )}
      </div>
      <div className="table-wrap">
        <table className="t">
          <thead>
            <tr>{done && <th>الفئة</th>}<th>الشركة</th><th>القطاع</th><th>المدينة</th><th>الهاتف</th><th>البريد</th><th>الموقع</th><th>المصدر</th>{done && <th className="r">التقييم</th>}</tr>
          </thead>
          <tbody>
            {data?.rows.map((r, i) => (
              <tr key={r['Lead ID'] + i} className="click" onClick={() => setOpen(r)}>
                {done && <td><span className={`tier tier--${r['Lead Tier']}`}>{r['Lead Tier']}</span></td>}
                <td className="ellipsis" style={{ maxWidth: 260 }}>
                  <div style={{ fontWeight: 500 }}>{r['Company Name (Arabic)'] || r['Company Name']}</div>
                  {r['Company Name (Arabic)'] && r['Company Name (Arabic)'] !== r['Company Name'] && <div className="muted" style={{ fontSize: 12 }}>{r['Company Name']}</div>}
                </td>
                <td className="ellipsis" style={{ maxWidth: 180 }}><div>{sectorAr(r.Sector)}</div><div className="muted" style={{ fontSize: 12 }}>{r['Sub-Category']}</div></td>
                <td className="ellipsis" style={{ maxWidth: 160 }}>{r.City || <span className="muted">—</span>}<div className="muted" style={{ fontSize: 12 }}>{ca(r.Country)}</div></td>
                <td className="num ltr" style={{ whiteSpace: 'nowrap', fontSize: 12 }}>{r.Phone || <span className="muted">—</span>}</td>
                <td className="ellipsis ltr" style={{ maxWidth: 200, fontSize: 12.5 }}>{r.Email || <span className="muted">—</span>}</td>
                <td className="ellipsis ltr" style={{ maxWidth: 170, fontSize: 12.5 }}>
                  {r.Website ? <a className="link" href={r.Website} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>{r.Website.replace(/^https?:\/\/(www\.)?/, '')}</a> : <span className="muted">—</span>}
                </td>
                <td className="ellipsis mono muted ltr" style={{ maxWidth: 190, fontSize: 11.5 }}>{r['Data Source']}</td>
                {done && <td className="r num">{r['Lead Score']}</td>}
              </tr>
            ))}
          </tbody>
        </table>
        {data && !data.rows.length && <div className="empty"><Icon name="search" size={28} />{data.total === 0 && !dq ? 'لا توجد سجلات بعد — تظهر أولها عند انتهاء أي خطوة.' : 'لا شيء يطابق هذه الفلاتر.'}</div>}
      </div>
      <div className="pager">
        <span>{data ? `${n(data.total)} سجل · صفحة ${page} من ${n(pages)}` : 'جارٍ التحميل…'}</span>
        <span style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn--ghost btn--sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>السابق</button>
          <button className="btn btn--ghost btn--sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>التالي</button>
        </span>
      </div>
      {open && <Drawer row={open} onClose={() => setOpen(null)} />}
    </div>
  )
}

// One chip per source, with the records it holds in the table below: while collecting, those of its finished steps;
// once merged, every lead it took part in (a merged lead counts for each of its sources).
function SourceChips({ run, value, onChange }) {
  const s = run.state === 'done' && run.summary
  const items = SOURCES.filter((k) => run.sources.includes(k) && !ENRICH.includes(k)).map((k) => {
    const name = SOURCE_STYLE[k].name
    const count = s
      ? Object.entries(s.bySource).reduce((a, [l, v]) => a + (l.startsWith(name) || l.includes(` + ${name}`) ? v : 0), 0)
      : run.status.steps.filter((x) => x.source === k && ['done', 'partial'].includes(x.state)).reduce((a, x) => a + x.rows, 0)
    return [name, count]
  })
  if (items.length < 2) return null
  const total = s ? s.total : items.reduce((a, [, c]) => a + c, 0)
  return (
    <div className="chips">
      {[['', total, 'الكل'], ...items.map(([name, c]) => [name, c, name])].map(([v, c, l]) => (
        <button key={l} type="button" className={`chip${value === v ? ' on' : ''}`} onClick={() => onChange(v)}>
          {l}<span className="count">{n(c)}</span>
        </button>
      ))}
    </div>
  )
}

const FIELD_AR = {
  'Source File': 'ملف المصدر', 'Source Lead ID': 'معرّف المصدر', 'Data Source': 'مصدر البيانات', 'Lead Type': 'نوع العميل',
  'Lead Tier': 'الفئة', 'Lead Score': 'التقييم', 'Source Score': 'ثقة المصدر', Sector: 'القطاع', 'Sub-Category': 'التصنيف الفرعي',
  'Contact Person': 'جهة الاتصال', 'Job Title': 'المسمى الوظيفي', Country: 'الدولة', Region: 'المنطقة', City: 'المدينة', Address: 'العنوان',
  Phone: 'الهاتف', 'Phone 2': 'هاتف 2', 'Mobile / WhatsApp': 'الجوال / واتساب', Email: 'البريد الإلكتروني', Website: 'الموقع الإلكتروني',
  LinkedIn: 'لينكدإن', Facebook: 'فيسبوك', Instagram: 'إنستغرام', 'Google Maps': 'خرائط جوجل', 'Filled Fields': 'حقول مُكمّلة',
  'Duplicate Of': 'مكرر من',
}

function Drawer({ row, onClose }) {
  useEffect(() => { const k = (e) => e.key === 'Escape' && onClose(); addEventListener('keydown', k); return () => removeEventListener('keydown', k) }, [onClose])
  const isLink = (v) => typeof v === 'string' && /^https?:\/\//.test(v)
  return (
    <>
      <div className="drawer-bg" onClick={onClose} />
      <div className="drawer">
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'flex-start' }}>
          <div>
            <div className="mono muted">{row['Lead ID']}</div>
            <h2 style={{ fontSize: 20, marginTop: 6 }}>{row['Company Name (Arabic)'] || row['Company Name']}</h2>
            {row['Company Name (Arabic)'] && row['Company Name (Arabic)'] !== row['Company Name'] && <div className="muted" style={{ marginTop: 4 }}>{row['Company Name']}</div>}
          </div>
          <button className="btn btn--ghost btn--sm" onClick={onClose}><Icon name="x" size={14} /></button>
        </div>
        <dl>
          {Object.entries(row).filter(([k, v]) => v && !['Company Name', 'Company Name (Arabic)', 'Lead ID'].includes(k)).map(([k, v]) => (
            <div key={k} style={{ display: 'contents' }}>
              <dt>{FIELD_AR[k] || k}</dt>
              <dd className={isLink(v) || /^[+\d\s]+$|@/.test(String(v)) ? 'ltr' : ''} style={{ textAlign: 'right' }}>
                {isLink(v) ? <a className="link" style={{ color: 'var(--accent-ink)' }} href={v} target="_blank" rel="noreferrer">{v}</a> : k === 'Sector' ? sectorAr(v) : String(v)}
              </dd>
            </div>
          ))}
        </dl>
      </div>
    </>
  )
}

// ================================================================ breakdown

function BarTable({ title, sub, rows, total, label = 'السجلات', ltr }) {
  const max = Math.max(...rows.map((r) => r[1]), 1)
  return (
    <div className="card rise">
      <div className="card__head"><div className="card__title">{title}</div>{sub && <div className="card__sub">{sub}</div>}</div>
      <div className="table-wrap">
        <table className="t">
          <thead><tr><th>القيمة</th><th className="r">{label}</th><th className="r">النسبة</th><th /></tr></thead>
          <tbody>
            {rows.map(([k, v]) => (
              <tr key={k}>
                <td className={ltr ? 'ltr' : ''}>{k}</td>
                <td className="r num">{n(v)}</td>
                <td className="r num muted">{pct(v, total)}</td>
                <td className="barcell"><Bar value={v} max={max} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

const DROP_AR = { 'other sector': 'قطاع غير مختار', keyword: 'لا تطابق الكلمات المفتاحية أو الأنشطة', 'no contact': 'بدون وسيلة تواصل', 'over country cap': 'تجاوز حد الدولة' }

function Breakdown({ run, ca }) {
  const s = run.summary
  if (!s) return <div className="card"><div className="empty"><Icon name="layers" size={28} />يظهر التحليل عند انتهاء الدمج.</div></div>
  const sorted = (o) => Object.entries(o || {}).sort((a, b) => b[1] - a[1])
  const single = sorted(s.bySource).filter(([k]) => !k.includes(' + '))
  const combined = sorted(s.bySource).filter(([k]) => k.includes(' + '))
  const countries = Object.entries(s.byCountry).sort((a, b) => b[1].rows - a[1].rows)
  const maxC = Math.max(...countries.map(([, c]) => c.rows), 1)
  const cov = s.coverage || {}
  return (
    <div className="grid">
      <div className="kpis" style={{ marginBottom: 0 }}>
        {[['الفئة A', s.byTier?.A], ['الفئة B', s.byTier?.B], ['لديهم هاتف', cov.phone], ['لديهم جوال', cov.mobile], ['لديهم بريد', cov.email], ['لديهم موقع', cov.website]].map(([l, v]) => (
          <div key={l} className="kpi"><div className="kpi__label">{l}</div><div className="kpi__value" style={{ fontSize: 24 }}>{n(v || 0)}</div><div className="kpi__hint">{pct(v || 0, s.total)} من العملاء</div></div>
        ))}
      </div>
      <div className="card rise">
        <div className="card__head"><div className="card__title">الدول</div><div className="card__sub">السجلات ← الفريدة بعد الدمج ← العملاء المحتفظ بهم</div></div>
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th>الدولة</th><th className="r">السجلات</th><th className="r">الفريدة</th><th className="r">العملاء</th><th /></tr></thead>
            <tbody>
              {countries.map(([cc, c]) => (
                <tr key={cc}>
                  <td><span className="flag">{flag(cc)}</span> {ca(cc)}</td>
                  <td className="r num muted">{n(c.records)}</td>
                  <td className="r num muted">{n(c.unique)}</td>
                  <td className="r num" style={{ fontWeight: 500 }}>{n(c.rows)}</td>
                  <td className="barcell"><Bar value={c.rows} max={maxC} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="split">
        <BarTable title="قيمة مصدر البيانات" rows={single} total={s.total} ltr />
        <BarTable title="المصادر المدمجة" sub="نفس النشاط وُجد في أكثر من مصدر" rows={combined.length ? combined : [['(لا يوجد)', 0]]} total={s.total} ltr />
      </div>
      <div className="split">
        <BarTable title="القطاعات" rows={sorted(s.bySector).map(([k, v]) => [sectorAr(k), v])} total={s.total} />
        <div className="grid" style={{ alignContent: 'start' }}>
          <BarTable title="الفئات" sub="A: هاتف وبريد · B: هاتف أو بريد · C: موقع أو تواصل اجتماعي فقط" rows={['A', 'B', 'C', 'D'].map((t) => [`الفئة ${t}`, s.byTier?.[t] || 0])} total={s.total} />
          <BarTable title="المستبعد" sub="حسب شروط العملية" rows={sorted(s.dropped).length ? sorted(s.dropped).map(([k, v]) => [DROP_AR[k] || k, v]) : [['(لا شيء)', 0]]} total={s.total} />
        </div>
      </div>
    </div>
  )
}

// ================================================================ export

function Export({ run, ca }) {
  const [parts, reload] = usePoll(`/runs/${run.id}/parts`, 0, false)
  const [k, setK] = useState(12)
  const [busy, setBusy] = useState(false)
  const toast = useToast()
  const s = run.summary
  if (!s) return <div className="card"><div className="empty"><Icon name="download" size={28} />يتاح التصدير عند انتهاء العملية.</div></div>
  const split = async () => {
    setBusy(true)
    try { await api.post(`/runs/${run.id}/split`, { parts: k }); reload(); toast(`تم التقسيم إلى ${k} أجزاء`) } catch (e) { toast(e.message, 'error') }
    setBusy(false)
  }
  return (
    <div className="grid">
      <div className="card rise" style={{ display: 'flex', alignItems: 'center', gap: 20, flexWrap: 'wrap' }}>
        <div className="source__logo" style={{ background: 'var(--ink)', width: 52, height: 52, borderRadius: 16 }}><Icon name="file" size={22} /></div>
        <div style={{ flex: 1, minWidth: 200 }}>
          <div className="card__title ltr" style={{ justifyContent: 'flex-end' }}>{run.name}.csv</div>
          <div className="muted" style={{ fontSize: 12.5 }}>{n(s.total)} صف · {bytes(s.size)} · UTF-8 مع BOM (يفتح في Excel والعربية سليمة) · 29 عمودًا</div>
        </div>
        <a className="btn btn--accent btn--lg" href={`/api/runs/${run.id}/download`}><Icon name="download" size={16} />تنزيل CSV</a>
      </div>
      <div className="card rise">
        <div className="card__head">
          <div><div className="card__title">التقسيم إلى أجزاء متساوية</div><div className="card__sub">بترتيب الملف (الدول بالترتيب الذي اخترته)، مثل ملف الـ12 جزءًا السابق.</div></div>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
            <input className="input" type="number" min="2" max="100" value={k} onChange={(e) => setK(Number(e.target.value))} style={{ width: 90 }} />
            <button className="btn btn--primary" disabled={busy} onClick={split}><Icon name="split" size={15} />{busy ? 'جارٍ التقسيم…' : 'تقسيم'}</button>
          </div>
        </div>
        {parts?.length > 0 && (
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th>الجزء</th><th className="r">الصفوف</th><th className="r">الحجم</th><th>الدول</th><th /></tr></thead>
              <tbody>
                {parts.map((p) => (
                  <tr key={p.part}>
                    <td className="num">{String(p.part).padStart(2, '0')}</td>
                    <td className="r num">{n(p.rows)}</td>
                    <td className="r num">{bytes(p.size)}</td>
                    <td>{p.countries.slice(0, 4).map(([c]) => ca(c)).join('، ')}{p.countries.length > 4 ? ` و${p.countries.length - 4} أخرى` : ''}</td>
                    <td className="r"><a className="btn btn--ghost btn--sm" href={`/api/runs/${run.id}/parts/${encodeURIComponent(p.file)}`}><Icon name="download" size={14} />CSV</a></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
