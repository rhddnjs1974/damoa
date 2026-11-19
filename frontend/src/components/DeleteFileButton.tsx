import { useMutation, useQueryClient } from '@tanstack/react-query'
import { deleteMyFile } from '../api/client.ts'

// 내 파일 지우기(11/19 결정 11). 지우기 전에 확인을 묻고, 대표 파일이면 옛 판도 함께 지운다고 알린다.
// 인수인계 9절 '삭제하지 않고 백업본으로 둠'은 유사 파일 정리 결정이고, 사용자가 직접 지우는 것은 결정 11로 허용한다
function deleteConfirmText(filename: string, oldVersions: number): string {
  const extra = oldVersions > 0 ? ` 이전 판 ${oldVersions}개도 함께 지웁니다.` : ''
  return `'${filename}'을(를) 지울까요?${extra} 지운 파일은 되살릴 수 없습니다.`
}

function DeleteFileButton({
  file,
  className = 'link-button link-danger',
  onDeleted,
}: {
  file: { id: string; filename: string; version_count: number }
  className?: string
  onDeleted?: () => void
}) {
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: () => deleteMyFile(file.id),
    onSuccess: () => {
      onDeleted?.()
      // 파일은 과목 화면·홈·정리함·타임라인·검색·용량 막대 어디에나 보이므로 모두 다시 읽는다(드문 일이라 비용이 작다)
      void queryClient.invalidateQueries()
    },
  })
  return (
    <>
      <button
        type="button"
        className={className}
        disabled={remove.isPending}
        onClick={() => {
          if (window.confirm(deleteConfirmText(file.filename, file.version_count))) remove.mutate()
        }}
      >
        {remove.isPending ? '지우는 중…' : '지우기'}
      </button>
      {remove.error && (
        <span className="status status-error" role="alert">
          {remove.error.message}
        </span>
      )}
    </>
  )
}

export default DeleteFileButton
