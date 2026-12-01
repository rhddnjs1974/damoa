// 인식한 본문 보이기(11/26, 12/2 다듬기). docs/enrich.md '화면'
// - 표시: 손글씨, 강조(12/2), 빈칸, 판독 불가, 쪽 머리. 겹친 표시(강조한 손글씨)도 읽는다(marks.ts)
// - 사진 필기: [그림 n: …] 자리에 원본 사진의 그 부분을 화면에서 잘라 보인다(서버에 새 파일을 만들지 않음, CSS로 자름)
// - 주제별 정리(12/2): 같은 인식 호출에서 받은 주제 묶음. 원래 순서 본문은 그대로 두고 단추로 바꿔 본다
// 12/2 전에 저장된 결과는 layout이 없어 원래 순서 본문만 보인다.
import { useState, type ReactNode } from 'react'
import { fileContentUrl } from '../api/client.ts'
import type { HandwritingFigure, Processing } from '../api/enrich.ts'
import { FIGURE_LINE, PAGE_LINE, emphases, parseMarks, splitLines, type MarkNode } from './marks.ts'
import { isImageName } from './runner.ts'
import './marks.css'

type FigureFor = (page: number, n: number) => HandwritingFigure | undefined

function marked(nodes: MarkNode[], key: string): ReactNode[] {
  return nodes.map((n, i) => {
    const k = `${key}-${i}`
    if (typeof n === 'string') return <span key={k}>{n}</span>
    if (n.kind === 'blank') return <span key={k} className="en-blank">빈칸</span>
    if (n.kind === 'unread') return <span key={k} className="en-unread">판독 불가</span>
    if (n.kind === 'hand') {
      return (
        <mark key={k} className="en-hand" title="손글씨로 쓴 부분">
          {marked(n.children, k)}
        </mark>
      )
    }
    return (
      <mark key={k} className="en-emph" title="필기에서 강조한 곳">
        {marked(n.children, k)}
      </mark>
    )
  })
}

// 원본 사진에서 box(쪽 기준 0~1 비율 [x, y, w, h]) 부분만 보인다. 틀은 그 부분의 가로세로 비율, 사진은 틀에 맞춰 키우고 옮긴다
function FigureCrop({ src, figure }: { src: string; figure: HandwritingFigure }) {
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null)
  const [failed, setFailed] = useState(false)
  const [x, y, w, h] = figure.box
  const label = `그림 ${figure.n}${figure.caption ? `: ${figure.caption}` : ''}`
  if (failed) {
    return (
      <p>
        <span className="en-fig-note">그림</span> {label}
      </p>
    )
  }
  const ratio = natural ? (w * natural.w) / (h * natural.h) : w / h
  // 사진의 그 부분보다 크게 늘리지 않는다(흐려짐)
  const maxWidth = natural ? Math.max(80, Math.min(480, Math.round(w * natural.w))) : 480
  return (
    <figure className="en-fig">
      <div className="en-fig-crop" style={{ aspectRatio: String(ratio), maxWidth }}>
        <img
          src={src}
          alt=""
          loading="lazy"
          onLoad={(e) => setNatural({ w: e.currentTarget.naturalWidth || 1, h: e.currentTarget.naturalHeight || 1 })}
          onError={() => setFailed(true)}
          style={{ width: `${100 / w}%`, height: `${100 / h}%`, left: `${(-x / w) * 100}%`, top: `${(-y / h) * 100}%` }}
        />
      </div>
      <figcaption>{label}</figcaption>
    </figure>
  )
}

// 글을 줄마다 그린다. page: 이 글이 시작하는 쪽(쪽 머리 줄을 만나면 바뀜)
function lines(text: string, page: number, key: string, src: string | null, figureFor?: FigureFor): ReactNode[] {
  let current = page
  return splitLines(text).map((line, i) => {
    const k = `${key}-${i}`
    const p = PAGE_LINE.exec(line)
    if (p) {
      current = Number(p[1])
      return (
        <p key={k} className="en-page">
          {p[1]}쪽
        </p>
      )
    }
    const f = FIGURE_LINE.exec(line.trim())
    if (f) {
      const fig = f[1] && src && figureFor ? figureFor(current, Number(f[1])) : undefined
      if (fig && src) return <FigureCrop key={k} src={src} figure={fig} />
      return (
        <p key={k}>
          <span className="en-fig-note">그림</span> {f[2]}
        </p>
      )
    }
    const nodes = marked(parseMarks(line), k)
    return <p key={k}>{nodes.length > 0 ? nodes : ' '}</p>
  })
}

export function ProcessedText({ text }: { text: string }) {
  if (!text.trim()) return <p className="placeholder">뽑은 글자가 없습니다.</p>
  return (
    <div className="en-text" tabIndex={0} aria-label="본문">
      {lines(text, 1, 't', null)}
    </div>
  )
}

// 필기 인식 결과: 강조한 곳 목록, 원래 순서 / 주제별 정리, 사진 그림 자르기
export function HandwritingText({ p }: { p: Processing }) {
  const [view, setView] = useState<'original' | 'topics'>('original')
  if (!p.text.trim()) return <p className="placeholder">뽑은 글자가 없습니다.</p>
  const layout = p.layout ?? null
  const topics = layout?.topics ?? []
  const src = isImageName(p.filename) ? fileContentUrl(p.file_id) : null
  const byKey = new Map((layout?.figures ?? []).map((f) => [`${f.page}:${f.n}`, f]))
  const figureFor: FigureFor = (page, n) => byKey.get(`${page}:${n}`)
  const marks = emphases(p.text)
  const multiPage = topics.some((t) => t.parts.some((x) => x.page !== 1))
  const showTopics = view === 'topics' && topics.length >= 2
  return (
    <>
      {marks.length > 0 && (
        <details className="en-emph-list" open={marks.length <= 12}>
          <summary>필기에서 강조한 곳 {marks.length}곳</summary>
          <ul className="plain">
            {marks.map((m, i) => (
              <li key={i}>
                <mark className="en-emph">{m.text}</mark>
                {m.page !== null && <span className="muted"> {m.page}쪽</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
      {topics.length >= 2 && (
        <div className="en-view-switch" role="group" aria-label="본문 보기 방식">
          <button type="button" aria-pressed={!showTopics} onClick={() => setView('original')}>
            원래 순서
          </button>
          <button type="button" aria-pressed={showTopics} onClick={() => setView('topics')}>
            주제별 정리({topics.length}개 주제)
          </button>
        </div>
      )}
      {showTopics ? (
        <>
          <p className="muted">AI가 같은 주제끼리 다시 묶은 것입니다. 빠지거나 잘못 묶인 곳이 있을 수 있으니 원래 순서와 함께 봐 주세요.</p>
          <div className="en-text" tabIndex={0} aria-label="주제별 정리">
            {topics.map((t, i) => (
              <section key={i} className="en-topic">
                <h3>{t.title}</h3>
                {t.parts.map((x, j) => (
                  <div key={j}>
                    {multiPage && <p className="en-page">{x.page}쪽</p>}
                    {lines(x.text, x.page, `${i}-${j}`, src, figureFor)}
                  </div>
                ))}
              </section>
            ))}
          </div>
        </>
      ) : (
        <div className="en-text" tabIndex={0} aria-label="본문">
          {lines(p.text, 1, 't', src, figureFor)}
        </div>
      )}
    </>
  )
}
