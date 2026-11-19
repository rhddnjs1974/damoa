// 공개 프로필(C안 ⑤, 11/16). 로그인 없이 /p/{주소}로 연다. 켜져 있는 프로필의 '공개'로 표시한 것만 보인다.
// 검색 엔진에 올리지 않도록 noindex를 단다(서버 응답에도 X-Robots-Tag).
// 머리: 이름, 희망 직무·소속, 한 줄 소개, 기술 태그(11/19 프로필 카드). 수상 사진은 내 화면에서만이라 여기 없다(결정 7).
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useParams } from 'react-router-dom'
import { ApiError, getPublicProfile, type PublicProfileView } from '../api/client.ts'

const STATUS: Record<string, string> = { PLANNED: '계획', IN_PROGRESS: '진행 중', COMPLETED: '완료', ARCHIVED: '보관' }

function period(start: string | null, end: string | null): string | null {
  const f = (d: string) => d.slice(0, 7).replace('-', '.')
  if (start && end) return `${f(start)} ~ ${f(end)}`
  if (start) return `${f(start)} ~`
  return end ? `~ ${f(end)}` : null
}

function Items({ title, rows }: { title: string; rows: PublicProfileView['items'] }) {
  if (rows.length === 0) return null
  return (
    <section className="pp-section">
      <h2>{title}</h2>
      <ul className="pp-items">
        {rows.map((i, n) => (
          <li key={n}>
            <strong>
              {i.title}
              {i.score && ` ${i.score}`}
            </strong>
            <span className="muted">
              {[i.issuer, i.acquired_on?.replaceAll('-', '.'), i.expires_on && `${i.expires_on.replaceAll('-', '.')} 만료`]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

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
  const awards = p.items.filter((i) => i.kind === 'AWARD')
  const certs = p.items.filter((i) => i.kind !== 'AWARD')
  return (
    <div className="pp">
      <article className="pp-card">
        <header className="pp-header">
          <div className="avatar pp-avatar" aria-hidden="true">
            {p.name.slice(0, 1)}
          </div>
          <div>
            <h1>{p.name}</h1>
            {(p.desired_role || p.affiliation) && (
              <p className="muted">{[p.desired_role && `희망 직무 ${p.desired_role}`, p.affiliation].filter(Boolean).join(' · ')}</p>
            )}
            {p.headline && <p>{p.headline}</p>}
            {p.skill_tags.length > 0 && (
              <ul className="pf-tags pp-tags" aria-label="기술 태그">
                {p.skill_tags.map((t) => (
                  <li key={t} className="pf-tag">
                    {t}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </header>
        {p.projects.length > 0 && (
          <section className="pp-section">
            <h2>프로젝트</h2>
            {p.projects.map((pr, n) => (
              <div key={n} className="pp-project">
                <div className="pp-project-head">
                  <h3>{pr.title}</h3>
                  <span className="pill">{pr.kind_label}</span>
                  <span className="muted">
                    {[STATUS[pr.status], period(pr.start_date, pr.end_date), pr.role].filter(Boolean).join(' · ')}
                  </span>
                </div>
                {pr.summary && <p>{pr.summary}</p>}
                {pr.sections.map((s) => (
                  <div key={s.title} className="pp-sec">
                    <h4>{s.title}</h4>
                    <p>{s.body}</p>
                  </div>
                ))}
                {pr.links.length > 0 && (
                  <ul className="pp-links">
                    {pr.links.map((l) => (
                      <li key={l.url}>
                        <a href={l.url} target="_blank" rel="noopener noreferrer nofollow">
                          {l.label}
                        </a>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
          </section>
        )}
        <Items title="수상" rows={awards} />
        <Items title="자격·어학" rows={certs} />
        {p.projects.length === 0 && p.items.length === 0 && <p className="placeholder">아직 공개한 항목이 없습니다.</p>}
        <footer className="muted pp-footer">
          다모아로 만든 프로필 · 마지막 업데이트 {new Date(p.updated_at).toLocaleDateString('ko-KR')}
        </footer>
      </article>
    </div>
  )
}

export default PublicProfilePage
