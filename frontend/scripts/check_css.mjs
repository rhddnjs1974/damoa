// 스타일 파일의 닫히지 않은 블록 찾기(11/28). `npm run lint`가 함께 돌린다.
// 11/26에 '}' 두 개가 빠져, 뒤의 규칙이 .en-cards 안(중첩 CSS)과 @media (max-width: 720px) 안으로 들어갔다.
// 해석기는 둘 다 올바른 CSS로 받아들여 빌드·린트가 잡지 못했다. 그래서 이 저장소의 쓰는 방식으로 본다:
// 블록 안의 줄은 늘 들여 쓰므로, 블록 안인데 맨 앞 칸에서 시작하는 줄이 있으면 앞 블록이 닫히지 않은 것이다.
import { readFileSync } from 'node:fs'

const files = [
  'src/index.css',
  'src/timeline/HorizontalTimeline.css',
  'src/enrich/marks.css',
  'src/textexport/TextExport.css',
  'src/course/Zones.css',
  'src/components/SidebarCollapse.css',
  'src/home/StickyWeeks.css',
  'src/notes/notes.css',
  'src/notes/examprep.css',
  'src/notes/slides.css',
]
let failed = false
for (const file of files) {
  const lines = readFileSync(new URL(`../${file}`, import.meta.url), 'utf8').split(/\r?\n/)
  let depth = 0
  let inComment = false
  lines.forEach((raw, i) => {
    // 주석과 문자열을 지운 줄로 센다(content: '{' 같은 것)
    let line = ''
    for (let j = 0; j < raw.length; j++) {
      if (inComment) {
        if (raw.startsWith('*/', j)) {
          inComment = false
          j++
        }
        continue
      }
      if (raw.startsWith('/*', j)) {
        inComment = true
        j++
        continue
      }
      const q = raw[j]
      if (q === '"' || q === "'") {
        const end = raw.indexOf(q, j + 1)
        j = end === -1 ? raw.length : end
        continue
      }
      line += q
    }
    if (depth > 0 && /^[^\s}]/.test(line)) {
      console.error(`${file}:${i + 1}: 블록 안인데 맨 앞 칸에서 시작합니다(앞 블록의 '}'가 빠졌는지 보세요): ${raw.trim()}`)
      failed = true
    }
    for (const ch of line) {
      if (ch === '{') depth++
      else if (ch === '}') depth--
    }
    if (depth < 0) {
      console.error(`${file}:${i + 1}: 여는 괄호 없이 닫습니다`)
      failed = true
      depth = 0
    }
  })
  if (depth !== 0) {
    console.error(`${file}: 끝에서 닫히지 않은 블록이 ${depth}개 있습니다`)
    failed = true
  }
}
if (failed) process.exit(1)
console.log(`스타일 블록 검사 통과: ${files.join(', ')}`)
