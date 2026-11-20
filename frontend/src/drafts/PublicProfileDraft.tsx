// 포트폴리오 '공개 프로필' 탭 안의 공개 화면 미리보기(11/21 8번 묶음 회의 시안, 피드백 [14]).
// 공개 화면(/p/:slug)은 로그인 없는 사람이 보므로 시안 장치가 늘 꺼져 있다. 그래서 '완료·진행 중 나눔' 시안은 여기서만 본다.
// 팀원이 시안 보기를 켰을 때만 나온다('지금'을 고르면 지금 공개 화면 모양, 'split'이면 나눈 모양).
// 공개 화면 API(/api/public/:slug)는 방문 기록을 남기고 링크가 꺼져 있으면 없으므로 쓰지 않고, 내 화면 API로 같은 내용을 만든다
// (서버 public_profile과 같은 고르기: 공개로 표시한 것, 보관 프로젝트 빼고, 프로젝트는 시작일 최근 순, 항목은 취득일 최근 순).
import { useQueries, useQuery } from '@tanstack/react-query'
import {
  getProfileCard,
  getProfileItems,
  getProject,
  getProjects,
  type PublicProfileView,
  type PublicSettings,
  type ProjectSummary,
} from '../api/client.ts'
import PublicProfileArticle from '../components/PublicProfileView.tsx'
import { useDraft, useDraftsOn } from './drafts.ts'

// 날짜 내림차순, 없는 것은 맨 뒤(서버의 desc().nulls_last()와 같음)
function descNullsLast(a: string | null, b: string | null): number {
  if (a === b) return 0
  if (!a) return 1
  if (!b) return -1
  return b.localeCompare(a)
}

function byStart(a: ProjectSummary, b: ProjectSummary): number {
  return descNullsLast(a.start_date, b.start_date) || b.updated_at.localeCompare(a.updated_at)
}

function Preview({ s, split }: { s: PublicSettings; split: boolean }) {
  const card = useQuery({ queryKey: ['profile-card'], queryFn: getProfileCard })
  const projects = useQuery({ queryKey: ['projects'], queryFn: getProjects })
  const items = useQuery({ queryKey: ['profile-items'], queryFn: getProfileItems })
  const shown = (projects.data ?? []).filter((p) => p.is_public && p.status !== 'ARCHIVED').sort(byStart)
  const details = useQueries({ queries: shown.map((p) => ({ queryKey: ['project', p.id], queryFn: () => getProject(p.id) })) })
  const error = card.error ?? projects.error ?? items.error ?? details.find((d) => d.error)?.error
  if (error) return <p className="status status-error">{error.message}</p>
  if (!card.data || !projects.data || !items.data || details.some((d) => !d.data)) return <p className="placeholder">불러오는 중…</p>

  const view: PublicProfileView = {
    name: s.public_name || s.default_name,
    affiliation: s.affiliation,
    headline: s.headline,
    desired_role: card.data.desired_role,
    skill_tags: card.data.skill_tags,
    projects: details.flatMap((d) => {
      const p = d.data
      if (!p) return []
      return [
        {
          title: p.title,
          kind_label: p.kind_label,
          status: p.status,
          start_date: p.start_date,
          end_date: p.end_date,
          role: p.role,
          summary: p.summary,
          sections: p.sections.filter((x) => x.source === 'text' && x.body.trim()).map((x) => ({ title: x.title, body: x.body })),
          links: p.links,
        },
      ]
    }),
    items: items.data
      .filter((i) => i.is_public)
      .sort((a, b) => descNullsLast(a.acquired_on, b.acquired_on))
      .map((i) => ({
        kind: i.kind,
        kind_label: i.kind_label,
        title: i.title,
        issuer: i.issuer,
        acquired_on: i.acquired_on,
        expires_on: i.expires_on,
        score: i.score,
      })),
    // 아래 footer로 바꿔 써서 보이지 않는다(공개 설정의 고친 때는 내 화면 API에 없다)
    updated_at: [...shown.map((p) => p.updated_at), ...items.data.map((i) => i.created_at)].sort().at(-1) ?? '',
  }
  const where = s.slug ? `/p/${s.slug}` : '공개 주소'
  return (
    <div className="pp pp-preview">
      <PublicProfileArticle
        p={view}
        split={split}
        footer={s.is_enabled ? `미리보기 · ${where}에서 이렇게 보입니다` : `미리보기 · 공개 링크를 켜면 ${where}에서 이렇게 보입니다`}
      />
    </div>
  )
}

function PublicProfileDraft({ s }: { s: PublicSettings }) {
  const on = useDraftsOn()
  const value = useDraft('public-profile')
  if (!on) return null
  return (
    <section className="card" aria-label="공개 화면 미리보기">
      <h2>공개 화면 미리보기</h2>
      <p className="muted">
        회의 시안입니다. 공개로 표시한 것으로 공개 화면과 같은 모양을 그립니다.
        {value === 'split' ? ' 프로젝트를 완료와 진행 중(계획 포함) 두 칸으로 나눴습니다.' : ' 지금 공개 화면 그대로입니다.'}
      </p>
      <Preview s={s} split={value === 'split'} />
    </section>
  )
}

export default PublicProfileDraft
