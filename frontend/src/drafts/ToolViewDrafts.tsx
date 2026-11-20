// AI 도구 결과 보기 시안(11/21 8번 묶음, 피드백 [22]). 팀원이 회의 시안 보기를 켜고 고를 때만 그린다(지금 화면은 ArtifactPage 그대로).
// - tool-visual 'diagram': 순서도·마인드맵을 상자와 화살표 그림으로. 자리 계산은 내보내기 SVG와 같은 export/figure.ts를 쓰고,
//   색은 화면 토큰(CSS 클래스)으로 칠한다. 크기 맞춤·확대·축소, 가로로 넘치면 옆으로 민다. 고치기는 지금 입력 칸 그대로(그림은 보기만).
// - tool-summary 'outline': 왼쪽(좁은 화면은 위) 목차, 주제마다 접고 펼치기, 목차를 누르면 그 주제로 간다.
// - tool-compare 'sidebyside': 강의안 쪽과 필기 쪽을 왼쪽·오른쪽 칸에 나란히. 지금 결과 데이터(missing·mismatches·covered·emphasis) 안에서 줄을 맞춘다.
import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import type { CompareData, FlowData, MindData, SummaryData } from '../api/client.ts'
import Icon from '../components/Icon.tsx'
import { FLOW, MIND, flowLayout, mindRadialLayout } from '../export/figure.ts'

type Check = (key: string) => ReactNode

// ---------------- 그림 틀(크기 맞춤, 확대·축소, 가로 스크롤) ----------------

const ZOOM_MIN = 0.5
const ZOOM_MAX = 2.5
const clampZoom = (z: number) => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round(z * 100) / 100))

function FigureFrame({ width, height, label, list, children }: { width: number; height: number; label: string; list: ReactNode; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  const [avail, setAvail] = useState(0)
  const [zoom, setZoom] = useState<number | null>(null) // null이면 화면 너비에 맞춤
  useEffect(() => {
    const el = box.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => setAvail(el.clientWidth))
    ro.observe(el) // 처음 붙일 때도 한 번 불린다
    return () => ro.disconnect()
  }, [])
  // 맞춤은 그림을 키우지는 않고(1배까지), 너무 작아 읽을 수 없게 줄이지도 않는다(그보다 좁으면 옆으로 민다)
  const fit = avail > 0 ? clampZoom(Math.min(1, avail / width)) : 1
  const scale = zoom ?? fit
  return (
    <div className="dg">
      <div className="dg-tools no-print" role="group" aria-label="그림 크기">
        <button type="button" disabled={scale <= ZOOM_MIN} onClick={() => setZoom(clampZoom(scale / 1.25))}>
          축소
        </button>
        <button type="button" aria-pressed={zoom === null} onClick={() => setZoom(null)}>
          화면에 맞춤
        </button>
        <button type="button" disabled={scale >= ZOOM_MAX} onClick={() => setZoom(clampZoom(scale * 1.25))}>
          확대
        </button>
        <span className="muted">{Math.round(scale * 100)}%</span>
      </div>
      {/* 키보드로도 옆으로 밀 수 있게 초점을 받는다 */}
      <div ref={box} className="dg-scroll" role="region" aria-label={`${label} 그림`} tabIndex={0}>
        <svg className="dg-svg" width={Math.round(width * scale)} height={Math.round(height * scale)} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label}>
          <title>{label}</title>
          {children}
        </svg>
      </div>
      <details className="dg-list">
        <summary>글 목록으로 보기(자료 확인·틀림 표시)</summary>
        {list}
      </details>
    </div>
  )
}

function SvgText({ lines, x, top, fs, lineH, middle, className }: { lines: string[]; x: number; top: number; fs: number; lineH: number; middle?: boolean; className?: string }) {
  return (
    <text className={className} fontSize={fs} textAnchor={middle ? 'middle' : 'start'}>
      {lines.map((l, i) => (
        <tspan key={i} x={x} y={(top + i * lineH + lineH * 0.74).toFixed(1)}>
          {l}
        </tspan>
      ))}
    </text>
  )
}

// 화살촉 표식. 한 화면에 그림이 둘 이상이어도 겹치지 않게 이름을 따로 붙인다
function useMarkerId(): string {
  return `dg-arrow-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
}

function ArrowMarker({ id }: { id: string }) {
  return (
    <defs>
      <marker id={id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">
        <path className="dg-arrowhead" d="M0,0 L10,5 L0,10 z" />
      </marker>
    </defs>
  )
}

// ---------------- 순서도 그림 ----------------

const FLOW_KINDS = new Set(['start', 'process', 'decision', 'end'])

export function FlowDiagram({ data, children }: { data: FlowData; children: ReactNode }) {
  const marker = useMarkerId()
  const L = flowLayout(data)
  const { W, x0, boxW, noX, pad, fs, lineH } = FLOW
  const x1 = x0 + boxW
  const cx = x0 + boxW / 2
  const noW = W - noX - 20
  const end = `url(#${marker})`
  return (
    <FigureFrame width={L.width} height={L.height} label={L.title ? `순서도: ${L.title}` : '순서도'} list={children}>
      <ArrowMarker id={marker} />
      {L.title && <SvgText className="dg-title" lines={L.titleLines} x={20} top={20} fs={FLOW.titleFs} lineH={FLOW.titleLineH} />}
      {L.boxes.map((b, i) => {
        const { top, h, cy } = b
        const kind = FLOW_KINDS.has(b.kind) ? b.kind : 'process'
        return (
          <g key={i}>
            {b.decision ? (
              <polygon
                className="dg-shape dg-decision"
                points={[[x0, cy], [x0 + 24, top], [x1 - 24, top], [x1, cy], [x1 - 24, top + h], [x0 + 24, top + h]].map((p) => p.join(',')).join(' ')}
              />
            ) : (
              <rect className={`dg-shape dg-${kind}`} x={x0} y={top} width={boxW} height={h} rx={kind === 'start' || kind === 'end' ? Math.min(h / 2, 22) : 4} />
            )}
            <SvgText lines={b.lines} x={cx} top={top + pad} fs={fs} lineH={lineH} middle />
            {b.no && (
              <>
                <line className="dg-edge" x1={x1} y1={cy} x2={noX} y2={cy} markerEnd={end} />
                <text className="dg-label" x={(x1 + noX) / 2} y={cy - 6} fontSize={12} textAnchor="middle">
                  아니오
                </text>
                <rect className="dg-no" x={noX} y={b.no.top} width={noW} height={b.no.h} rx={4} />
                <SvgText lines={b.no.lines} x={noX + pad} top={b.no.top + pad} fs={fs - 1} lineH={lineH - 1} />
              </>
            )}
            {b.next && (
              <>
                <line className="dg-edge" x1={cx} y1={b.next.y1} x2={cx} y2={b.next.y2 - 2} markerEnd={end} />
                {b.decision && (
                  <text className="dg-label" x={cx + 8} y={(b.next.y1 + b.next.y2) / 2 + 4} fontSize={12}>
                    예
                  </text>
                )}
              </>
            )}
          </g>
        )
      })}
      {L.emptyTop !== null && <SvgText lines={['단계가 없습니다']} x={20} top={L.emptyTop} fs={fs} lineH={lineH} />}
    </FigureFrame>
  )
}

// ---------------- 마인드맵 그림(가운데에서 양옆으로) ----------------

export function MindDiagram({ data, children }: { data: MindData; children: ReactNode }) {
  const L = mindRadialLayout(data)
  const g = MIND.colGap / 2
  return (
    <FigureFrame width={L.width} height={L.height} label={`마인드맵: ${L.title}`} list={children}>
      {L.edges.map((e, i) => {
        const d = e.x2 >= e.x1 ? g : -g
        return <path key={i} className="dg-edge dg-mind-edge" d={`M${e.x1},${e.y1} C${e.x1 + d},${e.y1} ${e.x2 - d},${e.y2} ${e.x2},${e.y2}`} />
      })}
      {L.boxes.map((b, i) =>
        b.depth === 0 ? (
          <g key={i}>
            <rect className="dg-mind-root" x={b.x} y={b.top} width={b.w} height={b.h} rx={10} />
            <SvgText className="dg-on-accent dg-strong" lines={b.lines} x={b.x + MIND.padX} top={b.top + MIND.padY} fs={MIND.rootFs} lineH={MIND.lineH} />
          </g>
        ) : (
          // 첫 단계 가지마다 과목 색 8개를 돌려 쓴다(색은 토큰, 같은 가지는 같은 색)
          <g key={i} style={{ '--cc': `var(--course-${(b.branch % 8) + 1})` } as CSSProperties}>
            <rect className="dg-mind-node" x={b.x} y={b.top} width={b.w} height={b.h} rx={6} />
            <SvgText className={b.depth === 1 ? 'dg-strong' : undefined} lines={b.lines} x={b.x + MIND.padX} top={b.top + MIND.padY} fs={MIND.fs} lineH={MIND.lineH} />
          </g>
        ),
      )}
    </FigureFrame>
  )
}

// ---------------- 요약본: 목차와 접기 ----------------

export function SummaryOutline({ data, check, onPrint }: { data: SummaryData; check: Check; onPrint: () => void }) {
  const base = useId()
  const terms = data.key_terms.length > 0
  // 주제 번호 0..n-1, 꼭 외울 용어는 n번째 칸으로 함께 접고 편다
  const ids = [...data.sections.map((_, i) => i), ...(terms ? [data.sections.length] : [])]
  const [open, setOpen] = useState<Set<number>>(() => new Set(ids))
  const blocks = useRef<(HTMLElement | null)[]>([])
  const heads = useRef<(HTMLButtonElement | null)[]>([])
  const toggle = (i: number) =>
    setOpen((cur) => {
      const n = new Set(cur)
      if (n.has(i)) n.delete(i)
      else n.add(i)
      return n
    })
  const go = (i: number) => {
    setOpen((cur) => new Set([...cur, i]))
    const reduce = typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
    window.requestAnimationFrame(() => {
      blocks.current[i]?.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
      heads.current[i]?.focus({ preventScroll: true })
    })
  }
  const head = (i: number, text: string, extra: ReactNode) => (
    <h3 className="ol-head">
      <button
        type="button"
        ref={(el) => {
          heads.current[i] = el
        }}
        aria-expanded={open.has(i)}
        aria-controls={`${base}-${i}`}
        onClick={() => toggle(i)}
      >
        <Icon name="chevron-right" className="ol-chevron" />
        {text}
      </button>
      {extra}
    </h3>
  )
  const termsAt = data.sections.length
  return (
    <div className="ol-wrap">
      <nav className="ol-toc no-print" aria-label="요약 목차">
        <div className="ol-toc-head">
          <strong>목차</strong>
          <span className="ol-toc-all">
            <button type="button" className="link-button" disabled={open.size === ids.length} onClick={() => setOpen(new Set(ids))}>
              모두 펼치기
            </button>
            <button type="button" className="link-button" disabled={open.size === 0} onClick={() => setOpen(new Set())}>
              모두 접기
            </button>
          </span>
        </div>
        <ol>
          {data.sections.map((s, i) => (
            <li key={i}>
              <button type="button" className="ol-toc-item" onClick={() => go(i)}>
                <span>{s.heading}</span>
                <span className="muted">{s.points.length}줄</span>
              </button>
            </li>
          ))}
          {terms && (
            <li className="ol-toc-terms">
              <button type="button" className="ol-toc-item" onClick={() => go(termsAt)}>
                <span>꼭 외울 용어</span>
                <span className="muted">{data.key_terms.length}개</span>
              </button>
            </li>
          )}
        </ol>
      </nav>
      <article className="summary ol-body">
        {data.sections.map((s, i) => (
          <section
            key={i}
            className="ol-section"
            ref={(el) => {
              blocks.current[i] = el
            }}
          >
            {head(i, s.heading, check(`sections.${i}`))}
            <ul id={`${base}-${i}`} hidden={!open.has(i)}>
              {s.points.map((p, j) => (
                <li key={j}>{p}</li>
              ))}
            </ul>
          </section>
        ))}
        {terms && (
          <section
            className="ol-section"
            ref={(el) => {
              blocks.current[termsAt] = el
            }}
          >
            {head(termsAt, '꼭 외울 용어', null)}
            <p id={`${base}-${termsAt}`} className="summary-terms" hidden={!open.has(termsAt)}>
              {data.key_terms.map((t, i) => (
                <span key={i} className="summary-term">
                  {i > 0 && ' · '}
                  {t} {check(`key_terms.${i}`)}
                </span>
              ))}
            </p>
          </section>
        )}
        <button type="button" className="no-print" onClick={onPrint}>
          인쇄·PDF로 저장
        </button>
      </article>
    </div>
  )
}

// ---------------- 교차분석: 강의안과 필기를 좌우로 ----------------

type CmpKind = 'missing' | 'mismatch' | 'covered' | 'emphasis'
type CmpRow = { key: string; kind: CmpKind; concept: string; lecture: ReactNode; notes: ReactNode | null; comment: string; emphasis: { point: string; evidence: string; key: string }[] }

const KIND_LABEL: Record<CmpKind, string> = { missing: '필기에 빠짐', mismatch: '다르게 씀', covered: '필기에 있음', emphasis: '강의안 강조' }
const squash = (s: string) => s.replace(/[\s·.,()[\]'"]/g, '').toLowerCase()

// 같은 개념이면 한 줄에. 강조한 점은 이름이 겹치는 줄(빠짐·다르게 씀·있음)에 붙이고, 겹치는 줄이 없으면 따로 한 줄
function compareRows(data: CompareData): CmpRow[] {
  const rows: CmpRow[] = []
  data.missing.forEach((m, i) =>
    rows.push({
      key: `missing.${i}`,
      kind: 'missing',
      concept: m.concept,
      lecture: (
        <>
          <strong>{m.concept}</strong>
          {m.lecture_point && <span className="cmp-detail">{m.lecture_point}</span>}
        </>
      ),
      notes: null,
      comment: m.why,
      emphasis: [],
    }),
  )
  data.mismatches.forEach((m, i) =>
    rows.push({ key: `mismatches.${i}`, kind: 'mismatch', concept: `${m.lecture} ${m.notes}`, lecture: m.lecture || null, notes: m.notes || null, comment: m.comment, emphasis: [] }),
  )
  data.covered.forEach((m, i) =>
    rows.push({
      key: `covered.${i}`,
      kind: 'covered',
      concept: m.concept,
      lecture: <strong>{m.concept}</strong>,
      notes: (
        <>
          <strong>{m.concept}</strong>
          {m.note && <span className="cmp-detail">{m.note}</span>}
        </>
      ),
      comment: '',
      emphasis: [],
    }),
  )
  data.emphasis.forEach((e, i) => {
    const p = squash(e.point)
    // 글 일부만 겹치는 다른 개념 줄에 붙지 않게, 같거나 짧은 쪽이 긴 쪽의 60% 이상일 때만 같은 개념으로 본다(8번 묶음 검토)
    const same = (c: string) => c === p || ((c.includes(p) || p.includes(c)) && Math.min(c.length, p.length) / Math.max(c.length, p.length) >= 0.6)
    const hit = p.length >= 2 ? rows.find((r) => r.kind !== 'emphasis' && squash(r.concept).length >= 2 && same(squash(r.concept))) : undefined
    const item = { point: e.point, evidence: e.evidence, key: `emphasis.${i}` }
    if (hit) hit.emphasis.push(item)
    else
      rows.push({
        key: `emphasis.${i}`,
        kind: 'emphasis',
        concept: e.point,
        lecture: (
          <>
            <strong>{e.point}</strong>
            {e.evidence && <span className="cmp-detail">{e.evidence}</span>}
          </>
        ),
        notes: null,
        comment: '',
        emphasis: [],
      })
  })
  return rows
}

type CmpFilter = 'all' | CmpKind

export function CompareSideBySide({ data, check, lectures, notes }: { data: CompareData; check: Check; lectures: string[]; notes: string[] }) {
  const rows = compareRows(data)
  const [filter, setFilter] = useState<CmpFilter>('all')
  const count = (k: CmpKind) => rows.filter((r) => r.kind === k || (k === 'emphasis' && r.emphasis.length > 0)).length
  const filters: { value: CmpFilter; label: string; n: number }[] = [
    { value: 'all', label: '전체', n: rows.length },
    { value: 'missing', label: '빠짐', n: count('missing') },
    { value: 'mismatch', label: '다르게 씀', n: count('mismatch') },
    { value: 'covered', label: '있음', n: count('covered') },
    { value: 'emphasis', label: '강조', n: count('emphasis') },
  ]
  const shown = filter === 'all' ? rows : rows.filter((r) => r.kind === filter || (filter === 'emphasis' && r.emphasis.length > 0))
  return (
    <div className="cmp">
      <div className="cmp-bar">
        <div className="segmented small" role="group" aria-label="교차분석 줄 고르기">
          {filters.map((f) => (
            <button key={f.value} type="button" aria-pressed={filter === f.value} onClick={() => setFilter(f.value)}>
              {f.label} {f.n}
            </button>
          ))}
        </div>
        <p className="muted cmp-legend">같은 개념을 한 줄에 맞췄습니다. 필기에만 더한 내용은 지금 분석 결과에 따로 담기지 않아 이 보기에도 나오지 않습니다.</p>
      </div>
      <div className="cmp-cols" aria-hidden="true">
        <div>
          <strong>강의안</strong>
          {lectures.length > 0 && <span className="muted"> · {lectures.join(', ')}</span>}
        </div>
        <div>
          <strong>내 필기</strong>
          {notes.length > 0 && <span className="muted"> · {notes.join(', ')}</span>}
        </div>
      </div>
      {shown.length === 0 ? (
        <p className="placeholder">없음</p>
      ) : (
        <ul className="cmp-rows">
          {shown.map((r) => (
            <li key={r.key} className={`cmp-row cmp-${r.kind}`}>
              <div className="cmp-tags">
                {r.kind !== 'emphasis' && <span className={`cmp-tag cmp-tag-${r.kind}`}>{KIND_LABEL[r.kind]}</span>}
                {(r.kind === 'emphasis' || r.emphasis.length > 0) && <span className="cmp-tag cmp-tag-emphasis">{KIND_LABEL.emphasis}</span>}
                {check(r.key)}
              </div>
              <div className="cmp-cell">
                <span className="cmp-side">강의안</span>
                {r.lecture ?? <span className="muted">강의안 쪽 글이 비어 있음</span>}
                {r.emphasis.map((e) => (
                  <span key={e.key} className="cmp-detail cmp-emph">
                    강조: {e.point}
                    {e.evidence && ` · ${e.evidence}`} {check(e.key)}
                  </span>
                ))}
              </div>
              <div className={`cmp-cell${r.notes ? '' : ' cmp-empty'}`}>
                <span className="cmp-side">내 필기</span>
                {r.notes ??
                  (r.kind === 'missing' ? (
                    <span>필기에 없음</span>
                  ) : r.kind === 'emphasis' ? (
                    <span className="muted">필기 쪽 비교 결과 없음</span>
                  ) : (
                    <span className="muted">필기 쪽 글이 비어 있음</span>
                  ))}
              </div>
              {r.comment && <p className="cmp-comment muted">{r.comment}</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
