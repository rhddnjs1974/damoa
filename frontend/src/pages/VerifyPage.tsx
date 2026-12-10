// 사람 검증(11/20 6번 묶음, 결정 9: 유사 파일 정답 쌍과 AI 결과 채점 둘 다 팀원이 직접). 팀원(cohort=team)만.
// 1) 유사 파일 정답 쌍: 시스템이 찾은 쌍과 찾지 않은 같은 과목 쌍을 섞어 한 쌍씩. 어느 쪽인지는 서버가 알려 주지 않는다.
// 2) AI 결과 채점: 내 산출물의 처음 결과 항목마다 자료 발췌를 보고 맞음·일부 맞음·틀림. 규칙 근거 확인 결과는 보이지 않는다.
// 정의와 분담은 docs/verification.md
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAiTools } from '../ai/enabled.ts'
import { useState } from 'react'
import {
  getGradableArtifacts,
  getGradingView,
  getLabelBatch,
  getVerificationAccess,
  saveGrade,
  saveLabel,
  type ItemGradeValue,
  type LabelFile,
  type LabelPair,
  type LabelProgress,
  type PairLabelValue,
} from '../api/verification.ts'
import Icon from '../components/Icon.tsx'

const BATCH = 20 // 한 번에 보이는 쌍 수(정한 값, 서버 기본값과 같음)

const LABELS: [PairLabelValue, string, string][] = [
  ['same', '같은 내용', '내용이 같다(이름·형식만 다를 수 있음)'],
  ['version', '판만 다름', '같은 문서의 다른 판(초안과 최종, 고친 판 등)'],
  ['different', '다름', '다른 문서'],
]
const GRADES: [ItemGradeValue, string][] = [
  ['correct', '맞음'],
  ['partial', '일부 맞음'],
  ['wrong', '틀림'],
]
const TOOL_LABEL: Record<string, string> = {
  vocab: '플래시 단어장',
  flowchart: '순서도',
  mindmap: '마인드맵',
  summary: '시험 직전 요약본',
  quiz: '빈칸·예상문제',
  compare: '강의안-필기 교차분석',
}

function size(bytes: number | null): string {
  if (bytes === null) return '크기 모름'
  if (bytes < 1024) return `${bytes}B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)}KB`
  return `${(bytes / 1024 / 1024).toFixed(1)}MB`
}

function PairSide({ f, tag }: { f: LabelFile; tag: string }) {
  return (
    <div className="similar-side">
      <div className="similar-side-head">
        <span className="similar-tag">{tag}</span>
      </div>
      <div className="similar-name">{f.filename}</div>
      <div className="muted">
        {size(f.size_bytes)} · 본문 {f.chars.toLocaleString('ko-KR')}자
      </div>
      {f.preview ? (
        <pre className="verify-preview">{f.preview}</pre>
      ) : (
        <p className="muted">뽑은 본문이 없습니다(그림이나 읽지 못하는 형식). 이름과 크기로 고르세요.</p>
      )}
    </div>
  )
}

function pairKey(p: LabelPair): string {
  return `${p.a.id}|${p.b.id}`
}

function SimilarLabeling() {
  const [round, setRound] = useState(0)
  const [index, setIndex] = useState(0)
  const [chosen, setChosen] = useState<Record<string, PairLabelValue>>({})
  const [progress, setProgress] = useState<LabelProgress | null>(null)
  // 묶음은 받은 그대로 둔다(다시 받으면 무작위로 바뀌므로 창을 다시 볼 때 새로 받지 않음)
  const batch = useQuery({
    queryKey: ['verification', 'batch', round],
    queryFn: () => getLabelBatch(BATCH),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  })
  const save = useMutation({
    mutationFn: ({ pair, label }: { pair: LabelPair; label: PairLabelValue }) => saveLabel(pair.a.id, pair.b.id, label),
    onSuccess: (res, { pair, label }) => {
      setChosen((c) => ({ ...c, [pairKey(pair)]: label }))
      setProgress(res.progress)
      setIndex((i) => i + 1)
    },
  })
  if (batch.isPending) return <p className="placeholder">쌍을 고르는 중…</p>
  if (batch.error) return <p className="status status-error">{batch.error.message}</p>
  const pairs = batch.data.pairs
  const shown = progress ?? batch.data.progress
  const next = () => {
    save.reset()
    setChosen({})
    setIndex(0)
    setRound((r) => r + 1)
  }
  return (
    <section className="card">
      <h2>유사 파일 정답 쌍</h2>
      <p className="muted">
        시스템이 유사 파일로 찾은 쌍과 찾지 않은 같은 과목 파일 쌍을 섞어 보입니다. 어느 쪽인지는 보이지 않습니다. 두 파일이 같은 문서인지만
        고르세요. 고른 답으로 판별의 정밀도(찾은 쌍이 맞았는지)와 재현율(놓친 쌍이 있는지)을 잽니다.
      </p>
      <ul className="verify-defs">
        {LABELS.map(([value, name, hint]) => (
          <li key={value}>
            <strong>{name}</strong>: {hint}
          </li>
        ))}
      </ul>
      <p className="muted">
        지금까지 표시한 쌍 {shown.labeled}개
        {pairs.length > 0 && index < pairs.length && ` · 이번 묶음 ${index + 1}/${pairs.length}`}
      </p>
      {pairs.length === 0 ? (
        <p className="placeholder">표시할 쌍이 없습니다. 과목이 정해진 내 파일이 같은 과목에 두 개 이상 있어야 합니다.</p>
      ) : index >= pairs.length ? (
        <div className="verify-done">
          <p>이번 묶음 {pairs.length}쌍을 모두 표시했습니다.</p>
          <div className="verify-actions">
            <button type="button" onClick={() => setIndex(pairs.length - 1)}>
              마지막 쌍 다시 보기
            </button>
            <button type="button" className="primary" onClick={next}>
              새 묶음 받기
            </button>
          </div>
        </div>
      ) : (
        <PairCard
          key={pairKey(pairs[index])}
          pair={pairs[index]}
          chosen={chosen[pairKey(pairs[index])] ?? null}
          busy={save.isPending}
          onPick={(label) => save.mutate({ pair: pairs[index], label })}
          onBack={index > 0 ? () => setIndex((i) => i - 1) : null}
          onSkip={() => setIndex((i) => i + 1)}
        />
      )}
      {save.error && <p className="status status-error">{save.error.message}</p>}
    </section>
  )
}

function PairCard({
  pair,
  chosen,
  busy,
  onPick,
  onBack,
  onSkip,
}: {
  pair: LabelPair
  chosen: PairLabelValue | null
  busy: boolean
  onPick: (label: PairLabelValue) => void
  onBack: (() => void) | null
  onSkip: () => void
}) {
  return (
    <div className="verify-pair">
      <div className="similar-sides">
        <PairSide f={pair.a} tag="파일 1" />
        <PairSide f={pair.b} tag="파일 2" />
      </div>
      <div className="verify-actions" role="group" aria-label="두 파일의 관계">
        {LABELS.map(([value, name]) => (
          <button
            key={value}
            type="button"
            className={chosen === value ? 'primary' : ''}
            aria-pressed={chosen === value}
            disabled={busy}
            onClick={() => onPick(value)}
          >
            {name}
          </button>
        ))}
      </div>
      <div className="verify-actions verify-nav">
        {onBack && (
          <button type="button" className="link-button" onClick={onBack} disabled={busy}>
            이전 쌍
          </button>
        )}
        <button type="button" className="link-button" onClick={onSkip} disabled={busy}>
          모르겠음, 건너뛰기
        </button>
      </div>
    </div>
  )
}

function GradeArtifact({ id, onBack }: { id: string; onBack: () => void }) {
  const queryClient = useQueryClient()
  const view = useQuery({ queryKey: ['verification', 'grading', id], queryFn: () => getGradingView(id) })
  const [local, setLocal] = useState<Record<string, ItemGradeValue>>({})
  const save = useMutation({
    mutationFn: ({ key, grade }: { key: string; grade: ItemGradeValue }) => saveGrade(id, key, grade),
    onSuccess: (_, { key, grade }) => setLocal((l) => ({ ...l, [key]: grade })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['verification', 'artifacts'] }),
  })
  if (view.isPending) return <p className="placeholder">항목과 자료 발췌를 불러오는 중…</p>
  if (view.error) return <p className="status status-error">{view.error.message}</p>
  const v = view.data
  const gradeOf = (key: string, server: ItemGradeValue | null) => local[key] ?? server
  const done = v.items.filter((i) => gradeOf(i.key, i.grade)).length
  return (
    <section className="card">
      <button type="button" className="link-button" onClick={onBack}>
        <Icon name="arrow-left" /> 산출물 목록
      </button>
      <h2>
        {v.title} <span className="muted">({TOOL_LABEL[v.tool] ?? v.tool})</span>
      </h2>
      <p className="muted">
        처음 만든 결과의 항목 {v.items.length}개 중 {done}개 채점. 발췌는 넣은 자료에서 항목의 낱말이 가장 많이 겹치는 부분이고, 자료 전체가
        아닙니다. 자료에 없어도 내용이 맞으면 맞음입니다.
        {v.missing_sources > 0 && ` 넣은 자료 ${v.missing_sources}개는 지워져 발췌에 쓰지 못했습니다.`}
      </p>
      <ol className="verify-items">
        {v.items.map((item) => {
          const current = gradeOf(item.key, item.grade)
          return (
            <li key={item.key} className="verify-item">
              <div className="verify-item-text">{item.text}</div>
              {item.excerpts.length === 0 ? (
                <p className="muted">넣은 자료에서 겹치는 부분을 찾지 못했습니다.</p>
              ) : (
                item.excerpts.map((e, n) => (
                  <blockquote key={n} className="verify-excerpt">
                    <div className="muted">
                      {e.side === 'notes' ? '내 필기' : '자료'}: {e.title}
                    </div>
                    {e.text}
                  </blockquote>
                ))
              )}
              <div className="verify-actions" role="group" aria-label="이 항목 채점">
                {GRADES.map(([value, name]) => (
                  <button
                    key={value}
                    type="button"
                    className={current === value ? 'primary' : ''}
                    aria-pressed={current === value}
                    disabled={save.isPending}
                    onClick={() => save.mutate({ key: item.key, grade: value })}
                  >
                    {name}
                  </button>
                ))}
              </div>
            </li>
          )
        })}
      </ol>
      {save.error && <p className="status status-error">{save.error.message}</p>}
    </section>
  )
}

function AiGrading() {
  const [selected, setSelected] = useState<string | null>(null)
  const list = useQuery({ queryKey: ['verification', 'artifacts'], queryFn: getGradableArtifacts })
  if (selected) return <GradeArtifact id={selected} onBack={() => setSelected(null)} />
  if (list.isPending) return <p className="placeholder">불러오는 중…</p>
  if (list.error) return <p className="status status-error">{list.error.message}</p>
  const arts = list.data.artifacts
  return (
    <section className="card">
      <h2>AI 결과 채점</h2>
      <p className="muted">
        내 AI 산출물을 골라 항목(용어, 단계, 정답 등)마다 맞음·일부 맞음·틀림을 고릅니다. 처음 만든 결과 기준이라 고친 항목도 AI가 만든
        그대로 보입니다. 시연 합성 산출물과 11/19 전에 고친 산출물은 처음 결과를 몰라 빠집니다.
      </p>
      {arts.length === 0 ? (
        <p className="placeholder">채점할 AI 산출물이 없습니다. AI 학습 도구로 하나 만들면 여기 보입니다.</p>
      ) : (
        <ul className="verify-list">
          {arts.map((a) => (
            <li key={a.id}>
              <button type="button" className="link-button" onClick={() => setSelected(a.id)}>
                {a.title}
              </button>
              <span className="muted">
                {' '}
                {TOOL_LABEL[a.tool] ?? a.tool} · 항목 {a.items}개 중 {a.graded}개 채점
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function VerifyPage() {
  const [pickedTab, setTab] = useState<'similar' | 'ai'>('similar')
  const ai = useAiTools() // AI 학습 도구를 끄면(11/26 기본) AI 결과 채점 탭을 숨긴다(서버도 404)
  const tab = ai ? pickedTab : 'similar'
  const access = useQuery({ queryKey: ['verification', 'access'], queryFn: getVerificationAccess, staleTime: 5 * 60_000 })
  if (access.isPending) return <div className="page">불러오는 중…</div>
  if (!access.data?.allowed) {
    return (
      <div className="page">
        <h1>검증</h1>
        <p className="status status-error">{access.error ? access.error.message : '팀원만 쓸 수 있습니다.'}</p>
      </div>
    )
  }
  return (
    <div className="page">
      <div className="page-head">
        <h1>검증</h1>
        <p className="lead">
          {ai
            ? '유사 파일 판별과 AI 결과가 맞는지 팀원이 직접 표시합니다. 내 파일과 내 산출물만 보이고, 관리자 지표에는 합친 수와 비율만 나갑니다.'
            : '유사 파일 판별이 맞는지 팀원이 직접 표시합니다. 내 파일만 보이고, 관리자 지표에는 합친 수와 비율만 나갑니다.'}
        </p>
      </div>
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'similar'} className={tab === 'similar' ? 'active' : ''} onClick={() => setTab('similar')}>
          유사 파일 정답 쌍
        </button>
        {ai && (
          <button type="button" role="tab" aria-selected={tab === 'ai'} className={tab === 'ai' ? 'active' : ''} onClick={() => setTab('ai')}>
            AI 결과 채점
          </button>
        )}
      </div>
      {tab === 'similar' ? <SimilarLabeling /> : <AiGrading />}
    </div>
  )
}

export default VerifyPage
