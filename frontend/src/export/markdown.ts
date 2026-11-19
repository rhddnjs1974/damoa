// 문서 조각을 Markdown(CommonMark + 표는 GFM 꼴)으로(11/19, 결정 8 내보내기). 순수 함수.
import { artifactBlocks, itemMarks, type Block, type ExportArtifact, type QuizPart } from './blocks.ts'

// 글 안의 Markdown 기호가 서식으로 읽히지 않게 앞에 \를 붙인다. 메모장에서 열어도 읽기 쉽게 꼭 필요한 곳만:
// '_'는 낱말 가운데(행렬곱_보고서)에서는 강조가 되지 않아 그대로 두고, '['는 링크가 될 수 있는 '](' 꼴의 ']'만 막는다
export function mdText(s: string): string {
  return s
    .replace(/\r\n?/g, '\n')
    .replace(/([\\`*<>|~])/g, '\\$1')
    .replace(/(?<![\p{L}\p{N}])_|_(?![\p{L}\p{N}])/gu, '\\_')
    .replace(/\](?=[([])/g, '\\]')
    // 줄 머리. '>'·'*'·'`'·'~'는 위에서 어디서나 막았다
    .replace(/^([ \t]*)#{1,6}(?=[ \t]|$)/gm, (m, sp: string) => `${sp}\\${m.slice(sp.length)}`) // '#'~'######' 제목
    .replace(/^([ \t]*)([+-])(?=[ \t]|$)/gm, '$1\\$2') // 목록 기호
    // '-'·'='만(사이 공백 허용)으로 된 줄: 앞줄을 Setext 제목으로 만들거나 가로줄이 된다('---', '===', '- - -', '--')
    .replace(/^([ \t]*)([-=])(?=[-= \t]*$)/gm, '$1\\$2')
    .replace(/^([ \t]*\d{1,9})([.)])(?=[ \t]|$)/gm, '$1\\$2') // 줄 앞의 번호 목록(숫자는 \로 막을 수 없어 뒤의 점을 막는다)
    .replace(/\n/g, '  \n') // 줄바꿈은 그 자리에서 바꾼다(줄 끝 공백 두 칸)
}

const cell = (s: string) => mdText(s).replace(/ {2}\n/g, '<br>')

export function blocksToMarkdown(blocks: Block[]): string {
  const out: string[] = []
  for (const b of blocks) {
    switch (b.t) {
      case 'title':
        out.push(`# ${mdText(b.text)}`)
        break
      case 'h2':
        out.push(`## ${mdText(b.text)}`)
        break
      case 'h3':
        out.push(`### ${mdText(b.text)}`)
        break
      case 'p':
        out.push(b.muted ? `*${mdText(b.text)}*` : b.bold ? `**${mdText(b.text)}**` : mdText(b.text))
        break
      case 'list': {
        const marks = itemMarks(b)
        out.push(
          b.items
            .map((it, i) => {
              const pad = '    '.repeat(it.level ?? 0) // 4칸이면 '- '와 '10. ' 어느 쪽 아래에서도 한 단계 들어간다
              const m = marks[i]
              if (m && /^\d+\.$/.test(m)) return `${pad}${m} ${mdText(it.text)}`
              return `${pad}- ${m ? `${m} ` : ''}${mdText(it.text)}`
            })
            .join('\n'),
        )
        break
      }
      case 'table':
        out.push(
          [
            `| ${b.head.map(cell).join(' | ')} |`,
            `| ${b.head.map(() => '---').join(' | ')} |`,
            ...b.rows.map((r) => `| ${b.head.map((_, i) => cell(r[i] ?? '')).join(' | ')} |`),
          ].join('\n'),
        )
        break
      case 'break':
        out.push('---')
        break
    }
  }
  return `${out.join('\n\n')}\n`
}

export const artifactMarkdown = (a: ExportArtifact, part: QuizPart = 'all'): string => blocksToMarkdown(artifactBlocks(a, part))
