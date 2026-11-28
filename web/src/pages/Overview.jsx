import { Link } from 'react-router'
import { Count, Head, Icon, usePoll } from '../ui.jsx'
import { RunsTable } from './Runs.jsx'

export default function Overview() {
  const [stats] = usePoll('/stats', 2000)
  const [runs] = usePoll('/runs', 2000)
  return (
    <>
      <Head label="نظرة عامة" title={<>اجمع بيانات الشركات من <em>المصادر المفتوحة</em> لأي دولة وأي قطاع</>}>
        <Link to="/new" className="btn btn--primary btn--lg"><Icon name="plus" />جمع بيانات جديد</Link>
      </Head>
      <div className="kpis rise">
        <div className="kpi kpi--dark">
          <div className="kpi__label"><Icon name="layers" size={15} />عملاء جاهزون</div>
          <div className="kpi__value"><Count value={stats?.leads} /></div>
          <div className="kpi__hint" style={{ color: 'rgba(255,255,255,.45)' }}>في العمليات المكتملة</div>
        </div>
        <div className="kpi">
          <div className="kpi__label"><Icon name="bolt" size={15} />سجلات مجمّعة</div>
          <div className="kpi__value"><Count value={stats?.collected} /></div>
          <div className="kpi__hint">خام، قبل الدمج</div>
        </div>
        <div className="kpi">
          <div className="kpi__label"><Icon name="globe" size={15} />دول مغطاة</div>
          <div className="kpi__value"><Count value={stats?.countries} /></div>
          <div className="kpi__hint">من 219 دولة متاحة</div>
        </div>
        <div className="kpi">
          <div className="kpi__label"><Icon name="list" size={15} />عمليات الجمع</div>
          <div className="kpi__value"><Count value={stats?.runs} /></div>
          <div className="kpi__hint">{stats?.running ? `${stats.running} قيد التشغيل الآن` : 'لا شيء قيد التشغيل'}</div>
        </div>
      </div>
      <div className="card rise">
        <div className="card__head">
          <div className="card__title">أحدث العمليات</div>
          <Link to="/runs" className="btn btn--ghost btn--sm">كل العمليات</Link>
        </div>
        <RunsTable runs={runs?.slice(0, 8)} />
      </div>
    </>
  )
}
