import { useQuery } from '@tanstack/react-query'
import { getStorage, mbText, storageUseLabel } from '../api/client.ts'
import DeleteFileButton from './DeleteFileButton.tsx'

// 설정 화면 '내가 쓴 용량'(11/19 결정 11, 파일럿 운영): 막대, 큰 파일 20개(크기순), 지우기.
// 수상 사진·증빙은 과목 대신 쓰임(어느 수상의 사진인지, 쓰지 않는 사진인지)을 보인다(11/19 검토 1번)
function StorageCard() {
  const storage = useQuery({ queryKey: ['storage'], queryFn: getStorage })
  const data = storage.data
  const ratio = data && data.limit_bytes > 0 ? Math.min(1, data.used_bytes / data.limit_bytes) : 0
  const level = ratio >= 1 ? ' full' : ratio >= 0.8 ? ' near' : ''
  return (
    <section className="card storage-card" aria-labelledby="storage-title">
      <h2 id="storage-title">내가 쓴 용량</h2>
      {storage.isPending && <p className="placeholder">불러오는 중…</p>}
      {storage.error && <p className="status status-error">{storage.error.message}</p>}
      {data && (
        <>
          <p className="storage-figure">
            <strong>
              {mbText(data.used_bytes)} MB / {mbText(data.limit_bytes)} MB
            </strong>
            {ratio >= 1 && <span className="status-error"> 다 찼습니다. 안 쓰는 파일을 지워야 새로 올릴 수 있습니다</span>}
          </p>
          <div
            className={`storage-bar${level}`}
            role="meter"
            aria-label="내가 쓴 용량"
            aria-valuemin={0}
            aria-valuemax={data.limit_bytes}
            aria-valuenow={Math.min(data.used_bytes, data.limit_bytes)}
            aria-valuetext={`${mbText(data.used_bytes)} MB / ${mbText(data.limit_bytes)} MB`}
          >
            <span style={{ width: `${(ratio * 100).toFixed(1)}%` }} />
          </div>
          <p className="muted">
            내가 올린 자료, 옛 판·백업본, 증빙 파일의 크기를 합친 값입니다. eClass 제출물은 본문만 가져오므로 세지 않습니다.
            지운 파일은 되살릴 수 없습니다.
          </p>
          <h3>큰 파일</h3>
          {data.files.length === 0 ? (
            <p className="muted">저장된 파일이 없습니다.</p>
          ) : (
            <ul className="storage-files">
              {data.files.map((f) => (
                <li key={f.id}>
                  <span className="storage-name">
                    {f.filename}
                    {f.old_version && <span className="hint"> (옛 판)</span>}
                  </span>
                  <span className="storage-meta muted">
                    {mbText(f.size_bytes)} MB ·{' '}
                    {f.uses.length > 0 ? f.uses.map(storageUseLabel).join(', ') : (f.course_name ?? '과목 없음')} ·{' '}
                    {new Date(f.created_at).toLocaleDateString('ko-KR')}
                    {f.version_count > 0 && ` · 이전 판 ${f.version_count}개`}
                  </span>
                  <DeleteFileButton file={f} className="danger" />
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  )
}

export default StorageCard
