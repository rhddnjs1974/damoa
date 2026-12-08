// 왼쪽 메뉴의 '회의 시안'(11/21 8번 묶음). 팀원이 설정에서 팀 메뉴를 켰을 때만 보인다(12/8)
import { NavLink } from 'react-router-dom'
import Icon from '../components/Icon.tsx'
import { useIsTeam, useTeamMenu } from './drafts.ts'

function DraftsNav() {
  const team = useIsTeam()
  const menu = useTeamMenu()
  if (!team || !menu) return null
  return (
    <NavLink to="/drafts" className="nav-link">
      <span className="nav-icon">
        <Icon name="summary" size={16} />
      </span>
      <span className="nav-label">회의 시안</span>
    </NavLink>
  )
}

export default DraftsNav
