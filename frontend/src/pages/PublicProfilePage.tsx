// 공개 프로필(C안 ⑤, 11/16). 로그인 없이 /p/{주소}로 연다. 켜져 있는 프로필의 '공개'로 표시한 것만 보인다.
// 검색 엔진에 올리지 않도록 noindex를 단다(서버 응답에도 X-Robots-Tag).
// 머리: 이름, 희망 직무·소속, 한 줄 소개, 기술 태그(11/19 프로필 카드). 수상 사진은 내 화면에서만이라 여기 없다(결정 7).
// 본문 카드는 components/PublicProfileView.tsx(포트폴리오 공개 프로필 탭의 미리보기와 같이 씀, 11/21). 여기서는 늘 지금 모양(나누지 않음).
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useParams } from 'react-router-dom'
import { ApiError, getPublicProfile } from '../api/client.ts'
import PublicProfileArticle from '../components/PublicProfileView.tsx'

function PublicProfilePage() {
  const { slug = '' } = useParams()
  const profile = useQuery({ queryKey: ['public', slug], queryFn: () => getPublicProfile(slug), retry: false })
  useEffect(() => {
    const meta = document.createElement('meta')
    meta.name = 'robots'
    meta.content = 'noindex'
    document.head.appendChild(meta)
    return () => meta.remove()
  }, [])
  useEffect(() => {
    if (profile.data) document.title = `${profile.data.name} · 다모아 프로필`
  }, [profile.data])

  if (profile.isPending) return <div className="pp">불러오는 중…</div>
  if (profile.error) {
    const missing = profile.error instanceof ApiError && profile.error.status === 404
    return (
      <div className="pp">
        <p className="placeholder">{missing ? '공개되지 않았거나 없는 프로필입니다.' : '프로필을 불러오지 못했습니다.'}</p>
      </div>
    )
  }
  const p = profile.data
  return (
    <div className="pp">
      <PublicProfileArticle p={p} />
    </div>
  )
}

export default PublicProfilePage
