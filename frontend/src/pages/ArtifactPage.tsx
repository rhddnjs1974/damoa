// 산출물 보기·고치기·풀기(C안, 11/16). AI가 만든 결과는 사용자가 고칠 수 있고(고친 표시가 남음),
// 단어장 퀴즈와 빈칸·예상문제는 이 화면에서 규칙으로 채점한다(AI를 다시 부르지 않음).
// 정확도 검증(11/19): 항목마다 '자료에서 찾음/못 찾음'(만들 때 규칙으로 확인한 결과)과 '틀림' 표시 버튼.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  deleteArtifact,
  flagArtifactItem,
  getArtifact,
  patchArtifact,
  recordAttempt,
  recordReuse,
  type ArtifactItem,
  type ArtifactQuality,
  type ArtifactReview,
  type CompareData,
  type FlowData,
  type MindData,
  type QuizData,
  type SummaryData,
  type VocabData,
} from '../api/client.ts'
import { track } from '../analytics.ts'
import { ExportMenu, PrintSheet } from '../components/ExportMenu.tsx'
import type { QuizPart } from '../export/blocks.ts'
import Icon from '../components/Icon.tsx'
import DraftSwitch from '../drafts/DraftSwitch.tsx'
import { useDraft } from '../drafts/drafts.ts'
import QuizOneByOne from '../drafts/QuizOneByOne.tsx'
import VocabStudy from '../drafts/VocabStudy.tsx'
import { CompareSideBySide, FlowDiagram, MindDiagram, SummaryOutline } from '../drafts/ToolViewDrafts.tsx'

const TOOL_LABEL: Record<string, string> = {
  vocab: '플래시 단어장',
  flowchart: '순서도',
  mindmap: '마인드맵',
  summary: '단권화 요약본',
  quiz: '빈칸·예상문제',
  compare: '강의안-필기 교차분석',
}
const MENU_OF: Record<string, string> = { vocab: 'vocab', flowchart: 'visual', mindmap: 'visual', summary: 'summary', quiz: 'quiz', compare: 'compare' }

type SaveData = (data: unknown) => void

// ---------------- 정확도 검증 표시 ----------------

type ItemReview = {
  grounding: Record<string, boolean> | null // 처음 항목 키 → 자료에서 찾았는지(예전 산출물은 null)
  origin: Record<string, string> | null // 지금 항목 키 → 그대로 남은 처음 항목 키(고친 적이 없으면 null)
  flags: Record<string, string>
  flag: (key: string, wrong: boolean) => void
  busy: boolean
}
const ReviewContext = createContext<ItemReview | null>(null)

// 항목 하나의 근거 확인 결과와 '틀림' 버튼. 사용자가 직접 고친 항목은 AI 결과가 아니므로 보이지 않는다
// 처음 결과의 항목 키(예: cards.2, nodes.7)로 그 항목의 짧은 이름(고치거나 뺀 항목의 틀림 표시 목록용)
function itemLabel(data: unknown, key: string): string {
  const [name, idx] = key.split('.')
  const list = (data as Record<string, unknown> | null)?.[name]
  if (!Array.isArray(list)) return key
  const item: unknown = name === 'nodes' ? list.find((n: { id?: number } | null) => String(n?.id) === idx) : list[Number(idx)]
  if (typeof item === 'string') return item.slice(0, 40)
  const o = (item ?? {}) as Record<string, unknown>
  const text = ['term', 'text', 'heading', 'sentence', 'question', 'concept', 'point', 'lecture'].map((f) => o[f]).find((v) => typeof v === 'string' && v)
  return typeof text === 'string' ? text.slice(0, 40) : key
}

function ItemCheck({ k }: { k: string }) {
  const r = useContext(ReviewContext)
  if (!r) return null
  const orig = r.origin ? r.origin[k] : k
  if (orig === undefined) return null
  const found = r.grounding?.[orig]
  const flagged = orig in r.flags
  return (
    <span className="item-check no-print">
      {found !== undefined && <span className={`ground ${found ? 'ground-yes' : 'ground-no'}`}>{found ? '자료에서 찾음' : '자료에서 못 찾음'}</span>}
      <button
        type="button"
        className={`link-button flag-btn${flagged ? ' flagged' : ''}`}
        aria-pressed={flagged}
        disabled={r.busy}
        title={flagged ? '틀림 표시를 지웁니다' : 'AI가 틀리게 만든 항목이면 눌러 주세요(내용은 바뀌지 않음)'}
        onClick={() => r.flag(orig, !flagged)}
      >
        {flagged ? '틀림 표시함 · 취소' : '틀림'}
      </button>
    </span>
  )
}

// ---------------- 단어장 ----------------

function rng(seed: number): () => number {
  let t = seed >>> 0
  return () => {
    t = (t + 0x6d2b79f5) >>> 0
    let r = Math.imul(t ^ (t >>> 15), 1 | t)
    r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r
    return ((r ^ (r >>> 14)) >>> 0) / 4294967296
  }
}

function shuffle<T>(items: T[], seed: number): T[] {
  const a = [...items]
  const next = rng(seed)
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(next() * (i + 1))
    ;[a[i], a[j]] = [a[j], a[i]]
  }
  return a
}

function VocabQuiz({ data, onDone }: { data: VocabData; onDone: (total: number, correct: number) => void }) {
  // 판마다 카드 10장을 골라 묻고, 보기는 뜻이 겹치지 않게(검토: 같은 뜻 보기가 둘이거나 앞 10장만 묻던 문제)
  const [round, setRound] = useState(1)
  const qs = useMemo(() => {
    const cards = data.cards
    return shuffle(cards, round * 7919).slice(0, 10).map((c, i) => {
      const seen = new Set([c.definition])
      const others: string[] = []
      for (const x of shuffle(cards, round * 31 + i)) {
        if (others.length === 3) break
        if (!seen.has(x.definition)) {
          seen.add(x.definition)
          others.push(x.definition)
        }
      }
      return { key: `${i}-${c.term}`, term: c.term, choices: shuffle([c.definition, ...others], round * 131 + i), answer: c.definition }
    })
  }, [data.cards, round])
  const [picks, setPicks] = useState<(string | null)[]>(() => Array(10).fill(null))
  const [graded, setGraded] = useState(false)
  const correct = qs.filter((q, i) => picks[i] === q.answer).length
  return (
    <div className="quiz">
      <p className="muted">퀴즈는 카드에서 규칙으로 만듭니다(AI 호출 없음). 뜻으로 알맞은 것을 고르세요.</p>
      <ol className="quiz-list">
        {qs.map((q, i) => (
          <li key={q.key} className="quiz-item">
            <fieldset className="quiz-group">
              <legend>{q.term}</legend>
              {q.choices.map((c, k) => (
                <label key={k} className={`check quiz-choice${graded && c === q.answer ? ' right' : ''}${graded && picks[i] === c && c !== q.answer ? ' wrong' : ''}`}>
                  <input type="radio" name={`v${round}-${i}`} checked={picks[i] === c} disabled={graded} onChange={() => setPicks(picks.map((p, j) => (j === i ? c : p)))} /> {c}
                  {graded && c === q.answer && <span className="quiz-mark"> · 정답</span>}
                  {graded && picks[i] === c && c !== q.answer && <span className="quiz-mark"> · 내 답(틀림)</span>}
                </label>
              ))}
            </fieldset>
          </li>
        ))}
      </ol>
      {graded ? (
        <p className="quiz-score">
          {qs.length}문제 중 {correct}개 맞힘{' '}
          <button type="button" onClick={() => { setRound((r) => r + 1); setPicks(Array(10).fill(null)); setGraded(false) }}>다른 문제로 다시</button>
        </p>
      ) : (
        <button type="button" className="primary" disabled={picks.slice(0, qs.length).some((p) => p === null)} onClick={() => { setGraded(true); onDone(qs.length, correct) }}>
          채점
        </button>
      )}
    </div>
  )
}

function VocabView({ data, editing, save, onAttempt }: { data: VocabData; editing: boolean; save: SaveData; onAttempt: (t: number, c: number) => void }) {
  const [flipped, setFlipped] = useState<Set<number>>(new Set())
  const [rows, setRows] = useState(data.cards)
  const [quiz, setQuiz] = useState(false)
  if (editing) {
    return (
      <div className="art-edit">
        {rows.map((c, i) => (
          <div key={i} className="art-edit-row">
            <input aria-label={`용어 ${i + 1}`} value={c.term} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, term: e.target.value } : x)))} />
            <textarea aria-label={`뜻 ${i + 1}`} rows={2} value={c.definition} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, definition: e.target.value } : x)))} />
            <button type="button" className="link-button" onClick={() => setRows(rows.filter((_, j) => j !== i))}>빼기</button>
          </div>
        ))}
        <button type="button" onClick={() => setRows([...rows, { term: '', definition: '', example: '' }])}>카드 추가</button>{' '}
        <button type="button" className="primary" disabled={rows.some((r) => !r.term.trim() || !r.definition.trim()) || rows.length === 0} onClick={() => save({ ...data, cards: rows })}>
          저장
        </button>
      </div>
    )
  }
  return (
    <>
      <div className="pf-head">
        <span className="muted">카드 {data.cards.length}장 · 눌러서 뒤집기</span>
        <button type="button" disabled={data.cards.length < 4} onClick={() => setQuiz((v) => !v)}>
          {quiz ? '카드로 돌아가기' : data.cards.length < 4 ? '퀴즈는 카드 4장부터' : '퀴즈 풀기'}
        </button>
      </div>
      {quiz ? (
        <VocabQuiz data={data} onDone={onAttempt} />
      ) : (
        <ul className="vocab-grid">
          {data.cards.map((c, i) => (
            <li key={i}>
              <button
                type="button"
                className={`vocab-card${flipped.has(i) ? ' flipped' : ''}`}
                aria-pressed={flipped.has(i)}
                onClick={() => {
                  const n = new Set(flipped)
                  if (n.has(i)) n.delete(i)
                  else n.add(i)
                  setFlipped(n)
                }}
              >
                {flipped.has(i) ? (
                  <>
                    <span>{c.definition}</span>
                    {c.example && <span className="muted vocab-ex">예: {c.example}</span>}
                  </>
                ) : (
                  <strong>{c.term}</strong>
                )}
              </button>
              <ItemCheck k={`cards.${i}`} />
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

// ---------------- 순서도·마인드맵 ----------------

const STEP_KIND: Record<FlowData['steps'][number]['kind'], string> = { start: '시작', process: '처리', decision: '판단', end: '끝' }

// 회의 시안(8번 묶음)에서 보기 시안이 항목별 근거·틀림 표시를 그대로 쓰게 넘긴다
const itemCheck = (k: string) => <ItemCheck k={k} />

function FlowView({ data, editing, save }: { data: FlowData; editing: boolean; save: SaveData }) {
  const look = useDraft('tool-visual')
  const [rows, setRows] = useState(data.steps)
  if (editing) {
    return (
      <div className="art-edit">
        {rows.map((s, i) => (
          <div key={i} className="art-edit-row">
            <select aria-label={`단계 ${i + 1} 종류`} value={s.kind} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, kind: e.target.value as typeof s.kind } : x)))}>
              {Object.entries(STEP_KIND).map(([k, v]) => (
                <option key={k} value={k}>{v}</option>
              ))}
            </select>
            <input aria-label={`단계 ${i + 1}`} value={s.text} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} />
            <button type="button" className="link-button" onClick={() => setRows(rows.filter((_, j) => j !== i))}>빼기</button>
            {s.kind === 'decision' && (
              <input
                className="flow-no-input"
                aria-label={`단계 ${i + 1} 아니오일 때`}
                placeholder="아니오일 때 할 일(예: 2단계로 돌아간다). 다음 단계는 '예'일 때"
                value={s.no ?? ''}
                onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, no: e.target.value } : x)))}
              />
            )}
          </div>
        ))}
        <button type="button" onClick={() => setRows([...rows, { text: '', kind: 'process', no: '' }])}>단계 추가</button>{' '}
        <button type="button" className="primary" disabled={rows.length < 2 || rows.some((r) => !r.text.trim())} onClick={() => save({ ...data, steps: rows })}>
          저장
        </button>
      </div>
    )
  }
  const list = (
    <ol className="flow" aria-label="순서도">
      {data.steps.map((s, i) => (
        <li key={i} className={`flow-step flow-${s.kind}`}>
          <span className="flow-box">
            {/* '아니오 → 5단계로 돌아간다'처럼 번호로 가리키므로 번호를 보인다(목록 번호는 꾸밈으로 꺼 둠) */}
            <span className="flow-num">{i + 1}</span>
            <span className="sr-only">{STEP_KIND[s.kind]}: </span>
            {s.text}
          </span>
          <ItemCheck k={`steps.${i}`} />
          {s.kind === 'decision' && s.no?.trim() && <span className="flow-no">아니오 → {s.no}</span>}
          {i < data.steps.length - 1 && (
            <span className="flow-arrow" aria-hidden="true">
              <Icon name="arrow-down" />
              {s.kind === 'decision' && ' 예'}
            </span>
          )}
        </li>
      ))}
    </ol>
  )
  return look === 'diagram' ? <FlowDiagram data={data}>{list}</FlowDiagram> : list
}

function MindBranch({ nodes, parent, seen }: { nodes: MindData['nodes']; parent: number; seen: Set<number> }) {
  const kids = nodes.filter((n) => n.parent === parent && !seen.has(n.id))
  if (kids.length === 0) return null
  const next = new Set([...seen, ...kids.map((k) => k.id)]) // 고리가 있어도 끝없이 그리지 않게
  return (
    <ul className="mind-branch">
      {kids.map((n, i) => (
        <li key={`${n.id}-${i}`}>
          <span className="mind-node">{n.text}</span> <ItemCheck k={`nodes.${n.id}`} />
          <MindBranch nodes={nodes} parent={n.id} seen={next} />
        </li>
      ))}
    </ul>
  )
}

function descendants(rows: MindData['nodes'], id: number): Set<number> {
  const out = new Set<number>()
  const stack = [id]
  while (stack.length) {
    const cur = stack.pop()!
    for (const r of rows) {
      if (r.parent === cur && !out.has(r.id)) {
        out.add(r.id)
        stack.push(r.id)
      }
    }
  }
  return out
}

function MindView({ data, editing, save }: { data: MindData; editing: boolean; save: SaveData }) {
  const look = useDraft('tool-visual')
  const [rows, setRows] = useState(data.nodes)
  if (editing) {
    return (
      <div className="art-edit">
        {rows.map((n, i) => (
          <div key={n.id} className="art-edit-row">
            <select
              aria-label={`${n.text} 위 노드`}
              value={n.parent}
              onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, parent: Number(e.target.value) } : x)))}
            >
              <option value={0}>가운데 주제</option>
              {rows.filter((x) => x.id !== n.id && !descendants(rows, n.id).has(x.id)).map((x) => (
                <option key={x.id} value={x.id}>{x.text.slice(0, 30)}</option>
              ))}
            </select>
            <input aria-label={`노드 ${i + 1}`} value={n.text} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} />
            <button
              type="button"
              className="link-button"
              onClick={() => setRows(rows.filter((x) => x.id !== n.id).map((x) => (x.parent === n.id ? { ...x, parent: 0 } : x)))}
            >
              빼기
            </button>
          </div>
        ))}
        <button type="button" onClick={() => setRows([...rows, { id: Math.max(0, ...rows.map((r) => r.id)) + 1, parent: 0, text: '' }])}>노드 추가</button>{' '}
        <button type="button" className="primary" disabled={rows.length === 0 || rows.some((r) => !r.text.trim())} onClick={() => save({ ...data, nodes: rows })}>
          저장
        </button>
      </div>
    )
  }
  // 가운데에서 닿지 않는 노드(예전 저장분)는 가운데 아래에 보인다(말없이 사라지지 않게)
  const reach = descendants(data.nodes, 0)
  const shown = data.nodes.map((n) => (reach.has(n.id) ? n : { ...n, parent: 0 }))
  const list = (
    <div className="mind" aria-label="마인드맵">
      <span className="mind-root">{data.title}</span>
      <MindBranch nodes={shown} parent={0} seen={new Set()} />
    </div>
  )
  return look === 'diagram' ? <MindDiagram data={data}>{list}</MindDiagram> : list
}

// ---------------- 요약본 ----------------

function SummaryView({ data, editing, save, onPrint }: { data: SummaryData; editing: boolean; save: SaveData; onPrint: () => void }) {
  const look = useDraft('tool-summary')
  const [rows, setRows] = useState(data.sections.map((s) => ({ heading: s.heading, text: s.points.join('\n') })))
  // 손대지 않은 주제는 처음 그대로 보낸다(앞뒤 공백·빈 줄 정리 때문에 '바뀜'으로 세지 않게)
  const toSection = (r: { heading: string; text: string }, i: number) => {
    const o = data.sections[i]
    if (o && r.heading === o.heading && r.text === o.points.join('\n')) return o
    return { heading: r.heading.trim(), points: r.text.split('\n').map((x) => x.trim()).filter(Boolean) }
  }
  if (editing) {
    return (
      <div className="art-edit">
        {rows.map((s, i) => (
          <div key={i} className="art-edit-block">
            <input aria-label={`주제 ${i + 1}`} value={s.heading} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, heading: e.target.value } : x)))} />
            <textarea aria-label={`주제 ${i + 1} 내용(한 줄에 하나)`} rows={5} value={s.text} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))} />
          </div>
        ))}
        <button
          type="button"
          className="primary"
          disabled={rows.some((r) => !r.heading.trim() || !r.text.trim())}
          onClick={() =>
            save({ ...data, sections: rows.map(toSection) })
          }
        >
          저장
        </button>
      </div>
    )
  }
  if (look === 'outline') return <SummaryOutline data={data} check={itemCheck} onPrint={onPrint} />
  return (
    <article className="summary">
      {data.sections.map((s, i) => (
        <section key={i}>
          <h3>
            {s.heading} <ItemCheck k={`sections.${i}`} />
          </h3>
          <ul>
            {s.points.map((p, j) => (
              <li key={j}>{p}</li>
            ))}
          </ul>
        </section>
      ))}
      {data.key_terms.length > 0 && (
        <p className="summary-terms">
          <strong>꼭 외울 용어</strong>{' '}
          {data.key_terms.map((t, i) => (
            <span key={i} className="summary-term">
              {i > 0 && ' · '}
              {t} <ItemCheck k={`key_terms.${i}`} />
            </span>
          ))}
        </p>
      )}
      {/* 위 '파일로 내려받기'의 인쇄와 같은 인쇄 꼴(11/19) */}
      <button type="button" className="no-print" onClick={onPrint}>
        인쇄·PDF로 저장
      </button>
    </article>
  )
}

// ---------------- 빈칸·예상문제(문제 풀이) ----------------

const norm = (s: string) => s.replace(/\s+/g, '').toLowerCase()

function QuizView({ data, editing, save, onAttempt }: { data: QuizData; editing: boolean; save: SaveData; onAttempt: (t: number, c: number) => void }) {
  const [blankAns, setBlankAns] = useState<string[]>(data.blanks.map(() => ''))
  const [picks, setPicks] = useState<(number | null)[]>(data.questions.map(() => null))
  const [graded, setGraded] = useState(false)
  const [keepB, setKeepB] = useState<boolean[]>(data.blanks.map(() => true))
  const [keepQ, setKeepQ] = useState<boolean[]>(data.questions.map(() => true))
  if (editing) {
    return (
      <div className="art-edit">
        <p className="muted">뺄 문제의 표시를 지우고 저장하세요.</p>
        {data.blanks.map((b, i) => (
          <label key={`b${i}`} className="check">
            <input type="checkbox" checked={keepB[i]} onChange={(e) => setKeepB(keepB.map((x, j) => (j === i ? e.target.checked : x)))} /> {b.sentence}
          </label>
        ))}
        {data.questions.map((q, i) => (
          <label key={`q${i}`} className="check">
            <input type="checkbox" checked={keepQ[i]} onChange={(e) => setKeepQ(keepQ.map((x, j) => (j === i ? e.target.checked : x)))} /> {q.question}
          </label>
        ))}
        <button
          type="button"
          className="primary"
          disabled={!keepB.some(Boolean) && !keepQ.some(Boolean)}
          onClick={() => save({ ...data, blanks: data.blanks.filter((_, i) => keepB[i]), questions: data.questions.filter((_, i) => keepQ[i]) })}
        >
          저장
        </button>
      </div>
    )
  }
  const total = data.blanks.length + data.questions.length
  const right =
    data.blanks.filter((b, i) => norm(blankAns[i]) === norm(b.answer)).length + data.questions.filter((q, i) => picks[i] === q.answer_index).length
  return (
    <div className="quiz">
      {data.blanks.length > 0 && (
        <>
          <h3>빈칸 문제</h3>
          <ol className="quiz-list">
            {data.blanks.map((b, i) => {
              const ok = norm(blankAns[i]) === norm(b.answer)
              return (
                <li key={i} className="quiz-item">
                  <p>
                    {b.sentence} <ItemCheck k={`blanks.${i}`} />
                  </p>
                  <input aria-label={`빈칸 ${i + 1} 답`} value={blankAns[i]} disabled={graded} onChange={(e) => setBlankAns(blankAns.map((x, j) => (j === i ? e.target.value : x)))} />
                  {graded && (
                    <p className={ok ? 'as-done' : 'as-missed'}>
                      {ok ? '맞음' : `틀림 · 답: ${b.answer}`}
                      {b.explanation && <span className="muted"> · {b.explanation}</span>}
                    </p>
                  )}
                </li>
              )
            })}
          </ol>
        </>
      )}
      {data.questions.length > 0 && (
        <>
          <h3>예상문제</h3>
          <ol className="quiz-list">
            {data.questions.map((q, i) => (
              <li key={i} className="quiz-item">
                <ItemCheck k={`questions.${i}`} />
                <fieldset className="quiz-group">
                  <legend>{q.question}</legend>
                  {q.choices.map((c, k) => (
                    <label key={k} className={`check quiz-choice${graded && k === q.answer_index ? ' right' : ''}${graded && picks[i] === k && k !== q.answer_index ? ' wrong' : ''}`}>
                      <input type="radio" name={`q${i}`} checked={picks[i] === k} disabled={graded} onChange={() => setPicks(picks.map((p, j) => (j === i ? k : p)))} /> {c}
                      {graded && k === q.answer_index && <span className="quiz-mark"> · 정답</span>}
                      {graded && picks[i] === k && k !== q.answer_index && <span className="quiz-mark"> · 내 답(틀림)</span>}
                    </label>
                  ))}
                </fieldset>
                {graded && q.explanation && <p className="muted">해설: {q.explanation}</p>}
              </li>
            ))}
          </ol>
        </>
      )}
      {graded ? (
        <p className="quiz-score">
          {total}문제 중 {right}개 맞힘{' '}
          <button type="button" onClick={() => { setBlankAns(data.blanks.map(() => '')); setPicks(data.questions.map(() => null)); setGraded(false) }}>
            다시 풀기
          </button>
        </p>
      ) : (
        <button type="button" className="primary" disabled={total === 0} onClick={() => { setGraded(true); onAttempt(total, right) }}>
          채점
        </button>
      )}
      <p className="muted">빈칸은 띄어쓰기·대소문자를 무시하고 글자가 같으면 맞음으로 봅니다(규칙 채점, AI 호출 없음).</p>
    </div>
  )
}

// ---------------- 교차분석 ----------------

function CompareView({ data, lectures, notes }: { data: CompareData; lectures: string[]; notes: string[] }) {
  const look = useDraft('tool-compare')
  if (look === 'sidebyside') return <CompareSideBySide data={data} check={itemCheck} lectures={lectures} notes={notes} />
  return (
    <div className="compare-ai">
      <section>
        <h3>필기에 빠진 개념 {data.missing.length}</h3>
        {data.missing.length === 0 ? <p className="placeholder">없음</p> : (
          <ul>{data.missing.map((m, i) => <li key={i}><strong>{m.concept}</strong>{m.lecture_point && <> · 강의안: {m.lecture_point}</>}{m.why && <span className="muted"> · {m.why}</span>} <ItemCheck k={`missing.${i}`} /></li>)}</ul>
        )}
      </section>
      <section>
        <h3>강의안이 강조한 점 {data.emphasis.length}</h3>
        <ul>{data.emphasis.map((m, i) => <li key={i}><strong>{m.point}</strong>{m.evidence && <span className="muted"> · {m.evidence}</span>} <ItemCheck k={`emphasis.${i}`} /></li>)}</ul>
      </section>
      <section>
        <h3>서로 다르게 적은 곳 {data.mismatches.length}</h3>
        <ul>{data.mismatches.map((m, i) => <li key={i}>강의안: {m.lecture} / 필기: {m.notes}{m.comment && <span className="muted"> · {m.comment}</span>} <ItemCheck k={`mismatches.${i}`} /></li>)}</ul>
      </section>
      <section>
        <h3>필기에 잘 정리된 개념 {data.covered.length}</h3>
        <ul>{data.covered.map((m, i) => <li key={i}>{m.concept}{m.note && <span className="muted"> · {m.note}</span>} <ItemCheck k={`covered.${i}`} /></li>)}</ul>
      </section>
    </div>
  )
}

// ---------------- 화면 ----------------

function ArtifactView({ a }: { a: ArtifactItem }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState(a.title)
  const [version, setVersion] = useState(0) // 내용을 저장할 때만 보기를 새로 그린다
  // 내보내기 인쇄 꼴(11/19). n은 같은 꼴을 다시 눌러도 인쇄 창을 새로 열게(인쇄가 끝났다는 알림이 오지 않는 브라우저 대비)
  const [printing, setPrinting] = useState<{ part: QuizPart; n: number } | null>(null)
  const startPrint = useCallback((part: QuizPart) => setPrinting((p) => ({ part, n: (p?.n ?? 0) + 1 })), [])
  const endPrint = useCallback(() => setPrinting(null), [])
  const tool = a.tool ?? 'vocab'
  // 다시 열기 기록(자료 재사용률). 화면을 열 때 한 번, 만든 날 바로 열린 것은 서버가 세지 않는다
  useEffect(() => {
    recordReuse('artifact', a.id, 'tools')
  }, [a.id])
  const save = useMutation({
    mutationFn: (body: { data: unknown }) => patchArtifact(a.id, body),
    onSuccess: (next) => {
      queryClient.setQueryData(['artifact', a.id], next)
      void queryClient.invalidateQueries({ queryKey: ['artifacts'] })
      setEditing(false)
      setVersion((v) => v + 1)
    },
  })
  // 제목만 저장: 고치던 내용·풀던 답·편집 상태를 건드리지 않는다(검토)
  const saveTitle = useMutation({
    mutationFn: (t: string) => patchArtifact(a.id, { title: t }),
    onSuccess: (next) => {
      queryClient.setQueryData<ArtifactItem>(['artifact', a.id], (old) => (old ? { ...old, title: next.title } : next))
      void queryClient.invalidateQueries({ queryKey: ['artifacts'] })
    },
  })
  const remove = useMutation({
    mutationFn: () => deleteArtifact(a.id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['artifacts'] })
      navigate(a.course_id ? `/courses/${a.course_id}` : `/tools/${MENU_OF[tool] ?? 'vocab'}`)
    },
  })
  const attempt = useMutation({
    mutationFn: (p: { total: number; correct: number }) => recordAttempt(a.id, p.total, p.correct),
    onSuccess: () => {
      track('quiz_graded', { tool })
      void queryClient.invalidateQueries({ queryKey: ['artifact', a.id] })
    },
  })
  const flag = useMutation({
    mutationFn: (p: { key: string; wrong: boolean }) => flagArtifactItem(a.id, p.key, p.wrong),
    onSuccess: (next) => queryClient.setQueryData(['artifact', a.id], next),
  })
  const quality = a.content as ArtifactItem['content'] & ArtifactQuality
  const review = (a as ArtifactItem & { review?: ArtifactReview }).review
  const grounding = quality.grounding
  const itemReview: ItemReview = {
    grounding: grounding?.items ?? null,
    origin: review?.origin ?? null,
    flags: quality.flags ?? {},
    flag: (key, wrong) => flag.mutate({ key, wrong }),
    busy: flag.isPending,
  }
  // 틀림 표시를 지금 보이는 항목에 이어진 것과 고치거나 뺀 항목에 남은 것으로 나눈다(남은 것은 아래 목록에서 지운다)
  const shownOrig = review?.origin ? new Set(Object.values(review.origin)) : null
  const flagKeys = Object.keys(quality.flags ?? {})
  const flagCount = flagKeys.filter((k) => !shownOrig || shownOrig.has(k)).length
  const hiddenFlags = shownOrig ? flagKeys.filter((k) => !shownOrig.has(k)) : []
  const edit = quality.original ? review?.edit : undefined
  const moved = edit?.moved ?? 0
  const onAttempt = (total: number, correct: number) => attempt.mutate({ total, correct })
  const data = a.content.data
  const saveData: SaveData = (d) => save.mutate({ data: d })
  const editable = tool !== 'compare'
  const note = (data as { note?: string } | undefined)?.note
  // 회의 시안(8번 묶음): 팀원이 시안 보기를 켜고 고른 보기. 고치는 중에는 늘 지금 화면의 고치기 칸
  const vocabStudy = useDraft('tool-vocab') === 'study' && !editing
  const quizOneByOne = useDraft('tool-quiz') === 'onebyone' && !editing

  return (
    <div className="page artifact-page">
      {tool === 'vocab' && <DraftSwitch draftKey="tool-vocab" />}
      {tool === 'quiz' && <DraftSwitch draftKey="tool-quiz" />}
      {(tool === 'flowchart' || tool === 'mindmap') && <DraftSwitch draftKey="tool-visual" />}
      {tool === 'summary' && <DraftSwitch draftKey="tool-summary" />}
      {tool === 'compare' && <DraftSwitch draftKey="tool-compare" />}
      <nav className="crumbs no-print" aria-label="위치">
        <Link to={`/tools/${MENU_OF[tool] ?? 'vocab'}`}>{TOOL_LABEL[tool] ?? tool}</Link>
        {a.course_id && (
          <>
            {' '}/ <Link to={`/courses/${a.course_id}`}>{a.course_name}</Link>
          </>
        )}
      </nav>
      <div className="pf-head">
        <input
          className="art-title"
          aria-label="제목"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => title.trim() && title !== a.title && saveTitle.mutate(title.trim())}
        />
        <span className="no-print art-actions">
          <ExportMenu a={a} onPrint={startPrint} />{' '}
          {editable && (
            <button type="button" onClick={() => setEditing((v) => !v)}>
              {editing ? '고치기 그만' : '고치기'}
            </button>
          )}{' '}
          <button
            type="button"
            className="danger"
            disabled={remove.isPending}
            onClick={() => window.confirm('이 산출물을 지울까요?') && remove.mutate()}
          >
            지우기
          </button>
        </span>
      </div>
      <p className="muted art-meta">
        {TOOL_LABEL[tool]} · {a.course_name}
        {a.week_no ? ` · ${a.week_no}주차` : ''} · {new Date(a.created_at).toLocaleString('ko-KR')} · AI가 만듦(
        {a.content.model ?? 'Claude'}){a.content.edited && ' · 직접 고침'} <span className="src src-damoa">AI</span>
      </p>
      {a.content.sources && a.content.sources.length > 0 && (
        <details className="art-sources no-print">
          <summary>넣은 자료 {(a.content.sources.length ?? 0) + (a.content.note_sources?.length ?? 0)}개</summary>
          <ul>
            {a.content.sources.map((s) => <li key={s.key}>{tool === 'compare' ? '강의안: ' : ''}{s.title}</li>)}
            {a.content.note_sources?.map((s) => <li key={s.key}>내 필기: {s.title}</li>)}
          </ul>
        </details>
      )}
      {note && <p className="notice">AI 메모: {note}</p>}
      {grounding && grounding.rate !== null && (
        <details className="ground-summary no-print">
          <summary>
            근거율 {Math.round(grounding.rate * 100)}% · 항목 {grounding.checked}개 중 {grounding.found}개를 넣은 자료에서 찾음
            {quality.original ? ' (처음 만든 결과 기준)' : ''}
            {flagCount > 0 && ` · 틀림 표시 ${flagCount}개`}
          </summary>
          <p className="muted">
            AI를 다시 부르지 않고 규칙으로 맞춰 본 결과입니다. 항목의 핵심 글(용어, 정답, 노드 이름 등)이 넣은 자료 본문에 있는지를
            띄어쓰기·대소문자·문장부호·조사를 무시하고 찾았습니다. 영문·숫자는 낱말이 똑같아야 하고, 짧은 말은 한 글자 낱말까지
            핵심어가 모두 있어야, 긴 글(뜻, 단계 등)은 핵심어의 절반 이상이 있어야 찾음입니다. 찾음이 내용이 맞다는 뜻은 아니고, 못 찾음은 자료의 말을 바꿔 썼거나 자료에 없는
            내용일 수 있습니다. 틀린 항목은 '틀림'을 눌러 주세요.
          </p>
        </details>
      )}
      {!grounding && flagCount > 0 && <p className="muted no-print">틀림 표시 {flagCount}개</p>}
      {edit && edit.items > 0 && (
        <p className="muted no-print">
          처음 결과와 비교: 항목 {edit.items}개 중 바뀜 {edit.changed}개, 지움 {edit.removed}개{edit.added > 0 && `, 더함 ${edit.added}개`}
          {moved > 0 && `, 위 노드만 옮김 ${moved}개`}
        </p>
      )}
      {hiddenFlags.length > 0 && (
        <details className="no-print hidden-flags">
          <summary className="muted">고치거나 뺀 항목의 틀림 표시 {hiddenFlags.length}개</summary>
          <p className="muted">AI가 처음 만든 항목에 남은 표시입니다. 잘못 누른 표시라면 지워 주세요.</p>
          <ul>
            {hiddenFlags.map((k) => (
              <li key={k}>
                {itemLabel(quality.original?.data ?? data, k)}{' '}
                <button type="button" className="link-button" disabled={flag.isPending} onClick={() => flag.mutate({ key: k, wrong: false })}>
                  표시 지우기
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
      {(save.error ?? saveTitle.error ?? flag.error) && (
        <p className="status status-error">{(save.error ?? saveTitle.error ?? flag.error)?.message}</p>
      )}
      <ReviewContext.Provider value={itemReview}>
        <section className="card art-body">
          {tool === 'vocab' && vocabStudy && (
            <VocabStudy key={version} data={data as VocabData} check={(k) => <ItemCheck k={k} />}>
              <VocabView data={data as VocabData} editing={false} save={saveData} onAttempt={onAttempt} />
            </VocabStudy>
          )}
          {tool === 'vocab' && !vocabStudy && <VocabView key={version} data={data as VocabData} editing={editing} save={saveData} onAttempt={onAttempt} />}
          {tool === 'flowchart' && <FlowView key={version} data={data as FlowData} editing={editing} save={saveData} />}
          {tool === 'mindmap' && <MindView key={version} data={data as MindData} editing={editing} save={saveData} />}
          {tool === 'summary' && <SummaryView key={version} data={data as SummaryData} editing={editing} save={saveData} onPrint={() => startPrint('all')} />}
          {tool === 'quiz' && quizOneByOne && <QuizOneByOne key={version} data={data as QuizData} check={(k) => <ItemCheck k={k} />} onAttempt={onAttempt} />}
          {tool === 'quiz' && !quizOneByOne && <QuizView key={version} data={data as QuizData} editing={editing} save={saveData} onAttempt={onAttempt} />}
          {tool === 'compare' && (
            <CompareView
              data={data as CompareData}
              lectures={a.content.sources?.map((s) => s.title) ?? []}
              notes={a.content.note_sources?.map((s) => s.title) ?? []}
            />
          )}
        </section>
      </ReviewContext.Provider>
      {a.attempts.length > 0 && (
        <p className="muted no-print">
          최근 풀이: {a.attempts.slice(0, 5).map((t) => `${t.correct}/${t.total}`).join(', ')}
        </p>
      )}
      <p className="muted no-print">AI가 만든 결과는 틀릴 수 있습니다. 넣은 자료와 맞춰 보고 필요하면 고쳐 주세요.</p>
      {printing && <PrintSheet key={printing.n} a={a} part={printing.part} onDone={endPrint} />}
    </div>
  )
}

function ArtifactPage() {
  const { artifactId = '' } = useParams()
  const a = useQuery({ queryKey: ['artifact', artifactId], queryFn: () => getArtifact(artifactId) })
  if (a.isPending) return <p className="page placeholder">불러오는 중…</p>
  if (a.error) return <p className="page status status-error">산출물을 불러오지 못했습니다. {a.error.message}</p>
  return <ArtifactView key={a.data.id} a={a.data} />
}

export default ArtifactPage
