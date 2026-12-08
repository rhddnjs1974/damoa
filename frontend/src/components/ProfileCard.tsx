// 프로필 카드(11/19 후보 22). 포트폴리오 맨 위: 이름, 희망 직무, 한 줄 소개, 기술 태그, 수상·자격·어학·프로젝트 개수.
// 그 자리에서 고친다. 기술 태그는 직접 넣거나 프로젝트 '사용 기술'에서 모은 제안을 눌러 넣는다.
// 공개 링크가 켜져 있으면 희망 직무·한 줄 소개·기술 태그가 공개 프로필 머리에도 나온다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type KeyboardEvent } from 'react'
import { getProfileCard, getProfileItems, getProjects, saveProfileCard, type ProfileCard as Card } from '../api/client.ts'
import SourceBadge from './SourceBadge.tsx'
import Icon from './Icon.tsx'

const MAX_TAGS = 20
const MAX_TAG_CHARS = 30

// 고치는 중인 값. 사용자가 손댄 칸만 담고(태그 입력 칸 tag는 늘), 저장할 때도 그 칸만 보낸다.
// 손대지 않은 칸은 카드의 지금 값을 보인다(공개 프로필 탭에서 한 줄 소개를 바꿔도 옛 값으로 덮어쓰지 않게, 11/19 검토 10)
type Draft = { desired_role?: string; headline?: string; skill_tags?: string[]; tag: string }
type Shown = { desired_role: string; headline: string; skill_tags: string[]; tag: string }

function addTag(tags: string[], raw: string): string[] {
  const tag = raw.replace(/^[\s#\-*·•]+/, '').trim().replace(/\s+/g, ' ').slice(0, MAX_TAG_CHARS)
  if (!tag || tags.length >= MAX_TAGS || tags.some((t) => t.toLowerCase() === tag.toLowerCase())) return tags
  return [...tags, tag]
}

function ProfileCard() {
  const queryClient = useQueryClient()
  const card = useQuery({ queryKey: ['profile-card'], queryFn: getProfileCard })
  // 개수는 탭에서 이미 받는 목록으로 센다(등록·지우기 직후에도 맞게). 목록이 아직 없으면 카드 응답의 개수
  const items = useQuery({ queryKey: ['profile-items'], queryFn: getProfileItems })
  const projects = useQuery({ queryKey: ['projects'], queryFn: getProjects })
  const [draft, setDraft] = useState<Draft | null>(null)
  const save = useMutation({
    mutationFn: ({ d, tags }: { d: Draft; tags: string[] }) => {
      const body: Parameters<typeof saveProfileCard>[0] = {}
      if (d.desired_role !== undefined) body.desired_role = d.desired_role.trim() || null
      if (d.headline !== undefined) body.headline = d.headline.trim() || null
      // 태그 칸에 적어 두고 넣지 않은 글도 함께 넣는다
      if (d.skill_tags !== undefined || d.tag.trim()) body.skill_tags = addTag(d.skill_tags ?? tags, d.tag)
      return saveProfileCard(body)
    },
    onSuccess: (data: Card) => {
      queryClient.setQueryData(['profile-card'], data)
      void queryClient.invalidateQueries({ queryKey: ['public-settings'] }) // 한 줄 소개는 공개 프로필 탭과 같은 칸
      setDraft(null)
    },
  })

  if (card.isPending) return <section className="card pf-profile" aria-label="프로필 카드"><p className="placeholder">불러오는 중…</p></section>
  if (card.error || !card.data) return <p className="status status-error">{card.error?.message}</p>
  const c = card.data
  const counts =
    items.data && projects.data
      ? {
          awards: items.data.filter((i) => i.kind === 'AWARD').length,
          certifications: items.data.filter((i) => i.kind === 'CERTIFICATION').length,
          languages: items.data.filter((i) => i.kind === 'LANGUAGE_SCORE').length,
          projects: projects.data.filter((p) => p.status !== 'ARCHIVED' && p.in_portfolio !== false).length, // 12/8 포트폴리오에 넣은 것만(서버 counts와 같음)
        }
      : c.counts
  const stats = [
    { label: '수상', n: counts.awards },
    { label: '자격증', n: counts.certifications },
    { label: '어학', n: counts.languages },
    { label: '프로젝트', n: counts.projects },
  ]
  const edit = (patch: Partial<Draft>) => setDraft((d) => ({ ...(d ?? { tag: '' }), ...patch }))
  const view: Shown | null = draft && {
    desired_role: draft.desired_role ?? c.desired_role ?? '',
    headline: draft.headline ?? c.headline ?? '',
    skill_tags: draft.skill_tags ?? c.skill_tags,
    tag: draft.tag,
  }

  return (
    <section className="card pf-profile" aria-label="프로필 카드">
      <div className="pf-profile-top">
        <div className="avatar pf-profile-avatar" aria-hidden="true">
          {c.name.slice(0, 1)}
        </div>
        <div className="pf-profile-who">
          <strong className="pf-profile-name">{c.name}</strong>
          {!draft && (
            <>
              {c.desired_role ? <span className="pf-profile-role">{c.desired_role}</span> : <span className="muted">희망 직무를 적어 보세요</span>}
              {c.headline && <span className="pf-profile-headline">{c.headline}</span>}
            </>
          )}
        </div>
        <span className={`badge ${c.is_public ? 'badge-ok' : 'badge-muted'}`}title="공개 링크가 켜져 있으면 희망 직무·한 줄 소개·기술 태그가 공개 프로필에도 보입니다">
          {c.is_public ? '공개 중' : '나만 보기'}
        </span>
        {!draft && (
          <button type="button" aria-label="프로필 카드 고치기" onClick={() => edit({})}>
            고치기
          </button>
        )}
      </div>

      {!draft && (
        <>
          {c.skill_tags.length > 0 ? (
            <ul className="pf-tags" aria-label="기술 태그">
              {c.skill_tags.map((t) => (
                <li key={t} className="pf-tag">
                  {t}
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted pf-profile-empty">
              기술 태그가 없습니다.{c.tag_suggestions.length > 0 && ` 프로젝트 '사용 기술'에서 ${c.tag_suggestions.length}개를 찾았습니다. '고치기'에서 넣을 수 있습니다.`}
            </p>
          )}
        </>
      )}

      {draft && view && (
        <form
          className="form pf-profile-form"
          aria-label="프로필 카드 고치기"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate({ d: draft, tags: c.skill_tags })
          }}
        >
          <p className={c.is_public ? 'status status-warn' : 'hint'}>
            {c.is_public
              ? '공개 링크가 켜져 있어, 저장하면 희망 직무·한 줄 소개·기술 태그가 공개 화면에도 바로 보입니다.'
              : '공개 링크를 켜면 희망 직무·한 줄 소개·기술 태그가 공개 화면에도 보입니다.'}
          </p>
          <label>
            희망 직무
            <input value={view.desired_role} onChange={(e) => edit({ desired_role: e.target.value })} maxLength={100} placeholder="예: 백엔드 개발자" />
          </label>
          <label>
            한 줄 소개
            <input value={view.headline} onChange={(e) => edit({ headline: e.target.value })} maxLength={255} placeholder="예: 서버와 데이터를 다루는 일을 공부합니다" />
            <span className="hint">공개 프로필 탭의 '한 줄 소개'와 같은 칸입니다.</span>
          </label>
          <div className="pf-tag-edit">
            <span className="pf-tag-label">기술 태그 <SourceBadge kind="user" /></span>
            {view.skill_tags.length > 0 && (
              <ul className="pf-tags">
                {view.skill_tags.map((t) => (
                  <li key={t} className="pf-tag">
                    {t}
                    <button
                      type="button"
                      className="pf-tag-x"
                      aria-label={`${t} 태그 빼기`}
                      onClick={() => edit({ skill_tags: view.skill_tags.filter((x) => x !== t) })}
                    >
                      <Icon name="close" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <div className="pf-tag-add">
              <input
                aria-label="기술 태그 넣기"
                value={view.tag}
                maxLength={MAX_TAG_CHARS + 5}
                placeholder="예: React (Enter 또는 쉼표로 넣기)"
                disabled={view.skill_tags.length >= MAX_TAGS}
                onChange={(e) => {
                  const value = e.target.value
                  if (value.includes(',')) {
                    const parts = value.split(',')
                    const last = parts.pop() ?? ''
                    edit({ skill_tags: parts.reduce(addTag, view.skill_tags), tag: last })
                  } else edit({ tag: value })
                }}
                onKeyDown={(e: KeyboardEvent<HTMLInputElement>) => {
                  if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                    e.preventDefault() // 폼 저장 대신 태그 넣기(한글 조합 중 Enter는 무시)
                    edit({ skill_tags: addTag(view.skill_tags, view.tag), tag: '' })
                  }
                }}
              />
              <button type="button" onClick={() => edit({ skill_tags: addTag(view.skill_tags, view.tag), tag: '' })}>
                넣기
              </button>
            </div>
            <span className="hint">
              {MAX_TAGS}개까지, 하나에 {MAX_TAG_CHARS}자까지.
            </span>
            {(() => {
              const left = c.tag_suggestions.filter((s) => !view.skill_tags.some((t) => t.toLowerCase() === s.toLowerCase()))
              if (left.length === 0) return null
              return (
                <div className="pf-tag-suggest">
                  <span className="muted">
                    프로젝트 '사용 기술'에서 <SourceBadge kind="damoa" />
                  </span>
                  {left.map((s) => (
                    <button
                      key={s}
                      type="button"
                      className="pf-tag pf-tag-button"
                      aria-label={`${s} 태그 넣기`}
                      disabled={view.skill_tags.length >= MAX_TAGS}
                      onClick={() => edit({ skill_tags: addTag(view.skill_tags, s) })}
                    >
                      <Icon name="plus" /> {s}
                    </button>
                  ))}
                </div>
              )
            })()}
          </div>
          {save.error && <p className="status status-error">{save.error.message}</p>}
          <div className="pf-form-actions">
            <button type="submit" className="primary" disabled={save.isPending}>
              {save.isPending ? '저장 중…' : '카드 저장'}
            </button>
            <button type="button" onClick={() => setDraft(null)}>
              취소
            </button>
          </div>
        </form>
      )}

      <ul className="pf-stats" aria-label="모아 둔 개수">
        {stats.map((s) => (
          <li key={s.label}>
            <strong>{s.n}</strong>
            <span className="muted">{s.label}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export default ProfileCard
