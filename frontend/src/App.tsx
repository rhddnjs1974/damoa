import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { Link, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { getMe, getSimilar, getSyncState, logout, startSync, syncProgressText, type Me } from './api/client.ts'
import { SCOPE_LABEL, getProjects, getTerms, type ProjectScope } from './api/client.ts' // 11/26 사이드바 '프로젝트' 묶음
import AuthPage from './pages/AuthPage.tsx'
import CourseDetailPage from './pages/CourseDetailPage.tsx'
import HomePage from './pages/HomePage.tsx'
import NotFoundPage from './pages/NotFoundPage.tsx'
import PortfolioPage from './pages/PortfolioPage.tsx'
import ProjectPage from './pages/ProjectPage.tsx'
import ProjectsPage from './pages/ProjectsPage.tsx' // 11/26 프로젝트 모아 보기(칸반·기간 타임라인)
import PublicProfilePage from './pages/PublicProfilePage.tsx'
import SearchPage from './pages/SearchPage.tsx'
import SettingsPage from './pages/SettingsPage.tsx'
import SimilarPage from './pages/SimilarPage.tsx'
import TimelinePage from './pages/TimelinePage.tsx'
import ToolPage from './pages/ToolPage.tsx'
import ArtifactPage from './pages/ArtifactPage.tsx'
import MetricsPage from './pages/MetricsPage.tsx'
import LocalFolderPage from './pages/LocalFolderPage.tsx'
import VerifyPage from './pages/VerifyPage.tsx'
import VerifyNav from './components/VerifyNav.tsx'
import { NewProjectNav } from './components/Collections.tsx' // 12/8 사이드바 '새 프로젝트'(예전 '새 모음' 자리)
import DraftsNav from './drafts/DraftsNav.tsx' // 11/21 8번 묶음 회의 시안(팀원만)
import DraftsPage from './drafts/DraftsPage.tsx'
import { useTeamMenu } from './drafts/drafts.ts'
import Brand from './drafts/Brand.tsx' // 왼쪽 위 로고(로고 시안을 고르면 바뀜)
import { loadSaved } from './local/folder.ts'
import { resetAnalytics, track } from './analytics.ts'
import { AnalyticsBridge, ConsentBanner } from './components/AnalyticsConsent.tsx'
import AiJobStatus from './components/AiJobStatus.tsx'
import { aiToolsOn } from './ai/enabled.ts' // 11/26 AI 학습 도구 숨기기(기본 꺼짐)
import DecisionPanel from './components/DecisionPanel.tsx'
import { ErrorBoundary } from './components/ErrorBoundary.tsx'
import { colorOf, courseColors, useThisMonthDashboard } from './ui/format.ts'
import { isFileDrag, useUpload } from './upload/state.ts'
import { UploadProvider } from './upload/UploadContext.tsx'
import PrivacyPage, { PrivacyGate } from './pages/PrivacyPage.tsx' // 11/20 6번 묶음: 개인정보 안내(/privacy)와 동의 화면
import { privacyRequired } from './api/client.ts'
import { FeedbackButton } from './components/FeedbackButton.tsx' // 11/20 6번 묶음 의견 보내기
import SearchTaskPage from './pages/SearchTaskPage.tsx' // 11/20 파일럿 탐색 실험(6번 묶음 후보 4)
import SearchTaskBanner from './components/SearchTaskBanner.tsx'
import NotesAutoUpdater from './notes/NotesAutoUpdater.tsx' // 12/5 통합 노트 자동 정리
import Icon, { type IconName } from './components/Icon.tsx' // 11/20 7번 묶음: 직접 그린 아이콘(docs/icons.md)
// 11/26 파일 처리 단계(docs/enrich.md): 파일 화면, 필기 인식 이어 하기, 녹음 받아 적기 진행
import FilePage from './pages/FilePage.tsx'
import ProcessingRunner from './enrich/ProcessingRunner.tsx'
import TranscribeStatus from './enrich/TranscribeStatus.tsx'
import SidebarCollapse from './components/SidebarCollapse.tsx' // 12/2 김민성 시안 ①: 사이드바 접기
import { useSidebarCollapsed } from './components/sidebarCollapsed.ts'

// 왼쪽 메뉴(11/15 팀원 목업). 데이터가 아직 없는 메뉴는 '준비 중' 화면으로 간다.
// 아이콘은 유니코드 도형 대신 직접 그린 SVG(11/20 7번 묶음)
const MAIN_NAV: { to: string; label: string; icon: IconName; count?: 'similar' }[] = [
  { to: '/', label: '홈', icon: 'home' },
  { to: '/courses', label: '학기 타임라인', icon: 'timeline' },
  { to: '/portfolio', label: '포트폴리오', icon: 'portfolio' },
  { to: '/similar', label: '유사 파일 정리함', icon: 'similar', count: 'similar' },
]
const AI_NAV: { to: string; label: string; icon: IconName }[] = [
  { to: '/tools/vocab', label: '플래시 단어장', icon: 'vocab' },
  { to: '/tools/visual', label: '순서도·마인드맵', icon: 'visual' },
  { to: '/tools/summary', label: '시험 직전 요약본', icon: 'summary' },
  { to: '/tools/quiz', label: '빈칸·예상문제', icon: 'quiz' },
  { to: '/tools/compare', label: '강의안-필기 교차분석', icon: 'compare' },
]

function initials(name: string): string {
  return name.trim().slice(0, 2) || '?'
}

// 접힌 사이드바의 과목 원 안 글자: 이름에서 처음 나오는 글자나 숫자 하나(괄호·기호는 건너뜀)
function firstLetter(name: string): string {
  return name.match(/[\p{L}\p{N}]/u)?.[0] ?? '?'
}

function EclassCard({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const sync = useQuery({
    queryKey: ['sync'],
    queryFn: getSyncState,
    refetchInterval: (q) => (q.state.data?.run?.status === 'RUNNING' ? 1000 : false),
  })
  const run = sync.data?.run
  const running = run?.status === 'RUNNING'
  const start = useMutation({
    mutationFn: () => {
      track('sync_start')
      return startSync('current_term')
    },
    onMutate: () => {
      window.setTimeout(() => void queryClient.invalidateQueries({ queryKey: ['sync'] }), 700)
    },
    // 빨리 끝난 실패(토큰 만료)는 '진행 중'을 한 번도 못 볼 수 있어, 끝나면 연결 상태(['me'])도 다시 읽는다
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ['sync'] })
      void queryClient.invalidateQueries({ queryKey: ['me'] })
    },
  })
  // 끝나면 화면 데이터를 다시 읽는다
  const wasRunning = useRef(false)
  useEffect(() => {
    if (wasRunning.current && !running) {
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      void queryClient.invalidateQueries({ queryKey: ['terms'] })
      void queryClient.invalidateQueries({ queryKey: ['timeline'] })
      void queryClient.invalidateQueries({ queryKey: ['course'] })
      void queryClient.invalidateQueries({ queryKey: ['related'] })
      void queryClient.invalidateQueries({ queryKey: ['me'] })
    }
    wasRunning.current = running
  }, [running, queryClient])

  const last = sync.data?.last_synced_at ?? me.lms.last_synced_at
  const configured = sync.data?.configured ?? me.lms.configured
  // 동기화 상태를 읽었으면 그 값이 더 새롭다(방금 끝난 동기화 결과)
  // 다시 동기화하는 중에는 지난 실패 표시를 걷는다(진행 상황만 보인다)
  const problem = running ? null : sync.data ? sync.data.problem : me.lms.problem
  const step = running ? syncProgressText(run) : null
  return (
    <div className={`connect-card ${problem === 'auth' ? 'connect-bad' : ''}`} data-tip="eClass">
      <div className="connect-head">
        <span className={`dot ${!configured ? 'off' : problem ? (problem === 'auth' ? 'dot-bad' : 'dot-warn') : 'on'}`} />
        <Icon name="eclass" size={16} className="connect-icon" />
        eClass
        {configured && (
          <button
            type="button"
            onClick={() => start.mutate()}
            disabled={running || start.isPending}
            aria-label={running ? `동기화 중${step ? `, ${step}` : ''}` : '동기화'}
          >
            {running ? (step ?? '동기화 중') : '동기화'}
          </button>
        )}
      </div>
      <div className="connect-sub">
        {!configured ? (
          <Link to="/settings">eClass 연결하기</Link>
        ) : problem === 'auth' ? (
          <>
            eClass 연결이 끊겼습니다. <Link to="/settings">다시 연결하기</Link>
          </>
        ) : problem === 'sync' ? (
          'eClass에서 받지 못했습니다. 잠시 뒤 다시 해 주세요'
        ) : problem === 'internal' ? (
          '동기화하지 못했습니다. 잠시 뒤 다시 해 주세요'
        ) : last ? (
          `${new Date(last).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })} 동기화됨`
        ) : (
          '아직 동기화 전'
        )}
      </div>
      {start.error && <div className="connect-sub status-error">동기화를 시작하지 못했습니다</div>}
    </div>
  )
}

function Sidebar({
  me,
  open,
  onClose,
  collapsed,
  onToggleCollapse,
}: {
  me: Me
  open: boolean
  onClose: () => void
  collapsed: boolean
  onToggleCollapse: () => void
}) {
  const aside = useRef<HTMLElement>(null)
  // 서랍이 열리면 첫 링크로 초점을 옮긴다(좁은 화면)
  useEffect(() => {
    if (open) aside.current?.querySelector<HTMLElement>('a')?.focus()
  }, [open])
  const [now] = useState(() => new Date())
  const dash = useThisMonthDashboard(now.getFullYear(), now.getMonth())
  const courses = dash.data?.courses ?? []
  const colors = courseColors(courses)
  // 정리할 유사 파일 쌍 수(메뉴 옆 숫자). 열 때마다 서버가 새로 올린 파일도 훑으므로 너무 자주 묻지 않는다
  const similar = useQuery({ queryKey: ['similar'], queryFn: getSimilar, staleTime: 60_000 })
  const similarCount = similar.data?.pairs.length ?? 0
  const teamMenu = useTeamMenu() // 12/8: 관리 메뉴(지표)도 설정에서 팀 메뉴를 켰을 때만
  // 11/28: 프로젝트 과목 화면도 주소가 /courses/...라 '학기 타임라인'이 선택된 것처럼 보였다. 프로젝트면 켜지 않는다
  const location = useLocation()
  const projectList = useQuery({ queryKey: ['projects'], queryFn: getProjects, staleTime: 60_000 })
  // 11/29 모음 화면도 같다
  const navTerms = useQuery({ queryKey: ['terms'], queryFn: getTerms, staleTime: 60_000 })
  const onProject =
    (projectList.data ?? []).some((p) => location.pathname === `/courses/${p.course_id}`) ||
    (navTerms.data?.collections ?? []).some((c) => location.pathname === `/courses/${c.id}`)
  const navClass = (to: string) => ({ isActive }: { isActive: boolean }) =>
    `nav-link${isActive && !(to === '/courses' && onProject) ? ' active' : ''}`
  return (
    <aside
      ref={aside}
      id="main-menu"
      className={`sidebar ${open ? 'sidebar-open' : ''}`}
      aria-label="주 메뉴"
      // 서랍 안 링크를 누르면 닫는다(같은 화면 링크여도)
      onClick={(e) => {
        if (open && (e.target as Element).closest('a')) onClose()
      }}
    >
      <Brand />
      <SidebarCollapse collapsed={collapsed} onToggle={onToggleCollapse} />
      {MAIN_NAV.map((item) => (
        <NavLink key={item.to} to={item.to} end={item.to === '/'} className={navClass(item.to)}>
          <span className="nav-icon">
            <Icon name={item.icon} size={16} />
          </span>
          <span className="nav-label">{item.label}</span>
          {item.count === 'similar' && similarCount > 0 && (
            <span className="nav-count" title={`정리할 유사 파일 쌍 ${similarCount}개`}>
              {similarCount}
            </span>
          )}
        </NavLink>
      ))}
      {aiToolsOn(me) && <div className="nav-group">AI 학습 도구</div>}
      {aiToolsOn(me) &&
        AI_NAV.map((item) => (
          <NavLink key={item.to} to={item.to} className="nav-link">
            <span className="nav-icon">
              <Icon name={item.icon} size={16} />
            </span>
            <span className="nav-label">{item.label}</span>
          </NavLink>
        ))}
      {me.is_admin && teamMenu && (
        <>
          <div className="nav-group">관리</div>
          <NavLink to="/metrics" className="nav-link">
            <span className="nav-icon">
              <Icon name="metrics" size={16} />
            </span>
            <span className="nav-label">지표</span>
          </NavLink>
        </>
      )}
      <VerifyNav />
      <DraftsNav />
      {courses.length > 0 && <div className="nav-group">내 수강 과목</div>}
      {courses.map((c) => (
        <NavLink key={c.id} to={`/courses/${c.id}`} className="nav-link" style={{ '--cc': colorOf(colors, c.id) } as CSSProperties}>
          <span className="dot" data-initial={firstLetter(c.base_name)} />
          <span className="nav-label">{c.base_name}</span>
          {/* 이번 주(월~일) 마감인데 아직 안 낸 과제 수. 홈 과목 카드의 '이번 주 할 일'과 같은 값이고 0이면 숨긴다 */}
          {c.todo_this_week > 0 && (
            <span className="nav-count" title={`이번 주 미제출 과제 ${c.todo_this_week}개`}>
              <span aria-hidden="true">{c.todo_this_week}</span>
              <span className="sr-only">이번 주 미제출 과제 {c.todo_this_week}개</span>
            </span>
          )}
        </NavLink>
      ))}
      <ProjectNav />
      <div className="sidebar-bottom">
        <div className="nav-group">자료 연결</div>
        <EclassCard me={me} />
        <LocalCard me={me} />
      </div>
    </aside>
  )
}

// 11/26 '프로젝트' 묶음: 과목과 같은 급으로 학교 프로젝트 / 학교 밖 활동. 보관한 프로젝트는 모아 보기에서만 보인다
const PROJECT_SCOPES: ProjectScope[] = ['SCHOOL', 'EXTERNAL']

function ProjectNav() {
  const projects = useQuery({ queryKey: ['projects'], queryFn: getProjects, staleTime: 60_000 })
  const live = (projects.data ?? []).filter((p) => p.status !== 'ARCHIVED')
  return (
    <>
      <div className="nav-group">프로젝트</div>
      <NavLink to="/projects" end className="nav-link">
        <span className="nav-icon">
          <Icon name="portfolio" size={16} />
        </span>
        <span className="nav-label">모아 보기</span>
      </NavLink>
      {PROJECT_SCOPES.map((scope) => {
        const rows = live.filter((p) => p.scope === scope)
        if (rows.length === 0) return null
        return (
          <div key={scope} className="nav-subgroup" role="group" aria-label={SCOPE_LABEL[scope]}>
            <Link to={`/projects?scope=${scope}`} className="nav-subgroup-head">
              {SCOPE_LABEL[scope]}
            </Link>
            {rows.map((p) => (
              <NavLink key={p.id} to={`/courses/${p.course_id}`} className="nav-link nav-project">
                <span className="dot" data-initial={firstLetter(p.title)} />
                <span className="nav-label">{p.title}</span>
              </NavLink>
            ))}
          </div>
        )
      })}
      <NewProjectNav />
    </>
  )
}

// PC 로컬 폴더(11/16, 멘토 중간안): 고른 폴더를 이 브라우저가 기억하고 있으면 그 이름을 보인다
function LocalCard({ me }: { me: Me }) {
  // 로컬 폴더 화면과 같은 값을 함께 쓴다(그 화면에서 고르거나 잊으면 바로 바뀜)
  const saved = useQuery({ queryKey: ['local-folder', me.id], queryFn: () => loadSaved(me.id) })
  const folder = saved.data?.handle?.name ?? null
  return (
    <Link to="/local" className="connect-card connect-link" data-tip="PC 로컬 폴더">
      <div className="connect-head">
        <span className={`dot ${folder ? 'on' : 'off'}`} />
        <Icon name="folder" size={16} className="connect-icon" />
        PC 로컬 폴더
      </div>
      <div className="connect-sub">{folder ? `${folder} · 다시 훑기` : '폴더를 고르면 정리 후보를 보여 줍니다'}</div>
    </Link>
  )
}

// 위쪽 검색창(11/16). Enter → /search?q=... 검색 화면에 있으면 지금 검색어를 보여 준다
function SearchBox() {
  const navigate = useNavigate()
  const location = useLocation()
  const urlQuery = location.pathname === '/search' ? (new URLSearchParams(location.search).get('q') ?? '') : ''
  const [text, setText] = useState(urlQuery)
  const [lastUrlQuery, setLastUrlQuery] = useState(urlQuery)
  if (urlQuery !== lastUrlQuery) {
    // 뒤로 가기 등으로 주소의 검색어가 바뀌면 입력칸도 맞춘다
    setLastUrlQuery(urlQuery)
    setText(urlQuery)
  }
  return (
    <form
      className="search"
      role="search"
      onSubmit={(e) => {
        e.preventDefault()
        const q = text.trim()
        if (q) navigate(`/search?q=${encodeURIComponent(q)}`)
      }}
    >
      <Icon name="search" size={16} className="search-icon" />
      <input
        type="search"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="자료·과제·강의 자료 검색"
        aria-label="검색"
        maxLength={200}
      />
    </form>
  )
}

function Topbar({
  me,
  menuOpen,
  onMenu,
  menuButton,
}: {
  me: Me
  menuOpen: boolean
  onMenu: () => void
  menuButton: React.RefObject<HTMLButtonElement | null>
}) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [now] = useState(() => new Date())
  const dash = useThisMonthDashboard(now.getFullYear(), now.getMonth())
  const term = dash.data?.current_term
  const out = useMutation({
    mutationFn: logout,
    onSuccess: () => {
      resetAnalytics()
      navigate('/')
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== 'me' })
      queryClient.setQueryData(['me'], null)
    },
  })
  return (
    <header className="topbar">
      {/* 좁은 화면(760px 이하)에서만 보이는 메뉴 버튼(11/19) */}
      <button ref={menuButton} type="button" className="menu-button" aria-controls="main-menu" aria-expanded={menuOpen} onClick={onMenu}>
        <Icon name="menu" size={16} /> 메뉴
      </button>
      {term && (
        <span className="term-chip">
          {term.name}
          {term.week_no !== null && ` · ${term.week_no}주차`}
        </span>
      )}
      <SearchBox />
      {aiToolsOn(me) && <AiJobStatus />}
      <FeedbackButton icon />
      <UserMenu me={me} onLogout={() => out.mutate()} pending={out.isPending} />
    </header>
  )
}

// 12/9 전면 개편: 이름·메일·설정·로그아웃을 아바타 단추 하나로 접는다(좁은 화면 위쪽 막대가 넘치지 않게)
function UserMenu({ me, onLogout, pending }: { me: Me; onLogout: () => void; pending: boolean }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const location = useLocation()
  const [at, setAt] = useState(location.pathname)
  if (at !== location.pathname) {
    // 화면을 옮기면 닫는다
    setAt(location.pathname)
    setOpen(false)
  }
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])
  return (
    <div className="user-menu" ref={box}>
      <button type="button" className="user-button" aria-expanded={open} aria-label="내 계정 메뉴" onClick={() => setOpen((v) => !v)}>
        <span className="avatar">{initials(me.display_name)}</span>
        <span className="user-name">{me.display_name}</span>
        <Icon name="chevron-down" size={16} />
      </button>
      {open && (
        <div className="user-pop">
          <div className="user-pop-head">
            <span className="avatar">{initials(me.display_name)}</span>
            <div>
              <div className="user-name">{me.display_name}</div>
              <div className="user-email">{me.email}</div>
            </div>
          </div>
          <Link to="/settings">
            <Icon name="settings" size={16} />
            설정
          </Link>
          <button type="button" onClick={onLogout} disabled={pending}>
            <Icon name="logout" size={16} />
            로그아웃
          </button>
        </div>
      )}
    </div>
  )
}

// 화면 어디에 파일·폴더를 놓아도 자동 분류로 올린다(과목 카드·올리기 상자는 각자 먼저 받는다)
function PageDrop({ children }: { children: ReactNode }) {
  const { dropFrom, dropHint, setDropHint } = useUpload()
  const [over, setOver] = useState(0)
  // 어디에 놓든, 끌기를 취소하든 막을 걷는다(놓은 뒤에는 dragleave가 오지 않는다)
  useEffect(() => {
    const reset = () => {
      setOver(0)
      setDropHint(null)
    }
    window.addEventListener('drop', reset, true)
    window.addEventListener('dragend', reset, true)
    return () => {
      window.removeEventListener('drop', reset, true)
      window.removeEventListener('dragend', reset, true)
    }
  }, [setDropHint])
  return (
    <div
      onDragEnter={(e) => {
        if (isFileDrag(e.dataTransfer)) setOver((n) => n + 1)
      }}
      onDragLeave={(e) => {
        if (isFileDrag(e.dataTransfer)) setOver((n) => Math.max(0, n - 1))
      }}
      onDragOver={(e) => {
        if (isFileDrag(e.dataTransfer)) e.preventDefault()
      }}
      onDrop={(e) => {
        setOver(0)
        if (!isFileDrag(e.dataTransfer)) return
        e.preventDefault()
        dropFrom(e.dataTransfer) // 결과는 판단 창(DecisionPanel)에 뜬다
      }}
    >
      {children}
      {over > 0 && (
        <div className="drop-overlay">
          {/* 과목 화면 주차 칸·달력 날짜 칸처럼 자리가 정해진 칸 위면 그 칸의 안내(11/19) */}
          <div>{dropHint ?? '놓으면 과목과 주차를 찾아 넣습니다'}</div>
        </div>
      )}
    </div>
  )
}

// 화면 오류 뒤 '다시 시도': 깨진 응답이 캐시에 남아 같은 오류가 반복되지 않게 서버 데이터를 새로 받는다.
// 로그인 정보(['me'])는 두어 앱 전체가 '불러오는 중'으로 깜빡이지 않게 한다
function resetScreenData(queryClient: ReturnType<typeof useQueryClient>) {
  return queryClient.resetQueries({ predicate: (query) => query.queryKey[0] !== 'me' })
}

function Shell({ me }: { me: Me }) {
  const location = useLocation()
  const queryClient = useQueryClient()
  // 좁은 화면의 메뉴 서랍. 화면을 옮기면 닫는다(주소가 바뀐 그 렌더에서 바로)
  const [menuAt, setMenuAt] = useState<string | null>(null)
  const menuOpen = menuAt === location.pathname
  const menuButton = useRef<HTMLButtonElement>(null)
  // 넓은 화면의 사이드바 접기(12/2). 좁은 화면 서랍과는 따로이고, 접힌 모양은 761px 이상에서만 보인다
  const [collapsed, toggleCollapsed] = useSidebarCollapsed()
  // 닫을 때 메뉴 버튼으로 초점을 돌려준다(Escape, 덮개). 링크로 화면을 옮겨 닫을 때는 그 화면이 초점을 정한다
  const closeMenu = (returnFocus: boolean) => {
    setMenuAt(null)
    if (returnFocus) window.setTimeout(() => menuButton.current?.focus(), 0)
  }
  useEffect(() => {
    if (!menuOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMenuAt(null)
        menuButton.current?.focus()
      }
    }
    // 넓은 화면으로 바뀌면 서랍 상태를 버린다(다시 좁혀도 저절로 열리지 않게)
    const wide = window.matchMedia('(min-width: 761px)')
    const onWide = () => {
      if (wide.matches) setMenuAt(null)
    }
    window.addEventListener('keydown', onKey)
    wide.addEventListener('change', onWide)
    return () => {
      window.removeEventListener('keydown', onKey)
      wide.removeEventListener('change', onWide)
    }
  }, [menuOpen])
  return (
    <UploadProvider userId={me.id}>
      <PageDrop>
        <div className={`shell ${collapsed ? 'shell-collapsed' : ''}`}>
          <Sidebar me={me} open={menuOpen} onClose={() => closeMenu(false)} collapsed={collapsed} onToggleCollapse={toggleCollapsed} />
          {menuOpen && <div className="sidebar-backdrop" aria-hidden="true" onClick={() => closeMenu(true)} />}
          {/* 서랍이 열려 있는 동안 뒤 화면은 초점·낭독에서 뺀다 */}
          <div className="main" inert={menuOpen || undefined}>
            <Topbar
              me={me}
              menuOpen={menuOpen}
              menuButton={menuButton}
              onMenu={() => (menuOpen ? closeMenu(true) : setMenuAt(location.pathname))}
            />
            <AnalyticsBridge me={me} />
            {/* 12/5 통합 노트 자동 정리(화면 없음) */}
            <NotesAutoUpdater />
            <ConsentBanner me={me} />
            <SearchTaskBanner />
            {/* 화면 하나가 예외를 내도 메뉴·검색창은 남긴다. 주소가 바뀌면 다시 그린다 */}
            <ErrorBoundary key={location.pathname} onReset={() => resetScreenData(queryClient)}>
              <Routes>
                <Route path="/" element={<HomePage me={me} />} />
                <Route path="/courses" element={<TimelinePage />} />
                <Route path="/courses/:courseId" element={<CourseDetailPage />} />
                <Route path="/files/:fileId" element={<FilePage />} />
                <Route path="/settings" element={<SettingsPage me={me} />} />
                <Route path="/similar" element={<SimilarPage />} />
                <Route path="/search" element={<SearchPage />} />
                <Route path="/portfolio" element={<PortfolioPage me={me} />} />
                <Route path="/portfolio/projects/:projectId" element={<ProjectPage />} />
                <Route path="/projects" element={<ProjectsPage />} />
                {/* AI 학습 도구를 끄면(11/26 기본) 없는 화면 */}
                <Route path="/tools/:tool" element={aiToolsOn(me) ? <ToolPage /> : <NotFoundPage />} />
                <Route path="/artifacts/:artifactId" element={aiToolsOn(me) ? <ArtifactPage /> : <NotFoundPage />} />
                <Route path="/metrics" element={<MetricsPage me={me} />} />
                <Route path="/local" element={<LocalFolderPage me={me} />} />
                <Route path="/experiment" element={<SearchTaskPage />} />
                <Route path="/verify" element={<VerifyPage />} />
                <Route path="/drafts" element={<DraftsPage />} />
                <Route path="*" element={<NotFoundPage />} />
              </Routes>
            </ErrorBoundary>
          </div>
          {/* 어느 화면에서 놓아도 같은 판단 창(11/19). 화면 오류와 따로 두어 업로드 상태가 남게 한다 */}
          <ErrorBoundary>
            <DecisionPanel />
          </ErrorBoundary>
          <ErrorBoundary>
            <div className="en-dock">
              <TranscribeStatus />
              <ProcessingRunner />
            </div>
          </ErrorBoundary>
        </div>
      </PageDrop>
    </UploadProvider>
  )
}

function SignedInApp() {
  const me = useQuery({ queryKey: ['me'], queryFn: getMe, retry: false })
  if (me.isPending) return <div className="auth">불러오는 중…</div>
  if (me.error) {
    return (
      <div className="auth">
        <div className="auth-card">
          <p className="status status-error">로그인 상태를 확인하지 못했습니다.</p>
          <button type="button" onClick={() => me.refetch()}>
            다시 시도
          </button>
        </div>
      </div>
    )
  }
  if (!me.data) return <AuthPage />
  if (privacyRequired(me.data)) return <PrivacyGate me={me.data} /> // 동의 전에는 다른 화면을 막는다(11/20)
  return <Shell me={me.data} />
}

// 공개 프로필(/p/주소)은 로그인 없이 연다(11/16 C안)
function App() {
  const location = useLocation()
  if (location.pathname.startsWith('/p/')) {
    return (
      <Routes>
        <Route path="/p/:slug" element={<PublicProfilePage />} />
      </Routes>
    )
  }
  if (location.pathname === '/privacy') return <PrivacyPage /> // 로그인 없이 연다(11/20)
  return <SignedInApp />
}

export default App
