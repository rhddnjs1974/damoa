// 팀 회의 시안(11/21 8번 묶음). 지금 화면과 새 보기 시안을 같은 화면에서 바꿔 가며 비교한다.
// - 팀원(cohort=team)만 쓴다. '회의 시안' 화면(/drafts)에서 시안 보기를 켜면, 시안이 있는 화면 위에 바꾸는 줄(DraftSwitch)이 뜬다.
// - 고른 값은 이 브라우저에만 남긴다(localStorage, 사람마다 편의 설정). 서버·다른 사람 화면에는 영향이 없다.
// - 회의에서 한 안을 고르면 그 안을 기본 화면으로 바꾸고 이 시안 장치는 걷는다(9번 묶음).
import { useQuery } from '@tanstack/react-query'
import { useSyncExternalStore } from 'react'
import { getMe, meCohort } from '../api/client.ts'

export type DraftOption = { value: string; label: string; note: string }
export type DraftDef = { key: DraftKey; title: string; path: string; where: string; options: DraftOption[] }

export type DraftKey =
  | 'projects'
  | 'public-profile'
  | 'home-today'
  | 'logo'
  | 'tool-vocab'
  | 'tool-visual'
  | 'tool-summary'
  | 'tool-quiz'
  | 'tool-compare'

const NOW: DraftOption = { value: 'now', label: '지금', note: '지금 화면 그대로' }

// 시안 목록. 각 화면은 useDraft(키)로 고른 값을 읽고, 값에 맞는 보기를 그린다
// '학기 타임라인 넘기는 방향'(키 timeline, 값 side)은 12/2 가로 학기 카드를 기본 화면으로 바꾸며 뺐다. 예전에 고른 값이 저장돼 있어도 쓰지 않는다
export const DRAFTS: DraftDef[] = [
  {
    key: 'projects',
    title: '프로젝트 보여 주는 방식',
    path: '/portfolio',
    where: '포트폴리오 · 프로젝트 탭',
    options: [
      NOW,
      { value: 'board', label: 'A 상태별 칸', note: '계획 / 진행 중 / 완료 칸으로 나누고 보관은 접어 둔다. 진행 관리와 이어진다' },
      { value: 'timeline', label: 'B 기간 타임라인', note: '시작일 기준 세로 타임라인. 학기 타임라인과 같은 모양' },
      { value: 'gallery', label: 'C 표지 갤러리', note: '다모아에 올린 사진 산출물을 표지로, 사진이 없으면 제목 첫 글자 표지. 수상 갤러리와 같은 인상' },
    ],
  },
  {
    key: 'public-profile',
    title: '공개 프로필의 프로젝트 칸',
    path: '/portfolio?tab=profile',
    where: '포트폴리오 · 공개 프로필 탭 맨 아래 공개 화면 미리보기(실제 /p 화면은 바뀌지 않음)',
    options: [NOW, { value: 'split', label: '완료·진행 중 나눔', note: '완료한 프로젝트를 위에, 진행 중을 아래 칸으로 나눈다' }],
  },
  {
    key: 'home-today',
    title: "홈 맨 위 '오늘 할 일'",
    path: '/',
    where: '홈',
    options: [NOW, { value: 'today', label: '오늘 할 일', note: '오늘·내일 마감, 정리할 파일, 유사 파일, 다가오는 시험을 맨 위 한 칸에 모은다' }],
  },
  {
    key: 'logo',
    title: '한글 로고',
    path: '/drafts',
    where: '왼쪽 위 로고(회의 시안 화면에서 세 안을 나란히 봄)',
    options: [
      NOW,
      { value: 'a', label: 'A 글자만', note: '한글 글자 로고만, 상자 없음' },
      { value: 'b', label: 'B 모음 표', note: "'모아' 뜻을 살린 작은 표와 한글 이름" },
      { value: 'c', label: 'C 두 글자', note: "'다모'를 둥근 칸에 넣은 표와 이름" },
    ],
  },
  {
    key: 'tool-vocab',
    title: '플래시 단어장 보기',
    path: '/tools/vocab',
    where: '단어장 결과 화면',
    options: [NOW, { value: 'study', label: '한 장씩 외우기', note: '카드를 한 장씩 넘기며 알아요/모르겠어요, 모르는 카드만 다시' }],
  },
  {
    key: 'tool-visual',
    title: '순서도·마인드맵 보기',
    path: '/tools/visual',
    where: '순서도·마인드맵 결과 화면',
    options: [NOW, { value: 'diagram', label: '그림으로 보기', note: '상자와 화살표 그림(예/아니오 갈래), 마인드맵은 가운데에서 퍼지는 그림. 새 의존성 없이 SVG' }],
  },
  {
    key: 'tool-summary',
    title: '시험 직전 요약본 보기',
    path: '/tools/summary',
    where: '요약본 결과 화면',
    options: [NOW, { value: 'outline', label: '목차와 접기', note: '왼쪽 목차, 주제마다 접고 펼치기' }],
  },
  {
    key: 'tool-quiz',
    title: '빈칸·예상문제 보기',
    path: '/tools/quiz',
    where: '빈칸·예상문제 결과 화면',
    options: [NOW, { value: 'onebyone', label: '한 문제씩', note: '한 문제씩 풀고 진행 막대, 끝나면 틀린 문제만 다시' }],
  },
  {
    key: 'tool-compare',
    title: '강의안-필기 교차분석 보기',
    path: '/tools/compare',
    where: '교차분석 결과 화면',
    options: [NOW, { value: 'sidebyside', label: '좌우 나란히', note: '강의안 쪽과 필기 쪽을 왼쪽·오른쪽에 나란히, 빠짐·다르게 씀·있음·강조를 같은 개념끼리 한 줄에(필기에만 더한 내용은 지금 결과에 없어 나오지 않음)' }],
  },
]

// ---- 저장(이 브라우저만) ----

const STORE_KEY = 'damoa.drafts.v1'
// menu(12/8 박해용 '사용자 입장에서 보이는 내용으로만'): 팀 메뉴(회의 시안·검증·지표)와 시안을 보일지. 기본은 꺼짐이라 팀원도 사용자 화면을 본다
type Stored = { on: boolean; menu: boolean; picks: Partial<Record<DraftKey, string>> }
let current: Stored = read()
const listeners = new Set<() => void>()

function read(): Stored {
  try {
    const raw = window.localStorage.getItem(STORE_KEY)
    const parsed = raw ? (JSON.parse(raw) as Partial<Stored>) : null
    return {
      on: Boolean(parsed?.on),
      menu: parsed?.menu === true,
      picks: parsed?.picks && typeof parsed.picks === 'object' ? parsed.picks : {},
    }
  } catch {
    return { on: false, menu: false, picks: {} }
  }
}

function write(next: Stored): void {
  current = next
  try {
    window.localStorage.setItem(STORE_KEY, JSON.stringify(next))
  } catch {
    // 저장할 수 없는 브라우저(사생활 보호 창 등)면 이 화면을 여는 동안만 기억한다
  }
  listeners.forEach((fn) => fn())
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function setDraftsOn(on: boolean): void {
  write({ ...current, on })
}

export function setTeamMenu(menu: boolean): void {
  write({ ...current, menu })
}

export function pickDraft(key: DraftKey, value: string): void {
  write({ ...current, picks: { ...current.picks, [key]: value } })
}

function useStored(): Stored {
  return useSyncExternalStore(subscribe, () => current, () => current)
}

// 팀원인지(서버 /api/auth/me의 cohort). 응답이 아직 없으면 아니라고 본다
export function useIsTeam(): boolean {
  // staleTime: Infinity: 앱이 이미 받은 me를 읽기만 한다. 화면을 옮길 때마다 /api/auth/me를 다시 받지 않고, 그 요청이 한 번 실패해
  // 앱 전체가 '로그인 상태를 확인하지 못했습니다'로 바뀌는 일이 없게(8번 묶음 검토). 로그인·설정 바꿈 때의 invalidate는 그대로 다시 읽는다
  const me = useQuery({ queryKey: ['me'], queryFn: getMe, retry: false, staleTime: Infinity })
  return me.data ? meCohort(me.data) === 'team' : false
}

// 팀원이거나 관리자(ADMIN_EMAILS)면 설정에서 팀 메뉴를 켤 수 있다
export function useCanTeamMenu(): boolean {
  const me = useQuery({ queryKey: ['me'], queryFn: getMe, retry: false, staleTime: Infinity })
  const team = useIsTeam()
  return team || me.data?.is_admin === true
}

// 팀 메뉴를 보일지: 켤 수 있는 사람이 설정에서 켰을 때만
export function useTeamMenu(): boolean {
  const stored = useStored()
  return useCanTeamMenu() && stored.menu
}

export function useDraftsOn(): boolean {
  const stored = useStored()
  const team = useIsTeam()
  const menu = useTeamMenu()
  return team && menu && stored.on
}

// 이 화면에서 고른 시안 값. 시안 보기·팀 메뉴가 꺼져 있거나 팀원이 아니면 늘 'now'(지금 화면)
export function useDraft(key: DraftKey): string {
  const stored = useStored()
  const on = useDraftsOn()
  if (!on) return 'now'
  const value = stored.picks[key] ?? 'now'
  const def = DRAFTS.find((d) => d.key === key)
  return def?.options.some((o) => o.value === value) ? value : 'now'
}

export function draftDef(key: DraftKey): DraftDef {
  const def = DRAFTS.find((d) => d.key === key)
  if (!def) throw new Error(`없는 시안: ${key}`)
  return def
}
