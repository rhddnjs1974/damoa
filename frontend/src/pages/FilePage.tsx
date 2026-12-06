// 파일 화면(11/26, docs/enrich.md): 손글씨까지 읽은 본문, 녹음 전사본의 출제 암시 카드, 사전 교정, 연관 자료.
import { useQuery } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { fileContentUrl } from '../api/client.ts'
import { getProcessing } from '../api/enrich.ts'
import { HandwritingText, ProcessedText } from '../enrich/HandwritingText.tsx'
import { BlankGuesses, HighlightCards, ProcessingBar, RelatedFiles } from '../enrich/parts.tsx'

// 12/6 박해용 '출처를 누르면 PDF를 글로 펼친 것 말고 원래 모습으로': PDF·그림은 원본을 화면 안에 그대로 띄운다.
// 브라우저가 PDF를 보여 준다(휴대폰 브라우저는 첫 쪽만 보이기도 해 '원본 열기'를 함께 둔다)
function embedKind(filename: string): 'pdf' | 'image' | null {
  const ext = filename.toLowerCase().split('.').pop() ?? ''
  if (ext === 'pdf') return 'pdf'
  if (['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(ext)) return 'image'
  return null
}

export default function FilePage() {
  const { fileId = '' } = useParams()
  // 처음 한 번만 '연 것'으로 센다(처리한 다음 날 이후면 재사용). 버튼으로 다시 불러올 때는 세지 않는다
  const q = useQuery({ queryKey: ['processing', fileId, 'opened'], queryFn: () => getProcessing(fileId, true), staleTime: Infinity })
  const live = useQuery({ queryKey: ['processing', fileId], queryFn: () => getProcessing(fileId), retry: false })
  const p = live.data ?? q.data
  if (!p) {
    return (
      <div className="page">
        {q.error ? <p className="status status-error">{q.error.message}</p> : <p className="placeholder">불러오는 중…</p>}
      </div>
    )
  }
  const showOriginal = p.original_text !== null && p.original_text !== p.text
  const embed = p.has_content === false ? null : embedKind(p.filename)
  return (
    <div className="page en-page-wrap">
      <header className="page-head">
        <h1 title={p.filename}>{p.filename}</h1>
        <a className="button" href={fileContentUrl(p.file_id)} target="_blank" rel="noreferrer">
          원본 열기
        </a>
      </header>
      {embed && (
        <section className="card en-embed">
          {embed === 'pdf' ? (
            <iframe src={fileContentUrl(p.file_id)} title={`${p.filename} 원본`} className="en-embed-pdf" />
          ) : (
            <img src={fileContentUrl(p.file_id)} alt={`${p.filename} 원본`} className="en-embed-img" />
          )}
        </section>
      )}
      <section className="card">
        <ProcessingBar fileId={p.file_id} filename={p.filename} />
      </section>
      {p.kind === 'transcript' && (
        <section className="card">
          <h2>출제 암시</h2>
          <p className="muted">교수님이 강조한 곳입니다. 근거는 전사본에 적힌 원래 문장이고, 맞는지 눌러 주시면 정확도를 재는 데 씁니다.</p>
          <HighlightCards fileId={p.file_id} />
        </section>
      )}
      <BlankGuesses p={p} />
      <section className="card">
        <h2>연관 자료</h2>
        <p className="muted">이 자료와 개념이 겹치는 다른 과목·지난 학기 자료입니다.</p>
        <RelatedFiles fileId={p.file_id} />
      </section>
      <section className="card">
        <h2>{p.kind === 'transcript' ? '전사본' : '본문'}</h2>
        {p.corrections.length > 0 && (
          <p className="muted">
            과목 자료의 낱말로 고친 곳: {p.corrections.slice(0, 12).map((c) => `${c.from} → ${c.to}`).join(', ')}
            {p.corrections.length > 12 ? ' 등' : ''}
          </p>
        )}
        {p.kind === 'handwriting' && p.status === 'done' ? <HandwritingText p={p} /> : <ProcessedText text={p.text} />}
        {showOriginal && (
          <details className="en-original">
            <summary>처리 전 본문 보기</summary>
            <pre className="pv-text">{p.original_text || '(처리 전에는 뽑힌 글자가 없었습니다)'}</pre>
          </details>
        )}
      </section>
    </div>
  )
}
