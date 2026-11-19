// 문서 조각을 Word(.docx)로(11/19, 결정 8 내보내기). 새 의존성 없이 fflate(이미 있음, MIT)로 OOXML 꾸러미를 직접 묶는다.
//
// 최소 구조(ECMA-376 / ISO/IEC 29500 WordprocessingML에서 Word가 여는 데 꼭 필요한 부분과 제목 표시용 부분만):
//   [Content_Types].xml           부분마다 형식(document, styles, core)
//   _rels/.rels                   꾸러미 → word/document.xml(officeDocument), docProps/core.xml(core-properties)
//   docProps/core.xml             문서 제목(dc:title)
//   word/document.xml             본문: w:p(문단), w:tbl(표), 쪽 나눔(w:br w:type="page"), A4 쪽(w:sectPr)
//   word/styles.xml               기본 글꼴(맑은 고딕)과 Title, Heading1~3 문단 스타일(Word 탐색 창에 제목으로 보임)
//   word/_rels/document.xml.rels  본문 → styles.xml
// 목록은 Word 번호 매기기(numbering.xml)를 쓰지 않고 '1.', '•', '①' 표시를 글로 넣고 내어쓰기로 맞춘다
// (한글 등 다른 프로그램에서도 번호가 똑같이 보이게. 대신 Word에서 번호를 고쳐도 자동으로 다시 매겨지지 않는다).
// 그림·각주·머리글은 넣지 않는다. 순수 함수(브라우저 없이 Node에서도 돌아감).
import { strToU8, zipSync, type Zippable } from 'fflate'
import { artifactBlocks, colWidths, itemMarks, type Block, type ExportArtifact, type QuizPart } from './blocks.ts'
import { cleanText, esc } from './xml.ts'

const W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
const TEXT_WIDTH = 11906 - 1304 * 2 // A4 너비 - 좌우 여백(twip)
const XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

// 글 하나를 w:r들로. 줄바꿈은 w:br
function runs(text: string, rPr = ''): string {
  return cleanText(text)
    .split('\n')
    .map((line, i) => `<w:r>${rPr ? `<w:rPr>${rPr}</w:rPr>` : ''}${i > 0 ? '<w:br/>' : ''}<w:t xml:space="preserve">${esc(line)}</w:t></w:r>`)
    .join('')
}

const para = (text: string, pPr = '', rPr = '') => `<w:p>${pPr ? `<w:pPr>${pPr}</w:pPr>` : ''}${runs(text, rPr)}</w:p>`

function table(b: Extract<Block, { t: 'table' }>): string {
  const widths = colWidths(b, TEXT_WIDTH)
  const border = (side: string) => `<w:${side} w:val="single" w:sz="4" w:space="0" w:color="999999"/>`
  const tc = (text: string, i: number, headRow: boolean) =>
    `<w:tc><w:tcPr><w:tcW w:w="${widths[i]}" w:type="dxa"/>${headRow ? '<w:shd w:val="clear" w:color="auto" w:fill="EEEEEE"/>' : ''}</w:tcPr>` +
    `${para(text, '<w:spacing w:after="0"/>', headRow ? '<w:b/>' : '')}</w:tc>`
  const row = (cells: string[], headRow: boolean) =>
    `<w:tr>${headRow ? '<w:trPr><w:tblHeader/></w:trPr>' : '<w:trPr><w:cantSplit/></w:trPr>'}${b.head.map((_, i) => tc(cells[i] ?? '', i, headRow)).join('')}</w:tr>`
  return (
    `<w:tbl><w:tblPr><w:tblW w:w="${TEXT_WIDTH}" w:type="dxa"/>` +
    `<w:tblBorders>${['top', 'left', 'bottom', 'right', 'insideH', 'insideV'].map(border).join('')}</w:tblBorders>` +
    `<w:tblLayout w:type="fixed"/><w:tblCellMar><w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr>` +
    `<w:tblGrid>${widths.map((w) => `<w:gridCol w:w="${w}"/>`).join('')}</w:tblGrid>` +
    row(b.head, true) +
    b.rows.map((r) => row(r, false)).join('') +
    '</w:tbl>'
  )
}

export function blocksToDocumentXml(blocks: Block[]): string {
  const body: string[] = []
  for (const b of blocks) {
    switch (b.t) {
      case 'title':
        body.push(para(b.text, '<w:pStyle w:val="Title"/>'))
        break
      case 'h2':
        body.push(para(b.text, '<w:pStyle w:val="Heading1"/>'))
        break
      case 'h3':
        body.push(para(b.text, '<w:pStyle w:val="Heading2"/>'))
        break
      case 'p':
        body.push(para(b.text, '', b.muted ? '<w:color w:val="666666"/><w:sz w:val="18"/>' : b.bold ? '<w:b/>' : ''))
        break
      case 'list': {
        const marks = itemMarks(b)
        b.items.forEach((it, i) => {
          const left = 440 + (it.level ?? 0) * 440
          // 표시, 탭, 글. 내어쓰기(hanging)만큼 표시가 왼쪽으로 나가고 글은 탭 자리에서 줄을 맞춘다
          body.push(
            `<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="${left}"/></w:tabs><w:spacing w:after="60"/><w:ind w:left="${left}" w:hanging="440"/></w:pPr>` +
              `${runs(marks[i] ?? ((it.level ?? 0) > 0 ? '◦' : '•'))}<w:r><w:tab/></w:r>${runs(it.text)}</w:p>`,
          )
        })
        break
      }
      case 'table':
        body.push(table(b), '<w:p/>') // 표 바로 뒤 빈 문단(표가 이어 붙지 않게)
        break
      case 'break':
        body.push('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        break
    }
  }
  return (
    `${XML_HEAD}<w:document xmlns:w="${W}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body>` +
    body.join('') +
    '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1304" w:bottom="1440" w:left="1304" w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>' +
    '</w:body></w:document>'
  )
}

const STYLES =
  `${XML_HEAD}<w:styles xmlns:w="${W}">` +
  '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Malgun Gothic" w:eastAsia="맑은 고딕" w:hAnsi="Malgun Gothic" w:cs="Malgun Gothic"/>' +
  '<w:sz w:val="21"/><w:szCs w:val="21"/><w:lang w:val="ko-KR" w:eastAsia="ko-KR"/></w:rPr></w:rPrDefault>' +
  '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="300" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>' +
  '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>' +
  '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>' +
  '<w:pPr><w:keepNext/><w:spacing w:after="160"/></w:pPr><w:rPr><w:b/><w:sz w:val="36"/><w:szCs w:val="36"/></w:rPr></w:style>' +
  [1, 2, 3]
    .map(
      (n) =>
        `<w:style w:type="paragraph" w:styleId="Heading${n}"><w:name w:val="heading ${n}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>` +
        `<w:pPr><w:keepNext/><w:spacing w:before="${n === 1 ? 280 : 200}" w:after="100"/><w:outlineLvl w:val="${n - 1}"/></w:pPr>` +
        `<w:rPr><w:b/><w:sz w:val="${[28, 24, 22][n - 1]}"/><w:szCs w:val="${[28, 24, 22][n - 1]}"/></w:rPr></w:style>`,
    )
    .join('') +
  '</w:styles>'

function coreXml(title: string, now: Date): string {
  const t = now.toISOString().replace(/\.\d{3}Z$/, 'Z')
  return (
    `${XML_HEAD}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" ` +
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">' +
    `<dc:title>${esc(title)}</dc:title><dc:creator>다모아</dc:creator>` +
    `<dcterms:created xsi:type="dcterms:W3CDTF">${t}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">${t}</dcterms:modified>` +
    '</cp:coreProperties>'
  )
}

export function blocksToDocx(blocks: Block[], title: string, now = new Date()): Uint8Array {
  const files: Zippable = {
    '[Content_Types].xml': strToU8(
      `${XML_HEAD}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">` +
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
        '<Default Extension="xml" ContentType="application/xml"/>' +
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>' +
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>' +
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>' +
        '</Types>',
    ),
    '_rels/.rels': strToU8(
      `${XML_HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>' +
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>' +
        '</Relationships>',
    ),
    'docProps/core.xml': strToU8(coreXml(title, now)),
    'word/document.xml': strToU8(blocksToDocumentXml(blocks)),
    'word/styles.xml': strToU8(STYLES),
    'word/_rels/document.xml.rels': strToU8(
      `${XML_HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>' +
        '</Relationships>',
    ),
  }
  return zipSync(files, { level: 6, mtime: now })
}

export const artifactDocx = (a: ExportArtifact, part: QuizPart = 'all', now = new Date()): Uint8Array =>
  blocksToDocx(artifactBlocks(a, part), a.title, now)
