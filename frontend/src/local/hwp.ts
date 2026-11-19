// 구형 한글(HWP 5.0 바이너리) 본문 뽑기. 작업용 스레드(office.worker.ts)에서 돌린다.
// 서버(backend/app/integrations/extract/hwp.py)와 같은 방식의 자체 구현: OLE 복합 파일(CFB)의 헤더·FAT·미니 FAT·디렉터리를
// 직접 읽고, FileHeader 속성으로 압축·암호·배포용을 본 뒤 BodyText/Section* 의 문단 글자(태그 67)만 UTF-16LE로 읽는다.
// 압축은 원시 deflate라 fflate의 Inflate(이미 있는 의존성)로 조금씩 넣어 풀고, 상한을 넘기면 멈춘다(압축 폭탄 방지).
// 구역 원시 읽기 합계는 파일 크기까지, 이미 읽은 시작 섹터를 다시 가리키는 구역은 건너뛴다. FAT·미니 FAT는 파일에 필요한 만큼만 읽는다.
// 암호·배포용 문서와 깨진 파일은 예외를 던진다(화면은 본문 없이 이름·경로로만 후보를 낸다).
import { Inflate } from 'fflate'

const MAX_DIR_ENTRIES = 10_000 // 디렉터리 항목 수 상한
const MAX_SECTIONS = 512 // 읽는 구역 수 상한
const MAX_SECTION_BYTES = 20 * 1024 * 1024 // 푼 구역 하나의 상한(office.ts MAX_XML_BYTES와 같게)
const MAX_INFLATE_TOTAL = 40 * 1024 * 1024 // 한 파일에서 푸는 합계 상한(office.ts MAX_XML_TOTAL과 같게)
const INFLATE_STEP = 16 * 1024 // 압축 데이터를 이만큼씩 넣는다(한 번에 늘어나는 메모리를 묶어 둠)
// 이만큼 연달아 넣어도 풀린 바이트가 없으면 멈춘다. 압축이 끝난 뒤 쓰레기 바이트를 계속 넣으면 fflate가 못 쓴 입력을
// 매번 이어 붙여 시간이 크기의 제곱으로 늘기 때문이다(6MB 뒤붙임 실측 0.77초). 정상 압축은 저장 블록 하나(64KB 남짓)
// 안에 글자가 나오므로, 블록이 넣는 단위 경계에 걸쳐도 16KB × 6 = 96KB면 넉넉하다
const IDLE_STEPS = 6
const MAX_RECORDS = 500_000 // 한 파일에서 훑는 레코드 수 상한(서버와 같게)

const SIGNATURE = [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]
const END_OF_CHAIN = 0xfffffffe
const FREE_SECT = 0xffffffff
const MAX_REG_SECT = 0xfffffffa
const NO_STREAM = 0xffffffff

// FileHeader 속성 비트: 0 압축, 1 암호, 2 배포용, 4 DRM, 8 공인 인증서 암호화, 10 공인 인증서 DRM
const FLAG_COMPRESSED = 1 << 0
const FLAG_LOCKED = (1 << 1) | (1 << 4) | (1 << 8) | (1 << 10)
const FLAG_DISTRIBUTION = 1 << 2
const PARA_TEXT = 67
// 인라인·확장 제어 문자는 8글자를 차지한다(제어 문자 + 정보 6글자 + 같은 제어 문자). 나머지(문자 제어)는 한 글자
const CTRL_EIGHT = new Set([1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23])
const CTRL_SPACE = new Set([9, 30, 31]) // 탭, 묶음 빈칸, 고정폭 빈칸

type Entry = { name: string; kind: number; left: number; right: number; child: number; start: number; size: number }

class Cfb {
  private data: Uint8Array
  private view: DataView
  private sectorSize: number
  private sectorCount: number
  private cutoff: number
  private fat: Uint32Array
  private miniFat: Uint32Array
  private mini: Uint8Array
  entries: Entry[]

  constructor(data: Uint8Array) {
    this.data = data
    if (data.length < 512 || SIGNATURE.some((b, i) => data[i] !== b)) throw new Error('OLE 복합 파일이 아님')
    this.view = new DataView(data.buffer, data.byteOffset, data.byteLength)
    const major = this.view.getUint16(26, true)
    const shift = this.view.getUint16(30, true)
    if ((major !== 3 && major !== 4) || (shift !== 9 && shift !== 12) || this.view.getUint16(32, true) !== 6) {
      throw new Error('헤더')
    }
    this.sectorSize = 1 << shift
    this.sectorCount = Math.max(0, Math.ceil((data.length - this.sectorSize) / this.sectorSize))
    this.cutoff = this.view.getUint32(56, true)
    this.fat = this.readFat(this.view.getUint32(44, true), this.view.getUint32(68, true))
    const dir = this.chain(this.view.getUint32(48, true), this.fat, this.sectorSize, (i) => this.sector(i), MAX_DIR_ENTRIES * 128)
    this.entries = []
    const dv = new DataView(dir.buffer, dir.byteOffset, dir.byteLength)
    for (let o = 0; o + 128 <= Math.min(dir.length, MAX_DIR_ENTRIES * 128); o += 128) {
      const nameLen = Math.min(dv.getUint16(o + 64, true), 64)
      const name = new TextDecoder('utf-16le').decode(dir.subarray(o, o + Math.max(nameLen - 2, 0)))
      // 크기는 8바이트지만 버전 3은 위 4바이트가 쓰레기일 수 있다. 쓰는 범위(4GB 미만)만 본다
      const size = major === 3 ? dv.getUint32(o + 120, true) : dv.getUint32(o + 120, true) + dv.getUint32(o + 124, true) * 2 ** 32
      this.entries.push({
        name,
        kind: dir[o + 66],
        left: dv.getUint32(o + 68, true),
        right: dv.getUint32(o + 72, true),
        child: dv.getUint32(o + 76, true),
        start: dv.getUint32(o + 116, true),
        size,
      })
    }
    const root = this.entries[0]
    if (!root || root.kind !== 5) throw new Error('루트 없음')
    // 미니 FAT는 미니 스트림(루트 크기)의 64바이트 칸 수만큼만 쓸모가 있다. 그 뒤는 읽지 않는다(서버와 같게)
    const miniFatLimit = Math.max(this.sectorSize, Math.ceil(Math.min(root.size, data.length) / 64) * 4)
    this.miniFat = u32s(this.chain(this.view.getUint32(60, true), this.fat, this.sectorSize, (i) => this.sector(i), miniFatLimit))
    this.mini =
      root.start !== END_OF_CHAIN && root.size > 0
        ? this.chain(root.start, this.fat, this.sectorSize, (i) => this.sector(i), root.size).subarray(0, root.size)
        : new Uint8Array(0)
  }

  private sector(i: number): Uint8Array {
    if (i >= this.sectorCount) throw new Error('섹터 범위 밖')
    const out = new Uint8Array(this.sectorSize) // 마지막 섹터가 덜 채워진 파일도 있어 0으로 채운다
    const at = (i + 1) * this.sectorSize
    out.set(this.data.subarray(at, Math.min(at + this.sectorSize, this.data.length)))
    return out
  }

  private miniSector(i: number): Uint8Array {
    const at = i * 64
    if (at + 64 > this.mini.length) throw new Error('미니 섹터 범위 밖')
    return this.mini.subarray(at, at + 64)
  }

  private readFat(fatCount: number, difatStart: number): Uint32Array {
    if (fatCount > this.sectorCount) throw new Error('FAT 수')
    // FAT는 파일 안 섹터 수만큼의 칸이면 된다(FAT 섹터 하나에 sectorSize/4칸). 헤더가 더 크게 적어도 그 뒤는 파일 밖만
    // 설명하므로 읽지 않는다. DIFAT가 같은 섹터를 수만 번 가리키게 만든 파일이 FAT를 부풀리지 못하게 한다(서버와 같게)
    fatCount = Math.min(fatCount, Math.ceil((this.sectorCount * 4) / this.sectorSize) + 1)
    const fatSectors = Array.from(u32s(this.data.subarray(76, 512))).filter((s) => s <= MAX_REG_SECT)
    const per = this.sectorSize / 4 - 1
    const seen = new Set<number>()
    let s = difatStart
    while (s <= MAX_REG_SECT && fatSectors.length < fatCount) {
      if (seen.has(s)) throw new Error('DIFAT 고리')
      seen.add(s)
      const values = u32s(this.sector(s))
      for (let k = 0; k < per; k++) if (values[k] <= MAX_REG_SECT) fatSectors.push(values[k])
      s = values[per]
    }
    const used = fatSectors.slice(0, fatCount)
    if (used.length === 0) throw new Error('FAT 없음')
    const fat = new Uint8Array(used.length * this.sectorSize)
    used.forEach((sec, k) => fat.set(this.sector(sec), k * this.sectorSize))
    return u32s(fat)
  }

  // start에서 table(FAT 또는 미니 FAT)을 따라 이어 읽는다. 고리·범위 밖 번호는 깨진 파일로 본다
  private chain(start: number, table: Uint32Array, size: number, read: (i: number) => Uint8Array, limit: number | null): Uint8Array {
    const parts: Uint8Array[] = []
    const seen = new Set<number>()
    let total = 0
    let s = start
    while (s !== END_OF_CHAIN) {
      if (s === FREE_SECT && parts.length === 0) break
      if (s > MAX_REG_SECT || s >= table.length || seen.has(s)) throw new Error('사슬')
      seen.add(s)
      parts.push(read(s))
      total += size
      if (limit !== null && total >= limit) break
      s = table[s]
    }
    const out = new Uint8Array(total)
    parts.forEach((p, k) => out.set(p, k * size))
    return out
  }

  // 저장소 바로 아래 항목의 이름(대문자) → 항목 번호. 형제 나무를 고리 없이 훑는다
  children(index: number): Map<string, number> {
    const out = new Map<string, number>()
    const stack = [this.entries[index].child]
    const seen = new Set<number>()
    while (stack.length > 0) {
      const i = stack.pop() as number
      if (i === NO_STREAM || i >= this.entries.length || seen.has(i)) continue
      seen.add(i)
      const e = this.entries[i]
      if ((e.kind === 1 || e.kind === 2) && !out.has(e.name.toUpperCase())) out.set(e.name.toUpperCase(), i)
      stack.push(e.left, e.right)
    }
    return out
  }

  // 구역이 같은 스트림을 다시 가리키는지 볼 열쇠. 미니 스트림과 일반 섹터는 번호 공간이 따로다
  startKey(index: number): string {
    const e = this.entries[index]
    return `${e.size < this.cutoff ? 'mini' : 'fat'}:${e.start}`
  }

  stream(index: number, limit: number | null = null): Uint8Array {
    const e = this.entries[index]
    if (e.kind !== 2) throw new Error('스트림 아님')
    const size = limit === null ? e.size : Math.min(e.size, limit)
    if (size === 0) return new Uint8Array(0)
    let raw: Uint8Array
    if (e.size < this.cutoff) raw = this.chain(e.start, this.miniFat, 64, (i) => this.miniSector(i), size)
    else {
      if (e.size > this.data.length) throw new Error('스트림 크기')
      raw = this.chain(e.start, this.fat, this.sectorSize, (i) => this.sector(i), size)
    }
    if (raw.length < size) throw new Error('짧은 스트림')
    return raw.subarray(0, size)
  }
}

function u32s(b: Uint8Array): Uint32Array {
  const n = Math.floor(b.length / 4)
  const dv = new DataView(b.buffer, b.byteOffset, b.byteLength)
  const out = new Uint32Array(n)
  for (let i = 0; i < n; i++) out[i] = dv.getUint32(i * 4, true)
  return out
}

// 원시 deflate를 cap바이트까지만 푼다. [푼 바이트, 상한 때문에 멈췄는지]
function inflateCapped(raw: Uint8Array, cap: number): [Uint8Array, boolean] {
  const chunks: Uint8Array[] = []
  let total = 0
  let full = false
  const inflater = new Inflate((chunk) => {
    chunks.push(chunk)
    total += chunk.length
  })
  let idle = 0
  for (let at = 0; at < raw.length && !full && idle < IDLE_STEPS; at += INFLATE_STEP) {
    const end = Math.min(at + INFLATE_STEP, raw.length)
    const before = total
    inflater.push(raw.subarray(at, end), end === raw.length)
    if (total > cap) full = true
    idle = total === before ? idle + 1 : 0
  }
  const out = new Uint8Array(Math.min(total, cap))
  let at = 0
  for (const c of chunks) {
    if (at >= out.length) break
    out.set(c.subarray(0, out.length - at), at)
    at += c.length
  }
  return [out, full]
}

// 문단 글자 레코드(UTF-16LE). 제어 문자는 규격 길이만큼 건너뛰고 줄바꿈·빈칸만 남긴다
export function paraText(raw: Uint8Array): string {
  const n = Math.floor(raw.length / 2)
  const dv = new DataView(raw.buffer, raw.byteOffset, raw.byteLength)
  const dec = new TextDecoder('utf-16le')
  let out = ''
  let start = 0
  let i = 0
  while (i < n) {
    const c = dv.getUint16(i * 2, true)
    if (c >= 32) {
      i++
      continue
    }
    if (i > start) out += dec.decode(raw.subarray(start * 2, i * 2))
    if (c === 10 || c === 13) out += '\n'
    else if (CTRL_SPACE.has(c)) out += ' '
    i += CTRL_EIGHT.has(c) ? 8 : 1
    start = i
  }
  if (start < n) out += dec.decode(raw.subarray(start * 2, n * 2))
  return out.endsWith('\n') ? out : out + '\n'
}

// 구역 스트림(풀린 레코드 열)에서 문단 글자만. 레코드 머리: 태그 10비트, 수준 10비트, 크기 12비트(0xFFF면 다음 4바이트)
// [글자, 훑은 레코드 수]
export function sectionText(body: Uint8Array, budget: number, maxRecords = MAX_RECORDS): [string, number] {
  const dv = new DataView(body.buffer, body.byteOffset, body.byteLength)
  const out: string[] = []
  let chars = 0
  let pos = 0
  let records = 0
  while (pos + 4 <= body.length && chars < budget && records < maxRecords) {
    records++
    const head = dv.getUint32(pos, true)
    pos += 4
    const tag = head & 0x3ff
    let size = head >>> 20
    if (size === 0xfff) {
      if (pos + 4 > body.length) break
      size = dv.getUint32(pos, true)
      pos += 4
    }
    if (pos + size > body.length) break // 잘린 레코드
    if (tag === PARA_TEXT) {
      const t = paraText(body.subarray(pos, pos + size))
      out.push(t)
      chars += t.length
    }
    pos += size
  }
  return [out.join(''), records]
}

export function hwpText(buf: Uint8Array, budget: number): string {
  const cfb = new Cfb(buf)
  const top = cfb.children(0)
  const headerIndex = top.get('FILEHEADER')
  if (headerIndex === undefined) throw new Error('FileHeader 없음')
  const header = cfb.stream(headerIndex, 256)
  if (header.length < 40 || String.fromCharCode(...header.subarray(0, 17)) !== 'HWP Document File') {
    throw new Error('HWP 아님')
  }
  const flags = new DataView(header.buffer, header.byteOffset, header.byteLength).getUint32(36, true)
  if (flags & FLAG_LOCKED) throw new Error('암호 문서')
  if (flags & FLAG_DISTRIBUTION) throw new Error('배포용 문서')
  const bodyIndex = top.get('BODYTEXT')
  if (bodyIndex === undefined || cfb.entries[bodyIndex].kind !== 1) throw new Error('BodyText 없음')
  const sections = [...cfb.children(bodyIndex)]
    .filter(([name]) => /^SECTION\d{1,6}$/.test(name))
    .map(([name, i]) => [Number(name.slice(7)), i] as const)
    .sort((a, b) => a[0] - b[0])
    .slice(0, MAX_SECTIONS)
  const compressed = (flags & FLAG_COMPRESSED) !== 0
  const out: string[] = []
  let chars = 0
  let left = MAX_INFLATE_TOTAL
  let recordsLeft = MAX_RECORDS
  // 구역 원시 읽기 합계 상한. 정상 파일은 구역마다 다른 섹터에 있어 합이 파일 크기를 넘지 못한다.
  // 구역 여러 개가 같은 큰 스트림을 가리키면 풀린 글자가 0이어도 읽기만으로 오래 걸리던 것을 막는다(서버와 같게)
  let rawLeft = buf.length
  const readStarts = new Set<string>()
  for (const [, index] of sections) {
    if (chars >= budget || left <= 0 || recordsLeft <= 0 || rawLeft <= 0) break
    const key = cfb.startKey(index)
    if (cfb.entries[index].size > 0 && readStarts.has(key)) continue // 이미 읽은 시작 섹터(정상 파일에는 없다)
    readStarts.add(key)
    const cap = Math.min(left, MAX_SECTION_BYTES)
    const raw = cfb.stream(index, compressed ? rawLeft : Math.min(cap, rawLeft))
    rawLeft -= raw.length
    const body = compressed ? inflateCapped(raw, cap)[0] : raw
    left -= body.length
    const [t, used] = sectionText(body, budget - chars, recordsLeft)
    recordsLeft -= used
    out.push(t)
    chars += t.length
  }
  return out.join('\n').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim()
}
