// 목업에 있지만 아직 만들지 않은 메뉴(11/15 결정: '준비 중'으로 보이기, 가짜 숫자는 넣지 않음)
export const SOON: Record<string, { title: string; body: string }> = {
  portfolio: {
    title: '포트폴리오',
    body: '과목에서 만든 산출물(보고서·발표·코드)이 쌓여 프로필이 되는 화면입니다(C안 흐름).',
  },
  flashcards: { title: '플래시 단어장', body: '과목 자료에서 용어를 뽑아 단어장으로 만듭니다.' },
  mindmap: { title: '순서도·마인드맵', body: '강의 자료의 흐름을 순서도나 마인드맵으로 정리합니다.' },
  summary: { title: '단권화 요약본', body: '한 과목의 자료를 시험 대비 요약본 하나로 묶습니다.' },
  quiz: { title: '빈칸·예상문제', body: '자료에서 빈칸 문제와 예상 문제를 만듭니다.' },
  compare: { title: '강의안-필기 교차분석', body: '강의 자료와 내 필기를 맞대어 빠진 부분을 찾습니다.' },
}
