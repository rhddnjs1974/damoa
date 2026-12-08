// 왼쪽 메뉴의 '검증'(11/20 6번 묶음, 결정 9). 팀원(cohort=team)에게만 보인다. 서버가 팀원인지 알려 준다
import { useQuery } from '@tanstack/react-query'
import { NavLink } from 'react-router-dom'
import { getVerificationAccess } from '../api/verification.ts'
import Icon from './Icon.tsx'
import { useTeamMenu } from '../drafts/drafts.ts'

function VerifyNav() {
  const access = useQuery({ queryKey: ['verification', 'access'], queryFn: getVerificationAccess, staleTime: 5 * 60_000 })
  const menu = useTeamMenu() // 12/8: 설정에서 팀 메뉴를 켰을 때만
  if (!menu || !access.data?.allowed) return null
  return (
    <>
      <div className="nav-group">팀 검증</div>
      <NavLink to="/verify" className="nav-link">
        <span className="nav-icon">
          <Icon name="verify" size={16} />
        </span>
        <span className="nav-label">검증</span>
      </NavLink>
    </>
  )
}

export default VerifyNav
