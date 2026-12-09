// 출처 배지(A안 목업): 화면의 각 부분이 eClass가 준 것인지, 다모아가 만든 것인지, 사용자가 올린 것인지 보인다.
// 교수님 기준 "외부 제공과 자체 구현의 경계가 보여야 함"(인수인계)에 맞춰 시연용이 아니라 제품에 둔다.
export type SourceKind = 'eclass' | 'damoa' | 'user' | 'made' | 'catalog'

const LABEL: Record<SourceKind, { text: string; title: string }> = {
  eclass: { text: 'eClass', title: 'eClass에서 가져옴' },
  damoa: { text: '다모아', title: '다모아가 정리함' },
  user: { text: '직접 올림', title: '내가 올린 자료' },
  made: { text: '직접 만듦', title: '내가 만든 프로젝트' }, // 11/29
  catalog: { text: '교육과정', title: '학과 교육과정 기준' },
}

function SourceBadge({ kind }: { kind: SourceKind }) {
  const { text, title } = LABEL[kind]
  return (
    <span className={`src src-${kind === 'made' ? 'user' : kind}`} title={title}>
      {text}
    </span>
  )
}

export default SourceBadge
