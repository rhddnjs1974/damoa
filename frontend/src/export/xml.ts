// XML 글 안전하게 넣기(Word·한글 문서와 SVG 공용). XML 1.0에 넣을 수 없는 제어 문자는 빼고 줄바꿈은 \n 하나로 맞춘다.
// 한 글자라도 잘못 들어가면 Word·한글이 파일 전체를 열지 못하므로, 사용자 글은 모두 이 함수를 거친다.

// 제어 문자를 일부러 찾는 정규식이라 검사기 경고(no-control-regex)를 이 줄만 끈다
// oxlint-disable-next-line no-control-regex
const BAD = new RegExp('[\\u0000-\\u0008\\u000B\\u000C\\u000E-\\u001F\\uFFFE\\uFFFF]', 'g')

export function cleanText(s: string): string {
  return (s ?? '').replace(/\r\n?/g, '\n').replace(BAD, '')
}

export function esc(s: string): string {
  return cleanText(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&apos;')
}
