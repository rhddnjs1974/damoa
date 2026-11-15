import { SOON } from './soon.ts'

function ComingSoonPage({ which }: { which: string }) {
  const item = SOON[which]
  return (
    <div className="page">
      <section className="card soon">
        <span className="soon-badge">준비 중</span>
        <h1>{item?.title ?? '준비 중'}</h1>
        <p className="muted">{item?.body}</p>
      </section>
    </div>
  )
}

export default ComingSoonPage
