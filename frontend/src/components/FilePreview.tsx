// 제출 파일·내 자료 미리보기(A안 ④, 11/16 결정 "섞어 쓰기").
// 저장된 본문 글자가 있으면 그것, 작은 코드·글 파일과 압축 목록은 그때 eClass에서 받아 보여 주고 버린다.
// 내려받기·사진은 다모아 주소(/api/files/{id}/eclass)로 열면 서버가 eClass 새 주소로 보낸다.
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { getPreview, type FileItem, type Preview } from '../api/client.ts'
import SourceBadge from './SourceBadge.tsx'
import { ProcessingBar } from '../enrich/parts.tsx'
import Icon from './Icon.tsx'

function size(bytes: number | null): string {
  if (bytes === null) return '-'
  if (bytes < 1024) return `${bytes}B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)}KB`
  return `${(bytes / 1024 / 1024).toFixed(1)}MB`
}

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short' }) : '-'
}

function sourceNote(p: Preview): string {
  if (p.source === 'stored') return '동기화 때 뽑아 둔 본문 글자입니다(원본 서식은 내려받아 보세요).'
  if (p.source === 'eclass' && p.kind !== 'none' && p.kind !== 'image') return '지금 eClass에서 받아 보여 줍니다. 다모아에 저장하지 않습니다.'
  return ''
}

function Body({ p }: { p: Preview }) {
  if (p.kind === 'code' && p.text !== null) {
    const lines = p.text.split('\n')
    return (
      <pre className="pv-code" tabIndex={0} aria-label="코드 미리보기">
        {lines.map((line, i) => (
          <span key={i} className="pv-line">
            <span className="pv-no" aria-hidden="true">
              {i + 1}
            </span>
            {line || ' '}
            {'\n'}
          </span>
        ))}
      </pre>
    )
  }
  if (p.kind === 'text' && p.text !== null) {
    return (
      <pre className="pv-text" tabIndex={0} aria-label="본문 미리보기">
        {p.text}
      </pre>
    )
  }
  if (p.kind === 'zip') {
    return (
      <div className="pv-zip">
        <p className="muted">압축 안 파일 {p.zip_total}개{p.zip_total > p.zip_entries.length && ` 중 ${p.zip_entries.length}개`}</p>
        <table>
          <tbody>
            {p.zip_entries.map((e, i) => (
              <tr key={i}>
                <td>{e.is_dir ? `${e.name}` : e.name}</td>
                <td className="muted">{e.is_dir ? '폴더' : size(e.size)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }
  if (p.kind === 'image' && p.image_url) {
    return <ImagePreview url={p.image_url} fromEclass={p.source !== 'upload'} />
  }
  return <p className="placeholder">{p.message ?? '미리 볼 내용이 없습니다.'}</p>
}

function ImagePreview({ url, fromEclass }: { url: string; fromEclass: boolean }) {
  const [failed, setFailed] = useState(false)
  if (failed) {
    return (
      <p className="status status-error">
        {fromEclass
          ? '사진을 eClass에서 불러오지 못했습니다. 토큰이 만료됐다면 설정에서 다시 넣고, 기간이 지난 과목이면 eClass가 막았을 수 있습니다.'
          : '사진을 불러오지 못했습니다.'}
      </p>
    )
  }
  return <img className="pv-image" src={url} alt="제출한 사진" onError={() => setFailed(true)} />
}

function FilePreview({ file, onClose }: { file: FileItem; onClose: () => void }) {
  const preview = useQuery({
    queryKey: ['preview', file.id],
    queryFn: () => getPreview(file.id),
    staleTime: 5 * 60 * 1000,
    retry: false,
  })
  const closeRef = useRef<HTMLButtonElement>(null)
  const asideRef = useRef<HTMLElement>(null)
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeRef.current?.focus()
    // Esc는 패널 안, 패널을 연 버튼, 빈 곳에서만(위쪽 검색창에 쓰다가 누른 Esc로 닫히지 않게)
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      const target = e.target instanceof Node ? e.target : null
      if (!target || target === document.body || target === opener || asideRef.current?.contains(target)) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      // 닫으면 초점을 연 버튼으로 돌려준다(키보드 사용자가 자리를 잃지 않게)
      if (opener?.isConnected) opener.focus()
    }
  }, [onClose])

  const p = preview.data
  const fromEclass = file.origin === 'LMS_SUBMISSION'
  return (
    <aside ref={asideRef} className="pv" role="dialog" aria-modal="false" aria-label={`${file.filename} 미리보기`}>
      <div className="pv-head">
        <h2 title={file.filename}>{file.filename}</h2>
        <button ref={closeRef} type="button" className="pv-close" aria-label="미리보기 닫기" onClick={onClose}>
          <Icon name="close" size={16} />
        </button>
      </div>
      <dl className="pv-meta">
        <dt>크기</dt>
        <dd>{size(file.size_bytes)}</dd>
        {p?.assignment_title && (
          <>
            <dt>과제</dt>
            <dd>{p.assignment_title}</dd>
          </>
        )}
        {fromEclass && (
          <>
            <dt>제출일</dt>
            <dd>{when(p?.submitted_at ?? null)}</dd>
          </>
        )}
        <dt>가져온 곳</dt>
        <dd>
          {fromEclass ? (
            <>
              eClass 제출물 <SourceBadge kind="eclass" />
            </>
          ) : file.origin === 'LMS_MATERIAL' ? (
            <>
              eClass 강의 자료 <SourceBadge kind="eclass" />
            </>
          ) : (
            <>
              내가 올린 파일 <SourceBadge kind="user" />
            </>
          )}
        </dd>
      </dl>
      <div className="pv-actions">
        {(p?.open_url ?? null) !== null && (
          <a className="button" href={p?.open_url ?? '#'} target="_blank" rel="noreferrer">
            {fromEclass ? '내려받기' : '원본 열기'}
          </a>
        )}
      </div>
      {/* 11/26 파일 처리 단계: 내가 올린 파일은 손글씨까지 읽기·녹음 전사본·연관 자료로 이어진다 */}
      {!fromEclass && <ProcessingBar fileId={file.id} filename={file.filename} compact />}
      <div className="pv-body">
        {preview.isPending && <p className="placeholder">불러오는 중…</p>}
        {preview.error && (
          <p className="status status-error">
            {preview.error.message}{' '}
            <button type="button" onClick={() => void preview.refetch()}>
              다시 시도
            </button>
          </p>
        )}
        {p && (
          <>
            {sourceNote(p) && <p className="muted pv-note">{sourceNote(p)}</p>}
            <Body p={p} />
            {p.truncated && <p className="muted">길어서 앞부분만 보입니다.</p>}
          </>
        )}
      </div>
    </aside>
  )
}

export default FilePreview
