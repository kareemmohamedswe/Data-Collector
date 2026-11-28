import { Link, useNavigate } from 'react-router'
import { Bar, Head, Icon, SOURCE_STYLE, StatePill, ago, duration, flag, n, usePoll } from '../ui.jsx'

export function RunsTable({ runs }) {
  const go = useNavigate()
  if (!runs) return <div className="empty">جارٍ التحميل…</div>
  if (!runs.length)
    return (
      <div className="empty">
        <Icon name="layers" size={32} />
        <div>لا توجد عمليات بعد. ابدأ عملية جمع وتابعها مباشرة.</div>
        <Link to="/new" className="btn btn--primary btn--sm"><Icon name="plus" size={15} />جمع بيانات جديد</Link>
      </div>
    )
  return (
    <div className="table-wrap">
      <table className="t">
        <thead>
          <tr><th>العملية</th><th>الدول</th><th>المصادر</th><th>الحالة</th><th>التقدم</th><th className="r">المجمّع</th><th className="r">العملاء</th><th>المدة</th></tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id} className="click" onClick={() => go(`/runs/${r.id}`)}>
              <td><div style={{ fontWeight: 500 }} className="ltr">{r.name}</div><div className="muted" style={{ fontSize: 12 }}>{ago(r.createdAt)}</div></td>
              <td title={r.countries.join(', ')}>
                {r.countries.slice(0, 6).map((c) => <span key={c} className="flag" style={{ marginInlineEnd: 3 }}>{flag(c)}</span>)}
                {r.countries.length > 6 && <span className="mono muted"> +{r.countries.length - 6}</span>}
              </td>
              <td className="mono muted ltr">{r.sources.map((s) => SOURCE_STYLE[s]?.short).join(' · ')}</td>
              <td><StatePill state={r.state} /></td>
              <td style={{ minWidth: 120 }}><Bar value={r.state === 'done' ? 100 : r.progress} running={r.state === 'running'} /></td>
              <td className="r num">{n(r.collected)}</td>
              <td className="r num" style={{ fontWeight: 500 }}>{r.total != null ? n(r.total) : '—'}</td>
              <td className="muted" style={{ fontSize: 12.5, whiteSpace: 'nowrap' }}>{duration((r.finishedAt || Date.now() / 1000) - r.startedAt)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function Runs() {
  const [runs] = usePoll('/runs', 2000)
  return (
    <>
      <Head label="عمليات الجمع" title="كل عمليات الجمع، الجارية والمكتملة"
        text="افتح أي عملية لتتابع كل مصدر وكل دولة وهي تمتلئ، وتتصفح السجلات، وترى التفاصيل وتصدّر الملف.">
        <Link to="/new" className="btn btn--primary"><Icon name="plus" size={16} />جمع بيانات جديد</Link>
      </Head>
      <div className="card rise"><RunsTable runs={runs} /></div>
    </>
  )
}
