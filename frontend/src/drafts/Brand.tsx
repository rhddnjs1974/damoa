// 왼쪽 위 로고(사이드바 맨 위, 홈으로 가는 링크). 11/21 8번 묶음에서 App.tsx의 brand 부분을 그대로 옮겼다.
// 회의 시안 '한글 로고'(키 logo)에서 a/b/c를 고르면 그 시안 그림을 보이고, 'now'(시안 보기 꺼짐 포함)면 지금 로고 그대로다.
import { Link } from 'react-router-dom'
import { useDraft } from './drafts.ts'
import { DraftLogo, type LogoVariant } from './logos.tsx'

function Brand() {
  const picked = useDraft('logo')
  const variant: LogoVariant | null = picked === 'a' || picked === 'b' || picked === 'c' ? picked : null
  if (variant) {
    return (
      <Link to="/" className="brand brand-draft">
        <DraftLogo variant={variant} height={32} />
      </Link>
    )
  }
  return (
    <Link to="/" className="brand">
      <span className="brand-mark">D</span>
      <span className="brand-name">다모아</span>
      <span className="brand-sub">DAMOA</span>
    </Link>
  )
}

export default Brand
