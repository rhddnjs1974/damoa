// '회의 시안' 화면(/drafts, 11/21 8번 묶음). 팀원만. 시안 보기를 켜고 끄고, 시안마다 고른 값과 그 화면으로 가는 링크를 둔다.
// 로고 시안은 이 화면에서 세 안을 나란히 본다(LogoDrafts, 다른 파일).
import { Link } from 'react-router-dom'
import { useAiTools } from '../ai/enabled.ts'
import { DRAFTS, pickDraft, setDraftsOn, useDraftsOn, useIsTeam, useDraft, useTeamMenu, type DraftDef } from './drafts.ts'
import LogoDrafts from './LogoDrafts.tsx'

function DraftRow({ def }: { def: DraftDef }) {
  const value = useDraft(def.key)
  return (
    <li className="draft-row">
      <div className="draft-row-head">
        <strong>{def.title}</strong>
        <span className="muted">{def.where}</span>
        {def.key === 'logo' ? (
          <a href="#logo-drafts">아래 로고 시안 보기</a>
        ) : (
          <Link to={def.path} aria-label={`${def.title} 화면으로 가기`}>
            화면으로 가기
          </Link>
        )}
      </div>
      <div className="segmented small" role="group" aria-label={`${def.title} 시안 고르기`}>
        {def.options.map((o) => (
          <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => pickDraft(def.key, o.value)}>
            {o.label}
          </button>
        ))}
      </div>
      <ul className="draft-notes muted">
        {def.options
          .filter((o) => o.value !== 'now')
          .map((o) => (
            <li key={o.value}>
              {o.label}: {o.note}
            </li>
          ))}
      </ul>
    </li>
  )
}

function DraftsPage() {
  const team = useIsTeam()
  const menu = useTeamMenu()
  const on = useDraftsOn()
  const ai = useAiTools() // AI 학습 도구를 끄면(11/26 기본) 도구 결과 보기 시안을 빼고 보인다
  if (!team) return <p className="muted">회의 시안은 팀원만 볼 수 있습니다.</p>
  if (!menu) return <p className="muted">설정에서 '팀 메뉴 보기'를 켜면 회의 시안을 볼 수 있습니다.</p>
  return (
    <div className="page drafts-page">
      <h1>회의 시안</h1>
      <p className="muted">
        팀 회의에서 고를 새 보기 시안입니다. 시안 보기를 켜면 시안이 있는 화면 위에 바꾸는 줄이 뜨고, 지금 화면과 시안을 바꿔 가며 볼 수
        있습니다. 고른 값은 이 브라우저에만 남고 다른 사람 화면에는 영향이 없습니다. 회의에서 고른 안은 다음 묶음에서 기본 화면으로 바꿉니다.
      </p>
      <label className="draft-toggle">
        <input type="checkbox" checked={on} onChange={(e) => setDraftsOn(e.target.checked)} /> 시안 보기 켜기
      </label>
      {on && (
        <>
          <ul className="draft-list">
            {DRAFTS.filter((d) => ai || !d.path.startsWith('/tools/')).map((d) => (
              <DraftRow key={d.key} def={d} />
            ))}
          </ul>
          <LogoDrafts />
        </>
      )}
    </div>
  )
}

export default DraftsPage
