// 만료가 다가오거나 지난 수상·자격·어학 안내(11/16 결정: 메일 없이 다모아 화면 안에서만). 홈과 포트폴리오가 같이 쓴다.
import type { ReactNode } from 'react'
import type { ProfileItem } from '../api/client.ts'
import SourceBadge from './SourceBadge.tsx'

function ExpiryAlerts({ items, action }: { items: ProfileItem[]; action?: ReactNode }) {
  // 만료된 것은 지난 뒤 30일까지만 알린다(계속 뜨지 않게). 목록에서 '알림'을 끄면 바로 사라진다
  const due = items.filter(
    (i) => i.notify && (i.expiry_state === 'notify' || (i.expiry_state === 'expired' && (i.days_left ?? 0) >= -30)),
  )
  if (due.length === 0) return null
  return (
    <div className="notice" role="status">
      {due.map((i) => (
        <p key={i.id}>
          {i.title}
          {i.expiry_state === 'expired'
            ? `이(가) ${i.expires_on?.replaceAll('-', '.')}에 만료됐습니다.`
            : ` 만료가 ${i.days_left}일 남았습니다(${i.expires_on?.replaceAll('-', '.')}).`}{' '}
          <SourceBadge kind="damoa" />
        </p>
      ))}
      {action && <p className="notice-action">{action}</p>}
    </div>
  )
}

export default ExpiryAlerts
