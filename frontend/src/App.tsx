import { NavLink, Route, Routes } from 'react-router-dom'
import CourseDetailPage from './pages/CourseDetailPage.tsx'
import CoursesPage from './pages/CoursesPage.tsx'
import HomePage from './pages/HomePage.tsx'
import NotFoundPage from './pages/NotFoundPage.tsx'
import ProfilePage from './pages/ProfilePage.tsx'
import ProjectsPage from './pages/ProjectsPage.tsx'

// 상단 메뉴. 새 화면을 만들면 여기와 아래 <Routes>에 함께 추가한다.
const NAV_ITEMS = [
  { to: '/', label: '홈' },
  { to: '/courses', label: '과목' },
  { to: '/projects', label: '프로젝트' },
  { to: '/profile', label: '프로필' },
]

function App() {
  return (
    <div className="app">
      <header className="app-header">
        <span className="app-logo">다모아</span>
        <nav className="app-nav" aria-label="주 메뉴">
          {NAV_ITEMS.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.to === '/'}>
              {item.label}
            </NavLink>
          ))}
        </nav>
      </header>

      <main className="app-main">
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/courses" element={<CoursesPage />} />
          <Route path="/courses/:courseId" element={<CourseDetailPage />} />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </div>
  )
}

export default App
