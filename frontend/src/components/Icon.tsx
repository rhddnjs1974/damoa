// 다모아 아이콘(11/20 7번 묶음, 결정 10). 외부 아이콘 세트를 쓰지 않고 24x24 격자에 직접 그렸다.
// 규칙: 선만 쓴다(fill 없음), 선 굵기 1.75, 끝과 꺾임은 둥글게, 색은 글자색(currentColor)을 따른다.
// 크기는 기본이 글자 크기(1em)이고, size로 16·20px 두 단계를 고른다. 목록과 새 아이콘 그리는 법은 docs/icons.md.
// 꾸밈용이라 기본은 화면 낭독기에서 숨긴다(aria-hidden). 아이콘만 있는 버튼은 버튼에 aria-label을 단다.
// label을 주면 그 이름을 가진 그림(role="img")으로 읽힌다.
import type { ReactNode } from 'react'

export type IconName =
  | 'home'
  | 'timeline'
  | 'portfolio'
  | 'similar'
  | 'vocab'
  | 'visual'
  | 'summary'
  | 'quiz'
  | 'compare'
  | 'metrics'
  | 'verify'
  | 'check'
  | 'settings'
  | 'search'
  | 'upload'
  | 'feedback'
  | 'eclass'
  | 'folder'
  | 'external'
  | 'close'
  | 'menu'
  | 'plus'
  | 'chevron-left'
  | 'chevron-down'
  | 'logout'
  | 'chevron-right'
  | 'arrow-left'
  | 'arrow-right'
  | 'arrow-down'

// 이름별 그림. 좌표는 24x24 격자 기준이고, 둘레에 2px쯤 여백을 둔다(선이 잘리지 않게)
const SHAPES: Record<IconName, ReactNode> = {
  // 홈: 지붕 + 벽 + 문
  home: (
    <>
      <path d="M3.5 11 12 4.5l8.5 6.5" />
      <path d="M6 9.5v10h12v-10" />
      <path d="M10 19.5v-5h4v5" />
    </>
  ),
  // 학기 타임라인: 세로 줄 위 세 마디와 길이가 다른 막대
  timeline: (
    <>
      <circle cx="6" cy="6.5" r="1.75" />
      <circle cx="6" cy="12" r="1.75" />
      <circle cx="6" cy="17.5" r="1.75" />
      <path d="M6 8.25v2M6 13.75v2" />
      <path d="M10.5 6.5h9M10.5 12h6M10.5 17.5h7.5" />
    </>
  ),
  // 포트폴리오: 손잡이가 달린 서류 가방
  portfolio: (
    <>
      <rect x="3.5" y="7.5" width="17" height="12" rx="2" />
      <path d="M9 7.5V6a1.5 1.5 0 0 1 1.5-1.5h3A1.5 1.5 0 0 1 15 6v1.5" />
      <path d="M3.5 12.5h17" />
      <path d="M11 12.5v1.5h2v-1.5" />
    </>
  ),
  // 유사 파일: 겹친 두 장의 문서
  similar: (
    <>
      <path d="M9 7V5a1 1 0 0 1 1-1h6l3.5 3.5V16a1 1 0 0 1-1 1H15" />
      <rect x="4.5" y="7" width="10.5" height="13" rx="1.5" />
      <path d="M7.5 11.5h4.5M7.5 14.5h4.5M7.5 17.5h2.5" />
    </>
  ),
  // 플래시 단어장: 앞뒤로 포갠 카드, 앞 카드에 낱말 한 줄
  vocab: (
    <>
      <path d="M7 8.5v-2A1.5 1.5 0 0 1 8.5 5h11A1.5 1.5 0 0 1 21 6.5v7.5a1.5 1.5 0 0 1-1.5 1.5H17" />
      <rect x="3" y="8.5" width="14" height="10.5" rx="1.5" />
      <path d="M7 13.75h6" />
    </>
  ),
  // 순서도·마인드맵: 위 상자 하나에서 아래 상자 둘로 갈라짐
  visual: (
    <>
      <rect x="9" y="3.5" width="6" height="5" rx="1" />
      <rect x="3.5" y="15.5" width="6" height="5" rx="1" />
      <rect x="14.5" y="15.5" width="6" height="5" rx="1" />
      <path d="M12 8.5V12M6.5 15.5V12h11v3.5" />
    </>
  ),
  // 단권화 요약본: 책등이 있는 한 권, 줄 셋
  summary: (
    <>
      <path d="M6.5 3.5h11A1.5 1.5 0 0 1 19 5v14.5a1 1 0 0 1-1 1H6.5A1.5 1.5 0 0 1 5 19V5a1.5 1.5 0 0 1 1.5-1.5Z" />
      <path d="M8 3.5v17" />
      <path d="M11 8h5M11 11.5h5M11 15h3" />
    </>
  ),
  // 빈칸·예상문제: 글줄 하나와 비워 둔 칸
  quiz: (
    <>
      <rect x="3.5" y="5" width="17" height="14" rx="2" />
      <path d="M7 9.5h10M7 14.5h2.5" />
      <path d="M12.5 15.5h4.5" />
    </>
  ),
  // 강의안-필기 교차분석: 서로 건너가는 두 화살표
  compare: (
    <>
      <path d="M4 8.5h14.5M15 5l3.5 3.5L15 12" />
      <path d="M20 15.5H5.5M9 12l-3.5 3.5L9 19" />
    </>
  ),
  // 지표: 퍼센트 기호
  metrics: (
    <>
      <circle cx="7.5" cy="7.5" r="2.25" />
      <circle cx="16.5" cy="16.5" r="2.25" />
      <path d="M18.5 5.5l-13 13" />
    </>
  ),
  // 검증: 동그라미 안 체크
  verify: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M8.25 12.25l2.5 2.5 5-5.25" />
    </>
  ),
  // 체크(제출함 같은 상태 표시)
  check: <path d="M5 12.5l4.25 4.25L19 7" />,
  // 설정: 손잡이 셋인 조절 막대(톱니바퀴 대신)
  settings: (
    <>
      <path d="M4 7h8.5M16.5 7H20M4 12h2.5M10.5 12H20M4 17h10.5M18.5 17H20" />
      <circle cx="14.5" cy="7" r="2" />
      <circle cx="8.5" cy="12" r="2" />
      <circle cx="16.5" cy="17" r="2" />
    </>
  ),
  // 검색: 돋보기
  search: (
    <>
      <circle cx="10.5" cy="10.5" r="6" />
      <path d="M15 15l5 5" />
    </>
  ),
  // 올리기: 받침 위로 올라가는 화살표
  upload: (
    <>
      <path d="M12 15V4.5M7.5 9L12 4.5 16.5 9" />
      <path d="M4.5 14.5v3a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-3" />
    </>
  ),
  // 의견: 말풍선과 글줄
  feedback: (
    <>
      <path d="M5.5 5h13A1.5 1.5 0 0 1 20 6.5v8a1.5 1.5 0 0 1-1.5 1.5H11l-4.5 3.5V16h-1A1.5 1.5 0 0 1 4 14.5v-8A1.5 1.5 0 0 1 5.5 5Z" />
      <path d="M8 9.5h8M8 12.5h5" />
    </>
  ),
  // eClass: 기둥이 선 학교 건물
  eclass: (
    <>
      <path d="M3.5 9L12 4.5 20.5 9" />
      <path d="M5.5 10v7.5M10 10v7.5M14 10v7.5M18.5 10v7.5" />
      <path d="M3.5 19.5h17" />
    </>
  ),
  // 로컬 폴더: 탭이 달린 폴더
  folder: (
    <path d="M3.5 7A1.5 1.5 0 0 1 5 5.5h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5v8.5A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5Z" />
  ),
  // 바깥 링크(새 탭에서 eClass 열기)
  external: (
    <>
      <path d="M13.5 4.5h6v6M19.5 4.5L11 13" />
      <path d="M17 14v4a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 5 18V9a1.5 1.5 0 0 1 1.5-1.5h4" />
    </>
  ),
  // 닫기·빼기
  close: <path d="M6.5 6.5l11 11M17.5 6.5l-11 11" />,
  // 메뉴(좁은 화면 서랍 열기)
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  // 더하기(넣기)
  plus: <path d="M12 5.5v13M5.5 12h13" />,
  'chevron-left': <path d="M14.5 6l-6 6 6 6" />,
  'chevron-down': <path d="M6 9.5l6 6 6-6" />,
  logout: (
    <>
      <path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4" />
      <path d="M10 16l-4-4 4-4" />
      <path d="M6 12h10" />
    </>
  ),
  'chevron-right': <path d="M9.5 6l6 6-6 6" />,
  'arrow-left': <path d="M19 12H5.5M10.5 7l-5 5 5 5" />,
  'arrow-right': <path d="M5 12h13.5M13.5 7l5 5-5 5" />,
  'arrow-down': <path d="M12 5v13.5M7 13.5l5 5 5-5" />,
}

function Icon({
  name,
  size,
  label,
  className,
}: {
  name: IconName
  size?: 16 | 20 // 주지 않으면 글자 크기(1em)를 따른다
  label?: string // 주면 화면 낭독기가 이 이름으로 읽는다(꾸밈이 아닐 때만)
  className?: string
}) {
  const px = size ?? '1em'
  return (
    <svg
      className={['icon', size ? `icon-${size}` : '', className ?? ''].filter(Boolean).join(' ')}
      width={px}
      height={px}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      focusable="false"
      {...(label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true })}
    >
      {SHAPES[name]}
    </svg>
  )
}

export default Icon
