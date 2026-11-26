// 로컬 폴더 수집 중간안(11/16, 멘토 제안): 폴더 고르기·기억·다시 훑기.
// 11/16 결정(브라우저별로 최선): Chrome·Edge는 고른 폴더를 이 브라우저(IndexedDB)에 기억해 '다시 훑기'로 다시 보고,
// Firefox·Safari는 훑을 때마다 폴더를 다시 고른다(webkitdirectory). 자동 감시는 하지 않는다(사용자가 누를 때만).
// 이 파일은 폴더를 읽기만 한다. 후보 계산을 위해 서버로 보내는 것은 화면(LocalFolderPage)이 정하고 화면에 적는다.
import { add, emptyResult, skipDir, skipFolder, type Collected } from '../upload/collect.ts'

// 브라우저 API 타입(lib.dom에 아직 없는 부분만)
type Perm = 'granted' | 'denied' | 'prompt'
export type DirHandle = {
  kind: 'directory'
  name: string
  values(): AsyncIterable<DirHandle | FileHandle>
  queryPermission(opts: { mode: 'read' }): Promise<Perm>
  requestPermission(opts: { mode: 'read' }): Promise<Perm>
}
type FileHandle = { kind: 'file'; name: string; getFile(): Promise<File> }
type Picker = (opts: { id?: string; mode?: 'read' }) => Promise<DirHandle>

// 폴더를 기억할 수 있는 브라우저인지(Chrome·Edge 데스크톱·안드로이드). iframe 안에서는 쓰지 않는다
export function canRemember(): boolean {
  return typeof window !== 'undefined' && 'showDirectoryPicker' in window && window.self === window.top
}

export async function pickRemembered(): Promise<DirHandle> {
  const picker = (window as unknown as { showDirectoryPicker: Picker }).showDirectoryPicker
  return picker({ id: 'damoa-local', mode: 'read' })
}

// 다시 훑을 때 읽기 허락. 버튼을 누른 처리 안에서 불러야 한다(브라우저가 묻는 창을 띄울 수 있음)
export async function ensureRead(handle: DirHandle): Promise<boolean> {
  if ((await handle.queryPermission({ mode: 'read' })) === 'granted') return true
  return (await handle.requestPermission({ mode: 'read' })) === 'granted'
}

// 고른 폴더 안을 읽는다(올리기의 폴더 끌어 놓기와 같은 건너뛰기 규칙: upload/skip.ts, 50MB 초과, 500개까지).
// 건너뛴 파일·폴더는 지우지 않고 out.skipped에 이유와 함께 남긴다(화면이 '건너뛴 파일 N개'로 접어 보인다)
export async function collectFromHandle(root: DirHandle): Promise<Collected> {
  const out = emptyResult()
  async function walk(dir: DirHandle, prefix: string): Promise<void> {
    let items: (DirHandle | FileHandle)[] = []
    try {
      for await (const h of dir.values()) items.push(h)
    } catch {
      out.unreadable.push(prefix || dir.name + '/')
      return
    }
    items = items.sort((a, b) => a.name.localeCompare(b.name))
    for (const h of items) {
      if (out.truncated) return
      const path = prefix + h.name
      if (h.kind === 'directory') {
        if (skipDir(h.name)) {
          skipFolder(out, path)
          continue
        }
        await walk(h, path + '/')
      } else {
        try {
          add(out, await h.getFile(), path)
        } catch {
          out.unreadable.push(path)
        }
      }
    }
  }
  // 경로는 고른 폴더 이름부터(끌어 놓기·폴더 고르기와 같게. 폴더 이름도 과목 근거가 된다).
  // 고른 폴더 자체가 건너뛰는 폴더(build 등)이면 서버도 그 경로를 받지 않으므로 여기서 같이 건너뛴다
  if (skipDir(root.name)) skipFolder(out, root.name)
  else await walk(root, root.name + '/')
  return out
}

// ---- 이 브라우저에 기억하는 것(IndexedDB): 고른 폴더, 넘긴 파일의 지문 -------------------------------
// 사용자마다 따로. '잊기'를 누르면 모두 지운다. 파일 내용·이름은 저장하지 않는다

const DB = 'damoa-local'
const STORE = 'state'

type Saved = { handle?: DirHandle; declined?: string[] }

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1)
    req.onupgradeneeded = () => req.result.createObjectStore(STORE)
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

async function tx<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open()
  try {
    return await new Promise<T>((resolve, reject) => {
      const req = run(db.transaction(STORE, mode).objectStore(STORE))
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => reject(req.error)
    })
  } finally {
    db.close()
  }
}

export async function loadSaved(userId: string): Promise<Saved> {
  try {
    return ((await tx('readonly', (s) => s.get(userId))) as Saved | undefined) ?? {}
  } catch {
    return {} // 사생활 보호 모드 등에서 저장소를 못 쓰면 기억 없이 동작
  }
}

async function save(userId: string, next: Saved): Promise<void> {
  try {
    await tx('readwrite', (s) => s.put(next, userId))
  } catch {
    // 기억하지 못해도 이번 훑기는 그대로 된다
  }
}

export async function rememberFolder(userId: string, handle: DirHandle): Promise<void> {
  const cur = await loadSaved(userId)
  await save(userId, { ...cur, handle })
}

export async function addDeclined(userId: string, shas: string[]): Promise<void> {
  if (shas.length === 0) return
  const cur = await loadSaved(userId)
  const set = new Set([...(cur.declined ?? []), ...shas])
  await save(userId, { ...cur, declined: [...set].slice(-5000) })
}

export async function forget(userId: string): Promise<void> {
  try {
    await tx('readwrite', (s) => s.delete(userId))
  } catch {
    // 지울 것이 없거나 저장소를 못 씀
  }
}
