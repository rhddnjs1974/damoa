// 수상 사진 준비(11/19 5번 묶음, 결정 7). 새 의존성 없이 브라우저 canvas만 쓴다.
// 고른 사진을 긴 변 1600px 이하로 줄여 canvas에 다시 그리고 JPEG로 내보낸다. 다시 그린 그림에는 EXIF(위치·기기 정보)가 없다.
// 서버도 한 번 더 확인한다(backend/app/domain/services/profile_photos.py).
import type { QueryClient } from '@tanstack/react-query'
import { getConfig, uploadProfilePhoto, type ProfilePhoto } from '../api/client.ts'

export const PHOTO_MAX_SIDE = 1600
export const PHOTO_QUALITY = 0.85
// 줄이기 전 원본 상한(휴대폰 사진은 보통 10MB 안쪽). 이보다 크면 브라우저 메모리를 아끼려고 받지 않는다
export const PHOTO_SOURCE_MAX = 40 * 1024 * 1024
export const PHOTO_ACCEPT = 'image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp'

export const HEIC_HINT =
  "아이폰 사진(HEIC)은 받지 않습니다. 설정 > 카메라 > 포맷에서 '높은 호환성'으로 찍거나, JPG로 바꿔 올려 주세요"
export const FORMAT_HINT = '수상 사진은 JPG·PNG·WebP만 올릴 수 있습니다'

const OK_TYPES = ['image/jpeg', 'image/png', 'image/webp']

// 고르자마자 알려 줄 문제(없으면 null). 이름·형식 둘 다 본다(형식이 비어 오는 브라우저가 있음)
export function photoProblem(file: Pick<File, 'name' | 'type' | 'size'>): string | null {
  const name = file.name.toLowerCase()
  if (/\.(heic|heif)$/.test(name) || /^image\/hei[cf]/.test(file.type)) return HEIC_HINT
  if (!OK_TYPES.includes(file.type) && !/\.(jpe?g|png|webp)$/.test(name)) return FORMAT_HINT
  if (file.size > PHOTO_SOURCE_MAX) return `사진이 너무 큽니다. ${PHOTO_SOURCE_MAX / (1024 * 1024)}MB 이하로 골라 주세요`
  return null
}

// 긴 변이 max를 넘으면 비율대로 줄인 크기. 작은 사진은 키우지 않는다
export function fitSize(width: number, height: number, max = PHOTO_MAX_SIDE): { width: number; height: number } {
  const long = Math.max(width, height)
  if (long <= max) return { width, height }
  const scale = max / long
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) }
}

export async function preparePhoto(file: File): Promise<File> {
  const problem = photoProblem(file)
  if (problem) throw new Error(problem)
  let bitmap: ImageBitmap
  try {
    // 휴대폰 사진의 회전 정보는 그리기 전에 반영한다(다시 그린 뒤에는 회전 정보가 없으므로)
    bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' })
  } catch {
    throw new Error('사진을 읽지 못했습니다. 다른 사진을 고르거나 JPG로 바꿔 올려 주세요')
  }
  try {
    const { width, height } = fitSize(bitmap.width, bitmap.height)
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error('이 브라우저에서는 사진을 줄일 수 없습니다. 다른 브라우저로 해 주세요')
    ctx.fillStyle = '#ffffff' // 투명한 PNG는 흰 바탕으로(JPEG는 투명을 담지 못함)
    ctx.fillRect(0, 0, width, height)
    ctx.imageSmoothingQuality = 'high'
    ctx.drawImage(bitmap, 0, 0, width, height)
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', PHOTO_QUALITY))
    if (!blob) throw new Error('사진을 저장용으로 바꾸지 못했습니다. 다시 시도해 주세요')
    const stem = file.name.replace(/\.[^.]+$/, '').trim() || '수상 사진'
    return new File([blob], `${stem}.jpg`, { type: 'image/jpeg', lastModified: Date.now() })
  } finally {
    bitmap.close()
  }
}

// 줄이고 올리기까지. 올리기 방식은 서버 설정을 꼭 받은 뒤 정한다(증빙 올리기와 같은 규칙, 11/15 업로드 버그 참고)
export async function sendPhoto(queryClient: QueryClient, file: File, userId: string): Promise<ProfilePhoto> {
  const prepared = await preparePhoto(file)
  const config = await queryClient.ensureQueryData({ queryKey: ['config'], queryFn: getConfig, staleTime: Infinity })
  return uploadProfilePhoto(prepared, config.upload_mode === 'blob' ? 'blob' : 'direct', userId)
}
