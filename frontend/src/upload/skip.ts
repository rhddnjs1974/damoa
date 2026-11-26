// 올리지 않고 건너뛰는 파일·폴더 규칙(끌어 놓기 올리기, 파일·폴더 고르기, PC 로컬 폴더 공용).
// 목록은 skip-rules.json 한 곳에 두고, 서버(backend/app/domain/services/skip_rules.py)도 같은 목록을 쓴다.
// 서버 시험(backend/tests/test_skip_rules.py)이 이 JSON과 서버 목록이 같은지 본다(한쪽에만 고치면 시험이 실패).
// 11/26: 작업 도구가 만드는 중간 파일(CAD 백업·잠금, 빌드 결과물, 편집기 임시 파일)을 더했다. 목록과 이유는 docs/local-folder.md.
// 사용자 자료일 수 있는 것(.zip, .pdf, 이미지, 코드 원본, 3D 모델 .obj)은 거르지 않는다.
// 브라우저 없이 Node에서도 돌릴 수 있는 순수 함수.
import rules from './skip-rules.json' with { type: 'json' }

// 건너뛴 이유. 화면에는 SKIP_LABEL의 말로 보인다
export type SkipReason = 'dir' | 'system' | 'hidden' | 'lock' | 'backup' | 'build' | 'temp'

export const SKIP_LABEL: Record<SkipReason, string> = {
  dir: '개발 도구·빌드 폴더',
  system: '시스템 파일',
  hidden: '숨김 파일',
  lock: '잠금 파일(열려 있는 동안 생김)',
  backup: '자동 백업 파일',
  build: '빌드 결과물',
  temp: '임시·편집기 파일',
}

const DIRS = new Set(rules.dirs)
const NAMES = rules.names as Record<string, SkipReason>
const PREFIXES = Object.entries(rules.prefixes) as [string, SkipReason][]
const WRAPPED = Object.entries(rules.wrapped) as [string, SkipReason][]
const SUFFIXES = Object.entries(rules.suffixes) as [string, SkipReason][]
const EXTENSIONS = rules.extensions as Record<string, SkipReason>
const OBJ_DIRS = new Set(rules.objDirs)

// 폴더 이름 하나. 건너뛰면 'dir'
export function skipDirReason(name: string): SkipReason | null {
  return DIRS.has(name) || name.startsWith('.') ? 'dir' : null
}

export function skipDir(name: string): boolean {
  return skipDirReason(name) !== null
}

// 파일 이름 하나(폴더는 보지 않음). folders: 이 파일이 든 폴더 이름들(.obj는 Visual Studio 빌드 폴더 안일 때만 거른다)
export function skipFileReason(name: string, folders: string[] = []): SkipReason | null {
  const lower = name.toLowerCase()
  if (Object.hasOwn(NAMES, lower)) return NAMES[lower]
  for (const [prefix, reason] of PREFIXES) if (lower.startsWith(prefix)) return reason
  for (const [mark, reason] of WRAPPED) if (lower.length > 2 * mark.length && lower.startsWith(mark) && lower.endsWith(mark)) return reason
  for (const [suffix, reason] of SUFFIXES) if (lower.endsWith(suffix)) return reason
  const dot = lower.lastIndexOf('.')
  const ext = dot > 0 ? lower.slice(dot) : ''
  if (ext && Object.hasOwn(EXTENSIONS, ext)) return EXTENSIONS[ext]
  if (ext === rules.objExtension && folders.some((f) => OBJ_DIRS.has(f.toLowerCase()))) return 'build'
  return null
}

// 상대 경로("과목/build/a.o") 전체를 본다. 폴더 이름 하나라도 걸리면 'dir'. 서버 skip_reason과 같은 순서
export function skipPathReason(path: string): SkipReason | null {
  const parts = path.replace(/\\/g, '/').split('/').filter((p) => p !== '' && p !== '.')
  const name = parts.pop() ?? ''
  if (parts.some(skipDir)) return 'dir'
  return skipFileReason(name, parts)
}
