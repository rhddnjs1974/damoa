// 내려받을 파일 이름(11/19, 결정 8 내보내기). 산출물 제목은 사용자가 고칠 수 있어 아무 글이나 들어올 수 있다.
// Windows·macOS·압축 프로그램에서 문제가 되는 글자를 빼고, 길이를 줄이고, 예약된 이름(CON 등)을 피한다.
// 브라우저 없이 Node에서도 돌릴 수 있는 순수 함수.

const RESERVED = /^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$/i
// 경로 구분자·Windows 금지 글자·제어 문자. 제어 문자를 일부러 찾으므로 검사기 경고(no-control-regex)를 이 줄만 끈다
// oxlint-disable-next-line no-control-regex
const BAD = new RegExp('[\\\\/:*?"<>|\\u0000-\\u001f\\u007f]', 'g')
const MAX_CHARS = 80 // 확장자를 뺀 글자 수(코드 포인트). 압축 파일 안 경로와 Windows 경로 길이를 생각한 값

export function safeFileName(title: string, ext: string, fallback = '산출물'): string {
  let base = (title ?? '')
    .normalize('NFC')
    .replace(BAD, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    // 끝의 점·공백은 Windows가 지워 버리고, 앞의 점은 숨김 파일이 된다
    .replace(/^[.\s]+|[.\s]+$/g, '')
  const chars = Array.from(base)
  if (chars.length > MAX_CHARS) base = chars.slice(0, MAX_CHARS).join('').trim().replace(/[.\s]+$/g, '')
  if (!base) base = fallback
  if (RESERVED.test(base)) base = `_${base}`
  return ext ? `${base}.${ext.replace(/^\./, '')}` : base
}

// 같은 이름이 또 나오면 '이름 (2).md'처럼 번호를 붙인다(과목 ZIP 안에서 제목이 같은 산출물). 대소문자는 같은 이름으로 본다
export function uniqueName(name: string, used: Set<string>): string {
  const dot = name.lastIndexOf('.')
  const stem = dot > 0 ? name.slice(0, dot) : name
  const ext = dot > 0 ? name.slice(dot) : ''
  let out = name
  for (let n = 2; used.has(out.toLowerCase()); n++) out = `${stem} (${n})${ext}`
  used.add(out.toLowerCase())
  return out
}
