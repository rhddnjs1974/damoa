// 사용 통계(Amplitude, 11/16 결정: 기능 사용량은 분석 솔루션으로, EU 서버, 기본 꺼짐·동의해야 보냄).
//
// 보내는 것: 화면 종류(정해 둔 화면 목록의 이름만. 주소 속 번호·검색어는 보내지 않음), 쓴 기능 종류(예: AI 도구 이름),
// 다모아 사용자 번호, 브라우저가 알려 주는 브라우저·운영체제 정보, 화면을 열 때마다 새로 만드는 임의 기기 번호,
// 사용자 구분(user property cohort: 팀원인지 파일럿 참가자인지, 11/20 6번 묶음).
// 시연(demo)·시험(test) 계정은 보내지 않는다(서버가 받을 곳 키를 주지 않고, 여기서도 한 번 더 막는다).
// 보내지 않는 것: 이메일·이름, 파일 이름·내용, 검색어, IP 주소(ipAddress: false), 입력 칸·클릭 자동 수집, 세션 시작·끝.
// 브라우저에 아무것도 저장하지 않는다(식별값 저장 안 함, 못 보낸 기록도 메모리에만).
// 동의하지 않았거나 서버에 키가 없으면 SDK를 불러오지도 않는다(공개 프로필 /p/와 로그인 화면은 이 모듈을 켜지 않음).
// 철회·로그아웃·다른 사용자로 바뀜: 그 순간 SDK 인스턴스를 멈추고(새 기록 안 만듦, 아직 못 보낸 기록은 보내지 않고 버림)
// 다음에 켤 때는 새 인스턴스를 만든다(11/16 검토: 앞 사람의 기록·기기 번호·세션이 이어지지 않게).
// 자료 재사용률은 여기가 아니라 다모아 DB에서 계산한다(app/domain/services/reuse.py).

import { matchPath } from 'react-router-dom'

// lite 빌드: 진단(IndexedDB 기록)·원격 설정·자동 수집 플러그인이 아예 없다(11/16 검토: 전체 빌드는 진단용 저장소를 만듦)
type Amp = typeof import('@amplitude/analytics-browser/lite')
type Instance = ReturnType<Amp['createInstance']>
type Active = { inst: Instance; userId: string; apiKey: string; serverZone: string; cohort: string | null; freeze: () => void }

let amp: Amp | null = null
let loading: Promise<Amp | null> | null = null
let active: Active | null = null
let generation = 0 // 끄거나 사용자가 바뀔 때마다 올림. 불러오는 동안 바뀌었으면 켜지 않는다
let unloadHooked = false

// 보내는 화면 이름은 이 목록의 것만(목록에 없는 주소는 '(기타)'). 도구 이름은 정해진 다섯 개만 그대로
const PAGES = [
  '/',
  '/courses',
  '/courses/:id',
  '/settings',
  '/similar',
  '/search',
  '/portfolio',
  '/portfolio/projects/:id',
  '/tools/:tool',
  '/artifacts/:id',
  '/metrics',
  '/local',
]
const TOOLS = new Set(['vocab', 'visual', 'summary', 'quiz', 'compare'])

export function pageName(pathname: string): string {
  for (const pattern of PAGES) {
    const m = matchPath({ path: pattern, end: true }, pathname)
    if (!m) continue
    if (pattern === '/tools/:tool') return TOOLS.has(m.params.tool ?? '') ? `/tools/${m.params.tool}` : '/tools/:tool'
    return pattern
  }
  return '(기타)'
}

export type AnalyticsConfig = {
  userId: string
  apiKey: string | null
  serverZone: string
  consent: boolean | null
  cohort?: string | null // 사용자 구분(team·pilot·demo·test). demo·test면 보내지 않는다
}

const NO_ANALYTICS_COHORTS = new Set(['demo', 'test'])

// 못 보낸 기록을 브라우저 저장소(localStorage)가 아니라 메모리에만 둔다(다음에 브라우저를 연 다른 세션에서 보내지 않게)
function memoryStorage() {
  const m = new Map<string, unknown>()
  return {
    isEnabled: async () => true,
    get: async (k: string) => m.get(k),
    getRaw: async (k: string) => (m.has(k) ? JSON.stringify(m.get(k)) : undefined),
    set: async (k: string, v: unknown) => void m.set(k, v),
    remove: async (k: string) => void m.delete(k),
    reset: async () => m.clear(),
  }
}

function stop(): void {
  generation += 1
  if (!active) return
  active.inst.setOptOut(true) // 새 기록을 만들지 않음
  active.freeze() // 아직 못 보낸 기록도 보내지 않음(이 인스턴스는 다시 쓰지 않는다)
  active = null
}

// 동의했고 키가 있으면 켜고, 아니면 끈다
export async function syncAnalytics(cfg: AnalyticsConfig | null): Promise<void> {
  const on = !!cfg && cfg.consent === true && !!cfg.apiKey && !NO_ANALYTICS_COHORTS.has(cfg.cohort ?? '')
  if (!on || !cfg?.apiKey) {
    stop()
    return
  }
  const cohort = cfg.cohort ?? null
  if (
    active &&
    active.userId === cfg.userId &&
    active.apiKey === cfg.apiKey &&
    active.serverZone === cfg.serverZone &&
    active.cohort === cohort
  )
    return
  stop()
  const mine = generation
  const sdk = await load()
  if (!sdk || mine !== generation) return // 불러오는 동안 철회·로그아웃·사용자 바뀜
  const inst = sdk.createInstance()
  let config: { offline?: boolean } | null = null
  // 설정 객체를 잡아 두는 플러그인(이벤트는 그대로 통과). 멈출 때 offline으로 바꿔 전송 플러그인이 보내지 않게 한다
  void inst.add({
    name: 'damoa-freeze',
    type: 'enrichment',
    setup: async (c: unknown) => {
      config = c as { offline?: boolean }
    },
    execute: async <T,>(event: T) => event,
  } as unknown as Parameters<Instance['add']>[0])
  void inst.init(cfg.apiKey, cfg.userId, {
    serverZone: cfg.serverZone === 'US' ? 'US' : 'EU',
    // 자동 수집은 모두 끔. 화면 이동은 정해 둔 화면 이름으로 직접 보낸다
    autocapture: {
      attribution: false,
      pageViews: false,
      sessions: false,
      formInteractions: false,
      fileDownloads: false,
      pageUrlEnrichment: false,
      elementInteractions: false,
      frustrationInteractions: false,
      networkTracking: false,
      webVitals: false,
      performanceTracking: false,
    },
    trackingOptions: { ipAddress: false, language: false, platform: true },
    remoteConfig: { fetchRemoteConfig: false }, // Amplitude 쪽 설정으로 자동 수집이 켜지지 않게
    enableDiagnostics: false,
    identityStorage: 'none',
    storageProvider: memoryStorage() as never,
    optOut: false,
    // 네트워크가 다시 붙을 때 offline을 false로 되돌려 멈춘 기록을 보내는 감시 플러그인을 쓰지 않는다(11/16 검토)
    offline: null,
  }).promise
  const freeze = () => {
    if (config) config.offline = true
  }
  if (mine !== generation) {
    // init을 기다리는 동안 철회·로그아웃: 이 인스턴스는 쓰지 않는다
    inst.setOptOut(true)
    freeze()
    return
  }
  active = { inst, userId: cfg.userId, apiKey: cfg.apiKey, serverZone: cfg.serverZone, cohort, freeze }
  // 사용자 구분을 user property로 붙인다(Amplitude에서 팀원·파일럿 사용량을 나눠 보려고)
  if (cohort) void inst.identify(new sdk.Identify().set('cohort', cohort))
  if (!unloadHooked) {
    unloadHooked = true
    window.addEventListener('pagehide', () => {
      if (!active) return
      active.inst.setTransport('beacon')
      void active.inst.flush()
    })
  }
}

function load(): Promise<Amp | null> {
  if (amp) return Promise.resolve(amp)
  loading ??= import('@amplitude/analytics-browser/lite')
    .then((m) => {
      amp = m
      return m
    })
    .catch(() => {
      loading = null // 다음에 다시 시도
      return null
    })
  return loading
}

// 기능을 쓸 때 한 줄. 꺼져 있으면 아무것도 하지 않는다. props에는 개인정보·자료 이름·검색어를 넣지 말 것
export function track(event: string, props?: Record<string, string | number | boolean | null>): void {
  if (!active) return
  active.inst.track(event, props)
}

// 로그아웃·로그인 풀림: 그 자리에서 멈춘다. 다음 로그인 사용자는 새 인스턴스로 시작
export function resetAnalytics(): void {
  stop()
}
