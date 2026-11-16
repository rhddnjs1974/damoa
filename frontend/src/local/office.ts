// DOCX·PPTX·HWPX 본문 뽑기(압축된 XML). 작업용 스레드(office.worker.ts)에서 돌린다(11/17 검토: 이상한 파일이 화면을 멈추지 않게).
// 서버 본문 추출(backend/app/integrations/extract/text.py)과 같게: 글자 칸만, 문단 끝은 줄바꿈, 탭·줄바꿈·공백 요소는 띄어쓰기.
import { unzipSync, type Unzipped } from 'fflate'

const MAX_XML_BYTES = 20 * 1024 * 1024 // 압축을 푼 XML 하나의 상한(압축 폭탄 방지)
const MAX_XML_TOTAL = 40 * 1024 * 1024 // 한 파일에서 푸는 XML 합계 상한
const SPACE_TAGS = new Set(['tab', 'br', 'cr', 'lineBreak', 'fwSpace', 'nbSpace']) // 띄어쓰기로 바꿀 요소(접두어 뺀 이름)

const ENTITY: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" }

function unescapeXml(s: string): string {
  return s.replace(/&(#x[0-9a-f]+|#\d+|\w+);/gi, (all, code: string) => {
    if (code[0] === '#') {
      const n = code[1].toLowerCase() === 'x' ? parseInt(code.slice(2), 16) : parseInt(code.slice(1), 10)
      return Number.isFinite(n) && n <= 0x10ffff ? String.fromCodePoint(n) : all
    }
    return ENTITY[code] ?? all
  })
}

function localName(tagBody: string): string {
  // "hp:tab/" → "tab", "w:br w:type=..." → "br"
  const name = tagBody.replace(/^\//, '').split(/[\s/>]/, 1)[0] ?? ''
  return name.includes(':') ? name.slice(name.indexOf(':') + 1) : name
}

// 글자 칸 안쪽: 자식 요소 중 탭·줄바꿈은 띄어쓰기, 나머지 요소는 지우고 글자만(한 번 훑기)
function innerText(s: string): string {
  let out = ''
  let i = 0
  while (i < s.length) {
    const lt = s.indexOf('<', i)
    if (lt < 0) {
      out += s.slice(i)
      break
    }
    out += s.slice(i, lt)
    const gt = s.indexOf('>', lt)
    if (gt < 0) break
    if (SPACE_TAGS.has(localName(s.slice(lt + 1, gt)))) out += ' '
    i = gt + 1
  }
  return unescapeXml(out)
}

// XML에서 글자 칸(<w:t>, <a:t>, <hp:t>)만 앞에서부터 꺼낸다. 정규식 대신 한 번 훑고, budget자를 채우면 멈춘다
export function xmlText(xml: string, tag: string, para: string, budget: number): string {
  const out: string[] = []
  let chars = 0
  let i = 0
  const open = `<${tag}`
  const close = `</${tag}>`
  const paraEnd = `</${para}>`
  while (i < xml.length && chars < budget) {
    const lt = xml.indexOf('<', i)
    if (lt < 0) break
    if (xml.startsWith(paraEnd, lt)) {
      out.push('\n')
      i = lt + paraEnd.length
      continue
    }
    const gt = xml.indexOf('>', lt)
    if (gt < 0) break
    const body = xml.slice(lt + 1, gt)
    if (xml.startsWith(open, lt) && /[\s>/]/.test(xml[lt + open.length] ?? '')) {
      if (body.endsWith('/')) {
        i = gt + 1 // <w:t/> 빈 칸
        continue
      }
      const end = xml.indexOf(close, gt)
      if (end < 0) break
      const text = innerText(xml.slice(gt + 1, end))
      out.push(text)
      chars += text.length
      i = end + close.length
      continue
    }
    if (body[0] !== '/' && SPACE_TAGS.has(localName(body))) out.push(' ') // 글자 칸 밖의 탭·줄바꿈 요소
    i = gt + 1
  }
  return out.join('').replace(/\n{3,}/g, '\n\n').trim()
}

function num(name: string): number {
  const m = name.match(/(\d+)\.xml$/)
  return m ? Number(m[1]) : 0
}

function zipParts(buf: Uint8Array, wanted: (name: string) => boolean): Unzipped {
  let total = 0
  return unzipSync(buf, {
    filter: (f) => {
      if (!wanted(f.name) || f.originalSize > MAX_XML_BYTES) return false
      total += f.originalSize
      return total <= MAX_XML_TOTAL
    },
  })
}

export function officeText(kind: string, buf: Uint8Array, budget: number): string {
  const dec = new TextDecoder('utf-8')
  const pick = (parts: Unzipped, names: string[], tag: string, para: string) => {
    const out: string[] = []
    let left = budget
    for (const n of names) {
      if (left <= 0 || !parts[n]) continue
      const t = xmlText(dec.decode(parts[n]), tag, para, left)
      out.push(t)
      left -= t.length
    }
    return out.join('\n')
  }
  if (kind === 'docx') {
    const names = ['word/document.xml', 'word/footnotes.xml', 'word/endnotes.xml']
    return pick(zipParts(buf, (n) => names.includes(n)), names, 'w:t', 'w:p')
  }
  if (kind === 'pptx') {
    const parts = zipParts(buf, (n) => /^ppt\/(slides\/slide|notesSlides\/notesSlide)\d+\.xml$/.test(n))
    const slides = Object.keys(parts).filter((n) => n.startsWith('ppt/slides/')).sort((a, b) => num(a) - num(b))
    const notes = Object.keys(parts).filter((n) => n.startsWith('ppt/notesSlides/')).sort((a, b) => num(a) - num(b))
    return pick(parts, [...slides, ...notes], 'a:t', 'a:p')
  }
  const parts = zipParts(buf, (n) => /^Contents\/section\d+\.xml$/.test(n))
  return pick(parts, Object.keys(parts).sort((a, b) => num(a) - num(b)), 'hp:t', 'hp:p')
}
