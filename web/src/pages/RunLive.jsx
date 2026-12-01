// The live view of a run: the map of records as they arrive, the activity feed, collection speed and records by sector.
// All of it reads live/*.jsonl through /runs/:id/live (summary) and /runs/:id/points (map, incremental).
import { useEffect, useMemo, useRef, useState } from 'react'
import maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
// the package's exports map hides dist/: a relative path reaches the classic build MapLibre loads in its workers
import rtlPlugin from '../../node_modules/@mapbox/mapbox-gl-rtl-text/dist/mapbox-gl-rtl-text.js?url'
import { Icon, SOURCE_ORDER, SOURCE_STYLE, Toggle, ago, api, n, pct, sectorAr, useMeta } from '../ui.jsx'

const STYLE = 'https://tiles.openfreemap.org/styles/positron'   // free OpenStreetMap vector tiles, no key
const ENRICH = ['web', 'facebook']
const NEW_SECS = 60   // a point this young wears the "new" ring
const INK = '#1b1f1d', ACCENT = '#17614a'
const EMPTY = { type: 'FeatureCollection', features: [] }

if (maplibregl.getRTLTextPluginStatus() === 'unavailable') maplibregl.setRTLTextPlugin(rtlPlugin, true)

const isActive = (run) => ['running', 'paused'].includes(run.state)
const srcName = (s) => SOURCE_STYLE[s]?.name || s
// Branches share a name: "Papa John's", "papa johns" and "PAPA JOHN'S" are one brand.
const brandKey = (name) => (name || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')

// Bounds of the points, trimmed of the 1% furthest on each side so one stray coordinate can't zoom the map out to the world.
function boundsOf(list) {
  if (!list.length) return null
  const xs = list.map((p) => p[3]).sort((a, b) => a - b), ys = list.map((p) => p[2]).sort((a, b) => a - b)
  const k = Math.floor(list.length * 0.01), e = list.length - 1 - k
  return [[xs[k], ys[k]], [xs[e], ys[e]]]
}

// ================================================================ map

export function LiveMap({ run, live }) {
  const meta = useMeta()
  const wrap = useRef(), box = useRef(), map = useRef()
  const pts = useRef(new Map())   // "source|id" -> [t, s, lat, lon, name, sector, city, id, phone, email, new]
  const newest = useRef(0), moved = useRef(false)
  const [ready, setReady] = useState(false)
  const [version, setVersion] = useState(0)   // bumps when points arrive
  const [src, setSrc] = useState('')
  const [sel, setSel] = useState(null)
  const [branches, setBranches] = useState(true)
  const [onlyNew, setOnlyNew] = useState(false)
  const active = isActive(run)

  const countryBounds = useMemo(() => {
    const b = (meta?.countries || []).filter((c) => run.countries.includes(c.code) && c.bbox).map((c) => c.bbox)
    return b.length ? [[Math.min(...b.map((x) => x[0])), Math.min(...b.map((x) => x[2]))], [Math.max(...b.map((x) => x[1])), Math.max(...b.map((x) => x[3]))]] : null
  }, [meta, run.countries])

  useEffect(() => {
    const m = new maplibregl.Map({
      container: box.current, style: STYLE, center: [45, 25], zoom: 3, attributionControl: { compact: true },
      locale: { 'NavigationControl.ZoomIn': 'تكبير', 'NavigationControl.ZoomOut': 'تصغير', 'FullscreenControl.Enter': 'ملء الشاشة', 'FullscreenControl.Exit': 'الخروج من ملء الشاشة' },
    })
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-left')
    m.addControl(new maplibregl.FullscreenControl({ container: wrap.current }), 'top-left')
    m.on('load', () => {
      m.addSource('branches', { type: 'geojson', data: EMPTY })
      m.addLayer({ id: 'branches', type: 'line', source: 'branches', paint: {
        'line-color': ACCENT, 'line-width': 1.4, 'line-opacity': 0.75, 'line-dasharray': [2, 2] } })
      m.addSource('pts', { type: 'geojson', data: EMPTY })
      const r = (k) => ['interpolate', ['linear'], ['zoom'], 4, 2.2 * k, 10, 4 * k, 15, 6.5 * k]
      m.addLayer({ id: 'pts', type: 'circle', source: 'pts', paint: {
        'circle-radius': r(1), 'circle-color': INK, 'circle-opacity': 0.78, 'circle-stroke-color': '#fff', 'circle-stroke-width': 0.8 } })
      m.addLayer({ id: 'new', type: 'circle', source: 'pts', filter: ['==', ['get', 'new'], 1], paint: {
        'circle-radius': r(1.7), 'circle-color': 'rgba(23, 105, 74, 0.1)', 'circle-stroke-color': ACCENT, 'circle-stroke-width': 1.2, 'circle-stroke-opacity': 0.85 } })
      m.addLayer({ id: 'sel', type: 'circle', source: 'pts', filter: ['==', ['get', 'k'], ''], paint: {
        'circle-radius': r(2.4), 'circle-color': ACCENT, 'circle-stroke-color': '#fff', 'circle-stroke-width': 3 } })
      setReady(true)
    })
    // a hit area wider than the dot
    m.on('click', (e) => {
      if (!m.getLayer('pts')) return   // the style is still loading
      const { x, y } = e.point
      const f = m.queryRenderedFeatures([[x - 7, y - 7], [x + 7, y + 7]], { layers: ['pts'] })[0]
      setSel(f ? f.properties.k : null)
    })
    m.on('mousemove', (e) => {
      if (!m.getLayer('pts')) return
      const { x, y } = e.point
      m.getCanvas().style.cursor = m.queryRenderedFeatures([[x - 7, y - 7], [x + 7, y + 7]], { layers: ['pts'] }).length ? 'pointer' : ''
    })
    m.on('movestart', (e) => { if (e.originalEvent) moved.current = true })
    map.current = m
    return () => m.remove()
  }, [])

  useEffect(() => {
    if (ready && countryBounds && !pts.current.size && !moved.current) map.current.fitBounds(countryBounds, { padding: 30, duration: 0 })
  }, [ready, countryBounds])

  // points: everything once, then what arrived since (with a few seconds of overlap, repeats dropped by key)
  useEffect(() => {
    pts.current = new Map(); newest.current = 0; setSel(null); setVersion((v) => v + 1)
    let stop = false, t
    const load = async () => {
      for (let more = true; more && !stop;) {
        const d = await api.get(`/runs/${run.id}/points?since=${Math.max(0, newest.current - 10)}`).catch(() => null)
        if (!d || stop) return
        for (const p of d.points) { pts.current.set(`${p[1]}|${p[7] || `${p[2]},${p[3]}`}`, p); if (p[0] > newest.current) newest.current = p[0] }
        if (d.points.length) setVersion((v) => v + 1)
        more = d.more
      }
    }
    // the next call waits for the previous one: the first, reading every point, can take longer than 3 s
    const tick = () => load().finally(() => { if (!stop && active) t = setTimeout(tick, 3000) })
    tick()
    return () => { stop = true; clearTimeout(t) }
  }, [run.id, active])

  const visible = useMemo(() => [...pts.current].filter(([, p]) => (!src || p[1] === src) && (!onlyNew || p[10])), [version, src, onlyNew])

  // the selected place's other branches in view: same name, at least ~100 m away (closer is the same place from another source)
  const p = sel && pts.current.get(sel)
  const siblings = useMemo(() => {
    const key = p && brandKey(p[4])
    if (!key || key.length < 3) return []
    return visible.map(([, q]) => q).filter((q) => q !== p && brandKey(q[4]) === key && Math.hypot(q[2] - p[2], q[3] - p[3]) > 0.001)
  }, [p, visible])

  useEffect(() => {
    if (!ready) return
    const fresh = active ? Date.now() / 1000 - NEW_SECS : Infinity
    map.current.getSource('pts').setData({
      type: 'FeatureCollection',
      features: visible.map(([k, p]) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [p[3], p[2]] }, properties: { k, new: p[0] > fresh ? 1 : 0 } })),
    })
    if (!moved.current && visible.length) {   // follows the data (and the source picked) until the map is moved by hand
      const b = boundsOf(visible.map(([, p]) => p))
      if (b) map.current.fitBounds(b, { padding: 50, maxZoom: 13, duration: 600 })
    }
  }, [ready, visible, active])

  useEffect(() => { if (ready) map.current.setFilter('sel', ['==', ['get', 'k'], sel || '']) }, [ready, sel])

  useEffect(() => {
    if (!ready) return
    map.current.getSource('branches').setData(!branches || !p ? EMPTY : {
      type: 'FeatureCollection',
      features: siblings.map((q) => ({ type: 'Feature', geometry: { type: 'LineString', coordinates: [[p[3], p[2]], [q[3], q[2]]] }, properties: {} })),
    })
  }, [ready, branches, p, siblings])

  const fit = () => {
    const b = boundsOf(visible.map(([, p]) => p)) || countryBounds
    if (b) map.current.fitBounds(b, { padding: 50, maxZoom: 13 })
  }

  const counts = (onlyNew ? live?.newBySource : live?.bySource) || {}
  const chips = SOURCE_ORDER.filter((s) => run.sources.includes(s) && !ENRICH.includes(s))
  const unmapped = (live?.total || 0) - (live?.mapped || 0)

  return (
    <div className="card rise">
      <div className="card__head">
        <div>
          <div className="card__title"><Icon name="pin" size={17} />الخريطة المباشرة</div>
          <div className="card__sub">
            {n(visible.length)} سجل على الخريطة{unmapped > 0 && ` · ${n(unmapped)} بلا موقع (مثل سجلات الشركات المسجّلة)`}
          </div>
        </div>
        {chips.length > 1 && (
          <div className="chips" style={{ margin: 0 }}>
            {[['', (onlyNew ? live?.new : live?.total) || 0, 'الكل'], ...chips.map((s) => [s, counts[s] || 0, srcName(s)])].map(([v, c, l]) => (
              <button key={l} type="button" className={`chip${src === v ? ' on' : ''}`} onClick={() => { setSrc(v); setSel(null) }}>
                {l}<span className="count">{n(c)}</span>
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="map-tools">
        <label className="map-tools__item"><Toggle on={branches} onChange={setBranches} label="إظهار الفروع" />إظهار الفروع</label>
        <label className="map-tools__item">
          <Toggle on={onlyNew} onChange={(v) => { setOnlyNew(v); setSel(null) }} label="الجديد فقط" />الجديد فقط
          <span className="muted">لم يظهر في عمليات سابقة · <span className="num">{n(live?.new || 0)}</span></span>
        </label>
      </div>
      <div className="map" ref={wrap}>
        <div className="map__canvas" ref={box} />
        <button className="map__fit" onClick={fit} title="عرض كل السجلات" aria-label="عرض كل السجلات"><Icon name="globe" size={16} /></button>
        {p && (
          <div className="map__card">
            <div className="map__card-top">
              <div style={{ minWidth: 0 }}>
                <div className="map__card-name">{p[4] || '—'}</div>
                <div className="map__card-sub">{sectorAr(p[5] || 'Unclassified')}{p[6] ? ` · ${p[6]}` : ''}</div>
              </div>
              <button className="btn btn--ghost btn--sm" onClick={() => setSel(null)} aria-label="إغلاق"><Icon name="x" size={13} /></button>
            </div>
            <div className="map__card-tags">
              <span className="pill">{srcName(p[1])}</span>
              {p[10] != null && <span className={`pill${p[10] ? ' pill--new' : ''}`}>{p[10] ? 'جديد' : 'في عملية سابقة'}</span>}
              <span className={`pill${p[8] ? ' pill--done' : ''}`}><Icon name="phone" size={12} />{p[8] ? 'هاتف' : 'بلا هاتف'}</span>
              <span className={`pill${p[9] ? ' pill--done' : ''}`}><Icon name="mail" size={12} />{p[9] ? 'بريد' : 'بلا بريد'}</span>
            </div>
            {siblings.length > 0 && (
              <div className="map__card-branches">
                <Icon name="split" size={14} /><b className="num">{n(siblings.length + 1)}</b> فروع بهذا الاسم على الخريطة
                {!branches && <button className="link" onClick={() => setBranches(true)}>أظهرها</button>}
              </div>
            )}
            <div className="map__card-foot">
              <span>أُضيف {ago(p[0])}</span>
              <a className="link" href={`https://www.google.com/maps?q=${p[2]},${p[3]}`} target="_blank" rel="noreferrer">خرائط Google ↗</a>
            </div>
          </div>
        )}
        <div className="map__legend">
          <span><i className="dot" />سجل</span>
          {active && <span><i className="dot dot--new" />وصل خلال آخر دقيقة</span>}
          {branches && siblings.length > 0 && <span><i className="dash" />فروع المحدد</span>}
          <span className="muted">{active ? 'تتحدّث كل 3 ثوانٍ' : 'كل ما جُمع'}</span>
        </div>
        {live && !live.total && (
          <div className="map__empty">{active ? 'تظهر السجلات هنا لحظة وصولها…' : 'لا توجد بيانات مباشرة لهذه العملية (بدأت قبل إضافة الخريطة).'}</div>
        )}
      </div>
    </div>
  )
}

// ================================================================ activity

// The same place arriving several times in a row (a chain's branches) shows once, with how many.
function grouped(recent) {
  const out = []
  for (const r of recent) {
    const g = out.find((x) => x.s === r.s && x.n === r.n)
    if (g) g.count += 1
    else out.push({ ...r, count: 1, kind: 'record' })
  }
  return out
}

export function Activity({ live }) {
  const items = [
    ...grouped(live?.recent || []),
    ...(live?.milestones || []).map((e) => ({ ...e, kind: 'step' })),
  ].sort((a, b) => b.t - a.t).slice(0, 8)
  return (
    <div className="card rise">
      <div className="card__head">
        <div><div className="card__title"><Icon name="bolt" size={17} />النشاط الأخير</div><div className="card__sub">آخر ما أضافه الجمع</div></div>
      </div>
      <div className="feed">
        {items.map((x, i) => x.kind === 'record' ? (
          <div key={`r${x.t}${i}`} className="feed__item">
            <span className="feed__ico"><Icon name={x.em ? 'mail' : x.ph ? 'phone' : 'pin'} size={15} /></span>
            <div className="feed__main">
              <div className="feed__text">أُضيف <b>{x.n || '—'}</b>{x.count > 1 && <span className="mono muted"> ×{x.count}</span>} من {srcName(x.s)}</div>
              <div className="feed__meta">
                {(x.sub || x.sec) && <span className="feed__tag">{x.sub || sectorAr(x.sec)}</span>}
                {x.city && <span>{x.city}</span>}<span>{ago(x.t)}</span>
              </div>
            </div>
          </div>
        ) : (
          <div key={`s${x.t}${i}`} className="feed__item">
            <span className="feed__ico feed__ico--ok"><Icon name="check" size={15} stroke={2.4} /></span>
            <div className="feed__main">
              <div className="feed__text">{x.msg}</div>
              <div className="feed__meta"><span>{ago(x.t)}</span></div>
            </div>
          </div>
        ))}
        {!items.length && <div className="empty" style={{ padding: '28px 12px' }}><Icon name="bolt" size={24} />يظهر هنا كل ما يُضاف</div>}
      </div>
    </div>
  )
}

// ================================================================ speed

function useWidth() {
  const ref = useRef()
  const [w, setW] = useState(600)
  useEffect(() => {
    const o = new ResizeObserver(([e]) => setW(Math.max(240, Math.round(e.contentRect.width))))
    o.observe(ref.current)
    return () => o.disconnect()
  }, [])
  return [ref, w]
}

const compact = (v) => (v >= 1000 ? `${+(v / 1000).toFixed(v >= 10000 ? 0 : 1)}K` : String(Math.round(v)))
const hhmm = (t) => new Date(t * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
const nice = (v) => { const p = 10 ** Math.floor(Math.log10(Math.max(v, 1))); return [1, 2, 2.5, 5, 10].map((k) => k * p).find((x) => x >= v) }

// Records per minute from the run's start to now: one series, line over a light wash, a crosshair that snaps to the minute.
export function Speed({ run, live, now }) {
  const [ref, W] = useWidth()
  const [hover, setHover] = useState(null)
  const H = 220, L = 40, R = 16, T = 14, B = 26
  const bins = useMemo(() => {
    if (!run.startedAt) return []
    const by = new Map((live?.perMinute || []).map(([t, c]) => [t, c]))
    const a = Math.floor(run.startedAt / 60) * 60, z = Math.floor((run.finishedAt || now) / 60) * 60
    const out = []
    for (let t = a; t <= z; t += 60) out.push([t, by.get(t) || 0])
    // past three hours, one point per k minutes (their average per minute) keeps the line readable
    const k = Math.ceil(out.length / 180)
    if (k <= 1) return out
    const g = []
    for (let i = 0; i < out.length; i += k) { const s = out.slice(i, i + k); g.push([s[0][0], s.reduce((x, y) => x + y[1], 0) / s.length]) }
    return g
  }, [live, run.startedAt, run.finishedAt, Math.floor(now / 30)])
  const max = nice(Math.max(4, ...bins.map((b) => b[1])))
  const x = (i) => L + (bins.length > 1 ? (i * (W - L - R)) / (bins.length - 1) : (W - L - R) / 2)
  const y = (v) => T + (H - T - B) * (1 - v / max)
  const line = bins.map((b, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(b[1]).toFixed(1)}`).join('')
  const area = bins.length ? `${line}L${x(bins.length - 1)},${y(0)}L${x(0)},${y(0)}Z` : ''
  const last = bins[bins.length - 1]
  const peak = bins.reduce((m, b) => Math.max(m, b[1]), 0)
  const move = (e) => {
    const r = e.currentTarget.getBoundingClientRect()
    const i = Math.round(((e.clientX - r.left - L) / (W - L - R)) * (bins.length - 1))
    setHover(bins[i] ? i : null)
  }
  const ticks = [...new Set([0, Math.floor((bins.length - 1) / 2), Math.max(0, bins.length - 1)])]
  return (
    <div className="card rise">
      <div className="card__head">
        <div><div className="card__title"><Icon name="clock" size={17} />سرعة الجمع</div><div className="card__sub">سجلات في الدقيقة منذ البداية</div></div>
        <div className="speed__stats">
          <span>{isActive(run) ? 'الآن' : 'آخر دقيقة'} <b className="num">{n(Math.round(last?.[1] || 0))}</b></span>
          <span>الذروة <b className="num">{n(Math.round(peak))}</b></span>
        </div>
      </div>
      <div ref={ref} className="speed" onPointerMove={move} onPointerLeave={() => setHover(null)}>
        <svg width={W} height={H} role="img" aria-label="سجلات في الدقيقة">
          {[0, max / 2, max].map((v) => (
            <g key={v}>
              <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} className="speed__grid" />
              <text x={L - 8} y={y(v) + 4} textAnchor="end" className="speed__tick">{compact(v)}</text>
            </g>
          ))}
          {ticks.map((i) => bins[i] && (
            <text key={i} x={x(i)} y={H - 6} textAnchor={i === 0 ? 'start' : i === bins.length - 1 ? 'end' : 'middle'} className="speed__tick">{hhmm(bins[i][0])}</text>
          ))}
          <path d={area} className="speed__area" />
          <path d={line} className="speed__line" />
          {last && <circle cx={x(bins.length - 1)} cy={y(last[1])} r="4" className="speed__dot" />}
          {hover != null && (
            <g>
              <line x1={x(hover)} x2={x(hover)} y1={T} y2={y(0)} className="speed__cross" />
              <circle cx={x(hover)} cy={y(bins[hover][1])} r="4" className="speed__dot" />
            </g>
          )}
        </svg>
        {hover != null && (
          <div className="speed__tip" style={{ left: Math.min(Math.max(x(hover), 70), W - 70) }}>
            <b className="num">{n(Math.round(bins[hover][1]))}</b> سجل/دقيقة<span>{hhmm(bins[hover][0])}</span>
          </div>
        )}
      </div>
    </div>
  )
}

// ================================================================ sectors

// Records by sector so far: one hue, longest first, the value at each bar's tip; past eight, the rest fold into "other".
export function SectorBars({ live }) {
  const by = live?.bySector || {}
  const all = Object.entries(by).filter(([k]) => k !== 'Unclassified').sort((a, b) => b[1] - a[1])
  const rest = all.slice(8).reduce((a, [, v]) => a + v, 0)
  const rows = [...all.slice(0, 8), ...(rest ? [['__other', rest]] : []), ...(by.Unclassified ? [['Unclassified', by.Unclassified]] : [])]
  const max = Math.max(1, ...rows.map((r) => r[1]))
  const total = live?.total || 0
  return (
    <div className="card rise">
      <div className="card__head">
        <div><div className="card__title"><Icon name="grid" size={17} />السجلات حسب النشاط</div><div className="card__sub">ما جُمع حتى الآن، قبل الدمج</div></div>
      </div>
      <div className="sbars">
        {rows.map(([k, v]) => (
          <div key={k} className="sbar" title={`${k === '__other' ? 'قطاعات أخرى' : sectorAr(k)}: ${n(v)} (${pct(v, total)})`}>
            <span className="sbar__label">{k === '__other' ? `${all.length - 8} قطاعات أخرى` : sectorAr(k)}</span>
            <span className="sbar__track"><i style={{ width: `${(100 * v) / max}%` }} /></span>
            <span className="sbar__value num">{n(v)}<small>{pct(v, total)}</small></span>
          </div>
        ))}
        {!rows.length && <div className="empty" style={{ padding: '28px 12px' }}><Icon name="grid" size={24} />تظهر القطاعات مع أول السجلات</div>}
      </div>
    </div>
  )
}
