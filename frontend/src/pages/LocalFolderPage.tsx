// PC 로컬 폴더(11/16, 멘토 중간안 채택): 사용자가 고른 폴더에서 정리 후보만 보여 주고, 적용은 사용자가 승인.
// 11/16 결정: 브라우저별로 최선(Chrome·Edge는 폴더 기억·다시 훑기, 그 밖은 매번 고르기), 승인 전에는 이름·경로·크기·
// 수정 시각·파일 지문·본문 앞부분만 서버로(서버는 저장 안 함), 같은 내용은 '이미 있음'으로 빼기, 과목이 정해진 것만 미리 선택.
// 11/16 검토: 서버에 두 번 나눠 묻는다. 먼저 본문 없이 전체(이미 있는지), 그다음 새로 넣을 후보만 본문을 붙여서.
// 이미 있는 파일·전에 넘긴 파일의 본문은 보내지 않는다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { track } from '../analytics.ts'
import {
  getConfig,
  previewLocal,
  uploadFiles,
  uploadViaBlob,
  type LocalPreview,
  type LocalPreviewItem,
  type Me,
  type Placement,
} from '../api/client.ts'
import { CourseSelect } from '../components/CourseSelect.tsx'
import { MAX_TEXT_CHARS, extractText, sha256Hex } from '../local/extract.ts'
import {
  addDeclined,
  canRemember,
  collectFromHandle,
  ensureRead,
  forget,
  loadSaved,
  pickRemembered,
  rememberFolder,
} from '../local/folder.ts'
import { chunks, collectPicked, skippedNotice, type Collected, type PickedFile, type SkippedItem } from '../upload/collect.ts'
import SkippedList from '../components/SkippedList.tsx'
import { refreshAfterDecision } from '../upload/state.ts'

const PREVIEW_PER_REQUEST = 40 // 서버 MAX_PREVIEW_ITEMS(50) 안에서, 본문 2만 자씩이어도 요청 4.5MB를 넘지 않게
const READ_AT_ONCE = 3 // 동시에 읽는 파일 수(메모리)
const MIN_WEEK = 0
const MAX_WEEK = 53 // backend MIN_WEEK_NO..MAX_WEEK_NO

type Row = {
  key: string
  file: File
  path: string
  sha: string
  method: string
  preview: LocalPreview
  declinedBefore: boolean
  dupOf: string | null // 같은 폴더 안에서 같은 내용인 앞 파일(그 파일만 후보)
  checked: boolean
  courseId: string
  week: string
  done: boolean
  changed: boolean // 훑은 뒤 바뀌거나 지워져 읽을 수 없음
}

type Phase =
  | { step: 'idle' }
  | { step: 'reading' }
  | { step: 'preparing'; done: number; total: number }
  | { step: 'asking'; done: number; total: number }
  | { step: 'review' }
  // current: 지금 저장소로 보내는 파일과 비율(12/8 파일럿 '0/n에서 멈춤': 묶음이 끝나야 숫자가 움직이던 것)
  | { step: 'uploading'; done: number; total: number; current?: string; pct?: number; registering?: boolean }

class Cancelled extends Error {}

function folderOf(path: string): string {
  return path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : ''
}

function nameOf(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1)
}

function weekOk(week: string): boolean {
  if (week === '') return true
  const n = Number(week)
  return Number.isInteger(n) && n >= MIN_WEEK && n <= MAX_WEEK
}

// 같은 폴더 파일을 같은 요청에 모은다(분류기가 한 요청을 한 묶음으로 봄). 한 폴더가 40개를 넘으면 그 폴더만 나눈다
function folderChunks<T extends { path: string }>(items: T[], size = PREVIEW_PER_REQUEST): T[][] {
  const groups = new Map<string, T[]>()
  for (const it of [...items].sort((a, b) => a.path.localeCompare(b.path))) {
    const g = groups.get(folderOf(it.path)) ?? []
    g.push(it)
    groups.set(folderOf(it.path), g)
  }
  const out: T[][] = []
  let cur: T[] = []
  for (const g of groups.values()) {
    if (g.length > size) {
      if (cur.length) out.push(cur)
      cur = []
      for (let i = 0; i < g.length; i += size) out.push(g.slice(i, i + size))
      continue
    }
    if (cur.length + g.length > size) {
      out.push(cur)
      cur = []
    }
    cur.push(...g)
  }
  if (cur.length) out.push(cur)
  return out
}

async function mapLimit<T, R>(items: T[], limit: number, fn: (item: T) => Promise<R>, onDone: () => void): Promise<R[]> {
  const out: R[] = new Array(items.length)
  let next = 0
  async function worker() {
    while (next < items.length) {
      const i = next++
      out[i] = await fn(items[i])
      onDone()
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker))
  return out
}

function Notice({ remember }: { remember: boolean }) {
  return (
    <section className="card local-privacy" aria-label="무엇을 보내나요">
      <h2>무엇을 보내나요</h2>
      <ul className="consent-list">
        <li>
          폴더를 고르면 이 PC에서 파일을 읽은 뒤, 후보를 계산하려고 아래 정보를 바로 다모아 서버로 보냅니다. 파일 자체는 보내지 않습니다.
        </li>
        <li>모든 파일: 파일 이름, 고른 폴더 안의 경로, 크기, 수정 시각, 파일 지문(내용으로 만든 64자리 값, 이미 있는 파일을 찾는 데만 씀).</li>
        <li>
          새로 넣을 후보만(이미 다모아에 있는 파일·전에 넘긴 파일은 빼고): 본문 앞부분 최대 {MAX_TEXT_CHARS.toLocaleString()}자(과목을 추정하는 데만
          씀).
        </li>
        <li>서버는 후보를 계산만 하고 아무것도 저장하지 않습니다. '선택한 N개 올리기'를 누른 파일만 올라가 저장됩니다.</li>
        <li>
          이 브라우저에 기억하는 것: {remember ? '고른 폴더(다시 훑기용)와 ' : ''}넘긴 파일의 지문(다음에 따로 모으려고). "잊기"로 모두 지웁니다.
          {!remember && ' 이 브라우저는 폴더를 기억하지 못해(Firefox·Safari 등) 훑을 때마다 폴더를 다시 고릅니다. 이때 브라우저가 "파일 N개를 업로드"라고 물어도 파일 자체는 올라가지 않습니다.'}
        </li>
      </ul>
    </section>
  )
}

function LocalFolderPage({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const config = useQuery({ queryKey: ['config'], queryFn: getConfig, staleTime: Infinity })
  const savedQuery = useQuery({ queryKey: ['local-folder', me.id], queryFn: () => loadSaved(me.id) })
  const saved = savedQuery.data?.handle ?? null
  const hasMemory = !!saved || (savedQuery.data?.declined?.length ?? 0) > 0
  const [phase, setPhase] = useState<Phase>({ step: 'idle' })
  const [rows, setRows] = useState<Row[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  const [skipped, setSkipped] = useState<SkippedItem[]>([]) // 건너뛴 파일·폴더(지우지 않고 접어서 보인다, 11/26)
  const [error, setError] = useState<string | null>(null)
  const [uploaded, setUploaded] = useState<number | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const applying = useRef(false) // 올리기를 두 번 눌러 같은 파일이 두 번 올라가지 않게(11/17 검토)
  const generation = useRef(0) // 취소·화면 떠남·새 훑기마다 올림. 진행 중인 훑기는 다음 단계 전에 이것을 확인하고 멈춘다
  const busy = phase.step !== 'idle' && phase.step !== 'review'
  const remember = canRemember()

  useEffect(() => {
    const gen = generation
    return () => {
      gen.current += 1 // 화면을 떠나면 진행 중인 훑기를 멈춘다(남은 요청을 보내지 않음)
    }
  }, [])

  const refreshSaved = () => void queryClient.invalidateQueries({ queryKey: ['local-folder', me.id] })

  async function scan(collected: Collected, mine: number) {
    const alive = () => {
      if (generation.current !== mine) throw new Cancelled()
    }
    // 멈추거나 새로 훑은 뒤 늦게 끝난 작업이 진행 표시를 되살리지 않게(11/17 검토)
    const progress = (next: Phase) => {
      if (generation.current === mine) setPhase(next)
    }
    const files = [...collected.files].sort((a, b) => a.path.localeCompare(b.path))
    const unreadable = [...collected.unreadable]
    setSkipped(collected.skipped)
    if (files.length === 0) {
      setNotice(skippedNotice(collected, '봅니다', true) ?? (collected.skipped.length > 0 ? '후보로 볼 파일이 없습니다.' : null))
      progress({ step: 'idle' })
      return
    }
    const { declined = [] } = await loadSaved(me.id)
    alive()
    const declinedSet = new Set(declined)

    // 1) 지문만 만든다(이 PC에서). 읽지 못한 파일은 빼고 계속
    let done = 0
    progress({ step: 'preparing', done: 0, total: files.length })
    const hashed = await mapLimit(
      files,
      READ_AT_ONCE,
      async (f) => {
        alive()
        try {
          return { f, sha: await sha256Hex(f.file) }
        } catch {
          unreadable.push(f.path)
          return null
        }
      },
      () => progress({ step: 'preparing', done: ++done, total: files.length }),
    )
    const ok = hashed.filter((h): h is { f: PickedFile; sha: string } => h !== null).map((h, i) => ({ ...h, key: String(i) }))
    alive()

    // 2) 본문 없이 전체를 묻는다: 이미 있는지
    const meta = (h: (typeof ok)[number], text = ''): LocalPreviewItem => ({
      key: h.key,
      filename: h.f.file.name,
      path: h.f.path,
      size: h.f.file.size,
      modified_at: h.f.file.lastModified > 0 ? h.f.file.lastModified : null,
      sha256: h.sha,
      text,
    })
    const previews = new Map<string, LocalPreview>()
    let asked = 0
    progress({ step: 'asking', done: 0, total: ok.length })
    for (const part of folderChunks(ok.map((h) => ({ ...h, path: h.f.path })))) {
      alive()
      for (const r of (await previewLocal(part.map((h) => meta(h)))).items) previews.set(r.key, r)
      asked += part.length
      progress({ step: 'asking', done: asked, total: ok.length })
    }

    // 3) 새로 넣을 후보(이미 있음·전에 넘긴 파일·폴더 안 같은 내용 빼고)만 본문을 뽑아 다시 묻는다
    const firstOfSha = new Map<string, string>()
    for (const h of ok) if (!firstOfSha.has(h.sha)) firstOfSha.set(h.sha, h.f.path)
    const needText = ok.filter(
      (h) => previews.get(h.key)?.status !== 'same' && !declinedSet.has(h.sha) && firstOfSha.get(h.sha) === h.f.path,
    )
    const methods = new Map<string, string>()
    if (needText.length > 0) {
      done = 0
      progress({ step: 'preparing', done: 0, total: needText.length })
      const texts = await mapLimit(
        needText,
        READ_AT_ONCE,
        async (h) => {
          alive()
          const ex = await extractText(h.f.file)
          methods.set(h.key, ex.method)
          return { h, text: ex.text, path: h.f.path }
        },
        () => progress({ step: 'preparing', done: ++done, total: needText.length }),
      )
      const withText = texts.filter((t) => t.text !== '')
      asked = 0
      progress({ step: 'asking', done: 0, total: withText.length })
      for (const part of folderChunks(withText)) {
        alive()
        for (const r of (await previewLocal(part.map((t) => meta(t.h, t.text)))).items) previews.set(r.key, r)
        asked += part.length
        progress({ step: 'asking', done: asked, total: withText.length })
      }
    }
    alive()

    const next: Row[] = ok.map((h) => {
      const pv = previews.get(h.key)!
      const s = pv.suggestion
      const declinedBefore = declinedSet.has(h.sha)
      const first = firstOfSha.get(h.sha)!
      const dupOf = first !== h.f.path ? first : null
      return {
        key: h.key,
        file: h.f.file,
        path: h.f.path,
        sha: h.sha,
        method: methods.get(h.key) ?? 'skipped',
        preview: pv,
        declinedBefore,
        dupOf,
        // 11/16 결정: 과목이 정해진 것만 미리 선택(전에 넘긴 파일, 폴더 안 같은 내용은 빼고)
        checked: pv.status !== 'same' && !!s?.course_id && !declinedBefore && !dupOf,
        courseId: s?.course_id ?? '',
        week: s?.course_id && s.week_no != null ? String(s.week_no) : '',
        done: false,
        changed: false,
      }
    })
    setNotice(skippedNotice({ ...collected, unreadable }, '봅니다', true))
    setRows(next)
    setPhase({ step: 'review' })
    track('local_scan', {
      files: next.length,
      same: next.filter((r) => r.preview.status === 'same').length,
      version: next.filter((r) => r.preview.status === 'version').length,
    })
  }

  async function run(task: () => Promise<Collected | null>) {
    const mine = ++generation.current
    setError(null)
    setUploaded(null)
    setNotice(null)
    setSkipped([])
    setRows([]) // 앞서 훑은 결과는 지운다(새 폴더 결과와 섞이지 않게)
    try {
      setPhase({ step: 'reading' })
      const collected = await task()
      if (generation.current !== mine) return
      if (collected) await scan(collected, mine)
      else setPhase({ step: 'idle' })
    } catch (err) {
      if (err instanceof Cancelled || generation.current !== mine) return
      const aborted = err instanceof DOMException && err.name === 'AbortError'
      setError(aborted ? null : err instanceof Error ? err.message : String(err))
      setPhase({ step: 'idle' })
    }
  }

  const cancel = () => {
    generation.current += 1
    setRows([])
    setPhase({ step: 'idle' })
    setNotice('훑기를 멈췄습니다. 그 뒤로는 서버에 보내지 않았습니다.')
  }

  const pickFolder = () => {
    if (!remember) {
      input.current?.click()
      return
    }
    void run(async () => {
      const handle = await pickRemembered()
      await rememberFolder(me.id, handle)
      refreshSaved()
      return collectFromHandle(handle)
    })
  }

  const rescan = () => {
    if (!saved) return
    // 읽기 허락은 버튼을 누른 그 처리 안에서 바로 묻는다(브라우저가 사용자 조작 직후에만 묻게 함)
    const permission = ensureRead(saved)
    void run(async () => {
      if (!(await permission)) throw new Error('폴더를 읽을 권한을 받지 못했습니다. 폴더를 다시 골라 주세요')
      return collectFromHandle(saved)
    })
  }

  const forgetAll = () => {
    generation.current += 1
    void forget(me.id).then(() => {
      refreshSaved()
      setRows([])
      setPhase({ step: 'idle' })
    })
  }

  const update = (key: string, patch: Partial<Row>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)))

  const selectable = (r: Row) => r.preview.status !== 'same' && !r.done && !r.dupOf && !r.changed
  const open = rows.filter(selectable)
  const chosen = open.filter((r) => r.checked)
  const badWeek = chosen.filter((r) => r.courseId && !weekOk(r.week))
  const same = rows.filter((r) => r.preview.status === 'same')
  const dups = rows.filter((r) => r.dupOf && r.preview.status !== 'same')
  const groups = useMemo(() => {
    const map = new Map<string, { title: string; rows: Row[] }>()
    for (const r of rows) {
      if (r.preview.status === 'same' || r.done || r.dupOf) continue
      const title = r.declinedBefore ? '전에 넘긴 파일' : (r.preview.suggestion?.course_name ?? '분류 안 됨')
      const g = map.get(title) ?? { title, rows: [] }
      g.rows.push(r)
      map.set(title, g)
    }
    const order = (t: string) => (t === '전에 넘긴 파일' ? 2 : t === '분류 안 됨' ? 1 : 0)
    return [...map.values()].sort((a, b) => order(a.title) - order(b.title) || a.title.localeCompare(b.title))
  }, [rows])

  async function apply() {
    if (chosen.length === 0 || badWeek.length > 0 || applying.current) return
    applying.current = true
    generation.current += 1 // 올리는 동안 남아 있던 훑기 작업이 있으면 멈춘다
    setError(null)
    setUploaded(null)
    setPhase({ step: 'uploading', done: 0, total: chosen.length })
    try {
      await upload()
    } finally {
      applying.current = false
      setPhase({ step: 'review' })
    }
  }

  async function upload() {
    const cfg = config.data ?? (await getConfig())
    const blobMode = cfg.upload_mode === 'blob'
    // 훑은 뒤 바뀌거나 지워진 파일은 빼고 알린다(검토: 묶음 전체가 실패하던 것)
    const readable: Row[] = []
    for (const r of chosen) {
      try {
        await r.file.slice(0, 1).arrayBuffer()
        readable.push(r)
      } catch {
        update(r.key, { changed: true, checked: false })
      }
    }
    const items = readable.map((r) => {
      const s = r.preview.suggestion
      const placement: Placement = {
        course_id: r.courseId || null,
        week_no: r.courseId && r.week !== '' ? Number(r.week) : null,
        suggested_course_id: s?.course_id ?? null,
        suggested_week: s?.course_id ? (s.week_no ?? null) : null,
        confidence: s?.course_id ? s.confidence : null,
      }
      return { file: r.file, path: r.path, placement }
    })
    if (items.length === 0) {
      setNotice('고른 파일이 모두 훑은 뒤 바뀌었거나 지워졌습니다. 다시 훑어 주세요.')
      return
    }
    let done = 0
    setPhase({ step: 'uploading', done: 0, total: items.length })
    try {
      for (const part of chunks(items, blobMode ? cfg.max_request_bytes : Infinity)) {
        const before = done
        if (blobMode) {
          await uploadViaBlob(part, me.id, undefined, ({ index, name, fraction }) => {
            const sent = index + (fraction >= 1 ? 1 : 0)
            setPhase({
              step: 'uploading',
              done: before + sent,
              total: items.length,
              current: sent < part.length ? name : undefined,
              pct: Math.round(fraction * 100),
              registering: sent >= part.length,
            })
          })
        } else {
          setPhase({ step: 'uploading', done, total: items.length, current: part[0]?.file.name, registering: true })
          await uploadFiles(part)
        }
        const paths = new Set(part.map((p) => p.path))
        setRows((rs) => rs.map((r) => (paths.has(r.path) ? { ...r, done: true, checked: false } : r)))
        done += part.length
        setPhase({ step: 'uploading', done, total: items.length })
        refreshAfterDecision(queryClient)
      }
      // 이번에 넘긴(선택하지 않은) 파일은 다음 훑기에서 '전에 넘긴 파일'로 따로 모은다
      await addDeclined(me.id, open.filter((r) => !r.checked).map((r) => r.sha))
      refreshSaved()
      setUploaded(done)
      if (readable.length < chosen.length) setNotice(`훑은 뒤 바뀌었거나 지워진 파일 ${chosen.length - readable.length}개는 빼고 올렸습니다. 다시 훑어 주세요.`)
      track('local_apply', { files: done })
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      setError(done > 0 ? `${done}개를 올린 뒤 멈췄습니다(남은 ${items.length - done}개). ${message}` : message)
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <h1>PC 로컬 폴더</h1>
        <p className="lead">
          고른 폴더에서 다모아에 넣을 파일과 과목·주차 후보를 보여 줍니다. 고르고 고친 뒤 '올리기'를 눌러야 들어갑니다.
        </p>
      </div>
      <Notice remember={remember} />
      <section className="card" aria-label="폴더">
        <div className="local-actions">
          <button type="button" className="primary" onClick={pickFolder} disabled={busy}>
            폴더 고르기
          </button>
          {saved && (
            <button type="button" onClick={rescan} disabled={busy}>
              다시 훑기({saved.name})
            </button>
          )}
          {hasMemory && (
            <button type="button" className="link-button" onClick={forgetAll} disabled={busy}>
              잊기
            </button>
          )}
          {busy && phase.step !== 'uploading' && (
            <button type="button" onClick={cancel}>
              멈추기
            </button>
          )}
          <input
            ref={input}
            type="file"
            className="sr-only"
            aria-label="폴더 고르기(이 브라우저용)"
            // @ts-expect-error webkitdirectory는 표준 속성 목록에 없다
            webkitdirectory=""
            multiple
            onChange={(e) => {
              const list = Array.from(e.target.files ?? []) // 값을 비우면 FileList도 비므로 먼저 옮겨 둔다
              e.target.value = ''
              void run(async () => collectPicked(list))
            }}
          />
        </div>
        <p className="muted">
          바탕화면·문서·다운로드 폴더 자체는 브라우저가 막습니다. 그 안의 과목 폴더(예: 문서 안의 '3학년 2학기' 폴더)를 골라 주세요. 하위 폴더까지
          500개를 봅니다.
        </p>
        {phase.step === 'reading' && <p className="muted">폴더를 읽는 중…</p>}
        {phase.step === 'preparing' && (
          <p className="muted">
            파일을 읽는 중… {phase.done}/{phase.total}개(이 PC에서)
          </p>
        )}
        {phase.step === 'asking' && (
          <p className="muted">
            후보를 계산하는 중… {phase.done}/{phase.total}개
          </p>
        )}
        {notice && <p className="status">{notice}</p>}
        {phase.step !== 'reading' && <SkippedList items={skipped} />}
        {error && <p className="status status-error">{error}</p>}
      </section>

      {rows.length > 0 && (
        <section className="card" aria-label="후보">
          <div className="local-summary">
            <h2>후보</h2>
            <span className="muted">
              파일 {rows.length}개 · 새로 넣을 후보 {open.length}개 · 이미 있음 {same.length}개
            </span>
            <span className="local-bulk">
              <button type="button" className="link-button" onClick={() => setRows((rs) => rs.map((r) => (selectable(r) ? { ...r, checked: true } : r)))}>
                모두 선택
              </button>
              <button type="button" className="link-button" onClick={() => setRows((rs) => rs.map((r) => ({ ...r, checked: false })))}>
                모두 해제
              </button>
            </span>
          </div>
          {groups.map((g) => (
            <div key={g.title} className="local-group" role="group" aria-label={g.title}>
              <h3>
                {g.title} <span className="muted">{g.rows.length}개</span>
              </h3>
              <ul className="local-rows">
                {g.rows.map((r) => {
                  const s = r.preview.suggestion
                  return (
                    <li key={r.key} className="local-row">
                      <label className="check local-name">
                        <input
                          type="checkbox"
                          checked={r.checked}
                          disabled={busy || r.changed}
                          aria-label={`${r.path} 올리기`}
                          onChange={(e) => update(r.key, { checked: e.target.checked })}
                        />
                        <span>
                          {folderOf(r.path) && <span className="result-folder">{folderOf(r.path)}/</span>}
                          {nameOf(r.path)}
                        </span>
                      </label>
                      <div className="local-place">
                        <CourseSelect
                          label={`${r.path} 과목`}
                          value={r.courseId}
                          onChange={(v) =>
                            // 과목을 바꾸면 주차도 다시 정한다(제안한 과목으로 돌아오면 제안한 주차)
                            update(r.key, {
                              courseId: v,
                              week: v && v === s?.course_id && s.week_no != null ? String(s.week_no) : '',
                              checked: r.checked || !!v,
                            })
                          }
                        />
                        <label>
                          주차{' '}
                          <input
                            type="number"
                            min={MIN_WEEK}
                            max={MAX_WEEK}
                            step={1}
                            value={r.courseId ? r.week : ''}
                            disabled={!r.courseId}
                            className="week-input"
                            placeholder="모름"
                            aria-label={`${r.path} 주차`}
                            aria-invalid={!weekOk(r.week)}
                            onChange={(e) => update(r.key, { week: e.target.value })}
                          />
                        </label>
                      </div>
                      <div className="local-meta muted">
                        {r.changed && <span className="status-error">훑은 뒤 바뀌었거나 지워져 뺐습니다. </span>}
                        {r.preview.status === 'version' && r.preview.existing && (
                          <span className="pill">
                            새 판(이미 있는 '{r.preview.existing.filename}'{r.preview.existing.course_name ? `, ${r.preview.existing.course_name}` : ''}과 내용이 다름)
                          </span>
                        )}
                        {s?.course_id ? ` 확신 ${Math.round(s.confidence * 100)}%` : ' 과목을 정하지 못함'}
                        {(r.method === 'none' || r.method === 'error') && ' · 본문 없음(이름·경로로만)'}
                        {r.declinedBefore && ' · 전에 넘겨 본문은 보내지 않았습니다(이름·경로로만)'}
                        {s && s.reasons.length > 0 && <span title={s.reasons.join('\n')}> · 근거 {s.reasons.length}개</span>}
                        {r.courseId && !weekOk(r.week) && <span className="status-error"> · 주차는 {MIN_WEEK}~{MAX_WEEK} 사이 정수</span>}
                      </div>
                    </li>
                  )
                })}
              </ul>
            </div>
          ))}
          {dups.length > 0 && (
            <details className="local-same">
              <summary>폴더 안에서 같은 내용 {dups.length}개(앞 파일만 후보)</summary>
              <ul>
                {dups.map((r) => (
                  <li key={r.key}>
                    {r.path} = {r.dupOf}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {same.length > 0 && (
            <details className="local-same">
              <summary>이미 다모아에 있음 {same.length}개(같은 내용)</summary>
              <ul>
                {same.map((r) => (
                  <li key={r.key}>
                    {r.path} → {r.preview.existing?.course_name ?? '분류 안 됨'}
                    {r.preview.existing?.week_no != null ? ` · ${r.preview.existing.week_no}주차` : ''}
                  </li>
                ))}
              </ul>
            </details>
          )}
          <div className="local-apply">
            <button type="button" className="primary" disabled={busy || chosen.length === 0 || badWeek.length > 0} onClick={() => void apply()}>
              {phase.step === 'uploading' ? `올리는 중… ${phase.done}/${phase.total}개` : `선택한 ${chosen.length}개 올리기`}
            </button>
            {phase.step === 'uploading' && (
              <span className="muted" aria-live="polite">
                {phase.registering
                  ? '올린 파일을 과목에 넣는 중입니다'
                  : phase.current
                    ? `${phase.current} ${phase.pct ?? 0}%`
                    : '준비하는 중'}
              </span>
            )}
            {badWeek.length > 0 && <span className="status status-error">주차를 고칠 파일이 {badWeek.length}개 있습니다.</span>}
            {uploaded !== null && (
              <span className="status">
                {uploaded}개를 올렸습니다. <Link to="/">홈</Link>이나 과목 화면에서 볼 수 있습니다.
              </span>
            )}
          </div>
        </section>
      )}
    </div>
  )
}

export default LocalFolderPage
