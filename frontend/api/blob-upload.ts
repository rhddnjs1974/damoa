// 배포 서버 전용 Vercel 함수: 브라우저가 Vercel Blob에 파일을 바로 올릴 수 있게 짧게 유효한 업로드 토큰을 준다.
// (Vercel 함수는 요청 하나에 4.5MB까지만 받으므로 파일을 서버로 보내지 않고 Blob에 바로 올린다. 11/15 결정)
//
// - 로그인 확인: 같은 사이트의 백엔드 /api/auth/me에 브라우저 쿠키를 그대로 넘겨 묻는다(쿠키 서명·세션 세대는
//   백엔드만 안다). 로그인하지 않았으면 토큰을 주지 않는다.
// - 경로 제한: u/<내 사용자 id>/ 아래로만 올릴 수 있다. 백엔드 /api/files/register도 같은 규칙을 다시 확인한다.
// - 비공개 저장소(access: 'private'), 파일당 50MB(백엔드 MAX_UPLOAD_BYTES와 같게), 이름 뒤에 무작위 꼬리.
import { handleUpload, type HandleUploadBody } from '@vercel/blob/client'

const MAX_BYTES = 50 * 1024 * 1024

type Me = { id: string }

async function currentUser(request: Request): Promise<Me | null> {
  const response = await fetch(new URL('/api/auth/me', request.url), {
    headers: { cookie: request.headers.get('cookie') ?? '', accept: 'application/json' },
  })
  if (!response.ok) return null
  return (await response.json()) as Me
}

export async function POST(request: Request): Promise<Response> {
  let body: HandleUploadBody
  try {
    body = (await request.json()) as HandleUploadBody
  } catch {
    return Response.json({ error: '요청 형식이 아닙니다' }, { status: 400 })
  }
  try {
    const result = await handleUpload({
      body,
      request,
      onBeforeGenerateToken: async (pathname) => {
        const me = await currentUser(request)
        if (!me) throw new Error('로그인이 필요합니다')
        if (!pathname.startsWith(`u/${me.id}/`) || pathname.includes('..')) {
          throw new Error('내 폴더에만 올릴 수 있습니다')
        }
        return {
          maximumSizeInBytes: MAX_BYTES,
          addRandomSuffix: true,
          allowOverwrite: false,
          tokenPayload: me.id,
        }
      },
      // 등록은 브라우저가 올린 뒤 /api/files/register로 따로 한다(이 콜백은 내 PC에서 오지 않음)
      onUploadCompleted: async () => {},
    })
    return Response.json(result)
  } catch (error) {
    const message = error instanceof Error ? error.message : '업로드 토큰을 만들지 못했습니다'
    return Response.json({ error: message }, { status: 400 })
  }
}
