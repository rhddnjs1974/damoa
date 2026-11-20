// 회의 시안(11/21 8번 묶음, tool-vocab: study): 단어장을 한 장씩 외우는 보기. 피드백 [22].
// - 카드 앞면은 용어, 누르면 뒤집혀 뜻과 예. '알아요/모르겠어요'로 넘기고, 한 바퀴가 끝나면 모르는 카드만 다시 돈다.
// - 키보드: 스페이스로 뒤집기, 왼쪽·오른쪽 화살표로 이전·다음 카드(입력칸에 쓰는 중이면 가로채지 않음).
// - 학습 상태는 이 화면에만 둔다(새로 고치면 처음부터, 서버에 남기지 않음).
// - 지금 격자와 퀴즈는 '전체 보기'로 남긴다(children으로 받음).
import { useEffect, useReducer, useRef, useState, type ReactNode } from 'react'
import type { VocabData } from '../api/client.ts'
import Icon from '../components/Icon.tsx'

type Mark = 'known' | 'unknown'
type State = { order: number[]; pos: number; flipped: boolean; marks: Record<number, Mark>; done: boolean; pass: number }
type Action = { t: 'flip' } | { t: 'move'; by: 1 | -1 } | { t: 'mark'; m: Mark } | { t: 'start'; order: number[]; pass: number }

function reducer(s: State, a: Action): State {
  switch (a.t) {
    case 'flip':
      return s.done ? s : { ...s, flipped: !s.flipped }
    case 'move': {
      if (s.done) return s
      const next = s.pos + a.by
      if (next < 0) return s
      if (next >= s.order.length) return { ...s, done: true, flipped: false }
      return { ...s, pos: next, flipped: false }
    }
    case 'mark': {
      if (s.done) return s
      const marks = { ...s.marks, [s.order[s.pos]]: a.m }
      const next = s.pos + 1
      return next >= s.order.length ? { ...s, marks, done: true, flipped: false } : { ...s, marks, pos: next, flipped: false }
    }
    case 'start':
      return { order: a.order, pos: 0, flipped: false, marks: {}, done: false, pass: a.pass }
  }
}

function shuffled(list: number[]): number[] {
  const a = [...list]
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[a[i], a[j]] = [a[j], a[i]]
  }
  return a
}

// 글을 쓰는 칸(제목 입력 등)에 있으면 키를 가로채지 않는다
function typing(t: EventTarget | null): boolean {
  return t instanceof HTMLElement && (t.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName))
}

// 누를 수 있는 다른 요소(접기, 링크, 대화 상자 등)에 초점이 있으면 그 요소의 키로 둔다(8번 묶음 검토: 스페이스가 '넣은 자료' 접기를 막음)
function interactive(t: EventTarget | null): boolean {
  return t instanceof Element && t.closest('a,summary,[role=button],dialog,details > summary') !== null
}

type Props = {
  data: VocabData
  check: (key: string) => ReactNode // 산출물 화면의 '자료에서 찾음/틀림' 표시(항목 키 cards.N)
  children: ReactNode // 전체 보기(지금 격자와 퀴즈)
}

function VocabStudy({ data, check, children }: Props) {
  const cards = data.cards
  const [view, setView] = useState<'study' | 'all'>('study')
  const [s, dispatch] = useReducer(reducer, undefined, (): State => ({
    order: cards.map((_, i) => i),
    pos: 0,
    flipped: false,
    marks: {},
    done: false,
    pass: 1,
  }))

  const studying = view === 'study' && cards.length > 0 && !s.done
  const doneRef = useRef<HTMLParagraphElement>(null)
  // 한 바퀴가 끝나면 결과 문단으로 초점을 옮긴다(끝 화면으로 바뀌며 초점이 사라지지 않게, 8번 묶음 검토)
  useEffect(() => {
    if (s.done) doneRef.current?.focus()
  }, [s.done])
  useEffect(() => {
    if (!studying) return
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey || e.ctrlKey || e.metaKey || e.repeat || typing(e.target) || interactive(e.target)) return
      if (e.key === ' ') {
        // 버튼에 초점이 있으면 스페이스는 그 버튼을 누른다(카드 버튼이면 브라우저가 알아서 뒤집음)
        if (e.target instanceof HTMLButtonElement) return
        e.preventDefault()
        dispatch({ t: 'flip' })
      } else if (e.key === 'ArrowRight') {
        e.preventDefault()
        dispatch({ t: 'move', by: 1 })
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault()
        dispatch({ t: 'move', by: -1 })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [studying])

  const all = cards.map((_, i) => i)
  const total = s.order.length
  const cur = s.order[s.pos]
  const card = cards[cur]
  const known = s.order.filter((i) => s.marks[i] === 'known').length
  const unknown = s.order.filter((i) => s.marks[i] === 'unknown').length
  const retry = s.order.filter((i) => s.marks[i] !== 'known')
  const skipped = retry.length - unknown
  const shown = s.done ? total : s.pos + 1

  const head = (
    <div className="study-head">
      <div className="segmented small" role="group" aria-label="단어장 보는 방식">
        <button type="button" aria-pressed={view === 'study'} onClick={() => setView('study')}>
          한 장씩
        </button>
        <button type="button" aria-pressed={view === 'all'} onClick={() => setView('all')}>
          전체 보기
        </button>
      </div>
      {view === 'study' && cards.length > 0 && (
        <span className="study-tools">
          <button type="button" title="이번 바퀴 카드를 섞어 첫 장부터 봅니다" onClick={() => dispatch({ t: 'start', order: shuffled(s.order), pass: s.pass })}>
            섞기
          </button>
          <button type="button" title="모든 카드를 처음 순서로 다시 봅니다" onClick={() => dispatch({ t: 'start', order: all, pass: 1 })}>
            처음부터
          </button>
        </span>
      )}
    </div>
  )

  if (view === 'all' || cards.length === 0) {
    return (
      <>
        {head}
        {children}
      </>
    )
  }

  return (
    <div className="study">
      {head}
      <div className="study-progress">
        <span className="study-count" aria-live="polite">
          {s.pass > 1 && <span className="muted">모르는 카드만 다시 · </span>}
          {shown} / {total}
        </span>
        <span className="muted study-tally">
          알아요 {known} · 모르겠어요 {unknown}
        </span>
      </div>
      <div className="bar study-bar" role="progressbar" aria-label="이번 바퀴 진행" aria-valuemin={0} aria-valuemax={total} aria-valuenow={shown}>
        <i style={{ width: `${(shown / total) * 100}%` }} />
      </div>
      {s.done ? (
        <div className="study-done">
          <p className="study-done-score" ref={doneRef} tabIndex={-1}>
            {total}장 중 알아요 {known}장
          </p>
          {retry.length === 0 ? (
            <p className="muted">이번 바퀴 카드를 모두 알아요로 넘겼습니다.</p>
          ) : (
            <p className="muted">
              모르겠어요 {unknown}장{skipped > 0 && `, 고르지 않고 넘긴 카드 ${skipped}장`}: {retry.map((i) => cards[i].term).join(', ')}
            </p>
          )}
          <div className="study-actions">
            {retry.length > 0 && (
              <button type="button" className="primary" onClick={() => dispatch({ t: 'start', order: retry, pass: s.pass + 1 })}>
                모르는 카드 {retry.length}장 다시
              </button>
            )}
            <button type="button" onClick={() => dispatch({ t: 'start', order: all, pass: 1 })}>
              처음부터
            </button>
          </div>
        </div>
      ) : (
        <>
          <button
            type="button"
            className={`study-card${s.flipped ? ' flipped' : ''}`}
            aria-pressed={s.flipped}
            onClick={() => dispatch({ t: 'flip' })}
          >
            {s.flipped ? (
              <>
                <span className="study-term-small">{card.term}</span>
                <span className="study-def">{card.definition}</span>
                {card.example && <span className="muted vocab-ex">예: {card.example}</span>}
              </>
            ) : (
              <>
                <strong className="study-term">{card.term}</strong>
                <span className="study-hint">눌러서 뜻 보기</span>
              </>
            )}
          </button>
          <div className="study-check">{check(`cards.${cur}`)}</div>
          <div className="study-actions">
            <button type="button" aria-label="이전 카드" disabled={s.pos === 0} onClick={() => dispatch({ t: 'move', by: -1 })}>
              <Icon name="chevron-left" size={16} />
            </button>
            <button type="button" className="study-unknown" onClick={() => dispatch({ t: 'mark', m: 'unknown' })}>
              모르겠어요
            </button>
            <button type="button" className="study-known" onClick={() => dispatch({ t: 'mark', m: 'known' })}>
              알아요
            </button>
            <button type="button" aria-label="다음 카드" onClick={() => dispatch({ t: 'move', by: 1 })}>
              <Icon name="chevron-right" size={16} />
            </button>
          </div>
          <p className="muted study-hint">키보드: 스페이스로 뒤집기, 왼쪽·오른쪽 화살표로 이전·다음 카드</p>
        </>
      )}
    </div>
  )
}

export default VocabStudy
