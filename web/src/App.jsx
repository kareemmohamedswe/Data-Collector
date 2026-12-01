import { NavLink, Route, Routes } from 'react-router'
import { authCall, Icon, MetaProvider, ToastProvider, useMeta, usePoll } from './ui.jsx'
import Overview from './pages/Overview.jsx'
import NewRun from './pages/NewRun.jsx'
import Runs from './pages/Runs.jsx'
import RunDetail from './pages/RunDetail.jsx'
import Sources from './pages/Sources.jsx'
import { Bell, SearchPalette } from './tools.jsx'

async function signOut() {
  await authCall('POST', '/logout').catch(() => {})
  window.dispatchEvent(new Event('step:signed-out'))
}

function Side({ canSignOut }) {
  const [stats] = usePoll('/stats', 3000)
  const meta = useMeta()
  return (
    <aside className="side">
      <div className="brand">
        <img className="brand__logo" src="/brand/step-wordmark-light.svg" alt="STEP" />
        <div className="brand__sub">محرك بيانات الشركات</div>
      </div>
      <div className="side__tools">
        <SearchPalette />
        <Bell />
      </div>
      <nav className="nav">
        <div className="nav__cap">مساحة العمل</div>
        <NavLink to="/" end><Icon name="grid" />نظرة عامة</NavLink>
        <NavLink to="/new"><Icon name="plus" />جمع بيانات جديد</NavLink>
        <NavLink to="/runs">
          <Icon name="list" />عمليات الجمع
          {stats?.running > 0 && <span className="nav__badge">{stats.running} مباشر</span>}
        </NavLink>
        <div className="nav__cap">مرجع</div>
        <NavLink to="/sources"><Icon name="db" />مصادر البيانات</NavLink>
      </nav>
      <div className="side__foot">
        <div><span className="live-dot" />متصل بالخادم</div>
        <div>إصدار Overture <b className="ltr">{meta?.releases?.[0] || '…'}</b></div>
        <div>{meta ? `${meta.countries.length} دولة · ${meta.sectors.length} قطاعًا` : 'جارٍ التحميل…'}</div>
        {canSignOut && <button type="button" className="side__out" onClick={signOut}><Icon name="logout" size={14} />تسجيل الخروج</button>}
      </div>
    </aside>
  )
}

export default function App({ canSignOut }) {
  return (
    <MetaProvider>
      <ToastProvider>
        <div className="app">
          <Side canSignOut={canSignOut} />
          <main className="main">
            <div className="content">
              <Routes>
                <Route path="/" element={<Overview />} />
                <Route path="/new" element={<NewRun />} />
                <Route path="/runs" element={<Runs />} />
                <Route path="/runs/:id" element={<RunDetail />} />
                <Route path="/sources" element={<Sources />} />
                <Route path="*" element={<Overview />} />
              </Routes>
            </div>
          </main>
        </div>
      </ToastProvider>
    </MetaProvider>
  )
}
