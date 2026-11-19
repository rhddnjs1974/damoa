// 문서 조각을 한글(.hwpx)로(11/19, 결정 8 내보내기). 새 의존성 없이 fflate(이미 있음, MIT)로 OWPML 꾸러미를 직접 묶는다.
//
// 형식 근거: HWPX는 한컴이 공개한 OWPML(Open Word-Processor Markup Language, KS X 6101) 꾸러미다. OCF(EPUB 꾸러미와 같은 꼴)
// ZIP 안에 아래 부분을 둔다. 이름공간은 한글 2014 이후 파일이 쓰는 2011판(http://www.hancom.co.kr/hwpml/2011/...)이다.
//   mimetype                  첫 항목, 압축하지 않음(STORED). 내용 'application/hwp+zip'
//   version.xml               hv:HCFVersion(xmlVersion 1.4, 문서 종류 WORDPROCESSOR. 'tagetApplication'은 표준의 철자 그대로)
//   META-INF/container.xml    ocf:rootfile → Contents/content.hpf(본 꾸러미), Preview/PrvText.txt(미리 보기 글)
//   META-INF/manifest.xml     빈 odf:manifest(암호화하지 않음)
//   Contents/content.hpf      OPF 꾸러미: metadata(제목·언어), manifest(header, section0, settings), spine(header, section0)
//   Contents/header.xml       hh:head: 글꼴(7개 언어 모두 맑은 고딕), 테두리 1개, 글자 모양 6개, 문단 모양 6개, 개요 번호 1개, 스타일 '바탕글' 1개
//   Contents/section0.xml     hs:sec: 첫 문단 첫 run에 hp:secPr(A4 세로, 여백)과 hp:colPr(1단), 그다음 문단마다 hp:p > hp:run > hp:t
//   settings.xml              ha:HWPApplicationSetting(커서 위치)
//   Preview/PrvText.txt       글만 뽑은 미리 보기(파일 탐색기용)
// 단위는 HWPUNIT(1pt = 100, 1mm ≈ 283.465). 쪽 나눔은 다음 문단의 pageBreak="1".
// 최소 구조라 표는 한글 표(hp:tbl)로 만들지 않고 줄마다 한 문단(첫 칸 굵게, 나머지는 ' · '로 이음)으로 쓴다. 목록 번호도 글로 넣는다.
// 한글에서 실제로 열리는지는 사람이 확인해야 한다(docs/ai-tools.md '내보내기'). 순수 함수(브라우저 없이 Node에서도 돌아감).
import { strToU8, zipSync, type Zippable } from 'fflate'
import { artifactBlocks, itemMarks, type Block, type ExportArtifact, type QuizPart } from './blocks.ts'
import { cleanText, esc } from './xml.ts'

const NS = {
  ha: 'http://www.hancom.co.kr/hwpml/2011/app',
  hp: 'http://www.hancom.co.kr/hwpml/2011/paragraph',
  hs: 'http://www.hancom.co.kr/hwpml/2011/section',
  hc: 'http://www.hancom.co.kr/hwpml/2011/core',
  hh: 'http://www.hancom.co.kr/hwpml/2011/head',
  hpf: 'http://www.hancom.co.kr/schema/2011/hpf',
  opf: 'http://www.idpf.org/2007/opf/',
}
const XMLNS = Object.entries(NS).map(([k, v]) => `xmlns:${k}="${v}"`).join(' ')
const XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
const FONT = '맑은 고딕'

// 글자 모양 번호(header.xml의 hh:charPr id와 같아야 함)
const CH = { normal: 0, bold: 1, title: 2, h2: 3, h3: 4, muted: 5 } as const
// 문단 모양 번호(hh:paraPr id). list0~2는 목록 단계별 들여쓰기
const PA = { normal: 0, heading: 1, list0: 2, list1: 3, list2: 4, title: 5 } as const

function charPr(id: number, height: number, bold: boolean, color = '#000000'): string {
  const seven = (v: number) => `hangul="${v}" latin="${v}" hanja="${v}" japanese="${v}" other="${v}" symbol="${v}" user="${v}"`
  return (
    `<hh:charPr id="${id}" height="${height}" textColor="${color}" shadeColor="none" useFontSpace="0" useKerning="0" symMark="NONE" borderFillIDRef="1">` +
    `<hh:fontRef ${seven(0)}/><hh:ratio ${seven(100)}/><hh:spacing ${seven(0)}/><hh:relSz ${seven(100)}/><hh:offset ${seven(0)}/>` +
    (bold ? '<hh:bold/>' : '') +
    '<hh:underline type="NONE" shape="SOLID" color="#000000"/><hh:strikeout shape="NONE" color="#000000"/>' +
    '<hh:outline type="NONE"/><hh:shadow type="NONE" color="#B2B2B2" offsetX="10" offsetY="10"/></hh:charPr>'
  )
}

function paraPr(id: number, o: { left?: number; intent?: number; prev?: number; next?: number; keepWithNext?: boolean; align?: string }): string {
  const m = (name: string, v = 0) => `<hc:${name} value="${v}" unit="HWPUNIT"/>`
  return (
    `<hh:paraPr id="${id}" tabPrIDRef="0" condense="0" fontLineHeight="0" snapToGrid="1" suppressLineNumbers="0" checked="0">` +
    `<hh:align horizontal="${o.align ?? 'LEFT'}" vertical="BASELINE"/><hh:heading type="NONE" idRef="0" level="0"/>` +
    `<hh:breakSetting breakLatinWord="KEEP_WORD" breakNonLatinWord="KEEP_WORD" widowOrphan="0" keepWithNext="${o.keepWithNext ? 1 : 0}" keepLines="0" pageBreakBefore="0" lineWrap="BREAK"/>` +
    '<hh:autoSpacing eAsianEng="0" eAsianNum="0"/>' +
    `<hh:margin>${m('intent', o.intent)}${m('left', o.left)}${m('right')}${m('prev', o.prev)}${m('next', o.next)}</hh:margin>` +
    '<hh:lineSpacing type="PERCENT" value="160" unit="HWPUNIT"/>' +
    '<hh:border borderFillIDRef="1" offsetLeft="0" offsetRight="0" offsetTop="0" offsetBottom="0" connect="0" ignoreMargin="0"/></hh:paraPr>'
  )
}

// 개요 번호(구역의 outlineShapeIDRef가 가리킴). 한글 기본 개요 꼴
function outlineNumbering(): string {
  const fmt = ['DIGIT', 'HANGUL_SYLLABLE', 'DIGIT', 'HANGUL_SYLLABLE', 'DIGIT', 'HANGUL_SYLLABLE', 'CIRCLED_DIGIT']
  const txt = ['^1.', '^2.', '^3)', '^4)', '(^5)', '(^6)', '^7']
  return (
    '<hh:numberings itemCnt="1"><hh:numbering id="1" start="0">' +
    fmt
      .map(
        (f, i) =>
          `<hh:paraHead start="1" level="${i + 1}" align="LEFT" useInstWidth="1" autoIndent="1" widthAdjust="0" textOffsetType="PERCENT" textOffset="50" numFormat="${f}" charPrIDRef="4294967295" checkable="0">${txt[i]}</hh:paraHead>`,
      )
      .join('') +
    '</hh:numbering></hh:numberings>'
  )
}

export function headerXml(): string {
  const langs = ['HANGUL', 'LATIN', 'HANJA', 'JAPANESE', 'OTHER', 'SYMBOL', 'USER']
  const border = (side: string) => `<hh:${side} type="NONE" width="0.1 mm" color="#000000"/>`
  const chars = [
    charPr(CH.normal, 1000, false),
    charPr(CH.bold, 1000, true),
    charPr(CH.title, 1600, true),
    charPr(CH.h2, 1300, true),
    charPr(CH.h3, 1100, true),
    charPr(CH.muted, 900, false, '#666666'),
  ]
  const paras = [
    paraPr(PA.normal, { next: 400 }),
    paraPr(PA.heading, { prev: 1000, next: 400, keepWithNext: true }),
    paraPr(PA.list0, { left: 1600, intent: -1600, next: 200 }),
    paraPr(PA.list1, { left: 3200, intent: -1600, next: 200 }),
    paraPr(PA.list2, { left: 4800, intent: -1600, next: 200 }),
    paraPr(PA.title, { next: 600, keepWithNext: true }),
  ]
  return (
    `${XML_HEAD}<hh:head ${XMLNS} version="1.4" secCnt="1">` +
    '<hh:beginNum page="1" footnote="1" endnote="1" pic="1" tbl="1" equation="1"/>' +
    '<hh:refList>' +
    `<hh:fontfaces itemCnt="${langs.length}">` +
    langs.map((l) => `<hh:fontface lang="${l}" fontCnt="1"><hh:font id="0" face="${FONT}" type="TTF" isEmbedded="0"/></hh:fontface>`).join('') +
    '</hh:fontfaces>' +
    '<hh:borderFills itemCnt="1"><hh:borderFill id="1" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">' +
    '<hh:slash type="NONE" Crooked="0" isCounter="0"/><hh:backSlash type="NONE" Crooked="0" isCounter="0"/>' +
    ['leftBorder', 'rightBorder', 'topBorder', 'bottomBorder'].map(border).join('') +
    '<hh:diagonal type="SOLID" width="0.1 mm" color="#000000"/></hh:borderFill></hh:borderFills>' +
    `<hh:charProperties itemCnt="${chars.length}">${chars.join('')}</hh:charProperties>` +
    '<hh:tabProperties itemCnt="1"><hh:tabPr id="0" autoTabLeft="0" autoTabRight="0"/></hh:tabProperties>' +
    outlineNumbering() +
    `<hh:paraProperties itemCnt="${paras.length}">${paras.join('')}</hh:paraProperties>` +
    '<hh:styles itemCnt="1"><hh:style id="0" type="PARA" name="바탕글" engName="Normal" paraPrIDRef="0" charPrIDRef="0" nextStyleIDRef="0" langID="1042" lockForm="0"/></hh:styles>' +
    '</hh:refList>' +
    '<hh:compatibleDocument targetProgram="HWP201X"><hh:layoutCompatibility/></hh:compatibleDocument>' +
    '<hh:docOption><hh:linkinfo path="" pageInherit="0" footnoteInherit="0"/></hh:docOption>' +
    '<hh:trackchageConfig flags="56"/>' +
    '</hh:head>'
  )
}

// 구역 설정: A4 세로(210mm×297mm를 HWPUNIT로 59528×84188. OWPML에서 세로 쪽은 landscape="WIDELY"),
// 여백 왼오 30mm·위 20mm·아래 15mm, 머리말·꼬리말 15mm
const SEC_PR =
  '<hp:secPr id="" textDirection="HORIZONTAL" spaceColumns="1134" tabStop="8000" tabStopVal="4000" tabStopUnit="HWPUNIT" outlineShapeIDRef="1" memoShapeIDRef="0" textVerticalWidthHead="0" masterPageCnt="0">' +
  '<hp:grid lineGrid="0" charGrid="0" wonggojiFormat="0"/>' +
  '<hp:startNum pageStartsOn="BOTH" page="0" pic="0" tbl="0" equation="0"/>' +
  '<hp:visibility hideFirstHeader="0" hideFirstFooter="0" hideFirstMasterPage="0" border="SHOW_ALL" fill="SHOW_ALL" hideFirstPageNum="0" hideFirstEmptyLine="0" showLineNumber="0"/>' +
  '<hp:lineNumberShape restartType="0" countBy="0" distance="0" startNumber="0"/>' +
  '<hp:pagePr landscape="WIDELY" width="59528" height="84188" gutterType="LEFT_ONLY">' +
  '<hp:margin header="4252" footer="4252" gutter="0" left="8504" right="8504" top="5668" bottom="4252"/></hp:pagePr>' +
  '<hp:footNotePr><hp:autoNumFormat type="DIGIT" userChar="" prefixChar="" suffixChar=")" supscript="0"/>' +
  '<hp:noteLine length="-1" type="SOLID" width="0.12 mm" color="#000000"/><hp:noteSpacing betweenNotes="283" belowLine="567" aboveLine="850"/>' +
  '<hp:numbering type="CONTINUOUS" newNum="1"/><hp:placement place="EACH_COLUMN" beneathText="0"/></hp:footNotePr>' +
  '<hp:endNotePr><hp:autoNumFormat type="DIGIT" userChar="" prefixChar="" suffixChar=")" supscript="0"/>' +
  '<hp:noteLine length="14692344" type="SOLID" width="0.12 mm" color="#000000"/><hp:noteSpacing betweenNotes="0" belowLine="567" aboveLine="850"/>' +
  '<hp:numbering type="CONTINUOUS" newNum="1"/><hp:placement place="END_OF_DOCUMENT" beneathText="0"/></hp:endNotePr>' +
  ['BOTH', 'EVEN', 'ODD']
    .map(
      (t) =>
        `<hp:pageBorderFill type="${t}" borderFillIDRef="1" textBorder="PAPER" headerInside="0" footerInside="0" fillArea="PAPER"><hp:offset left="1417" right="1417" top="1417" bottom="1417"/></hp:pageBorderFill>`,
    )
    .join('') +
  '</hp:secPr>'
const COL_PR = '<hp:ctrl><hp:colPr id="" type="NEWSPAPER" layout="LEFT" colCount="1" sameSz="1" sameGap="0"/></hp:ctrl>'

type Run = { text: string; ch: number }
type Para = { runs: Run[]; pa: number; pageBreak?: boolean }

// 줄바꿈은 같은 문단 안의 hp:lineBreak
const tXml = (text: string) => `<hp:t>${cleanText(text).split('\n').map(esc).join('<hp:lineBreak/>')}</hp:t>`

function toParas(blocks: Block[]): Para[] {
  const out: Para[] = []
  let brk = false
  const push = (p: Para) => {
    out.push(brk ? { ...p, pageBreak: true } : p)
    brk = false
  }
  for (const b of blocks) {
    switch (b.t) {
      case 'title':
        push({ runs: [{ text: b.text, ch: CH.title }], pa: PA.title })
        break
      case 'h2':
        push({ runs: [{ text: b.text, ch: CH.h2 }], pa: PA.heading })
        break
      case 'h3':
        push({ runs: [{ text: b.text, ch: CH.h3 }], pa: PA.heading })
        break
      case 'p':
        push({ runs: [{ text: b.text, ch: b.muted ? CH.muted : b.bold ? CH.bold : CH.normal }], pa: PA.normal })
        break
      case 'list': {
        const marks = itemMarks(b)
        b.items.forEach((it, i) => {
          const lv = Math.min(2, it.level ?? 0)
          push({ runs: [{ text: `${marks[i] ?? (lv > 0 ? '◦' : '•')} ${it.text}`, ch: CH.normal }], pa: [PA.list0, PA.list1, PA.list2][lv] })
        })
        break
      }
      case 'table':
        // 머리 줄은 흐린 글로 칸 이름만, 줄마다 첫 칸 굵게 + 나머지 칸
        push({ runs: [{ text: b.head.join(' · '), ch: CH.muted }], pa: PA.normal })
        for (const r of b.rows) {
          const rest = r.slice(1).filter((c) => c.trim())
          push({ runs: [{ text: r[0] ?? '', ch: CH.bold }, ...(rest.length ? [{ text: ` · ${rest.join(' · ')}`, ch: CH.normal }] : [])], pa: PA.list0 })
        }
        break
      case 'break':
        brk = true
        break
    }
  }
  if (out.length === 0) out.push({ runs: [{ text: '', ch: CH.normal }], pa: PA.normal })
  return out
}

export function sectionXml(blocks: Block[]): string {
  const paras = toParas(blocks)
  const body = paras
    .map((p, i) => {
      const lead = i === 0 ? `<hp:run charPrIDRef="${CH.normal}">${SEC_PR}${COL_PR}</hp:run>` : ''
      const runs = p.runs.map((r) => `<hp:run charPrIDRef="${r.ch}">${tXml(r.text)}</hp:run>`).join('')
      return `<hp:p id="${i}" paraPrIDRef="${p.pa}" styleIDRef="0" pageBreak="${p.pageBreak ? 1 : 0}" columnBreak="0" merged="0">${lead}${runs}</hp:p>`
    })
    .join('')
  return `${XML_HEAD}<hs:sec ${XMLNS}>${body}</hs:sec>`
}

function contentHpf(title: string): string {
  return (
    `${XML_HEAD}<opf:package ${XMLNS} version="" unique-identifier="" id="">` +
    `<opf:metadata><opf:title>${esc(title)}</opf:title><opf:language>ko</opf:language>` +
    '<opf:meta name="creator" content="text">다모아</opf:meta></opf:metadata>' +
    '<opf:manifest>' +
    '<opf:item id="header" href="Contents/header.xml" media-type="application/xml"/>' +
    '<opf:item id="section0" href="Contents/section0.xml" media-type="application/xml"/>' +
    '<opf:item id="settings" href="settings.xml" media-type="application/xml"/>' +
    '</opf:manifest>' +
    '<opf:spine><opf:itemref idref="header" linear="yes"/><opf:itemref idref="section0" linear="yes"/></opf:spine>' +
    '</opf:package>'
  )
}

// 미리 보기 글: 문단 글을 줄로 이어 앞부분만(한글이 만드는 PrvText도 앞부분만 담는다)
function previewText(blocks: Block[]): string {
  const text = toParas(blocks)
    .map((p) => p.runs.map((r) => r.text).join(''))
    .join('\r\n')
  return cleanText(text).slice(0, 1000)
}

export function blocksToHwpx(blocks: Block[], title: string, now = new Date()): Uint8Array {
  const files: Zippable = {
    // 첫 항목, 압축하지 않음(한글이 형식을 알아보는 자리)
    mimetype: [strToU8('application/hwp+zip'), { level: 0 }],
    'version.xml': strToU8(
      `${XML_HEAD}<hv:HCFVersion xmlns:hv="http://www.hancom.co.kr/hwpml/2011/version" tagetApplication="WORDPROCESSOR" major="5" minor="1" micro="0" buildNumber="1" os="1" xmlVersion="1.4" application="damoa" appVersion="1"/>`,
    ),
    'META-INF/container.xml': strToU8(
      `${XML_HEAD}<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container" xmlns:hpf="${NS.hpf}"><ocf:rootfiles>` +
        '<ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/>' +
        '<ocf:rootfile full-path="Preview/PrvText.txt" media-type="text/plain"/>' +
        '</ocf:rootfiles></ocf:container>',
    ),
    'META-INF/manifest.xml': strToU8(`${XML_HEAD}<odf:manifest xmlns:odf="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"/>`),
    'Contents/content.hpf': strToU8(contentHpf(title)),
    'Contents/header.xml': strToU8(headerXml()),
    'Contents/section0.xml': strToU8(sectionXml(blocks)),
    'settings.xml': strToU8(
      `${XML_HEAD}<ha:HWPApplicationSetting xmlns:ha="${NS.ha}" xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0"><ha:CaretPosition listIDRef="0" paraIDRef="0" pos="0"/></ha:HWPApplicationSetting>`,
    ),
    'Preview/PrvText.txt': strToU8(previewText(blocks)),
  }
  return zipSync(files, { level: 6, mtime: now })
}

export const artifactHwpx = (a: ExportArtifact, part: QuizPart = 'all', now = new Date()): Uint8Array =>
  blocksToHwpx(artifactBlocks(a, part), a.title, now)
