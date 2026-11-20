// 회의 시안(11/21 8번 묶음, tool-quiz: onebyone): 빈칸·예상문제를 한 문제씩 푸는 보기. 피드백 [22].
// - 빈칸은 답을 적고, 예상문제는 보기를 고른 뒤 '확인'. 확인하면 정답과 해설을 보이고 다음 문제로 넘어간다.
// - 끝나면 점수와 '틀린 문제만 다시'. 채점은 지금 화면과 같은 규칙(빈칸은 띄어쓰기·대소문자 무시, AI 호출 없음).
// - 풀이 기록(POST /api/artifacts/{id}/attempts, QuizAttempt)은 지금 화면의 '채점'과 같은 때, 곧 전체 문제를 한 번 다 풀었을 때만 남긴다.
//   틀린 문제만 다시 푼 바퀴는 문제 수가 달라 지금 화면의 기록과 섞이지 않게 남기지 않는다. 데이터 모델은 그대로.
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import type { QuizData } from '../api/client.ts'

const norm = (s: string) => s.replace(/\s+/g, '').toLowerCase()

type Item = { key: string; kind: 'blank' | 'choice'; i: number }
type Result = { ok: boolean; given: string }
type Round = { keys: string[]; full: boolean; n: number }

type Props = {
  data: QuizData
  check: (key: string) => ReactNode // 산출물 화면의 '자료에서 찾음/틀림' 표시(항목 키 blanks.N, questions.N)
  onAttempt: (total: number, correct: number) => void
}

function QuizOneByOne({ data, check, onAttempt }: Props) {
  const items: Item[] = [
    ...data.blanks.map((_, i) => ({ key: `blanks.${i}`, kind: 'blank' as const, i })),
    ...data.questions.map((_, i) => ({ key: `questions.${i}`, kind: 'choice' as const, i })),
  ]
  const byKey = new Map(items.map((it) => [it.key, it]))
  const [round, setRound] = useState<Round>(() => ({ keys: items.map((it) => it.key), full: true, n: 1 }))
  const [pos, setPos] = useState(0)
  const [text, setText] = useState('')
  const [pick, setPick] = useState<number | null>(null)
  const [checked, setChecked] = useState(false)
  const [results, setResults] = useState<Record<string, Result>>({})
  const [done, setDone] = useState(false)
  const nextRef = useRef<HTMLButtonElement>(null)
  const answerRef = useRef<HTMLInputElement>(null)
  const moved = useRef(false) // 처음 열 때는 초점을 옮기지 않는다(화면을 연 사람의 자리를 뺏지 않게)
  const scoreRef = useRef<HTMLParagraphElement>(null)

  // 확인하면 '다음 문제'로, 다음 문제로 넘어가면 답 칸으로 초점을 옮긴다(엔터로 이어 풀 수 있게)
  useEffect(() => {
    if (checked) nextRef.current?.focus()
  }, [checked])
  useEffect(() => {
    if (moved.current) answerRef.current?.focus()
  }, [pos, round.n])
  // 끝 화면으로 바뀌면 점수 문단으로 초점(8번 묶음 검토)
  useEffect(() => {
    if (done) scoreRef.current?.focus()
  }, [done])

  const total = round.keys.length
  if (items.length === 0) return <p className="placeholder">문제가 없습니다.</p>

  const right = round.keys.filter((k) => results[k]?.ok).length
  const wrong = round.keys.filter((k) => results[k] && !results[k].ok)

  const start = (keys: string[], full: boolean) => {
    moved.current = true
    setRound((r) => ({ keys, full, n: r.n + 1 }))
    setPos(0)
    setText('')
    setPick(null)
    setChecked(false)
    setResults({})
    setDone(false)
  }

  if (done) {
    return (
      <div className="quiz qo">
        <div className="bar study-bar" role="progressbar" aria-label="풀이 진행" aria-valuemin={0} aria-valuemax={total} aria-valuenow={total}>
          <i style={{ width: '100%' }} />
        </div>
        <p className="quiz-score" ref={scoreRef} tabIndex={-1}>
          {total}문제 중 {right}개 맞힘
        </p>
        {!round.full && <p className="muted">틀린 문제만 다시 푼 결과입니다. 풀이 기록에는 처음부터 다 푼 결과만 남깁니다.</p>}
        <ol className="qo-review">
          {round.keys.map((k) => {
            const it = byKey.get(k)!
            const r = results[k]
            const label = it.kind === 'blank' ? data.blanks[it.i].sentence : data.questions[it.i].question
            return (
              <li key={k}>
                <span className={r?.ok ? 'as-done' : 'as-missed'}>{r?.ok ? '맞음' : '틀림'}</span> {label}
                {!r?.ok && r?.given && <span className="muted"> · 내 답: {r.given}</span>}
              </li>
            )
          })}
        </ol>
        <div className="study-actions">
          {wrong.length > 0 && (
            <button type="button" className="primary" onClick={() => start(wrong, false)}>
              틀린 문제만 다시 ({wrong.length}문제)
            </button>
          )}
          <button type="button" onClick={() => start(items.map((it) => it.key), true)}>
            처음부터 다시
          </button>
        </div>
      </div>
    )
  }

  const it = byKey.get(round.keys[pos])!
  const blank = it.kind === 'blank' ? data.blanks[it.i] : null
  const q = it.kind === 'choice' ? data.questions[it.i] : null
  const answered = blank ? text.trim() !== '' : pick !== null
  const last = pos === total - 1
  const ok = blank ? norm(text) === norm(blank.answer) : q ? pick === q.answer_index : false

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!checked) {
      if (!answered) return
      const given = blank ? text.trim() : q && pick !== null ? q.choices[pick] : ''
      setResults((r) => ({ ...r, [it.key]: { ok, given } }))
      setChecked(true)
      return
    }
    if (last) {
      setDone(true)
      // 지금 화면의 '채점'과 같은 기록: 전체 문제를 처음부터 다 푼 바퀴만
      if (round.full) onAttempt(total, right)
      return
    }
    moved.current = true
    setPos(pos + 1)
    setText('')
    setPick(null)
    setChecked(false)
  }

  const shown = checked ? pos + 1 : pos
  return (
    <div className="quiz qo">
      <div className="study-progress">
        <span className="qo-kind">{blank ? '빈칸 문제' : '예상문제'}</span>
        <span className="study-count" aria-live="polite">
          {!round.full && <span className="muted">틀린 문제만 다시 · </span>}
          {pos + 1} / {total}
        </span>
      </div>
      <div className="bar study-bar" role="progressbar" aria-label="풀이 진행" aria-valuemin={0} aria-valuemax={total} aria-valuenow={shown}>
        <i style={{ width: `${(shown / total) * 100}%` }} />
      </div>
      <form className="qo-item" onSubmit={submit}>
        {blank && (
          <>
            <p className="qo-q">
              {blank.sentence} {check(it.key)}
            </p>
            <input ref={answerRef} className="qo-answer" aria-label="빈칸 답" value={text} readOnly={checked} onChange={(e) => setText(e.target.value)} />
          </>
        )}
        {q && (
          <>
            {check(it.key)}
            <fieldset className="quiz-group">
              <legend className="qo-q">{q.question}</legend>
              {q.choices.map((c, k) => (
                <label key={k} className={`check quiz-choice${checked && k === q.answer_index ? ' right' : ''}${checked && pick === k && k !== q.answer_index ? ' wrong' : ''}`}>
                  <input
                    ref={k === 0 ? answerRef : undefined}
                    type="radio"
                    name={`qo-${round.n}-${pos}`}
                    checked={pick === k}
                    disabled={checked}
                    onChange={() => setPick(k)}
                  />{' '}
                  {c}
                  {checked && k === q.answer_index && <span className="quiz-mark"> · 정답</span>}
                  {checked && pick === k && k !== q.answer_index && <span className="quiz-mark"> · 내 답(틀림)</span>}
                </label>
              ))}
            </fieldset>
          </>
        )}
        {checked && (
          <div className="qo-result">
            <p className={ok ? 'as-done' : 'as-missed'}>{ok ? '맞음' : `틀림 · 답: ${blank ? blank.answer : q?.choices[q.answer_index] ?? ''}`}</p>
            {(blank?.explanation || q?.explanation) && <p className="muted">해설: {blank ? blank.explanation : q?.explanation}</p>}
          </div>
        )}
        <div className="study-actions qo-actions">
          <button ref={nextRef} type="submit" className="primary" disabled={!checked && !answered}>
            {!checked ? '확인' : last ? '결과 보기' : '다음 문제'}
          </button>
        </div>
      </form>
      <p className="muted">빈칸은 띄어쓰기·대소문자를 무시하고 글자가 같으면 맞음으로 봅니다(규칙 채점, AI 호출 없음).</p>
    </div>
  )
}

export default QuizOneByOne
