// 시험용 최소 HWP 5.0 파일 작성기(실제 HWP 파일을 저장소에 넣지 않으려고). 서버 시험(backend/tests/test_hwp.py)의 작성기를 줄인 것.
// OLE 복합 파일(버전 3, 섹터 512바이트): 0번 FAT, 1번 디렉터리, 2번 미니 FAT, 3번부터 미니 스트림.
// 스트림은 FileHeader와 BodyText/Section0 둘뿐이고 둘 다 미니 스트림(4096바이트 미만)에 둔다. 구역은 원시 deflate로 압축한다.
import { deflateSync } from 'fflate'

const SS = 512
const END = 0xfffffffe
const FREE = 0xffffffff
const NONE = 0xffffffff

function u16le(text: string): Uint8Array {
  const out = new Uint8Array(text.length * 2)
  for (let i = 0; i < text.length; i++) {
    out[i * 2] = text.charCodeAt(i) & 0xff
    out[i * 2 + 1] = text.charCodeAt(i) >> 8
  }
  return out
}

function record(tag: number, payload: Uint8Array): Uint8Array {
  const out = new Uint8Array(4 + payload.length)
  new DataView(out.buffer).setUint32(0, tag | (payload.length << 20), true) // 0xFFF바이트 미만만 쓴다
  out.set(payload, 4)
  return out
}

function concat(parts: Uint8Array[]): Uint8Array {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0))
  let at = 0
  for (const p of parts) {
    out.set(p, at)
    at += p.length
  }
  return out
}

// 문단마다 문단 머리(66)와 문단 글자(67, 끝은 문단 나눔 13)
export function minimalHwp(paragraphs: string[]): Uint8Array {
  const section = concat(paragraphs.flatMap((p) => [record(66, new Uint8Array(22)), record(67, u16le(`${p}\r`))]))
  const body = deflateSync(section) // 원시 deflate(zlib 머리 없음)
  const header = new Uint8Array(256)
  header.set(new TextEncoder().encode('HWP Document File'))
  const hv = new DataView(header.buffer)
  hv.setUint32(32, 0x05000300, true)
  hv.setUint32(36, 1, true) // 압축
  const mini = new Uint8Array(256 + Math.ceil(body.length / 64) * 64)
  mini.set(header)
  mini.set(body, 256)
  if (mini.length > SS * 8) throw new Error('시험용 작성기는 짧은 본문만')
  const miniSectors = mini.length / 64
  const miniFat = new Uint32Array(SS / 4).fill(FREE)
  for (let i = 0; i < 4; i++) miniFat[i] = i === 3 ? END : i + 1 // FileHeader: 미니 섹터 0~3
  for (let i = 4; i < miniSectors; i++) miniFat[i] = i === miniSectors - 1 ? END : i + 1 // Section0: 4부터

  const dir = new Uint8Array(SS)
  const dv = new DataView(dir.buffer)
  const entry = (k: number, name: string, type: number, right: number, child: number, start: number, size: number) => {
    const o = k * 128
    if (name) dir.set(u16le(`${name}\0`), o)
    dv.setUint16(o + 64, name ? (name.length + 1) * 2 : 0, true)
    dir[o + 66] = type
    dir[o + 67] = 1
    dv.setUint32(o + 68, NONE, true)
    dv.setUint32(o + 72, right, true)
    dv.setUint32(o + 76, child, true)
    dv.setUint32(o + 116, start, true)
    dv.setUint32(o + 120, size, true)
  }
  const miniStreamSectors = Math.ceil(mini.length / SS)
  entry(0, 'Root Entry', 5, NONE, 1, 3, mini.length)
  entry(1, 'FileHeader', 2, 2, NONE, 0, 256)
  entry(2, 'BodyText', 1, NONE, 3, 0, 0)
  entry(3, 'Section0', 2, NONE, NONE, 4, body.length)

  const fat = new Uint32Array(SS / 4).fill(FREE)
  fat[0] = 0xfffffffd
  fat[1] = END
  fat[2] = END
  for (let i = 0; i < miniStreamSectors; i++) fat[3 + i] = i === miniStreamSectors - 1 ? END : 4 + i

  const head = new Uint8Array(SS)
  head.set([0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1])
  const h = new DataView(head.buffer)
  h.setUint16(24, 0x3e, true)
  h.setUint16(26, 3, true)
  h.setUint16(28, 0xfffe, true)
  h.setUint16(30, 9, true)
  h.setUint16(32, 6, true)
  h.setUint32(44, 1, true) // FAT 섹터 수
  h.setUint32(48, 1, true) // 디렉터리 첫 섹터
  h.setUint32(56, 4096, true)
  h.setUint32(60, 2, true) // 미니 FAT 첫 섹터
  h.setUint32(64, 1, true)
  h.setUint32(68, END, true)
  for (let i = 0; i < 109; i++) h.setUint32(76 + i * 4, i === 0 ? 0 : FREE, true)

  const u8 = (a: Uint32Array) => {
    const out = new Uint8Array(a.length * 4)
    a.forEach((v, i) => new DataView(out.buffer).setUint32(i * 4, v, true))
    return out
  }
  const ministream = new Uint8Array(miniStreamSectors * SS)
  ministream.set(mini)
  return concat([head, u8(fat), dir, u8(miniFat), ministream])
}
