// 올릴 파일 모으기: 파일·폴더 끌어 놓기와 "폴더 고르기"를 같은 모양(파일 + 상대 경로)으로 바꾼다.
// 폴더 이름("proj01/report_images")은 서버에서 분류 근거로만 쓰고 저장하지 않는다.

export type PickedFile = {
  file: File
  // 놓은 폴더 기준 상대 경로(파일 이름 포함). 파일만 놓았으면 파일 이름만.
  path: string
}

export type Collected = {
  files: PickedFile[]
  skippedDirs: number // 건너뛴 폴더(node_modules, .git 등)
  skippedHidden: number // 숨김 파일·시스템 파일
  tooLarge: string[] // MAX_FILE_BYTES를 넘어 뺀 파일
  truncated: boolean // MAX_FILES를 넘어 나머지를 읽지 않음
  unreadable: string[] // 읽지 못한 파일·폴더(접근 권한, 읽는 사이 지워짐 등). 나머지는 그대로 올린다
}

export const MAX_FILES = 500 // 한 번에 놓을 수 있는 파일 수(서버에는 PER_REQUEST개씩 나눠 보냄)
export const PER_REQUEST = 30 // backend MAX_FILES_PER_REQUEST
export const MAX_FILE_BYTES = 50 * 1024 * 1024 // backend MAX_UPLOAD_BYTES
// 11/26 강의 녹음은 올리지 않고 이 브라우저에서 받아 적으므로 50MB 대신 이 상한(메모리를 생각한 정한 값)
export const MAX_AUDIO_BYTES = 1024 * 1024 * 1024
const AUDIO_NAME = /\.(mp3|m4a|wav|webm|ogg|oga|aac|flac|opus|amr|3gp)$/i

// 과목 자료가 아닌 개발 도구 폴더. 프로젝트 폴더를 통째로 놓으면 수만 개가 될 수 있다
const SKIP_DIRS = new Set([
  'node_modules',
  '.venv',
  'venv',
  '.git',
  '__pycache__',
  '.idea',
  '.vscode',
  'build',
  'dist',
  '.gradle',
  '.next',
  'target',
])
const SKIP_FILES = new Set(['thumbs.db', 'desktop.ini', '.ds_store'])

export function skipDir(name: string): boolean {
  return SKIP_DIRS.has(name) || name.startsWith('.')
}

function skipFile(name: string): boolean {
  return SKIP_FILES.has(name.toLowerCase()) || name.startsWith('.') || name.startsWith('~$')
}

export function emptyResult(): Collected {
  return { files: [], skippedDirs: 0, skippedHidden: 0, tooLarge: [], truncated: false, unreadable: [] }
}

export function add(out: Collected, file: File, path: string): void {
  if (skipFile(file.name)) {
    out.skippedHidden += 1
  } else if (file.size > (AUDIO_NAME.test(file.name) || file.type.startsWith('audio/') ? MAX_AUDIO_BYTES : MAX_FILE_BYTES)) {
    out.tooLarge.push(path || file.name)
  } else if (out.files.length >= MAX_FILES) {
    out.truncated = true
  } else {
    out.files.push({ file, path })
  }
}

function fileOf(entry: FileSystemFileEntry): Promise<File> {
  return new Promise((resolve, reject) => entry.file(resolve, reject))
}

// readEntries는 한 번에 일부(크롬은 100개)만 주므로 빈 배열이 올 때까지 부른다
async function children(dir: FileSystemDirectoryEntry): Promise<FileSystemEntry[]> {
  const reader = dir.createReader()
  const all: FileSystemEntry[] = []
  for (;;) {
    const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject))
    if (batch.length === 0) return all
    all.push(...batch)
  }
}

function relative(entry: FileSystemEntry): string {
  return entry.fullPath.replace(/^\/+/, '')
}

// 항목 하나를 못 읽어도(권한 없는 폴더, 읽는 사이 지워진 파일) 나머지는 계속 읽는다
async function walk(entry: FileSystemEntry, out: Collected): Promise<void> {
  if (out.truncated) return
  if (entry.isFile) {
    try {
      add(out, await fileOf(entry as FileSystemFileEntry), relative(entry))
    } catch {
      out.unreadable.push(relative(entry))
    }
    return
  }
  if (!entry.isDirectory) return
  if (skipDir(entry.name)) {
    out.skippedDirs += 1
    return
  }
  let items: FileSystemEntry[]
  try {
    items = await children(entry as FileSystemDirectoryEntry)
  } catch {
    out.unreadable.push(relative(entry) + '/')
    return
  }
  items.sort((a, b) => a.name.localeCompare(b.name))
  for (const child of items) {
    await walk(child, out)
    if (out.truncated) return
  }
}

// 끌어 놓은 것. 항목(entry)은 이벤트 처리 중에 바로 꺼내 둬야 한다(이벤트가 끝나면 dataTransfer가 비워진다)
export function entriesOf(dataTransfer: DataTransfer): { entries: FileSystemEntry[]; files: File[] } {
  const entries: FileSystemEntry[] = []
  const files: File[] = []
  for (const item of Array.from(dataTransfer.items ?? [])) {
    if (item.kind !== 'file') continue
    const entry = item.webkitGetAsEntry?.()
    if (entry) {
      entries.push(entry)
    } else {
      const file = item.getAsFile()
      if (file) files.push(file)
    }
  }
  if (entries.length === 0 && files.length === 0) files.push(...Array.from(dataTransfer.files))
  return { entries, files }
}

export async function collectDropped(entries: FileSystemEntry[], files: File[]): Promise<Collected> {
  const out = emptyResult()
  for (const file of files) add(out, file, file.name)
  for (const entry of entries) {
    await walk(entry, out)
    if (out.truncated) break
  }
  return out
}

// <input type="file"> (파일 고르기, 폴더 고르기). 폴더 고르기는 webkitRelativePath에 "폴더/하위/파일"이 들어 있다
export function collectPicked(list: FileList | File[] | null): Collected {
  const out = emptyResult()
  for (const file of Array.from(list ?? [])) {
    const path = file.webkitRelativePath || file.name
    const dirs = path.split('/').slice(0, -1)
    if (dirs.some(skipDir)) {
      out.skippedDirs += 1
      continue
    }
    add(out, file, path)
  }
  return out
}

// 서버에 보낼 묶음. 같은 폴더 파일이 한 요청에 모이도록 경로 순으로 나눈다.
// maxBytes: 배포 서버(Blob 방식)는 등록 요청 하나에 읽는 크기 합에 상한이 있다(함수 메모리)
export function chunks<T extends PickedFile>(files: T[], maxBytes = Infinity): T[][] {
  const sorted = [...files].sort((a, b) => a.path.localeCompare(b.path))
  const out: T[][] = []
  let current: T[] = []
  let bytes = 0
  for (const f of sorted) {
    if (current.length > 0 && (current.length >= PER_REQUEST || bytes + f.file.size > maxBytes)) {
      out.push(current)
      current = []
      bytes = 0
    }
    current.push(f)
    bytes += f.file.size
  }
  if (current.length > 0) out.push(current)
  return out
}

// 건너뛴 것 안내 문구(없으면 null)
export function skippedNotice(c: Collected, verb = '올립니다'): string | null {
  const parts: string[] = []
  if (c.truncated) parts.push(`파일이 ${MAX_FILES}개를 넘어 앞의 ${MAX_FILES}개만 ${verb}`)
  if (c.skippedDirs > 0) parts.push(`개발 도구 폴더 ${c.skippedDirs}개(node_modules, .git 등)는 건너뛰었습니다`)
  if (c.tooLarge.length > 0) parts.push(`50MB를 넘는 파일 ${c.tooLarge.length}개는 뺐습니다(${c.tooLarge.slice(0, 3).join(', ')}${c.tooLarge.length > 3 ? ' 등' : ''})`)
  if (c.skippedHidden > 0) parts.push(`숨김·시스템 파일 ${c.skippedHidden}개는 건너뛰었습니다`)
  if (c.unreadable.length > 0) parts.push(`읽지 못한 항목 ${c.unreadable.length}개는 뺐습니다(${c.unreadable.slice(0, 3).join(', ')}${c.unreadable.length > 3 ? ' 등' : ''})`)
  return parts.length > 0 ? parts.join('. ') + '.' : null
}
