// 산출물 '파일로 내려받기' 메뉴와 인쇄 꼴(11/19, 결정 8: 새 의존성 없는 형식 전부 + HWPX, PPTX 제외).
// 파일은 frontend/src/export/의 순수 함수로 만들고 브라우저에서 바로 내려받는다(서버에 저장하지 않음).
// 인쇄는 화면을 그대로 찍지 않고, 문서 조각으로 그린 인쇄 꼴(PrintSheet)만 보이게 해서 찍는다(메뉴·버튼 숨김, 쪽 나눔).
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { ArtifactItem } from '../api/client.ts'
import { track } from '../analytics.ts'
import { artifactBlocks, itemMarks, type Block, type QuizPart } from '../export/blocks.ts'
import { artifactDocx } from '../export/docx.ts'
import { MIME, downloadBlob, downloadData, svgToPng } from '../export/download.ts'
import { artifactFigure } from '../export/figure.ts'
import { artifactHwpx } from '../export/hwpx.ts'
import { artifactMarkdown } from '../export/markdown.ts'
import { safeFileName } from '../export/names.ts'
import { vocabAnki, vocabCsv } from '../export/vocab.ts'

type Format = 'print' | 'print-questions' | 'print-answers' | 'md' | 'docx' | 'hwpx' | 'csv' | 'anki' | 'svg' | 'png'

const FORMAT_LABEL: Record<Format, string> = {
  print: '인쇄(PDF로 저장)',
  'print-questions': '문제지 인쇄(PDF로 저장)',
  'print-answers': '정답·해설 인쇄(PDF로 저장)',
  md: 'Markdown(.md)',
  docx: 'Word(.docx)',
  hwpx: '한글(.hwpx)',
  csv: '엑셀용 CSV(.csv)',
  anki: 'Anki 가져오기(.tsv)',
  svg: '그림 SVG(.svg)',
  png: '그림 PNG(.png)',
}

function exportFormats(tool: string | null): Format[] {
  const print: Format[] = tool === 'quiz' ? ['print-questions', 'print-answers'] : ['print']
  const extra: Format[] = tool === 'vocab' ? ['csv', 'anki'] : tool === 'flowchart' || tool === 'mindmap' ? ['svg', 'png'] : []
  return [...print, 'md', 'docx', 'hwpx', ...extra]
}

export function ExportMenu({ a, onPrint }: { a: ArtifactItem; onPrint: (part: QuizPart) => void }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const ref = useRef<HTMLDetailsElement>(null)
  // 메뉴 밖을 누르거나 Esc를 누르면 닫는다
  useEffect(() => {
    const close = (e: Event) => {
      const d = ref.current
      if (!d?.open) return
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !d.contains(e.target as Node)) d.open = false
    }
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('keydown', close)
    }
  }, [])
  const name = (ext: string, suffix = '') => safeFileName(suffix ? `${a.title} ${suffix}` : a.title, ext)

  async function run(f: Format) {
    setError('')
    if (ref.current) ref.current.open = false
    const data = a.content.data
    try {
      setBusy(true)
      switch (f) {
        case 'print':
          onPrint('all')
          break
        case 'print-questions':
          onPrint('questions')
          break
        case 'print-answers':
          onPrint('answers')
          break
        case 'md':
          downloadData(artifactMarkdown(a), name('md'), MIME.md)
          break
        case 'docx':
          downloadData(artifactDocx(a), name('docx'), MIME.docx)
          break
        case 'hwpx':
          downloadData(artifactHwpx(a), name('hwpx'), MIME.hwpx)
          break
        case 'csv':
          downloadData(vocabCsv(data), name('csv'), MIME.csv)
          break
        case 'anki':
          downloadData(vocabAnki(data), name('tsv', 'Anki'), MIME.tsv)
          break
        case 'svg':
        case 'png': {
          const fig = artifactFigure(a.tool, data)
          if (!fig) break
          if (f === 'svg') downloadData(fig.svg, name('svg'), MIME.svg)
          else downloadBlob(await svgToPng(fig.svg, fig.width, fig.height), name('png'))
          break
        }
      }
      track('artifact_export', { tool: a.tool ?? '', format: f })
    } catch (e) {
      setError(`내려받기 파일을 만들지 못했습니다. ${e instanceof Error ? e.message : ''}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <span className="export-wrap">
      <details ref={ref} className="export-menu">
        <summary>파일로 내려받기</summary>
        <div className="export-list" role="group" aria-label="내려받을 형식">
          {exportFormats(a.tool).map((f) => (
            <button key={f} type="button" disabled={busy} onClick={() => void run(f)}>
              {FORMAT_LABEL[f]}
            </button>
          ))}
          <p className="muted export-note">저장한 내용으로 만듭니다. 파일은 이 PC로만 내려받고 다모아에 따로 남지 않습니다.</p>
        </div>
      </details>
      {error && <span className="status status-error">{error}</span>}
    </span>
  )
}

function BlockView({ b }: { b: Block }) {
  switch (b.t) {
    case 'title':
      return <h1>{b.text}</h1>
    case 'h2':
      return <h2>{b.text}</h2>
    case 'h3':
      return <h3>{b.text}</h3>
    case 'p':
      return <p className={b.muted ? 'ps-muted' : undefined}>{b.bold ? <strong>{b.text}</strong> : b.text}</p>
    case 'list': {
      const marks = itemMarks(b)
      return (
        <ul className="ps-list">
          {b.items.map((it, i) => (
            <li key={i} className={`ps-lv${Math.min(3, it.level ?? 0)}`}>
              <span className="ps-mark">{marks[i] ?? ((it.level ?? 0) > 0 ? '◦' : '•')}</span>
              <span>{it.text}</span>
            </li>
          ))}
        </ul>
      )
    }
    case 'table':
      return (
        <table>
          <thead>
            <tr>{b.head.map((h, i) => <th key={i}>{h}</th>)}</tr>
          </thead>
          <tbody>
            {b.rows.map((r, i) => (
              <tr key={i}>{b.head.map((_, j) => <td key={j}>{r[j] ?? ''}</td>)}</tr>
            ))}
          </tbody>
        </table>
      )
    case 'break':
      return <div className="ps-break" aria-hidden="true" />
  }
}

// 인쇄할 때만 보이는 꼴. 몸(body)에 붙여 그리고, 인쇄하는 동안 body의 다른 것은 모두 숨긴다(index.css '산출물 인쇄 꼴').
// onDone은 바뀌지 않는 함수로 넘긴다(바뀌면 인쇄 창을 다시 연다)
export function PrintSheet({ a, part, onDone }: { a: ArtifactItem; part: QuizPart; onDone: () => void }) {
  const blocks = artifactBlocks(a, part)
  const fig = artifactFigure(a.tool, a.content.data)
  // 그림은 머리(제목·정보·AI 메모) 바로 뒤에
  const at = blocks.findIndex((b) => b.t !== 'title' && b.t !== 'p')
  const cut = at < 0 ? blocks.length : at
  useEffect(() => {
    document.body.classList.add('print-export')
    const done = () => onDone()
    window.addEventListener('afterprint', done)
    const id = window.requestAnimationFrame(() => window.print())
    return () => {
      window.cancelAnimationFrame(id)
      window.removeEventListener('afterprint', done)
      document.body.classList.remove('print-export')
    }
  }, [onDone])
  return createPortal(
    <div className="print-sheet" data-tool={a.tool ?? ''} data-part={part}>
      {blocks.slice(0, cut).map((b, i) => <BlockView key={`h${i}`} b={b} />)}
      {/* 우리가 만든 SVG 글(사용자 글은 모두 XML 이스케이프됨)이라 그대로 넣는다. img로 넣으면 인쇄 전에 다 그려지지 않을 수 있다 */}
      {fig && <div className="ps-figure" dangerouslySetInnerHTML={{ __html: fig.svg }} />}
      {blocks.slice(cut).map((b, i) => <BlockView key={`b${i}`} b={b} />)}
    </div>,
    document.body,
  )
}
