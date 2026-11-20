// 수상 사진 갤러리(11/19 5번 묶음, 팀원 피드백 3-1a, 결정 7). 포트폴리오 '수상·자격' 탭의 '수상' 칸.
// 3:4 사진 카드로 보이고, 누르면 크게 본다(Esc·바깥 누르기로 닫기, ←·→로 넘기기). 사진은 내 화면에서만 보인다(공개 프로필에 없음).
// 사진이 없는 예전 수상은 '사진 올리기' 카드로 눈에 띄게 둔다(새로 등록하는 수상은 사진이 있어야 저장됨).
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  deleteProfileItem,
  fileContentUrl,
  getConfig,
  patchProfileItem,
  setProfilePhoto,
  uploadEvidence,
  type Me,
  type ProfileItem,
} from '../api/client.ts'
import { PHOTO_ACCEPT, photoProblem, sendPhoto } from '../portfolio/photo.ts'
import Icon from './Icon.tsx'
import { usePending } from '../ui/pending.ts'

const EVIDENCE_MAX = 20 * 1024 * 1024

function caption(item: ProfileItem): string {
  return [item.issuer, item.acquired_on?.replaceAll('-', '.')].filter(Boolean).join(' · ')
}

// 고른 사진 미리 보기(등록 창). 주소는 이 칸이 사라지거나 사진을 바꾸면 돌려준다
export function PhotoPreview({ file, alt }: { file: File; alt: string }) {
  const ref = useRef<HTMLImageElement>(null)
  useEffect(() => {
    const url = URL.createObjectURL(file)
    if (ref.current) ref.current.src = url
    return () => URL.revokeObjectURL(url)
  }, [file])
  return <img ref={ref} className="pf-photo-preview" alt={alt} />
}

function PhotoViewer({ items, index, onIndex, onClose }: { items: ProfileItem[]; index: number; onIndex: (i: number) => void; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (dialog && !dialog.open) dialog.showModal()
    return () => {
      if (dialog?.open) dialog.close()
      opener?.focus() // 닫으면 누른 카드로 돌아간다
    }
  }, [])
  const item = items[index]
  if (!item?.photo) return null
  const many = items.length > 1
  const go = (step: number) => onIndex((index + step + items.length) % items.length)
  return (
    <dialog
      ref={ref}
      className="pf-viewer"
      aria-label={`${item.title} 사진 크게 보기`}
      onCancel={(e) => {
        e.preventDefault() // Esc: 화면 상태로 닫는다
        onClose()
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose() // 사진 바깥(어두운 곳)을 누름
      }}
      onKeyDown={(e) => {
        if (!many) return
        if (e.key === 'ArrowRight') go(1)
        else if (e.key === 'ArrowLeft') go(-1)
      }}
    >
      <div className="pf-viewer-bar">
        <span className="muted">
          {many && `${index + 1} / ${items.length}`}
        </span>
        <button type="button" onClick={onClose}>
          닫기
        </button>
      </div>
      <img className="pf-viewer-img" src={fileContentUrl(item.photo.id)} alt={`${item.title} 사진`} />
      <div className="pf-viewer-caption">
        <strong>{item.title}</strong>
        {caption(item) && <span className="muted">{caption(item)}</span>}
      </div>
      {many && (
        <div className="pf-viewer-nav">
          <button type="button" aria-label="이전 사진" onClick={() => go(-1)}>
            <Icon name="arrow-left" size={16} /> 이전
          </button>
          <button type="button" aria-label="다음 사진" onClick={() => go(1)}>
            다음 <Icon name="arrow-right" size={16} />
          </button>
        </div>
      )}
    </dialog>
  )
}

function AwardCard({ item, me, onOpen }: { item: ProfileItem; me: Me; onOpen: () => void }) {
  const queryClient = useQueryClient()
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['profile-items'] }),
      queryClient.invalidateQueries({ queryKey: ['public-settings'] }),
    ])
  const pending = usePending<boolean>()
  const [problem, setProblem] = useState<string | null>(null)
  const toggle = useMutation({
    mutationFn: (pub: boolean) => patchProfileItem(item.id, { is_public: pub }),
    onSuccess: refresh,
    onSettled: () => pending.settle('pub'),
  })
  const remove = useMutation({ mutationFn: () => deleteProfileItem(item.id), onSuccess: refresh })
  const photo = useMutation({
    mutationFn: async (file: File) => {
      const uploaded = await sendPhoto(queryClient, file, me.id)
      return setProfilePhoto(item.id, uploaded.id)
    },
    onSuccess: refresh,
  })
  const evidence = useMutation({
    mutationFn: async (file: File) => {
      if (file.size > EVIDENCE_MAX) throw new Error('증빙 파일은 20MB까지 올릴 수 있습니다')
      const config = await queryClient.ensureQueryData({ queryKey: ['config'], queryFn: getConfig, staleTime: Infinity })
      return uploadEvidence(item.id, file, config.upload_mode === 'blob' ? 'blob' : 'direct', me.id)
    },
    onSuccess: refresh,
  })
  const pick = (file: File | undefined) => {
    if (!file) return
    const why = photoProblem(file)
    setProblem(why)
    if (!why) photo.mutate(file)
  }
  const photoInput = (label: string) => (
    <input
      type="file"
      className="sr-only"
      accept={PHOTO_ACCEPT}
      aria-label={label}
      disabled={photo.isPending}
      onChange={(e) => {
        pick(e.target.files?.[0])
        e.target.value = ''
      }}
    />
  )
  const meta = caption(item)
  const error = problem ?? photo.error?.message ?? evidence.error?.message ?? null
  return (
    <li className={`pf-award${item.photo ? '' : ' pf-award-nophoto'}`}>
      {item.photo ? (
        <button type="button" className="pf-photo" aria-label={`${item.title} 사진 크게 보기`} onClick={onOpen}>
          <img src={fileContentUrl(item.photo.id)} alt="" loading="lazy" />
        </button>
      ) : (
        <label className="pf-photo pf-photo-empty">
          <span className="pf-photo-plus" aria-hidden="true">
            <Icon name="plus" size={20} />
          </span>
          <strong>{photo.isPending ? '올리는 중…' : '사진 올리기'}</strong>
          <span className="muted">상장·트로피 사진을 올려 주세요</span>
          {photoInput(`${item.title} 사진 올리기`)}
        </label>
      )}
      <div className="pf-award-body">
        <strong className="pf-award-title">{item.title}</strong>
        {meta && <span className="muted">{meta}</span>}
        <div className="pf-award-actions">
          <label className="check">
            <input
              type="checkbox"
              aria-label={`${item.title} 공개`}
              checked={pending.get('pub', item.is_public)}
              disabled={toggle.isPending}
              onChange={(e) => {
                pending.set('pub', e.target.checked)
                toggle.mutate(e.target.checked)
              }}
            />{' '}
            공개
          </label>
          {item.photo && (
            <label className="link-button pf-attach">
              {photo.isPending ? '올리는 중…' : '사진 바꾸기'}
              {photoInput(`${item.title} 사진 바꾸기`)}
            </label>
          )}
          {item.evidence ? (
            item.evidence.has_content ? (
              <a href={fileContentUrl(item.evidence.id)} target="_blank" rel="noreferrer">
                증빙
              </a>
            ) : (
              <span className="muted">증빙 {item.evidence.filename}</span>
            )
          ) : (
            <label className="link-button pf-attach">
              {evidence.isPending ? '올리는 중…' : '증빙 올리기'}
              <input
                type="file"
                className="sr-only"
                aria-label={`${item.title} 증빙 올리기`}
                disabled={evidence.isPending}
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  if (f) evidence.mutate(f)
                  e.target.value = ''
                }}
              />
            </label>
          )}
          <button
            type="button"
            className="link-button"
            aria-label={`${item.title} 지우기`}
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm(`'${item.title}'을(를) 지울까요? 사진·증빙 파일은 남습니다.`)) remove.mutate()
            }}
          >
            지우기
          </button>
        </div>
        {error && <span className="status status-error">{error}</span>}
      </div>
    </li>
  )
}

function AwardGallery({ items, me }: { items: ProfileItem[]; me: Me }) {
  const [viewing, setViewing] = useState<string | null>(null)
  const withPhoto = items.filter((i) => i.photo)
  const index = withPhoto.findIndex((i) => i.id === viewing)
  const missing = items.length - withPhoto.length
  return (
    <>
      {missing > 0 && (
        <p className="muted pf-group-hint">
          사진이 없는 수상 {missing}개가 있습니다. 사진은 내 화면에서만 보이고 공개 프로필에는 나오지 않습니다.
        </p>
      )}
      <ul className="pf-gallery" aria-label="수상 사진">
        {items.map((i) => (
          <AwardCard key={i.id} item={i} me={me} onOpen={() => setViewing(i.id)} />
        ))}
      </ul>
      {index >= 0 && (
        <PhotoViewer items={withPhoto} index={index} onIndex={(n) => setViewing(withPhoto[n].id)} onClose={() => setViewing(null)} />
      )}
    </>
  )
}

export default AwardGallery
