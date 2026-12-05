import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import {
  Check, Head, Icon, PRESET_AR, REGION_AR, SOURCE_STYLE, Search, Seg, Toggle, api, flag, n, sectorAr, useMeta, useToast,
} from '../ui.jsx'

const SECTOR_ABBR = {
  'Real Estate & Construction': 'RE', 'Food & Beverage': 'FB', Healthcare: 'HC', Retail: 'RT',
  'Business & Professional Services': 'BS', Education: 'ED', Automotive: 'AU', 'Beauty & Wellness': 'BW',
  'Government & Public Sector': 'GV', 'Hospitality & Tourism': 'HT', 'Leisure, Sports & Events': 'LE',
  'Non-profit & Religious': 'NP', 'Industrial & Manufacturing': 'IN', 'Banking & Finance': 'BF',
  'Transport & Logistics': 'TL', Agriculture: 'AG', 'Energy, Water & Environment': 'EN',
  'HVAC & Electromechanical': 'HV', 'Wholesale & Trade': 'WH', 'Technology & Telecom': 'TC', Unclassified: '··',
}

const SOURCE_INFO = {
  overture: 'أماكن من Meta وMicrosoft وFoursquare وBrightQuery وAllThePlaces وغيرها، تُقرأ مباشرة من إصدار Overture على S3 عبر DuckDB.',
  osm: 'المحلات والمكاتب والمرافق التي لها اسم ووسيلة تواصل، عبر Overpass API.',
  wikidata: 'الشركات مع موقعها وهاتفها وبريدها ورمز LEI، عبر استعلام SPARQL.',
  gleif: 'الكيانات القانونية النشطة بأسمائها وعناوينها المسجلة، وتُدمج مع المصادر الأخرى بالاسم.',
  fsq: 'أكثر من 100 مليون مكان مع الهاتف والموقع والبريد والحسابات الاجتماعية، عبر Hugging Face.',
  atp: 'فروع أكثر من 5,700 علامة تجارية من مواقعها الرسمية، تُنزَّل مرة واحدة لكل الدول.',
  google: 'أغنى مصدر للهواتف والمواقع خصوصًا في الدول العربية، عبر Google Places API.',
  gmaps: 'كل نتائج خرائط Google بلا حد الـ60 نتيجة مع الهاتف والبريد والحسابات الاجتماعية، عبر Apify.',
  here: 'أنشطة خرائط HERE مع الهاتف والجوال والبريد والموقع، في أكثف مناطق الدولة.',
  tomtom: 'نقاط الاهتمام في خرائط TomTom مع الهاتف والموقع والعنوان، في أكثف مناطق الدولة.',
  companies_house: 'كل الشركات النشطة في المملكة المتحدة بالاسم القانوني والعنوان ونشاط SIC.',
  facebook: 'يُكمل البريد والهاتف للعملاء الذين لهم صفحة فيسبوك، عبر Apify.',
  web: 'يقرأ مواقع العملاء ليأخذ البريد والهاتف والحسابات الاجتماعية المنشورة.',
}
const BADGE = {
  overture: 'مجاني', osm: 'مجاني', wikidata: 'مجاني', gleif: 'مجاني', atp: 'مجاني',
  fsq: 'رمز مجاني', google: 'مدفوع', companies_house: 'المملكة المتحدة', web: 'إثراء',
  gmaps: 'مدفوع', here: 'مفتاح مجاني', tomtom: 'مفتاح مجاني', facebook: 'مدفوع'
}
const KEYS = 'lc-source-keys'
const savedKeys = () => { try { return JSON.parse(localStorage.getItem(KEYS)) || {} } catch { return {} } }
// one spelling of alef / ta marbuta / ya, so «اسنان» finds «الأسنان»
const arFold = (s) => s.replace(/[أإآ]/g, 'ا').replace(/ة/g, 'ه').replace(/ى/g, 'ي')
const CONTACT_AR = { phone_or_email: 'هاتف أو بريد', phone: 'هاتف', email: 'بريد إلكتروني', any: 'أي وسيلة تواصل', none: 'بدون شرط' }

export default function NewRun() {
  const meta = useMeta()
  const go = useNavigate()
  const toast = useToast()
  const [picked, setPicked] = useState(() => new Set(['BH']))
  const [open, setOpen] = useState(() => new Set(['Arab World']))
  const [q, setQ] = useState('')
  const [sectors, setSectors] = useState(() => new Set())
  const [kw, setKw] = useState('')
  const [keywords, setKeywords] = useState([])
  const [groups, setGroups] = useState(null)
  useEffect(() => {   // loads once; a failed load retries every 3 s, as /meta does
    let stop = false, t
    const load = () => api.get('/activities').then((g) => { if (!stop) setGroups(g) }).catch(() => { if (!stop) t = setTimeout(load, 3000) })
    load()
    return () => { stop = true; clearTimeout(t) }
  }, [])
  const [acts, setActs] = useState(() => new Set())
  const [aq, setAq] = useState('')
  const [aopen, setAopen] = useState(() => new Set())
  const actName = useMemo(() => Object.fromEntries((groups || []).flatMap((g) => g.items.map((a) => [a.id, a.ar]))), [groups])
  const [src, setSrcState] = useState(() => {
    const k = savedKeys()
    return {
      overture: { enabled: true, minConfidence: 0.5, release: '' },
      osm: { enabled: true, method: 'geofabrik' },
      fsq: { enabled: !!k.fsq, token: k.fsq || '' },
      atp: { enabled: true },
      google: { enabled: false, apiKey: k.google || '', maxRequests: 300, cities: 10 },
      gmaps: { enabled: false, token: k.apify || '', maxPlaces: 5000, cities: 10, contacts: true, language: 'en', maxUsd: 20 },
      here: { enabled: !!k.here, apiKey: k.here || '', maxRequests: 1000, cells: 200 },
      tomtom: { enabled: !!k.tomtom, apiKey: k.tomtom || '', maxRequests: 2000, cells: 200 },
      wikidata: { enabled: true },
      gleif: { enabled: true, maxPerCountry: 5000 },
      companies_house: { enabled: false, maxRows: 50000 },
      web: { enabled: true, maxSites: 3000 },
      facebook: { enabled: false, token: k.apify || '', maxPages: 2000, maxUsd: 10 },
    }
  })
  const setSrc = (next) => {
    setSrcState(next)
    const keys = { fsq: next.fsq.token, google: next.google.apiKey, apify: next.gmaps.token, here: next.here.apiKey, tomtom: next.tomtom.apiKey }
    try { localStorage.setItem(KEYS, JSON.stringify(keys)) } catch { /* private mode */ }
  }
  const [contact, setContact] = useState('phone_or_email')
  const [closed, setClosed] = useState(true)
  const [cap, setCap] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)

  const byRegion = useMemo(() => {
    const g = {}
    for (const c of meta?.countries || []) (g[c.region] ||= []).push(c)
    for (const k in g) g[k].sort((a, b) => (a.ar || a.name).localeCompare(b.ar || b.name, 'ar'))
    return g
  }, [meta])
  const C = useMemo(() => Object.fromEntries((meta?.countries || []).map((c) => [c.code, c])), [meta])

  if (!meta) return <div className="empty">جارٍ تحميل الدول…</div>

  const ql = q.trim().toLowerCase()
  const match = (c) => !ql || c.name.toLowerCase().includes(ql) || c.code.toLowerCase() === ql || (c.ar || '').includes(q.trim())
  const toggle = (set, setter, v) => { const s = new Set(set); s.has(v) ? s.delete(v) : s.add(v); setter(s) }
  const setActsMany = (ids, on) => { const s = new Set(acts); ids.forEach((i) => (on ? s.add(i) : s.delete(i))); setActs(s) }
  const aql = arFold(aq.trim())
  const setMany = (codes, on) => { const s = new Set(picked); codes.forEach((c) => (on ? s.add(c) : s.delete(c))); setPicked(s) }
  const enabled = Object.entries(src).filter(([, v]) => v.enabled).map(([k]) => k)
  const pop = [...picked].reduce((a, c) => a + (C[c]?.population || 0), 0)
  const arName = (c) => C[c]?.ar || C[c]?.name || c

  const addKw = () => {
    const v = kw.trim()
    if (v && !keywords.includes(v)) setKeywords([...keywords, v])
    setKw('')
  }

  const start = async () => {
    setBusy(true)
    try {
      const { id } = await api.post('/runs', {
        name, countries: [...picked], sectors: [...sectors], keywords, activities: [...acts], requireContact: contact, excludeClosed: closed,
        maxPerCountry: Number(cap) || 0,
        sources: { ...src, overture: { ...src.overture, release: src.overture.release || meta.releases[0] } },
      })
      toast('بدأت عملية الجمع')
      go(`/runs/${id}`)
    } catch (e) {
      toast(e.message, 'error')
      setBusy(false)
    }
  }

  return (
    <>
      <Head label="جمع بيانات جديد" title={<>اختر <em>أين</em> و<em>ماذا</em> و<em>من أي مصدر</em></>}
        text="تعمل المصادر بالتوازي، وتظهر كل دولة بتقدمها المباشر. تُدمج النتائج من كل المصادر وتُزال المكررات وتُقيَّم من A إلى D وتُكتب في ملف CSV." />
      <div className="builder">
        <div className="grid">
          {/* ------------------------------------------------ countries */}
          <section className="card rise">
            <div className="card__head">
              <div className="card__title"><span className="card__step">1</span>الدول</div>
              <div className="card__sub">تم اختيار {picked.size} من {meta.countries.length}</div>
            </div>
            <div className="presets">
              {Object.entries(meta.presets).map(([k, codes]) => {
                const on = codes.every((c) => picked.has(c))
                return (
                  <button key={k} className={`chip${on ? ' on' : ''}`} onClick={() => setPicked(new Set(on ? [] : codes))}>
                    {PRESET_AR[k] || k}<span className="count">{codes.length}</span>
                  </button>
                )
              })}
              <button className={`chip${picked.size === meta.countries.length ? ' on' : ''}`}
                onClick={() => setPicked(new Set(picked.size === meta.countries.length ? [] : meta.countries.map((c) => c.code)))}>
                كل الدول<span className="count">{meta.countries.length}</span>
              </button>
              {picked.size > 0 && <button className="chip" onClick={() => setPicked(new Set())}><Icon name="x" size={13} />مسح</button>}
            </div>
            <div className="country-tools">
              <Search value={q} onChange={setQ} placeholder="ابحث عن دولة (بالعربية أو الإنجليزية أو الرمز)…" />
            </div>
            {meta.regions.map((region) => {
              const list = (byRegion[region] || []).filter(match)
              if (!list.length) return null
              const all = byRegion[region] || []
              const on = all.filter((c) => picked.has(c.code)).length
              const isOpen = open.has(region) || !!ql
              return (
                <div key={region} className={`region${isOpen ? ' open' : ''}`}>
                  <div className="region__head" onClick={() => toggle(open, setOpen, region)}>
                    <span className="region__caret"><Icon name="chevron" size={16} /></span>
                    <span onClick={(e) => { e.stopPropagation(); setMany(all.map((c) => c.code), on < all.length) }}>
                      <Check on={on === all.length} part={on > 0 && on < all.length} />
                    </span>
                    <span className="region__name">{REGION_AR[region] || region}</span>
                    <span className="region__count">{on}/{all.length}</span>
                  </div>
                  {isOpen && (
                    <div className="region__body">
                      {list.map((c) => (
                        <div key={c.code} className="cty" onClick={() => toggle(picked, setPicked, c.code)} title={c.name}>
                          <Check on={picked.has(c.code)} />
                          <span className="flag">{flag(c.code)}</span>
                          <span>{c.ar || c.name}</span>
                          <span className="code">{c.code}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )
            })}
          </section>

          {/* ------------------------------------------------ categories */}
          <section className="card rise">
            <div className="card__head">
              <div className="card__title"><span className="card__step">2</span>القطاعات</div>
              <button className={`chip${sectors.size === 0 ? ' on' : ''}`} onClick={() => setSectors(new Set())}>كل القطاعات</button>
            </div>
            <div className="sectors">
              {meta.sectors.map((s) => (
                <button key={s} className={`sector${sectors.has(s) ? ' on' : ''}`} onClick={() => toggle(sectors, setSectors, s)} title={s}>
                  <span className="sector__icon mono">{SECTOR_ABBR[s]}</span>{sectorAr(s)}
                </button>
              ))}
            </div>
            <div className="field" style={{ marginTop: 18 }}>
              كلمات مفتاحية (اختياري): يُبقي فقط الأسماء أو التصنيفات التي تحتوي إحداها، مثل: hotel، clinic، مطعم
              <div className="field__row">
                <input className="input" style={{ flex: 1 }} value={kw} onChange={(e) => setKw(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), addKw())} placeholder="اكتب كلمة واضغط Enter" />
                <button className="btn btn--ghost" onClick={addKw}>إضافة</button>
              </div>
              {keywords.length > 0 && (
                <div className="tags">
                  {keywords.map((k) => (
                    <span key={k} className="tag">{k}<button onClick={() => setKeywords(keywords.filter((x) => x !== k))}><Icon name="x" size={13} /></button></span>
                  ))}
                </div>
              )}
            </div>
            <div className="field" style={{ marginTop: 18 }}>
              أنشطة (اختياري): يُبقي فقط الأسماء أو التصنيفات التي تطابق أحد الأنشطة المختارة أو إحدى الكلمات المفتاحية، مثل: عيادات الأسنان
              <div className="country-tools" style={{ marginBottom: 0 }}>
                <Search value={aq} onChange={setAq} placeholder="ابحث عن نشاط…" />
                {acts.size > 0 && <button className="chip" onClick={() => setActs(new Set())}><Icon name="x" size={13} />مسح</button>}
              </div>
            </div>
            {!groups ? <div className="empty">جارٍ تحميل الأنشطة…</div> : (
              <div style={{ maxHeight: 520, overflowY: 'auto', marginTop: 10 }}>
                {groups.map((g) => {
                  const list = !aql || arFold(g.ar).includes(aql) ? g.items : g.items.filter((a) => arFold(a.ar).includes(aql))
                  if (!list.length) return null
                  const on = g.items.filter((a) => acts.has(a.id)).length
                  const isOpen = aopen.has(g.id) || !!aql
                  return (
                    <div key={g.id} className={`region${isOpen ? ' open' : ''}`}>
                      <div className="region__head" onClick={() => toggle(aopen, setAopen, g.id)}>
                        <span className="region__caret"><Icon name="chevron" size={16} /></span>
                        <span onClick={(e) => { e.stopPropagation(); setActsMany(g.items.map((a) => a.id), on < g.items.length) }}>
                          <Check on={on === g.items.length} part={on > 0 && on < g.items.length} />
                        </span>
                        <span className="region__name">{g.ar}</span>
                        <span className="region__count">{on}/{g.items.length}</span>
                      </div>
                      {isOpen && (
                        <div className="region__body" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))' }}>
                          {list.map((a) => (
                            <div key={a.id} className="cty" onClick={() => toggle(acts, setActs, a.id)} title={a.ar}>
                              <Check on={acts.has(a.id)} />
                              <span>{a.ar}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
            {acts.size > 0 && (
              <div className="tags" style={{ marginTop: 12, maxHeight: 280, overflowY: 'auto' }}>
                {[...acts].map((i) => (
                  <span key={i} className="tag">{actName[i]}<button onClick={() => toggle(acts, setActs, i)}><Icon name="x" size={13} /></button></span>
                ))}
              </div>
            )}
          </section>

          {/* ------------------------------------------------ sources */}
          <section className="card rise">
            <div className="card__head">
              <div className="card__title"><span className="card__step">3</span>المصادر</div>
              <div className="card__sub">{enabled.length} من {Object.keys(src).length} مفعّلة</div>
            </div>
            <div className="sources">
              {Object.entries(SOURCE_STYLE).map(([k, s]) => {
                const v = src[k]
                const set = (patch) => setSrc({ ...src, [k]: { ...v, ...patch } })
                // one Apify token serves Google Maps and the Facebook pages
                const setApify = (token) => setSrc({ ...src, gmaps: { ...src.gmaps, token }, facebook: { ...src.facebook, token } })
                return (
                  <div key={k} className={`source${v.enabled ? ' on' : ''}`}>
                    <div className="source__top">
                      <div className="source__logo" style={{ background: s.color }}>{s.short}</div>
                      <div style={{ flex: 1 }}>
                        <div className="source__name">{s.name} <span className={`pill${BADGE[k] === 'مدفوع' ? ' pill--partial' : BADGE[k] === 'مجاني' ? ' pill--done' : ''}`} style={{ height: 20, fontSize: 10.5, marginInlineStart: 4 }}>{BADGE[k]}</span></div>
                        <div className="source__desc source__desc--clamp" title={SOURCE_INFO[k]}>{SOURCE_INFO[k]}</div>
                      </div>
                      <Toggle on={v.enabled} onChange={(on) => set({ enabled: on })} label={s.name} />
                    </div>
                    {v.enabled && k === 'overture' && (
                      <div className="source__fields">
                        <label className="field">الإصدار
                          <select className="select" value={v.release || meta.releases[0]} onChange={(e) => set({ release: e.target.value })}>
                            {meta.releases.map((r, i) => <option key={r} value={r}>{r}{i === 0 ? ' (الأحدث)' : ''}</option>)}
                          </select>
                        </label>
                        <label className="field">الحد الأدنى للثقة: <b className="num" style={{ color: 'var(--ink)' }}>{v.minConfidence.toFixed(2)}</b>
                          <div className="field__row">
                            <input type="range" min="0" max="0.95" step="0.05" value={v.minConfidence} onChange={(e) => set({ minConfidence: Number(e.target.value) })} />
                          </div>
                        </label>
                      </div>
                    )}
                    {v.enabled && k === 'osm' && (
                      <div className="source__fields">
                        <div className="field">طريقة الجلب
                          <Seg value={v.method} onChange={(m) => set({ method: m })} options={[['geofabrik', 'ملف الدولة كاملًا (Geofabrik)'], ['overpass', 'Overpass API']]} />
                          <span>Geofabrik أكمل وأكثر ثباتًا (تنزيل ملف الدولة مرة واحدة)؛ Overpass أسرع للدول الصغيرة لكن خوادمه كثيرًا ما تكون مشغولة.</span>
                        </div>
                      </div>
                    )}
                    {v.enabled && k === 'fsq' && (
                      <div className="source__fields">
                        <label className="field">رمز Hugging Face (يُحفظ في هذا المتصفح فقط)
                          <input className="input ltr" type="password" value={v.token} placeholder="hf_…" onChange={(e) => set({ token: e.target.value })} />
                          <span>أنشئه من huggingface.co/settings/tokens واقبل الشروط في صفحة foursquare/fsq-os-places.</span>
                        </label>
                      </div>
                    )}
                    {v.enabled && k === 'google' && (
                      <div className="source__fields">
                        <label className="field">مفتاح Google Maps API (يُحفظ في هذا المتصفح فقط)
                          <input className="input ltr" type="password" value={v.apiKey} placeholder="AIza…" onChange={(e) => set({ apiKey: e.target.value })} />
                        </label>
                        <div className="field__row">
                          <label className="field" style={{ flex: 1 }}>أقصى عدد طلبات لكل دولة
                            <input className="input" type="number" min="1" value={v.maxRequests} onChange={(e) => set({ maxRequests: Number(e.target.value) })} />
                          </label>
                          <label className="field" style={{ flex: 1 }}>عدد المدن
                            <input className="input" type="number" min="1" max="100" value={v.cities} onChange={(e) => set({ cities: Number(e.target.value) })} />
                          </label>
                        </div>
                        <span className="field">التكلفة التقريبية: {n(v.maxRequests * picked.size)} طلب ≈ ${(v.maxRequests * picked.size * 0.035).toFixed(0)} كحد أقصى</span>
                      </div>
                    )}
                    {v.enabled && (k === 'gmaps' || k === 'facebook') && (
                      <div className="source__fields">
                        <label className="field">رمز Apify (مشترك بين خرائط Google وفيسبوك، يُحفظ في هذا المتصفح فقط)
                          <input className="input ltr" type="password" value={v.token} placeholder="apify_api_…" onChange={(e) => setApify(e.target.value)} />
                          <span>من console.apify.com/settings/integrations. الحد الأقصى للتكلفة يوقف التشغيل عنده ويُبقي ما جُمع.</span>
                        </label>
                        {k === 'gmaps' ? (
                          <>
                            <div className="field__row">
                              <label className="field" style={{ flex: 1 }}>أقصى عدد أماكن لكل دولة
                                <input className="input" type="number" min="100" step="1000" value={v.maxPlaces} onChange={(e) => set({ maxPlaces: Number(e.target.value) })} />
                              </label>
                              <label className="field" style={{ flex: 1 }}>عدد المدن
                                <input className="input" type="number" min="1" max="100" value={v.cities} onChange={(e) => set({ cities: Number(e.target.value) })} />
                              </label>
                              <label className="field" style={{ flex: 1 }}>أقصى تكلفة لكل دولة ($)
                                <input className="input" type="number" min="0" value={v.maxUsd} onChange={(e) => set({ maxUsd: Number(e.target.value) })} />
                              </label>
                            </div>
                            <div className="field__row">
                              <label className="field" style={{ flex: 1 }}>لغة النتائج
                                <Seg value={v.language} onChange={(language) => set({ language })} options={[['en', 'English'], ['ar', 'العربية']]} />
                              </label>
                              <div className="field" style={{ flex: 1 }}>بيانات التواصل (بريد وحسابات من موقع كل نشاط)
                                <div className="field__row"><Toggle on={v.contacts} onChange={(contacts) => set({ contacts })} label="بيانات التواصل" /></div>
                              </div>
                            </div>
                            <span className="field">التكلفة التقريبية: حتى {n(v.maxPlaces * picked.size)} مكان ≈ ${(v.maxPlaces * picked.size * (v.contacts ? 4 : 2) / 1000).toFixed(0)}، وبحد أقصى ${n(v.maxUsd * picked.size)}</span>
                          </>
                        ) : (
                          <div className="field__row">
                            <label className="field" style={{ flex: 1 }}>أقصى عدد صفحات في العملية (المقروءة سابقًا لا تُحسب)
                              <input className="input" type="number" min="0" step="500" value={v.maxPages} onChange={(e) => set({ maxPages: Number(e.target.value) })} />
                            </label>
                            <label className="field" style={{ flex: 1 }}>أقصى تكلفة لكل دولة ($)
                              <input className="input" type="number" min="0" value={v.maxUsd} onChange={(e) => set({ maxUsd: Number(e.target.value) })} />
                            </label>
                          </div>
                        )}
                      </div>
                    )}
                    {v.enabled && (k === 'here' || k === 'tomtom') && (
                      <div className="source__fields">
                        <label className="field">مفتاح {s.name} API (يُحفظ في هذا المتصفح فقط)
                          <input className="input ltr" type="password" value={v.apiKey} onChange={(e) => set({ apiKey: e.target.value })} />
                          <span>{k === 'here' ? 'من platform.here.com ← Access Manager ← API Keys.' : 'من developer.tomtom.com ← Dashboard ← Keys.'}</span>
                        </label>
                        <div className="field__row">
                          <label className="field" style={{ flex: 1 }}>أقصى عدد طلبات لكل دولة
                            <input className="input" type="number" min="1" step="100" value={v.maxRequests} onChange={(e) => set({ maxRequests: Number(e.target.value) })} />
                          </label>
                          <label className="field" style={{ flex: 1 }}>عدد المناطق المبدئية
                            <input className="input" type="number" min="1" max="2000" value={v.cells} onChange={(e) => set({ cells: Number(e.target.value) })} />
                          </label>
                        </div>
                        <span className="field">{n(v.maxRequests * picked.size)} طلب كحد أقصى · حتى 100 نشاط لكل طلب. {k === 'tomtom' ? 'الحصة المجانية 2,500 طلب يوميًا.' : 'راجع حصتك المجانية الشهرية في لوحة HERE.'}</span>
                      </div>
                    )}
                    {v.enabled && k === 'companies_house' && (
                      <div className="source__fields">
                        <label className="field">أقصى عدد شركات (0 = الكل، أكثر من 5 ملايين)
                          <input className="input" type="number" min="0" step="10000" value={v.maxRows} onChange={(e) => set({ maxRows: Number(e.target.value) })} />
                        </label>
                        {!picked.has('GB') && <span className="field" style={{ color: 'var(--warn)' }}>يعمل فقط عند اختيار المملكة المتحدة.</span>}
                      </div>
                    )}
                    {v.enabled && k === 'web' && (
                      <div className="source__fields">
                        <label className="field">أقصى عدد مواقع تُقرأ في العملية (المواقع المقروءة سابقًا لا تُحسب)
                          <input className="input" type="number" min="0" step="500" value={v.maxSites} onChange={(e) => set({ maxSites: Number(e.target.value) })} />
                        </label>
                      </div>
                    )}
                    {v.enabled && k === 'gleif' && (
                      <div className="source__fields">
                        <label className="field">أقصى عدد كيانات لكل دولة (0 = الكل)
                          <input className="input" type="number" min="0" step="1000" value={v.maxPerCountry} onChange={(e) => set({ maxPerCountry: Number(e.target.value) })} />
                        </label>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </section>

          {/* ------------------------------------------------ rules */}
          <section className="card rise">
            <div className="card__head">
              <div className="card__title"><span className="card__step">4</span>الشروط</div>
            </div>
            <div className="rules">
              <div className="field">احتفظ بالعميل فقط إذا كان لديه
                <Seg value={contact} onChange={setContact} options={Object.entries(CONTACT_AR)} />
              </div>
              <div className="field">الأنشطة المغلقة
                <div className="field__row" style={{ color: 'var(--ink)', fontSize: 13 }}>
                  <Toggle on={closed} onChange={setClosed} label="استبعاد المغلق" />استبعاد المغلقة نهائيًا
                </div>
              </div>
              <label className="field">أقصى عدد عملاء لكل دولة (فارغ = بلا حد، الأفضل أولًا)
                <input className="input" type="number" min="0" step="1000" value={cap} placeholder="بلا حد" onChange={(e) => setCap(e.target.value)} />
              </label>
              <label className="field">اسم العملية (للملف)
                <input className="input ltr" style={{ textAlign: 'right' }} value={name} placeholder={`Leads_${picked.size}_Countries_${new Date().toISOString().slice(0, 10)}`} onChange={(e) => setName(e.target.value)} />
              </label>
            </div>
          </section>
        </div>

        {/* ------------------------------------------------ summary */}
        <aside className="summary">
          <div className="card rise">
            <div className="card__title" style={{ marginBottom: 12 }}>الملخص</div>
            <div className="sum-row"><span className="muted">الدول</span><b className="num">{picked.size}</b></div>
            <div className="sum-row"><span className="muted">عدد السكان</span><b className="num">{pop ? `${(pop / 1e6).toFixed(1)}M` : '—'}</b></div>
            <div className="sum-row"><span className="muted">القطاعات</span><b>{sectors.size ? sectors.size : 'الكل'}</b></div>
            <div className="sum-row"><span className="muted">الكلمات المفتاحية</span><b>{keywords.length ? keywords.join('، ') : '—'}</b></div>
            <div className="sum-row"><span className="muted">الأنشطة</span><b className="num">{acts.size ? n(acts.size) : '—'}</b></div>
            <div className="sum-row"><span className="muted">المصادر</span><b className="ltr">{enabled.map((k) => SOURCE_STYLE[k].short).join(' · ') || '—'}</b></div>
            <div className="sum-row"><span className="muted">الخطوات</span><b className="num">{n(picked.size * enabled.length)}</b></div>
            <div className="sum-row"><span className="muted">شرط التواصل</span><b>{CONTACT_AR[contact]}</b></div>
            <button className="btn btn--accent btn--lg" style={{ width: '100%', marginTop: 16 }} disabled={busy || !picked.size || !enabled.length} onClick={start}>
              <Icon name="play" size={16} />{busy ? 'جارٍ البدء…' : 'ابدأ الجمع'}
            </button>
            <p className="muted" style={{ fontSize: 12, marginTop: 12, lineHeight: 1.7 }}>
              الدول الصغيرة تنتهي خلال دقيقة أو دقيقتين. الدول الكبيرة (أمريكا، بريطانيا، ألمانيا، فرنسا، الهند…) تُنزّل مئات الميجابايت من Overture وقد تستغرق 10–30 دقيقة لكل منها. التنزيلات تُحفظ، فإذا توقفت العملية أو فشلت تُستأنف من حيث توقفت.
            </p>
          </div>
          {picked.size > 0 && (
            <div className="card rise" style={{ maxHeight: 280, overflowY: 'auto' }}>
              <div className="card__title" style={{ marginBottom: 10, fontSize: 14 }}>المختارة</div>
              <div className="tags">
                {[...picked].map((c) => (
                  <span key={c} className="tag">{flag(c)} {arName(c)}<button onClick={() => toggle(picked, setPicked, c)}><Icon name="x" size={13} /></button></span>
                ))}
              </div>
            </div>
          )}
        </aside>
      </div>
    </>
  )
}
