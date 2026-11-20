// 공개 프로필 본문(카드 한 장). 공개 화면(/p/:slug)과 포트폴리오 '공개 프로필' 탭의 미리보기(회의 시안)가 함께 쓴다.
// split이면 프로젝트를 '완료'와 '진행 중' 두 칸으로 나눈다(11/21 8번 묶음 회의 시안, 피드백 [14]). 공개 화면은 늘 나누지 않는다.
import type { ReactNode } from 'react'
import type { PublicProfileView } from '../api/client.ts'

const STATUS: Record<string, string> = { PLANNED: '계획', IN_PROGRESS: '진행 중', COMPLETED: '완료', ARCHIVED: '보관' }

type PublicProject = PublicProfileView['projects'][number]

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

function ProjectBlock({ pr }: { pr: PublicProject }) {
  return (
    <div className="pp-project">
      <div className="pp-project-head">
        <h3>{pr.title}</h3>
        <span className="pill">{pr.kind_label}</span>
        <span className="muted">{[STATUS[pr.status], period(pr.start_date, pr.end_date), pr.role].filter(Boolean).join(' · ')}</span>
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
  )
}

function ProjectGroup({ title, rows }: { title: string; rows: PublicProject[] }) {
  if (rows.length === 0) return null
  return (
    <section className="pp-section" aria-label={title}>
      <h2>{title}</h2>
      {rows.map((pr, n) => (
        <ProjectBlock key={n} pr={pr} />
      ))}
    </section>
  )
}

// 진행 중 칸 안에서는 진행 중을 먼저, 계획을 그다음에 둔다(같은 상태끼리는 서버 순서: 시작일 최근 순)
const ONGOING_ORDER: Record<string, number> = { IN_PROGRESS: 0, PLANNED: 1 }

function PublicProfileArticle({ p, split = false, footer }: { p: PublicProfileView; split?: boolean; footer?: ReactNode }) {
  const awards = p.items.filter((i) => i.kind === 'AWARD')
  const certs = p.items.filter((i) => i.kind !== 'AWARD')
  const done = p.projects.filter((pr) => pr.status === 'COMPLETED')
  const ongoing = p.projects
    .filter((pr) => pr.status !== 'COMPLETED')
    .sort((a, b) => (ONGOING_ORDER[a.status] ?? 2) - (ONGOING_ORDER[b.status] ?? 2))
  return (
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
      {split ? (
        <>
          <ProjectGroup title="완료한 프로젝트" rows={done} />
          <ProjectGroup title="진행 중인 프로젝트" rows={ongoing} />
        </>
      ) : (
        p.projects.length > 0 && (
          <section className="pp-section">
            <h2>프로젝트</h2>
            {p.projects.map((pr, n) => (
              <ProjectBlock key={n} pr={pr} />
            ))}
          </section>
        )
      )}
      <Items title="수상" rows={awards} />
      <Items title="자격·어학" rows={certs} />
      {p.projects.length === 0 && p.items.length === 0 && <p className="placeholder">아직 공개한 항목이 없습니다.</p>}
      <footer className="muted pp-footer">
        {footer ?? <>다모아로 만든 프로필 · 마지막 업데이트 {new Date(p.updated_at).toLocaleDateString('ko-KR')}</>}
      </footer>
    </article>
  )
}

export default PublicProfileArticle
