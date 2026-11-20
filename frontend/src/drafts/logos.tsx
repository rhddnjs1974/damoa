// 한글 로고 세 시안(11/21 8번 묶음, 피드백 'AI 디자인 같다' 근거 5). 설명은 docs/logo-drafts.md.
// 모두 직접 그린 SVG에 시스템 글꼴의 한글 '다모아'를 얹는다(글꼴 파일을 불러오지 않음).
// 색은 index.css 맨 끝 '로고 시안' 절의 --logo-* 변수로만 준다. 흰 바탕(기본)과 주 색 바탕(.logo-on-accent 안)에서 값이 바뀐다.
// 좌표는 높이 32 격자. height만 바꾸면(32px, 96px) 같은 그림이 그대로 커진다.

// drafts.ts의 logo 옵션 값과 같다(지금 로고는 'now')
export type LogoVariant = 'a' | 'b' | 'c'

// 글자 폭을 글꼴과 상관없이 고정(textLength, 글자 사이만 늘이고 줄임). 한글 한 글자는 거의 정사각이라 글자 크기 × 3 근처
function Name({ x, size, width }: { x: number; size: number; width: number }) {
  return (
    <text className="logo-name" x={x} y={16} fontSize={size} dominantBaseline="central" textLength={width} lengthAdjust="spacing">
      다모아
    </text>
  )
}

// A 글자만: 상자 없이 '다모아' 세 글자와 끝에 주 색 점 하나
function LogoA() {
  return (
    <>
      <Name x={0} size={22} width={68} />
      <circle className="logo-accent" cx={73} cy={23} r={3} />
    </>
  )
}

// B 모음 표: 3×3 작은 칸이 아래부터 차오른다(왼쪽 아래 여섯 칸이 찬 칸, 나머지 셋은 빈 칸). 자료가 모여 쌓인다는 뜻
const B_FILLED = [
  [1, 0, 0],
  [1, 1, 0],
  [1, 1, 1],
]

function LogoB() {
  return (
    <>
      {B_FILLED.map((row, r) =>
        row.map((on, c) => (
          <rect
            key={`${r}-${c}`}
            className={on ? 'logo-accent' : 'logo-soft'}
            x={1 + c * 8}
            y={5 + r * 8}
            width={6}
            height={6}
            rx={1.5}
          />
        )),
      )}
      <Name x={32} size={20} width={62} />
    </>
  )
}

// C 두 글자: 둥근 칸 두 개로 된 한 줄 표에 '다'(찬 칸)와 '모'(빈 칸), 옆에 이름
function LogoC() {
  return (
    <>
      <rect className="logo-accent" x={0.75} y={4.75} width={22.5} height={22.5} rx={6} />
      <rect className="logo-outline" x={25.75} y={4.75} width={22.5} height={22.5} rx={6} strokeWidth={1.5} />
      <text className="logo-cell-on" x={12} y={16} fontSize={14} dominantBaseline="central" textAnchor="middle">
        다
      </text>
      <text className="logo-cell" x={37} y={16} fontSize={14} dominantBaseline="central" textAnchor="middle">
        모
      </text>
      <Name x={56} size={20} width={62} />
    </>
  )
}

const WIDTH: Record<LogoVariant, number> = { a: 78, b: 96, c: 120 }

// 로고 하나. 화면 낭독기에는 '다모아' 한 단어로 읽힌다
export function DraftLogo({ variant, height = 32 }: { variant: LogoVariant; height?: number }) {
  const w = WIDTH[variant]
  return (
    <svg
      className="logo-svg"
      role="img"
      aria-label="다모아"
      width={(w * height) / 32}
      height={height}
      viewBox={`0 0 ${w} 32`}
    >
      {variant === 'a' ? <LogoA /> : variant === 'b' ? <LogoB /> : <LogoC />}
    </svg>
  )
}
