// 로고 시안을 나란히 보이는 칸(11/21 8번 묶음, '회의 시안' 화면 아래). 설명은 docs/logo-drafts.md.
// 시안마다 사이드바 크기(높이 32px)와 큰 크기(높이 96px)를 흰 바탕과 주 색 바탕 위에 하나씩, 모두 네 칸.
// 맨 위에는 비교용으로 지금 로고를 사이드바 모양 그대로 둔다. 왼쪽 위 로고를 바꾸는 것은 위 시안 목록의 '한글 로고' 줄에서 고른다.
import { draftDef, useDraft } from './drafts.ts'
import { DraftLogo, type LogoVariant } from './logos.tsx'

const LOGO_VARIANTS: LogoVariant[] = ['a', 'b', 'c']
const SIZES = [32, 96] as const
const GROUNDS = [
  { key: 'light', label: '흰 바탕', cls: '' },
  { key: 'accent', label: '주 색 바탕', cls: 'logo-on-accent' },
] as const

function VariantRow({ variant, label, note, picked }: { variant: LogoVariant; label: string; note: string; picked: boolean }) {
  return (
    <li className="logo-row">
      <div className="logo-row-head">
        <strong>{label}</strong>
        <span className="muted">{note}</span>
        {picked && <span className="logo-picked">왼쪽 위에 보이는 중</span>}
      </div>
      <div className="logo-tiles">
        {GROUNDS.map((g) =>
          SIZES.map((h) => (
            <figure key={`${g.key}-${h}`} className={`logo-tile ${g.cls}`}>
              <div className="logo-tile-art">
                <DraftLogo variant={variant} height={h} />
              </div>
              <figcaption>
                {g.label} · 높이 {h}px
              </figcaption>
            </figure>
          )),
        )}
      </div>
    </li>
  )
}

function LogoDrafts() {
  const def = draftDef('logo')
  const value = useDraft('logo')
  return (
    <section className="logo-drafts" id="logo-drafts" aria-label="한글 로고 시안 나란히 보기">
      <h2>한글 로고 시안</h2>
      <p className="muted">
        지금 로고(주 색 네모 안 'D'와 영문 'DAMOA')를 한글 '다모아'로 바꾸는 세 안입니다. 글자는 시스템 글꼴이라 컴퓨터마다 글자 모양이 조금
        다릅니다.
      </p>
      <ul className="logo-list">
        <li className="logo-row">
          <div className="logo-row-head">
            <strong>지금</strong>
            <span className="muted">비교용, 사이드바 모양 그대로</span>
            {value === 'now' && <span className="logo-picked">왼쪽 위에 보이는 중</span>}
          </div>
          <div className="logo-tiles">
            <figure className="logo-tile">
              <div className="logo-tile-art">
                <span className="brand">
                  <span className="brand-mark">D</span>
                  <span className="brand-name">다모아</span>
                  <span className="brand-sub">DAMOA</span>
                </span>
              </div>
              <figcaption>흰 바탕 · 사이드바</figcaption>
            </figure>
          </div>
        </li>
        {LOGO_VARIANTS.map((v) => {
          const option = def.options.find((o) => o.value === v)
          return <VariantRow key={v} variant={v} label={option?.label ?? v} note={option?.note ?? ''} picked={value === v} />
        })}
      </ul>
    </section>
  )
}

export default LogoDrafts
